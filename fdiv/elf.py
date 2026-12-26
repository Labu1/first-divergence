"""Everything read from the firmware ELF: recorder symbols and source lines."""
from __future__ import annotations

import hashlib
import json
import os
import shutil
import subprocess
from dataclasses import dataclass

from elftools.elf.elffile import ELFFile

from .errors import FdivError
from .trace import CTL, RECORD

CCM = (0x10000000, 0x10010000)


@dataclass(frozen=True)
class Recorder:
    ctl: int
    buf: int
    capacity: int

    @property
    def uses_ccm(self) -> bool:
        return any(CCM[0] <= a < CCM[1] for a in (self.ctl, self.buf))


class Firmware:
    def __init__(self, path):
        self.path = os.path.abspath(path)
        try:
            with open(self.path, "rb") as f:
                self.sha256 = hashlib.sha256(f.read()).hexdigest()
                f.seek(0)
                elf = ELFFile(f)
                symtab = elf.get_section_by_name(".symtab")
                self._syms = {}
                for s in (symtab.iter_symbols() if symtab else ()):
                    if s.name.startswith("__fdiv_"):
                        self._syms[s.name] = (s["st_value"], s["st_size"])
        except OSError as e:
            raise FdivError(f"cannot read {path}: {e.strerror}") from e
        except Exception as e:
            raise FdivError(f"{path} is not a usable ELF file: {e}") from e
        self._cache: dict[int, tuple] = {}
        self._lines = None

    def recorder(self) -> Recorder:
        try:
            ctl, ctl_size = self._syms["__fdiv_ctl"]
            buf, buf_size = self._syms["__fdiv_buf"]
        except KeyError:
            raise FdivError(f"{self.path} has no recorder. Link runtime/fdiv_rt.c "
                            "and compile with the plugin") from None
        if ctl_size != CTL.size:
            raise FdivError("the recorder in this ELF does not match this fdiv "
                            f"version (control block {ctl_size} bytes, "
                            f"expected {CTL.size})")
        return Recorder(ctl, buf, buf_size // RECORD.size)

    # -- source lines ------------------------------------------------------
    def resolve(self, pcs) -> None:
        """Look up many addresses at once (one symbolizer start)."""
        todo = sorted(set(pcs) - self._cache.keys())
        if not todo:
            return
        tool = _symbolizer()
        if tool:
            # pc is the return address; step back into the call itself.
            text = "\n".join(hex(pc - 2) for pc in todo)
            out = subprocess.run([tool, f"--obj={self.path}", "--output-style=JSON"],
                                 input=text, capture_output=True, text=True)
            rows = [json.loads(l) for l in out.stdout.splitlines() if l.strip()]
            if len(rows) == len(todo):
                for pc, row in zip(todo, rows):
                    self._cache[pc] = tuple(
                        (s["FunctionName"], s["FileName"], s["Line"], s["Column"])
                        for s in row.get("Symbol", ()) if s.get("Line"))
                return
        for pc in todo:
            self._cache[pc] = self._dwarf(pc - 2)

    def frames(self, pc) -> tuple:
        """((function, file, line, column), ...), innermost inlined frame first."""
        if pc not in self._cache:
            self.resolve([pc])
        return self._cache[pc]

    def where(self, pc) -> str:
        fr = self.frames(pc)
        if not fr:
            return f"no source line for 0x{pc:08X}"
        text = f"{_short(fr[0][1])}:{fr[0][2]}"
        if fr[0][0]:
            text += f" in {fr[0][0]}()"
        for f in fr[1:]:
            text += f", inlined at {_short(f[1])}:{f[2]}"
        return text

    def _dwarf(self, addr) -> tuple:
        """Fallback without llvm-symbolizer: line table only, no inlining."""
        if self._lines is None:
            self._lines = []
            with open(self.path, "rb") as f:
                elf = ELFFile(f)
                if elf.has_dwarf_info():
                    self._load_lines(elf.get_dwarf_info())
            self._lines.sort()
        import bisect
        i = bisect.bisect_right(self._lines, (addr, chr(0x10FFFF))) - 1
        if i < 0:
            return ()
        start, name, line, col, end = self._lines[i]
        return (("", name, line, col),) if start <= addr < end and line else ()

    def _load_lines(self, dwarf):
        for cu in dwarf.iter_CUs():
            lp = dwarf.line_program_for_CU(cu)
            if not lp:
                continue
            v5 = lp["version"] >= 5
            files = lp["file_entry"]
            prev = None
            for e in lp.get_entries():
                st = e.state
                if st is None:
                    continue
                if prev and st.address > prev.address:
                    idx = prev.file if v5 else prev.file - 1
                    name = files[idx].name.decode() if idx < len(files) else "?"
                    self._lines.append((prev.address, name, prev.line,
                                        prev.column, st.address))
                prev = None if st.end_sequence else st


def _short(path: str) -> str:
    try:
        rel = os.path.relpath(path)
    except ValueError:  # other drive on Windows
        return path
    return path if rel.startswith("..") else rel


def _symbolizer():
    names = ["llvm-symbolizer"] + [f"llvm-symbolizer-{v}" for v in range(25, 13, -1)]
    return next((p for p in map(shutil.which, names) if p), None)

"""Recorder memory layout and the trace file format.

A trace file is plain text so that it can be committed, diffed and reviewed:

    # fdiv-trace 1
    # source: "board"
    R 4 0x40023800 0x00000083 0x08000215 0
    x 1 5231

Each access line is: direction, size, address, value, pc, exception number.
`x P N` means: the P accesses above occur N more times.
"""
from __future__ import annotations

import json
import struct
from dataclasses import dataclass, field

from .errors import FdivError

MAGIC = 0x46444956
VERSION = 1
REPEAT = 0xFFFFFFFF
RECORD = struct.Struct("<4I")
CTL = struct.Struct("<13I")
CTL_FIELDS = ("magic", "version", "skip", "capacity", "done", "count", "used",
              "literal", "period", "base", "pos", "reps", "busy")
DONE, FULL = 1, 2


@dataclass(frozen=True, slots=True)
class Access:
    write: bool
    size: int
    addr: int
    value: int
    pc: int
    exc: int


@dataclass(frozen=True, slots=True)
class Repeat:
    period: int
    times: int


@dataclass
class Trace:
    items: list = field(default_factory=list)  # Access | Repeat
    meta: dict = field(default_factory=dict)

    @property
    def end(self) -> str:
        """done (scenario finished), full (buffer full) or timeout."""
        return self.meta.get("end", "done")

    def total(self) -> int:
        return sum(i.period * i.times if isinstance(i, Repeat) else 1
                   for i in self.items)


def arm_words(capacity: int, skip: int = 0) -> list[int]:
    ctl = dict.fromkeys(CTL_FIELDS, 0)
    ctl.update(magic=MAGIC, version=VERSION, skip=skip, capacity=capacity)
    return [ctl[f] for f in CTL_FIELDS]


def parse_ctl(raw: bytes) -> dict:
    return dict(zip(CTL_FIELDS, CTL.unpack(raw[:CTL.size])))


def decode(ctl_raw: bytes, buf_raw: bytes, **meta) -> Trace:
    ctl = parse_ctl(ctl_raw)
    if ctl["magic"] != MAGIC:
        raise FdivError(
            "the recorder control block was overwritten. Is it in a section "
            "the startup code clears? See docs/porting.md")
    if ctl["version"] != VERSION:
        raise FdivError(f"recorder version {ctl['version']} is not supported")
    if ctl["busy"]:
        raise FdivError("the firmware stopped while writing the log")
    if ctl["used"] > ctl["capacity"] or ctl["used"] * RECORD.size > len(buf_raw):
        raise FdivError("the recorder control block is corrupt")
    recs = [RECORD.unpack_from(buf_raw, i * RECORD.size)
            for i in range(ctl["used"])]
    items = [_item(r) for r in recs]
    # The firmware was stopped while a repetition was still being counted.
    if ctl["period"] and ctl["done"] != FULL:
        if ctl["reps"]:
            items.append(Repeat(ctl["period"], ctl["reps"]))
        items += [_item(recs[ctl["base"] + i]) for i in range(ctl["pos"])]
    end = {0: "timeout", DONE: "done", FULL: "full"}.get(ctl["done"], "timeout")
    trace = Trace(items, dict(meta, end=end, skip=ctl["skip"],
                              count=ctl["count"], capacity=ctl["capacity"],
                              used=ctl["used"]))
    stored = max(0, ctl["count"] - ctl["skip"])
    # A full buffer may have cut off the end of a repetition; what is there is right.
    if trace.total() != stored and not (end == "full" and trace.total() < stored):
        raise FdivError(f"trace is inconsistent: expected {stored} accesses, "
                        f"decoded {trace.total()}")
    return trace


def _item(rec):
    addr, value, pc, info = rec
    if info == REPEAT:
        return Repeat(pc, value)
    return Access(bool(info & 1), 1 << (info >> 1 & 3), addr, value, pc & ~1,
                  info >> 3 & 0x1FF)


def dumps(trace: Trace) -> str:
    out = ["# fdiv-trace 1"]
    out += [f"# {k}: {json.dumps(v)}" for k, v in trace.meta.items()]
    for i in trace.items:
        if isinstance(i, Repeat):
            out.append(f"x {i.period} {i.times}")
        else:
            out.append(f"{'W' if i.write else 'R'} {i.size} 0x{i.addr:08X} "
                       f"0x{i.value:0{i.size * 2}X} 0x{i.pc:08X} {i.exc}")
    return "\n".join(out) + "\n"


def loads(text: str, name: str = "trace") -> Trace:
    lines = text.splitlines()
    if not lines or not lines[0].startswith("# fdiv-trace"):
        raise FdivError(f"{name} is not an fdiv trace file")
    if lines[0].split()[-1] != "1":
        raise FdivError(f"{name}: unsupported trace format {lines[0]!r}")
    trace = Trace()
    for no, line in enumerate(lines[1:], 2):
        try:
            if line.startswith("#"):
                key, _, val = line[1:].partition(":")
                trace.meta[key.strip()] = json.loads(val)
            elif line.startswith("x"):
                _, p, n = line.split()
                trace.items.append(Repeat(int(p), int(n)))
            elif line.strip():
                d, size, addr, value, pc, exc = line.split()
                if d not in "RW":
                    raise ValueError(d)
                trace.items.append(Access(d == "W", int(size), int(addr, 16),
                                          int(value, 16), int(pc, 16), int(exc)))
        except ValueError as e:
            raise FdivError(f"{name}:{no}: cannot read line: {line!r}") from e
    return trace


def load(path) -> Trace:
    try:
        with open(path, encoding="utf-8") as f:
            return loads(f.read(), str(path))
    except OSError as e:
        raise FdivError(f"cannot read {path}: {e.strerror}") from e


def save(trace: Trace, path) -> None:
    with open(path, "w", encoding="utf-8", newline="\n") as f:
        f.write(dumps(trace))

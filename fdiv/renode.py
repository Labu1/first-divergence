"""Run the instrumented firmware in Renode and take the recording out."""
from __future__ import annotations

import os
import re
import shutil
import subprocess
import tempfile

from .elf import CCM, Firmware
from .errors import FdivError
from .trace import CTL, CTL_FIELDS, RECORD, Trace, arm_words, decode

# Runs inside Renode's IronPython (Python 2 syntax rules apply).
_DRIVER = '''\
from Antmicro.Renode.Core import EmulationManager
from Antmicro.Renode.Time import TimeInterval
from System import Array, Byte
from System.IO import File
bus = monitor.Machine.SystemBus
for i, w in enumerate({words}):
    bus.WriteDoubleWord({ctl} + 4 * i, w)
emu = EmulationManager.Instance.CurrentEmulation
left = {slices}
while left > 0:
    emu.RunFor(TimeInterval.FromMicroseconds({slice_us}))
    left -= 1
    if bus.ReadDoubleWord({ctl} + {done_off}) != 0:
        break
# Do not read the log while an entry is half written.
for _ in range(10000):
    if bus.ReadDoubleWord({ctl} + {busy_off}) == 0:
        break
    emu.RunFor(TimeInterval.FromMicroseconds(1))
File.WriteAllBytes({ctl_out!r}, bus.ReadBytes({ctl}, {ctl_size}))
File.WriteAllBytes({buf_out!r}, bus.ReadBytes({buf}, {buf_size}))
'''


def find_renode(explicit=None) -> str:
    path = explicit or os.environ.get("RENODE") or shutil.which("renode")
    if not path:
        raise FdivError("Renode not found. Install it, or set RENODE or --renode "
                        "to the renode executable")
    if not os.path.isfile(path):
        raise FdivError(f"Renode not found at {path}")
    return os.path.realpath(path)


def version(exe: str) -> str:
    """'1.17.1' out of 'Renode v1.17.1.17033'."""
    p = subprocess.run([exe, "--version"], stdin=subprocess.DEVNULL, capture_output=True,
                       text=True, errors="replace")
    m = re.search(r"Renode v(\d+\.\d+\.\d+)", p.stdout + p.stderr)
    if not m:
        raise FdivError(f"{exe} does not look like Renode")
    return m[1]


def flatten_platform(path: str, root: str) -> str:
    """Inline `using` files and drop ApplySVD, which downloads from the internet."""
    def read(p, parent):
        for cand in (os.path.join(parent, p), os.path.join(root, p)):
            if os.path.isfile(cand):
                break
        else:
            raise FdivError(f"platform file not found: {p}")
        with open(cand, encoding="utf-8") as f:
            text = f.read()
        here = os.path.dirname(cand)
        text = re.sub(r'^\s*using\s+"([^"]+)"[^\n]*$', lambda m: read(m.group(1), here),
                      text, flags=re.M)
        return re.sub(r"^\s*ApplySVD\b[^\n]*\n?", "", text, flags=re.M)
    return read(path, root)


def record(fw: Firmware, platform: str, *, setup=None, seconds=1.0, skip=0,
           renode=None, offline=False, verbose=False) -> Trace:
    rec = fw.recorder()
    exe = find_renode(renode)
    root = os.path.dirname(exe)
    if setup and not os.path.isfile(setup):
        raise FdivError(f"setup script not found: {setup}")
    local = os.path.abspath(platform)
    plat = local if os.path.isfile(local) else platform
    if plat is platform and not os.path.isfile(os.path.join(root, platform)):
        raise FdivError(f"platform file not found: {platform}")

    with tempfile.TemporaryDirectory(prefix="fdiv-") as tmp:
        if offline:
            text = flatten_platform(plat, root)
            plat = os.path.join(tmp, "platform.repl")
            with open(plat, "w", encoding="utf-8") as f:
                f.write(text)
        ctl_out, buf_out = os.path.join(tmp, "ctl.bin"), os.path.join(tmp, "buf.bin")
        slice_us = 1000
        driver = os.path.join(tmp, "driver.py")
        with open(driver, "w", encoding="utf-8") as f:
            f.write(_DRIVER.format(
                words=arm_words(rec.capacity, skip), ctl=rec.ctl, buf=rec.buf,
                done_off=4 * CTL_FIELDS.index("done"),
                busy_off=4 * CTL_FIELDS.index("busy"), ctl_size=CTL.size,
                buf_size=rec.capacity * RECORD.size, ctl_out=ctl_out, buf_out=buf_out,
                slices=max(1, round(seconds * 1e6 / slice_us)), slice_us=slice_us))
        lines = ["mach create", f"machine LoadPlatformDescription @{_esc(plat)}"]
        if rec.uses_ccm:
            # Renode's stock STM32F4 description has no CCM RAM.
            lines += [f"python \"exec(open(r'{tmp}/ccm.py').read())\""]
            with open(os.path.join(tmp, "ccm.py"), "w", encoding="utf-8") as f:
                f.write("if monitor.Machine.SystemBus.WhatIsAt(%d) is None:\n"
                        "    monitor.Parse('machine LoadPlatformDescriptionFromString "
                        "\"fdiv_ccm: Memory.MappedMemory @ sysbus 0x%X { size: 0x%X }\"')\n"
                        % (CCM[0], CCM[0], CCM[1] - CCM[0]))
        if setup:
            lines.append(f"include @{_esc(os.path.abspath(setup))}")
        lines += [f"sysbus LoadELF @{_esc(fw.path)}",
                  f"python \"exec(open(r'{driver}').read())\"", "quit"]
        script = os.path.join(tmp, "run.resc")
        with open(script, "w", encoding="utf-8") as f:
            f.write("\n".join(lines) + "\n")
        cmd = [exe, "--disable-xwt", "--plain", "--hide-analyzers", "-e",
               f"include @{_esc(script)}"]
        p = subprocess.run(cmd, stdin=subprocess.DEVNULL, capture_output=True,
                           text=True, errors="replace", cwd=root)
        log = p.stdout + p.stderr
        if verbose:
            print(log)
        if not (os.path.isfile(ctl_out) and os.path.isfile(buf_out)):
            tail = "\n".join(log.strip().splitlines()[-15:])
            raise FdivError(f"Renode did not finish the run. Its last output:\n{tail}")
        with open(ctl_out, "rb") as a, open(buf_out, "rb") as b:
            return decode(a.read(), b.read(), source="renode", elf_sha256=fw.sha256,
                          platform=platform, renode=version(exe))


def _esc(path: str) -> str:
    return path.replace(" ", "\\ ")

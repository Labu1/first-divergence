"""Run the instrumented firmware on a real board through pyOCD."""
from __future__ import annotations

import struct
import time

from .elf import Firmware
from .errors import FdivError
from .trace import CTL, CTL_FIELDS, RECORD, Trace, arm_words, decode


def record(fw: Firmware, *, target=None, probe=None, runs=1, timeout=10.0, skip=0,
           flash=True) -> list[Trace]:
    try:
        from pyocd.core.helpers import ConnectHelper
        from pyocd.flash.file_programmer import FileProgrammer
    except ImportError:
        raise FdivError("pyOCD is not installed: pip install 'first-divergence[board]'") \
            from None
    options = {"target_override": target} if target else {}
    session = ConnectHelper.session_with_chosen_probe(
        unique_id=probe, options=options, blocking=False)
    if session is None:
        raise FdivError("no debug probe found. Is the board plugged in with a data cable?")
    with session:
        if flash:
            FileProgrammer(session).program(fw.path)
        return [run_once(session.target, fw, timeout=timeout, skip=skip)
                for _ in range(runs)]


def run_once(target, fw: Firmware, *, timeout: float, skip: int,
             clock=time.monotonic, sleep=time.sleep) -> Trace:
    rec = fw.recorder()
    target.reset_and_halt()
    words = arm_words(rec.capacity, skip)
    target.write_memory_block32(rec.ctl, words)
    if list(target.read_memory_block32(rec.ctl, len(words))) != words:
        raise FdivError(f"cannot write the recorder control block at 0x{rec.ctl:08X}. "
                        "Is that RAM on this chip, and is its clock on at reset?")
    target.resume()
    deadline = clock() + timeout
    done = rec.ctl + 4 * CTL_FIELDS.index("done")
    while clock() < deadline and target.read32(done) == 0:
        sleep(0.02)
    target.halt()
    for _ in range(1000):  # do not read the log while an entry is half written
        if target.read32(rec.ctl + 4 * CTL_FIELDS.index("busy")) == 0:
            break
        target.resume()
        target.halt()
    ctl = target.read_memory_block32(rec.ctl, len(CTL_FIELDS))
    used = min(ctl[CTL_FIELDS.index("used")], rec.capacity)
    buf = target.read_memory_block32(rec.buf, used * RECORD.size // 4) if used else []
    return decode(CTL.pack(*ctl), struct.pack(f"<{len(buf)}I", *buf),
                  source="board", elf_sha256=fw.sha256)

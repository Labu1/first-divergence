"""The board driver against a fake debug probe. No hardware involved."""
import types

import pytest
from fdiv.board import run_once
from fdiv.elf import Recorder
from fdiv.errors import FdivError
from fdiv.trace import CTL_FIELDS, Access

FW = types.SimpleNamespace(recorder=lambda: Recorder(0x20000000, 0x10000000, 64), sha256="ab")


class FakeTarget:
    def __init__(self, polls_until_done=3, ram_works=True):
        self.busy = 0
        self.mem, self.polls, self.ram_works, self.log = {}, polls_until_done, ram_works, []

    def reset_and_halt(self):
        self.log.append("reset")

    def resume(self):
        self.log.append("run")
        self.write_memory_block32(0x10000000, [0x40005414, 1, 0x8000101, 4])
        base = 0x20000000
        self.mem[base + 4 * CTL_FIELDS.index("count")] = 1
        self.mem[base + 4 * CTL_FIELDS.index("used")] = 1

    def halt(self):
        self.log.append("halt")

    def write_memory_block32(self, addr, words):
        if self.ram_works:
            self.mem.update({addr + 4 * i: w for i, w in enumerate(words)})

    def read_memory_block32(self, addr, n):
        return [self.mem.get(addr + 4 * i, 0) for i in range(n)]

    def read32(self, addr):
        if addr == 0x20000000 + 4 * CTL_FIELDS.index("busy"):
            self.busy -= 1
            return int(self.busy >= 0)
        self.polls -= 1
        if self.polls == 0:
            self.mem[addr] = 1
        return self.mem[addr]


def run(target, timeout=10):
    now = iter(range(1000))
    return run_once(target, FW, timeout=timeout, skip=0, clock=lambda: next(now),
                    sleep=lambda s: None)


def test_records_a_run():
    t = FakeTarget()
    trace = run(t)
    assert t.log == ["reset", "run", "halt"]
    assert trace.end == "done" and trace.meta["source"] == "board"
    assert trace.items == [Access(False, 4, 0x40005414, 1, 0x8000100, 0)]


def test_timeout_still_returns_the_recording():
    assert run(FakeTarget(polls_until_done=10_000)).end == "timeout"


def test_log_is_not_read_half_written():
    t = FakeTarget()
    t.busy = 2
    assert run(t).total() == 1
    assert t.log == ["reset", "run", "halt", "run", "halt", "run", "halt"]


def test_unusable_ram_is_reported():
    with pytest.raises(FdivError, match="control block"):
        run(FakeTarget(ram_works=False))

"""The on-target compressor must be loss-free. Runs the real C code on the PC."""
import ctypes
import random
import struct
import subprocess

import pytest
from conftest import ROOT, need
from fdiv.errors import FdivError
from fdiv.trace import (CTL, CTL_FIELDS, MAGIC, RECORD, Access, Repeat, arm_words,
                        decode, dumps, loads)

SRC = '''
#include "fdiv_core.h"
void step(fdiv_ctl_t *c, fdiv_record_t *b, uint32_t a, uint32_t v, uint32_t p, uint32_t i) {
  if (!c->done) fdiv_step(c, b, a, v, p, i);
}
'''


@pytest.fixture(scope="module")
def lib(tmp_path_factory):
    need("cc")
    d = tmp_path_factory.mktemp("core")
    (d / "t.c").write_text(SRC)
    subprocess.run(["cc", "-O2", "-shared", "-fPIC", f"-I{ROOT}/runtime", "-o", d / "t.so",
                    d / "t.c"], check=True)
    return ctypes.CDLL(str(d / "t.so"))


def expand(trace):
    out = []
    for i in trace.items:
        if isinstance(i, Repeat):
            out += out[-i.period:] * i.times
        else:
            out.append(i)
    return out


def run(lib, seq, capacity, skip=0):
    ctl = (ctypes.c_uint32 * len(CTL_FIELDS))(*arm_words(capacity, skip))
    buf = (ctypes.c_uint32 * (4 * capacity + 4))()
    buf[4 * capacity] = 0xDEADBEEF
    for a in seq:
        lib.step(ctl, buf, a.addr, a.value, a.pc | 1,
                 int(a.write) | {1: 0, 2: 1, 4: 2}[a.size] << 1 | a.exc << 3)
    assert buf[4 * capacity] == 0xDEADBEEF, "wrote past the buffer"
    return decode(bytes(ctl), bytes(buf)[:capacity * RECORD.size])


def random_seq(rng):
    """Loops of every length, nested in noise, with few distinct values."""
    pool = [Access(rng.random() < .3, rng.choice((1, 2, 4)), 0x40000000 + 4 * rng.randrange(3),
                   rng.randrange(2), 0x8000000 + 2 * rng.randrange(3), rng.choice((0, 0, 44)))
            for _ in range(rng.randrange(1, 7))]
    seq = []
    while len(seq) < 400:
        block = [rng.choice(pool) for _ in range(rng.randrange(1, 7))]
        seq += block * rng.choice((1, 1, 2, 3, 30))
        seq += block[:rng.randrange(len(block) + 1)]
    return seq


def test_lossless(lib):
    rng = random.Random(1)
    for _ in range(3000):
        seq = random_seq(rng)[:rng.randrange(1, 400)]
        skip = rng.choice((0, 0, 1, 7, 50))
        assert expand(run(lib, seq, 1000, skip)) == seq[skip:]


def test_full_buffer_keeps_a_correct_prefix(lib):
    rng = random.Random(2)
    full = 0
    for _ in range(3000):
        seq, cap = random_seq(rng), rng.randrange(1, 40)
        t = run(lib, seq, cap)
        got = expand(t)
        assert got == seq[:len(got)]
        if t.end == "full":
            full += 1
            assert t.meta["used"] == cap
        else:
            assert len(got) == len(seq)
    assert full > 1000


def test_long_wait_needs_few_records(lib):
    a = Access(False, 4, 0x40005414, 0, 0x8000100, 0)
    b = Access(False, 4, 0x40005414, 0, 0x8000120, 0)
    t = run(lib, [a, b] * 50_000 + [a], 8)
    assert t.total() == 100_001 and t.meta["used"] == 2


def test_text_round_trip():
    t = decode(CTL.pack(*arm_words(4)[:4], 1, 3, 2, 0, 0, 0, 0, 0, 0),
               RECORD.pack(0x40000000, 5, 0x8000001, 44 << 3 | 2 << 1)
               + RECORD.pack(0, 2, 1, 0xFFFFFFFF), source="board")
    again = loads(dumps(t))
    assert again == t and again.items == [Access(False, 4, 0x40000000, 5, 0x8000000, 44),
                                          Repeat(1, 2)]


@pytest.mark.parametrize("change", [dict(magic=0), dict(version=9), dict(used=5), dict(count=9), dict(busy=1)])
def test_damaged_memory_is_reported(change):
    ctl = dict(zip(CTL_FIELDS, arm_words(4)))
    ctl.update(change)
    with pytest.raises(FdivError):
        decode(CTL.pack(*(ctl[f] for f in CTL_FIELDS)), bytes(64))
    assert MAGIC


@pytest.mark.parametrize("text", ["", "hello", "# fdiv-trace 2\n", "# fdiv-trace 1\nQ 4 0 0 0 0\n",
                                  "# fdiv-trace 1\nR 4 zz\n"])
def test_bad_files_are_reported(text):
    with pytest.raises(FdivError):
        loads(text)

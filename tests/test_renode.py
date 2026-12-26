"""End to end: compile with the plugin, run in Renode, compare."""
import re
import subprocess

import pytest
from conftest import ARCH, DEMO, PLATFORM, ROOT
from fdiv import renode as R
from fdiv.compare import Comparer
from fdiv.elf import Firmware
from fdiv.regs import Registers
from fdiv.trace import Repeat

REGS = Registers.builtin()
SOURCE = (DEMO / "main.c").read_text().splitlines()
# A CPU this fast finishes each I2C byte before Renode's model runs ahead (see
# docs/findings.md), which gives a healthy run to use in place of a board.
HEALTHY = "cpu PerformanceInMips 2000\n"


def expand(trace):
    out = []
    for i in trace.items:
        if isinstance(i, Repeat):
            out += out[-i.period:] * i.times
        else:
            out.append(i)
    return out


def record(elf, renode, tmp_path, script="", codec=True, seconds=1.0, name="s"):
    setup = tmp_path / f"{name}.resc"
    setup.write_text((f"include @{DEMO}/codec.resc\n" if codec else "") + script)
    return R.record(Firmware(elf), PLATFORM, setup=str(setup), renode=renode, offline=True,
                    seconds=seconds)


def renode_log(path, bases):
    """Renode's own record of every peripheral access, made independently of us."""
    pat = re.compile(r"\] (\w+): \[cpu: 0x\w+\] (Read|Write)(\w+) (?:from|to) 0x(\w+) .*?"
                     r"(?:returned|value) 0x(\w+)(?: \((\d+)\))?")
    out = []
    for m in map(pat.search, path.read_text().splitlines()):
        if m and m[1] in bases:
            size = {"Byte": 1, "UInt16": 2, "UInt32": 4, "UInt64": 8}[m[3]]
            acc = (m[2] == "Write", size, bases[m[1]] + int(m[4], 16), int(m[5], 16))
            # A line ending in "(N)" stands for N more copies of the line before it.
            out += [acc] * (int(m[6]) if m[6] else 1)
    return out


def ours(trace):
    return [(a.write, a.size, a.addr, a.value) for a in expand(trace)]


@pytest.mark.parametrize("opt", ["-O0", "-O1", "-Os", "-O2", "-O3"])
def test_nothing_missing_nothing_twice(plugin, renode, tmp_path, opt):
    elf = tmp_path / "w.elf"
    common = ["clang", *ARCH, "-g", "-ffreestanding", "-c"]
    subprocess.run([*common, opt, f"-fpass-plugin={plugin}", ROOT / "tests/fw/widths.c", "-o",
                    tmp_path / "w.o"], check=True)
    subprocess.run([*common, "-Os", DEMO / "startup.c", "-o", tmp_path / "s.o"], check=True)
    subprocess.run([*common, "-O2", ROOT / "runtime/fdiv_rt.c", "-o", tmp_path / "r.o"], check=True)
    subprocess.run(["clang", *ARCH, "-nostdlib", "-fuse-ld=lld", f"-Wl,-T,{DEMO}/link.ld", "-o", elf,
                    *(tmp_path / f for f in ("w.o", "s.o", "r.o"))], check=True)
    log = tmp_path / "log.txt"
    t = record(elf, renode, tmp_path, codec=False, script=f'''
machine LoadPlatformDescriptionFromString "scratch: Memory.ArrayMemory @ sysbus 0x50000000 {{ size: 0x100 }}"
sysbus LogPeripheralAccess sysbus.scratch true
logFile @{log}
''')
    want = []
    for w, size, addr, value in renode_log(log, {"scratch": 0x50000000}):
        if size == 8:
            want += [(w, 4, addr, value & 0xFFFFFFFF), (w, 4, addr + 4, value >> 32)]
        else:
            want.append((w, size, addr, value))
    assert t.end == "done"
    assert len(want) == 40  # counted by hand in widths.c
    assert ours(t) == want


def test_demo_recording_matches_renodes_own_log(demo_elf, renode, tmp_path):
    log = tmp_path / "log.txt"
    t = record(demo_elf, renode, tmp_path, HEALTHY + f'''
sysbus LogAllPeripheralsAccess true
logFile @{log}
''')
    bases = {"rcc": 0x40023800, "flash_controller": 0x40023C00, "gpioPortA": 0x40020000,
             "gpioPortB": 0x40020400, "gpioPortD": 0x40020C00, "i2c1": 0x40005400,
             "usart2": 0x40004400, "timer2": 0x40000000}
    want = renode_log(log, bases)
    assert len(want) > 100
    # An interrupt between an access and its log entry may swap neighbours.
    key = lambda a: 0x40000000 <= a[2] < 0x40000400
    got = ours(t)
    assert [a for a in got if not key(a)] == [a for a in want if not key(a)]
    assert [a for a in got if key(a)] == [a for a in want if key(a)]


# -- ten broken chips --------------------------------------------------------
def line(text):
    hits = [n for n, l in enumerate(SOURCE, 1) if text in l]
    assert len(hits) == 1, (text, hits)
    return hits[0]


def rd(per, off, expr):
    return f'sysbus SetHookAfterPeripheralRead sysbus.{per} "if offset == {off}: value = {expr}"\n'


def wr(per, off, expr):
    return f'sysbus SetHookBeforePeripheralWrite sysbus.{per} "if offset == {off}: value = {expr}"\n'


def codec(*data):
    return (f"python \"d = monitor.Machine['sysbus.i2c1.codec']; d.Reset(); "
            f"[d.EnqueueResponseByte(b) for b in {data}]\"\n")


# name: (sabotage, expected kind, register, source text of the expected line).
# Written down from the source code and the sabotage, not from the tool's output.
BROKEN = {
    "HSE never ready": (rd("rcc", 0, "value & ~(1 << 17)"), "sim-stuck", "RCC.CR",
                        "while (!(RCC(0x00) & (1u << 17)))"),
    "PLL never ready": (rd("rcc", 0, "value & ~(1 << 25)"), "sim-stuck", "RCC.CR",
                        "while (!(RCC(0x00) & (1u << 25)))"),
    "clock switch not reported": (rd("rcc", 8, "value & ~0xC"), "sim-stuck", "RCC.CFGR",
                                  "while ((RCC(0x08) & 0xCu)"),
    "wrong reset value": (rd("rcc", 0x30, "value | (1 << 20)"), "read", "RCC.AHB1ENR",
                          "RCC(0x30) |="),
    "clock enable bit lost": (wr("rcc", 0x40, "value & ~(1 << 21)"), "read", "RCC.APB1ENR",
                              "(void)RCC(0x40);"),
    "device does not answer": (rd("i2c1", 0x14, "value | (1 << 10)"), "read", "I2C1.SR1",
                               "uint32_t sr1 = I2C1(I2C_SR1);"),
    "wrong first byte": (codec(0x13, 0xE3, 1, 0, 5), "read", "I2C1.DR",
                         "out[i] = (uint8_t)I2C1(I2C_DR);"),
    "wrong byte inside a burst": (codec(0xE3, 0xE3, 1, 9, 5), "read", "I2C1.DR",
                                  "out[i] = (uint8_t)I2C1(I2C_DR);"),
    "timer interrupt missing": (wr("timer2", 0xC, "0"), "sim-no-irq", "TIM2.SR",
                                "if (TIM2(0x10) & 1u) {"),
    "transmitter never ready": (rd("usart2", 0, "value & ~(1 << 7)"), "sim-stuck", "USART2.SR",
                                "while (!(USART2(0x00) & (1u << 7)))"),
}


@pytest.fixture(scope="module")
def healthy(demo_elf, renode, tmp_path_factory):
    t = record(demo_elf, renode, tmp_path_factory.mktemp("h"), HEALTHY)
    text = "".join(chr(a.value) for a in expand(t) if REGS.name(a.addr) == "USART2.DR")
    assert text == "codec: E3 E3 01 00 05\r\n"
    return t


@pytest.mark.parametrize("name", BROKEN)
def test_broken_chip(demo_elf, renode, healthy, tmp_path, name):
    sabotage, kind, reg, text = BROKEN[name]
    fw = Firmware(demo_elf)
    sim = record(demo_elf, renode, tmp_path, HEALTHY + sabotage, seconds=0.2)
    d = Comparer(REGS, firmware=fw).compare([healthy], sim).first
    assert d is not None, "difference not found"
    s = d.board or d.sim
    assert (d.kind, REGS.name(s.acc.addr), fw.frames(s.acc.pc)[0][2]) == (kind, reg, line(text))
    if name == "wrong byte inside a burst":
        assert (d.board.acc.value, d.sim.acc.value) == (0, 9)


@pytest.mark.parametrize("mips", [2500, 3000, 5000, 10000])  # slower ones hit finding 1
def test_other_cpu_speed_is_not_a_difference(demo_elf, renode, healthy, tmp_path, mips):
    sim = record(demo_elf, renode, tmp_path, f"cpu PerformanceInMips {mips}\n")
    res = Comparer(REGS, firmware=Firmware(demo_elf)).compare([healthy], sim)
    assert res.first is None and res.compared > 100


def test_versions_1_16_1_to_1_17_1(demo_elf, renode, tmp_path, capsys):
    """Renode replaced its STM32F4 I2C model between these two."""
    import os
    old = os.environ.get("RENODE_OLD")
    if not old or (R.version(old), R.version(renode)) != ("1.16.1", "1.17.1"):
        pytest.skip("set RENODE_OLD to Renode 1.16.1 and RENODE to 1.17.1")
    from fdiv import cli
    assert cli.main(["versions", str(demo_elf), "--old", old, "--new", renode, "--platform",
                     PLATFORM, "--setup", f"{DEMO}/codec.resc", "--offline"]) == 1
    out = capsys.readouterr().out
    assert "BUSY: 1.16.1 0, 1.17.1 1" in out
    changed = out[out.index("All registers whose values changed"):]
    assert "ACK" in changed and "RCC" not in changed and "GPIO" not in changed


def test_versions_same_version_has_no_difference(demo_elf, renode, capsys):
    from fdiv import cli
    assert cli.main(["versions", str(demo_elf), "--old", renode, "--new", renode, "--platform",
                     PLATFORM, "--setup", f"{DEMO}/codec.resc", "--offline"]) == 0
    assert capsys.readouterr().out.startswith("No difference")

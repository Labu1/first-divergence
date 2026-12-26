import pytest
from fdiv.compare import Comparer
from fdiv.errors import FdivError
from fdiv.regs import Registers
from fdiv.rules import Rules
from fdiv.trace import Access, Repeat, Trace

SR1, DR, CR1, SR2 = 0x40005414, 0x40005410, 0x40005400, 0x40005418


def R(addr, value, pc=None, exc=0):
    return Access(False, 4, addr, value, pc or addr & 0xFFFF, exc)


def W(addr, value, pc=None, exc=0):
    return Access(True, 4, addr, value, pc or addr & 0xFFFF, exc)


def T(*items, end="done"):
    return Trace(list(items), {"end": end})


def cmp(board, sim, rules=None):
    boards = board if isinstance(board, list) else [board]
    return Comparer(rules=rules).compare(boards, sim)


def test_equal():
    t = T(W(CR1, 1), R(SR1, 1), W(DR, 5))
    r = cmp(t, t)
    assert r.first is None and r.compared == 3


def test_first_value_difference():
    d = cmp(T(W(CR1, 1), R(SR1, 1), R(DR, 5)), T(W(CR1, 1), R(SR1, 3), R(DR, 6))).first
    assert (d.kind, d.step, d.board.acc.value, d.sim.acc.value) == ("read", 1, 1, 3)


def test_different_waiting_time_is_not_a_difference():
    board = T(W(CR1, 1), R(SR1, 0), Repeat(1, 5000), R(SR1, 1), W(DR, 5))
    r = cmp(board, T(W(CR1, 1), R(SR1, 1), W(DR, 5)))
    assert r.first is None
    assert r.board[0][1].polls == 5001


def test_wait_loop_over_two_places_leaving_in_the_middle():
    a0, b0, a1 = R(SR1, 0, 0x10), R(SR1, 0, 0x20), R(SR1, 1, 0x10)
    assert cmp(T(W(CR1, 1), a0, b0, a0, b0, a1, W(DR, 1)),
               T(W(CR1, 1), a1, W(DR, 1))).first is None


def test_data_register_reads_are_never_collapsed():
    """Four equal bytes are not one byte."""
    d = cmp(T(R(DR, 0xFF), Repeat(1, 3), W(CR1, 0)), T(R(DR, 0xFF), W(CR1, 0))).first
    assert (d.kind, d.step) == ("path", 1)


def test_status_and_data_loop_keeps_every_byte():
    loop = [R(SR1, 0x40), R(DR, 7)]
    r = cmp(T(*loop, Repeat(2, 3)), T(*loop, Repeat(2, 3)))
    assert r.compared == 8


def test_path():
    d = cmp(T(W(CR1, 1), W(DR, 1)), T(W(CR1, 1), R(SR2, 0))).first
    assert d.kind == "path" and d.step == 1


def test_same_register_from_other_code_is_a_path_difference():
    assert cmp(T(W(CR1, 1, 0x10)), T(W(CR1, 1, 0x20))).first.kind == "path"


def test_simulator_stuck_in_wait():
    d = cmp(T(W(CR1, 1), R(SR1, 0), R(SR1, 1), W(DR, 1)),
            T(W(CR1, 1), R(SR1, 0), Repeat(1, 9999), end="timeout")).first
    assert d.kind == "sim-stuck" and d.sim.polls == 9999


def test_board_stuck_in_wait():
    d = cmp(T(R(SR1, 0), Repeat(1, 99), end="timeout"), T(R(SR1, 1), W(DR, 1))).first
    assert d.kind == "board-stuck"


def test_simulator_stops():
    d = cmp(T(W(CR1, 1), W(DR, 1)), T(W(CR1, 1), end="timeout")).first
    assert d.kind == "sim-stopped"


def test_full_buffer_is_not_a_difference():
    r = cmp(T(W(CR1, 1), W(DR, 1)), T(W(CR1, 1), end="full"))
    assert r.first is None and "--skip" in r.notes[0]


def test_interrupt_may_land_anywhere():
    i = [R(SR1, 1, exc=44), W(SR1, 0, exc=44)]
    assert cmp(T(W(CR1, 1), *i, W(DR, 1)), T(W(CR1, 1), W(DR, 1), *i)).first is None


def test_interrupt_inside_a_wait_loop():
    assert cmp(T(R(SR1, 0), R(SR2, 1, exc=44), R(SR1, 0), R(SR1, 1)),
               T(R(SR1, 1), R(SR2, 1, exc=44))).first is None


def test_missing_interrupt_comes_before_its_consequence():
    r = cmp(T(W(CR1, 1), R(SR1, 1, exc=44), W(DR, 1)), T(W(CR1, 1), end="timeout"))
    assert [d.kind for d in r.divergences] == ["sim-no-irq", "sim-stopped"]
    assert r.first.exc == 44


def test_extra_interrupt():
    assert cmp(T(W(CR1, 1), W(DR, 1)),
               T(W(CR1, 1), R(SR1, 1, exc=44), W(DR, 1))).first.kind == "board-no-irq"


def test_interrupt_not_reached_yet_is_not_missing():
    r = cmp(T(W(CR1, 1), W(DR, 1), R(SR1, 1, exc=44)), T(W(CR1, 1), end="full"))
    assert r.first is None


def test_interrupt_count_is_only_a_note():
    i = [R(SR1, 1, exc=44), W(SR1, 0, exc=44)]
    r = cmp(T(W(CR1, 1), *i, *i), T(W(CR1, 1), *i))
    assert r.first is None and "interrupt 28" in r.notes[0]


def test_bits_that_vary_on_the_board_are_masked():
    runs = [T(R(SR1, v), W(DR, 1)) for v in (0x10, 0x11, 0x13)]
    assert cmp(runs, T(R(SR1, 0x12), W(DR, 1))).first is None
    assert cmp(runs, T(R(SR1, 0x32), W(DR, 1))).first.step == 0


def test_board_runs_that_split_limit_the_comparison():
    r = cmp([T(W(CR1, 1), W(DR, 1)), T(W(CR1, 1), W(SR1, 1))], T(W(CR1, 1), W(SR2, 9)))
    assert r.first is None and "different paths" in r.notes[0]


def test_collect_lists_later_changes_until_the_paths_split():
    a = T(R(CR1, 1), R(SR2, 1), R(DR, 4), W(CR1, 0), R(DR, 1))
    b = T(R(CR1, 3), R(SR2, 1), R(DR, 5), W(SR2, 0), R(DR, 2))
    r = Comparer(collect=True).compare([a], b)
    assert r.first.step == 0 and [c[1] for c in r.changes] == [0, 2]
    assert "from step 4" in r.notes[0]
    assert cmp(a, b).changes == []


def test_nothing_in_common_is_an_error():
    with pytest.raises(FdivError):
        cmp(T(), T())


# -- rules ------------------------------------------------------------------
def rules(tmp_path, text):
    p = tmp_path / "r.yaml"
    p.write_text(text)
    return Rules.load(p, Registers.builtin())


def test_rule_hides_only_its_bits(tmp_path):
    text = "ignore: [{register: I2C1.CR1, bits: 10, reason: not modelled}]"
    r = cmp(T(R(CR1, 0x401)), T(R(CR1, 1)), rules(tmp_path, text))
    assert r.first is None and r.rules.rules[0].hits == 1
    assert cmp(T(R(CR1, 0x401)), T(R(CR1, 0)), rules(tmp_path, text)).first


def test_rule_drops_accesses_and_interrupts(tmp_path):
    text = """
ignore:
  - {peripheral: I2C1, access: true, reason: a}
  - {interrupt: 28, reason: b}
"""
    other = 0x40004404
    r = cmp(T(W(other, 1), R(SR1, 1), R(other, 1, exc=44)), T(W(other, 1)), rules(tmp_path, text))
    assert r.first is None and [x.hits for x in r.rules.rules] == [1, 1]


def test_extra_data_register(tmp_path):
    idr = 0x40020010
    t = T(R(idr, 1), Repeat(1, 3), W(CR1, 1)), T(R(idr, 1), W(CR1, 1))
    assert cmp(*t).first is None
    assert cmp(*t, rules(tmp_path, "data_registers: [GPIOA.IDR]")).first


@pytest.mark.parametrize("text", [
    "ignore: [{register: I2C1.CR1}]", "ignore: [{register: NOPE.X, reason: r}]",
    "ignore: [{register: I2C1.CR1, bits: 40, reason: r}]", "ignore: [{reason: r}]",
    "ignore: [{register: I2C1.CR1, bit: 4, reason: r}]", "hide: []", "- a", "a: [",
    "ignore: [{peripheral: NOPE, reason: r}]"])
def test_bad_rules_are_reported(tmp_path, text):
    with pytest.raises(FdivError):
        rules(tmp_path, text)


# -- register names -----------------------------------------------------------
SVD = """<device><peripherals>
<peripheral><name>U1</name><baseAddress>0x40010000</baseAddress><registers>
 <register><name>SR</name><addressOffset>0x0</addressOffset><fields>
  <field><name>RDY</name><bitOffset>1</bitOffset><bitWidth>1</bitWidth></field>
  <field><name>MODE</name><bitRange>[7:4]</bitRange></field></fields></register>
 <register><dim>2</dim><dimIncrement>4</dimIncrement><name>BUF%s</name>
  <addressOffset>0x10</addressOffset></register></registers></peripheral>
<peripheral derivedFrom="U1"><name>U2</name><baseAddress>0x40020000</baseAddress></peripheral>
</peripherals></device>"""


def test_svd(tmp_path):
    p = tmp_path / "x.svd"
    p.write_text(SVD)
    r = Registers.svd(p)
    assert r.name(0x40010014) == "U1.BUF1" and r.name(0x40020000) == "U2.SR"
    assert r.name(0x40010002) == "U1.SR+2" and r.name(0x40050000) == "0x40050000"
    assert r.explain(0x40010000, 0x32, 0x51) == [("RDY", 1, 0), ("MODE", 3, 5), ("bit 0", 0, 1)]


def test_uart_names_and_bits():
    r = Registers.builtin()
    assert r.name(0x40004C00) == "UART4.SR"
    assert r.explain(0x40004C00, 0x80, 0) == [("TXE", 1, 0)]


# -- command line -------------------------------------------------------------
def cli(tmp_path, board, sim, *extra):
    from fdiv import cli, trace
    trace.save(board, tmp_path / "b.trace")
    trace.save(sim, tmp_path / "s.trace")
    return cli.main(["compare", "--board", str(tmp_path / "b.trace"), "--sim",
                     str(tmp_path / "s.trace"), *extra])


def test_exit_codes(tmp_path, capsys):
    import json
    good, bad = T(W(CR1, 1), R(SR1, 1)), T(W(CR1, 1), R(SR1, 3))
    assert cli(tmp_path, good, good) == 0
    assert cli(tmp_path, good, bad, "--json") == 1
    out = capsys.readouterr().out
    doc = json.loads(out[out.index("{"):])
    assert doc["divergences"][0]["board"]["register"] == "I2C1.SR1"
    good.meta["elf_sha256"], bad.meta["elf_sha256"] = "a", "b"
    assert cli(tmp_path, good, bad) == 2
    assert "different firmware builds" in capsys.readouterr().err
    assert cli(tmp_path, good, bad, "--allow-different-elf") == 1


def test_versions_uses_the_version_names(tmp_path, capsys, monkeypatch):
    import json
    import types
    from fdiv import cli, renode
    fake = {"o": R(SR2, 5), "n": R(SR2, 7)}

    def record(fw, platform, *, renode, **kw):
        t = T(fake[renode], W(DR, 1))
        t.meta["renode"] = {"o": "1.0.0", "n": "2.0.0"}[renode]
        return t
    monkeypatch.setattr(renode, "record", record)
    monkeypatch.setattr(cli, "Firmware", lambda p: types.SimpleNamespace(
        resolve=lambda pcs: None, frames=lambda pc: (), where=lambda pc: "main.c:1"))
    args = ["versions", "x.elf", "--old", "o", "--new", "n", "--platform", "p"]
    assert cli.main([*args, "--save", str(tmp_path / "v")]) == 1
    out = capsys.readouterr().out
    assert "BUSY: 1.0.0 0, 2.0.0 1" in out and "board" not in out and "simulator" not in out
    assert (tmp_path / "v.old.trace").exists() and (tmp_path / "v.new.trace").exists()
    assert cli.main([*args, "--json"]) == 1
    doc = json.loads(capsys.readouterr().out)
    assert (doc["old"], doc["divergences"][0]["new"]["value"]) == ("1.0.0", "0x00000007")
    fake["n"] = fake["o"]
    assert cli.main(args) == 0


def test_shipped_rules_file_is_valid():
    import pathlib
    p = pathlib.Path(__file__).parent.parent / "examples/f407-discovery/known-differences.yaml"
    assert len(Rules.load(p, Registers.builtin()).rules) == 3

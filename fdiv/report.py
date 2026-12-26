"""Turn a comparison into something a person can act on."""
from __future__ import annotations

from .compare import Divergence, Result, Step, stream_name

HEADLINE = {
    "read": "the same register read returned a different value",
    "write": "the program wrote a different value to the same register",
    "path": "the program took a different path",
    "sim-stuck": "the simulator never leaves this wait loop",
    "board-stuck": "the board never leaves this wait loop",
    "sim-no-irq": "the simulator never raised this interrupt",
    "board-no-irq": "the simulator raised an interrupt the board did not",
    "sim-stopped": "the simulator made no further accesses",
    "board-stopped": "the board made no further accesses",
}
HINT = {
    "write": "The value was computed from something not recorded: RAM, DMA, a core "
             "register or an uninstrumented library.",
    "path": "All recorded values matched up to here, so the branch depended on something "
            "not recorded: DMA, a core register such as SysTick, or an uninstrumented library.",
}


class Reporter:
    def __init__(self, regs, firmware=None):
        self.regs, self.fw = regs, firmware

    def where(self, pc):
        return self.fw.where(pc) if self.fw else f"pc 0x{pc:08X} (no --elf given)"

    def access(self, s: Step | None) -> str:
        if s is None:
            return "(nothing)"
        a = s.acc
        t = f"{'write' if a.write else 'read '} {self.regs.name(a.addr):<14} " \
            f"0x{a.value:0{a.size * 2}X}"
        return t + (f"  after {s.polls} waits" if s.polls else "")

    def text(self, r: Result, before=6, after=3) -> str:
        out = []
        d = r.first
        if d is None:
            out.append(f"No difference in {r.compared} compared steps.")
        else:
            out += self._main(r, d, before, after)
            if len(r.divergences) > 1:
                out += ["", "Also different, later:"]
                out += [f"  {stream_name(o.exc)}, step {o.step + 1}: {HEADLINE[o.kind]}, "
                        f"{self.where((o.board or o.sim).acc.pc)}" for o in r.divergences[1:]]
        used = [x for x in (r.rules.rules if r.rules else ()) if x.hits]
        if used:
            out += ["", "Hidden by your rules:"]
            out += [f"  {x.label}: {x.hits} time(s). {x.reason}" for x in used]
        if r.masks:
            out += ["", f"{len(r.masks)} step(s) have bits that vary between board runs; "
                        "those bits were not compared."]
        out += [""] * bool(r.notes) + [f"Note: {n}" for n in r.notes]
        return "\n".join(out) + "\n"

    def _main(self, r: Result, d: Divergence, before, after):
        s = d.board or d.sim
        out = [f"FIRST DIFFERENCE: {HEADLINE[d.kind]}",
               f"  where      {self.where(s.acc.pc)}",
               f"  register   {self.regs.name(s.acc.addr)} (0x{s.acc.addr:08X})"]
        if d.exc or r.board.keys() | r.sim.keys() != {0}:
            out.append(f"  context    {stream_name(d.exc)}")
        out += [f"  step       {d.step + 1}",
                f"  board      {self.access(d.board)}",
                f"  simulator  {self.access(d.sim)}"]
        if d.board and d.sim and d.board.acc.addr == d.sim.acc.addr:
            mask = ~r.masks.get((d.exc, d.step), 0)
            for name, a, b in self.regs.explain(
                    d.board.acc.addr, d.board.acc.value & mask, d.sim.acc.value & mask):
                out.append(f"             {name}: board {a}, simulator {b}")
        if d.kind == "path":
            out.append(f"  sim is at  {self.where(d.sim.acc.pc)}")
        if d.kind in HINT:
            out += ["", HINT[d.kind]]
        bs, ss = r.board.get(d.exc, []), r.sim.get(d.exc, [])
        out += ["", f"  {'step':>6}  {'board':<46}simulator"]
        for i in range(max(0, d.step - before), min(d.step + after + 1, max(len(bs), len(ss)))):
            b = bs[i] if i < len(bs) else None
            s = ss[i] if i < len(ss) else None
            mark = ">" if i == d.step else " "
            out.append(f"{mark} {i + 1:>6}  {self.access(b):<46}{self.access(s)}")
        return out

    def json(self, r: Result) -> dict:
        def step(s):
            return s and dict(
                direction="write" if s.acc.write else "read", size=s.acc.size,
                address=f"0x{s.acc.addr:08X}", register=self.regs.name(s.acc.addr),
                value=f"0x{s.acc.value:0{s.acc.size * 2}X}", pc=f"0x{s.acc.pc:08X}",
                where=self.where(s.acc.pc), waits=s.polls, index=s.index)
        return dict(
            equal=r.first is None, compared_steps=r.compared, notes=r.notes,
            divergences=[dict(kind=d.kind, meaning=HEADLINE[d.kind],
                              context=stream_name(d.exc), step=d.step + 1,
                              board=step(d.board), simulator=step(d.sim))
                         for d in r.divergences],
            hidden=[dict(rule=x.label, reason=x.reason, hits=x.hits)
                    for x in (r.rules.rules if r.rules else ()) if x.hits])

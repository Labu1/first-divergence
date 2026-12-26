"""Find the first step where two traces stop agreeing.

Traces are matched by ORDER, never by time: simulated time is not real time.

1. Split each trace by exception number. An interrupt may land between any two
   main-program accesses, so mixing them would make every run look different.
2. Collapse waiting. If a run of plain reads comes back to a read it already
   did (same register, same source position), everything since then was one more
   turn of a wait loop and is dropped. What remains is the value that ended the
   wait. Data registers and writes are never dropped.
3. Mask bits that differ between several recordings of the same board.
4. Walk both sides together; the first disagreement is the answer.
"""
from __future__ import annotations

from collections import deque
from dataclasses import dataclass, field

from .errors import FdivError
from .regs import Registers
from .rules import Rules
from .trace import Access, Repeat, Trace

MAX_EXPAND = 5_000_000


@dataclass(slots=True)
class Step:
    acc: Access
    polls: int = 0   # dropped wait reads before this one
    tpos: int = 0    # main-program steps that came before it
    index: int = 0   # position in the full recording


@dataclass
class Divergence:
    kind: str
    exc: int
    step: int
    order: float
    board: Step | None
    sim: Step | None
    text: str = ""


@dataclass
class Result:
    divergences: list = field(default_factory=list)
    notes: list = field(default_factory=list)
    compared: int = 0
    board: dict = field(default_factory=dict)  # exc -> [Step]
    sim: dict = field(default_factory=dict)
    masks: dict = field(default_factory=dict)  # (exc, step) -> unstable bits
    rules: Rules | None = None
    changes: list = field(default_factory=list)  # every value difference, see Comparer

    @property
    def first(self):
        return self.divergences[0] if self.divergences else None


class Comparer:
    """names: what to call the two sides in notes.
    collect: also list value differences after the first one, for as long as both
    sides keep running the same code."""

    def __init__(self, regs: Registers | None = None, rules: Rules | None = None,
                 firmware=None, by_address_only: bool = False,
                 names=("the board", "the simulator"), collect: bool = False):
        self.names, self.collect = names, collect
        self.regs = regs or Registers.builtin()
        self.rules = rules or Rules()
        self.fw = firmware
        self.loose = by_address_only
        self._data: dict[int, bool] = {}

    # -- preparing ---------------------------------------------------------
    def _is_data(self, addr):
        if addr not in self._data:
            self._data[addr] = addr in self.rules.data_addrs or self.regs.is_data(addr)
        return self._data[addr]

    def _site(self, pc):
        if self.loose:
            return None
        return (self.fw.frames(pc) if self.fw else None) or pc

    def _key(self, a: Access):
        return a.write, a.size, a.addr, self._site(a.pc)

    def streams(self, trace: Trace) -> dict[int, list[Step]]:
        if self.fw and not self.loose:
            self.fw.resolve({i.pc for i in trace.items if isinstance(i, Access)})
        out: dict[int, list[Step]] = {0: []}
        runs: dict[int, dict] = {}
        index = 0

        def feed(a: Access, extra=0):
            nonlocal index
            idx, index = index, index + 1 + extra
            if self.rules.drops(a):
                return
            steps = out.setdefault(a.exc, [])
            run = runs.setdefault(a.exc, {})
            polls = 0
            if a.write or self._is_data(a.addr):
                run.clear()
            else:
                key = self._key(a)
                at = run.get(key)
                if at is not None:
                    polls = sum(s.polls + 1 for s in steps[at:]) + extra
                    del steps[at:]
                    for k in [k for k, v in run.items() if v >= at]:
                        del run[k]
                run[key] = len(steps)
            steps.append(Step(a, polls, len(out[0]), idx + extra))

        last: deque[Access] = deque(maxlen=64)
        for item in trace.items:
            if isinstance(item, Access):
                last.append(item)
                feed(item)
                continue
            if item.period > len(last):
                raise FdivError("trace has a repeat with nothing before it")
            block = list(last)[-item.period:]
            waiting = all(not a.write and not self._is_data(a.addr) for a in block) \
                and len({a.exc for a in block}) == 1
            if waiting:  # one more turn leaves the same steps as a million
                for n, a in enumerate(block):
                    feed(a, extra=(item.times - 1) * item.period if n == 0 else 0)
            else:
                if index + item.period * item.times > MAX_EXPAND:
                    raise FdivError("trace expands to too many accesses")
                for _ in range(item.times):
                    for a in block:
                        feed(a)
        return out

    # -- comparing ---------------------------------------------------------
    def compare(self, boards: list[Trace], sim: Trace) -> Result:
        res = Result(rules=self.rules)
        all_streams = [self.streams(b) for b in boards]
        res.board, res.sim = all_streams[0], self.streams(sim)
        limits = self._baseline(all_streams, res)

        for exc in sorted(res.board.keys() | res.sim.keys()):
            d = self._stream(exc, boards[0], sim, limits.get(exc), res)
            if d:
                res.divergences.append(d)
        res.divergences.sort(key=lambda d: d.order)
        if not res.compared and not res.divergences:
            raise FdivError("nothing to compare: the traces share no steps")
        return res

    def _baseline(self, all_streams, res):
        """Learn from repeated board runs which bits simply vary."""
        limits = {}
        first = all_streams[0]
        for n, other in enumerate(all_streams[1:], 2):
            for exc, steps in first.items():
                theirs = other.get(exc, [])
                for i, (a, b) in enumerate(zip(steps, theirs)):
                    if self._key(a.acc) != self._key(b.acc):
                        limits[exc] = min(i, limits.get(exc, i))
                        res.notes.append(
                            f"board runs 1 and {n} take different paths in "
                            f"{stream_name(exc)} at step {i + 1}; compared only up to there")
                        break
                    diff = a.acc.value ^ b.acc.value
                    if diff:
                        res.masks[exc, i] = res.masks.get((exc, i), 0) | diff
                else:
                    if len(steps) != len(theirs):
                        i = min(len(steps), len(theirs))
                        limits[exc] = min(i, limits.get(exc, i))
        return limits

    def _stream(self, exc, bt: Trace, st: Trace, limit, res) -> Divergence | None:
        bs, ss = res.board.get(exc, []), res.sim.get(exc, [])
        n = min(len(bs), len(ss))
        if limit is not None:
            n = min(n, limit)
        found = None
        for i in range(n):
            b, s = bs[i], ss[i]
            order = i if exc == 0 else b.tpos - 0.5
            if self._key(b.acc) != self._key(s.acc):
                if found:
                    res.notes.append(
                        f"{stream_name(exc)}: from step {i + 1} the two sides run different "
                        "code, so nothing after that was compared")
                return found or Divergence("path", exc, i, order, b, s)
            diff = (b.acc.value ^ s.acc.value) & ~res.masks.get((exc, i), 0)
            if diff and self.rules.hide(b.acc.addr, diff):
                kind = "write" if b.acc.write else "read"
                if not b.acc.write:
                    # Still in the wait loop when recording stopped?
                    if s.polls and i == len(ss) - 1 and st.end != "done":
                        kind = "sim-stuck"
                    elif b.polls and i == len(bs) - 1 and bt.end != "done":
                        kind = "board-stuck"
                found = found or Divergence(kind, exc, i, order, b, s)
                if not self.collect:
                    return found
                res.changes.append((exc, i, b, s))
            res.compared += 1
        if found:
            return found
        if limit is not None and n == limit:
            return None
        return self._tail(exc, bs, ss, bt, st, n, res)

    def _tail(self, exc, bs, ss, bt, st, n, res):
        if len(bs) == len(ss):
            return None
        sim_short = len(ss) < len(bs)
        long, short = (bs, ss) if sim_short else (ss, bs)
        short_trace, side = (st, "sim") if sim_short else (bt, "board")
        extra = long[n]
        pair = (extra, None) if sim_short else (None, extra)
        if exc:
            if short:
                res.notes.append(
                    f"{stream_name(exc)}: {len(bs)} steps in {self.names[0]}, {len(ss)} in "
                    f"{self.names[1]} (normal for timers; not treated as a difference)")
                return None
            # Did the other side even get far enough to see this interrupt?
            reached = len((res.sim if sim_short else res.board)[0])
            if reached < extra.tpos or (reached == extra.tpos and short_trace.end == "full"):
                return None
            return Divergence(f"{side}-no-irq", exc, 0, extra.tpos - 0.5, *pair)
        if short_trace.end == "full":
            res.notes.append(f"the recording of {self.names[sim_short]} "
                             f"filled its buffer after {n} steps; use --skip to look further")
            return None
        return Divergence(f"{side}-stopped", exc, n, n, *pair)


def stream_name(exc: int) -> str:
    if exc == 0:
        return "main program"
    core = {2: "NMI", 3: "HardFault", 4: "MemManage", 5: "BusFault", 6: "UsageFault",
            11: "SVCall", 14: "PendSV", 15: "SysTick"}
    return core.get(exc, f"interrupt {exc - 16}")

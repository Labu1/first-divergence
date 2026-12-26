"""Command line. Exit code: 0 no difference, 1 difference found, 2 error."""
from __future__ import annotations

import argparse
import json
import os
import sys

from . import __version__, trace as T
from .compare import Comparer
from .elf import Firmware
from .errors import FdivError
from .regs import Registers
from .report import Reporter
from .rules import Rules


def main(argv=None) -> int:
    args = _parser().parse_args(argv)
    try:
        return args.run(args)
    except FdivError as e:
        print(f"fdiv: error: {e}", file=sys.stderr)
        return 2
    except BrokenPipeError:
        os.dup2(os.open(os.devnull, os.O_WRONLY), sys.stdout.fileno())
        return 0


def _parser():
    p = argparse.ArgumentParser(prog="fdiv", description=__doc__)
    p.add_argument("--version", action="version", version=__version__)
    sub = p.add_subparsers(required=True, metavar="COMMAND")

    s = sub.add_parser("sim", help="record a run in Renode")
    s.add_argument("elf")
    s.add_argument("--platform", required=True,
                   help=".repl file, or a path inside Renode such as "
                        "platforms/boards/stm32f4_discovery.repl")
    s.add_argument("--setup", help=".resc run after the platform is loaded (sensors, inputs)")
    s.add_argument("--time", type=float, default=1.0, help="virtual seconds to run (default 1)")
    s.add_argument("--skip", type=_count, default=0, help="do not store the first N accesses")
    s.add_argument("--renode", help="path to the renode executable")
    s.add_argument("--offline", action="store_true",
                   help="do not let the platform file download an SVD")
    s.add_argument("--verbose", action="store_true", help="print Renode's own output")
    s.add_argument("-o", "--output", default="sim.trace")
    s.set_defaults(run=_sim)

    b = sub.add_parser("board", help="record runs on a real board")
    b.add_argument("elf")
    b.add_argument("--target", help="pyOCD target name, e.g. stm32f407vg")
    b.add_argument("--probe", help="debug probe id (see: pyocd list)")
    b.add_argument("--runs", type=_positive, default=3, help="recordings to take (default 3)")
    b.add_argument("--timeout", type=float, default=10.0, help="seconds per run (default 10)")
    b.add_argument("--skip", type=_count, default=0, help="do not store the first N accesses")
    b.add_argument("--no-flash", action="store_true", help="the firmware is already on the board")
    b.add_argument("-o", "--output", default="board",
                   help="file name prefix; writes PREFIX.1.trace, PREFIX.2.trace, ...")
    b.set_defaults(run=_board)

    v = sub.add_parser("versions", help="show what changed between two Renode versions")
    v.add_argument("elf")
    v.add_argument("--old", required=True, help="path to the old renode executable")
    v.add_argument("--new", required=True, help="path to the new renode executable")
    v.add_argument("--platform", required=True,
                   help=".repl file, or a path that exists inside both versions")
    v.add_argument("--setup", help=".resc run after the platform is loaded")
    v.add_argument("--time", type=float, default=1.0, help="virtual seconds to run (default 1)")
    v.add_argument("--skip", type=_count, default=0, help="do not store the first N accesses")
    v.add_argument("--offline", action="store_true",
                   help="do not let the platform file download an SVD")
    v.add_argument("--svd", help="CMSIS-SVD file for register and field names")
    v.add_argument("--rules", help="YAML file with accepted differences")
    v.add_argument("--save", metavar="PREFIX",
                   help="also write PREFIX.old.trace and PREFIX.new.trace")
    v.add_argument("--json", action="store_true")
    v.set_defaults(run=_versions)

    c = sub.add_parser("compare", help="find the first difference")
    c.add_argument("--board", nargs="+", required=True, metavar="TRACE",
                   help="one or more recordings of the same board run")
    c.add_argument("--sim", required=True, metavar="TRACE")
    c.add_argument("--elf", help="firmware, for source lines")
    c.add_argument("--svd", help="CMSIS-SVD file for register and field names")
    c.add_argument("--rules", help="YAML file with accepted differences")
    c.add_argument("--allow-different-elf", action="store_true",
                   help="compare traces from different builds, by register only")
    c.add_argument("--json", action="store_true")
    c.set_defaults(run=_compare)

    w = sub.add_parser("show", help="print a trace with register names and source lines")
    w.add_argument("trace")
    w.add_argument("--elf")
    w.add_argument("--svd")
    w.set_defaults(run=_show)
    return p


def _count(text):
    n = int(text, 0)
    if n < 0:
        raise argparse.ArgumentTypeError("must not be negative")
    return n


def _positive(text):
    n = int(text)
    if n < 1:
        raise argparse.ArgumentTypeError("must be at least 1")
    return n


def _saved(trace, path):
    T.save(trace, path)
    m = trace.meta
    state = {"done": "scenario finished", "full": "buffer full, use --skip to look further",
             "timeout": "time ran out before fdiv_done()"}[trace.end]
    print(f"{path}: {trace.total()} accesses in {m['used']} of {m['capacity']} records, {state}")


def _sim(a):
    from . import renode
    _saved(renode.record(Firmware(a.elf), a.platform, setup=a.setup, seconds=a.time,
                         skip=a.skip, renode=a.renode, offline=a.offline,
                         verbose=a.verbose), a.output)
    return 0


def _versions(a):
    from . import renode
    fw, regs = Firmware(a.elf), _regs(a)
    rules = Rules.load(a.rules, regs) if a.rules else Rules()
    traces = [renode.record(fw, a.platform, setup=a.setup, seconds=a.time, skip=a.skip,
                            renode=exe, offline=a.offline) for exe in (a.old, a.new)]
    if a.save:
        for t, side in zip(traces, ("old", "new")):
            T.save(t, f"{a.save}.{side}.trace")
    short = tuple(t.meta["renode"] for t in traces)
    if short[0] == short[1]:  # two builds of one release
        short = (f"{short[0]} old", f"{short[1]} new")
    names = tuple(f"Renode {s}" for s in short)
    res = Comparer(regs, rules, fw, names=names, collect=True).compare(traces[:1], traces[1])
    rep = Reporter(regs, fw, names=names, short=short, keys=("old", "new"))
    if a.json:
        print(json.dumps(dict(old=short[0], new=short[1], **rep.json(res)), indent=2))
    else:
        print(rep.text(res), end="")
    return 1 if res.first else 0


def _board(a):
    from . import board
    traces = board.record(Firmware(a.elf), target=a.target, probe=a.probe, runs=a.runs,
                          timeout=a.timeout, skip=a.skip, flash=not a.no_flash)
    for n, t in enumerate(traces, 1):
        _saved(t, f"{a.output}.{n}.trace")
    return 0


def _regs(a):
    return Registers.svd(a.svd) if a.svd else Registers.builtin()


def _compare(a):
    boards, sim = [T.load(p) for p in a.board], T.load(a.sim)
    fw = Firmware(a.elf) if a.elf else None
    builds = {t.meta.get("elf_sha256") for t in (*boards, sim)} - {None}
    if len(builds) > 1 and not a.allow_different_elf:
        raise FdivError("the traces come from different firmware builds. Record again, or "
                        "use --allow-different-elf")
    if fw and builds and fw.sha256 not in builds:
        raise FdivError(f"{a.elf} is not the build these traces were recorded with")
    if len({t.meta.get("skip", 0) for t in (*boards, sim)}) > 1:
        raise FdivError("the traces were recorded with different --skip values")
    regs = _regs(a)
    rules = Rules.load(a.rules, regs) if a.rules else Rules()
    res = Comparer(regs, rules, fw, by_address_only=len(builds) > 1).compare(boards, sim)
    rep = Reporter(regs, fw)
    print(json.dumps(rep.json(res), indent=2) if a.json else rep.text(res),
          end="\n" if a.json else "")
    return 1 if res.first else 0


def _show(a):
    t = T.load(a.trace)
    fw, regs = Firmware(a.elf) if a.elf else None, _regs(a)
    if fw:
        fw.resolve({i.pc for i in t.items if isinstance(i, T.Access)})
    for i in t.items:
        if isinstance(i, T.Repeat):
            print(f"      ... last {i.period} repeated {i.times} more times")
            continue
        print(f"{'irq ' + str(i.exc - 16) if i.exc > 15 else '':>7} "
              f"{'write' if i.write else 'read '} {regs.name(i.addr):<14} "
              f"0x{i.value:0{i.size * 2}X}".ljust(48)
              + (fw.where(i.pc) if fw else f"0x{i.pc:08X}"))
    return 0


if __name__ == "__main__":
    sys.exit(main())

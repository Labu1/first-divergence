"""Known, accepted differences. Every rule must say why it exists."""
from __future__ import annotations

from dataclasses import dataclass, field

import yaml

from .errors import FdivError


@dataclass
class Rule:
    reason: str
    label: str
    addrs: frozenset = frozenset()
    mask: int = 0xFFFFFFFF
    whole_access: bool = False
    interrupt: int | None = None
    hits: int = 0


@dataclass
class Rules:
    rules: list = field(default_factory=list)
    data_addrs: set = field(default_factory=set)

    @classmethod
    def load(cls, path, regs) -> "Rules":
        try:
            with open(path, encoding="utf-8") as f:
                doc = yaml.safe_load(f) or {}
        except (OSError, yaml.YAMLError) as e:
            raise FdivError(f"cannot read rules file {path}: {e}") from e
        if not isinstance(doc, dict):
            raise FdivError(f"{path}: expected a mapping at the top level")
        _known(doc, {"ignore", "data_registers"}, path)
        out = cls()
        for r in doc.get("data_registers") or ():
            out.data_addrs.add(_addr(r, regs, path))
        for n, r in enumerate(doc.get("ignore") or (), 1):
            where = f"{path}: rule {n}"
            if not isinstance(r, dict):
                raise FdivError(f"{where}: expected a mapping")
            _known(r, {"register", "peripheral", "interrupt", "bits", "access",
                       "reason"}, where)
            reason = str(r.get("reason") or "").strip()
            if not reason:
                raise FdivError(f"{where}: 'reason' is required")
            kinds = [k for k in ("register", "peripheral", "interrupt") if k in r]
            if len(kinds) != 1:
                raise FdivError(f"{where}: give exactly one of register, "
                                "peripheral or interrupt")
            rule = Rule(reason, str(r[kinds[0]]))
            if kinds[0] == "interrupt":
                rule.interrupt = int(r["interrupt"]) + 16
                rule.label = f"interrupt {r['interrupt']}"
            elif kinds[0] == "register":
                rule.addrs = frozenset({_addr(r["register"], regs, where)})
            else:
                rule.addrs = frozenset(regs.peripheral(str(r["peripheral"])))
                if not rule.addrs:
                    raise FdivError(f"{where}: unknown peripheral {r['peripheral']!r}")
            rule.whole_access = bool(r.get("access", False))
            if "bits" in r:
                rule.mask = _bits(r["bits"], where)
            out.rules.append(rule)
        return out

    def drops(self, acc) -> bool:
        for r in self.rules:
            if (r.interrupt is not None and r.interrupt == acc.exc) or \
                    (r.whole_access and acc.addr in r.addrs):
                r.hits += 1
                return True
        return False

    def hide(self, addr: int, diff: int) -> int:
        """Remove accepted bits from a value difference."""
        for r in self.rules:
            if addr in r.addrs and not r.whole_access and diff & r.mask:
                r.hits += 1
                diff &= ~r.mask
        return diff


def _known(d, allowed, where):
    bad = set(d) - allowed
    if bad:
        raise FdivError(f"{where}: unknown key {sorted(map(str, bad))[0]!r}")


def _addr(name, regs, where) -> int:
    if isinstance(name, int):
        return name
    try:
        return int(str(name), 0)
    except ValueError:
        pass
    a = regs.address(str(name))
    if a is None:
        raise FdivError(f"{where}: unknown register {name!r}")
    return a


def _bits(spec, where) -> int:
    """5 | '8-15' | [0, '4-7']"""
    mask = 0
    for part in spec if isinstance(spec, list) else [spec]:
        try:
            lo, _, hi = str(part).partition("-")
            lo, hi = int(lo), int(hi or lo)
        except ValueError:
            raise FdivError(f"{where}: cannot read bits {spec!r}") from None
        if not 0 <= lo <= hi <= 31:
            raise FdivError(f"{where}: bits must be between 0 and 31")
        mask |= ((1 << (hi - lo + 1)) - 1) << lo
    return mask

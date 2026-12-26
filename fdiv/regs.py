"""Register names. A small built-in STM32F4 table, or any CMSIS-SVD file."""
from __future__ import annotations

import bisect
import xml.etree.ElementTree as ET

from .errors import FdivError

_GPIO = "MODER OTYPER OSPEEDR PUPDR IDR ODR BSRR LCKR AFRL AFRH".split()
_USART = "SR DR BRR CR1 CR2 CR3 GTPR".split()
_I2C = "CR1 CR2 OAR1 OAR2 DR SR1 SR2 CCR TRISE FLTR".split()
_SPI = "CR1 CR2 SR DR CRCPR RXCRCR TXCRCR I2SCFGR I2SPR".split()
_TIM = ("CR1 CR2 SMCR DIER SR EGR CCMR1 CCMR2 CCER CNT PSC ARR RCR CCR1 CCR2 "
        "CCR3 CCR4 BDTR DCR DMAR OR").split()
_RCC = ("CR PLLCFGR CFGR CIR AHB1RSTR AHB2RSTR AHB3RSTR - APB1RSTR APB2RSTR - - "
        "AHB1ENR AHB2ENR AHB3ENR - APB1ENR APB2ENR - - AHB1LPENR AHB2LPENR "
        "AHB3LPENR - APB1LPENR APB2LPENR - - BDCR CSR - - SSCGR PLLI2SCFGR").split()
_LAYOUT = {
    **{f"GPIO{c}": (0x40020000 + 0x400 * i, _GPIO) for i, c in enumerate("ABCDEFGHI")},
    "USART1": (0x40011000, _USART), "USART2": (0x40004400, _USART),
    "USART3": (0x40004800, _USART), "UART4": (0x40004C00, _USART),
    "UART5": (0x40005000, _USART), "USART6": (0x40011400, _USART),
    "I2C1": (0x40005400, _I2C), "I2C2": (0x40005800, _I2C), "I2C3": (0x40005C00, _I2C),
    "SPI1": (0x40013000, _SPI), "SPI2": (0x40003800, _SPI), "SPI3": (0x40003C00, _SPI),
    **{f"TIM{n}": (a, _TIM) for n, a in {
        1: 0x40010000, 2: 0x40000000, 3: 0x40000400, 4: 0x40000800, 5: 0x40000C00,
        6: 0x40001000, 7: 0x40001400, 8: 0x40010400, 9: 0x40014000, 10: 0x40014400,
        11: 0x40014800, 12: 0x40001800, 13: 0x40001C00, 14: 0x40002000}.items()},
    "RCC": (0x40023800, _RCC),
    "PWR": (0x40007000, ["CR", "CSR"]),
    "FLASH": (0x40023C00, "ACR KEYR OPTKEYR SR CR OPTCR".split()),
    "EXTI": (0x40013C00, "IMR EMR RTSR FTSR SWIER PR".split()),
    "SYSCFG": (0x40013800, "MEMRMP PMC EXTICR1 EXTICR2 EXTICR3 EXTICR4 - - CMPCR".split()),
    "RNG": (0x50060800, "CR SR DR".split()),
    "CRC": (0x40023000, "DR IDR CR".split()),
    "IWDG": (0x40003000, "KR PR RLR SR".split()),
}
_BITS = {
    ("I2C", "CR1"): {0: "PE", 1: "SMBUS", 8: "START", 9: "STOP", 10: "ACK", 11: "POS",
                     12: "PEC", 15: "SWRST"},
    ("I2C", "SR1"): {0: "SB", 1: "ADDR", 2: "BTF", 3: "ADD10", 4: "STOPF", 6: "RXNE",
                     7: "TXE", 8: "BERR", 9: "ARLO", 10: "AF", 11: "OVR"},
    ("I2C", "SR2"): {0: "MSL", 1: "BUSY", 2: "TRA"},
    ("USART", "SR"): {0: "PE", 1: "FE", 2: "NF", 3: "ORE", 4: "IDLE", 5: "RXNE",
                      6: "TC", 7: "TXE", 8: "LBD", 9: "CTS"},
    ("SPI", "SR"): {0: "RXNE", 1: "TXE", 4: "CRCERR", 5: "MODF", 6: "OVR", 7: "BSY"},
    ("TIM", "SR"): {0: "UIF", 1: "CC1IF", 2: "CC2IF", 3: "CC3IF", 4: "CC4IF", 6: "TIF"},
    ("RCC", "CR"): {0: "HSION", 1: "HSIRDY", 16: "HSEON", 17: "HSERDY", 24: "PLLON",
                    25: "PLLRDY"},
}
# Reading these takes data out of the peripheral, so a loop over them is a
# transfer, not a wait. Never collapsed.
DATA_REGISTERS = {"DR", "RDR", "RXDR", "FIFO"}


class Registers:
    def __init__(self):
        self._names: dict[int, str] = {}
        self._bits: dict[int, dict] = {}
        self._addrs: list[int] = []

    @classmethod
    def builtin(cls) -> "Registers":
        r = cls()
        for per, (base, names) in _LAYOUT.items():
            for i, n in enumerate(names):
                if n != "-":
                    r._names[base + 4 * i] = f"{per}.{n}"
                    kind = per.rstrip("0123456789").replace("UART", "USART") \
                        if per.startswith("UART") else per.rstrip("0123456789")
                    if (kind, n) in _BITS:
                        r._bits[base + 4 * i] = {(b, 1): f for b, f in _BITS[kind, n].items()}
        r._addrs = sorted(r._names)
        return r

    @classmethod
    def svd(cls, path) -> "Registers":
        try:
            root = ET.parse(path).getroot()
        except (OSError, ET.ParseError) as e:
            raise FdivError(f"cannot read SVD file {path}: {e}") from e
        r = cls()
        pers = {p.findtext("name"): p for p in root.iter("peripheral")}
        for name, p in pers.items():
            base = _int(p.findtext("baseAddress"))
            src, seen = p, set()
            while src is not None and src.find("registers") is None:
                parent = src.get("derivedFrom")
                src = None if parent in seen else pers.get(parent)
                seen.add(parent)
            if src is None:
                continue
            for off, rname, fields in _svd_regs(src.find("registers"), 0, ""):
                # Overlapping views of one register (CCMR1_Input/_Output): keep first.
                r._names.setdefault(base + off, f"{name}.{rname}")
                r._bits.setdefault(base + off, fields)
        r._addrs = sorted(r._names)
        return r

    def name(self, addr: int) -> str:
        if addr in self._names:
            return self._names[addr]
        i = bisect.bisect_right(self._addrs, addr) - 1
        if i >= 0 and addr - self._addrs[i] < 4:
            return f"{self._names[self._addrs[i]]}+{addr - self._addrs[i]}"
        return f"0x{addr:08X}"

    def address(self, name: str):
        want = name.upper()
        return next((a for a, n in self._names.items() if n.upper() == want), None)

    def peripheral(self, name: str) -> set[int]:
        want = name.upper() + "."
        return {a for a, n in self._names.items() if n.upper().startswith(want)}

    def is_data(self, addr: int) -> bool:
        base = self.name(addr).split("+")[0]
        return base.rpartition(".")[2].upper() in DATA_REGISTERS

    def explain(self, addr: int, a: int, b: int) -> list[tuple[str, int, int]]:
        """Fields whose value differs: (name, value in a, value in b)."""
        out, left = [], a ^ b
        for (lo, width), name in sorted(self._bits.get(addr, {}).items()):
            m = ((1 << width) - 1) << lo
            if (a ^ b) & m:
                out.append((name, (a & m) >> lo, (b & m) >> lo))
                left &= ~m
        out += [(f"bit {i}", a >> i & 1, b >> i & 1) for i in range(32) if left >> i & 1]
        return out


def _int(text) -> int:
    text = text.strip().lower()
    return int(text[1:].replace("x", "0"), 2) if text.startswith("#") else int(text, 0)


def _svd_regs(node, base, prefix):
    for el in node:
        if el.tag not in ("register", "cluster"):
            continue
        dim = _int(el.findtext("dim") or "1")
        inc = _int(el.findtext("dimIncrement") or "0")
        idx = _dim_index(el.findtext("dimIndex"), dim)
        for i in range(dim):
            name = (el.findtext("name") or "?").replace("[%s]", idx[i]).replace("%s", idx[i])
            off = base + _int(el.findtext("addressOffset")) + i * inc
            if el.tag == "cluster":
                yield from _svd_regs(el, off, f"{prefix}{name}_")
            else:
                yield off, prefix + name, _svd_fields(el)


def _dim_index(text, dim):
    if not text:
        return [str(i) for i in range(dim)]
    if "-" in text and "," not in text:
        a, b = text.split("-")
        if a.isdigit():
            return [str(i) for i in range(int(a), int(b) + 1)]
        return [chr(c) for c in range(ord(a), ord(b) + 1)]
    return [t.strip() for t in text.split(",")]


def _svd_fields(reg):
    out = {}
    for f in reg.iter("field"):
        rng = f.findtext("bitRange")
        if rng:
            hi, lo = (int(x) for x in rng.strip("[]").split(":"))
        elif f.findtext("lsb"):
            lo, hi = _int(f.findtext("lsb")), _int(f.findtext("msb"))
        elif f.findtext("bitOffset"):
            lo = _int(f.findtext("bitOffset"))
            hi = lo + _int(f.findtext("bitWidth") or "1") - 1
        else:
            continue
        out[lo, hi - lo + 1] = f.findtext("name")
    return out

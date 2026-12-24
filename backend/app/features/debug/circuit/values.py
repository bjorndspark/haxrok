"""Part values and net names read as numbers: a resistor's ohms, a
capacitor's farads and an inductor's henries from KiCad's value field, the
voltage a net's name promises, whether a net is ground, and the numbers
formatted back for a text. Pure functions on strings.
"""

import re

# "100k", "22k1", "4k7", "470R", "0R", "1M", "2.2k", optionally with R/Ω after.
_OHMS = re.compile(r"(\d+(?:\.\d+)?)([RKM]?)(\d*)(?:R|Ω|OHMS?)?", re.IGNORECASE)
_OHM_MULT = {"": 1.0, "R": 1.0, "K": 1e3, "M": 1e6}

# "100n", "100nF", "4u7", "4.7uF", "1µF", "10p", "1uF/16V".
_FARADS = re.compile(r"(\d+(?:\.\d+)?)([PNUµM])(\d*)F?", re.IGNORECASE)
_FARAD_MULT = {"P": 1e-12, "N": 1e-9, "U": 1e-6, "µ": 1e-6, "M": 1e-6}

# "2.2uH", "2u2", "470nH", "0.47 µH 3A"; m is milli here (no one writes mega-henries).
_HENRIES = re.compile(r"\s*(\d+(?:\.\d+)?)\s*([pnuµμm])(\d*)H?\b", re.IGNORECASE)
_HENRY_MULT = {"p": 1e-12, "n": 1e-9, "u": 1e-6, "µ": 1e-6, "μ": 1e-6, "m": 1e-3}


def _first_token(value: str) -> str:
    return re.split(r"[\s/,]", value.strip(), maxsplit=1)[0] if value.strip() else ""


def parse_ohms(value: str) -> float | None:
    """A resistor's value in ohms, from KiCad's value field ("22k1R 1%").
    None for anything else (DNP, empty, a part number)."""
    m = _OHMS.fullmatch(_first_token(value))
    if not m:
        return None
    whole, mult, frac = m.groups()
    if frac and "." in whole:
        return None
    return float(f"{whole}.{frac}" if frac else whole) * _OHM_MULT[mult.upper()]


def parse_farads(value: str) -> float | None:
    """A capacitor's value in farads ("100n", "4u7", "1uF/16V")."""
    m = _FARADS.fullmatch(_first_token(value))
    if not m:
        return None
    whole, mult, frac = m.groups()
    if frac and "." in whole:
        return None
    key = mult if mult == "µ" else mult.upper()
    return float(f"{whole}.{frac}" if frac else whole) * _FARAD_MULT[key]


def parse_henries(value: str) -> float | None:
    """An inductor's value field in henries ("2.2uH", "2u2"); None otherwise."""
    m = _HENRIES.match(value)
    if not m:
        return None
    whole, mult, frac = m.groups()
    if frac and "." in whole:
        return None
    key = mult if mult in {"µ", "μ", "m"} else mult.lower()
    return float(f"{whole}.{frac}" if frac else whole) * _HENRY_MULT[key]


def named_voltage(net: str) -> float | None:
    """The voltage a net's name promises: "+3V3" → 3.3, "/5V" → 5, "1.8V" → 1.8,
    "VBUS" → 5 (USB fixes it)."""
    name = net.rstrip("/").split("/")[-1].lstrip("+")
    if name.upper() in {"VBUS", "USB_VBUS", "VUSB"}:
        return 5.0
    m = re.fullmatch(r"(?:V[A-Z_]*)?(\d+)V(\d+)", name, re.IGNORECASE) or re.fullmatch(
        r"(\d+(?:\.\d+)?)V", name, re.IGNORECASE
    )
    if not m:
        return None
    return float(".".join(g for g in m.groups() if g))


def format_ohms(ohms: float) -> str:
    if ohms >= 1e6:
        return f"{ohms / 1e6:g} MΩ"
    if ohms >= 1e3:
        return f"{ohms / 1e3:g} kΩ"
    return f"{ohms:g} Ω"


def format_farads(farads: float) -> str:
    for unit, scale in (("µF", 1e-6), ("nF", 1e-9)):
        if farads >= scale:
            return f"{farads / scale:g} {unit}"
    return f"{farads / 1e-12:g} pF"


def format_seconds(seconds: float) -> str:
    if seconds >= 1:
        return f"{seconds:.2g} s"
    if seconds >= 1e-3:
        return f"{seconds * 1e3:.3g} ms"
    return f"{seconds * 1e6:.3g} µs"


_GROUND = re.compile(r"^(A|D|P)?GND|^VSS|^0V$", re.IGNORECASE)


def _short(net: str) -> str:
    return net.rstrip("/").split("/")[-1]


def is_ground(net: str) -> bool:
    return _GROUND.match(_short(net)) is not None

"""Small conversions between what people type and what the router wants."""
from __future__ import annotations

import re

from .errors import UsageError

_UNITS = {"s": 1, "m": 60, "h": 3600, "d": 86400, "w": 604800}


def parse_duration(value: str | int | float) -> int:
    """Whole seconds from '90', '90s', '15m', '2h', '30d', '1w' or a mix such as '1h30m'. At least one second."""
    if isinstance(value, bool):
        raise UsageError(f"not a duration: {value!r}")
    if isinstance(value, (int, float)):
        seconds = int(value)
    else:
        raw = str(value).strip().lower()
        if re.fullmatch(r"\d+", raw):
            seconds = int(raw)
        elif re.fullmatch(r"(?:\d+[smhdw])+", raw):
            seconds = sum(int(n) * _UNITS[u] for n, u in re.findall(r"(\d+)([smhdw])", raw))
        else:
            raise UsageError(f"not a duration: {value!r}", hint="for example 90 (seconds), 15m, 2h, 30d or 1h30m")
    if seconds < 1:
        raise UsageError("a duration must be at least one second")
    return seconds


def format_duration(seconds: float) -> str:
    """5400 -> '1h30m', 90 -> '1m30s', 2592000 -> '30d', 0 -> '0s' (at most two units)."""
    n = int(seconds)
    if n < 0:
        return "-" + format_duration(-n)
    out: list[str] = []
    for unit, size in (("d", 86400), ("h", 3600), ("m", 60), ("s", 1)):
        if n >= size or (unit == "s" and not out):
            out.append(f"{n // size}{unit}")
            n %= size
        if len(out) == 2:
            break
    return "".join(out)

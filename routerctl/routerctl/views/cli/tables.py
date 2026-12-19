"""Plain-text layout helpers for the renderers: aligned columns and key/value blocks. No colour, no control codes."""
from __future__ import annotations

import time
from typing import Any, Iterable, Sequence

from ...units import format_duration


def cell(value: Any) -> str:
    """One value as one short piece of text: None is '-', booleans are yes/no, line breaks collapse."""
    if value is None:
        return "-"
    if isinstance(value, bool):
        return "yes" if value else "no"
    return " ".join(str(value).split()) or "-"


def clip(text: str, width: int = 70) -> str:
    """The first line of `text`, cut to `width` characters with '...' when it is longer."""
    first = " ".join((text or "").strip().split("\n")[0].split())
    return first if len(first) <= width else first[: width - 3].rstrip() + "..."


def joined(items: Iterable[Any]) -> str | None:
    """'a, b, c', or None when there is nothing (which a table or block shows as '-')."""
    parts = [str(item) for item in items]
    return ", ".join(parts) if parts else None


def table(headers: Sequence[str], rows: Iterable[Sequence[Any]]) -> list[str]:
    """Header and rows as aligned lines. The last column is not padded, so lines carry no trailing spaces."""
    body = [[cell(value) for value in row] for row in rows]
    widths = [len(h) for h in headers]
    for row in body:
        for i, text in enumerate(row):
            widths[i] = max(widths[i], len(text))

    def line(items: Sequence[str]) -> str:
        return "  ".join(text.ljust(width) for text, width in zip(items, widths)).rstrip()

    return [line(headers), *(line(row) for row in body)]


def pairs(rows: Sequence[tuple[str, Any]], indent: str = "") -> list[str]:
    """'key:  value' lines with the values lined up."""
    width = max((len(key) for key, _ in rows), default=0) + 1
    return [f"{indent}{(key + ':').ljust(width)} {cell(value)}" for key, value in rows]


def when(timestamp: float | None, now: float | None = None, *, never: str = "-") -> str:
    """'2027-01-18 12:00Z (in 30d)' for an epoch time (UTC), or `never` when there is none."""
    if timestamp is None:
        return never
    delta = timestamp - (time.time() if now is None else now)
    stamp = time.strftime("%Y-%m-%d %H:%MZ", time.gmtime(timestamp))
    relative = f"in {format_duration(delta)}" if delta >= 0 else f"{format_duration(-delta)} ago"
    return f"{stamp} ({relative})"

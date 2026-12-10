"""Search helpers: query parsing, local lot matching and category-name resolution (pure functions, no I/O).

How aurena.at's own search behaves (measured against the live API, Dec 2026):

* A word matches only a whole index token, case-insensitively. "NUC" does not find "NUC7i3BNH", "nuc7" finds
  nothing, and a "*" is ignored.
* Whitespace-separated words are ANDed, but "-", "/", "+" and "," inside a word split it into tokens that are
  ORed: "Mini-PC" returned every lot containing "Mini" OR "PC" (832 lots) while "Mini PC" returns 69.
* A leading "-" is not an exclusion, it just adds the word.

This module fixes that on our side. Separators become spaces (so hyphenated words are ANDed), "word*" / "*word" /
"*part*" match partial words and "-word" excludes a word. Whole words are still sent upstream; partial and
excluded words are checked locally against the lots that the whole-word part of the query returns.
"""

from __future__ import annotations

import difflib
import re
import unicodedata
from dataclasses import dataclass, field
from typing import Any

from .models import CATEGORY_NAMES_EN, localize_category_name, pick_localized, strip_html

# A word is letters/digits/underscore. "." and "'" join word parts ("3.5", "men's") and "," joins digits ("3,5");
# every other character (space, "-", "/", "+", "&", quotes, ...) separates words, like the upstream tokenizer.
_WORD = re.compile(r"\w+(?:(?:[.'’]|(?<=\d),(?=\d))\w+)*")

ZERO_RESULT_HINT = (
    "No lots matched. Words match whole words only ('NUC' does not find 'NUC7i3BNH'): use 'NUC*' for partial "
    "words (with a category_names/category_ids/auction_ids/provinces filter or another whole word to keep the "
    "scan small), drop a word or filter, or try the German term."
)
FEW_RESULTS_HINT = (
    "Words match whole words only: 'NUC' does not find 'NUC7i3BNH'. Use 'NUC*' to match longer words too (with a "
    "category_names/category_ids/auction_ids/provinces filter or another whole word to keep the scan small)."
)
FEW_RESULTS_MAX = 5  # a whole-word search with at most this many lots gets FEW_RESULTS_HINT


def fold(text: str) -> str:
    """Lower-case and strip accents so 'Gemälde' and 'gemalde' compare equal."""
    decomposed = unicodedata.normalize("NFKD", text)
    return "".join(ch for ch in decomposed if not unicodedata.combining(ch)).casefold()


def tokenize(text: str) -> list[str]:
    """Folded word tokens of a text, split like the upstream search index."""
    return _WORD.findall(fold(text))


@dataclass(frozen=True)
class Pattern:
    """One word of a query, folded, with optional wildcards at either end."""

    text: str  # folded
    raw: str  # as typed (used when the word falls back to a whole-word search)
    before: bool = False  # leading *: anything may precede the text ("*bnh")
    after: bool = False  # trailing *: anything may follow the text ("nuc*")

    def matches(self, token: str) -> bool:
        if self.before and self.after:
            return self.text in token
        if self.after:
            return token.startswith(self.text)
        if self.before:
            return token.endswith(self.text)
        return token == self.text

    @property
    def display(self) -> str:
        return f"{'*' if self.before else ''}{self.raw}{'*' if self.after else ''}"


@dataclass
class ParsedQuery:
    words: list[str] = field(default_factory=list)  # whole words, original spelling: sent upstream
    partial: list[Pattern] = field(default_factory=list)  # every one must match a token of the lot
    exclude: list[list[Pattern]] = field(default_factory=list)  # a lot is dropped when all patterns of one group match

    @property
    def upstream_query(self) -> str | None:
        """What to send upstream when only the whole words count: 'Mini-PC' becomes 'Mini PC'."""
        return " ".join(self.words) or None

    @property
    def fallback_query(self) -> str | None:
        """Whole-word query that also treats the partial words as whole words (exclusions cannot be expressed)."""
        return " ".join([*self.words, *(p.raw for p in self.partial)]) or None

    @property
    def needs_local(self) -> bool:
        return bool(self.partial or self.exclude)

    @property
    def partial_labels(self) -> list[str]:
        return [p.display for p in self.partial]

    @property
    def exclude_labels(self) -> list[str]:
        return ["-" + "-".join(p.display for p in group) for group in self.exclude]


def parse_query(text: str | None) -> ParsedQuery:
    """Split a free-text query into whole words, partial words (``NUC*``) and excluded words (``-Wyse``)."""
    parsed = ParsedQuery()
    for term in (text or "").split():
        negate = term.startswith("-") and len(term) > 1
        body = unicodedata.normalize("NFC", term[1:] if negate else term)
        before = body.startswith("*")
        after = body.endswith("*")
        parts = _WORD.findall(body.strip("*"))
        if not parts:
            continue
        patterns = [
            Pattern(fold(part), part, before and i == 0, after and i == len(parts) - 1)
            for i, part in enumerate(parts)
        ]
        if negate:
            parsed.exclude.append(patterns)
            continue
        for pattern in patterns:
            if pattern.before or pattern.after:
                parsed.partial.append(pattern)
            else:
                parsed.words.append(pattern.raw)
    return parsed


def lot_tokens(raw: dict[str, Any]) -> set[str]:
    """Folded word tokens of a raw lot: title, description and additional description, in every language."""
    ld = raw.get("ld") or {}
    chunks: list[str] = []
    for key in ("ti", "de", "ade"):
        mapping = ld.get(key)
        if not isinstance(mapping, dict):
            continue
        for value in mapping.values():
            if isinstance(value, str) and value.strip():
                chunks.append(value if key == "ti" else strip_html(value))
    return set(tokenize(" ".join(chunks)))


def lot_matches(parsed: ParsedQuery, tokens: set[str]) -> bool:
    """Apply the local part of a query (partial words, exclusions) to a lot's tokens."""
    for pattern in parsed.partial:
        if not any(pattern.matches(token) for token in tokens):
            return False
    for group in parsed.exclude:
        if all(any(pattern.matches(token) for token in tokens) for pattern in group):
            return False
    return True


# ------------------------------------------------------------------ category names


def result_hint(parsed: ParsedQuery, total: int | None) -> str | None:
    """How to widen a whole-word search that found nothing or very little (None when no hint is needed)."""
    if not parsed.words or parsed.needs_local or total is None:
        return None
    if total == 0:
        return ZERO_RESULT_HINT
    if total <= FEW_RESULTS_MAX:
        return FEW_RESULTS_HINT
    return None


class CategoryNameError(ValueError):
    """A requested category name matches no category."""


def category_labels(category: dict[str, Any]) -> list[str]:
    """Every name a category goes by: upstream (German) names plus our English name."""
    labels = [v for v in (category.get("names") or {}).values() if isinstance(v, str) and v.strip()]
    english = CATEGORY_NAMES_EN.get(int(category["id"]))
    if english:
        labels.append(english)
    return labels


def _rank(query: str, labels: list[str]) -> int | None:
    """How well a folded query matches any label: 1 exact, 2 equals a part of 'A & B', 3 word prefixes, 4 substring."""
    query_tokens = tokenize(query)
    best: int | None = None
    for label in labels:
        folded = fold(label)
        if folded == query:
            rank = 1
        elif query in {part.strip() for part in re.split(r"[&,/]", folded)}:
            rank = 2
        elif query_tokens and all(any(t.startswith(q) for t in tokenize(folded)) for q in query_tokens):
            rank = 3
        elif query in folded:
            rank = 4
        else:
            continue
        best = rank if best is None else min(best, rank)
    return best


def name_matches(query: str, labels: list[str]) -> bool:
    """True when a name filter ('comput') matches any of the labels."""
    folded = fold(query).strip()
    return bool(folded) and _rank(folded, labels) is not None


def resolve_category_names(
    names: list[str],
    categories: list[dict[str, Any]],
    language: str = "de_DE",
) -> tuple[list[int], dict[str, list[dict[str, Any]]]]:
    """Turn category names (German or English, partial ok) into IDs.

    Per name the best-matching rule wins (exact > part before '&' > word prefix > substring) and every category
    at that level is used, so 'vehicle' covers all vehicle categories. Returns (ids, {name: [{id, name}]}).
    """
    ids: list[int] = []
    resolved: dict[str, list[dict[str, Any]]] = {}
    usable = [c for c in categories if "id" in c]
    for name in names:
        query = fold(name).strip()
        if not query:
            continue
        ranked = [(rank, c) for c in usable if (rank := _rank(query, category_labels(c))) is not None]
        if not ranked:
            raise CategoryNameError(_unknown_category_message(name, usable))
        best = min(rank for rank, _ in ranked)
        hits = [c for rank, c in ranked if rank == best]
        resolved[name] = [
            {
                "id": int(c["id"]),
                "name": localize_category_name(int(c["id"]), pick_localized(c.get("names"), language), language),
            }
            for c in hits
        ]
        for c in hits:
            if int(c["id"]) not in ids:
                ids.append(int(c["id"]))
    return ids, resolved


def _unknown_category_message(name: str, categories: list[dict[str, Any]]) -> str:
    # Compare against whole names and single words, so a typo like 'Compuuter' still finds 'Computers & Networking'.
    candidates: dict[str, str] = {}
    for c in categories:
        for label in category_labels(c):
            candidates.setdefault(fold(label), label)
            for token in tokenize(label):
                if len(token) >= 4:
                    candidates.setdefault(token, label)
    close: list[str] = []
    for key in difflib.get_close_matches(fold(name), list(candidates), n=6, cutoff=0.7):
        if candidates[key] not in close:
            close.append(candidates[key])
    message = f"No category matches {name!r}."
    if close:
        message += " Did you mean: " + ", ".join(close[:3]) + "?"
    return message + " Look names up with list_categories_and_brands(query=...)."

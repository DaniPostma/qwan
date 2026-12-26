"""Fuzzy search for the Studio command palette.

Case-insensitive, diacritic-insensitive, prefix-first matching with ordered
subsequence fallback, multi-token AND queries, highlight indices mapped back
to the original string, and did-you-mean suggestions.
"""

from __future__ import annotations

from dataclasses import dataclass
from functools import lru_cache
import unicodedata
from typing import Iterable, Optional, Sequence

from .models import PaletteEntry, PaletteMatch

BOUNDARY_CHARS = frozenset(" \t\n\r_-./:\\|,;([{<\"'")

_MIN_TYPO_TOKEN = 4


@lru_cache(maxsize=8192)
def _normalize_cached(text: str) -> tuple[str, tuple[int, ...]]:
    out: list[str] = []
    mapping: list[int] = []
    for index, char in enumerate(str(text)):
        decomposed = unicodedata.normalize("NFKD", char)
        for part in decomposed:
            if unicodedata.combining(part):
                continue
            for low in part.casefold():
                out.append(low)
                mapping.append(index)
    return "".join(out), tuple(mapping)


def normalize_text(text: str) -> tuple[str, tuple[int, ...]]:
    """Return ``(folded, index_map)``; index_map points into *text*."""

    return _normalize_cached(str(text))


def fold(text: str) -> str:
    return normalize_text(text)[0]


@lru_cache(maxsize=512)
def _fold_query(query: str) -> str:
    return fold(query).strip()


def _is_boundary(text: str, index: int) -> bool:
    if index <= 0:
        return True
    prev = text[index - 1]
    cur = text[index]
    return (
        prev in BOUNDARY_CHARS
        or not prev.isalnum()
        or (prev.islower() and cur.isupper())
    )


def _map_positions(
    raw_positions: Sequence[int], mapping: tuple[int, ...]
) -> tuple[int, ...]:
    out: list[int] = []
    seen: set[int] = set()
    for pos in raw_positions:
        if 0 <= pos < len(mapping):
            mapped = mapping[pos]
            if mapped not in seen:
                seen.add(mapped)
                out.append(mapped)
    out.sort()
    return tuple(out)


def fuzzy_match(query: str, text: str) -> Optional[tuple[float, tuple[int, ...]]]:
    """Match *query* against *text*.

    Returns ``(score, highlight_positions)`` or ``None``.  Exact prefix and
    substring matches rank above subsequence matches; positions index the
    original (unfolded) *text*.
    """

    folded_query = _fold_query(str(query))
    if not folded_query:
        return (0.0, ())
    folded_text, mapping = normalize_text(str(text))
    if not folded_text:
        return None
    compact_query = "".join(folded_query.split())
    if not compact_query:
        return (0.0, ())
    direct = folded_text.find(compact_query)
    if direct >= 0:
        score = 120.0 + len(compact_query) * 3.0
        if direct == 0:
            score += 45.0
        if _is_boundary(str(text), mapping[direct] if direct < len(mapping) else 0):
            score += 25.0
        score -= min(20.0, direct * 0.5)
        raw = list(range(direct, direct + len(compact_query)))
        return (score, _map_positions(raw, mapping))

    # Substring ignoring whitespace in the haystack.
    compact_chars: list[str] = []
    compact_map: list[int] = []
    for index, char in enumerate(str(text)):
        piece = fold(char)
        for folded_char in piece:
            if not folded_char.isspace():
                compact_chars.append(folded_char)
                compact_map.append(index)
    compact_folded = "".join(compact_chars)
    compact_direct = compact_folded.find(compact_query)
    if compact_direct >= 0:
        raw = list(range(compact_direct, compact_direct + len(compact_query)))
        positions = [compact_map[p] for p in raw if p < len(compact_map)]
        score = 95.0 + len(compact_query) * 2.0 - min(15.0, compact_direct * 0.4)
        return (score, tuple(sorted(set(positions))))

    score = 0.0
    raw_positions: list[int] = []
    cursor = 0
    last = -2
    for ch in compact_query:
        found = folded_text.find(ch, cursor)
        if found < 0:
            return None
        raw_positions.append(found)
        score += 10.0
        if found == last + 1:
            score += 14.0
        if _is_boundary(str(text), mapping[found] if found < len(mapping) else 0):
            score += 16.0
        if found == 0:
            score += 12.0
        score -= min(10.0, max(0, found - cursor) * 0.6)
        last = found
        cursor = found + 1
    span = raw_positions[-1] - raw_positions[0] + 1 if raw_positions else 0
    score -= max(0.0, span - len(raw_positions)) * 0.4
    return (score, _map_positions(raw_positions, mapping))


# Run 3 compatibility alias.
def fuzzy_match_text(query: str, text: str) -> Optional[tuple[float, tuple[int, ...]]]:
    return fuzzy_match(query, text)


def _field_positions(query_tokens: Sequence[str], text: str) -> tuple[int, ...]:
    positions: list[int] = []
    seen: set[int] = set()
    for token in query_tokens:
        result = fuzzy_match(token, text)
        if result is None:
            continue
        for pos in result[1]:
            if pos not in seen:
                seen.add(pos)
                positions.append(pos)
    positions.sort()
    return tuple(positions)


def match_entry(
    query: str,
    entry: PaletteEntry,
    *,
    scope: str = "All",
) -> Optional[PaletteMatch]:
    """Match a query against one entry with prefix-first field priority."""

    raw_query = str(query).strip()
    if raw_query.startswith(":"):
        raw_query = raw_query[1:].strip()
    if not raw_query:
        return PaletteMatch(entry, 0.0, ())
    group_name = entry.group_name
    if scope and scope != "All":
        if scope == "Commands" and group_name not in (
            "Retrieval",
            "Project",
            "Compile",
            "Train",
            "Inspect",
            "Run",
            "Chat",
            "Plugins",
            "Settings",
            "View",
            "Help",
            "Action",
        ):
            return None
        if scope not in ("Commands", "All") and group_name != scope:
            return None

    tokens = [tok for tok in _fold_query(raw_query).split() if tok]
    if not tokens:
        return PaletteMatch(entry, 0.0, ())

    title = entry.title
    folded_title = fold(title)
    total = 0.0
    title_positions: tuple[int, ...] = ()
    field_positions: dict[str, tuple[int, ...]] = {}

    for token in tokens:
        title_match = fuzzy_match(token, title)
        if title_match is not None:
            boost = 30.0 if folded_title.startswith(token) else 12.0
            total += title_match[0] + boost
            if not title_positions:
                title_positions = title_match[1]
            continue
        # Field priority: id/aliases, group/route/keywords, description.
        id_match = fuzzy_match(token, entry.id)
        if id_match is not None:
            total += id_match[0] * 0.78
            field_positions["id"] = _field_positions([token], entry.id)
            continue
        haystack = " ".join(
            (
                entry.subtitle,
                entry.group_name,
                entry.route,
                " ".join(entry.keywords),
                " ".join(entry.aliases),
            )
        )
        other = fuzzy_match(token, haystack)
        if other is not None:
            total += other[0] * 0.62
            continue
        return None

    if entry.enabled:
        total += 3.0
    if entry.destructive:
        total -= 0.5
    return PaletteMatch(entry, total, title_positions, field_positions)


def damerau_levenshtein(a: str, b: str, max_distance: int | None = None) -> int:
    """Optimal string alignment distance with optional early bound."""

    if a == b:
        return 0
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    if max_distance is not None and abs(la - lb) > max_distance:
        return max_distance + 1
    prev2: list[int] | None = None
    prev = list(range(lb + 1))
    for i in range(1, la + 1):
        cur = [i] + [0] * lb
        row_min = i
        ai = a[i - 1]
        for j in range(1, lb + 1):
            bj = b[j - 1]
            cost = 0 if ai == bj else 1
            value = min(prev[j] + 1, cur[j - 1] + 1, prev[j - 1] + cost)
            if (
                i > 1
                and j > 1
                and ai == b[j - 2]
                and a[i - 2] == bj
                and prev2 is not None
            ):
                transposed = prev2[j - 2] + 1
                if transposed < value:
                    value = transposed
            cur[j] = value
            if value < row_min:
                row_min = value
        if max_distance is not None and row_min > max_distance:
            return max_distance + 1
        prev2 = prev
        prev = cur
    return prev[lb]


def did_you_mean(
    query: str,
    entries: Iterable[PaletteEntry],
    *,
    limit: int = 3,
) -> list[str]:
    """Return close command titles for a zero-result query."""

    folded_query = _fold_query(str(query))
    if not folded_query:
        return []
    tokens = [t for t in folded_query.split() if len(t) >= _MIN_TYPO_TOKEN]
    if not tokens:
        return []
    scored: list[tuple[int, str]] = []
    for entry in entries:
        if not entry.enabled:
            continue
        title = entry.title
        words = fold(title).split()
        candidates = [fold(title), *words]
        best: Optional[int] = None
        for token in tokens:
            for candidate in candidates:
                max_dist = 1 if len(token) < 7 else 2
                dist = damerau_levenshtein(token, candidate, max_distance=max_dist)
                if dist <= max_dist and (best is None or dist < best):
                    best = dist
        if best is not None:
            scored.append((best, title))
    scored.sort(key=lambda pair: (pair[0], pair[1].lower()))
    out: list[str] = []
    seen: set[str] = set()
    for _, title in scored:
        if title not in seen:
            seen.add(title)
            out.append(title)
        if len(out) >= limit:
            break
    return out


def match_positions_for_plain(query: str, text: str) -> tuple[int, ...]:
    """Convenience helper for highlight fixtures."""

    result = fuzzy_match(query, text)
    return result[1] if result is not None else ()


def merge_positions(*groups: Iterable[int]) -> tuple[int, ...]:
    seen: set[int] = set()
    for group in groups:
        for pos in group:
            seen.add(int(pos))
    return tuple(sorted(seen))


__all__ = [
    "damerau_levenshtein",
    "did_you_mean",
    "fold",
    "fuzzy_match",
    "fuzzy_match_text",
    "match_entry",
    "match_positions_for_plain",
    "merge_positions",
    "normalize_text",
]

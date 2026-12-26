"""Did-you-mean suggestions using Levenshtein distance and subsequence matching.

Pure standard library, deterministic, case-insensitive by default.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional, Sequence


@dataclass(frozen=True)
class Suggestion:
    text: str
    score: float
    distance: int
    kind: str = "edit"  # "exact" | "prefix" | "edit" | "subsequence"

    def __str__(self) -> str:
        return self.text


def levenshtein_distance(a: str, b: str, *, max_distance: Optional[int] = None) -> int:
    """Compute the Levenshtein edit distance between two strings.

    Uses two rows of memory and an optional early cutoff.  An early cutoff
    result is still a valid lower bound when it exceeds ``max_distance``;
    callers that need exact values should leave the cutoff as ``None``.
    """
    if a == b:
        return 0
    la, lb = len(a), len(b)
    if la == 0:
        return lb
    if lb == 0:
        return la
    if max_distance is not None and abs(la - lb) > max_distance:
        return abs(la - lb)
    # Keep the shorter string on the row axis.
    if la > lb:
        a, b = b, a
        la, lb = lb, la
    previous = list(range(la + 1))
    for j, char_b in enumerate(b, start=1):
        current = [j] + [0] * la
        row_min = j
        for i, char_a in enumerate(a, start=1):
            cost = 0 if char_a == char_b else 1
            value = min(
                previous[i] + 1,       # deletion
                current[i - 1] + 1,    # insertion
                previous[i - 1] + cost,  # substitution
            )
            current[i] = value
            if value < row_min:
                row_min = value
        if max_distance is not None and row_min > max_distance:
            return row_min
        previous = current
    return previous[la]


def _is_subsequence(needle: str, haystack: str) -> bool:
    it = iter(haystack)
    return all(char in it for char in needle)


def subsequence_score(query: str, candidate: str) -> float:
    """Return a 0..1 fuzzy score when *query* is a subsequence of *candidate*.

    Contiguous matches and matches covering a larger fraction of the candidate
    rank higher.  Returns ``0.0`` when *query* is not a subsequence.
    """
    q = query.strip().lower()
    c = candidate.strip().lower()
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    if len(q) > len(c):
        return 0.0
    positions: list[int] = []
    qi = 0
    for index, char in enumerate(c):
        if qi < len(q) and char == q[qi]:
            positions.append(index)
            qi += 1
            if qi == len(q):
                break
    if qi < len(q):
        return 0.0
    span = positions[-1] - positions[0] + 1
    compactness = len(q) / float(span)
    coverage = len(q) / float(len(c))
    prefix_bonus = 0.12 if c.startswith(q[0]) else 0.0
    boundary_bonus = 0.0
    if positions[0] == 0:
        boundary_bonus = 0.08
    score = 0.55 * compactness + 0.35 * coverage + prefix_bonus + boundary_bonus
    return max(0.0, min(1.0, score))


def similarity_score(query: str, candidate: str, *, prefer_prefix: bool = True) -> float:
    """Combined score in 0..1 from edit distance and subsequence matching."""
    q = query.strip().lower()
    c = candidate.strip().lower()
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    dist = levenshtein_distance(q, c)
    edit_score = max(0.0, 1.0 - dist / float(max(len(q), len(c))))
    subseq = subsequence_score(q, c)
    score = max(edit_score, subseq * 0.92)
    if prefer_prefix:
        if c.startswith(q):
            score = max(score, 0.9 + 0.1 * (len(q) / float(len(c))))
        elif q.startswith(c):
            score = max(score, 0.78)
    return max(0.0, min(1.0, score))


def rank_suggestions(
    query: str,
    candidates: Iterable[str],
    *,
    max_suggestions: int = 3,
    min_similarity: float = 0.5,
    prefer_prefix: bool = True,
) -> list[Suggestion]:
    """Rank candidates for a query, deduplicating and ordering deterministically."""
    q = str(query)
    scored: list[Suggestion] = []
    seen: set[str] = set()
    for item in candidates:
        if item is None:
            continue
        candidate = str(item)
        if not candidate or candidate in seen:
            continue
        seen.add(candidate)
        if candidate.lower() == q.strip().lower():
            continue
        score = similarity_score(q, candidate, prefer_prefix=prefer_prefix)
        if score < min_similarity:
            continue
        dist = levenshtein_distance(q.lower(), candidate.lower())
        if candidate.lower().startswith(q.strip().lower()):
            kind = "prefix"
        elif subsequence_score(q, candidate) > 0.0:
            kind = "edit" if score >= 0.6 else "subsequence"
        else:
            kind = "edit"
        scored.append(Suggestion(text=candidate, score=score, distance=dist, kind=kind))
    scored.sort(key=lambda s: (-round(s.score, 4), s.distance, len(s.text), s.text))
    return scored[:max(0, max_suggestions)]


def did_you_mean(
    query: str,
    candidates: Iterable[str],
    *,
    max_suggestions: int = 3,
    min_similarity: float = 0.5,
    prefer_prefix: bool = True,
) -> list[str]:
    """Return the best matching candidate strings for *query*."""
    return [
        s.text
        for s in rank_suggestions(
            query,
            candidates,
            max_suggestions=max_suggestions,
            min_similarity=min_similarity,
            prefer_prefix=prefer_prefix,
        )
    ]


def format_did_you_mean(
    query: str,
    candidates: Iterable[str],
    *,
    max_suggestions: int = 3,
    min_similarity: float = 0.5,
    prefer_prefix: bool = True,
    prefix: str = "Did you mean",
) -> str:
    """Return a human sentence, or an empty string when nothing is close."""
    matches = did_you_mean(
        query,
        candidates,
        max_suggestions=max_suggestions,
        min_similarity=min_similarity,
        prefer_prefix=prefer_prefix,
    )
    if not matches:
        return ""
    quoted = [f"'{m}'" for m in matches]
    if len(quoted) == 1:
        body = quoted[0]
    elif len(quoted) == 2:
        body = f"{quoted[0]} or {quoted[1]}"
    else:
        body = ", ".join(quoted[:-1]) + f", or {quoted[-1]}"
    return f"{prefix} {body}?"


def suggest_flag(option: str, available: Sequence[str], *, max_suggestions: int = 3) -> list[str]:
    """Suggest option flags, tolerating missing leading dashes."""
    normalized = option.lstrip("-")
    display_map = {flag.lstrip("-"): flag for flag in available}
    matches = did_you_mean(normalized, list(display_map.keys()), max_suggestions=max_suggestions)
    return [display_map[m] for m in matches]


def suggest_command(token: str, commands: Sequence[str], *, max_suggestions: int = 3) -> list[str]:
    return did_you_mean(token, commands, max_suggestions=max_suggestions)


__all__ = [
    "Suggestion",
    "levenshtein_distance",
    "subsequence_score",
    "similarity_score",
    "rank_suggestions",
    "did_you_mean",
    "format_did_you_mean",
    "suggest_flag",
    "suggest_command",
]

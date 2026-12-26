"""Did-you-mean suggestions for commands, topics and flags.

Standard-library only and fully deterministic.  Suggestions combine
Levenshtein edit distance, prefix/substring bonuses and a multi-word aware
subsequence score so typos such as ``compil``, ``inspect tensor`` or ``qbn``
still resolve to useful candidates.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Iterable, Optional

__all__ = [
    "Suggestion",
    "levenshtein",
    "similarity",
    "rank_suggestions",
    "did_you_mean",
    "suggest_targets",
    "suggest_flag",
    "format_did_you_mean",
]


@dataclass(frozen=True)
class Suggestion:
    """One ranked suggestion."""

    text: str
    kind: str = "command"
    score: float = 0.0
    distance: int = 0

    @property
    def label(self) -> str:
        if self.kind == "topic":
            return f"'{self.text}' (topic)"
        if self.kind == "flag":
            return f"'{self.text}'"
        return f"'{self.text}'"

    def __str__(self) -> str:
        return self.text


def levenshtein(a: str, b: str, *, max_distance: Optional[int] = None) -> int:
    """Compute edit distance with an optional early cutoff."""
    a = str(a)
    b = str(b)
    if a == b:
        return 0
    if not a:
        return len(b)
    if not b:
        return len(a)
    if max_distance is not None and abs(len(a) - len(b)) > max_distance:
        return abs(len(a) - len(b))
    if len(a) > len(b):
        a, b = b, a
    previous = list(range(len(a) + 1))
    for j, char_b in enumerate(b, start=1):
        current = [j] + [0] * len(a)
        row_min = j
        for i, char_a in enumerate(a, start=1):
            cost = 0 if char_a == char_b else 1
            value = min(
                previous[i] + 1,
                current[i - 1] + 1,
                previous[i - 1] + cost,
            )
            current[i] = value
            if value < row_min:
                row_min = value
        if max_distance is not None and row_min > max_distance:
            return row_min
        previous = current
    return previous[len(a)]


def _is_subsequence(needle: str, haystack: str) -> bool:
    iterator = iter(haystack)
    return all(char in iterator for char in needle)


def _subsequence_score(query: str, candidate: str) -> float:
    if not query or len(query) > len(candidate):
        return 0.0
    if not _is_subsequence(query, candidate):
        return 0.0
    positions: list[int] = []
    qi = 0
    for index, char in enumerate(candidate):
        if qi < len(query) and char == query[qi]:
            positions.append(index)
            qi += 1
            if qi == len(query):
                break
    if qi < len(query) or not positions:
        return 0.0
    span = positions[-1] - positions[0] + 1
    compactness = len(query) / float(span)
    coverage = len(query) / float(len(candidate))
    score = 0.55 * compactness + 0.35 * coverage
    if positions[0] == 0:
        score += 0.08
    return max(0.0, min(1.0, score))


def similarity(query: str, candidate: str) -> float:
    """Return a 0..1 similarity score between *query* and *candidate*."""
    q = str(query).strip().casefold()
    c = str(candidate).strip().casefold()
    if not q or not c:
        return 0.0
    if q == c:
        return 1.0
    max_len = max(len(q), len(c))
    distance = levenshtein(q, c)
    edit_score = max(0.0, 1.0 - distance / float(max_len))
    score = edit_score
    if c.startswith(q):
        score = max(score, 0.92 + 0.06 * (len(q) / float(len(c))))
    elif q.startswith(c) and len(c) >= 2:
        score = max(score, 0.78)
    elif q in c:
        score = max(score, 0.76)
    subseq = _subsequence_score(q, c)
    if subseq:
        score = max(score, subseq * 0.94)
    # Multi-word queries: score token-wise against the candidate tokens.
    q_tokens = [token for token in q.replace("_", " ").replace("-", " ").split() if token]
    c_tokens = [token for token in c.replace("_", " ").replace("-", " ").split() if token]
    if len(q_tokens) > 1 and c_tokens:
        token_scores: list[float] = []
        for token in q_tokens:
            best = 0.0
            for candidate_token in c_tokens:
                if token == candidate_token:
                    best = 1.0
                    break
                token_dist = levenshtein(token, candidate_token)
                token_ratio = max(0.0, 1.0 - token_dist / float(max(len(token), len(candidate_token))))
                if candidate_token.startswith(token):
                    token_ratio = max(token_ratio, 0.9)
                best = max(best, token_ratio)
            token_scores.append(best)
        token_score = sum(token_scores) / float(len(token_scores))
        score = max(score, token_score * 0.97)
    return max(0.0, min(1.0, score))


def rank_suggestions(
    query: str,
    candidates: Iterable[str],
    *,
    kind: str = "command",
    limit: int = 3,
    cutoff: float = 0.5,
) -> list[Suggestion]:
    """Rank *candidates* for *query* deterministically."""
    if limit <= 0:
        return []
    seen: set[str] = set()
    ranked: list[Suggestion] = []
    for raw in candidates:
        if raw is None:
            continue
        candidate = str(raw)
        key = candidate.casefold()
        if not candidate or key in seen:
            continue
        seen.add(key)
        if key == str(query).strip().casefold():
            continue
        score = similarity(query, candidate)
        if score < cutoff:
            continue
        distance = levenshtein(
            str(query).strip().casefold(), candidate.casefold()
        )
        ranked.append(
            Suggestion(
                text=candidate,
                kind=kind,
                score=round(score, 4),
                distance=distance,
            )
        )
    ranked.sort(key=lambda item: (-item.score, item.distance, len(item.text), item.text.casefold()))
    return ranked[:limit]


def did_you_mean(
    query: str,
    candidates: Iterable[str],
    *,
    limit: int = 3,
    cutoff: float = 0.5,
    kind: str = "command",
) -> list[str]:
    """Return the best matching candidate strings."""
    return [
        item.text
        for item in rank_suggestions(
            query, candidates, kind=kind, limit=limit, cutoff=cutoff
        )
    ]


def suggest_targets(
    query: str,
    commands: Iterable[str],
    topics: Iterable[str],
    *,
    limit: int = 3,
    cutoff: float = 0.5,
) -> list[Suggestion]:
    """Rank a mixed set of command and topic names for a help target."""
    ranked: list[Suggestion] = []
    ranked.extend(
        rank_suggestions(
            query, commands, kind="command", limit=max(limit, 3), cutoff=cutoff
        )
    )
    ranked.extend(
        rank_suggestions(
            query, topics, kind="topic", limit=max(limit, 3), cutoff=cutoff
        )
    )
    # Prefer commands slightly on ties, then better score, then shorter text.
    kind_bias = {"command": 0.01, "topic": 0.0, "flag": 0.0}
    ranked.sort(
        key=lambda item: (
            -(item.score + kind_bias.get(item.kind, 0.0)),
            item.distance,
            len(item.text),
            item.text.casefold(),
        )
    )
    return ranked[: max(0, limit)]


def suggest_flag(
    option: str,
    flag_names: Iterable[str],
    *,
    limit: int = 3,
    cutoff: float = 0.45,
) -> list[str]:
    """Suggest flag spellings, tolerating missing or doubled dashes."""
    query = str(option).strip().lstrip("-").casefold()
    if not query:
        return []
    display_map: dict[str, str] = {}
    for raw in flag_names:
        name = str(raw)
        stripped = name.lstrip("-")
        if not stripped:
            continue
        key = stripped.casefold()
        if key not in display_map:
            display_map[key] = name
    matches = did_you_mean(
        query,
        list(display_map.keys()),
        limit=limit,
        cutoff=cutoff,
        kind="flag",
    )
    return [display_map[match] for match in matches]


def format_did_you_mean(
    suggestions: Iterable[Suggestion | str],
    *,
    prefix: str = "Did you mean",
    max_items: int = 3,
) -> str:
    """Format suggestions as a single question, or ``""`` when empty."""
    items = list(suggestions)[: max(1, max_items)]
    if not items:
        return ""
    labels: list[str] = []
    for item in items:
        if isinstance(item, Suggestion):
            labels.append(item.label)
        else:
            labels.append(f"'{item}'")
    if len(labels) == 1:
        body = labels[0]
    elif len(labels) == 2:
        body = f"{labels[0]} or {labels[1]}"
    else:
        body = ", ".join(labels[:-1]) + f", or {labels[-1]}"
    return f"{prefix} {body}?"

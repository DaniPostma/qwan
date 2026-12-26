"""Fuzzy search engine for the QWAN command palette.

Features
--------
* Unicode-aware, case/diacritic insensitive subsequence matching with
  word-boundary, camelCase, prefix and consecutive-character bonuses.
* Exact substring fast path with stronger scoring.
* Multi-token queries (AND semantics) with ``#tag``, ``@category``,
  ``tag:``/``cat:``/``is:`` filters and ``-term`` exclusions.
* Bounded Damerau-Levenshtein typo tolerance and did-you-mean suggestions.
* Original-index highlight spans for Rich styled rendering.
* Pluggable score boost callback (frecency/usage ranking).

Pure standard library; safe to import without Textual or Rich installed.
"""

from __future__ import annotations

import re
import shlex
import unicodedata
from dataclasses import dataclass
from functools import lru_cache
from typing import Any, Callable, Iterable, Sequence

from .models import (
    Command,
    CommandMatch,
    DidYouMean,
    Highlight,
    SearchResult,
)

__all__ = [
    "QuerySpec",
    "FuzzyFieldMatch",
    "TypoFieldMatch",
    "parse_query",
    "normalize_text",
    "damerau_levenshtein",
    "match_subsequence",
    "fuzzy_field_match",
    "typo_field_match",
    "did_you_mean",
    "search_commands",
    "merge_highlights",
    "apply_highlights_plain",
]

# Scoring constants (tuned for short command names, documented in report).
BASE_MATCH = 10.0
BONUS_FIRST = 32.0
BONUS_BOUNDARY = 28.0
BONUS_CAMEL = 22.0
BONUS_CONSECUTIVE = 18.0
PENALTY_GAP = 2.0
PENALTY_LEADING = 1.0
TYP0_MIN_TOKEN_LEN = 3

_WORD_RE = re.compile(r"[^\W_]+", re.UNICODE)
_SEPARATOR_CHARS = frozenset(" \t\n\r_-./:\\|,;([{<\"'")


def _is_boundary_char(ch: str) -> bool:
    return ch in _SEPARATOR_CHARS or not ch.isalnum()


@lru_cache(maxsize=8192)
def _normalize_cached(text: str) -> tuple[str, tuple[int, ...]]:
    out: list[str] = []
    mapping: list[int] = []
    for index, char in enumerate(text):
        decomposed = unicodedata.normalize("NFKD", char)
        for part in decomposed:
            if unicodedata.combining(part):
                continue
            folded = part.casefold()
            for low in folded:
                out.append(low)
                mapping.append(index)
    return "".join(out), tuple(mapping)


def normalize_text(text: str) -> tuple[str, tuple[int, ...]]:
    """Return ``(normalized, original_index_map)`` for *text*.

    Every normalized character maps back to the index of the source character
    so highlight spans remain valid even with combining accents or ``ß``.
    """
    return _normalize_cached(str(text))


def _normalize_simple(text: str) -> str:
    return normalize_text(text)[0]


def damerau_levenshtein(a: str, b: str, max_distance: int | None = None) -> int:
    """Optimal string alignment (restricted Damerau-Levenshtein) distance.

    When *max_distance* is supplied the function early-exits with
    ``max_distance + 1`` as soon as the current row exceeds the bound.
    """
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


def parse_query(query: str) -> "QuerySpec":
    """Parse filter operators and free-text tokens from a query string."""
    raw = str(query or "").strip()
    if not raw:
        return QuerySpec(raw="")
    try:
        tokens = shlex.split(raw)
    except ValueError:
        tokens = raw.split()
    spec = QuerySpec(raw=raw)
    for token in tokens:
        if not token:
            continue
        low = token.lower()
        if token.startswith("#") and len(token) > 1:
            spec.tags.append(token[1:].lower())
        elif token.startswith("@") and len(token) > 1:
            spec.categories.append(token[1:].lower())
        elif low.startswith("tag:") or low.startswith("tags:"):
            value = token.split(":", 1)[1].strip().lower()
            if value:
                spec.tags.append(value)
        elif low.startswith("cat:") or low.startswith("category:"):
            value = token.split(":", 1)[1].strip().lower()
            if value:
                spec.categories.append(value)
        elif low.startswith("is:"):
            value = token.split(":", 1)[1].strip().lower()
            if value:
                spec.flags.append(value)
        elif token.startswith("-") and len(token) > 1:
            spec.excludes.append(token[1:].lower())
        elif ":" in token and low.split(":", 1)[0] in {"key", "binding", "source", "plugin"}:
            key, value = token.split(":", 1)
            if value.strip():
                spec.key_filters.append((key.lower(), value.strip().lower()))
        else:
            spec.text_tokens.append(_normalize_simple(token))
            spec.raw_tokens.append(token)
    spec.tags = list(dict.fromkeys(spec.tags))
    spec.categories = list(dict.fromkeys(spec.categories))
    spec.flags = list(dict.fromkeys(spec.flags))
    return spec


@dataclass
class QuerySpec:
    raw: str = ""
    text_tokens: list[str] = None  # type: ignore[assignment]
    raw_tokens: list[str] = None  # type: ignore[assignment]
    tags: list[str] = None  # type: ignore[assignment]
    categories: list[str] = None  # type: ignore[assignment]
    flags: list[str] = None  # type: ignore[assignment]
    excludes: list[str] = None  # type: ignore[assignment]
    key_filters: list[tuple[str, str]] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        self.text_tokens = list(self.text_tokens or [])
        self.raw_tokens = list(self.raw_tokens or [])
        self.tags = list(self.tags or [])
        self.categories = list(self.categories or [])
        self.flags = list(self.flags or [])
        self.excludes = list(self.excludes or [])
        self.key_filters = list(self.key_filters or [])

    @property
    def has_text(self) -> bool:
        return bool(self.text_tokens)

    @property
    def is_filter_only(self) -> bool:
        return bool(
            not self.text_tokens
            and (self.tags or self.categories or self.flags or self.key_filters)
        )


@dataclass(frozen=True)
class FuzzyFieldMatch:
    field: str
    text: str
    score: float
    positions: tuple[int, ...] = ()
    spans: tuple[tuple[int, int], ...] = ()
    typo: bool = False
    distance: int = 0
    weight: float = 1.0


@dataclass(frozen=True)
class TypoFieldMatch(FuzzyFieldMatch):
    matched_word: str = ""


def _boundary_bonus(
    text: str,
    norm: str,
    mapping: tuple[int, ...],
    index: int,
) -> float:
    if index == 0:
        return BONUS_FIRST
    orig_index = mapping[index] if index < len(mapping) else 0
    prev_orig_index = mapping[index - 1] if index - 1 < len(mapping) else 0
    bonus = 0.0
    prev_norm = norm[index - 1]
    if _is_boundary_char(prev_norm):
        bonus = BONUS_BOUNDARY
    else:
        # camelCase / digit boundary using original casing.
        if 0 < orig_index < len(text) and 0 < prev_orig_index < len(text):
            cur_orig = text[orig_index]
            prev_orig = text[prev_orig_index]
            if cur_orig.isupper() and (prev_orig.islower() or prev_orig.isdigit()):
                bonus = BONUS_CAMEL
        if not bonus:
            orig_index_prev = orig_index - 1
            if orig_index_prev >= 0 and orig_index_prev < len(text):
                if _is_boundary_char(text[orig_index_prev]):
                    bonus = BONUS_BOUNDARY
    return bonus


def match_subsequence(
    pattern_norm: str,
    text_norm: str,
    orig_text: str = "",
    mapping: tuple[int, ...] | None = None,
) -> tuple[float, tuple[int, ...]] | None:
    """Optimal subsequence alignment score and original char positions.

    Uses an O(len(pattern) * len(text)) dynamic program (not greedy) so that
    matches prefer word starts and consecutive runs. Returns ``None`` when
    *pattern_norm* is not a subsequence of *text_norm*.
    """
    m, n = len(pattern_norm), len(text_norm)
    if m == 0:
        return 0.0, ()
    if n == 0 or m > n:
        return None
    if mapping is None:
        mapping = tuple(range(n))
    if not orig_text:
        orig_text = text_norm
    neg_inf = float("-inf")
    parents: list[list[int]] = [[-1] * n for _ in range(m)]
    prev = [neg_inf] * n
    first = pattern_norm[0]
    for j in range(n):
        if text_norm[j] == first:
            score = BASE_MATCH + _boundary_bonus(orig_text, text_norm, mapping, j)
            score -= PENALTY_LEADING * j
            prev[j] = score
    if m == 1:
        best_j = max(range(n), key=lambda j: (prev[j], -j))
        if prev[best_j] == neg_inf:
            return None
        return prev[best_j], (mapping[best_j],)

    for i in range(1, m):
        cur = [neg_inf] * n
        ch = pattern_norm[i]
        gbest = neg_inf
        garg = -1
        for j in range(n):
            if j >= 2:
                decayed = gbest - PENALTY_GAP if gbest != neg_inf else neg_inf
                candidate = prev[j - 2]
                if candidate != neg_inf:
                    candidate -= PENALTY_GAP
                if candidate > decayed:
                    gbest = candidate
                    garg = j - 2
                else:
                    gbest = decayed
            if text_norm[j] != ch:
                continue
            best_prev = neg_inf
            best_k = -1
            if j > 0 and prev[j - 1] != neg_inf:
                best_prev = prev[j - 1] + BONUS_CONSECUTIVE
                best_k = j - 1
            if gbest > best_prev:
                best_prev = gbest
                best_k = garg
            if best_prev == neg_inf:
                continue
            cur[j] = best_prev + BASE_MATCH + _boundary_bonus(orig_text, text_norm, mapping, j)
            parents[i][j] = best_k
        prev = cur

    best_j = -1
    best_score = neg_inf
    for j in range(n):
        if prev[j] > best_score:
            best_score = prev[j]
            best_j = j
    if best_j < 0 or best_score == neg_inf:
        return None
    positions: list[int] = []
    j = best_j
    for i in range(m - 1, -1, -1):
        if j < 0:
            return None
        positions.append(mapping[j])
        if i > 0:
            j = parents[i][j]
    positions.reverse()
    # Deduplicate original positions while preserving order.
    deduped: list[int] = []
    for pos in positions:
        if not deduped or deduped[-1] != pos:
            deduped.append(pos)
    return best_score, tuple(deduped)


def _positions_to_spans(positions: Iterable[int]) -> tuple[tuple[int, int], ...]:
    ordered = sorted(set(int(p) for p in positions))
    if not ordered:
        return ()
    spans: list[tuple[int, int]] = []
    start = end = ordered[0]
    for pos in ordered[1:]:
        if pos <= end:
            end = max(end, pos)
        elif pos == end + 1:
            end = pos
        else:
            spans.append((start, end + 1))
            start = end = pos
    spans.append((start, end + 1))
    return tuple(spans)


def _merge_spans(spans: Iterable[tuple[int, int]]) -> tuple[tuple[int, int], ...]:
    ordered = sorted((int(s), int(e)) for s, e in spans if e > s)
    if not ordered:
        return ()
    merged: list[tuple[int, int]] = [ordered[0]]
    for start, end in ordered[1:]:
        last_start, last_end = merged[-1]
        if start <= last_end:
            merged[-1] = (last_start, max(last_end, end))
        else:
            merged.append((start, end))
    return tuple(merged)


def _subsequence_field(
    field: str,
    text: str,
    pattern_norm: str,
    weight: float,
) -> FuzzyFieldMatch | None:
    if not text or not pattern_norm:
        return None
    norm, mapping = normalize_text(text)
    if not norm:
        return None
    m = len(pattern_norm)
    exact_index = norm.find(pattern_norm)
    if exact_index >= 0:
        score = 112.0
        if exact_index == 0:
            score += 20.0
        else:
            if _is_boundary_char(norm[exact_index - 1]):
                score += 12.0
        score += min(12.0, (m / max(1, len(norm))) * 12.0)
        positions = tuple(range(exact_index, exact_index + m))
        orig_positions = tuple(mapping[p] for p in positions)
        spans = _positions_to_spans(orig_positions)
        return FuzzyFieldMatch(
            field=field,
            text=text,
            score=score * weight,
            positions=orig_positions,
            spans=spans,
            weight=weight,
        )
    matched = match_subsequence(pattern_norm, norm, text, mapping)
    if matched is None:
        return None
    raw_score, orig_positions = matched
    denominator = m * 52.0 + 24.0
    quality = max(0.0, min(1.15, raw_score / denominator))
    score = quality * 100.0
    return FuzzyFieldMatch(
        field=field,
        text=text,
        score=score * weight,
        positions=orig_positions,
        spans=_positions_to_spans(orig_positions),
        weight=weight,
    )


def fuzzy_field_match(
    field: str,
    text: str,
    pattern: str,
    *,
    weight: float = 1.0,
) -> FuzzyFieldMatch | None:
    """Match a single free-text token against one field."""
    if not text or not pattern:
        return None
    pattern_norm = _normalize_simple(pattern)
    if not pattern_norm:
        return None
    return _subsequence_field(field, text, pattern_norm, weight)


def _typo_threshold(token_len: int) -> int:
    if token_len < TYP0_MIN_TOKEN_LEN:
        return 0
    if token_len <= 4:
        return 1
    if token_len <= 7:
        return 2
    return 2


def typo_field_match(
    field: str,
    text: str,
    token: str,
    *,
    weight: float = 1.0,
    max_distance: int | None = None,
) -> TypoFieldMatch | None:
    """Find a near-miss whole word inside *text* for *token*."""
    if not text or not token:
        return None
    token_norm = _normalize_simple(token)
    if len(token_norm) < TYP0_MIN_TOKEN_LEN:
        return None
    limit = _typo_threshold(len(token_norm)) if max_distance is None else max_distance
    if limit <= 0:
        return None
    best: TypoFieldMatch | None = None
    for match in _WORD_RE.finditer(text):
        word = match.group(0)
        if len(word) < max(2, len(token_norm) - limit):
            continue
        word_norm = _normalize_simple(word)
        distance = damerau_levenshtein(token_norm, word_norm, limit)
        if distance == 0 or distance > limit:
            continue
        max_len = max(len(token_norm), len(word_norm))
        quality = max(0.05, 1.0 - (distance / (max_len + 1.0)))
        score = quality * 58.0 * weight
        candidate = TypoFieldMatch(
            field=field,
            text=text,
            score=score,
            positions=tuple(range(match.start(), match.end())),
            spans=((match.start(), match.end()),),
            typo=True,
            distance=distance,
            weight=weight,
            matched_word=word,
        )
        if best is None or candidate.score > best.score:
            best = candidate
    return best


def merge_highlights(highlights: Iterable[Highlight]) -> tuple[Highlight, ...]:
    by_field: dict[str, list[tuple[int, int]]] = {}
    order: list[str] = []
    for hl in highlights:
        if hl.field not in by_field:
            by_field[hl.field] = []
            order.append(hl.field)
        by_field[hl.field].append((hl.start, hl.end))
    out: list[Highlight] = []
    for field in order:
        for start, end in _merge_spans(by_field[field]):
            out.append(Highlight(start, end, field))
    return tuple(out)


def apply_highlights_plain(
    text: str,
    highlights: Iterable[Highlight],
    *,
    before: str = "[",
    after: str = "]",
) -> str:
    """Small helper for plain-text/tests highlight application."""
    spans: list[tuple[int, int]] = []
    for hl in highlights:
        clamped = hl.clamped(len(text))
        if clamped is not None:
            spans.append((clamped.start, clamped.end))
    merged = _merge_spans(spans)
    if not merged:
        return text
    pieces: list[str] = []
    cursor = 0
    for start, end in merged:
        pieces.append(text[cursor:start])
        pieces.append(before)
        pieces.append(text[start:end])
        pieces.append(after)
        cursor = end
    pieces.append(text[cursor:])
    return "".join(pieces)


def _command_fields(command: Command) -> list[tuple[str, str, float]]:
    fields: list[tuple[str, str, float]] = [
        ("name", command.name, 1.0),
        ("title", command.title, 0.86),
    ]
    for alias in command.aliases:
        fields.append(("alias", alias, 0.78))
    for tag in command.tags:
        fields.append(("tag", tag, 0.62))
    fields.append(("category", command.category, 0.48))
    if command.description:
        fields.append(("description", command.description, 0.34))
    if command.keybinding:
        fields.append(("keybinding", command.keybinding, 0.26))
    if command.usage:
        fields.append(("usage", command.usage, 0.22))
    if command.plugin:
        fields.append(("source", command.plugin, 0.24))
    return [(f, t, w) for f, t, w in fields if t]


def _command_text(command: Command) -> str:
    parts = [
        command.name,
        command.title,
        command.description,
        command.category,
        " ".join(command.tags),
        " ".join(command.aliases),
    ]
    if command.plugin:
        parts.append(command.plugin)
    return _normalize_simple(" ".join(p for p in parts if p))


def _passes_filters(
    command: Command,
    spec: QuerySpec,
    explicit_category: str | None,
    explicit_tag: str | None,
) -> bool:
    category = command.category.strip().lower()
    categories = list(spec.categories)
    if explicit_category:
        categories.append(str(explicit_category).strip().lower())
    for wanted in categories:
        if wanted not in {category, _normalize_simple(category)}:
            return False
    tags = list(spec.tags)
    if explicit_tag:
        tags.append(str(explicit_tag).strip().lower())
    if tags:
        cmd_tags = {t.lower() for t in command.tags}
        for wanted in tags:
            if wanted not in cmd_tags:
                return False
    for flag in spec.flags:
        if flag in {"dangerous", "danger"}:
            if not command.dangerous:
                return False
        elif flag in {"plugin", "from-plugin"}:
            if not command.plugin:
                return False
        elif flag in {"confirm", "confirm-required", "requires-confirmation"}:
            if not command.confirmation_required:
                return False
        elif flag in {"enabled"}:
            if not command.enabled:
                return False
        elif flag in {"hidden"}:
            if not command.hidden:
                return False
        elif flag in {"key", "keybound", "bound"}:
            if not command.keybinding:
                return False
    for key, value in spec.key_filters:
        if key in {"key", "binding"}:
            if not command.keybinding or value not in _normalize_simple(command.keybinding):
                return False
        elif key in {"source", "plugin"}:
            hay = _normalize_simple(command.plugin or command.source)
            if value not in hay:
                return False
    if spec.excludes:
        haystack = _command_text(command)
        for excluded in spec.excludes:
            norm = _normalize_simple(excluded)
            if norm and (norm in haystack or match_subsequence(norm, haystack) is not None):
                return False
    return True


def _best_token_match(
    command: Command,
    fields: Sequence[tuple[str, str, float]],
    token: str,
) -> tuple[FuzzyFieldMatch | None, TypoFieldMatch | None]:
    best: FuzzyFieldMatch | None = None
    for field, text, weight in fields:
        match = fuzzy_field_match(field, text, token, weight=weight)
        if match is not None and (best is None or match.score > best.score):
            best = match
    weak_subsequence = best is None or best.score < 60.0 or best.field in {
        "description",
        "usage",
        "category",
        "keybinding",
    }
    if not weak_subsequence:
        return best, None
    best_typo: TypoFieldMatch | None = None
    for field, text, weight in fields:
        if field in {"description", "usage"}:
            continue
        tm = typo_field_match(field, text, token, weight=weight)
        if tm is not None and (best_typo is None or tm.score > best_typo.score):
            best_typo = tm
    if best_typo is not None and (best is None or best_typo.score > best.score):
        return None, best_typo
    return best, None


def _suggest_commands(
    commands: Sequence[Command],
    spec: QuerySpec,
    *,
    limit: int = 5,
    score_boost: Callable[[Command], float] | None = None,
    exclude_names: set[str] | None = None,
) -> tuple[DidYouMean, ...]:
    tokens = spec.raw_tokens or spec.text_tokens
    if not tokens:
        return ()
    if exclude_names is None:
        exclude_names = set()
    scored: dict[str, DidYouMean] = {}
    for command in commands:
        if command.name in exclude_names:
            continue
        fields = _command_fields(command)
        # Vocabulary: words from name parts, title, aliases, tags.
        vocab: list[tuple[str, str]] = []
        for field_name, text, _weight in fields:
            if field_name in {"description", "usage"}:
                continue
            for word_match in _WORD_RE.finditer(text):
                word = word_match.group(0)
                if len(word) >= 2:
                    vocab.append((word, word_match.group(0)))
        if not vocab:
            continue
        for token in tokens:
            token_norm = _normalize_simple(token)
            if len(token_norm) < TYP0_MIN_TOKEN_LEN:
                continue
            limit_distance = _typo_threshold(len(token_norm))
            best_word: str | None = None
            best_distance = limit_distance + 1
            for word in vocab:
                word_norm = _normalize_simple(word[0])
                if abs(len(word_norm) - len(token_norm)) > limit_distance:
                    continue
                dist = damerau_levenshtein(token_norm, word_norm, limit_distance)
                if dist == 0:
                    continue
                if dist < best_distance:
                    best_distance = dist
                    best_word = word[0]
            if best_word is None or best_distance > limit_distance:
                continue
            boost = 0.0
            if score_boost is not None:
                try:
                    boost = float(score_boost(command))
                except Exception:
                    boost = 0.0
            score = (100.0 / (1.0 + best_distance * 2.0)) + min(boost, 20.0)
            existing = scored.get(command.name)
            if existing is None or score > existing.score:
                scored[command.name] = DidYouMean(
                    command=command,
                    query_token=str(token),
                    matched_word=best_word,
                    distance=int(best_distance),
                    score=score,
                    label=command.name,
                )
    ranked = sorted(
        scored.values(),
        key=lambda s: (-s.score, s.distance, s.command.name),
    )
    return tuple(ranked[: max(0, limit)])


def did_you_mean(
    commands: Sequence[Command],
    query: str,
    *,
    limit: int = 5,
    score_boost: Callable[[Command], float] | None = None,
) -> tuple[DidYouMean, ...]:
    """Return did-you-mean suggestions for *query* across *commands*."""
    spec = parse_query(query)
    return _suggest_commands(commands, spec, limit=limit, score_boost=score_boost)


def search_commands(
    commands: Iterable[Command],
    query: str = "",
    *,
    limit: int = 50,
    score_boost: Callable[[Command], float] | None = None,
    category: str | None = None,
    tag: str | None = None,
    include_hidden: bool = False,
    extra_predicate: Callable[[Command], bool] | None = None,
    suggestion_limit: int = 5,
) -> SearchResult:
    """Search *commands* and return ranked matches with highlights."""
    all_commands = list(commands)
    spec = parse_query(query)
    matched: list[CommandMatch] = []
    filtered_out = 0
    used_typo_any = False

    eligible: list[Command] = []
    for command in all_commands:
        if not command.enabled:
            filtered_out += 1
            continue
        if command.hidden and not include_hidden and not (spec.flags and "hidden" in spec.flags):
            filtered_out += 1
            continue
        if not _passes_filters(command, spec, category, tag):
            filtered_out += 1
            continue
        if extra_predicate is not None and not extra_predicate(command):
            filtered_out += 1
            continue
        eligible.append(command)

    if not spec.text_tokens:
        for command in eligible:
            boost = 0.0
            if score_boost is not None:
                try:
                    boost = float(score_boost(command))
                except Exception:
                    boost = 0.0
            reason = "filter" if spec.is_filter_only else "recent"
            matched.append(
                CommandMatch(
                    command=command,
                    score=boost,
                    query=spec.raw,
                    frecency=boost,
                    reason=reason,
                )
            )
        matched.sort(key=lambda m: (-m.score, m.command.name.lower()))
        limited = matched[: max(0, limit)]
        return SearchResult(
            query=spec.raw,
            matches=tuple(limited),
            suggestions=(),
            total_commands=len(all_commands),
            filtered_out=filtered_out,
            category_filter=category,
            used_typo=False,
        )

    for command in eligible:
        fields = _command_fields(command)
        total_score = 0.0
        highlights: list[Highlight] = []
        matched_fields: list[str] = []
        typo_distances: list[int] = []
        all_name = True
        failed = False
        for token in spec.text_tokens:
            sub_match, typo_match = _best_token_match(command, fields, token)
            chosen = sub_match if sub_match is not None else typo_match
            if chosen is None:
                failed = True
                break
            total_score += chosen.score
            if chosen.field not in matched_fields:
                matched_fields.append(chosen.field)
            if chosen.field != "name":
                all_name = False
            for start, end in chosen.spans:
                highlights.append(Highlight(start, end, chosen.field))
            if chosen.typo:
                typo_distances.append(chosen.distance)
                used_typo_any = True
        if failed:
            continue
        total_score += 6.0 * len(spec.text_tokens)
        if all_name:
            total_score += 10.0
        if score_boost is not None:
            try:
                boost = float(score_boost(command))
            except Exception:
                boost = 0.0
        else:
            boost = 0.0
        total_score += boost
        typo_distance = max(typo_distances) if typo_distances else None
        if typo_distance is not None:
            reason = "typo"
        elif matched_fields and matched_fields[0] in {"name", "title", "alias"}:
            reason = "match"
        else:
            reason = "related"
        matched.append(
            CommandMatch(
                command=command,
                score=total_score,
                highlights=merge_highlights(highlights),
                query=spec.raw,
                matched_fields=tuple(matched_fields),
                typo_distance=typo_distance,
                frecency=boost,
                reason=reason,
            )
        )

    matched.sort(key=lambda m: (-m.score, m.command.name.lower()))
    limited = matched[: max(0, limit)]
    suggestions: tuple[DidYouMean, ...] = ()
    top_is_typo = bool(limited and limited[0].typo_distance is not None)
    if not limited or top_is_typo:
        exclude = {m.command.name for m in limited} if not limited else set()
        suggestions = _suggest_commands(
            eligible,
            spec,
            limit=suggestion_limit,
            score_boost=score_boost,
            exclude_names=exclude,
        )
    used_typo = bool(limited and any(m.typo_distance is not None for m in limited[:3]))
    return SearchResult(
        query=spec.raw,
        matches=tuple(limited),
        suggestions=suggestions,
        total_commands=len(all_commands),
        filtered_out=filtered_out,
        category_filter=category,
        used_typo=used_typo,
    )

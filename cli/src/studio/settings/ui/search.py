"""Search index, debouncing and fuzzy matching for the settings browser.

Pure Python / stdlib only.  The index precomputes lowercase haystacks for every
knob at construction time so searching 1000+ knobs stays fast; filtering and
ranking are deterministic and independent of Textual/Rich.
"""

from __future__ import annotations

import heapq
import threading
import time
from dataclasses import dataclass
from typing import Any, Callable, Iterable, Optional, Sequence

from .knobs import KnobCatalog, KnobField


# ---------------------------------------------------------------------------
# Debouncing (injectable scheduler keeps this testable without sleeping)
# ---------------------------------------------------------------------------
class TimerHandle:
    """Cancellable handle returned by schedulers."""

    def cancel(self) -> None:  # pragma: no cover - interface
        pass


class _ThreadTimerHandle(TimerHandle):
    def __init__(self, timer: "threading.Timer") -> None:
        self._timer = timer

    def cancel(self) -> None:
        try:
            self._timer.cancel()
        except Exception:
            pass


class ThreadingScheduler:
    """Default scheduler backed by daemon ``threading.Timer`` objects."""

    def call_later(self, delay: float, callback: Callable[[], None]) -> TimerHandle:
        timer = threading.Timer(max(0.0, float(delay)), callback)
        timer.daemon = True
        timer.start()
        return _ThreadTimerHandle(timer)


class _ManualHandle(TimerHandle):
    def __init__(self, scheduler: "ManualScheduler", identifier: int) -> None:
        self.scheduler = scheduler
        self.identifier = identifier
        self.cancelled = False

    def cancel(self) -> None:
        self.cancelled = True


class ManualScheduler:
    """Deterministic virtual-clock scheduler for tests and headless usage.

    ``advance(seconds)`` runs callbacks whose due time has arrived.  The
    ``time`` attribute mirrors ``time.monotonic`` semantics.
    """

    def __init__(self) -> None:
        self.time: float = 0.0
        self._counter: int = 0
        self._queue: list[tuple[float, int, Callable[[], None], _ManualHandle]] = []

    def call_later(self, delay: float, callback: Callable[[], None]) -> TimerHandle:
        self._counter += 1
        handle = _ManualHandle(self, self._counter)
        due = self.time + max(0.0, float(delay))
        heapq.heappush(self._queue, (due, self._counter, callback, handle))
        return handle

    def advance(self, seconds: float) -> int:
        target = self.time + max(0.0, float(seconds))
        ran = 0
        while self._queue and self._queue[0][0] <= target:
            due, _counter, callback, handle = heapq.heappop(self._queue)
            if handle.cancelled:
                continue
            self.time = due
            ran += 1
            try:
                callback()
            except Exception:
                pass
        self.time = target
        return ran

    @property
    def pending(self) -> int:
        return sum(1 for _due, _counter, _cb, handle in self._queue if not handle.cancelled)


class Debouncer:
    """Trailing-edge debouncer with explicit ``flush``/``cancel``."""

    def __init__(
        self,
        delay: float = 0.06,
        scheduler: Optional[Any] = None,
    ) -> None:
        self.delay = max(0.0, float(delay))
        self.scheduler = scheduler or ThreadingScheduler()
        self._handle: Optional[TimerHandle] = None
        self._pending: Optional[Callable[[], None]] = None
        self._generation = 0

    @property
    def pending(self) -> bool:
        return self._pending is not None

    def schedule(self, callback: Callable[[], None], delay: Optional[float] = None) -> None:
        self.cancel()
        self._pending = callback
        self._generation += 1
        generation = self._generation
        wait = self.delay if delay is None else max(0.0, float(delay))

        def fire() -> None:
            if generation != self._generation:
                return
            pending = self._pending
            self._pending = None
            self._handle = None
            if pending is not None:
                pending()

        if wait <= 0:
            fire()
        else:
            self._handle = self.scheduler.call_later(wait, fire)

    def cancel(self) -> None:
        self._generation += 1
        if self._handle is not None:
            try:
                self._handle.cancel()
            except Exception:
                pass
        self._handle = None
        self._pending = None

    def flush(self) -> bool:
        """Run the pending callback immediately, if any."""

        pending = self._pending
        self.cancel()
        if pending is not None:
            pending()
            return True
        return False


# ---------------------------------------------------------------------------
# Search data structures
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class SearchResult:
    """One ranked search hit."""

    key: str
    score: float
    match_kind: str
    matched_tokens: tuple[str, ...]
    knob: KnobField

    def to_dict(self) -> dict[str, Any]:
        return {
            "key": self.key,
            "score": self.score,
            "match_kind": self.match_kind,
            "matched_tokens": list(self.matched_tokens),
        }


@dataclass(frozen=True)
class _Entry:
    knob: KnobField
    order: int
    key_l: str
    label_l: str
    section_l: str
    group_l: str
    tags_l: str
    tag_set: frozenset[str]
    choices_l: str
    desc_l: str
    haystack: str
    key_parts: tuple[str, ...]
    label_words: tuple[str, ...]


def _is_subsequence(needle: str, haystack: str) -> bool:
    if not needle:
        return True
    iterator = iter(haystack)
    return all(ch in iterator for ch in needle)


def _subsequence_span(needle: str, haystack: str) -> tuple[bool, int]:
    """Return ``(matched, span_length)`` for a subsequence match."""

    start = -1
    last = -1
    position = 0
    for ch in needle:
        found = haystack.find(ch, position)
        if found < 0:
            return False, 0
        if start < 0:
            start = found
        last = found
        position = found + 1
    return True, (last - start + 1) if start >= 0 else 0


class SearchIndex:
    """Precomputed searchable index over a :class:`KnobCatalog`."""

    def __init__(self, catalog: KnobCatalog) -> None:
        self.catalog = catalog
        self._entries: tuple[_Entry, ...] = tuple(
            self._build_entry(knob, index) for index, knob in enumerate(catalog.fields)
        )
        self._by_key = {entry.knob.key: entry for entry in self._entries}
        self._cache: dict[str, tuple[SearchResult, ...]] = {}
        self.build_time_ms: float = 0.0

    @staticmethod
    def _build_entry(knob: KnobField, order: int) -> _Entry:
        key_l = knob.key.casefold()
        label_l = knob.label.casefold()
        section_l = knob.section.casefold()
        group_l = knob.group.casefold()
        tags_l = " ".join(tag.casefold() for tag in knob.tags)
        choices_l = " ".join(knob.choice_label(value).casefold() for value in knob.enum)
        desc_l = knob.description.casefold()
        haystack = " ".join(
            part
            for part in (
                key_l,
                label_l,
                section_l,
                group_l,
                tags_l,
                choices_l,
                desc_l,
                knob.kind.value,
                " ".join(str(c.casefold()) for c in knob.tags),
            )
            if part
        )
        key_parts = tuple(part for part in key_l.replace("/", ".").replace("_", ".").split(".") if part)
        label_words = tuple(word for word in label_l.replace("-", " ").split() if word)
        return _Entry(
            knob=knob,
            order=order,
            key_l=key_l,
            label_l=label_l,
            section_l=section_l,
            group_l=group_l,
            tags_l=tags_l,
            tag_set=frozenset(tag.casefold() for tag in knob.tags),
            choices_l=choices_l,
            desc_l=desc_l,
            haystack=haystack,
            key_parts=key_parts,
            label_words=label_words,
        )

    def __len__(self) -> int:
        return len(self._entries)

    def entry(self, key: str) -> Optional[_Entry]:
        return self._by_key.get(key)

    def clear_cache(self) -> None:
        self._cache.clear()

    def query(self, query: str) -> list[SearchResult]:
        """Return ranked results for *query* (empty query returns all knobs)."""

        key = str(query or "")
        cached = self._cache.get(key)
        if cached is not None:
            return list(cached)
        tokens = [token.casefold() for token in key.split() if token.strip()]
        if not tokens:
            results = tuple(
                SearchResult(
                    key=entry.knob.key,
                    score=0.0,
                    match_kind="all",
                    matched_tokens=(),
                    knob=entry.knob,
                )
                for entry in self._entries
            )
            self._cache[key] = results
            return list(results)

        phrase = " ".join(tokens)
        substring_hits: list[tuple[float, int, SearchResult]] = []
        fuzzy_hits: list[tuple[float, int, SearchResult]] = []
        for entry in self._entries:
            haystack = entry.haystack
            if all(token in haystack for token in tokens):
                score = self._score_substring(entry, tokens, phrase)
                substring_hits.append(
                    (
                        score,
                        entry.order,
                        SearchResult(
                            key=entry.knob.key,
                            score=score,
                            match_kind=(
                                "exact"
                                if phrase == entry.key_l
                                or phrase == entry.label_l
                                or phrase in entry.key_parts
                                else "substring"
                            ),
                            matched_tokens=tuple(tokens),
                            knob=entry.knob,
                        ),
                    )
                )
                continue
            if len(phrase) < 2:
                continue
            fuzzy = self._try_fuzzy(entry, tokens, phrase)
            if fuzzy is not None:
                score, matched = fuzzy
                fuzzy_hits.append(
                    (
                        score,
                        entry.order,
                        SearchResult(
                            key=entry.knob.key,
                            score=score,
                            match_kind="fuzzy",
                            matched_tokens=matched,
                            knob=entry.knob,
                        ),
                    )
                )
        substring_hits.sort(key=lambda row: (-row[0], row[1]))
        fuzzy_hits.sort(key=lambda row: (-row[0], row[1]))
        results = tuple([row[2] for row in substring_hits] + [row[2] for row in fuzzy_hits])
        self._cache[key] = results
        return list(results)

    @staticmethod
    def _score_substring(entry: _Entry, tokens: Sequence[str], phrase: str) -> float:
        score = 0.0
        if phrase == entry.key_l or phrase == entry.label_l:
            return 100.0
        if phrase in entry.key_parts:
            score += 40.0
        if entry.key_l.startswith(phrase):
            score += 30.0
        if entry.label_l.startswith(phrase):
            score += 28.0
        if phrase in entry.key_l:
            score += 20.0
        if phrase in entry.label_l:
            score += 18.0
        for token in tokens:
            if token == entry.key_l:
                score += 35.0
            elif token in entry.key_parts:
                score += 16.0
            elif token in entry.label_words:
                score += 14.0
            elif entry.key_l.startswith(token):
                score += 12.0
            elif token in entry.key_l:
                score += 8.0
            if entry.label_l.startswith(token):
                score += 7.0
            elif token in entry.label_l:
                score += 5.0
            if token in entry.tag_set:
                score += 9.0
            elif token in entry.tags_l:
                score += 4.0
            if token in entry.choices_l:
                score += 3.0
            if token in entry.section_l or token in entry.group_l:
                score += 2.0
            if token in entry.desc_l:
                score += 1.0
        # Prefer more specific fields when a token matches several.
        if len(tokens) > 1:
            score += 4.0
        return score

    @staticmethod
    def _try_fuzzy(
        entry: _Entry, tokens: Sequence[str], phrase: str
    ) -> Optional[tuple[float, tuple[str, ...]]]:
        # Fuzzy subsequence is matched against key + label + tags only; this
        # avoids noisy hits scattered across long prose descriptions.
        target = " ".join((entry.key_l, entry.label_l, entry.tags_l))
        matched: list[str] = []
        total_span = 0
        for token in tokens:
            if token in target:
                matched.append(token)
                total_span += len(token)
                continue
            ok, span = _subsequence_span(token, target)
            if not ok:
                return None
            matched.append(token)
            total_span += max(len(token), span)
        # Keep fuzzy results below substring results.
        score = max(0.1, 10.0 - (total_span / max(1, len(tokens))) * 0.2 - max(0, len(phrase) - len(target)) * 0.1)
        if score > 9.5:
            score = 9.5
        return score, tuple(matched)


__all__ = [
    "Debouncer",
    "ManualScheduler",
    "SearchIndex",
    "SearchResult",
    "ThreadingScheduler",
    "TimerHandle",
]

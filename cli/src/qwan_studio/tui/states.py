"""Screen state model and state registry for snapshot tests."""

from __future__ import annotations

from enum import Enum


class ScreenState(str, Enum):
    empty = "empty"
    loading = "loading"
    populated = "populated"
    error = "error"


# Special states used by snapshot matrix beyond the four core states.
ABSTAINED = "abstained"
CAPABILITY_GAP = "capability-gap"
GATE_FAILED = "gate-failed"
STALE = "stale"

SCREEN_STATES = {
    "home": [ScreenState.empty, ScreenState.loading, ScreenState.populated, ScreenState.error],
    "ask": [ScreenState.empty, ScreenState.loading, ScreenState.populated,
            ScreenState.error, ABSTAINED],
    "proof": [ScreenState.empty, ScreenState.loading, ScreenState.populated, ScreenState.error],
    "diff": [ScreenState.empty, ScreenState.loading, ScreenState.populated, ScreenState.error],
    "bank": [ScreenState.empty, ScreenState.loading, ScreenState.populated,
             ScreenState.error, CAPABILITY_GAP],
    "dataset": [ScreenState.empty, ScreenState.loading, ScreenState.populated, ScreenState.error],
    "runs": [ScreenState.empty, ScreenState.loading, ScreenState.populated, ScreenState.error],
    "eval": [ScreenState.empty, ScreenState.loading, ScreenState.populated, ScreenState.error],
    "verify": [ScreenState.empty, ScreenState.loading, ScreenState.populated, ScreenState.error],
    "preferences": [ScreenState.empty, ScreenState.loading, ScreenState.populated, ScreenState.error],
    "help": [ScreenState.empty, ScreenState.loading, ScreenState.populated, ScreenState.error],
}


def state_labels(screen: str) -> list[str]:
    return [s.value if isinstance(s, ScreenState) else s for s in SCREEN_STATES.get(screen, [])]

"""Studio client protocol and fake implementation for TUI development.

The TUI is a thin typed client: screens never import engine/daemon/store/sqlite3
or the bridge protocol. They talk to a `StudioClient` whose methods return frozen
view-models. Track 2 owns the real daemon-backed client; this file defines the
protocol contract the TUI depends on. A `FakeClient` lives in the test harness.
"""

from __future__ import annotations

import abc
import time
from collections.abc import Awaitable, Callable
from typing import Any, Protocol, runtime_checkable

from qwan_studio.tui.viewmodels import (
    AnswerVM,
    BankVM,
    DiffVM,
    HomeVM,
    ProofVM,
    RunVM,
    SettingsVM,
    VerifyVM,
    DatasetRecordVM,
    CommandVM,
)


@runtime_checkable
class StudioClient(Protocol):
    """Async client boundary between the TUI and the studio core/daemon."""

    # ---- lifecycle -----------------------------------------------------
    async def connect(self) -> None: ...
    async def close(self) -> None: ...

    # ---- home / navigation --------------------------------------------
    async def home(self) -> HomeVM: ...
    async def sessions(self) -> list[str]: ...

    # ---- ask -----------------------------------------------------------
    async def ask(
        self,
        question: str,
        *,
        session_id: str | None = None,
        threshold: float = 0.5,
        spectral_gap: float = 0.25,
        creativity: int = 0,
        pushback: int = 0,
        allow_abstain: bool = True,
        context_turns: int = 2,
    ) -> AnswerVM: ...
    async def cancel_ask(self, session_id: str | None = None) -> None: ...

    # ---- proof ---------------------------------------------------------
    async def proof_get(self, proof_id: str) -> ProofVM: ...
    async def proof_subgraph(self, proof_id: str, node: str, depth: int = 2) -> ProofVM: ...
    async def proof_verify(self, proof_id: str, *, independent: bool = True) -> VerifyVM: ...
    async def proof_export(self, proof_id: str, fmt: str = "json") -> str: ...
    async def proof_diff(self, a: str, b: str) -> DiffVM: ...

    # ---- bank ----------------------------------------------------------
    async def bank_inspect(self, path: str | None = None) -> BankVM: ...
    async def bank_sections(self, bank_id: str) -> list[dict[str, Any]]: ...

    # ---- runs / dataset / eval ----------------------------------------
    async def runs_list(self) -> RunVM: ...  # Returns RunsVM actually; keep name for now
    async def dataset_list(self) -> list[DatasetRecordVM]: ...
    async def verify_certificate(self, path_or_json: str, *, independent: bool = True) -> VerifyVM: ...

    # ---- settings / commands ------------------------------------------
    async def settings(self) -> SettingsVM: ...
    async def commands(self) -> list[CommandVM]: ...
    async def invoke(self, command_id: str, context: dict[str, Any] | None = None) -> Any: ...

    # ---- theme / misc --------------------------------------------------
    async def theme_list(self) -> list[str]: ...
    async def theme_set(self, name: str) -> None: ...
    async def screendump(self) -> str: ...

    # ---- events --------------------------------------------------------
    on_event: Callable[[dict[str, Any]], Awaitable[None]] | None = None


class ClientError(Exception):
    """Raised by the client on protocol/service errors."""

    def __init__(self, code: str, message: str, *, retryable: bool = False,
                 details: dict[str, Any] | None = None, hint: str = "") -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.retryable = retryable
        self.details = details or {}
        self.hint = hint


def now_monotonic() -> float:
    return time.monotonic()

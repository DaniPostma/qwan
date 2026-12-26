"""Persistent benchmark run history (JSON, atomic writes)."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional

from .models import RunResult, SCHEMA_VERSION, utc_now_iso

DEFAULT_HISTORY_RELATIVE = Path(".qwan") / "bench" / "history.json"


class HistoryError(Exception):
    """Raised for unreadable, malformed or ambiguous history data."""


class HistoryStore:
    """JSON-backed benchmark history store.

    Runs are stored chronologically (oldest first) in ``runs``. Public listing
    helpers return newest-first unless documented otherwise.
    """

    def __init__(self, path: Optional[Path] = None, *, max_runs: int = 100) -> None:
        if int(max_runs) < 1:
            raise ValueError("max_runs must be >= 1")
        self.path = Path(path) if path is not None else DEFAULT_HISTORY_RELATIVE
        self.max_runs = int(max_runs)

    @classmethod
    def default(cls, root: Optional[Path] = None, *, max_runs: int = 100) -> "HistoryStore":
        base = Path(root) if root is not None else Path.cwd()
        return cls(base / DEFAULT_HISTORY_RELATIVE, max_runs=max_runs)

    def exists(self) -> bool:
        return self.path.is_file()

    def _read_document(self) -> Dict[str, Any]:
        if not self.path.exists():
            return {"schema_version": SCHEMA_VERSION, "updated_at": None, "runs": []}
        try:
            raw = self.path.read_text(encoding="utf-8")
        except OSError as exc:
            raise HistoryError(f"unable to read history {self.path}: {exc}") from exc
        if not raw.strip():
            return {"schema_version": SCHEMA_VERSION, "updated_at": None, "runs": []}
        try:
            document = json.loads(raw)
        except json.JSONDecodeError as exc:
            raise HistoryError(f"malformed history JSON {self.path}: {exc}") from exc
        if not isinstance(document, dict):
            raise HistoryError(f"history {self.path} must be a JSON object")
        runs = document.get("runs")
        if runs is None:
            document["runs"] = []
        elif not isinstance(runs, list):
            raise HistoryError(f"history {self.path}: 'runs' must be a list")
        return document

    def load_runs(self) -> List[RunResult]:
        """Return stored runs chronologically (oldest first)."""

        document = self._read_document()
        results: List[RunResult] = []
        for index, item in enumerate(document.get("runs") or []):
            if not isinstance(item, dict):
                raise HistoryError(
                    f"history {self.path}: run entry {index} must be a JSON object"
                )
            try:
                results.append(RunResult.from_dict(item))
            except Exception as exc:
                raise HistoryError(
                    f"history {self.path}: invalid run entry {index}: {exc}"
                ) from exc
        return results

    def save_runs(self, runs: List[RunResult]) -> None:
        """Atomically persist an explicit chronological list of runs."""

        pruned = list(runs)[-self.max_runs :]
        document = {
            "schema_version": SCHEMA_VERSION,
            "updated_at": utc_now_iso(),
            "runs": [run.to_dict() for run in pruned],
        }
        self.path.parent.mkdir(parents=True, exist_ok=True)
        tmp_path = self.path.with_name(
            f".{self.path.name}.tmp.{os.getpid()}"
        )
        try:
            with open(tmp_path, "w", encoding="utf-8") as handle:
                json.dump(document, handle, indent=2, sort_keys=False)
                handle.write("\n")
                handle.flush()
                os.fsync(handle.fileno())
            os.replace(tmp_path, self.path)
        except OSError as exc:
            try:
                if tmp_path.exists():
                    tmp_path.unlink()
            except OSError:
                pass
            raise HistoryError(f"unable to write history {self.path}: {exc}") from exc

    def save_run(self, run: RunResult) -> None:
        """Append or replace a run and prune to ``max_runs``."""

        runs = self.load_runs()
        replaced = False
        for index, existing in enumerate(runs):
            if existing.run_id == run.run_id:
                runs[index] = run
                replaced = True
                break
        if not replaced:
            runs.append(run)
        self.save_runs(runs)

    def list_runs(self, limit: Optional[int] = None) -> List[RunResult]:
        """Return runs newest-first, optionally limited."""

        runs = list(reversed(self.load_runs()))
        if limit is not None:
            if int(limit) < 0:
                raise ValueError("limit must be >= 0")
            runs = runs[: int(limit)]
        return runs

    def get(self, run_id: str) -> Optional[RunResult]:
        for run in self.load_runs():
            if run.run_id == run_id:
                return run
        return None

    def _match_prefix(self, prefix: str, runs: List[RunResult]) -> RunResult:
        exact = [run for run in runs if run.run_id == prefix]
        if len(exact) == 1:
            return exact[0]
        matches = [run for run in runs if run.run_id.startswith(prefix)]
        if not matches:
            raise HistoryError(f"no benchmark run matches {prefix!r} in {self.path}")
        if len(matches) > 1:
            ids = ", ".join(run.run_id for run in matches[:5])
            raise HistoryError(f"ambiguous run reference {prefix!r}; matches: {ids}")
        return matches[0]

    def resolve(
        self,
        ref: Optional[str] = None,
        *,
        exclude_run_id: Optional[str] = None,
    ) -> Optional[RunResult]:
        """Resolve ``None``/``latest``/``previous``/run-id-or-prefix to a run.

        ``latest`` returns the newest run excluding ``exclude_run_id``
        (typically the candidate run). ``previous`` returns the run
        chronologically before ``exclude_run_id`` (or the second-newest run
        when no exclusion is given). Returns ``None`` when no eligible run
        exists. Explicit references raise :class:`HistoryError` when not found
        or ambiguous.
        """

        runs = self.load_runs()
        if exclude_run_id is not None:
            candidates = [run for run in runs if run.run_id != exclude_run_id]
        else:
            candidates = list(runs)

        key = "latest" if ref is None or str(ref).strip() == "" else str(ref).strip()
        if key == "latest":
            return candidates[-1] if candidates else None
        if key == "previous":
            if exclude_run_id is not None:
                for index, run in enumerate(runs):
                    if run.run_id == exclude_run_id:
                        earlier = [item for item in runs[:index] if item.run_id != exclude_run_id]
                        return earlier[-1] if earlier else None
                return candidates[-1] if candidates else None
            return candidates[-2] if len(candidates) >= 2 else None
        # Explicit reference may legitimately name an excluded id.
        return self._match_prefix(key, runs)

    def delete_run(self, run_id: str) -> bool:
        runs = self.load_runs()
        remaining = [run for run in runs if run.run_id != run_id]
        if len(remaining) == len(runs):
            return False
        self.save_runs(remaining)
        return True

    def clear(self) -> None:
        self.save_runs([])

    def prune(self, keep: Optional[int] = None) -> int:
        """Keep only the newest ``keep`` runs; returns number removed."""

        limit = self.max_runs if keep is None else int(keep)
        if limit < 0:
            raise ValueError("keep must be >= 0")
        runs = self.load_runs()
        if len(runs) <= limit:
            return 0
        removed = len(runs) - limit
        self.save_runs(runs[-limit:] if limit > 0 else [])
        return removed

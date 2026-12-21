"""Runs / jobs service backed by the workspace store (§4.8 jobs, §6.1.2 runs)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel, Field

from ..api.base import ServiceError

__all__ = ["JobsRequest", "JobsService"]

_ACTIVE = ("queued", "running", "verifying", "promoting")


class JobsRequest(BaseModel):
    kind: str = "compile"
    params: dict = Field(default_factory=dict)


class JobsService:
    def __init__(self, store=None) -> None:
        self.store = store

    def _need_store(self):
        if self.store is None:
            raise ServiceError("INTERNAL", "workspace store is unavailable",
                               hint="run `qwan-studio init .`")
        return self.store

    def submit(self, req: JobsRequest) -> dict[str, Any]:
        raise ServiceError("CAPABILITY_GAP", "job scheduler not yet wired (M2)",
                           hint="use `qwan-studio compile` / `qwan-studio ask` directly")

    # -- reads ---------------------------------------------------------
    def list(self, *, status: str = "all", kind: str | None = None,
             limit: int = 20, after: str | None = None) -> dict[str, Any]:
        store = self._need_store()
        sql = "SELECT * FROM runs WHERE 1=1"
        params: list[Any] = []
        if status == "active":
            sql += " AND status IN ('queued','running','verifying','promoting')"
        elif status == "finished":
            sql += " AND status NOT IN ('queued','running','verifying','promoting')"
        if kind:
            sql += " AND kind = ?"
            params.append(kind)
        if after:
            sql += " AND created_at < ?"
            params.append(after)
        sql += " ORDER BY created_at DESC LIMIT ?"
        params.append(max(1, int(limit)))
        rows = [dict(r) for r in store.fetchall(sql, tuple(params))]
        return {"schema_version": 1, "kind": "runs.list.result", "status": "ok",
                "runs": rows, "count": len(rows)}

    def get(self, run_id: str, *, events: bool = False, after_seq: int = 0,
            limit: int = 500) -> dict[str, Any]:
        store = self._need_store()
        row = store.fetchone("SELECT * FROM runs WHERE id=?", (run_id,))
        if not row:
            raise ServiceError("JOB_NOT_FOUND", f"no run {run_id}",
                               hint="run `qwan-studio runs list`")
        data = dict(row)
        if events:
            ev_rows = store.fetchall(
                "SELECT * FROM run_events WHERE run_id=? AND seq > ? ORDER BY seq LIMIT ?",
                (run_id, after_seq, max(1, int(limit))))
            data["events"] = [dict(r) for r in ev_rows]
        return {"schema_version": 1, "kind": "run.show.result", "status": "ok", **data}

    # -- mutations -----------------------------------------------------
    def cancel(self, run_id: str, *, force: bool = False, read_only: bool = False) -> dict[str, Any]:
        if read_only:
            raise ServiceError("READ_ONLY_BLOCKED", "cannot cancel runs in read-only mode",
                               hint="re-run without --read-only")
        store = self._need_store()
        row = store.fetchone("SELECT * FROM runs WHERE id=?", (run_id,))
        if not row:
            raise ServiceError("JOB_NOT_FOUND", f"no run {run_id}",
                               hint="run `qwan-studio runs list`")
        if row["status"] not in _ACTIVE:
            return {"schema_version": 1, "kind": "jobs.cancel.result", "status": "ok",
                    "job_id": run_id, "run_id": run_id, "state": row["status"],
                    "already_finished": True}
        new_status = "cancelled"
        conn = store.writer()
        conn.execute("UPDATE runs SET status=?, stop_reason=?, ended_at=strftime('%Y-%m-%dT%H:%M:%fZ','now') WHERE id=?",
                     (new_status, "force" if force else "cancelled", run_id))
        conn.commit()
        seq = (store.fetchone("SELECT COALESCE(MAX(seq),0) AS m FROM run_events WHERE run_id=?",
                              (run_id,)) or {"m": 0})["m"] + 1
        conn.execute(
            "INSERT INTO run_events (run_id, seq, ts, kind, phase, subphase, level, payload_json) "
            "VALUES (?, ?, strftime('%Y-%m-%dT%H:%M:%fZ','now'), 'job.event', 'cancelled', NULL, 'warn', ?)",
            (run_id, seq, '{"cancelled": true}'))
        conn.commit()
        return {"schema_version": 1, "kind": "jobs.cancel.result", "status": "ok",
                "job_id": run_id, "run_id": run_id, "state": new_status,
                "force": force, "already_finished": False}

    def promote(self, run_id: str, *, to: str | None = None,
                allow_regression: bool = False, dry_run: bool = False,
                read_only: bool = False) -> dict[str, Any]:
        if read_only:
            raise ServiceError("READ_ONLY_BLOCKED", "cannot promote runs in read-only mode",
                               hint="re-run without --read-only")
        store = self._need_store()
        row = store.fetchone("SELECT * FROM runs WHERE id=?", (run_id,))
        if not row:
            raise ServiceError("JOB_NOT_FOUND", f"no run {run_id}",
                               hint="run `qwan-studio runs list`")
        if row["status"] != "completed":
            raise ServiceError("PROMOTION_REFUSED",
                               f"run {run_id} is {row['status']}, not completed",
                               hint="wait for the run to finish or pick a completed run")
        bank_path = row["bank_path"]
        if not bank_path or not Path(bank_path).exists():
            raise ServiceError("BANK_NOT_FOUND", f"challenger bank for run {run_id} is missing",
                               hint="re-run the job to produce a challenger bank")
        target = Path(to or "compiled/qwan.qbin")
        already = Path(target).exists() and row["bank_digest"] and \
            store.fetchone("SELECT 1 FROM runs WHERE bank_path=? AND status='completed' AND id!=?",
                           (str(target), run_id)) is not None
        result = {"schema_version": 1, "kind": "runs.promote.result", "status": "ok",
                  "run_id": run_id, "from": bank_path, "to": str(target),
                  "allow_regression": allow_regression, "dry_run": dry_run,
                  "promoted": False, "already_promoted": False}
        if dry_run:
            result["would_promote"] = True
            return result
        target.parent.mkdir(parents=True, exist_ok=True)
        if target.exists():
            archive = target.parent / "archive"
            archive.mkdir(parents=True, exist_ok=True)
            prev = archive / f"{row['bank_digest'] or 'previous'}.qbin".replace(":", "_")
            if not prev.exists():
                import shutil
                shutil.copy2(target, prev)
        tmp = target.with_suffix(".qbin.tmp")
        import shutil
        shutil.copy2(bank_path, tmp)
        tmp.replace(target)
        conn = store.writer()
        conn.execute("UPDATE runs SET status='completed', stop_reason=? WHERE id=?",
                     ("promoted-allow-regression" if allow_regression else "promoted", run_id))
        conn.commit()
        result["promoted"] = True
        return result

    def resume(self, run_id: str, *, read_only: bool = False) -> dict[str, Any]:
        if read_only:
            raise ServiceError("READ_ONLY_BLOCKED", "cannot resume runs in read-only mode",
                               hint="re-run without --read-only")
        store = self._need_store()
        row = store.fetchone("SELECT * FROM runs WHERE id=?", (run_id,))
        if not row:
            raise ServiceError("JOB_NOT_FOUND", f"no run {run_id}",
                               hint="run `qwan-studio runs list`")
        if not row["resumable"]:
            raise ServiceError("CONFLICT_DIRTY", f"run {run_id} is not resumable",
                               hint="start a new run")
        conn = store.writer()
        conn.execute("UPDATE runs SET status='queued', stop_reason=NULL WHERE id=?", (run_id,))
        conn.commit()
        return {"schema_version": 1, "kind": "runs.resume.result", "status": "ok",
                "run_id": run_id, "state": "queued"}

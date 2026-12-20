"""Repository helpers over :class:`qwan_studio.store.Store`.

Returns plain dicts/rows; services map them to typed Pydantic models.
"""

from __future__ import annotations

from typing import Any

from .database import Store, _utc_now


class Repository:
    def __init__(self, store: Store) -> None:
        self._store = store

    # -- workspaces ---------------------------------------------------

    def upsert_workspace(self, ws_id: str, root: str, **fields) -> None:
        cols = ", ".join(fields.keys())
        placeholders = ", ".join("?" for _ in fields)
        sql = f"INSERT INTO workspaces (id, root, created_at, last_opened_at, {cols}) " \
              f"VALUES (?, ?, ?, ?, {placeholders}) " \
              f"ON CONFLICT(root) DO UPDATE SET last_opened_at=excluded.last_opened_at"
        now = _utc_now()
        self._store.execute(sql, (ws_id, root, now, now, *fields.values()))
        self._store.commit()

    def get_workspace(self, root: str) -> dict | None:
        row = self._store.fetchone("SELECT * FROM workspaces WHERE root=?", (root,))
        return dict(row) if row else None

    def list_workspaces(self) -> list[dict]:
        return [dict(r) for r in self._store.fetchall("SELECT * FROM workspaces ORDER BY last_opened_at DESC")]

    # -- sessions -----------------------------------------------------

    def upsert_session(self, session_id: str, client_id: str, bank_digest: str, title: str, **fields) -> None:
        now = _utc_now()
        cols = ", ".join(fields.keys())
        placeholders = ", ".join("?" for _ in fields)
        sql = f"INSERT INTO sessions (id, client_id, bank_digest, title, created_at, updated_at, {cols}) " \
              f"VALUES (?, ?, ?, ?, ?, ?, {placeholders}) " \
              f"ON CONFLICT(id) DO UPDATE SET title=excluded.title, updated_at=excluded.updated_at"
        self._store.execute(sql, (session_id, client_id, bank_digest, title, now, now, *fields.values()))
        self._store.commit()

    def get_session(self, session_id: str) -> dict | None:
        row = self._store.fetchone("SELECT * FROM sessions WHERE id=? AND deleted_at IS NULL", (session_id,))
        return dict(row) if row else None

    def list_sessions(self, client_id: str) -> list[dict]:
        return [dict(r) for r in self._store.fetchall(
            "SELECT * FROM sessions WHERE client_id=? AND deleted_at IS NULL ORDER BY updated_at DESC", (client_id,))]

    def delete_session(self, session_id: str) -> None:
        now = _utc_now()
        self._store.execute("UPDATE sessions SET deleted_at=? WHERE id=?", (now, session_id))
        self._store.commit()

    # -- query cards --------------------------------------------------

    def upsert_query_card(self, card_id: str, session_id: str, ordinal: int, question: str,
                          status: str, bank_digest: str, **fields) -> None:
        now = _utc_now()
        cols = ", ".join(fields.keys())
        placeholders = ", ".join("?" for _ in fields)
        sql = f"INSERT INTO query_cards (id, session_id, ordinal, question, status, bank_digest, created_at, {cols}) " \
              f"VALUES (?, ?, ?, ?, ?, ?, ?, {placeholders}) " \
              f"ON CONFLICT(id) DO UPDATE SET status=excluded.status, completed_at=excluded.completed_at"
        self._store.execute(sql, (card_id, session_id, ordinal, question, status, bank_digest, now, *fields.values()))
        self._store.commit()

    def get_query_card(self, card_id: str) -> dict | None:
        row = self._store.fetchone("SELECT * FROM query_cards WHERE id=?", (card_id,))
        return dict(row) if row else None

    def list_cards(self, session_id: str, limit: int = 50, before: str | None = None) -> list[dict]:
        if before:
            return [dict(r) for r in self._store.fetchall(
                "SELECT * FROM query_cards WHERE session_id=? AND created_at < ? ORDER BY created_at DESC LIMIT ?",
                (session_id, before, limit))]
        return [dict(r) for r in self._store.fetchall(
            "SELECT * FROM query_cards WHERE session_id=? ORDER BY created_at DESC LIMIT ?", (session_id, limit))]

    # -- proofs -------------------------------------------------------

    def upsert_proof(self, proof_id: str, bank_digest: str, admitted: bool, abstained: bool,
                     goal: str, claim: str, certificate_json: str, **fields) -> None:
        import hashlib
        sha = hashlib.sha256(certificate_json.encode("utf-8")).hexdigest()
        self._store.execute(
            "INSERT INTO proofs (proof_id, bank_digest, admitted, abstained, goal, claim, certificate_json, certificate_sha256, created_at, "
            "root, rejection, consistency_energy, consistency_threshold, spectral_gap_value, spectral_gap_threshold, confidence, node_count, source_count) "
            "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?) "
            "ON CONFLICT(proof_id) DO UPDATE SET certificate_json=excluded.certificate_json, certificate_sha256=excluded.certificate_sha256",
            (proof_id, bank_digest, int(admitted), int(abstained), goal, claim, certificate_json, sha, _utc_now(),
             fields.get("root"), fields.get("rejection", ""), fields.get("consistency_energy"),
             fields.get("consistency_threshold"), fields.get("spectral_gap_value"), fields.get("spectral_gap_threshold"),
             fields.get("confidence"), fields.get("node_count", 0), fields.get("source_count", 0)))
        self._store.commit()

    def get_proof(self, proof_id: str) -> dict | None:
        row = self._store.fetchone("SELECT * FROM proofs WHERE proof_id=?", (proof_id,))
        return dict(row) if row else None

    # -- runs / events ------------------------------------------------

    def upsert_run(self, run_id: str, workspace_id: str, kind: str, status: str, **fields) -> None:
        now = _utc_now()
        cols = ", ".join(fields.keys())
        placeholders = ", ".join("?" for _ in fields)
        sql = f"INSERT INTO runs (id, workspace_id, kind, status, created_at, {cols}) " \
              f"VALUES (?, ?, ?, ?, ?, {placeholders}) " \
              f"ON CONFLICT(id) DO UPDATE SET status=excluded.status"
        self._store.execute(sql, (run_id, workspace_id, kind, status, now, *fields.values()))
        self._store.commit()

    def get_run(self, run_id: str) -> dict | None:
        row = self._store.fetchone("SELECT * FROM runs WHERE id=?", (run_id,))
        return dict(row) if row else None

    def list_runs(self, status: str | None = None, kind: str | None = None, limit: int = 20,
                  after: str | None = None) -> list[dict]:
        sql = "SELECT * FROM runs WHERE 1=1"
        params: list[Any] = []
        if status:
            sql += " AND status=?"; params.append(status)
        if kind:
            sql += " AND kind=?"; params.append(kind)
        if after:
            sql += " AND created_at < ?"; params.append(after)
        sql += " ORDER BY created_at DESC LIMIT ?"; params.append(limit)
        return [dict(r) for r in self._store.fetchall(sql, tuple(params))]

    def append_event(self, run_id: str, seq: int, ts: str, kind: str, payload: dict | str,
                     phase: str | None = None, subphase: str | None = None, level: str = "info") -> None:
        import json
        payload_json = payload if isinstance(payload, str) else json.dumps(payload)
        self._store.execute(
            "INSERT INTO run_events (run_id, seq, ts, kind, phase, subphase, level, payload_json) VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            (run_id, seq, ts, kind, phase, subphase, level, payload_json))
        self._store.commit()

    def list_events(self, run_id: str, after_seq: int = 0, limit: int = 500) -> list[dict]:
        rows = self._store.fetchall(
            "SELECT * FROM run_events WHERE run_id=? AND seq > ? ORDER BY seq LIMIT ?",
            (run_id, after_seq, limit))
        return [dict(r) for r in rows]

    def max_seq(self, run_id: str) -> int:
        row = self._store.fetchone("SELECT COALESCE(MAX(seq), 0) AS m FROM run_events WHERE run_id=?", (run_id,))
        return int(row["m"]) if row else 0

    # -- notifications ------------------------------------------------

    def add_notification(self, nid: str, kind: str, title: str, body: str, severity: str = "info",
                         ref_json: str = "{}") -> None:
        self._store.execute(
            "INSERT INTO notifications (id, kind, title, body, severity, ref_json, created_at) VALUES (?, ?, ?, ?, ?, ?, ?)",
            (nid, kind, title, body, severity, ref_json, _utc_now()))
        self._store.commit()

    def list_notifications(self, client_id: str | None = None, unread_only: bool = False, limit: int = 50) -> list[dict]:
        sql = "SELECT * FROM notifications WHERE 1=1"
        params: list[Any] = []
        if unread_only:
            sql += " AND read_at IS NULL AND dismissed_at IS NULL"
        sql += " ORDER BY created_at DESC LIMIT ?"; params.append(limit)
        return [dict(r) for r in self._store.fetchall(sql, tuple(params))]

    # -- misc ---------------------------------------------------------

    def execute(self, sql: str, params: tuple = ()) -> Any:
        return self._store.execute(sql, params)

    def commit(self) -> None:
        self._store.commit()

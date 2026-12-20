"""SQLite WAL store (§4.4.4).

The daemon owns the single writer connection; readers open read-only connections.
Only package importing sqlite3. PRAGMA journal_mode=WAL, synchronous=NORMAL,
foreign_keys=ON, busy_timeout=5000. Integrity check on open; corrupt DB is moved
aside to ``studio.db.corrupt-<ts>`` and a fresh one is started.
"""

from __future__ import annotations

import os
import sqlite3
import threading
from datetime import datetime, timezone
from pathlib import Path
from typing import Any

MIGRATIONS_DIR = Path(__file__).resolve().parent / "migrations"

SCHEMA_VERSION = 1


def _utc_now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


class Store:
    """Thread-safe SQLite WAL store. One writer (daemon), many readers."""

    def __init__(self, path: str | Path) -> None:
        self.path = Path(path)
        self.path.parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn: sqlite3.Connection | None = None
        self._reader_local = threading.local()
        self._opened = False

    # -- open / integrity ---------------------------------------------

    def open(self) -> None:
        with self._lock:
            if self._opened:
                return
            if self.path.exists() and not self._integrity_ok():
                ts = datetime.now(timezone).strftime("%Y%m%d%H%M%S")
                corrupt = self.path.with_name(f"{self.path.name}.corrupt-{ts}")
                os.replace(self.path, corrupt)
                # also drop wal/shm if present
                for suffix in ("-wal", "-shm"):
                    p = self.path.with_name(self.path.name + suffix)
                    if p.exists():
                        p.unlink(missing_ok=True)
            self._conn = sqlite3.connect(str(self.path), check_same_thread=False)
            self._conn.row_factory = sqlite3.Row
            self._exec("PRAGMA journal_mode=WAL")
            self._exec("PRAGMA synchronous=NORMAL")
            self._exec("PRAGMA foreign_keys=ON")
            self._exec("PRAGMA busy_timeout=5000")
            self._exec("PRAGMA temp_store=MEMORY")
            self._run_migrations()
            self._opened = True

    def _integrity_ok(self) -> bool:
        try:
            cur = self._connect_temp().execute("PRAGMA integrity_check")
            row = cur.fetchone()
            return row is not None and str(row[0]) == "ok"
        except Exception:
            return False
        finally:
            try:
                self._connect_temp().close()
            except Exception:
                pass

    def _connect_temp(self) -> sqlite3.Connection:
        conn = sqlite3.connect(str(self.path))
        conn.row_factory = sqlite3.Row
        return conn

    def _exec(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        assert self._conn is not None
        return self._conn.execute(sql, params)

    def _run_migrations(self) -> None:
        self._exec(
            """CREATE TABLE IF NOT EXISTS schema_migrations (
              version INTEGER PRIMARY KEY, name TEXT NOT NULL, checksum TEXT NOT NULL,
              applied_at TEXT NOT NULL DEFAULT (strftime('%Y-%m-%dT%H:%M:%fZ','now'))
            )"""
        )
        applied = {row["version"] for row in self._exec("SELECT version FROM schema_migrations")}
        files = sorted(MIGRATIONS_DIR.glob("*.sql"))
        for f in files:
            version = int(f.stem.split("_", 1)[0])
            if version in applied:
                continue
            sql = f.read_text(encoding="utf-8")
            import hashlib
            checksum = hashlib.sha256(sql.encode("utf-8")).hexdigest()
            self._conn.execute("BEGIN")
            try:
                self._conn.executescript(sql)
                self._conn.execute(
                    "INSERT INTO schema_migrations (version, name, checksum, applied_at) VALUES (?, ?, ?, ?)",
                    (version, f.stem, checksum, _utc_now()),
                )
                self._conn.execute("COMMIT")
            except Exception:
                self._conn.execute("ROLLBACK")
                raise

    # -- connections --------------------------------------------------

    def writer(self) -> sqlite3.Connection:
        with self._lock:
            self.open()
            assert self._conn
            return self._conn

    def reader(self) -> sqlite3.Connection:
        # read-only connection per thread
        conn = getattr(self._reader_local, "conn", None)
        if conn is None:
            conn = sqlite3.connect(f"file:{self.path}?mode=ro", uri=True)
            conn.row_factory = sqlite3.Row
            conn.execute("PRAGMA busy_timeout=5000")
            self._reader_local.conn = conn
        return conn

    def close(self) -> None:
        with self._lock:
            if self._conn:
                self._conn.close()
                self._conn = None
            self._opened = False
        conn = getattr(self._reader_local, "conn", None)
        if conn:
            conn.close()
            self._reader_local.conn = None

    # -- low-level helpers --------------------------------------------

    def execute(self, sql: str, params: tuple = ()) -> sqlite3.Cursor:
        return self.writer().execute(sql, params)

    def executemany(self, sql: str, params: list[tuple]) -> sqlite3.Cursor:
        return self.writer().executemany(sql, params)

    def commit(self) -> None:
        self.writer().commit()

    def fetchone(self, sql: str, params: tuple = ()) -> sqlite3.Row | None:
        return self.reader().execute(sql, params).fetchone()

    def fetchall(self, sql: str, params: tuple = ()) -> list[sqlite3.Row]:
        return self.reader().execute(sql, params).fetchall()

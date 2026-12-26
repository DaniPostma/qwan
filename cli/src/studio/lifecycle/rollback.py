"""Atomic toolchain activation and rollback state for Studio updates."""

from __future__ import annotations

import contextlib
import json
import os
from pathlib import Path
import secrets
import shutil
import time
from typing import Any, Iterator, Mapping, Optional

from .models import LifecycleError, RollbackState, Status, utc_now
from .paths import is_symlink, norm, path_exists, toolchain_root, update_state_path


STATE_SCHEMA = "qwan.studio.lifecycle.rollback.v1"
MAX_HISTORY = 50


def _atomic_write_json(path: Path, payload: Any) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.parent / f".{path.name}.tmp-{os.getpid()}-{secrets.token_hex(4)}"
    data = json.dumps(payload, indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    try:
        with open(tmp, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp, path)
    finally:
        try:
            if tmp.exists():
                tmp.unlink()
        except OSError:
            pass


@contextlib.contextmanager
def file_lock(path: Path, *, timeout: float = 10.0, stale_after: float = 300.0) -> Iterator[None]:
    """Best-effort cross-process lock using an exclusive lock file."""

    path.parent.mkdir(parents=True, exist_ok=True)
    deadline = time.monotonic() + max(0.0, timeout)
    fd: Optional[int] = None
    while True:
        try:
            fd = os.open(str(path), os.O_CREAT | os.O_EXCL | os.O_WRONLY, 0o600)
            os.write(fd, f"{os.getpid()} {utc_now()}\n".encode("utf-8"))
            break
        except FileExistsError:
            try:
                age = time.time() - path.stat().st_mtime
                if age > stale_after:
                    path.unlink()
                    continue
            except OSError:
                pass
            if time.monotonic() >= deadline:
                raise LifecycleError(
                    f"another lifecycle operation holds the lock at {path}",
                    code="E_LOCKED",
                    exit_code=5,
                    hints=["wait for the running update/uninstall to finish, or remove a stale lock"],
                )
            time.sleep(0.05)
        except OSError as exc:
            raise LifecycleError(
                f"cannot create lifecycle lock {path}: {exc}",
                code="E_PERMISSION",
                exit_code=6,
            ) from exc
    try:
        yield
    finally:
        if fd is not None:
            try:
                os.close(fd)
            except OSError:
                pass
        try:
            path.unlink()
        except OSError:
            pass


class RollbackManager:
    """Manage versioned installs, the current pointer, and rollback state."""

    def __init__(
        self,
        root: Optional[str | os.PathLike[str]] = None,
        *,
        env: Optional[Mapping[str, str]] = None,
        state_path: Optional[str | os.PathLike[str]] = None,
    ) -> None:
        self.root = Path(root).expanduser() if root else toolchain_root(env)
        self.root = Path(norm(self.root))
        self.state_path = (
            Path(state_path).expanduser() if state_path else update_state_path(env)
        )
        if root and state_path is None:
            self.state_path = self.root / "state.json"

    # -- layout ------------------------------------------------------------
    @property
    def versions_dir(self) -> Path:
        return self.root / "versions"

    @property
    def staging_dir(self) -> Path:
        return self.root / "staging"

    @property
    def backups_dir(self) -> Path:
        return self.root / "backups"

    @property
    def current_link(self) -> Path:
        return self.root / "current"

    @property
    def current_pointer(self) -> Path:
        return self.root / "current.json"

    @property
    def lock_path(self) -> Path:
        return self.root / ".lifecycle.lock"

    def ensure(self) -> None:
        for directory in (self.root, self.versions_dir, self.staging_dir, self.backups_dir):
            directory.mkdir(parents=True, exist_ok=True)

    def version_dir(self, version_id: str) -> Path:
        if not version_id or "/" in version_id or "\\" in version_id or version_id in {".", ".."}:
            raise LifecycleError(f"invalid install id {version_id!r}", code="E_USAGE", exit_code=2)
        return self.versions_dir / version_id

    def staging_path(self, version_id: str) -> Path:
        safe = "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in version_id) or "stage"
        return self.staging_dir / f"{safe}.{os.getpid()}.{secrets.token_hex(4)}"

    # -- state -------------------------------------------------------------
    def load_state(self) -> RollbackState:
        state = RollbackState()
        candidates = [self.state_path]
        if self.current_pointer not in candidates:
            candidates.append(self.current_pointer)
        for candidate in candidates:
            if not candidate.is_file():
                continue
            try:
                data = json.loads(candidate.read_text(encoding="utf-8"))
            except (OSError, ValueError, UnicodeDecodeError):
                continue
            if not isinstance(data, Mapping):
                continue
            state = RollbackState.from_dict(data)
            if state.current_id:
                break
        if not state.current_id:
            state.current_id = self._read_current_link() or ""
        if state.current_id and not state.current_version:
            meta = self._read_version_meta(state.current_id)
            state.current_version = str(meta.get("version", "") or "")
        if state.previous_id and not state.previous_version:
            meta = self._read_version_meta(state.previous_id)
            state.previous_version = str(meta.get("version", "") or "")
        return state

    def save_state(self, state: RollbackState) -> None:
        state.updated_at = utc_now()
        state.history = state.history[-MAX_HISTORY:]
        payload = state.to_dict()
        payload["schema"] = STATE_SCHEMA
        _atomic_write_json(self.state_path, payload)

    def _read_current_link(self) -> Optional[str]:
        if os.path.islink(self.current_link):
            try:
                target = os.readlink(self.current_link)
            except OSError:
                return None
            return os.path.basename(target.rstrip("/\\")) or None
        if self.current_pointer.is_file():
            try:
                data = json.loads(self.current_pointer.read_text(encoding="utf-8"))
                if isinstance(data, Mapping):
                    value = data.get("id") or data.get("current_id")
                    if value:
                        return str(value)
            except (OSError, ValueError):
                pass
        if self.current_link.is_dir() and not self.current_link.is_symlink():
            meta = self.current_link / "meta.json"
            if meta.is_file():
                try:
                    data = json.loads(meta.read_text(encoding="utf-8"))
                    if isinstance(data, Mapping) and data.get("id"):
                        return str(data["id"])
                except (OSError, ValueError):
                    pass
        return None

    def _read_version_meta(self, version_id: str) -> dict[str, Any]:
        for base in (self.version_dir(version_id),):
            for name in ("meta.json", "manifest.json"):
                path = base / name
                if not path.is_file():
                    continue
                try:
                    data = json.loads(path.read_text(encoding="utf-8"))
                    if isinstance(data, Mapping):
                        return dict(data)
                except (OSError, ValueError):
                    continue
        return {}

    # -- current pointer ---------------------------------------------------
    def switch_current(self, version_id: str) -> None:
        """Atomically point ``current`` at ``versions/<version_id>``."""

        self.ensure()
        target_dir = self.version_dir(version_id)
        if not target_dir.is_dir():
            raise LifecycleError(
                f"install directory is missing: {target_dir}",
                code="E_NOT_FOUND",
                exit_code=4,
            )
        relative = os.path.join("versions", version_id)
        temp_link = self.root / f".current.tmp-{os.getpid()}-{secrets.token_hex(4)}"
        # Move a legacy plain directory aside rather than deleting it.
        if self.current_link.exists() and not self.current_link.is_symlink():
            legacy = self.backups_dir / f"legacy-current-{int(time.time())}"
            self.backups_dir.mkdir(parents=True, exist_ok=True)
            try:
                os.replace(self.current_link, legacy)
            except OSError as exc:
                raise LifecycleError(
                    f"cannot replace legacy current directory {self.current_link}: {exc}",
                    code="E_PERMISSION",
                    exit_code=6,
                    hints=[f"move {self.current_link} aside manually and retry"],
                ) from exc
        try:
            os.symlink(relative, temp_link, target_is_directory=True)
            os.replace(temp_link, self.current_link)
            _atomic_write_json(self.current_pointer, {"id": version_id, "schema": STATE_SCHEMA})
        except OSError as exc:
            try:
                if os.path.lexists(temp_link):
                    os.unlink(temp_link)
            except OSError:
                pass
            # Fallback for filesystems that reject symlinks: still record the
            # pointer explicitly so diagnostics/rollback agree on the version.
            try:
                _atomic_write_json(self.current_pointer, {"id": version_id, "schema": STATE_SCHEMA})
                if not self.current_link.exists() and not is_symlink(self.current_link):
                    _atomic_write_json(
                        self.current_link / "meta.json",
                        {"id": version_id, "schema": STATE_SCHEMA},
                    )
            except OSError:
                raise LifecycleError(
                    f"cannot activate install {version_id}: {exc}",
                    code="E_PERMISSION",
                    exit_code=6,
                ) from exc

    def current_id(self) -> str:
        return self.load_state().current_id

    # -- promotion / rollback ---------------------------------------------
    def promote(
        self,
        version_id: str,
        version: str,
        stage_dir: str | os.PathLike[str],
        *,
        source: str = "",
        digest: str = "",
        files: Optional[list[dict[str, Any]]] = None,
        id: Optional[str] = None,
        force: bool = False,
    ) -> dict[str, Any]:
        """Atomically move a verified staging tree into place and activate it."""

        stage = Path(stage_dir)
        target = self.version_dir(version_id)
        self.ensure()
        with file_lock(self.lock_path):
            state = self.load_state()
            previous_id = state.current_id
            previous_version = state.current_version
            backup_path: Optional[Path] = None
            if target.exists() or is_symlink(target):
                if not force and version_id != previous_id:
                    raise LifecycleError(
                        f"install id already exists: {version_id}",
                        code="E_CONFLICT",
                        exit_code=5,
                        hints=["pass --force to replace the existing install"],
                    )
                backup_path = self.backups_dir / f"{version_id}.{int(time.time())}.{secrets.token_hex(3)}"
                try:
                    os.replace(target, backup_path)
                except OSError as exc:
                    raise LifecycleError(
                        f"cannot back up existing install {target}: {exc}",
                        code="E_PERMISSION",
                        exit_code=6,
                    ) from exc
            meta = {
                "schema": STATE_SCHEMA,
                "id": version_id,
                "version": version,
                "source": source,
                "digest": digest,
                "files": list(files or []),
                "installed_at": utc_now(),
            }
            try:
                with open(stage / "meta.json", "w", encoding="utf-8", newline="\n") as handle:
                    json.dump(meta, handle, indent=2, sort_keys=True)
                    handle.write("\n")
                    handle.flush()
                os.replace(stage, target)
            except OSError as exc:
                if backup_path is not None and backup_path.exists() and not target.exists():
                    try:
                        os.replace(backup_path, target)
                    except OSError:
                        pass
                raise LifecycleError(
                    f"cannot install staged files to {target}: {exc}",
                    code="E_PERMISSION",
                    exit_code=6,
                ) from exc
            try:
                self.switch_current(version_id)
            except Exception:
                # Restore previous activation on failure.
                if previous_id and self.version_dir(previous_id).is_dir():
                    try:
                        self.switch_current(previous_id)
                    except Exception:
                        pass
                if backup_path is not None and backup_path.exists():
                    try:
                        if target.exists():
                            shutil.rmtree(target, ignore_errors=True)
                        os.replace(backup_path, target)
                    except OSError:
                        pass
                raise
            entry = {
                "action": "install",
                "id": version_id,
                "version": version,
                "previous_id": previous_id,
                "previous_version": previous_version,
                "source": source,
                "digest": digest,
                "installed_at": meta["installed_at"],
                "id_label": id or version_id,
            }
            state.history.append(entry)
            if previous_id and previous_id != version_id:
                state.previous_id = previous_id
                state.previous_version = previous_version
            elif previous_id == version_id and state.previous_id == version_id:
                state.previous_id = ""
                state.previous_version = ""
            state.current_id = version_id
            state.current_version = version
            self.save_state(state)
            return {
                "id": version_id,
                "version": version,
                "previous_id": previous_id,
                "previous_current": previous_id,
                "target": str(target),
                "backup": str(backup_path) if backup_path else "",
            }

    def rollback(self, *, to: Optional[str] = None) -> dict[str, Any]:
        """Atomically switch back to the previous (or explicit) install."""

        with file_lock(self.lock_path):
            state = self.load_state()
            current_id = state.current_id
            target_id = (to or state.previous_id or "").strip()
            if not target_id:
                raise LifecycleError(
                    "no previous install is recorded for rollback",
                    code="E_NOT_FOUND",
                    exit_code=4,
                    hints=["install a newer version first, or pass --to ID to select one"],
                )
            if target_id == current_id:
                raise LifecycleError(
                    f"install {target_id!r} is already current",
                    code="E_CONFLICT",
                    exit_code=5,
                )
            target_dir = self.version_dir(target_id)
            if not target_dir.is_dir():
                raise LifecycleError(
                    f"rollback target {target_id!r} is missing at {target_dir}",
                    code="E_NOT_FOUND",
                    exit_code=4,
                )
            target_meta = self._read_version_meta(target_id)
            target_version = str(target_meta.get("version", "") or "")
            self.switch_current(target_id)
            now = utc_now()
            state.history.append(
                {
                    "action": "rollback",
                    "id": target_id,
                    "version": target_version,
                    "previous_id": current_id,
                    "previous_version": state.current_version,
                    "installed_at": now,
                }
            )
            state.previous_id = current_id
            state.previous_version = state.current_version
            state.current_id = target_id
            state.current_version = target_version
            self.save_state(state)
            return {
                "action": "rolled_back",
                "rollback_id": target_id,
                "rollback_version": target_version,
                "previous_id": current_id,
                "previous_current": current_id,
                "target": str(target_dir),
            }

    def list_versions(self) -> list[dict[str, Any]]:
        result: list[dict[str, Any]] = []
        if not self.versions_dir.is_dir():
            return result
        for child in sorted(self.versions_dir.iterdir()):
            if not child.is_dir() or child.is_symlink():
                continue
            meta = self._read_version_meta(child.name)
            result.append(
                {
                    "id": child.name,
                    "version": str(meta.get("version", "") or ""),
                    "installed_at": str(meta.get("installed_at", "") or ""),
                    "digest": str(meta.get("digest", "") or ""),
                    "source": str(meta.get("source", "") or ""),
                }
            )
        return result

    def path_info(self) -> dict[str, Any]:
        state = self.load_state()
        return {
            "root": str(self.root),
            "versions_dir": str(self.versions_dir),
            "staging_dir": str(self.staging_dir),
            "backups_dir": str(self.backups_dir),
            "current": str(self.current_link),
            "state_path": str(self.state_path),
            "current_id": state.current_id,
            "current_version": state.current_version,
            "previous_id": state.previous_id,
            "previous_version": state.previous_version,
            "versions": self.list_versions(),
        }


__all__ = ["RollbackManager", "STATE_SCHEMA", "file_lock", "MAX_HISTORY"]

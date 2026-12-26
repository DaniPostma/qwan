"""Install state manifest persistence and transaction locking."""

from __future__ import annotations

from contextlib import contextmanager
import json
import os
from pathlib import Path
import secrets
from typing import Any, Dict, Iterator, Mapping, Optional

from .models import (
    InstallManifest,
    InstalledComponent,
    StateError,
    jsonable,
    utc_now,
)


def write_json_atomic(path: Path, payload: Mapping[str, Any]) -> None:
    """Write JSON to ``path`` via fsync + atomic rename."""
    path.parent.mkdir(parents=True, exist_ok=True)
    temporary = path.with_name(
        f".{path.name}.{os.getpid()}.{secrets.token_hex(4)}.tmp"
    )
    data = json.dumps(jsonable(payload), indent=2, sort_keys=True, ensure_ascii=False)
    try:
        with open(temporary, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(data)
            handle.write("\n")
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temporary, path)
    finally:
        try:
            if temporary.exists():
                temporary.unlink()
        except OSError:
            pass


class ManifestStore:
    """Loads and saves the install manifest at a deterministic path."""

    def __init__(self, path: Path, *, prefix: str = "", platform_key: str = "") -> None:
        self.path = Path(path)
        self.default_prefix = prefix
        self.default_platform = platform_key

    def new_manifest(self) -> InstallManifest:
        return InstallManifest(prefix=self.default_prefix, platform=self.default_platform)

    def load(self, *, missing_ok: bool = True, apply_defaults: bool = True) -> InstallManifest:
        if not self.path.exists():
            if not missing_ok:
                raise StateError(
                    f"install manifest not found at {self.path}",
                    code="install.manifest-missing",
                )
            return self.new_manifest()
        try:
            with open(self.path, "r", encoding="utf-8") as handle:
                raw = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise StateError(
                f"could not read install manifest {self.path}: {exc}",
                code="install.manifest-invalid",
                details={"path": str(self.path)},
            ) from exc
        if not isinstance(raw, Mapping):
            raise StateError(
                f"install manifest {self.path} is not a JSON object",
                code="install.manifest-invalid",
            )
        try:
            manifest = InstallManifest.from_dict(raw)
        except StateError:
            raise
        except (KeyError, TypeError, ValueError) as exc:
            raise StateError(
                f"invalid install manifest {self.path}: {exc}",
                code="install.manifest-invalid",
            ) from exc
        if apply_defaults:
            if not manifest.prefix:
                manifest.prefix = self.default_prefix
            if not manifest.platform:
                manifest.platform = self.default_platform
        return manifest

    def save(self, manifest: InstallManifest) -> None:
        manifest.updated_at = utc_now()
        try:
            write_json_atomic(self.path, manifest.to_dict())
        except OSError as exc:
            raise StateError(
                f"could not write install manifest {self.path}: {exc}",
                code="install.manifest-write-failed",
            ) from exc


def clone_manifest(manifest: InstallManifest) -> InstallManifest:
    return InstallManifest.from_dict(manifest.to_dict())


def clone_component(component: InstalledComponent) -> InstalledComponent:
    return InstalledComponent.from_dict(component.to_dict())


def manifest_snapshot(manifest: InstallManifest) -> Dict[str, Any]:
    return jsonable(manifest.to_dict())


def _pid_is_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False
    return True


class InstallLock:
    """Best-effort process lock protecting manifest and prefix mutations."""

    def __init__(self, path: Path) -> None:
        self.path = Path(path)
        self._owned = False

    def acquire(self) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps({"pid": os.getpid(), "created_at": utc_now()})
        for _ in range(3):
            try:
                fd = os.open(
                    str(self.path),
                    os.O_CREAT | os.O_EXCL | os.O_WRONLY,
                    0o600,
                )
            except FileExistsError:
                stale = False
                try:
                    content = self.path.read_text(encoding="utf-8").strip()
                    data = json.loads(content) if content else {}
                    pid = int(data.get("pid", 0))
                    stale = not _pid_is_alive(pid)
                except (OSError, ValueError, json.JSONDecodeError):
                    stale = True
                if stale:
                    try:
                        self.path.unlink()
                    except OSError:
                        pass
                    continue
                raise StateError(
                    f"another install operation holds the lock at {self.path}",
                    code="install.lock-held",
                    details={"lock_path": str(self.path)},
                )
            except OSError as exc:
                raise StateError(
                    f"could not create install lock {self.path}: {exc}",
                    code="install.lock-failed",
                ) from exc
            with os.fdopen(fd, "w", encoding="utf-8") as handle:
                handle.write(payload)
            self._owned = True
            return
        raise StateError(
            f"could not acquire install lock at {self.path}",
            code="install.lock-failed",
        )

    def release(self) -> None:
        if not self._owned:
            return
        self._owned = False
        try:
            self.path.unlink()
        except FileNotFoundError:
            pass
        except OSError:
            pass

    def __enter__(self) -> "InstallLock":
        self.acquire()
        return self

    def __exit__(self, exc_type, exc, tb) -> None:
        self.release()


@contextmanager
def manifest_lock(lock_path: Path) -> Iterator[None]:
    lock = InstallLock(lock_path)
    lock.acquire()
    try:
        yield
    finally:
        lock.release()

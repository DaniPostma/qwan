"""Staged download, verification, atomic installation, and rollback."""

from __future__ import annotations

import contextlib
import os
import secrets
import shutil
import stat
import tarfile
import tempfile
import time
import urllib.error
import urllib.parse
import urllib.request
import zipfile
from dataclasses import dataclass
from pathlib import Path, PurePosixPath
from typing import Any, Dict, List, Optional, Tuple

from .cache import UpdateCache
from .errors import (
    ChecksumError,
    DownloadError,
    InstallError,
    ManifestError,
    OfflineCacheMissError,
    RollbackError,
    SignatureError,
    UpdateError,
)
from .models import (
    Asset,
    InstallState,
    Release,
    RollbackResult,
    UpdateResult,
    VerificationReport,
)
from .progress import BaseProgress, ProgressEvent, ProgressSink
from .util import (
    FileLock,
    atomic_write_json,
    fsync_dir,
    read_json,
    remove_tree,
    safe_filename,
    utc_now,
)
from .verify import VerificationPolicy, verify_artifact

DEFAULT_CHUNK_SIZE = 128 * 1024
DEFAULT_MAX_EXTRACT_BYTES = 2 * 1024 * 1024 * 1024  # 2 GiB
MAX_ARCHIVE_MEMBERS = 20000
MAX_HISTORY = 50


def default_install_root() -> Path:
    for variable in ("QWAN_INSTALL_ROOT", "QWAN_HOME"):
        value = os.environ.get(variable, "").strip()
        if value:
            return Path(value).expanduser()
    return Path.home() / ".qwan"


def resolve_asset_location(asset: Asset, base_source: str = "") -> str:
    """Resolve a possibly relative asset URL against the manifest source."""

    url = asset.url.strip()
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme in {"http", "https", "file"} or (
        len(parsed.scheme) > 1 and parsed.scheme not in {"c", "d"}
    ):
        return url
    if base_source:
        base_parsed = urllib.parse.urlparse(base_source)
        if base_parsed.scheme in {"http", "https", "file"}:
            return urllib.parse.urljoin(base_source, url)
        if not base_parsed.scheme and base_source:
            base_path = Path(base_source).expanduser()
            return str((base_path.parent / url).resolve()) if not base_path.is_dir() else str((base_path / url).resolve())
    return url


@dataclass
class InstallLayout:
    """Filesystem layout of a QWAN installation root.

    ``root/current`` is a symlink to ``root/versions/<version>``; switching it
    via ``os.replace`` on a freshly created symlink is atomic on POSIX.
    """

    root: Path

    def __post_init__(self) -> None:
        self.root = Path(self.root).expanduser().resolve()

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
    def current_path(self) -> Path:
        return self.root / "current"

    @property
    def bin_path(self) -> Path:
        return self.current_path / "bin"

    @property
    def state_path(self) -> Path:
        return self.root / "install-state.json"

    @property
    def lock_path(self) -> Path:
        return self.root / ".update.lock"

    @property
    def legacy_only(self) -> bool:
        return self.current_path.exists() and not self.current_path.is_symlink()

    def ensure(self) -> None:
        self.root.mkdir(parents=True, exist_ok=True)
        for directory in (self.versions_dir, self.staging_dir, self.backups_dir):
            directory.mkdir(parents=True, exist_ok=True)

    def resolve_target(self, target: str) -> Path:
        if not target:
            return self.current_path
        path = Path(target)
        if not path.is_absolute():
            path = self.root / path
        return path

    def relative_target(self, path: Path) -> str:
        try:
            return os.path.relpath(str(path), str(self.root))
        except ValueError:
            return str(path)


class StateStore:
    """Load/save ``install-state.json`` with symlink-based inference."""

    def __init__(self, layout: InstallLayout) -> None:
        self.layout = layout

    def load(self) -> InstallState:
        state: Optional[InstallState] = None
        if self.layout.state_path.is_file():
            try:
                raw = read_json(self.layout.state_path)
                if isinstance(raw, dict):
                    state = InstallState.from_dict(raw)
            except (OSError, ValueError, TypeError):
                state = None
        if state is None:
            state = InstallState()
        if not state.current_version:
            inferred = self._infer_current()
            if inferred is not None:
                state.current_version = inferred[0]
                state.current_target = inferred[1]
        return state

    def _infer_current(self) -> Optional[Tuple[str, str]]:
        current = self.layout.current_path
        if not current.is_symlink():
            return None
        try:
            target = os.readlink(current)
        except OSError:
            return None
        resolved = Path(target)
        if not resolved.is_absolute():
            resolved = current.parent / resolved
        version = resolved.name
        if not version:
            return None
        return version, target

    def save(self, state: InstallState) -> None:
        self.layout.ensure()
        atomic_write_json(self.layout.state_path, state.to_dict())


class Installer:
    """Install/rollback engine operating on an :class:`InstallLayout`."""

    def __init__(
        self,
        layout: InstallLayout,
        cache: UpdateCache,
        policy: VerificationPolicy,
        *,
        sink: Optional[Any] = None,
        timeout: float = 30.0,
        offline: bool = False,
        force: bool = False,
        chunk_size: int = DEFAULT_CHUNK_SIZE,
        max_extract_bytes: int = DEFAULT_MAX_EXTRACT_BYTES,
        lock_timeout: float = 30.0,
    ) -> None:
        self.layout = layout
        self.cache = cache
        self.policy = policy
        self.sink = sink
        self.timeout = timeout
        self.offline = offline
        self.force = force
        self.chunk_size = chunk_size
        self.max_extract_bytes = max_extract_bytes
        self.lock_timeout = lock_timeout
        self.state_store = StateStore(layout)

    # -- progress helpers --------------------------------------------------

    def _stage(self, name: str, message: str, total: Optional[int] = None) -> None:
        if self.sink is not None:
            self.sink.handle_event(
                ProgressEvent(stage=name, message=message, total=total)
            )

    def _advance(self, amount: int, message: str = "") -> None:
        if self.sink is not None:
            self.sink.handle_event(
                ProgressEvent(stage="advance", message=message, completed=amount)
            )

    def _log(self, message: str, *, level: str = "info") -> None:
        if self.sink is not None:
            self.sink.handle_event(
                ProgressEvent(stage="log", message=message, level=level)
            )

    # -- artifacts ---------------------------------------------------------

    def _download(
        self, asset: Asset, url: str, dest: Path, *, total: Optional[int]
    ) -> None:
        dest.parent.mkdir(parents=True, exist_ok=True)
        fd, tmp_name = tempfile.mkstemp(
            prefix=f".{dest.name}.", suffix=".part", dir=str(dest.parent)
        )
        os.close(fd)
        tmp = Path(tmp_name)
        display_total = total
        written = 0
        try:
            request_url = url
            parsed = urllib.parse.urlparse(url)
            headers = {"User-Agent": "qwan-updater/1", **dict(asset.headers)}
            if parsed.scheme in {"http", "https"}:
                request = urllib.request.Request(request_url, headers=headers, method="GET")
                opener = urllib.request.urlopen(request, timeout=self.timeout)
                with opener as response:
                    status = getattr(response, "status", 200)
                    if status and status >= 400:
                        raise DownloadError(
                            f"download failed with HTTP {status}: {url}"
                        )
                    if display_total is None:
                        length = response.headers.get("Content-Length")
                        if length:
                            with contextlib.suppress(ValueError):
                                display_total = int(length)
                    self._stage(
                        "download",
                        f"Downloading {asset.name}",
                        total=display_total,
                    )
                    with open(tmp, "wb") as handle:
                        while True:
                            chunk = response.read(self.chunk_size)
                            if not chunk:
                                break
                            written += len(chunk)
                            if asset.size is not None and written > asset.size:
                                raise DownloadError(
                                    f"download for {asset.name} exceeded expected size "
                                    f"({asset.size} bytes)"
                                )
                            handle.write(chunk)
                            self._advance(len(chunk))
                        handle.flush()
                        os.fsync(handle.fileno())
            else:
                source_path = self._local_source_path(url)
                self._stage(
                    "download",
                    f"Copying {asset.name}",
                    total=total or (
                        source_path.stat().st_size if source_path.is_file() else None
                    ),
                )
                if source_path.stat().st_size != 0 or display_total is not None:
                    if display_total is None and source_path.is_file():
                        display_total = source_path.stat().st_size
                        self._stage(
                            "download",
                            f"Copying {asset.name}",
                            total=display_total,
                        )
                with open(source_path, "rb") as source, open(tmp, "wb") as handle:
                    while True:
                        chunk = source.read(self.chunk_size)
                        if not chunk:
                            break
                        written += len(chunk)
                        if asset.size is not None and written > asset.size:
                            raise DownloadError(
                                f"copy of {asset.name} exceeded expected size "
                                f"({asset.size} bytes)"
                            )
                        handle.write(chunk)
                        self._advance(len(chunk))
                    handle.flush()
                    os.fsync(handle.fileno())
        except (DownloadError, OfflineCacheMissError):
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise
        except urllib.error.HTTPError as exc:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise DownloadError(
                f"download failed with HTTP {exc.code} for {asset.name}",
                detail=str(exc.reason),
            ) from exc
        except urllib.error.URLError as exc:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise DownloadError(
                f"cannot download {asset.name}: {exc.reason}"
            ) from exc
        except FileNotFoundError as exc:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise DownloadError(
                f"artifact source not found for {asset.name}: {exc}"
            ) from exc
        except TimeoutError as exc:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise DownloadError(
                f"download timed out after {self.timeout:g}s for {asset.name}"
            ) from exc
        except OSError as exc:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise DownloadError(f"failed writing {asset.name}: {exc}") from exc
        except BaseException:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise
        if asset.size is not None and written != asset.size:
            with contextlib.suppress(OSError):
                tmp.unlink()
            raise DownloadError(
                f"incomplete download for {asset.name}: "
                f"expected {asset.size} bytes, got {written}"
            )
        os.replace(tmp, dest)
        fsync_dir(dest.parent)
        if display_total:
            self._log(
                f"Downloaded {asset.name} ({written} bytes)"
            )

    @staticmethod
    def _local_source_path(url: str) -> Path:
        parsed = urllib.parse.urlparse(url)
        if parsed.scheme == "file":
            raw_path = urllib.request.url2pathname(parsed.path)
            if parsed.netloc and parsed.netloc not in ("", "localhost"):
                raw_path = f"//{parsed.netloc}{raw_path}"
            return Path(raw_path)
        if parsed.scheme and len(parsed.scheme) > 1 and not (
            len(parsed.scheme) == 1 and parsed.scheme.isalpha()
        ):
            raise DownloadError(f"unsupported artifact URL scheme: {url}")
        return Path(url).expanduser()

    def fetch_and_verify(
        self, asset: Asset, *, base_source: str = ""
    ) -> Tuple[Path, VerificationReport, bool]:
        """Return ``(path, verification_report, from_cache)``.

        Cached artifacts are re-verified every time. A corrupt cached copy is
        removed and re-downloaded when online; offline mode fails closed.
        """

        cached = self.cache.lookup_artifact(asset)
        if cached is not None:
            try:
                report = verify_artifact(cached, asset, self.policy)
                self._log(
                    f"Using cached artifact {asset.name} "
                    f"({cached.stat().st_size} bytes)"
                )
                return cached, report, True
            except (ChecksumError, SignatureError) as exc:
                if self.offline:
                    raise
                self._log(
                    f"Cached artifact {asset.name} failed verification "
                    f"({exc}); re-downloading",
                    level="warning",
                )
                with contextlib.suppress(OSError):
                    cached.unlink()
                cached = None
        if self.offline:
            # Offline still permits a local file artifact (e.g. a local feed
            # pointing at a sibling archive); network URLs remain forbidden.
            url = resolve_asset_location(asset, base_source)
            parsed = urllib.parse.urlparse(url)
            is_local = parsed.scheme in {"", "file"} or len(parsed.scheme) == 1
            if is_local:
                try:
                    source_path = self._local_source_path(url)
                except DownloadError:
                    source_path = None
                if source_path is not None and source_path.is_file():
                    dest = self.cache.artifact_path(asset)
                    self._download(asset, url, dest, total=asset.size)
                    self._stage("verify", f"Verifying {asset.name}")
                    try:
                        report = verify_artifact(dest, asset, self.policy)
                    except (ChecksumError, SignatureError):
                        with contextlib.suppress(OSError):
                            dest.unlink()
                        raise
                    self._log(
                        f"Verified local artifact {asset.name} "
                        f"({', '.join(sorted(report.checksums)) or 'no checksum'})"
                    )
                    return dest, report, False
            raise OfflineCacheMissError(
                f"artifact {asset.name} is not available in the offline cache",
                detail=f"cache: {self.cache.root}",
            )
        url = resolve_asset_location(asset, base_source)
        dest = self.cache.artifact_path(asset)
        self._download(asset, url, dest, total=asset.size)
        self._stage("verify", f"Verifying {asset.name}")
        try:
            report = verify_artifact(dest, asset, self.policy)
        except (ChecksumError, SignatureError):
            with contextlib.suppress(OSError):
                dest.unlink()
            self._log(f"Removed failed artifact {asset.name}", level="warning")
            raise
        self._log(
            f"Verified {asset.name} ({', '.join(sorted(report.checksums)) or 'no checksum'})"
        )
        return dest, report, False

    # -- staging/extraction ------------------------------------------------

    def _stage_artifact(
        self, artifact: Path, asset: Asset, version: str, staging_dir: Path
    ) -> Path:
        """Extract/copy *artifact* into *staging_dir* and return the payload root."""

        if staging_dir.exists():
            remove_tree(staging_dir)
        staging_dir.mkdir(parents=True, exist_ok=True)
        name = safe_filename(asset.name)
        if asset.kind == "file" or asset.format == "file":
            self._stage("extract", f"Staging {asset.name}", total=1)
            destination = staging_dir / name
            shutil.copyfile(artifact, destination)
            if artifact.stat().st_mode & 0o111:
                with contextlib.suppress(OSError):
                    os.chmod(destination, destination.stat().st_mode | 0o755)
            self._advance(1)
            return staging_dir
        if asset.format == "zip":
            self._extract_zip(artifact, staging_dir)
        elif asset.format in {"tar", "tar.gz", "tar.xz", "tar.bz2"}:
            self._extract_tar(artifact, staging_dir, asset.format)
        else:
            raise InstallError(
                f"unsupported archive format {asset.format!r} for {asset.name}"
            )
        return self._locate_payload_root(staging_dir, version, asset.name)

    def _locate_payload_root(
        self, staging_dir: Path, version: str, asset_name: str
    ) -> Path:
        entries = list(staging_dir.iterdir())
        if len(entries) != 1:
            return staging_dir
        candidate = entries[0]
        if not candidate.is_dir() or candidate.is_symlink():
            return staging_dir
        inner = list(candidate.iterdir())
        name = candidate.name.lower()
        version_token = version.lower().split("+", 1)[0]
        wrapper_name = (
            name.startswith("qwan")
            or version_token in name
            or name in {"dist", "payload"}
            or (
                len(inner) >= 2
                and not name in {"bin", "lib", "share", "include", "etc"}
            )
        )
        if wrapper_name and inner:
            return candidate
        return staging_dir

    def _checked_member_path(self, root: Path, name: str) -> Path:
        if not name or "\x00" in name:
            raise InstallError("archive contains an empty or invalid member name")
        normalized = name.replace("\\", "/")
        posix = PurePosixPath(normalized)
        if posix.is_absolute() or normalized.startswith("/"):
            raise InstallError(f"archive contains absolute path: {name!r}")
        if any(part == ".." for part in posix.parts):
            raise InstallError(f"archive contains path traversal: {name!r}")
        parts = [part for part in posix.parts if part not in ("", ".")]
        if not parts:
            return root
        target = root.joinpath(*parts)
        resolved_root = root.resolve()
        resolved_target = target.resolve()
        try:
            resolved_target.relative_to(resolved_root)
        except ValueError as exc:
            raise InstallError(
                f"archive member escapes extraction root: {name!r}"
            ) from exc
        return target

    def _extract_tar(self, artifact: Path, dest: Path, fmt: str) -> None:
        mode = {
            "tar": "r:",
            "tar.gz": "r:gz",
            "tar.xz": "r:xz",
            "tar.bz2": "r:bz2",
        }[fmt]
        total_bytes = 0
        try:
            with tarfile.open(artifact, mode) as archive:
                members = archive.getmembers()
                if len(members) > MAX_ARCHIVE_MEMBERS:
                    raise InstallError(
                        f"archive contains too many members ({len(members)})"
                    )
                self._stage(
                    "extract",
                    f"Extracting {artifact.name}",
                    total=len(members),
                )
                for member in members:
                    if member.issym() or member.islnk():
                        raise InstallError(
                            f"archive contains unsupported link: {member.name!r}"
                        )
                    if member.isdev() or member.ischr() or member.isblk() or member.isfifo():
                        raise InstallError(
                            f"archive contains unsupported special file: {member.name!r}"
                        )
                    target = self._checked_member_path(dest, member.name)
                    if member.isdir():
                        target.mkdir(parents=True, exist_ok=True)
                        target.chmod(mode_from_tar(member.mode, 0o755))
                    elif member.isfile():
                        total_bytes += member.size
                        if total_bytes > self.max_extract_bytes:
                            raise InstallError(
                                "archive exceeds maximum extraction size "
                                f"({self.max_extract_bytes} bytes)"
                            )
                        target.parent.mkdir(parents=True, exist_ok=True)
                        source = archive.extractfile(member)
                        if source is None:
                            raise InstallError(
                                f"cannot read archive member {member.name!r}"
                            )
                        with source, open(target, "wb") as handle:
                            shutil.copyfileobj(source, handle, 1024 * 1024)
                        target.chmod(mode_from_tar(member.mode, 0o644))
                    self._advance(1)
        except InstallError:
            raise
        except (tarfile.TarError, OSError, EOFError) as exc:
            raise InstallError(
                f"failed to extract archive {artifact.name}: {exc}"
            ) from exc

    def _extract_zip(self, artifact: Path, dest: Path) -> None:
        total_bytes = 0
        try:
            with zipfile.ZipFile(artifact) as archive:
                infos = archive.infolist()
                if len(infos) > MAX_ARCHIVE_MEMBERS:
                    raise InstallError(
                        f"archive contains too many members ({len(infos)})"
                    )
                self._stage(
                    "extract",
                    f"Extracting {artifact.name}",
                    total=len(infos),
                )
                for info in infos:
                    if info.flag_bits & 0x1:
                        raise InstallError(
                            f"encrypted zip member is not supported: {info.filename!r}"
                        )
                    unix_mode = (info.external_attr >> 16) & 0o170000
                    if unix_mode == stat.S_IFLNK:
                        raise InstallError(
                            f"archive contains unsupported symlink: {info.filename!r}"
                        )
                    target = self._checked_member_path(dest, info.filename)
                    if info.is_dir():
                        target.mkdir(parents=True, exist_ok=True)
                    else:
                        total_bytes += info.file_size
                        if total_bytes > self.max_extract_bytes:
                            raise InstallError(
                                "archive exceeds maximum extraction size "
                                f"({self.max_extract_bytes} bytes)"
                            )
                        target.parent.mkdir(parents=True, exist_ok=True)
                        with archive.open(info) as source, open(target, "wb") as handle:
                            shutil.copyfileobj(source, handle, 1024 * 1024)
                        perms = (info.external_attr >> 16) & 0o777
                        if perms:
                            target.chmod(perms | 0o600)
                    self._advance(1)
        except InstallError:
            raise
        except (zipfile.BadZipFile, OSError, EOFError) as exc:
            raise InstallError(
                f"failed to extract archive {artifact.name}: {exc}"
            ) from exc

    # -- current switching -------------------------------------------------

    def _current_link_info(self) -> Tuple[Optional[str], bool]:
        """Return ``(old_link_target_or_None, is_symlink)``."""

        current = self.layout.current_path
        if current.is_symlink():
            try:
                return os.readlink(current), True
            except OSError:
                return None, True
        if current.exists():
            return None, False
        return None, False

    def _atomic_symlink(self, target_path: Path) -> None:
        current = self.layout.current_path
        token = secrets.token_hex(6)
        tmp_link = self.layout.root / f".current-{token}"
        try:
            link_value = os.path.relpath(str(target_path), str(self.layout.root))
        except ValueError:
            link_value = str(target_path)
        try:
            os.symlink(link_value, str(tmp_link))
        except OSError as exc:
            raise InstallError(
                f"cannot create activation symlink at {current}: {exc}"
            ) from exc
        try:
            if current.exists() and not current.is_symlink():
                raise InstallError(
                    f"{current} exists and is not a symlink; refusing unsafe swap"
                )
            os.replace(str(tmp_link), str(current))
        except BaseException:
            with contextlib.suppress(OSError):
                tmp_link.unlink()
            raise
        fsync_dir(self.layout.root)

    def _restore_current(self, old_link: Optional[str], old_was_symlink: bool, legacy_backup: Optional[Path]) -> None:
        current = self.layout.current_path
        if legacy_backup is not None and legacy_backup.exists():
            with contextlib.suppress(OSError):
                if current.exists() or current.is_symlink():
                    remove_tree(current)
            with contextlib.suppress(OSError):
                os.replace(str(legacy_backup), str(current))
            return
        if old_was_symlink and old_link is not None:
            token = secrets.token_hex(6)
            tmp_link = self.layout.root / f".restore-{token}"
            with contextlib.suppress(OSError):
                os.symlink(old_link, str(tmp_link))
                os.replace(str(tmp_link), str(current))
            return
        # No prior installation (or an unreadable prior symlink): remove the
        # newly created activation link so ``current`` does not dangle.
        if current.is_symlink():
            with contextlib.suppress(OSError):
                current.unlink()

    def _switch_to(self, target_path: Path, version: str) -> Tuple[Optional[str], bool, Optional[Path]]:
        """Point ``current`` at *target_path*, returning rollback information."""

        old_link, was_symlink = self._current_link_info()
        legacy_backup: Optional[Path] = None
        current = self.layout.current_path
        if current.exists() and not current.is_symlink():
            self.layout.backups_dir.mkdir(parents=True, exist_ok=True)
            token = secrets.token_hex(4)
            legacy_backup = self.layout.backups_dir / f"legacy-{token}"
            os.replace(str(current), str(legacy_backup))
        try:
            self._atomic_symlink(target_path)
        except BaseException:
            if legacy_backup is not None and legacy_backup.exists():
                with contextlib.suppress(OSError):
                    os.replace(str(legacy_backup), str(current))
            raise
        return old_link, was_symlink, legacy_backup

    def _resolve_previous_target(self, state: InstallState) -> Path:
        if not state.previous_target:
            raise RollbackError("no previous version is recorded for rollback")
        target = self.layout.resolve_target(state.previous_target)
        if not target.exists():
            raise RollbackError(
                f"previous version target is missing: {target}",
                detail="the previous installation may have been removed manually",
            )
        return target

    # -- install -----------------------------------------------------------

    def install(
        self,
        release: Release,
        asset: Asset,
        *,
        channel: str = "stable",
        base_source: str = "",
        current_version: str = "",
    ) -> UpdateResult:
        self.layout.ensure()
        version = str(release.version)
        version_dir_name = safe_filename(version, fallback="version")
        version_dir = self.layout.versions_dir / version_dir_name
        lock = FileLock(self.layout.lock_path, timeout=self.lock_timeout)
        lock.acquire()
        staging_dir: Optional[Path] = None
        backup_version_dir: Optional[Path] = None
        installed_new_version_dir = False
        switched = False
        committed = False
        old_link: Optional[str] = None
        old_was_symlink = False
        legacy_backup: Optional[Path] = None
        try:
            state = self.state_store.load()
            previous_state = state
            old_version = (
                current_version
                or state.current_version
                or ""
            )
            if version_dir.exists() and not self.force:
                raise InstallError(
                    f"qwan {version} is already installed at {version_dir}",
                    detail="use --force to reinstall or replace it",
                )
            artifact, verification, from_cache = self.fetch_and_verify(
                asset, base_source=base_source
            )
            token = secrets.token_hex(4)
            staging_dir = self.layout.staging_dir / f"stage-{version_dir_name}-{token}"
            self._stage("extract", f"Preparing qwan {version}")
            payload_root = self._stage_artifact(
                artifact, asset, version, staging_dir / "payload"
            )
            # Move payload into place under versions/. If replacing an
            # existing version, keep the old directory aside until success.
            self._stage("install", f"Installing qwan {version} to {version_dir}")
            if version_dir.exists():
                backup_version_dir = self.layout.versions_dir / (
                    f".old-{version_dir_name}-{token}"
                )
                os.replace(str(version_dir), str(backup_version_dir))
            source_root = payload_root
            try:
                os.replace(str(source_root), str(version_dir))
                installed_new_version_dir = True
            except OSError:
                # Cross-device or payload_root == staging fallback: copy tree.
                if version_dir.exists():
                    remove_tree(version_dir)
                if source_root.is_dir():
                    shutil.copytree(source_root, version_dir)
                else:
                    version_dir.mkdir(parents=True, exist_ok=True)
                    shutil.copy2(source_root, version_dir / source_root.name)
                installed_new_version_dir = True
            metadata = {
                "schema": 1,
                "version": version,
                "asset": asset.name,
                "checksums": dict(verification.checksums),
                "installed_at": utc_now(),
                "source": self.cache.manifest_source(channel) if hasattr(self.cache, "manifest_source") else "",
            }
            atomic_write_json(version_dir / ".qwan-install.json", metadata)

            self._stage("swap", f"Activating qwan {version}")
            old_link, old_was_symlink, legacy_backup = self._switch_to(
                version_dir, version
            )
            switched = True

            previous_version = old_version
            previous_target = state.current_target
            if not previous_target:
                if old_link is not None:
                    previous_target = old_link
                elif legacy_backup is not None:
                    previous_target = self.layout.relative_target(legacy_backup)

            new_state = InstallState(
                schema=1,
                current_version=version,
                current_target=self.layout.relative_target(version_dir),
                previous_version=previous_version,
                previous_target=previous_target,
                channel=channel,
                asset_name=asset.name,
                checksums=dict(verification.checksums),
                updated_at=utc_now(),
                history=list(previous_state.history),
                rolled_back_from=previous_state.rolled_back_from,
            )
            entry = {
                "action": "install",
                "version": version,
                "previous_version": previous_version,
                "asset": asset.name,
                "at": new_state.updated_at,
                "from_cache": from_cache,
            }
            new_state.history.append(entry)
            new_state.history = new_state.history[-MAX_HISTORY:]
            try:
                self.state_store.save(new_state)
            except BaseException as exc:
                # State write failed after symlink swap: restore old current.
                self._restore_current(old_link, old_was_symlink, legacy_backup)
                legacy_backup = None
                switched = False
                raise InstallError(
                    f"failed to record installation state: {exc}"
                ) from exc
            committed = True

            # Success: remove replaced version backup and staging directory.
            if backup_version_dir is not None and backup_version_dir.exists():
                with contextlib.suppress(OSError):
                    remove_tree(backup_version_dir)
                backup_version_dir = None
            if staging_dir is not None:
                with contextlib.suppress(OSError):
                    remove_tree(staging_dir)
                staging_dir = None
            self._prune_versions()
            self._log(f"qwan {version} installed and activated")
            return UpdateResult(
                success=True,
                action="install",
                previous_version=previous_version,
                installed_version=version,
                target_path=str(version_dir),
                asset_name=asset.name,
                checksums=dict(verification.checksums),
                signature_verified=verification.signature_verified,
                manifest_signature_verified=verification.manifest_signature_verified,
                message=f"qwan {version} installed ({self.layout.current_path})",
                from_cache=from_cache,
                warnings=list(verification.warnings),
            )
        except UpdateError:
            raise
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            raise InstallError(f"installation failed: {exc}") from exc
        finally:
            # Failure recovery: leave prior current/state intact.
            if switched and not committed:
                self._restore_current(old_link, old_was_symlink, legacy_backup)
                legacy_backup = None
                switched = False
            if not switched:
                if installed_new_version_dir and version_dir.exists():
                    # Only remove the new version if it is not currently active.
                    try:
                        active = self.layout.current_path.is_symlink() and os.path.realpath(
                            self.layout.current_path
                        ) == os.path.realpath(version_dir)
                    except OSError:
                        active = False
                    if not active:
                        with contextlib.suppress(OSError):
                            remove_tree(version_dir)
            if backup_version_dir is not None and backup_version_dir.exists():
                if not version_dir.exists() and not switched:
                    with contextlib.suppress(OSError):
                        os.replace(str(backup_version_dir), str(version_dir))
                elif switched:
                    # New version is active; old copy no longer needed.
                    with contextlib.suppress(OSError):
                        remove_tree(backup_version_dir)
            if staging_dir is not None and staging_dir.exists():
                with contextlib.suppress(OSError):
                    remove_tree(staging_dir)
            lock.release()

    def _prune_versions(self, keep: int = 3) -> None:
        """Best-effort cleanup of very old version directories."""

        try:
            state = self.state_store.load()
        except Exception:
            return
        protected = {
            state.current_target,
            state.previous_target,
            self.layout.relative_target(self.layout.versions_dir / state.current_version)
            if state.current_version
            else "",
        }
        candidates = []
        if self.layout.versions_dir.is_dir():
            for child in self.layout.versions_dir.iterdir():
                if not child.is_dir() or child.name.startswith("."):
                    continue
                rel = self.layout.relative_target(child)
                if rel in protected:
                    continue
                try:
                    mtime = child.stat().st_mtime
                except OSError:
                    continue
                candidates.append((mtime, child))
        candidates.sort(key=lambda item: item[0])
        # Keep protected entries plus the newest (keep - 2) generational dirs.
        extra_keep = max(0, keep - len(protected))
        for _, child in candidates[: max(0, len(candidates) - extra_keep)]:
            with contextlib.suppress(OSError):
                remove_tree(child)

    # -- rollback ----------------------------------------------------------

    def rollback(self) -> RollbackResult:
        self.layout.ensure()
        lock = FileLock(self.layout.lock_path, timeout=self.lock_timeout)
        lock.acquire()
        switched = False
        old_link: Optional[str] = None
        old_was_symlink = False
        legacy_backup: Optional[Path] = None
        try:
            state = self.state_store.load()
            if not state.current_version and not state.previous_version:
                raise RollbackError(
                    "no installation state found; cannot roll back",
                    detail=str(self.layout.state_path),
                )
            target = self._resolve_previous_target(state)
            if not state.previous_version:
                raise RollbackError("no previous version is recorded for rollback")
            current_version = state.current_version or "unknown"
            old_target_rel = state.current_target or ""
            self._stage("rollback", f"Rolling back qwan {current_version} -> {state.previous_version}")
            old_link, old_was_symlink, legacy_backup = self._switch_to(
                target, state.previous_version
            )
            switched = True
            new_state = InstallState(
                schema=1,
                current_version=state.previous_version,
                current_target=state.previous_target,
                previous_version=current_version,
                previous_target=old_target_rel,
                channel=state.channel,
                asset_name=state.asset_name,
                checksums=dict(state.checksums),
                updated_at=utc_now(),
                history=list(state.history),
                rolled_back_from=current_version,
            )
            entry = {
                "action": "rollback",
                "version": state.previous_version,
                "previous_version": current_version,
                "at": new_state.updated_at,
            }
            new_state.history.append(entry)
            new_state.history = new_state.history[-MAX_HISTORY:]
            try:
                self.state_store.save(new_state)
            except BaseException as exc:
                self._restore_current(old_link, old_was_symlink, legacy_backup)
                legacy_backup = None
                switched = False
                raise RollbackError(
                    f"failed to record rollback state: {exc}"
                ) from exc
            self._log(
                f"Rolled back qwan from {current_version} to {state.previous_version}"
            )
            return RollbackResult(
                success=True,
                from_version=current_version,
                to_version=state.previous_version,
                target_path=str(target),
                message=(
                    f"Rolled back qwan from {current_version} to "
                    f"{state.previous_version}"
                ),
            )
        except UpdateError:
            raise
        except BaseException as exc:
            if isinstance(exc, (KeyboardInterrupt, SystemExit)):
                raise
            raise RollbackError(f"rollback failed: {exc}") from exc
        finally:
            lock.release()


def mode_from_tar(mode: int, default: int) -> int:
    perms = int(mode) & 0o777
    if not perms:
        return default
    return perms | 0o600


def detect_local_version(
    layout: Optional[InstallLayout] = None,
    *,
    explicit: Optional[str] = None,
) -> str:
    """Best-effort discovery of the installed/local QWAN version string."""

    if explicit:
        return explicit.strip()
    env = os.environ.get("QWAN_VERSION", "").strip()
    if env:
        return env
    candidates: List[Path] = []
    if layout is not None:
        state_path = layout.state_path
        if state_path.is_file():
            try:
                raw = read_json(state_path)
                if isinstance(raw, dict) and raw.get("current_version"):
                    return str(raw["current_version"]).strip()
            except (OSError, ValueError):
                pass
        candidates.append(layout.current_path / "VERSION")
        candidates.append(layout.root / "VERSION")
    # Source checkout fallback: cli/src/commands/update/cli-ish layout.
    here = Path(__file__).resolve()
    for parent in list(here.parents)[:6]:
        candidates.append(parent / "VERSION")
    for candidate in candidates:
        try:
            if candidate.is_file():
                value = candidate.read_text(encoding="utf-8").strip()
                if value:
                    return value
        except OSError:
            continue
    try:
        from importlib.metadata import version as _dist_version

        value = _dist_version("qwan")
        if value:
            return value
    except Exception:
        pass
    return "0.0.0"

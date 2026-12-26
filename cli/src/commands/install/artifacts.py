"""Artifact resolution, checksum hooks and safe materialisation.

Artifacts come from one of four places:

* a generated payload (launcher/completions/readme),
* the local source tree (build outputs, ``cli/src``, ``studio``, ...),
* a local archive,
* an explicitly configured URL base (``--url-base`` / ``QWAN_URL_BASE``).

No component in the registry points at a hosted model or inference service.
Downloads, when configured by an operator, use only the Python standard
library and are always routed through the checksum hook pipeline before any
file reaches the install prefix.
"""

from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import dataclass, field
import fnmatch
import hashlib
import os
from pathlib import Path
import re
import shutil
import stat
import tarfile
from typing import Any, Callable, Dict, Iterable, List, Mapping, Optional, Protocol, Sequence, Tuple
from urllib.parse import urljoin, urlparse
import zipfile

from .models import (
    ArtifactError,
    ArtifactSpec,
    ChecksumError,
    ChecksumPolicy,
    Component,
    jsonable,
    relative_destination_is_safe,
)
from .paths import PlatformInfo, format_template

CHUNK_SIZE = 1024 * 1024
_SHA256_RE = re.compile(r"^[0-9a-f]{64}$")


@dataclass(frozen=True)
class ChecksumResult:
    algorithm: str
    expected: Optional[str]
    actual: Optional[str]
    verified: bool
    skipped: bool
    path: str
    size_bytes: Optional[int] = None
    component: str = ""
    artifact: str = ""
    source: str = ""

    def to_dict(self) -> Dict[str, Any]:
        return {
            "algorithm": self.algorithm,
            "expected": self.expected,
            "actual": self.actual,
            "verified": self.verified,
            "skipped": self.skipped,
            "path": self.path,
            "size_bytes": self.size_bytes,
            "component": self.component,
            "artifact": self.artifact,
            "source": self.source,
        }


def normalize_sha256(value: Optional[str]) -> Optional[str]:
    """Normalise ``sha256:<hex>`` / plain hex values; validate length."""
    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    if ":" in text:
        algorithm, _, remainder = text.partition(":")
        if algorithm.strip().lower() not in {"sha256", "sha-256"}:
            raise ChecksumError(
                f"unsupported checksum algorithm {algorithm!r}",
                code="install.checksum-algorithm",
            )
        text = remainder.strip()
    text = text.lower()
    if not _SHA256_RE.match(text):
        raise ChecksumError(
            f"invalid sha256 digest: {value!r}",
            code="install.checksum-format",
        )
    return text


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: Path, chunk_size: int = CHUNK_SIZE) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def is_excluded(relative_path: str, patterns: Sequence[str]) -> bool:
    """Return True if a path matches any exclude pattern.

    A pattern matches the full relative path, any path component, or a parent
    directory prefix (so ``"swarm"`` excludes ``swarm/foo.md``).
    """
    if not patterns:
        return False
    rel = relative_path.replace(os.sep, "/").strip("/")
    if not rel:
        return False
    parts = [part for part in rel.split("/") if part]
    for raw_pattern in patterns:
        pattern = raw_pattern.strip().strip("/")
        if not pattern:
            continue
        candidates = {rel, parts[-1]}
        if "/" not in pattern:
            candidates.update(parts)
        for candidate in candidates:
            if fnmatch.fnmatch(candidate, pattern):
                return True
        if "/" in pattern:
            # Match directory prefixes such as "swarm/**" or "docs/swarm".
            if fnmatch.fnmatch(rel, pattern.rstrip("/*") + "/*"):
                return True
    return False


def iter_tree_files(root: Path, exclude: Sequence[str] = ()) -> List[Path]:
    """Return deterministic sorted file paths below ``root``."""
    root = Path(root)
    files: List[Path] = []
    for current, dirnames, filenames in os.walk(root):
        current_path = Path(current)
        rel_dir = current_path.relative_to(root)
        kept_dirs = []
        for dirname in sorted(dirnames):
            rel = (rel_dir / dirname).as_posix() if str(rel_dir) != "." else dirname
            if not is_excluded(rel, exclude):
                kept_dirs.append(dirname)
        dirnames[:] = kept_dirs
        for filename in sorted(filenames):
            rel = (rel_dir / filename).as_posix() if str(rel_dir) != "." else filename
            if is_excluded(rel, exclude):
                continue
            files.append(current_path / filename)
    return files


def sha256_tree(root: Path, exclude: Sequence[str] = ()) -> str:
    """Deterministic digest over relative paths, sizes and file digests."""
    root = Path(root)
    digest = hashlib.sha256()
    for file_path in iter_tree_files(root, exclude):
        rel = file_path.relative_to(root).as_posix()
        digest.update(rel.encode("utf-8"))
        digest.update(b"\x00")
        digest.update(str(file_path.stat().st_size).encode("ascii"))
        digest.update(b"\x00")
        digest.update(sha256_file(file_path).encode("ascii"))
        digest.update(b"\n")
    return digest.hexdigest()


def tree_size(root: Path, exclude: Sequence[str] = ()) -> int:
    total = 0
    for file_path in iter_tree_files(root, exclude):
        try:
            total += file_path.stat().st_size
        except OSError:
            continue
    return total


class ChecksumVerifier(Protocol):
    algorithm: str

    def digest_file(self, path: Path, chunk_size: int = CHUNK_SIZE) -> str: ...

    def digest_bytes(self, data: bytes) -> str: ...

    def digest_tree(self, path: Path, exclude: Sequence[str] = ()) -> str: ...


class Sha256Verifier:
    algorithm = "sha256"

    def digest_file(self, path: Path, chunk_size: int = CHUNK_SIZE) -> str:
        return sha256_file(Path(path), chunk_size)

    def digest_bytes(self, data: bytes) -> str:
        return sha256_bytes(data)

    def digest_tree(self, path: Path, exclude: Sequence[str] = ()) -> str:
        return sha256_tree(Path(path), exclude)


class ChecksumHook(Protocol):
    def on_checksum(self, record: ChecksumResult) -> None: ...


class ChecksumHookManager:
    """Central place where checksums are computed, compared and audited."""

    def __init__(
        self,
        verifier: Optional[ChecksumVerifier] = None,
        hooks: Optional[Iterable[ChecksumHook]] = None,
    ) -> None:
        self.verifier: ChecksumVerifier = verifier or Sha256Verifier()
        self.hooks: List[ChecksumHook] = list(hooks or [])

    def add_hook(self, hook: ChecksumHook) -> None:
        self.hooks.append(hook)

    def _notify(self, record: ChecksumResult) -> None:
        for hook in self.hooks:
            callback = getattr(hook, "on_checksum", None)
            if callable(callback):
                callback(record)
            elif callable(hook):
                hook(record)  # type: ignore[arg-type]
            else:
                raise ChecksumError(
                    f"checksum hook {hook!r} is not callable",
                    code="install.checksum-hook-invalid",
                )

    def verify_digest(
        self,
        actual: str,
        expected: Optional[str],
        *,
        path: str = "",
        size_bytes: Optional[int] = None,
        component: str = "",
        artifact: str = "",
        source: str = "",
        policy: ChecksumPolicy = ChecksumPolicy.VERIFY_IF_PRESENT,
        algorithm: str = "sha256",
        tree: bool = False,
    ) -> ChecksumResult:
        normalized_expected = normalize_sha256(expected)
        actual_lower = actual.lower()
        label = "sha256-tree" if tree else algorithm

        if normalized_expected is None:
            if policy is ChecksumPolicy.REQUIRE:
                raise ChecksumError(
                    (
                        f"checksum required for {component or 'artifact'}:{artifact or path}"
                        " but no sha256 was supplied"
                    ),
                    component=component or None,
                    code="install.checksum-missing",
                    details={"path": path, "source": source},
                )
            record = ChecksumResult(
                algorithm=label,
                expected=None,
                actual=actual_lower,
                verified=False,
                skipped=True,
                path=path,
                size_bytes=size_bytes,
                component=component,
                artifact=artifact,
                source=source,
            )
            self._notify(record)
            return record

        if policy is ChecksumPolicy.OFF:
            record = ChecksumResult(
                algorithm=label,
                expected=normalized_expected,
                actual=actual_lower,
                verified=False,
                skipped=True,
                path=path,
                size_bytes=size_bytes,
                component=component,
                artifact=artifact,
                source=source,
            )
            self._notify(record)
            return record

        matches = actual_lower == normalized_expected
        record = ChecksumResult(
            algorithm=label,
            expected=normalized_expected,
            actual=actual_lower,
            verified=matches,
            skipped=False,
            path=path,
            size_bytes=size_bytes,
            component=component,
            artifact=artifact,
            source=source,
        )
        if not matches:
            # Hooks still observe mismatches for audit/alerting; then fail.
            try:
                self._notify(record)
            finally:
                pass
            raise ChecksumError(
                (
                    f"checksum mismatch for {component or 'artifact'}:{artifact or path}: "
                    f"expected {normalized_expected}, got {actual_lower}"
                ),
                component=component or None,
                code="install.checksum-mismatch",
                details=record.to_dict(),
            )
        self._notify(record)
        return record

    def verify_file(
        self,
        path: Path,
        expected: Optional[str],
        *,
        component: str = "",
        artifact: str = "",
        source: str = "",
        policy: ChecksumPolicy = ChecksumPolicy.VERIFY_IF_PRESENT,
    ) -> ChecksumResult:
        normalized_expected = normalize_sha256(expected)
        # When policy is OFF and no expected digest is present we can skip
        # reading the file entirely.
        if normalized_expected is None and policy is ChecksumPolicy.OFF:
            size = Path(path).stat().st_size if Path(path).exists() else None
            return self.verify_digest(
                "",
                None,
                path=str(path),
                size_bytes=size,
                component=component,
                artifact=artifact,
                source=source,
                policy=policy,
            )
        actual = self.verifier.digest_file(Path(path))
        size = Path(path).stat().st_size
        return self.verify_digest(
            actual,
            normalized_expected,
            path=str(path),
            size_bytes=size,
            component=component,
            artifact=artifact,
            source=source,
            policy=policy,
        )

    def verify_bytes(
        self,
        data: bytes,
        expected: Optional[str],
        *,
        component: str = "",
        artifact: str = "",
        source: str = "generated",
        policy: ChecksumPolicy = ChecksumPolicy.VERIFY_IF_PRESENT,
        label: str = "",
    ) -> ChecksumResult:
        actual = self.verifier.digest_bytes(data)
        return self.verify_digest(
            actual,
            expected,
            path=label,
            size_bytes=len(data),
            component=component,
            artifact=artifact,
            source=source,
            policy=policy,
        )

    def verify_tree(
        self,
        path: Path,
        expected: Optional[str],
        *,
        exclude: Sequence[str] = (),
        component: str = "",
        artifact: str = "",
        source: str = "",
        policy: ChecksumPolicy = ChecksumPolicy.VERIFY_IF_PRESENT,
    ) -> ChecksumResult:
        normalized_expected = normalize_sha256(expected)
        if normalized_expected is None and policy is ChecksumPolicy.OFF:
            return self.verify_digest(
                "",
                None,
                path=str(path),
                size_bytes=tree_size(Path(path), exclude),
                component=component,
                artifact=artifact,
                source=source,
                policy=policy,
                tree=True,
            )
        actual = self.verifier.digest_tree(Path(path), exclude)
        return self.verify_digest(
            actual,
            normalized_expected,
            path=str(path),
            size_bytes=tree_size(Path(path), exclude),
            component=component,
            artifact=artifact,
            source=source,
            policy=policy,
            tree=True,
        )


@dataclass
class ResolvedArtifact:
    component: str
    artifact: str
    kind: str
    source_kind: str  # local | url | generated | missing
    destination: str
    location: Optional[str] = None
    source_label: str = ""
    available: bool = True
    reason: str = ""
    archive_format: str = "auto"
    size_bytes: Optional[int] = None
    sha256_expected: Optional[str] = None
    content: Optional[bytes] = None
    exclude: Tuple[str, ...] = ()
    media_type: str = "application/octet-stream"
    executable: bool = False
    mode: Optional[int] = None
    optional: bool = False
    url: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        return {
            "component": self.component,
            "artifact": self.artifact,
            "kind": self.kind,
            "source_kind": self.source_kind,
            "destination": self.destination,
            "location": self.location,
            "source_label": self.source_label,
            "available": self.available,
            "reason": self.reason,
            "archive_format": self.archive_format,
            "size_bytes": self.size_bytes,
            "sha256_expected": self.sha256_expected,
            "media_type": self.media_type,
            "executable": self.executable,
            "mode": self.mode,
            "optional": self.optional,
            "url": self.url,
            "content_sha256": sha256_bytes(self.content) if self.content is not None else None,
        }


class ArtifactSource(ABC):
    """Resolves component artifacts to concrete locations or generated bytes."""

    @abstractmethod
    def resolve(
        self,
        component: Component,
        artifact: ArtifactSpec,
        *,
        tokens: Mapping[str, Any],
        platform: PlatformInfo,
    ) -> ResolvedArtifact: ...

    @abstractmethod
    def describe(self) -> str: ...


class LocalArtifactSource(ArtifactSource):
    """Resolve artifacts from a local source tree plus an optional URL base."""

    def __init__(
        self,
        root: Path,
        *,
        url_base: Optional[str] = None,
        checksum_overrides: Optional[Mapping[str, str]] = None,
    ) -> None:
        self.root = Path(root)
        self.url_base = url_base.rstrip("/") + "/" if url_base else None
        self.checksum_overrides = {
            str(key): str(value) for key, value in (checksum_overrides or {}).items()
        }

    def describe(self) -> str:
        if self.url_base:
            return f"local:{self.root} (url base {self.url_base})"
        return f"local:{self.root}"

    def _override(self, component: str, artifact: str) -> Optional[str]:
        return self.checksum_overrides.get(f"{component}:{artifact}") or self.checksum_overrides.get(
            artifact
        )

    def _sidecar(self, path: Path) -> Optional[str]:
        sidecar = Path(str(path) + ".sha256")
        if not sidecar.is_file():
            return None
        try:
            content = sidecar.read_text(encoding="utf-8", errors="replace").strip()
        except OSError:
            return None
        if not content:
            return None
        token = content.split()[0]
        try:
            return normalize_sha256(token)
        except ChecksumError:
            return None

    def _expected(self, component: Component, artifact: ArtifactSpec, path: Optional[Path]) -> Optional[str]:
        override = self._override(component.name, artifact.name)
        if override:
            return normalize_sha256(override)
        if artifact.sha256:
            return normalize_sha256(format_template(artifact.sha256, {"version": component.version}))
        if path is not None:
            return self._sidecar(path)
        return None

    def resolve(
        self,
        component: Component,
        artifact: ArtifactSpec,
        *,
        tokens: Mapping[str, Any],
        platform: PlatformInfo,
    ) -> ResolvedArtifact:
        destination = format_template(artifact.destination, tokens)
        if not relative_destination_is_safe(destination):
            return ResolvedArtifact(
                component=component.name,
                artifact=artifact.name,
                kind=artifact.kind,
                source_kind="missing",
                destination=destination,
                available=False,
                reason=f"unsafe destination path: {destination!r}",
                optional=artifact.optional,
            )

        if artifact.kind == "generated":
            source_text = artifact.generated_content or ""
            content_text = format_template(source_text, tokens)
            data = content_text.encode("utf-8")
            expected = artifact.sha256
            if expected:
                expected = normalize_sha256(expected)
            else:
                expected = None
            return ResolvedArtifact(
                component=component.name,
                artifact=artifact.name,
                kind="generated",
                source_kind="generated",
                destination=destination,
                location="generated",
                source_label="generated",
                available=True,
                size_bytes=len(data),
                sha256_expected=expected,
                content=data,
                exclude=(),
                media_type=artifact.media_type,
                executable=artifact.executable,
                mode=artifact.mode,
                optional=artifact.optional,
            )

        # Explicit URL wins; a configured URL base is only a fallback for
        # artifacts that are not available locally.
        explicit_url: Optional[str] = None
        if artifact.url:
            formatted_url = format_template(artifact.url, tokens)
            if formatted_url.startswith(("http://", "https://", "file://")):
                explicit_url = formatted_url
            elif self.url_base:
                explicit_url = urljoin(self.url_base, formatted_url.lstrip("/"))

        if explicit_url:
            expected = self._override(component.name, artifact.name) or (
                normalize_sha256(artifact.sha256) if artifact.sha256 else None
            )
            return ResolvedArtifact(
                component=component.name,
                artifact=artifact.name,
                kind=artifact.kind,
                source_kind="url",
                destination=destination,
                location=explicit_url,
                url=explicit_url,
                source_label=explicit_url,
                available=True,
                archive_format=artifact.archive_format,
                size_bytes=None,
                sha256_expected=expected,
                exclude=tuple(artifact.exclude),
                media_type=artifact.media_type,
                executable=artifact.executable,
                mode=artifact.mode,
                optional=artifact.optional,
            )

        candidates = list(artifact.candidates) or (artifact.name,)
        searched: List[str] = []
        for raw_candidate in candidates:
            candidate = format_template(raw_candidate, tokens)
            candidate_path = Path(candidate)
            if not candidate_path.is_absolute():
                candidate_path = self.root / candidate_path
            searched.append(str(candidate_path))
            try:
                exists = candidate_path.exists()
            except OSError:
                exists = False
            if not exists:
                continue
            if artifact.kind == "tree":
                if not candidate_path.is_dir():
                    continue
                expected = self._expected(component, artifact, candidate_path)
                return ResolvedArtifact(
                    component=component.name,
                    artifact=artifact.name,
                    kind="tree",
                    source_kind="local",
                    destination=destination,
                    location=str(candidate_path),
                    source_label=str(candidate_path),
                    available=True,
                    archive_format=artifact.archive_format,
                    size_bytes=tree_size(candidate_path, artifact.exclude),
                    sha256_expected=expected,
                    exclude=tuple(artifact.exclude),
                    media_type=artifact.media_type,
                    executable=artifact.executable,
                    mode=artifact.mode,
                    optional=artifact.optional,
                )
            if not candidate_path.is_file():
                continue
            archive_format = artifact.archive_format
            effective_kind = artifact.kind
            if artifact.kind == "archive":
                archive_format = detect_archive_format(candidate_path, archive_format)
            expected = self._expected(component, artifact, candidate_path)
            try:
                size = candidate_path.stat().st_size
            except OSError:
                size = None
            return ResolvedArtifact(
                component=component.name,
                artifact=artifact.name,
                kind=effective_kind,
                source_kind="local",
                destination=destination,
                location=str(candidate_path),
                source_label=str(candidate_path),
                available=True,
                archive_format=archive_format,
                size_bytes=size,
                sha256_expected=expected,
                exclude=tuple(artifact.exclude),
                media_type=artifact.media_type,
                executable=artifact.executable,
                mode=artifact.mode,
                optional=artifact.optional,
            )

        if self.url_base:
            raw_url_candidate = (
                format_template(artifact.candidates[0], tokens)
                if artifact.candidates
                else artifact.name
            )
            url_candidate = urljoin(self.url_base, raw_url_candidate.lstrip("/"))
            expected = self._override(component.name, artifact.name) or (
                normalize_sha256(artifact.sha256) if artifact.sha256 else None
            )
            return ResolvedArtifact(
                component=component.name,
                artifact=artifact.name,
                kind=artifact.kind,
                source_kind="url",
                destination=destination,
                location=url_candidate,
                url=url_candidate,
                source_label=url_candidate,
                available=True,
                archive_format=artifact.archive_format,
                size_bytes=None,
                sha256_expected=expected,
                exclude=tuple(artifact.exclude),
                media_type=artifact.media_type,
                executable=artifact.executable,
                mode=artifact.mode,
                optional=artifact.optional,
            )

        return ResolvedArtifact(
            component=component.name,
            artifact=artifact.name,
            kind=artifact.kind,
            source_kind="missing",
            destination=destination,
            available=False,
            reason=(
                f"no source found for {component.name}:{artifact.name}; searched: "
                + ", ".join(searched)
            ),
            source_label=", ".join(searched),
            archive_format=artifact.archive_format,
            exclude=tuple(artifact.exclude),
            media_type=artifact.media_type,
            executable=artifact.executable,
            mode=artifact.mode,
            optional=artifact.optional,
        )


class MappingArtifactSource(LocalArtifactSource):
    """Test/custom source mapping ``component:artifact`` keys to paths."""

    def __init__(
        self,
        mapping: Mapping[str, Path],
        *,
        url_base: Optional[str] = None,
    ) -> None:
        super().__init__(Path.cwd(), url_base=url_base)
        self.mapping = {str(k): Path(v) for k, v in mapping.items()}

    def describe(self) -> str:
        return f"mapping:{len(self.mapping)} entries"

    def resolve(
        self,
        component: Component,
        artifact: ArtifactSpec,
        *,
        tokens: Mapping[str, Any],
        platform: PlatformInfo,
    ) -> ResolvedArtifact:
        if artifact.kind == "generated":
            return super().resolve(component, artifact, tokens=tokens, platform=platform)
        key = f"{component.name}:{artifact.name}"
        mapped = self.mapping.get(key) or self.mapping.get(artifact.name)
        if mapped is None:
            return super().resolve(component, artifact, tokens=tokens, platform=platform)
        destination = format_template(artifact.destination, tokens)
        if not relative_destination_is_safe(destination):
            return ResolvedArtifact(
                component=component.name,
                artifact=artifact.name,
                kind=artifact.kind,
                source_kind="missing",
                destination=destination,
                available=False,
                reason=f"unsafe destination path: {destination!r}",
                optional=artifact.optional,
            )
        if artifact.kind == "tree" and mapped.is_dir():
            expected = self._override(component.name, artifact.name) or self._sidecar(mapped)
            return ResolvedArtifact(
                component=component.name,
                artifact=artifact.name,
                kind="tree",
                source_kind="local",
                destination=destination,
                location=str(mapped),
                source_label=str(mapped),
                size_bytes=tree_size(mapped, artifact.exclude),
                sha256_expected=expected,
                exclude=tuple(artifact.exclude),
                media_type=artifact.media_type,
                executable=artifact.executable,
                mode=artifact.mode,
                optional=artifact.optional,
            )
        if mapped.is_file() and artifact.kind != "tree":
            expected = self._override(component.name, artifact.name) or self._sidecar(mapped)
            return ResolvedArtifact(
                component=component.name,
                artifact=artifact.name,
                kind=artifact.kind,
                source_kind="local",
                destination=destination,
                location=str(mapped),
                source_label=str(mapped),
                archive_format=detect_archive_format(mapped, artifact.archive_format)
                if artifact.kind == "archive"
                else artifact.archive_format,
                size_bytes=mapped.stat().st_size,
                sha256_expected=expected,
                exclude=tuple(artifact.exclude),
                media_type=artifact.media_type,
                executable=artifact.executable,
                mode=artifact.mode,
                optional=artifact.optional,
            )
        return ResolvedArtifact(
            component=component.name,
            artifact=artifact.name,
            kind=artifact.kind,
            source_kind="missing",
            destination=destination,
            location=str(mapped),
            available=False,
            reason=f"mapped source {mapped} is missing or has the wrong type",
            source_label=str(mapped),
            optional=artifact.optional,
        )


def detect_archive_format(path: Path, requested: str = "auto") -> str:
    normalized = (requested or "auto").lower()
    if normalized in {"zip"}:
        return "zip"
    if normalized in {"tar"}:
        return "tar"
    if normalized in {"tar.gz", "tgz", "gz"}:
        return "tar.gz"
    if normalized in {"tar.bz2", "tbz2", "bz2"}:
        return "tar.bz2"
    if normalized in {"tar.xz", "txz", "xz"}:
        return "tar.xz"
    name = Path(path).name.lower()
    if name.endswith(".zip"):
        return "zip"
    if name.endswith((".tar.gz", ".tgz")):
        return "tar.gz"
    if name.endswith((".tar.bz2", ".tbz2")):
        return "tar.bz2"
    if name.endswith((".tar.xz", ".txz")):
        return "tar.xz"
    if name.endswith(".tar"):
        return "tar"
    if zipfile.is_zipfile(path):
        return "zip"
    return "tar"


def _safe_work_name(name: str) -> str:
    cleaned = re.sub(r"[^A-Za-z0-9._-]+", "_", name).strip("._") or "artifact"
    return cleaned[:120]


def _copy_and_hash(source: Path, destination: Path, on_progress: Optional[Callable[[int, Optional[int]], None]] = None) -> Tuple[str, int]:
    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    total = source.stat().st_size
    copied = 0
    with open(source, "rb") as src_handle, open(destination, "wb") as dst_handle:
        while True:
            chunk = src_handle.read(CHUNK_SIZE)
            if not chunk:
                break
            dst_handle.write(chunk)
            digest.update(chunk)
            copied += len(chunk)
            if on_progress:
                on_progress(copied, total)
    shutil.copystat(source, destination)
    return digest.hexdigest(), copied


def _download_and_hash(
    url: str,
    destination: Path,
    *,
    timeout: float = 60.0,
    on_progress: Optional[Callable[[int, Optional[int]], None]] = None,
) -> Tuple[str, int]:
    parsed = urlparse(url)
    if parsed.scheme not in {"http", "https", "file"}:
        raise ArtifactError(
            f"unsupported URL scheme in {url!r}",
            code="install.artifact-url-scheme",
            details={"url": url},
        )
    import urllib.request  # stdlib only; imported lazily

    destination.parent.mkdir(parents=True, exist_ok=True)
    digest = hashlib.sha256()
    total_size: Optional[int] = None
    copied = 0
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response:
            header = response.headers.get("Content-Length") if hasattr(response, "headers") else None
            if header:
                try:
                    total_size = int(header)
                except (TypeError, ValueError):
                    total_size = None
            with open(destination, "wb") as dst_handle:
                while True:
                    chunk = response.read(CHUNK_SIZE)
                    if not chunk:
                        break
                    dst_handle.write(chunk)
                    digest.update(chunk)
                    copied += len(chunk)
                    if on_progress:
                        on_progress(copied, total_size)
    except ArtifactError:
        raise
    except Exception as exc:  # urllib raises several platform-specific types
        raise ArtifactError(
            f"failed to download {url}: {exc}",
            code="install.artifact-download-failed",
            details={"url": url},
        ) from exc
    return digest.hexdigest(), copied


@dataclass
class MaterializedArtifact:
    path: Path
    kind: str
    size_bytes: Optional[int]
    checksum: Optional[ChecksumResult] = None
    downloaded: bool = False

    def to_dict(self) -> Dict[str, Any]:
        return {
            "path": str(self.path),
            "kind": self.kind,
            "size_bytes": self.size_bytes,
            "checksum": self.checksum.to_dict() if self.checksum else None,
            "downloaded": self.downloaded,
        }


def materialize(
    resolved: ResolvedArtifact,
    workdir: Path,
    checksums: ChecksumHookManager,
    *,
    policy: ChecksumPolicy = ChecksumPolicy.VERIFY_IF_PRESENT,
    on_progress: Optional[Callable[[int, Optional[int]], None]] = None,
) -> MaterializedArtifact:
    """Obtain and checksum-verify the raw artifact in a staging workdir.

    Trees are verified in place (read-only) and copied by the executor from
    their verified source; files and archives are copied/downloaded into
    ``workdir`` and checksummed there before use.
    """
    if not resolved.available:
        raise ArtifactError(
            resolved.reason or f"artifact {resolved.component}:{resolved.artifact} is unavailable",
            component=resolved.component,
            code="install.artifact-missing",
            details=resolved.to_dict(),
        )
    workdir = Path(workdir)
    workdir.mkdir(parents=True, exist_ok=True)

    if resolved.kind == "generated":
        content = resolved.content or b""
        expected_generated = resolved.sha256_expected or sha256_bytes(content)
        result = checksums.verify_bytes(
            content,
            expected_generated,
            component=resolved.component,
            artifact=resolved.artifact,
            source="generated",
            policy=policy,
            label=f"{resolved.component}:{resolved.artifact}",
        )
        staged = workdir / f"{_safe_work_name(resolved.component)}-{_safe_work_name(resolved.artifact)}.generated"
        staged.write_bytes(content)
        return MaterializedArtifact(
            path=staged,
            kind="generated",
            size_bytes=len(content),
            checksum=result,
        )

    if resolved.source_kind == "local":
        if not resolved.location:
            raise ArtifactError(
                f"artifact {resolved.component}:{resolved.artifact} has no location",
                component=resolved.component,
                code="install.artifact-missing",
            )
        source_path = Path(resolved.location)
        if resolved.kind == "tree":
            if not source_path.is_dir():
                raise ArtifactError(
                    f"artifact tree {source_path} is not a directory",
                    component=resolved.component,
                    code="install.artifact-missing",
                )
            result = checksums.verify_tree(
                source_path,
                resolved.sha256_expected,
                exclude=resolved.exclude,
                component=resolved.component,
                artifact=resolved.artifact,
                source=str(source_path),
                policy=policy,
            )
            return MaterializedArtifact(
                path=source_path,
                kind="tree",
                size_bytes=result.size_bytes if result.size_bytes is not None else tree_size(source_path, resolved.exclude),
                checksum=result,
            )
        if not source_path.is_file():
            raise ArtifactError(
                f"artifact file {source_path} does not exist",
                component=resolved.component,
                code="install.artifact-missing",
            )
        staged = workdir / f"{_safe_work_name(resolved.component)}-{_safe_work_name(resolved.artifact)}-{source_path.name}"
        actual, size = _copy_and_hash(source_path, staged, on_progress)
        result = checksums.verify_digest(
            actual,
            resolved.sha256_expected,
            path=str(staged),
            size_bytes=size,
            component=resolved.component,
            artifact=resolved.artifact,
            source=str(source_path),
            policy=policy,
        )
        return MaterializedArtifact(path=staged, kind=resolved.kind, size_bytes=size, checksum=result)

    if resolved.source_kind == "url":
        url = resolved.url or resolved.location
        if not url:
            raise ArtifactError(
                f"artifact {resolved.component}:{resolved.artifact} has no URL",
                component=resolved.component,
                code="install.artifact-missing",
            )
        filename = _safe_work_name(Path(urlparse(url).path).name or f"{resolved.artifact}.bin")
        staged = workdir / f"{_safe_work_name(resolved.component)}-{_safe_work_name(resolved.artifact)}-{filename}"
        actual, size = _download_and_hash(url, staged, on_progress=on_progress)
        result = checksums.verify_digest(
            actual,
            resolved.sha256_expected,
            path=str(staged),
            size_bytes=size,
            component=resolved.component,
            artifact=resolved.artifact,
            source=url,
            policy=policy,
        )
        return MaterializedArtifact(
            path=staged,
            kind=resolved.kind,
            size_bytes=size,
            checksum=result,
            downloaded=True,
        )

    raise ArtifactError(
        f"unsupported artifact source kind {resolved.source_kind!r}",
        component=resolved.component,
        code="install.artifact-source",
    )


def copy_tree_to_staging(
    source: Path,
    destination_root: Path,
    *,
    exclude: Sequence[str] = (),
) -> List[Path]:
    """Copy a verified tree into staging, rejecting symlinks and special files."""
    source = Path(source)
    destination_root = Path(destination_root)
    if not source.is_dir():
        raise ArtifactError(
            f"source tree {source} is not a directory",
            code="install.artifact-tree-invalid",
        )
    copied: List[Path] = []
    destination_root.mkdir(parents=True, exist_ok=True)
    for current, dirnames, filenames in os.walk(source):
        current_path = Path(current)
        rel_dir = current_path.relative_to(source)
        dirnames.sort()
        filenames.sort()
        kept_dirs: List[str] = []
        for dirname in dirnames:
            src_dir = current_path / dirname
            rel = (rel_dir / dirname).as_posix() if str(rel_dir) != "." else dirname
            if is_excluded(rel, exclude):
                continue
            if src_dir.is_symlink():
                raise ArtifactError(
                    f"refusing to install symlink in artifact tree: {src_dir}",
                    code="install.artifact-unsafe-entry",
                )
            target_dir = destination_root / rel
            target_dir.mkdir(parents=True, exist_ok=True)
            kept_dirs.append(dirname)
        dirnames[:] = kept_dirs
        for filename in filenames:
            src_file = current_path / filename
            rel = (rel_dir / filename).as_posix() if str(rel_dir) != "." else filename
            if is_excluded(rel, exclude):
                continue
            if src_file.is_symlink():
                raise ArtifactError(
                    f"refusing to install symlink in artifact tree: {src_file}",
                    code="install.artifact-unsafe-entry",
                )
            if not src_file.is_file():
                raise ArtifactError(
                    f"refusing to install special file in artifact tree: {src_file}",
                    code="install.artifact-unsafe-entry",
                )
            target = destination_root / rel
            target.parent.mkdir(parents=True, exist_ok=True)
            shutil.copyfile(src_file, target)
            shutil.copystat(src_file, target)
            copied.append(target)
    return copied


def _member_relative_name(name: str) -> Optional[Path]:
    cleaned = name.replace("\\", "/")
    if not cleaned or cleaned in {".", "./"}:
        return None
    while cleaned.startswith("./"):
        cleaned = cleaned[2:]
    cleaned = cleaned.rstrip("/")
    if not cleaned:
        return None
    if cleaned.startswith("/") or re.match(r"^[A-Za-z]:", cleaned):
        raise ArtifactError(
            f"archive member has an absolute path: {name!r}",
            code="install.artifact-unsafe-entry",
        )
    parts = cleaned.split("/")
    if any(part in {"", ".", ".."} for part in parts):
        raise ArtifactError(
            f"archive member escapes destination: {name!r}",
            code="install.artifact-unsafe-entry",
        )
    return Path(*parts)


def extract_archive_to_staging(
    archive: Path,
    destination_root: Path,
    *,
    archive_format: str = "auto",
) -> List[Path]:
    """Safely extract a zip/tar archive into staging.

    Rejects absolute paths, traversal, symlinks, hardlinks and special files.
    """
    archive = Path(archive)
    destination_root = Path(destination_root)
    fmt = detect_archive_format(archive, archive_format)
    destination_root.mkdir(parents=True, exist_ok=True)
    extracted: List[Path] = []

    if fmt == "zip":
        try:
            with zipfile.ZipFile(archive, "r") as zf:
                for info in zf.infolist():
                    if info.is_dir():
                        relative = _member_relative_name(info.filename)
                        if relative is not None:
                            (destination_root / relative).mkdir(parents=True, exist_ok=True)
                        continue
                    relative = _member_relative_name(info.filename)
                    if relative is None:
                        continue
                    unix_mode = (info.external_attr >> 16) & 0xFFFF
                    file_type = stat.S_IFMT(unix_mode)
                    if file_type == stat.S_IFLNK:
                        raise ArtifactError(
                            f"refusing symlink archive member {info.filename!r}",
                            code="install.artifact-unsafe-entry",
                        )
                    target = destination_root / relative
                    target.parent.mkdir(parents=True, exist_ok=True)
                    with zf.open(info, "r") as src_handle, open(target, "wb") as dst_handle:
                        shutil.copyfileobj(src_handle, dst_handle, CHUNK_SIZE)
                    mode = unix_mode & 0o777
                    if mode:
                        try:
                            os.chmod(target, mode)
                        except OSError:
                            pass
                    extracted.append(target)
        except ArtifactError:
            raise
        except (zipfile.BadZipFile, OSError) as exc:
            raise ArtifactError(
                f"could not extract zip archive {archive}: {exc}",
                code="install.artifact-extract-failed",
            ) from exc
        return extracted

    mode_map = {
        "tar": "r:",
        "tar.gz": "r:gz",
        "tar.bz2": "r:bz2",
        "tar.xz": "r:xz",
    }
    tar_mode = mode_map.get(fmt, "r:*")
    try:
        with tarfile.open(archive, tar_mode) as tf:
            for member in tf.getmembers():
                if member.isdir():
                    relative = _member_relative_name(member.name)
                    if relative is not None:
                        target_dir = destination_root / relative
                        target_dir.mkdir(parents=True, exist_ok=True)
                    continue
                if member.issym() or member.islnk():
                    raise ArtifactError(
                        f"refusing link archive member {member.name!r}",
                        code="install.artifact-unsafe-entry",
                    )
                if not member.isfile():
                    raise ArtifactError(
                        f"refusing special archive member {member.name!r}",
                        code="install.artifact-unsafe-entry",
                    )
                relative = _member_relative_name(member.name)
                if relative is None:
                    continue
                target = destination_root / relative
                target.parent.mkdir(parents=True, exist_ok=True)
                src_handle = tf.extractfile(member)
                if src_handle is None:
                    raise ArtifactError(
                        f"could not read archive member {member.name!r}",
                        code="install.artifact-extract-failed",
                    )
                with src_handle, open(target, "wb") as dst_handle:
                    shutil.copyfileobj(src_handle, dst_handle, CHUNK_SIZE)
                file_mode = member.mode & 0o777
                if file_mode:
                    try:
                        os.chmod(target, file_mode)
                    except OSError:
                        pass
                extracted.append(target)
    except ArtifactError:
        raise
    except (tarfile.TarError, OSError, EOFError) as exc:
        raise ArtifactError(
            f"could not extract tar archive {archive}: {exc}",
            code="install.artifact-extract-failed",
        ) from exc
    return extracted

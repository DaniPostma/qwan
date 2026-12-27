"""Self-update engine for ``qwan-studio update``.

Updates operate only on the QWAN-managed toolchain tree (default
``<data>/toolchain``).  They verify artifacts, stage into a temporary directory,
atomically promote via ``versions/<id>`` and the ``current`` pointer, and keep
rollback state.  No command here compiles, builds, or executes the toolchain.
"""

from __future__ import annotations

from contextlib import contextmanager
from dataclasses import dataclass, field
import json
import os
from pathlib import Path
import shutil
import stat
import tempfile
import time
from typing import Any, Callable, Iterator, Mapping, Optional, Sequence
import urllib.parse
import urllib.request

from .manifest import (
    extract_safe_tar,
    find_artifact_root,
    load_sha256sums,
    parse_sha256sums,
    safe_tar_members,
    sha256_bytes,
    sha256_file,
    temporary_directory,
)
from .models import (
    ArtifactInfo,
    EXIT_BACKEND,
    EXIT_CONFLICT,
    EXIT_FAIL,
    EXIT_INTEGRITY,
    EXIT_NOT_FOUND,
    EXIT_OK,
    EXIT_PERMISSION,
    EXIT_SOURCE,
    EXIT_USAGE,
    LifecycleError,
    Status,
    UpdatePlan,
    UpdateResult,
    VersionDecision,
    utc_now,
)
from .paths import (
    cache_dir,
    data_dir,
    env_bool,
    norm,
    path_exists,
    toolchain_root,
)
from .rollback import RollbackManager
from .version import (
    Version,
    artifact_name,
    channel_allows_version,
    check_for_update,
    detect_local_version,
    detect_platform,
    installer_asset_candidates,
    normalize_channel,
    select_release,
)


VerificationHook = Callable[[ArtifactInfo, Path], Any]

_HOOKS: list[tuple[str, VerificationHook]] = []
_METADATA_FILES = {"VERSION", "version.txt", "CHANGELOG.md", "CHANGELOG", "SHA256SUMS", "manifest.json", "meta.json"}


def register_verification_hook(name: str, hook: VerificationHook) -> None:
    """Register an extra checksum/trust hook invoked during update verification."""

    _HOOKS[:] = [(existing_name, fn) for existing_name, fn in _HOOKS if existing_name != name]
    _HOOKS.append((name, hook))


def unregister_verification_hook(name: str) -> bool:
    before = len(_HOOKS)
    _HOOKS[:] = [(existing_name, fn) for existing_name, fn in _HOOKS if existing_name != name]
    return len(_HOOKS) != before


def list_verification_hooks() -> list[str]:
    return [name for name, _fn in _HOOKS]


@dataclass
class UpdateOptions:
    source: Optional[str] = None
    check: bool = False
    channel: Optional[str] = None
    version: Optional[str] = None
    dry_run: bool = False
    rollback: bool = False
    to_id: Optional[str] = None
    info: bool = False
    changelog: bool = False
    force: bool = False
    allow_downgrade: bool = False
    offline: bool = False
    root: Optional[str] = None
    state_path: Optional[str] = None
    expected_sha256: Optional[str] = None
    checksum_file: Optional[str] = None
    hooks: list[VerificationHook] = field(default_factory=list)
    timeout: float = 30.0
    local_version: Optional[str] = None
    env: Optional[Mapping[str, str]] = None
    signature: Optional[str] = None
    signature_file: Optional[str] = None
    public_key: Optional[str] = None
    public_keys: list[str] = field(default_factory=list)
    require_signature: bool = False
    progress: Optional[Any] = None


@dataclass
class _Prepared:
    artifact: ArtifactInfo
    root: Path
    cleanup_dir: Optional[Path] = None
    archive_digest: str = ""


def _env(opts: UpdateOptions) -> Mapping[str, str]:
    return os.environ if opts.env is None else opts.env


def _resolve_channel(opts: UpdateOptions, env: Mapping[str, str], manager: RollbackManager) -> str:
    state = manager.load_state()
    configured = (
        opts.channel
        or str(env.get("QWAN_UPDATE_CHANNEL", "")).strip()
        or str(env.get("QWAN_CHANNEL", "")).strip()
    )
    if configured:
        return normalize_channel(configured)
    # State history entry may carry channel.
    for entry in reversed(state.history):
        value = entry.get("channel")
        if value:
            try:
                return normalize_channel(str(value))
            except ValueError:
                pass
    return "stable"


def _resolve_source(opts: UpdateOptions, env: Mapping[str, str]) -> str:
    raw = (
        opts.source
        or str(env.get("QWAN_UPDATE_SOURCE", "")).strip()
        or str(env.get("QWAN_TOOLCHAIN_SOURCE", "")).strip()
    )
    if not raw:
        raise LifecycleError(
            "no update source configured",
            code="E_NO_UPDATE_SOURCE",
            exit_code=EXIT_SOURCE,
            hints=[
                "pass --from PATH or set QWAN_UPDATE_SOURCE",
                "use --check with a configured source, or --rollback to switch back",
            ],
        )
    return raw


def _is_url(value: str) -> bool:
    parsed = urllib.parse.urlparse(value)
    return parsed.scheme in {"http", "https", "file"}


def _local_path(value: str) -> Optional[Path]:
    if value.startswith("file://"):
        parsed = urllib.parse.urlparse(value)
        return Path(urllib.request.url2pathname(parsed.path)).expanduser()
    if _is_url(value):
        return None
    return Path(value).expanduser()


def _download(url: str, destination: Path, timeout: float) -> Path:
    parsed = urllib.parse.urlparse(url)
    if parsed.scheme == "file":
        source = Path(urllib.request.url2pathname(parsed.path))
        if not source.is_file():
            raise LifecycleError(
                f"update source not found: {source}",
                code="E_SOURCE_NOT_FOUND",
                exit_code=EXIT_NOT_FOUND,
            )
        destination.parent.mkdir(parents=True, exist_ok=True)
        shutil.copyfile(source, destination)
        return destination
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        with urllib.request.urlopen(url, timeout=timeout) as response, open(destination, "wb") as handle:
            while True:
                chunk = response.read(1024 * 128)
                if not chunk:
                    break
                handle.write(chunk)
    except Exception as exc:
        raise LifecycleError(
            f"failed to download update artifact from {url}: {type(exc).__name__}: {exc}",
            code="E_DOWNLOAD",
            exit_code=EXIT_SOURCE,
            hints=["verify network access or use a local --from path"],
        ) from exc
    return destination


def _read_version_from_tree(root: Path, explicit: Optional[str] = None) -> tuple[str, str]:
    if explicit:
        try:
            return str(Version.parse(explicit)), "option"
        except ValueError as exc:
            raise LifecycleError(str(exc), code="E_USAGE", exit_code=EXIT_USAGE) from exc
    for name in ("VERSION", "version.txt"):
        candidate = root / name
        if candidate.is_file():
            try:
                text = candidate.read_text(encoding="utf-8").strip()
                if text:
                    return str(Version.parse(text)), name
            except (OSError, UnicodeDecodeError, ValueError):
                pass
    for name in ("manifest.json", "update-manifest.json", "meta.json"):
        candidate = root / name
        if not candidate.is_file():
            continue
        try:
            data = json.loads(candidate.read_text(encoding="utf-8"))
        except (OSError, ValueError, UnicodeDecodeError):
            continue
        if isinstance(data, Mapping):
            raw = data.get("version") or data.get("release") or data.get("tag")
            if raw:
                try:
                    return str(Version.parse(str(raw))), name
                except ValueError:
                    pass
    return "", ""


def _manifest_metadata(root: Path) -> dict[str, Any]:
    for name in ("manifest.json", "update-manifest.json"):
        path = root / name
        if not path.is_file():
            continue
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
            if isinstance(data, Mapping):
                return dict(data)
        except (OSError, ValueError, UnicodeDecodeError):
            continue
    return {}


def _collect_files(root: Path, *, exclude_top: Sequence[str] = ()) -> tuple[list[dict[str, Any]], str]:
    """Hash regular files under *root* in deterministic sorted order."""

    files: list[dict[str, Any]] = []
    aggregate = bytearray()
    excluded = set(exclude_top)
    for current, dirnames, filenames in os.walk(root):
        dirnames.sort()
        filenames.sort()
        current_path = Path(current)
        rel_dir = current_path.relative_to(root)
        if rel_dir == Path("."):
            dirnames[:] = [d for d in dirnames if d not in excluded]
        for dirname in list(dirnames):
            full = current_path / dirname
            if full.is_symlink():
                raise LifecycleError(
                    f"artifact contains unsupported symlink directory: {full}",
                    code="E_ARTIFACT_INTEGRITY",
                    exit_code=EXIT_INTEGRITY,
                )
        for filename in filenames:
            full = current_path / filename
            rel = full.relative_to(root).as_posix()
            if rel in excluded:
                continue
            info = os.lstat(full)
            if stat.S_ISLNK(info.st_mode):
                raise LifecycleError(
                    f"artifact contains unsupported symlink: {rel}",
                    code="E_ARTIFACT_INTEGRITY",
                    exit_code=EXIT_INTEGRITY,
                )
            if not stat.S_ISREG(info.st_mode):
                raise LifecycleError(
                    f"artifact contains unsupported file type: {rel}",
                    code="E_ARTIFACT_INTEGRITY",
                    exit_code=EXIT_INTEGRITY,
                )
            digest = sha256_file(full)
            files.append(
                {
                    "path": rel,
                    "bytes": int(info.st_size),
                    "sha256": digest,
                    "mode": int(stat.S_IMODE(info.st_mode)),
                }
            )
            aggregate.extend(rel.encode("utf-8"))
            aggregate.extend(b"\0")
            aggregate.extend(digest.encode("ascii"))
            aggregate.extend(b"\n")
    return files, sha256_bytes(bytes(aggregate))


def _verify_checksum_file(root: Path, files: Sequence[dict[str, Any]], checksum_file: Optional[str] = None) -> tuple[bool, str, list[str]]:
    expected_path = Path(checksum_file).expanduser() if checksum_file else root / "SHA256SUMS"
    if not expected_path.is_file():
        if checksum_file:
            return False, str(expected_path), [f"checksum file not found: {expected_path}"]
        return False, "", []
    try:
        sums = load_sha256sums(expected_path)
    except (OSError, UnicodeDecodeError) as exc:
        return False, str(expected_path), [f"cannot read checksum file: {exc}"]
    if not sums:
        return False, str(expected_path), ["checksum file is empty"]
    problems: list[str] = []
    by_path = {item["path"]: item for item in files}
    if "*" in sums:
        # Bare digest only usable for single-file artifacts.
        if len(files) == 1:
            actual = files[0]["sha256"]
            if actual != sums["*"]:
                problems.append(f"digest mismatch for {files[0]['path']}")
            return not problems, str(expected_path), problems
        return False, str(expected_path), ["bare checksum digest cannot verify multiple files"]
    listed: set[str] = set()
    for rel, digest in sums.items():
        clean = rel.lstrip("./") if rel.startswith("./") else rel
        cleaner = clean[2:] if clean.startswith("./") else clean
        candidate = by_path.get(rel) or by_path.get(clean) or by_path.get(cleaner)
        if candidate is None:
            # Accept matching by basename only when unambiguous and path is plain.
            matches = [item for item in files if os.path.basename(item["path"]) == os.path.basename(rel)]
            candidate = matches[0] if len(matches) == 1 else None
        if candidate is None:
            problems.append(f"checksum references missing file: {rel}")
            continue
        listed.add(candidate["path"])
        if candidate["sha256"] != digest.lower():
            problems.append(f"checksum mismatch for {rel}")
    unlisted = [
        item["path"]
        for item in files
        if item["path"] not in listed and item["path"] not in _METADATA_FILES
    ]
    if unlisted:
        problems.append("payload files missing from SHA256SUMS: " + ", ".join(unlisted[:10]))
    return not problems, str(expected_path), problems


def _run_hooks(
    opts: UpdateOptions,
    artifact: ArtifactInfo,
    root: Path,
    *,
    env: Mapping[str, str],
) -> list[str]:
    """Invoke custom verification hooks; any falsey/raise fails verification."""

    problems: list[str] = []
    hooks = list(_HOOKS) + [(f"option-{index}", fn) for index, fn in enumerate(opts.hooks)]
    for name, fn in hooks:
        try:
            outcome = fn(artifact, root)
        except Exception as exc:
            problems.append(f"verification hook {name!r} failed: {type(exc).__name__}: {exc}")
            continue
        if outcome is False or outcome is None:
            if outcome is None and name.startswith("option-"):
                problems.append(f"verification hook {name!r} returned no decision")
            elif outcome is False:
                problems.append(f"verification hook {name!r} rejected the artifact")
        elif isinstance(outcome, Mapping):
            if not outcome.get("ok", False):
                problems.append(f"verification hook {name!r} rejected: {outcome.get('reason', 'no reason')}")
        elif isinstance(outcome, str) and outcome not in {"ok", "pass", "verified", "true", ""}:
            problems.append(f"verification hook {name!r}: {outcome}")
    return problems


def _env_truthy(env: Mapping[str, str], name: str) -> bool:
    return str(env.get(name, "") or "").strip().lower() in {"1", "true", "yes", "on"}


def _emit_progress(
    opts: UpdateOptions,
    stage: str,
    message: str = "",
    *,
    completed: int = 0,
    total: Optional[int] = None,
    level: str = "info",
    detail: str = "",
) -> None:
    """Emit a progress event to an optional reporter without failing updates."""

    sink = opts.progress
    if sink is None:
        return
    try:
        from commands.update.progress import ProgressEvent

        event = ProgressEvent(
            stage=stage,
            message=message,
            completed=completed,
            total=total,
            level=level,
            detail=detail,
        )
        handler = getattr(sink, "handle_event", None)
        if callable(handler):
            handler(event)
        elif callable(sink):
            sink(event)
    except Exception:
        pass


def _read_text_candidate(value: Optional[str]) -> Optional[str]:
    if not value:
        return None
    path = Path(str(value)).expanduser()
    if path.is_file():
        try:
            return path.read_text(encoding="utf-8").strip()
        except OSError:
            return None
    return str(value).strip() or None


def _load_signature_text(
    opts: UpdateOptions,
    env: Mapping[str, str],
    local_path: Path,
    root: Path,
) -> tuple[Optional[str], str]:
    """Resolve a detached Ed25519 signature from options, env, or sidecar files."""

    if opts.signature_file:
        sig_path = Path(opts.signature_file).expanduser()
        try:
            text = sig_path.read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
        if not text:
            raise LifecycleError(
                f"signature file could not be read: {opts.signature_file}",
                code="E_SIGNATURE_IO",
                exit_code=EXIT_INTEGRITY,
            )
        return text.splitlines()[0].strip(), str(opts.signature_file)
    env_file = str(env.get("QWAN_UPDATE_SIGNATURE_FILE", "") or env.get("QWAN_SIGNATURE_FILE", "") or "").strip()
    if env_file:
        sig_path = Path(env_file).expanduser()
        try:
            text = sig_path.read_text(encoding="utf-8").strip()
        except OSError:
            text = ""
        if not text:
            raise LifecycleError(
                f"signature file could not be read: {env_file}",
                code="E_SIGNATURE_IO",
                exit_code=EXIT_INTEGRITY,
            )
        return text.splitlines()[0].strip(), env_file
    for value in (
        opts.signature,
        env.get("QWAN_UPDATE_SIGNATURE"),
        env.get("QWAN_SIGNATURE"),
    ):
        text = _read_text_candidate(value)
        if text:
            return text.splitlines()[0].strip(), "explicit"
    sidecars: list[Path] = []
    if local_path.is_file():
        sidecars.extend(
            [
                Path(f"{local_path}.sig"),
                Path(f"{local_path}.sig.txt"),
                local_path.with_suffix(local_path.suffix + ".sig"),
            ]
        )
    sidecars.extend(
        [
            root / "SHA256SUMS.sig",
            root / "artifact.sig",
            root / "qwan.sig",
        ]
    )
    seen: set[str] = set()
    for candidate in sidecars:
        key = str(candidate)
        if key in seen:
            continue
        seen.add(key)
        if candidate.is_file():
            try:
                text = candidate.read_text(encoding="utf-8").strip()
            except OSError:
                continue
            if text:
                return text.splitlines()[0].strip(), str(candidate)
    return None, ""


def _load_trusted_keys(opts: UpdateOptions, env: Mapping[str, str]) -> dict[str, bytes]:
    """Build the trusted Ed25519 key map from env, config, and explicit keys."""

    from commands.update.verify import SignatureError, TrustStore, decode_public_key

    keys: dict[str, bytes] = {}
    try:
        env_store = TrustStore.from_env("QWAN_UPDATE_TRUSTED_KEYS")
        for key_id, key in env_store.items():
            keys[str(key_id)] = bytes(key)
    except SignatureError as exc:
        raise LifecycleError(
            f"invalid trusted key configuration: {exc}",
            code="E_SIGNATURE_KEY",
            exit_code=EXIT_INTEGRITY,
            hints=["fix QWAN_UPDATE_TRUSTED_KEYS or trusted-keys.json"],
        ) from exc
    home = Path(str(env.get("HOME", "") or Path.home()))
    xdg_config = Path(str(env.get("XDG_CONFIG_HOME", "") or (home / ".config")))
    key_file = xdg_config / "qwan" / "trusted-keys.json"
    if key_file.is_file():
        try:
            file_store = TrustStore.from_file(key_file)
            for key_id, key in file_store.items():
                keys.setdefault(str(key_id), bytes(key))
        except SignatureError as exc:
            raise LifecycleError(
                f"invalid trusted key file {key_file}: {exc}",
                code="E_SIGNATURE_KEY",
                exit_code=EXIT_INTEGRITY,
            ) from exc
    raw_keys: list[str] = []
    if opts.public_key:
        raw_keys.append(opts.public_key)
    raw_keys.extend(opts.public_keys)
    for env_name in ("QWAN_UPDATE_PUBLIC_KEY", "QWAN_PUBLIC_KEY", "QWAN_RELEASE_PUBLIC_KEY"):
        raw = str(env.get(env_name, "") or "").strip()
        if raw:
            raw_keys.extend(part.strip() for part in raw.split(",") if part.strip())
    for raw in raw_keys:
        try:
            public = decode_public_key(raw)
        except SignatureError as exc:
            raise LifecycleError(
                f"invalid Ed25519 public key: {exc}",
                code="E_SIGNATURE_KEY",
                exit_code=EXIT_INTEGRITY,
                hints=["pass --public-key with a 32-byte hex/base64 Ed25519 public key"],
            ) from exc
        keys.setdefault(f"key-{len(keys) + 1}", public)
    return keys


def _verify_signature(
    opts: UpdateOptions,
    env: Mapping[str, str],
    artifact: ArtifactInfo,
    local_path: Path,
    root: Path,
) -> None:
    """Verify a detached Ed25519 signature over the artifact when provided."""

    from commands.update.verify import SignatureError, decode_signature, ed25519_verify

    require = bool(
        opts.require_signature
        or _env_truthy(env, "QWAN_UPDATE_REQUIRE_SIGNATURE")
        or _env_truthy(env, "QWAN_REQUIRE_SIGNATURE")
    )
    signature_text, source = _load_signature_text(opts, env, local_path, root)
    if not signature_text:
        if require:
            raise LifecycleError(
                "artifact signature is required but none was provided",
                code="E_SIGNATURE_REQUIRED",
                exit_code=EXIT_INTEGRITY,
                hints=[
                    "pass --signature FILE|HEX|BASE64 or --signature-file PATH",
                    "place <artifact>.sig next to the artifact or SHA256SUMS.sig in the bundle",
                ],
            )
        return
    keys = _load_trusted_keys(opts, env)
    if not keys:
        raise LifecycleError(
            "artifact is signed but no trusted Ed25519 public key is configured",
            code="E_SIGNATURE_KEY",
            exit_code=EXIT_INTEGRITY,
            hints=[
                "pass --public-key KEY or set QWAN_UPDATE_TRUSTED_KEYS/trusted-keys.json",
            ],
        )
    try:
        signature = decode_signature(signature_text)
    except SignatureError as exc:
        raise LifecycleError(
            f"invalid Ed25519 signature: {exc}",
            code="E_SIGNATURE_INVALID",
            exit_code=EXIT_INTEGRITY,
            data={"signature_source": source},
        ) from exc
    try:
        if local_path.is_file():
            message = local_path.read_bytes()
        else:
            # Directory bundles are signed over their canonical content digest.
            message = artifact.digest.encode("utf-8")
    except OSError as exc:
        raise LifecycleError(
            f"could not read artifact for signature verification: {exc}",
            code="E_SIGNATURE_IO",
            exit_code=EXIT_INTEGRITY,
        ) from exc
    valid: list[str] = []
    for key_id, public_key in keys.items():
        if ed25519_verify(public_key, message, signature):
            valid.append(str(key_id))
    if not valid:
        raise LifecycleError(
            "Ed25519 signature did not verify with any trusted key",
            code="E_SIGNATURE_INVALID",
            exit_code=EXIT_INTEGRITY,
            data={"signature_source": source, "trusted_key_ids": sorted(keys)},
            hints=["verify the signature was produced with the matching release signing key"],
        )
    artifact.signatures_verified = True
    artifact.metadata["signature_source"] = source
    artifact.metadata["signature_keys"] = sorted(valid)
    artifact.metadata["signature_algorithm"] = "ed25519"


def _preflight_archive(path: Path) -> tuple[list[Any], list[str]]:
    return safe_tar_members(path)


def _prepare_source(
    source: str,
    opts: UpdateOptions,
    env: Mapping[str, str],
) -> _Prepared:
    """Copy/download/extract *source* to a private workspace and verify it."""

    cleanup: Optional[Path] = None
    local = _local_path(source)
    artifact_source = source
    try:
        if local is None:
            if opts.offline:
                raise LifecycleError(
                    "remote update source cannot be used with --offline",
                    code="E_OFFLINE",
                    exit_code=EXIT_SOURCE,
                )
            temp = temporary_directory("qwan-update-dl-")
            cleanup = temp
            name = os.path.basename(urllib.parse.urlparse(source).path) or "qwan-artifact.tar.gz"
            downloaded = _download(source, temp / name, opts.timeout)
            local = downloaded
        if not local.exists():
            raise LifecycleError(
                f"update source not found: {local}",
                code="E_SOURCE_NOT_FOUND",
                exit_code=EXIT_NOT_FOUND,
                hints=["check --from PATH or QWAN_UPDATE_SOURCE"],
            )
        if local.is_dir():
            root = find_artifact_root(local)
            files, tree_digest = _collect_files(root)
            version, version_source = _read_version_from_tree(root, opts.version)
            archive_digest = ""
            digest = tree_digest
            kind = "directory"
        elif local.is_file():
            name = local.name.lower()
            if not (name.endswith((".tar.gz", ".tgz", ".tar", ".tar.xz", ".tar.bz2", ".txz", ".tbz2"))):
                raise LifecycleError(
                    f"unsupported update artifact format: {local.name}",
                    code="E_UNSUPPORTED_ARTIFACT",
                    exit_code=EXIT_INTEGRITY,
                    hints=["use a directory bundle or .tar.gz/.tar archive"],
                )
            archive_digest = sha256_file(local)
            digest = archive_digest
            members, errors = _preflight_archive(local)
            if errors:
                raise LifecycleError(
                    "unsafe or invalid update archive: " + "; ".join(errors[:5]),
                    code="E_ARCHIVE_INTEGRITY",
                    exit_code=EXIT_INTEGRITY,
                )
            temp = temporary_directory("qwan-update-extract-")
            if cleanup is not None:
                shutil.rmtree(cleanup, ignore_errors=True)
            cleanup = temp
            extract_dir = temp / "extract"
            try:
                extract_safe_tar(local, extract_dir, members=members)
            except (ValueError, OSError) as exc:
                raise LifecycleError(
                    f"failed to extract update archive: {exc}",
                    code="E_ARCHIVE_INTEGRITY",
                    exit_code=EXIT_INTEGRITY,
                ) from exc
            root = find_artifact_root(extract_dir)
            files, _tree_digest = _collect_files(root)
            version, version_source = _read_version_from_tree(root, opts.version)
            kind = "archive"
        else:
            raise LifecycleError(
                f"update source must be a directory or archive: {local}",
                code="E_USAGE",
                exit_code=EXIT_USAGE,
            )

        if not (root / "qwan").is_file() and not (root / "bin" / "qwan").is_file():
            raise LifecycleError(
                f"update artifact does not contain a 'qwan' executable at root or bin/: {root}",
                code="E_ARTIFACT_INCOMPLETE",
                exit_code=EXIT_BACKEND,
                hints=["expected a directory bundle or release archive with qwan"],
            )
        metadata = _manifest_metadata(root)
        changelog = _read_changelog(root, version)
        artifact = ArtifactInfo(
            source=artifact_source,
            kind=kind,
            version=version,
            version_source=version_source,
            digest=digest,
            size=sum(int(item["bytes"]) for item in files),
            files=files,
            changelog=changelog,
            metadata=metadata,
        )
        if artifact_source != str(local):
            artifact.metadata.setdefault("resolved_path", str(local))
        checksum_ok, checksum_source, checksum_problems = _verify_checksum_file(
            root,
            files,
            opts.checksum_file,
        )
        if checksum_source:
            artifact.checksum_source = checksum_source
            artifact.checksums_verified = checksum_ok
        if checksum_problems:
            raise LifecycleError(
                "checksum verification failed: " + "; ".join(checksum_problems[:5]),
                code="E_CHECKSUM_MISMATCH",
                exit_code=EXIT_INTEGRITY,
                hints=["re-download the artifact or update the SHA256SUMS file"],
                data={"problems": checksum_problems, "checksum_source": checksum_source},
            )
        expected = (opts.expected_sha256 or str(env.get("QWAN_SHA256", "")).strip() or "").strip().lower()
        if expected:
            if len(expected) != 64 or any(ch not in "0123456789abcdef" for ch in expected):
                raise LifecycleError(
                    "expected SHA-256 must be 64 hexadecimal characters",
                    code="E_USAGE",
                    exit_code=EXIT_USAGE,
                )
            actual = archive_digest or digest
            if kind == "directory":
                # Allow expected digest to match either tree digest or qwan binary.
                qwan_path = root / "qwan" if (root / "qwan").is_file() else root / "bin" / "qwan"
                binary_digest = sha256_file(qwan_path)
                candidates = {digest, binary_digest}
            else:
                candidates = {actual}
            if expected not in candidates:
                raise LifecycleError(
                    f"SHA-256 mismatch: expected {expected}, got {actual}",
                    code="E_CHECKSUM_MISMATCH",
                    exit_code=EXIT_INTEGRITY,
                    hints=["verify --sha256 / QWAN_SHA256 matches this artifact"],
                )
            artifact.checksums_verified = True
            artifact.checksum_source = artifact.checksum_source or "explicit"
        _verify_signature(opts, env, artifact, local, root)
        hook_problems = _run_hooks(opts, artifact, root, env=env)
        if hook_problems:
            raise LifecycleError(
                "custom verification hook rejected artifact: " + "; ".join(hook_problems[:5]),
                code="E_HOOK_REJECTED",
                exit_code=EXIT_INTEGRITY,
                data={"problems": hook_problems},
            )
        return _Prepared(artifact=artifact, root=root, cleanup_dir=cleanup, archive_digest=archive_digest)
    except Exception:
        if cleanup is not None:
            shutil.rmtree(cleanup, ignore_errors=True)
        raise


def _read_changelog(root: Path, version: str) -> str:
    for name in ("CHANGELOG.md", "CHANGELOG", "changelog.txt"):
        path = root / name
        if not path.is_file():
            continue
        try:
            text = path.read_text(encoding="utf-8", errors="replace")
        except OSError:
            continue
        if version:
            section = _extract_changelog_section(text, version)
            if section:
                return section
        return text[:4000].rstrip()
    metadata = _manifest_metadata(root)
    raw = metadata.get("changelog") or metadata.get("notes")
    if isinstance(raw, str):
        return raw
    if isinstance(raw, (list, tuple)):
        return "\n".join(str(item) for item in raw)
    return ""


def _extract_changelog_section(text: str, version: str) -> str:
    import re

    pattern = re.compile(rf"^#+\s*\[?v?{re.escape(version.lstrip('vV'))}\]?.*$", re.IGNORECASE | re.MULTILINE)
    match = pattern.search(text)
    if not match:
        return ""
    rest = text[match.start():]
    lines = rest.splitlines()
    result = [lines[0]]
    for line in lines[1:]:
        if line.startswith("#") and not line.startswith("###"):
            break
        result.append(line)
    return "\n".join(result).strip()


def _copy_tree_checked(source: Path, destination: Path) -> None:
    """Copy regular files/directories preserving executable bits."""

    destination.mkdir(parents=True, exist_ok=True)
    for current, dirnames, filenames in os.walk(source):
        dirnames.sort()
        filenames.sort()
        current_path = Path(current)
        rel = current_path.relative_to(source)
        target_dir = destination / rel
        target_dir.mkdir(parents=True, exist_ok=True)
        for dirname in dirnames:
            full = current_path / dirname
            if full.is_symlink():
                raise LifecycleError(
                    f"refusing to copy symlink directory from artifact: {full}",
                    code="E_ARTIFACT_INTEGRITY",
                    exit_code=EXIT_INTEGRITY,
                )
        for filename in filenames:
            full = current_path / filename
            target = target_dir / filename
            info = os.lstat(full)
            if stat.S_ISLNK(info.st_mode) or not stat.S_ISREG(info.st_mode):
                raise LifecycleError(
                    f"refusing to copy non-regular artifact file: {full}",
                    code="E_ARTIFACT_INTEGRITY",
                    exit_code=EXIT_INTEGRITY,
                )
            shutil.copyfile(full, target)
            mode = int(stat.S_IMODE(info.st_mode)) | 0o600
            os.chmod(target, mode)


def _artifact_id(artifact: ArtifactInfo, explicit_version: Optional[str]) -> str:
    raw = explicit_version or artifact.version
    if raw:
        safe = "".join(ch if ch.isalnum() or ch in "._+-" else "_" for ch in raw)
        return safe or f"sha256-{artifact.digest[:12]}"
    return f"sha256-{artifact.digest[:12]}"


def _current_state_metrics(manager: RollbackManager, opts: UpdateOptions, env: Mapping[str, str]) -> tuple[str, str, str]:
    state = manager.load_state()
    local = (
        opts.local_version
        or state.current_version
        or detect_local_version(env)
    )
    current_id = state.current_id
    digest = ""
    if current_id:
        meta_path = manager.version_dir(current_id) / "meta.json"
        if meta_path.is_file():
            try:
                data = json.loads(meta_path.read_text(encoding="utf-8"))
                if isinstance(data, Mapping):
                    digest = str(data.get("digest", "") or "")
                    if not local or opts.local_version is None and state.current_version:
                        local = str(data.get("version", "") or local)
            except (OSError, ValueError):
                pass
    return str(local or "0.0.0"), current_id, digest


def _resolve_release_manifest(
    path: Path,
    opts: UpdateOptions,
    channel: str,
    current: str,
) -> Optional[dict[str, Any]]:
    """If *path* is a JSON release feed, select an asset for this platform."""

    try:
        data = json.loads(path.read_text(encoding="utf-8"))
    except (OSError, ValueError, UnicodeDecodeError):
        return None
    if not isinstance(data, Mapping):
        return None
    releases = data.get("releases") or data.get("versions")
    if not isinstance(releases, Sequence) or isinstance(releases, (str, bytes)) or not releases:
        return None
    usable: list[Mapping[str, Any]] = []
    for item in releases:
        if not isinstance(item, Mapping):
            continue
        raw = item.get("version") or item.get("tag") or item.get("name")
        if not raw:
            continue
        try:
            ver = Version.parse(str(raw).lstrip("vV"))
        except ValueError:
            continue
        if not channel_allows_version(channel, ver):
            continue
        if not opts.allow_downgrade and not opts.force:
            try:
                if ver < Version.coerce(current):
                    continue
            except ValueError:
                pass
        usable.append(item)
    if not usable:
        return None
    if opts.version:
        wanted = str(Version.parse(opts.version))
        matches = [item for item in usable if str(Version.parse(str(item.get("version") or item.get("tag") or item.get("name")).lstrip("vV"))) == wanted]
        if matches:
            usable = matches
    selected = max(
        usable,
        key=lambda item: Version.parse(str(item.get("version") or item.get("tag") or item.get("name")).lstrip("vV")),
    )
    return dict(selected)


def _asset_for_platform(release: Mapping[str, Any]) -> Optional[dict[str, Any]]:
    assets = release.get("assets") or release.get("artifacts") or []
    os_name, arch = detect_platform()
    if isinstance(assets, Mapping):
        entries = []
        for key, value in assets.items():
            if isinstance(value, Mapping):
                merged = dict(value)
                merged.setdefault("name", key)
                entries.append(merged)
            elif isinstance(value, str):
                entries.append({"name": key, "url": value})
        assets = entries
    if not isinstance(assets, Sequence) or isinstance(assets, (str, bytes)):
        return None
    for item in assets:
        if not isinstance(item, Mapping):
            continue
        name = str(item.get("name") or item.get("filename") or "")
        item_os = str(item.get("os") or item.get("platform") or "").lower()
        item_arch = str(item.get("arch") or item.get("architecture") or "").lower()
        arch_alias = {"arm64": "aarch64", "amd64": "x86_64"}.get(item_arch, item_arch)
        name_lower = name.lower()
        os_match = (not item_os or item_os == os_name or (os_name == "darwin" and item_os in {"macos", "darwin"})) and (
            "linux" in name_lower or "darwin" in name_lower or "macos" in name_lower or item_os
        )
        if not os_match:
            continue
        arch_match = (not item_arch or arch_alias == arch) and (
            arch in name_lower or arch_alias in name_lower or item_arch
        )
        if arch_match:
            return dict(item)
    return None


def update_toolchain(options: Optional[UpdateOptions] = None) -> UpdateResult:
    """Execute the update/chack/rollback/info flow and return a result."""

    opts = options or UpdateOptions()
    env = _env(opts)
    try:
        channel = _resolve_channel(opts, env, RollbackManager(opts.root, env=env, state_path=opts.state_path))
    except ValueError as exc:
        raise LifecycleError(str(exc), code="E_USAGE", exit_code=EXIT_USAGE) from exc
    # Resolve the state path override consistently.
    manager = RollbackManager(opts.root, env=env, state_path=opts.state_path)
    if opts.rollback:
        _emit_progress(opts, "rollback", "reactivating previous install", total=3)
        info = manager.rollback(to=opts.to_id)
        _emit_progress(
            opts,
            "done",
            f"rolled back to {info.get('rollback_id')}",
            completed=3,
            total=3,
            level="success",
        )
        return UpdateResult(
            action="rolled_back",
            status=Status.OK,
            current=info.get("rollback_version", ""),
            available=info.get("rollback_version", ""),
            channel=channel,
            id=info.get("rollback_id", ""),
            rollback_id=info.get("rollback_id", ""),
            previous_id=info.get("previous_id", ""),
            previous_current=info.get("previous_current", ""),
            target=info.get("target", ""),
            message=f"rolled back to {info.get('rollback_id')}",
            restart_hint="Restart running qwan serve/studio processes to use the rolled-back toolchain.",
        )

    current, current_id, current_digest = _current_state_metrics(manager, opts, env)
    _emit_progress(
        opts,
        "resolve",
        f"checking channel {channel} (current {current})",
        total=5,
    )
    source_raw = _resolve_source(opts, env)
    local_source = _local_path(source_raw)
    # Release-feed JSON support (local file only; local asset resolution).
    prepared: Optional[_Prepared] = None
    try:
        if local_source is not None and local_source.is_file() and local_source.suffix.lower() == ".json":
            release = _resolve_release_manifest(local_source, opts, channel, current)
            if release is not None:
                version = str(release.get("version") or release.get("tag") or release.get("name") or "").lstrip("vV")
                asset = _asset_for_platform(release)
                if asset is None:
                    raise LifecycleError(
                        f"release {version} has no asset for {detect_platform()[0]}/{detect_platform()[1]}",
                        code="E_ASSET_NOT_FOUND",
                        exit_code=EXIT_NOT_FOUND,
                    )
                url = str(asset.get("url") or asset.get("path") or "")
                if not url:
                    raise LifecycleError("selected asset has no URL", code="E_MANIFEST_INVALID", exit_code=EXIT_INTEGRITY)
                if not _is_url(url):
                    candidate = Path(url).expanduser()
                    if not candidate.is_absolute():
                        candidate = (local_source.parent / candidate).resolve()
                    url = str(candidate)
                if asset.get("sha256") and not opts.expected_sha256:
                    opts.expected_sha256 = str(asset["sha256"])
                notes = asset.get("changelog") or asset.get("notes")
                if isinstance(notes, str) and not opts.changelog:
                    opts.changelog = bool(notes.strip())
                source_raw = url
                if opts.version is None and version:
                    opts.version = version
                metadata_notes = release.get("changelog") or release.get("notes") or notes
                _emit_progress(opts, "download", "preparing and verifying artifact", completed=1, total=5)
                prepared = _prepare_source(source_raw, opts, env)
                if isinstance(metadata_notes, str) and not prepared.artifact.changelog:
                    prepared.artifact.changelog = metadata_notes
        if prepared is None:
            _emit_progress(opts, "download", "preparing and verifying artifact", completed=1, total=5)
            prepared = _prepare_source(source_raw, opts, env)
        artifact = prepared.artifact
        _emit_progress(
            opts,
            "verify",
            "artifact verified",
            completed=2,
            total=5,
            detail=f"digest={artifact.digest[:16]} signatures={bool(artifact.signatures_verified)}",
        )
        artifact_digest = artifact.digest
        version_missing = not artifact.version
        available = artifact.version or current
        if version_missing:
            same_digest = bool(current_digest) and artifact_digest == current_digest
            decision = VersionDecision(
                current=current,
                available=available,
                channel=channel,
                update_available=(not same_digest) or opts.force,
                downgrade=False,
                equal=same_digest,
                allowed=True,
                reason="content digest matches current install" if same_digest else "content digest differs from current install",
            )
        else:
            decision = check_for_update(
                current,
                available,
                channel=channel,
                allow_downgrade=opts.allow_downgrade,
                force=opts.force,
            )
        install_id = _artifact_id(artifact, opts.version)
        target = str(manager.version_dir(install_id))
        if opts.info or opts.check or opts.dry_run or opts.changelog:
            action = "none"
            if opts.changelog:
                action = "changelog"
            elif decision.update_available and decision.allowed:
                action = "install"
            # Validate that installing is possible when actively checking.
            plan = UpdatePlan(
                action=action,
                current=current,
                available=available,
                channel=channel,
                update_available=decision.update_available,
                downgrade=decision.downgrade,
                allowed=decision.allowed,
                dry_run=bool(opts.dry_run),
                id=install_id if decision.update_available else "",
                artifact=artifact,
                target=target if decision.update_available else "",
                previous_id=current_id,
                restart_hint="No changes made. Re-run without --check/--dry-run to install.",
                reason=decision.reason,
                warnings=[decision.reason] if not decision.allowed else [],
            )
            if opts.info or opts.check or opts.dry_run:
                result = UpdateResult(
                    action=action if not opts.check and not opts.info else action,
                    status=Status.OK,
                    current=current,
                    available=available,
                    channel=channel,
                    update_available=decision.update_available,
                    downgrade=decision.downgrade,
                    id=install_id,
                    previous_id=current_id,
                    previous_current=current_id,
                    target=target,
                    dry_run=bool(opts.dry_run),
                    checksum_verified=bool(artifact.checksums_verified and artifact.checksum_source),
                    signatures_verified=bool(artifact.signatures_verified),
                    changelog=artifact.changelog if opts.changelog or opts.info else "",
                    message=decision.reason,
                    info={
                        "plan": plan.to_dict(),
                        "artifact": artifact.to_dict(),
                        "decision": decision.to_dict(),
                        "current_id": current_id,
                        "versions": manager.list_versions(),
                        "current_path": str(manager.current_link),
                    },
                    warnings=list(plan.warnings),
                    restart_hint=plan.restart_hint,
                )
                return result

        if not decision.allowed:
            result = UpdateResult(
                action="none",
                status=Status.FAIL,
                current=current,
                available=available,
                channel=channel,
                update_available=decision.update_available,
                downgrade=decision.downgrade,
                id=install_id,
                previous_id=current_id,
                checksum_verified=bool(artifact.checksums_verified and artifact.checksum_source),
                signatures_verified=bool(artifact.signatures_verified),
                error=decision.reason,
                message=decision.reason,
                changelog=artifact.changelog,
                info={"artifact": artifact.to_dict(), "decision": decision.to_dict()},
            )
            return result

        if not decision.update_available:
            return UpdateResult(
                action="none",
                status=Status.OK,
                current=current,
                available=available,
                channel=channel,
                update_available=False,
                downgrade=decision.downgrade,
                id=install_id,
                previous_id=current_id,
                previous_current=current_id,
                checksum_verified=bool(artifact.checksums_verified and artifact.checksum_source),
                signatures_verified=bool(artifact.signatures_verified),
                message=decision.reason or "already up to date",
                changelog=artifact.changelog,
                info={"artifact": artifact.to_dict(), "decision": decision.to_dict()},
            )

        # Stage, verify staged copy, and atomically activate.
        _emit_progress(opts, "stage", "staging verified payload", completed=3, total=5)
        manager.ensure()
        stage = manager.staging_path(install_id)
        try:
            _copy_tree_checked(prepared.root, stage)
            staged_files, staged_digest = _collect_files(stage)
            if artifact.version and staged_files != [
                {"path": item["path"], "bytes": item["bytes"], "sha256": item["sha256"], "mode": item.get("mode", 0o644)}
                for item in artifact.files
            ]:
                # Compare path/hash/bytes only; modes are preserved but not part
                # of the authoritative file hash list beyond the copy check.
                staged_summary = [(item["path"], item["bytes"], item["sha256"]) for item in staged_files]
                expected_summary = [(item["path"], item["bytes"], item["sha256"]) for item in artifact.files]
                if staged_summary != expected_summary:
                    raise LifecycleError(
                        "staged copy does not match verified artifact",
                        code="E_STAGE_MISMATCH",
                        exit_code=EXIT_INTEGRITY,
                    )
            elif not artifact.version:
                staged_summary = [(item["path"], item["bytes"], item["sha256"]) for item in staged_files]
                expected_summary = [(item["path"], item["bytes"], item["sha256"]) for item in artifact.files]
                if staged_summary != expected_summary:
                    raise LifecycleError(
                        "staged copy does not match verified artifact",
                        code="E_STAGE_MISMATCH",
                        exit_code=EXIT_INTEGRITY,
                    )
            # Prepare runnable permissions for bundled executables.
            for candidate_rel in ("qwan", "bin/qwan", "qwan-compile", "qwan-run", "bin/qwan-compile", "bin/qwan-run"):
                candidate = stage / candidate_rel
                if candidate.is_file():
                    try:
                        os.chmod(candidate, os.stat(candidate).st_mode | 0o111)
                    except OSError:
                        pass
            _emit_progress(opts, "activate", "activating staged toolchain", completed=4, total=5)
            promoted = manager.promote(
                install_id,
                available,
                stage,
                source=artifact.source,
                digest=artifact.digest,
                files=artifact.files,
                id=install_id,
                force=True,
            )
        finally:
            if stage.exists():
                shutil.rmtree(stage, ignore_errors=True)

        # Record channel in state history for subsequent channel selection.
        state = manager.load_state()
        if state.history:
            state.history[-1]["channel"] = channel
            manager.save_state(state)
        _emit_progress(
            opts,
            "done",
            f"installed {install_id} ({available})",
            completed=5,
            total=5,
            level="success",
        )
        return UpdateResult(
            action="installed",
            status=Status.OK,
            current=available,
            available=available,
            channel=channel,
            update_available=False,
            downgrade=decision.downgrade,
            id=install_id,
            previous_id=promoted.get("previous_id", current_id),
            previous_current=promoted.get("previous_current", current_id),
            target=promoted.get("target", target),
            checksum_verified=bool(artifact.checksums_verified and artifact.checksum_source),
            signatures_verified=bool(artifact.signatures_verified),
            message=f"installed {install_id} ({available})",
            changelog=artifact.changelog,
            restart_hint="Restart running qwan serve/studio processes to pick up the updated toolchain.",
            info={"artifact": artifact.to_dict(), "promoted": promoted, "decision": decision.to_dict()},
        )
    except LifecycleError:
        raise
    except OSError as exc:
        raise LifecycleError(
            f"update failed: {type(exc).__name__}: {exc}",
            code="E_UPDATE_IO",
            exit_code=EXIT_PERMISSION,
        ) from exc
    finally:
        if prepared is not None and prepared.cleanup_dir is not None:
            shutil.rmtree(prepared.cleanup_dir, ignore_errors=True)


def build_update_plan(options: Optional[UpdateOptions] = None) -> UpdatePlan:
    """Return a plan without writing to the toolchain tree."""

    opts = options or UpdateOptions()
    opts.dry_run = True
    result = update_toolchain(opts)
    plan_data = result.info.get("plan") if isinstance(result.info, Mapping) else None
    if isinstance(plan_data, Mapping):
        return UpdatePlan(
            action=str(plan_data.get("action", result.action)),
            current=str(plan_data.get("current", result.current)),
            available=str(plan_data.get("available", result.available)),
            channel=str(plan_data.get("channel", result.channel)),
            update_available=bool(plan_data.get("update_available", result.update_available)),
            downgrade=bool(plan_data.get("downgrade", result.downgrade)),
            allowed=bool(plan_data.get("allowed", result.status is not Status.FAIL)),
            dry_run=True,
            id=str(plan_data.get("id", "")),
            target=str(plan_data.get("target", "")),
            previous_id=str(plan_data.get("previous_id", "")),
            restart_hint=str(plan_data.get("restart_hint", "")),
            reason=str(plan_data.get("reason", "")),
            warnings=list(plan_data.get("warnings", [])),
        )
    return UpdatePlan(
        action=result.action,
        current=result.current,
        available=result.available,
        channel=result.channel,
        update_available=result.update_available,
        downgrade=result.downgrade,
        allowed=result.status is not Status.FAIL,
        dry_run=True,
        id=result.id,
        target=result.target,
        previous_id=result.previous_id,
        restart_hint=result.restart_hint,
        reason=result.message,
    )


__all__ = [
    "UpdateOptions",
    "build_update_plan",
    "list_verification_hooks",
    "register_verification_hook",
    "unregister_verification_hook",
    "update_toolchain",
]

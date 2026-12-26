"""Tolerant installer manifest, checksum-list, and artifact helpers."""

from __future__ import annotations

import hashlib
import json
import os
from pathlib import Path
import re
import tarfile
import tempfile
from typing import Any, Iterable, Mapping, Optional, Sequence

from .models import InstallManifest, ManifestFile
from .paths import manifest_candidates, norm


_HEX_RE = re.compile(r"^[0-9a-fA-F]{64}$")
_BSD_RE = re.compile(r"^SHA256\s*\((.+)\)\s*=\s*([0-9a-fA-F]{64})\s*$")


def sha256_bytes(data: bytes) -> str:
    return hashlib.sha256(data).hexdigest()


def sha256_file(path: str | os.PathLike[str], *, chunk_size: int = 1024 * 1024) -> str:
    digest = hashlib.sha256()
    with open(path, "rb") as handle:
        while True:
            chunk = handle.read(chunk_size)
            if not chunk:
                break
            digest.update(chunk)
    return digest.hexdigest()


def _resolve_path(value: str, prefix: str = "") -> str:
    text = str(value or "").strip()
    if not text:
        return ""
    expanded = os.path.expanduser(os.path.expandvars(text))
    if not os.path.isabs(expanded) and prefix:
        expanded = os.path.join(prefix, expanded)
    return norm(expanded)


def _kind(value: Any, default: str = "file") -> str:
    text = str(value or "").strip().lower()
    if text in {"file", "regular"}:
        return "file"
    if text in {"symlink", "link"}:
        return "symlink"
    if text in {"tree", "directory", "dir"}:
        return "tree"
    return default


def _category(value: Any, path: str, default: str = "other") -> str:
    text = str(value or "").strip().lower()
    if text:
        return text
    lowered = norm(path).lower().replace("\\", "/")
    if "/bin/" in lowered or lowered.endswith("/qwan") or "/qwan-" in os.path.basename(lowered):
        return "bin"
    if "complet" in lowered:
        return "completion"
    if "studio" in lowered:
        return "studio"
    if "config" in lowered:
        return "config"
    if "state" in lowered:
        return "state"
    if "cache" in lowered:
        return "cache"
    return default


def _infer_prefix(path: str) -> str:
    parent = os.path.dirname(norm(path))
    if os.path.basename(parent) in {"qwan", "qwan-cli"}:
        grand = os.path.dirname(parent)
        if os.path.basename(grand) in {"share", "lib", "lib64"}:
            return os.path.dirname(grand)
        return os.path.dirname(parent)
    if os.path.basename(parent) in {"share", "lib", "lib64"}:
        return os.path.dirname(parent)
    return ""


def parse_tab_manifest(path: str | os.PathLike[str]) -> InstallManifest:
    """Parse the shell installer's tab-separated manifest (v1)."""

    manifest = InstallManifest(path=norm(path), format="tab")
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        for raw_line in handle:
            line = raw_line.rstrip("\r\n")
            if not line or line.startswith("#"):
                continue
            parts = line.split("\t", 1)
            key = parts[0].strip()
            value = parts[1].rstrip("\r\n") if len(parts) == 2 else ""
            if not key:
                continue
            if key == "version":
                manifest.version = value
            elif key == "installer_version":
                manifest.installer_version = value
            elif key == "os":
                manifest.os_name = value
            elif key == "arch":
                manifest.arch = value
            elif key == "bin_dir":
                manifest.bin_dir = norm(value) if value else ""
            elif key == "data_dir":
                manifest.data_dir = norm(value) if value else ""
            elif key == "config_dir":
                manifest.config_dir = norm(value) if value else ""
            elif key == "state_dir":
                manifest.state_dir = norm(value) if value else ""
            elif key == "cache_dir":
                manifest.cache_dir = norm(value) if value else ""
            elif key == "created_config_dir":
                manifest.created_config_dir = value.strip() in {"1", "true", "yes"}
            elif key == "file":
                if value:
                    target = norm(value)
                    manifest.files.append(
                        ManifestFile(target, "file", _category("", target, "bin" if target.startswith((manifest.bin_dir or "\0")) else "other"))
                    )
            elif key == "tree":
                if value:
                    manifest.trees.append(norm(value))
            elif key == "rc":
                if value:
                    manifest.rc_files.append(norm(value))
            elif key == "rc_created":
                if value:
                    manifest.rc_created.append(norm(value))
            elif key == "config_file":
                if value:
                    manifest.config_files.append(norm(value))
            elif key == "data_dir_entry":
                if value:
                    manifest.data_dirs.append(norm(value))
            else:
                manifest.raw.setdefault(key, []).append(value)
    if not manifest.files and not manifest.trees:
        manifest.warnings.append("manifest contains no file or tree entries")
    return manifest


def _iter_entries(raw: Any) -> list[Any]:
    if isinstance(raw, list):
        return list(raw)
    if isinstance(raw, dict):
        result: list[Any] = []
        for key, value in raw.items():
            if isinstance(value, Mapping):
                merged = dict(value)
                merged.setdefault("path", key)
                result.append(merged)
            else:
                result.append({"path": key})
        return result
    return []


def parse_json_manifest(path: str | os.PathLike[str]) -> InstallManifest:
    """Parse JSON installer manifests from both CLI and shell ecosystems."""

    with open(path, "r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, Mapping):
        raise ValueError("manifest root must be a JSON object")
    manifest = InstallManifest(path=norm(path), format="json", raw=dict(data))
    manifest.version = str(data.get("version") or data.get("installed_version") or "")
    manifest.installer_version = str(data.get("installer_version") or "")
    manifest.os_name = str(data.get("os") or data.get("platform") or "")
    manifest.arch = str(data.get("arch") or data.get("architecture") or "")
    prefix_raw = data.get("prefix") or data.get("install_prefix") or ""
    prefix = _resolve_path(str(prefix_raw)) if prefix_raw else _infer_prefix(str(path))
    if not prefix and data.get("bin_dir"):
        bin_value = _resolve_path(str(data["bin_dir"]))
        if os.path.basename(bin_value) == "bin":
            prefix = os.path.dirname(bin_value)
    manifest.bin_dir = _resolve_path(str(data.get("bin_dir") or (os.path.join(prefix, "bin") if prefix else "")), prefix)
    if not manifest.bin_dir and prefix:
        manifest.bin_dir = norm(os.path.join(prefix, "bin"))
    manifest.data_dir = _resolve_path(
        str(data.get("data_dir") or (os.path.join(prefix, "share", "qwan") if prefix else "")),
        prefix,
    )
    manifest.config_dir = _resolve_path(str(data.get("config_dir") or ""), prefix)
    manifest.state_dir = _resolve_path(str(data.get("state_dir") or ""), prefix)
    manifest.cache_dir = _resolve_path(str(data.get("cache_dir") or ""), prefix)
    manifest.created_config_dir = bool(data.get("created_config_dir"))

    for item in _iter_entries(data.get("files")):
        if isinstance(item, str):
            target = _resolve_path(item, prefix)
            manifest.files.append(ManifestFile(target, "file", _category("", target, "file")))
        elif isinstance(item, Mapping):
            target = _resolve_path(str(item.get("path") or item.get("target") or item.get("destination") or ""), prefix)
            if not target:
                continue
            kind = _kind(item.get("kind"), "file")
            category = _category(item.get("category"), target, "file")
            manifest.files.append(ManifestFile(target, kind, category))
    for key, default_kind, default_category in (
        ("directories", "tree", "data"),
        ("trees", "tree", "data"),
        ("components", "tree", "data"),
        ("binaries", "file", "bin"),
        ("completions", "file", "completion"),
        ("studio_assets", "tree", "studio"),
    ):
        for item in _iter_entries(data.get(key)):
            if isinstance(item, str):
                target = _resolve_path(item, prefix)
                kind = default_kind
                category = default_category
            elif isinstance(item, Mapping):
                target = _resolve_path(str(item.get("path") or item.get("target") or item.get("destination") or ""), prefix)
                kind = _kind(item.get("kind"), default_kind)
                category = _category(item.get("category"), target, default_category)
            else:
                continue
            if not target:
                continue
            if kind == "tree":
                if target not in manifest.trees:
                    manifest.trees.append(target)
            else:
                manifest.files.append(ManifestFile(target, kind, category))

    for item in _iter_entries(data.get("shell_rc_blocks") or data.get("shell_blocks")):
        if isinstance(item, str):
            rc_path = _resolve_path(item, prefix)
            manifest.rc_files.append(rc_path)
            manifest.shell_blocks.append({"path": rc_path, "start": "# >>> qwan initialize >>>", "end": "# <<< qwan initialize <<<"})
        elif isinstance(item, Mapping):
            rc_path = _resolve_path(str(item.get("path") or item.get("file") or ""), prefix)
            if rc_path:
                manifest.rc_files.append(rc_path)
                manifest.shell_blocks.append(
                    {
                        "path": rc_path,
                        "start": str(item.get("start") or item.get("start_marker") or "# >>> qwan initialize >>>"),
                        "end": str(item.get("end") or item.get("end_marker") or "# <<< qwan initialize <<<"),
                    }
                )
    for key in ("rc_files", "shell_rc"):
        for item in _iter_entries(data.get(key)):
            path_value = item if isinstance(item, str) else item.get("path") if isinstance(item, Mapping) else None
            if path_value:
                resolved = _resolve_path(str(path_value), prefix)
                if resolved not in manifest.rc_files:
                    manifest.rc_files.append(resolved)
    for key in ("config_files",):
        raw = data.get(key)
        if isinstance(raw, (list, tuple)):
            for item in raw:
                value = item if isinstance(item, str) else item.get("path") if isinstance(item, Mapping) else None
                if value:
                    manifest.config_files.append(_resolve_path(str(value), prefix))
    for key in ("data_dirs", "managed_dirs", "dedicated_dirs"):
        for item in _iter_entries(data.get(key)):
            value = item if isinstance(item, str) else item.get("path") if isinstance(item, Mapping) else None
            if value:
                manifest.data_dirs.append(_resolve_path(str(value), prefix))
    if not manifest.files and not manifest.trees:
        manifest.warnings.append("manifest contains no file or tree entries")
    return manifest


def parse_manifest_file(path: str | os.PathLike[str]) -> InstallManifest:
    target = Path(path).expanduser()
    if not target.is_file():
        raise FileNotFoundError(str(target))
    try:
        with open(target, "r", encoding="utf-8") as handle:
            head = handle.read(4096).lstrip()
    except OSError:
        raise
    if head.startswith("{"):
        return parse_json_manifest(target)
    return parse_tab_manifest(target)


def discover_manifests(
    env: Optional[Mapping[str, str]] = None,
    *,
    extra: Optional[Sequence[str | os.PathLike[str]]] = None,
) -> tuple[list[InstallManifest], list[str]]:
    """Discover and parse all installer manifests; tolerate corrupt files."""

    manifests: list[InstallManifest] = []
    warnings: list[str] = []
    seen: set[str] = set()
    for candidate in manifest_candidates(env, extra):
        key = norm(candidate)
        if key in seen or not os.path.isfile(key):
            continue
        seen.add(key)
        try:
            manifests.append(parse_manifest_file(key))
        except Exception as exc:
            warnings.append(f"could not parse install manifest {key}: {type(exc).__name__}: {exc}")
    return manifests, warnings


def parse_sha256sums(text: str) -> dict[str, str]:
    """Parse GNU/BSD SHA256SUMS text into ``{relative_path: digest}``."""

    result: dict[str, str] = {}
    for raw_line in text.splitlines():
        line = raw_line.strip()
        if not line or line.startswith("#"):
            continue
        bsd = _BSD_RE.match(line)
        if bsd:
            name = bsd.group(1).strip()
            digest = bsd.group(2).lower()
            result[name.replace("\\", "/")] = digest
            continue
        parts = line.split(None, 1)
        if len(parts) == 2 and _HEX_RE.match(parts[0]):
            digest = parts[0].lower()
            name = parts[1].strip()
            if name.startswith("*"):
                name = name[1:]
            result[name.replace("\\", "/")] = digest
        elif len(parts) == 1 and _HEX_RE.match(parts[0]):
            result["*"] = parts[0].lower()
    return result


def load_sha256sums(path: str | os.PathLike[str]) -> dict[str, str]:
    with open(path, "r", encoding="utf-8", errors="replace") as handle:
        return parse_sha256sums(handle.read())


def verify_file_digest(
    path: str | os.PathLike[str],
    expected: str,
    *,
    algorithm: str = "sha256",
) -> tuple[bool, str, str]:
    """Return ``(ok, actual, expected_lower)`` using a stdlib hash."""

    expected_lower = str(expected or "").strip().lower()
    if algorithm.lower() != "sha256":
        return False, "", expected_lower
    try:
        actual = sha256_file(path)
    except OSError:
        return False, "", expected_lower
    return actual == expected_lower, actual, expected_lower


def safe_tar_members(
    archive_path: str | os.PathLike[str],
    *,
    max_members: int = 20000,
    max_total_bytes: int = 4 * 1024 * 1024 * 1024,
) -> tuple[list[tarfile.TarInfo], list[str]]:
    """Inspect a tar archive and reject unsafe members.

    Rejects absolute paths, parent traversal, symlinks, hardlinks, devices,
    and oversized payloads.  Returns member list plus warnings/errors.
    """

    errors: list[str] = []
    members: list[tarfile.TarInfo] = []
    total = 0
    try:
        with tarfile.open(archive_path, mode="r:*") as archive:
            members = archive.getmembers()
    except (tarfile.TarError, OSError) as exc:
        return [], [f"invalid archive: {type(exc).__name__}: {exc}"]
    if len(members) > max_members:
        return [], [f"archive has too many entries ({len(members)} > {max_members})"]
    for member in members:
        name = member.name.replace("\\", "/")
        if not name or name.startswith("/") or re.match(r"^[A-Za-z]:", name):
            errors.append(f"unsafe absolute archive path: {member.name!r}")
            continue
        parts = [part for part in name.split("/") if part not in ("", ".")]
        if any(part == ".." for part in parts):
            errors.append(f"unsafe parent traversal in archive path: {member.name!r}")
            continue
        if member.issym() or member.islnk():
            errors.append(f"archive links are not allowed: {member.name!r}")
            continue
        if member.isdev() or member.isfifo():
            errors.append(f"archive device/fifo entries are not allowed: {member.name!r}")
            continue
        if not (member.isfile() or member.isdir()):
            errors.append(f"unsupported archive entry type: {member.name!r}")
            continue
        total += max(0, int(member.size or 0))
        if total > max_total_bytes:
            errors.append("archive exceeds maximum extracted size")
            break
    return members, errors


def extract_safe_tar(
    archive_path: str | os.PathLike[str],
    destination: str | os.PathLike[str],
    *,
    members: Optional[Sequence[tarfile.TarInfo]] = None,
) -> Path:
    """Extract a previously validated tar archive into *destination*."""

    dest = Path(destination).expanduser().resolve()
    dest.mkdir(parents=True, exist_ok=True)
    if members is None:
        members, errors = safe_tar_members(archive_path)
        if errors:
            raise ValueError("; ".join(errors))
    with tarfile.open(archive_path, mode="r:*") as archive:
        for member in members:
            target = (dest / member.name).resolve()
            if not (str(target) == str(dest) or str(target).startswith(str(dest) + os.sep)):
                raise ValueError(f"archive member escapes destination: {member.name!r}")
            if member.isdir():
                target.mkdir(parents=True, exist_ok=True)
                continue
            target.parent.mkdir(parents=True, exist_ok=True)
            source = archive.extractfile(member)
            if source is None:
                raise ValueError(f"archive member has no payload: {member.name!r}")
            with source, open(target, "wb") as handle:
                while True:
                    chunk = source.read(1024 * 1024)
                    if not chunk:
                        break
                    handle.write(chunk)
            mode = int(member.mode or 0o644) & 0o777
            try:
                os.chmod(target, mode)
            except OSError:
                pass
    return dest


def find_artifact_root(root: str | os.PathLike[str]) -> Path:
    """Locate the root containing ``qwan`` or ``bin/qwan`` inside *root*."""

    base = Path(root)
    if (base / "qwan").is_file() or (base / "bin" / "qwan").is_file():
        return base
    try:
        children = [child for child in base.iterdir() if child.is_dir() and not child.is_symlink()]
    except OSError:
        return base
    if len(children) == 1:
        only = children[0]
        if (only / "qwan").is_file() or (only / "bin" / "qwan").is_file():
            return only
    return base


def temporary_directory(prefix: str = "qwan-lifecycle-") -> Path:
    return Path(tempfile.mkdtemp(prefix=prefix))

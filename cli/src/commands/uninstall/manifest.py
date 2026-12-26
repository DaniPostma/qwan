"""Install manifest discovery and tolerant parsing for QWAN.

Canonical manifest (written by the QWAN install script)::

    {
      "schema": "qwan.install-manifest/1",
      "product": "qwan",
      "version": "2.0.0",
      "installed_at": "2026-12-26T00:00:00Z",
      "prefix": "/home/user/.local",
      "files": [
        {"path": "bin/qwan", "kind": "file", "category": "bin"},
        {"path": "bin/qwan-compile", "kind": "file", "category": "bin"}
      ],
      "directories": [
        {"path": "share/qwan"},
        {"path": "lib/qwan"}
      ],
      "shell_rc_blocks": [
        {"path": "~/.bashrc", "start": "# >>> qwan >>>", "end": "# <<< qwan <<<"}
      ],
      "config_files": ["~/.config/qwan/config.toml"],
      "config_dir": "~/.config/qwan",
      "state_dir": "~/.local/state/qwan",
      "cache_dir": "~/.cache/qwan",
      "data_dir": "~/.local/share/qwan"
    }

Relative paths are resolved against ``prefix``. The parser also accepts plain
string entries, dictionaries keyed by path, ``target``/``destination`` keys, and
the aliases documented in ``_first``/``_extract_entries`` so uninstallers keep
working across installer revisions.
"""

from __future__ import annotations

import json
import os
from dataclasses import dataclass, field
from typing import Any, Iterable

from .models import ManifestInfo
from .safety import norm

MANIFEST_NAMES = (
    "install-manifest.json",
    "manifest.json",
    "installed-files.json",
    "install.json",
)

VALID_KINDS = {"file", "symlink", "directory", "dir"}
VALID_CATEGORIES = {
    "bin",
    "lib",
    "include",
    "share",
    "package",
    "completion",
    "config",
    "state",
    "cache",
    "data",
    "shell",
    "manifest",
    "other",
}


@dataclass
class ManifestEntry:
    path: str
    kind: str = "file"
    category: str = "other"
    recursive: bool = False
    extra: dict[str, Any] = field(default_factory=dict)


@dataclass
class ShellBlockEntry:
    path: str
    start_marker: str = "# >>> qwan >>>"
    end_marker: str = "# <<< qwan <<<"


@dataclass
class DedicatedDirEntry:
    category: str
    path: str


@dataclass
class ParsedManifest:
    info: ManifestInfo
    prefix: str
    files: list[ManifestEntry] = field(default_factory=list)
    directories: list[ManifestEntry] = field(default_factory=list)
    shell_blocks: list[ShellBlockEntry] = field(default_factory=list)
    dedicated_dirs: list[DedicatedDirEntry] = field(default_factory=list)


def _read_json(path: str) -> tuple[Any | None, str | None]:
    try:
        with open(path, "r", encoding="utf-8") as handle:
            return json.load(handle), None
    except FileNotFoundError:
        return None, "manifest not found"
    except json.JSONDecodeError as exc:
        return None, f"invalid JSON: {exc}"
    except OSError as exc:
        return None, f"{type(exc).__name__}: {exc}"


def _infer_prefix_from_manifest_path(path: str) -> str:
    p = norm(path)
    parent = os.path.dirname(p)
    base = os.path.basename(parent)
    if base in {"qwan", "qwan-cli"}:
        grand = os.path.dirname(parent)
        leaf = os.path.basename(grand)
        if leaf in {"share", "lib", "lib64", "data"}:
            return os.path.dirname(grand)
    return ""


def _first(mapping: dict[str, Any], keys: Iterable[str]) -> Any:
    for key in keys:
        if key in mapping and mapping[key] is not None:
            return mapping[key]
    return None


def _normalise_category(value: Any, default: str) -> str:
    if isinstance(value, str) and value.strip().lower() in VALID_CATEGORIES:
        return value.strip().lower()
    return default


def _normalise_kind(value: Any, default: str = "file") -> str:
    if isinstance(value, str):
        low = value.strip().lower()
        if low in {"file", "regular"}:
            return "file"
        if low in {"symlink", "link"}:
            return "symlink"
        if low in {"dir", "directory", "tree"}:
            return "directory"
    return default


def _resolve_entry_path(value: str, prefix: str) -> str:
    expanded = os.path.expanduser(os.path.expandvars(value))
    if not os.path.isabs(expanded):
        expanded = os.path.join(prefix, expanded)
    return norm(expanded)


def _iter_mapping_or_list(raw: Any) -> Iterable[Any]:
    """Yield entries from a list or from a ``{path: metadata}`` mapping."""

    if isinstance(raw, list):
        for item in raw:
            yield item
    elif isinstance(raw, dict):
        for key, value in raw.items():
            if isinstance(value, dict):
                merged = dict(value)
                merged.setdefault("path", key)
                yield merged
            else:
                yield {"path": key}


def _extract_entries(
    raw: Any,
    prefix: str,
    *,
    default_kind: str,
    default_category: str,
    force_category: str | None = None,
    force_recursive: bool | None = None,
) -> list[ManifestEntry]:
    entries: list[ManifestEntry] = []
    for item in _iter_mapping_or_list(raw):
        if item is None:
            continue
        if isinstance(item, str):
            if not item.strip():
                continue
            entries.append(
                ManifestEntry(
                    path=_resolve_entry_path(item, prefix),
                    kind=default_kind,
                    category=force_category or default_category,
                    recursive=(default_kind == "directory") if force_recursive is None else force_recursive,
                )
            )
            continue
        if not isinstance(item, dict):
            continue
        if item.get("preserve") is True or item.get("keep") is True:
            continue
        raw_path = _first(item, ("path", "file", "target", "destination", "name", "location"))
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        path = _resolve_entry_path(raw_path, prefix)
        kind = _normalise_kind(_first(item, ("kind", "type", "entry_type")), default_kind)
        category = force_category or _normalise_category(
            _first(item, ("category", "role", "group", "section")), default_category
        )
        if item.get("config") is True:
            category = "config"
        recursive_value = _first(item, ("recursive", "tree", "children"))
        if force_recursive is not None:
            recursive = force_recursive
        elif isinstance(recursive_value, bool):
            recursive = recursive_value
        elif kind in {"directory", "dir"} or item.get("dir") is True:
            recursive = True
        else:
            recursive = False
        if kind == "dir":
            kind = "directory"
        if kind == "directory":
            recursive = True
        extra = {
            key: item[key]
            for key in ("sha256", "size", "mode", "version", "component")
            if key in item
        }
        entries.append(
            ManifestEntry(
                path=path,
                kind=kind,
                category=category,
                recursive=recursive,
                extra=extra,
            )
        )
    return entries


def _extract_shell_blocks(raw: Any, prefix: str) -> list[ShellBlockEntry]:
    blocks: list[ShellBlockEntry] = []
    for item in _iter_mapping_or_list(raw):
        if isinstance(item, str):
            if not item.strip():
                continue
            blocks.append(ShellBlockEntry(path=_resolve_entry_path(item, prefix)))
            continue
        if not isinstance(item, dict):
            continue
        raw_path = _first(item, ("path", "file", "rc_file", "profile", "target"))
        if not isinstance(raw_path, str) or not raw_path.strip():
            continue
        start = _first(item, ("start", "start_marker", "begin", "begin_marker")) or "# >>> qwan >>>"
        end = _first(item, ("end", "end_marker", "finish")) or "# <<< qwan <<<"
        if isinstance(start, str) and isinstance(end, str):
            blocks.append(
                ShellBlockEntry(
                    path=_resolve_entry_path(raw_path, prefix),
                    start_marker=start,
                    end_marker=end,
                )
            )
    return blocks


def parse_manifest(
    path: str,
    default_prefix: str,
    *,
    fallback_prefix: str | None = None,
) -> ParsedManifest | None:
    """Parse one manifest file. Returns None when it is not a usable manifest."""

    data, error = _read_json(path)
    warnings: list[str] = []
    if error is not None or data is None:
        return None

    if isinstance(data, list):
        data = {"files": data}
    if not isinstance(data, dict):
        return None

    product = str(_first(data, ("product", "name", "package")) or "")
    schema = str(_first(data, ("schema", "format", "manifest_schema")) or "")
    looks_like_qwan = (
        product.lower() == "qwan"
        or schema.lower().startswith("qwan")
        or any(
            key in data
            for key in (
                "files",
                "installed_files",
                "owned_files",
                "directories",
                "shell_rc_blocks",
                "config_dir",
                "state_dir",
                "cache_dir",
                "data_dir",
            )
        )
    )
    if not looks_like_qwan:
        return None
    if product and product.lower() not in {"qwan", "qwan-cli", "qwan cli"}:
        warnings.append(f"manifest product is {product!r}; expected 'qwan'")

    raw_prefix = _first(data, ("prefix", "install_prefix", "installPrefix"))
    if not isinstance(raw_prefix, str) or not raw_prefix.strip():
        raw_prefix = _infer_prefix_from_manifest_path(path) or default_prefix
    prefix = norm(os.path.expanduser(os.path.expandvars(raw_prefix)))
    fallback = norm(fallback_prefix or default_prefix)

    info = ManifestInfo(
        path=norm(path),
        prefix=prefix,
        version=str(_first(data, ("version", "qwan_version")) or ""),
        installed_at=str(_first(data, ("installed_at", "installedAt", "created_at", "date")) or ""),
        schema=schema,
        product=product,
        raw_keys=sorted(str(key) for key in data.keys()),
        warnings=warnings,
    )
    parsed = ParsedManifest(info=info, prefix=prefix)

    files_raw = _first(
        data,
        (
            "files",
            "installed_files",
            "managed_files",
            "files_written",
            "owned_files",
            "installed_paths",
            "artifacts",
            "entries",
        ),
    )
    parsed.files.extend(
        _extract_entries(files_raw, prefix, default_kind="file", default_category="other")
    )

    dirs_raw = _first(
        data,
        (
            "directories",
            "dirs",
            "created_directories",
            "owned_dirs",
            "created_dirs",
        ),
    )
    parsed.directories.extend(
        _extract_entries(dirs_raw, prefix, default_kind="directory", default_category="other")
    )

    completions_raw = _first(data, ("completions", "completion_files"))
    parsed.files.extend(
        _extract_entries(
            completions_raw,
            prefix,
            default_kind="file",
            default_category="completion",
            force_category="completion",
            force_recursive=False,
        )
    )

    config_files_raw = _first(data, ("config_files", "user_config_files"))
    parsed.files.extend(
        _extract_entries(
            config_files_raw,
            prefix,
            default_kind="file",
            default_category="config",
            force_category="config",
            force_recursive=False,
        )
    )

    shell_raw = _first(
        data,
        ("shell_rc_blocks", "shell_blocks", "rc_blocks", "path_snippets", "path_blocks", "shell"),
    )
    parsed.shell_blocks.extend(_extract_shell_blocks(shell_raw, prefix))

    paths_map = data.get("paths")
    if isinstance(paths_map, dict):
        for category in ("config", "state", "cache", "data"):
            value = paths_map.get(category)
            if isinstance(value, str) and value.strip():
                parsed.dedicated_dirs.append(
                    DedicatedDirEntry(category=category, path=_resolve_entry_path(value, prefix))
                )
            elif isinstance(value, dict):
                candidate = _first(value, ("path", "dir", "directory"))
                if isinstance(candidate, str) and candidate.strip():
                    parsed.dedicated_dirs.append(
                        DedicatedDirEntry(category=category, path=_resolve_entry_path(candidate, prefix))
                    )

    for key, category in (
        ("config_dir", "config"),
        ("state_dir", "state"),
        ("cache_dir", "cache"),
        ("data_dir", "data"),
    ):
        value = data.get(key)
        if isinstance(value, str) and value.strip():
            parsed.dedicated_dirs.append(
                DedicatedDirEntry(category=category, path=_resolve_entry_path(value, prefix))
            )

    # Drop parse-time empty/fallback artefacts.
    parsed.files = [entry for entry in parsed.files if entry.path]
    parsed.directories = [entry for entry in parsed.directories if entry.path]
    parsed.shell_blocks = [entry for entry in parsed.shell_blocks if entry.path]
    parsed.dedicated_dirs = [entry for entry in parsed.dedicated_dirs if entry.path]
    if not prefix:
        info.warnings.append("manifest has no usable prefix; using fallback")
        parsed.prefix = fallback
    return parsed


def candidate_manifest_paths(
    prefixes: Iterable[str],
    config_dir: str,
    state_dirs: Iterable[str],
    data_dirs: Iterable[str],
    env: dict[str, str],
) -> list[str]:
    candidates: list[str] = []
    for prefix in prefixes:
        base = norm(prefix)
        for sub in ("share/qwan", "lib/qwan", "lib/qwan-cli"):
            for name in MANIFEST_NAMES:
                candidates.append(os.path.join(base, sub, name))
    for directory in data_dirs:
        for name in MANIFEST_NAMES:
            candidates.append(os.path.join(norm(directory), name))
    for directory in state_dirs:
        for name in ("install-manifest.json", "manifest.json"):
            candidates.append(os.path.join(norm(directory), name))
    candidates.append(os.path.join(norm(config_dir), "install-manifest.json"))
    candidates.append(os.path.join(norm("~/.qwan"), "install-manifest.json"))
    env_manifest = env.get("QWAN_MANIFEST")
    if env_manifest:
        candidates.insert(0, env_manifest)

    seen: set[str] = set()
    result: list[str] = []
    for raw in candidates:
        p = norm(raw)
        if p and p not in seen:
            seen.add(p)
            result.append(p)
    return result


def discover_manifests(
    explicit_manifests: Iterable[str],
    candidate_paths: Iterable[str],
    default_prefix: str,
    *,
    fallback_prefix: str | None = None,
) -> tuple[list[ParsedManifest], list[str], list[str]]:
    """Load manifests.

    Returns ``(manifests, errors, warnings)``. Explicit manifest paths that are
    missing or invalid produce errors; auto-discovered candidates are ignored
    when missing and only warn when invalid.
    """

    manifests: list[ParsedManifest] = []
    errors: list[str] = []
    warnings: list[str] = []
    seen: set[str] = set()

    def load_one(raw_path: str, explicit: bool) -> None:
        p = norm(raw_path)
        if p in seen:
            return
        seen.add(p)
        if os.path.isdir(p):
            found = False
            for name in MANIFEST_NAMES:
                child = os.path.join(p, name)
                if os.path.isfile(child):
                    load_one(child, explicit)
                    found = True
                    break
            if not found:
                message = f"manifest directory does not contain a QWAN manifest: {p}"
                (errors if explicit else warnings).append(message)
            return
        if not os.path.exists(p):
            if explicit:
                errors.append(f"manifest not found: {p}")
            return
        parsed = parse_manifest(p, default_prefix, fallback_prefix=fallback_prefix)
        if parsed is None:
            message = f"not a valid QWAN install manifest: {p}"
            (errors if explicit else warnings).append(message)
            return
        manifests.append(parsed)
        warnings.extend(parsed.info.warnings)

    for explicit in explicit_manifests:
        load_one(explicit, True)
    for candidate in candidate_paths:
        if norm(candidate) in seen:
            continue
        if os.path.exists(candidate):
            load_one(candidate, False)
    return manifests, errors, warnings

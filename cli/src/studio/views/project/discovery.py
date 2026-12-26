"""Filesystem discovery and snapshot construction for the project home view.

Everything here is read-only, offline and defensive: missing directories,
permission errors and malformed files degrade into warnings/empty lists rather
than exceptions.  The only state written by the package lives in
:mod:`studio.views.project.config` (explicit qwan.json edits) and
:mod:`studio.views.project.actions` (job records when a command is spawned).
"""

from __future__ import annotations

import json
import os
import time
from pathlib import Path
from typing import Any, Iterable, Mapping, Optional, Sequence

from .config import (
    QwanJsonDocument,
    dependency_values,
    load_project_config,
)
from .models import (
    ACTIVE_JOB_STATES,
    DEFAULT_PROJECT_CONFIG,
    LEGACY_PROJECT_CONFIG,
    MODEL_SUFFIXES,
    PROJECT_MARKERS,
    TEXT_SUFFIXES,
    TRACE_SUFFIXES,
    AdapterEntry,
    ActivityEntry,
    ConfigSummary,
    CorpusStats,
    DatasetSummary,
    FileNode,
    IndexStatus,
    JobStatus,
    ModelEntry,
    ProjectRoot,
    ProjectSnapshot,
    ProjectStatus,
    TraceEntry,
    flatten_tree_count,
    normalize_job_state,
    parse_timestamp,
)
from .watcher import DEFAULT_IGNORED_DIRS


MAX_SNIPPET_BYTES = 64 * 1024


# ---------------------------------------------------------------------------
# Small safe filesystem helpers
# ---------------------------------------------------------------------------


def _is_within(path: Path, root: Path) -> bool:
    try:
        resolved = path.resolve()
        root_resolved = root.resolve()
    except OSError:
        return False
    try:
        resolved.relative_to(root_resolved)
        return True
    except ValueError:
        return False


def _relative(path: Path, root: Path) -> str:
    try:
        return path.relative_to(root).as_posix()
    except ValueError:
        try:
            return path.resolve().relative_to(root.resolve()).as_posix()
        except (OSError, ValueError):
            return path.as_posix()


def _read_json(path: Path) -> tuple[Any, str]:
    try:
        text = path.read_text(encoding="utf-8")
    except OSError as exc:
        return None, f"{path}: {exc}"
    if not text.strip():
        return {}, ""
    try:
        return json.loads(text), ""
    except ValueError as exc:
        return None, f"{path}: invalid JSON ({exc})"


def _iter_files(
    root: Path,
    *,
    max_depth: int = 4,
    max_entries: int = 3000,
    ignored_dirs: Iterable[str] = DEFAULT_IGNORED_DIRS,
) -> tuple[list[Path], list[str], bool]:
    """Bounded deterministic recursive file walk (symlinks not followed)."""

    files: list[Path] = []
    warnings: list[str] = []
    truncated = False
    if not root.is_dir():
        return files, warnings, truncated
    ignored = set(ignored_dirs)
    base_parts = len(root.parts)
    try:
        walker = os.walk(root, topdown=True, followlinks=False)
        for current, dirs, names in walker:
            current_path = Path(current)
            try:
                depth = len(current_path.parts) - base_parts
            except Exception:
                depth = 0
            dirs[:] = sorted(d for d in dirs if d not in ignored)
            if depth >= max_depth:
                dirs[:] = []
            for name in sorted(names):
                if len(files) >= max_entries:
                    truncated = True
                    break
                candidate = current_path / name
                try:
                    if candidate.is_symlink() or not candidate.is_file():
                        continue
                except OSError as exc:
                    warnings.append(f"{candidate}: {exc}")
                    continue
                files.append(candidate)
            if truncated:
                break
    except OSError as exc:
        warnings.append(f"{root}: {exc}")
    return files, warnings, truncated


# ---------------------------------------------------------------------------
# Project root discovery
# ---------------------------------------------------------------------------


def discover_project_root(
    start: Optional[str | os.PathLike[str]] = None,
    *,
    explicit: Optional[str | os.PathLike[str]] = None,
    env: Optional[Mapping[str, str]] = None,
    search_parents: bool = True,
) -> ProjectRoot:
    """Resolve the project root using explicit path or upward marker search.

    Precedence follows ``docs/spec/cli-commands.md``: explicit path (argument
    or ``QWAN_PROJECT``) disables upward discovery; otherwise walk from
    ``start`` (default ``$QWAN_WORKSPACE`` or cwd) to the filesystem root.
    """

    environment = os.environ if env is None else env
    warnings: list[str] = []
    errors: list[str] = []
    raw_explicit = explicit
    if raw_explicit in (None, ""):
        raw_explicit = environment.get("QWAN_PROJECT") or None
    explicit_used = raw_explicit not in (None, "")
    if start in (None, ""):
        start = environment.get("QWAN_WORKSPACE") or os.getcwd()
    start_path = Path(start).expanduser()
    try:
        start_abs = start_path.resolve()
    except OSError:
        start_abs = start_path.absolute()

    def _marker_state(directory: Path) -> tuple[str, str, str]:
        """Return (marker, config_path, config_format) for a candidate."""

        json_cfg = directory / DEFAULT_PROJECT_CONFIG
        toml_cfg = directory / LEGACY_PROJECT_CONFIG
        try:
            if json_cfg.is_file():
                return "qwan.json", str(json_cfg), "json"
        except OSError as exc:
            warnings.append(f"cannot inspect {json_cfg}: {exc}")
        try:
            if toml_cfg.is_file():
                return "qwan.toml", str(toml_cfg), "toml"
        except OSError as exc:
            warnings.append(f"cannot inspect {toml_cfg}: {exc}")
        try:
            if (directory / "model.qms").is_file():
                return "model.qms", "", "none"
        except OSError:
            pass
        try:
            if (directory / ".qwan").is_dir():
                return ".qwan", "", "none"
        except OSError:
            pass
        return "", "", "none"

    if explicit_used:
        target = Path(raw_explicit).expanduser()  # type: ignore[arg-type]
        try:
            exists = target.exists()
        except OSError as exc:
            return ProjectRoot(
                root=str(target),
                start=str(start_abs),
                explicit=True,
                status=ProjectStatus.ERROR.value,
                config_format="none",
                errors=(f"cannot access project path: {exc}",),
            )
        if not exists:
            return ProjectRoot(
                root=str(target),
                start=str(start_abs),
                explicit=True,
                status=ProjectStatus.MISSING.value,
                config_format="none",
                errors=(f"project root not found: {target}",),
            )
        if not target.is_dir():
            return ProjectRoot(
                root=str(target),
                start=str(start_abs),
                explicit=True,
                status=ProjectStatus.ERROR.value,
                config_format="none",
                errors=(f"project root is not a directory: {target}",),
            )
        try:
            root_abs = target.resolve()
        except OSError:
            root_abs = target.absolute()
        if not os.access(str(root_abs), os.R_OK | os.X_OK):
            return ProjectRoot(
                root=str(root_abs),
                start=str(start_abs),
                explicit=True,
                status=ProjectStatus.ERROR.value,
                config_format="none",
                errors=(f"project root is not readable: {root_abs}",),
            )
        marker, config_path, config_format = _marker_state(root_abs)
        if not marker:
            warnings.append(
                "no qwan.json, qwan.toml, model.qms or .qwan marker in explicit project directory"
            )
        return ProjectRoot(
            root=str(root_abs),
            start=str(start_abs),
            explicit=True,
            status=ProjectStatus.READY.value if marker else ProjectStatus.UNINITIALIZED.value,
            initialized=bool(marker),
            marker=marker,
            config_path=config_path,
            config_format=config_format,
            warnings=tuple(warnings),
            errors=tuple(errors),
        )

    if not start_abs.exists():
        return ProjectRoot(
            root=str(start_abs),
            start=str(start_abs),
            explicit=False,
            status=ProjectStatus.MISSING.value,
            config_format="none",
            errors=(f"start directory not found: {start_abs}",),
        )
    if not start_abs.is_dir():
        errors.append(f"start path is not a directory: {start_abs}")
        return ProjectRoot(
            root=str(start_abs.parent),
            start=str(start_abs),
            explicit=False,
            status=ProjectStatus.ERROR.value,
            config_format="none",
            errors=tuple(errors),
        )

    candidates: list[Path] = [start_abs]
    if search_parents:
        candidates.extend(start_abs.parents)
    for index, candidate in enumerate(candidates):
        marker, config_path, config_format = _marker_state(candidate)
        if marker:
            if index == 0 and not os.access(str(candidate), os.R_OK | os.X_OK):
                return ProjectRoot(
                    root=str(candidate),
                    start=str(start_abs),
                    explicit=False,
                    status=ProjectStatus.ERROR.value,
                    config_format="none",
                    errors=(f"project root is not readable: {candidate}",),
                )
            return ProjectRoot(
                root=str(candidate),
                start=str(start_abs),
                explicit=False,
                status=ProjectStatus.READY.value,
                initialized=True,
                marker=marker,
                config_path=config_path,
                config_format=config_format,
                warnings=tuple(warnings),
                errors=tuple(errors),
            )

    if not os.access(str(start_abs), os.R_OK | os.X_OK):
        return ProjectRoot(
            root=str(start_abs),
            start=str(start_abs),
            explicit=False,
            status=ProjectStatus.ERROR.value,
            config_format="none",
            errors=(f"start directory is not readable: {start_abs}",),
        )
    warnings.append("no QWAN project found in this directory or its parents")
    return ProjectRoot(
        root=str(start_abs),
        start=str(start_abs),
        explicit=False,
        status=ProjectStatus.UNINITIALIZED.value,
        initialized=False,
        marker="",
        config_path="",
        config_format="none",
        warnings=tuple(warnings),
        errors=tuple(errors),
    )


# ---------------------------------------------------------------------------
# Filetree
# ---------------------------------------------------------------------------


def build_filetree(
    root: str | os.PathLike[str],
    *,
    max_depth: int = 4,
    max_entries: int = 800,
    ignored_dirs: Iterable[str] = DEFAULT_IGNORED_DIRS,
    include_hidden: bool = True,
) -> tuple[tuple[FileNode, ...], bool, tuple[str, ...]]:
    """Build a bounded, deterministic filetree rooted at ``root``.

    Returns ``(nodes, truncated, warnings)``.
    """

    root_path = Path(root).expanduser()
    warnings: list[str] = []
    if not root_path.is_dir():
        return (), False, (f"project root is not a directory: {root_path}",)
    ignored = set(ignored_dirs)
    truncated = False
    entry_count = 0
    max_depth = max(0, int(max_depth))
    max_entries = max(1, int(max_entries))

    def _list_dir(directory: Path, depth: int) -> tuple[FileNode, ...]:
        nonlocal truncated, entry_count
        nodes: list[FileNode] = []
        try:
            entries = sorted(
                os.scandir(directory),
                key=lambda item: (0 if item.is_dir(follow_symlinks=False) else 1, item.name.lower(), item.name),
            )
        except OSError as exc:
            warnings.append(f"cannot list {directory}: {exc}")
            return ()
        for entry in entries:
            if entry_count >= max_entries:
                truncated = True
                return tuple(nodes)
            name = entry.name
            if not include_hidden and name.startswith("."):
                continue
            is_symlink = False
            is_dir = False
            try:
                is_symlink = entry.is_symlink()
                is_dir = (not is_symlink) and entry.is_dir(follow_symlinks=False)
            except OSError:
                is_symlink = False
                is_dir = False
            if is_dir and name in ignored:
                continue
            full = Path(entry.path)
            rel = _relative(full, root_path)
            if rel == ".":
                rel = name
            try:
                if is_symlink:
                    stat_result = entry.stat(follow_symlinks=False)
                    nodes.append(
                        FileNode(
                            name=name,
                            rel_path=rel,
                            path=str(full),
                            kind="symlink",
                            size=int(getattr(stat_result, "st_size", 0) or 0),
                            modified=float(getattr(stat_result, "st_mtime", 0.0) or 0.0),
                            extension=full.suffix.lower(),
                        )
                    )
                elif is_dir:
                    children: tuple[FileNode, ...] = ()
                    child_truncated = False
                    if depth < max_depth:
                        children = _list_dir(full, depth + 1)
                        if truncated:
                            child_truncated = True
                    stat_result = entry.stat(follow_symlinks=False)
                    entry_count += 1
                    nodes.append(
                        FileNode(
                            name=name,
                            rel_path=rel,
                            path=str(full),
                            kind="dir",
                            size=0,
                            modified=float(getattr(stat_result, "st_mtime", 0.0) or 0.0),
                            extension="",
                            children=children,
                            truncated=child_truncated,
                        )
                    )
                else:
                    if not entry.is_file(follow_symlinks=False):
                        continue
                    stat_result = entry.stat(follow_symlinks=False)
                    entry_count += 1
                    nodes.append(
                        FileNode(
                            name=name,
                            rel_path=rel,
                            path=str(full),
                            kind="file",
                            size=int(getattr(stat_result, "st_size", 0) or 0),
                            modified=float(getattr(stat_result, "st_mtime", 0.0) or 0.0),
                            extension=full.suffix.lower(),
                        )
                    )
            except OSError as exc:
                warnings.append(f"{full}: {exc}")
        return tuple(nodes)

    nodes = _list_dir(root_path, 0)
    return nodes, truncated, tuple(warnings)


def iter_file_nodes(nodes: Iterable[FileNode]) -> Iterable[FileNode]:
    for node in nodes:
        yield node
        if node.children:
            yield from iter_file_nodes(node.children)


def find_file_node(nodes: Iterable[FileNode], rel_path: str) -> Optional[FileNode]:
    target = rel_path.strip("/")
    for node in iter_file_nodes(nodes):
        if node.rel_path.strip("/") == target or node.path == rel_path:
            return node
    return None


# ---------------------------------------------------------------------------
# Corpus statistics
# ---------------------------------------------------------------------------


def _corpus_roots(root: Path, deps: Mapping[str, str]) -> list[Path]:
    raw_candidates: list[str] = []
    for value in (deps.get("data_dir", ""), deps.get("dataset_path", ""), "data", "datasets", "dataset", "corpus"):
        if value and value not in raw_candidates:
            raw_candidates.append(value)
    roots: list[Path] = []
    seen: set[str] = set()
    for raw in raw_candidates:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = root / candidate
        try:
            if not candidate.exists():
                continue
            resolved = candidate.resolve()
        except OSError:
            continue
        if not _is_within(resolved, root):
            continue
        key = str(resolved)
        if key in seen:
            continue
        seen.add(key)
        roots.append(candidate)
    return roots


def collect_corpus_stats(
    root: str | os.PathLike[str],
    deps: Optional[Mapping[str, str]] = None,
    *,
    max_files: int = 3000,
    max_text_bytes: int = 64 * 1024 * 1024,
) -> CorpusStats:
    root_path = Path(root).expanduser()
    dependency_map = dict(deps or {})
    roots = _corpus_roots(root_path, dependency_map)
    warnings: list[str] = []
    seen_files: set[str] = set()
    totals = {
        "files": 0,
        "total_bytes": 0,
        "text_files": 0,
        "text_bytes": 0,
        "lines": 0,
        "words": 0,
    }
    by_extension: dict[str, int] = {}
    datasets: list[DatasetSummary] = []
    truncated = False
    text_budget = max_text_bytes
    text_suffix_set = set(TEXT_SUFFIXES)

    def _measure_text(path: Path, budget: int) -> tuple[int, int, int, bool]:
        """Return (bytes, lines, words, truncated) while streaming text."""

        total = 0
        lines = 0
        words = 0
        capped = False
        last_char = b"\n"
        try:
            with path.open("rb") as handle:
                while True:
                    if total >= budget:
                        capped = True
                        break
                    chunk = handle.read(min(65536, budget - total + 1))
                    if not chunk:
                        break
                    if total + len(chunk) > budget:
                        chunk = chunk[: max(0, budget - total)]
                        capped = True
                    total += len(chunk)
                    lines += chunk.count(b"\n")
                    words += len(chunk.split())
                    last_char = chunk[-1:] if chunk else last_char
                    if capped:
                        break
        except OSError as exc:
            warnings.append(f"{path}: {exc}")
            return 0, 0, 0, False
        if total and last_char not in (b"\n", b"\r"):
            lines += 1
        return total, lines, words, capped

    for base in roots:
        dataset_name = _relative(base, root_path) or base.name
        d_files = 0
        d_bytes = 0
        d_text_files = 0
        d_lines = 0
        d_tokens = 0
        if base.is_file():
            candidate_files = [base]
            files_truncated = False
        else:
            candidate_files, walk_warnings, files_truncated = _iter_files(
                base,
                max_depth=4,
                max_entries=max_files,
            )
            warnings.extend(walk_warnings)
        if files_truncated:
            truncated = True
        for path in candidate_files:
            if totals["files"] >= max_files:
                truncated = True
                break
            try:
                resolved_key = str(path.resolve())
            except OSError:
                resolved_key = str(path)
            if resolved_key in seen_files:
                continue
            seen_files.add(resolved_key)
            try:
                stat_result = path.stat()
            except OSError as exc:
                warnings.append(f"{path}: {exc}")
                continue
            size = int(stat_result.st_size)
            suffix = path.suffix.lower()
            totals["files"] += 1
            totals["total_bytes"] += size
            d_files += 1
            d_bytes += size
            by_extension[suffix or "(none)"] = by_extension.get(suffix or "(none)", 0) + 1
            if suffix in text_suffix_set or suffix == ".txt":
                if text_budget > 0 and totals["text_bytes"] < max_text_bytes:
                    budget = min(text_budget, max_text_bytes - totals["text_bytes"])
                    measured_bytes, lines, words, capped = _measure_text(path, budget)
                    if capped:
                        truncated = True
                    totals["text_files"] += 1
                    totals["text_bytes"] += measured_bytes
                    totals["lines"] += lines
                    totals["words"] += words
                    d_text_files += 1
                    d_lines += lines
                    d_tokens += words
                    text_budget = max(0, text_budget - measured_bytes)
                else:
                    truncated = True
        datasets.append(
            DatasetSummary(
                name=dataset_name,
                path=str(base),
                rel_path=_relative(base, root_path) if base.exists() else dataset_name,
                files=d_files,
                bytes=d_bytes,
                text_files=d_text_files,
                lines=d_lines,
                estimated_tokens=d_tokens,
            )
        )

    return CorpusStats(
        roots=tuple(str(base) for base in roots),
        rel_roots=tuple(_relative(base, root_path) for base in roots),
        datasets=tuple(datasets),
        files=totals["files"],
        total_bytes=totals["total_bytes"],
        text_files=totals["text_files"],
        text_bytes=totals["text_bytes"],
        lines=totals["lines"],
        words=totals["words"],
        estimated_tokens=totals["words"],
        by_extension=dict(sorted(by_extension.items())),
        truncated=truncated,
        errors=tuple(dict.fromkeys(warnings)),
    )


# ---------------------------------------------------------------------------
# Model list
# ---------------------------------------------------------------------------


def _load_registry_metadata(root: Path) -> dict[str, dict[str, Any]]:
    """Collect id/name metadata keyed by resolved path and id from registries."""

    by_path: dict[str, dict[str, Any]] = {}
    registry_paths = [
        root / ".qwan" / "artifacts.json",
        root / "models" / "index.json",
        root / ".qwan" / "models" / "index.json",
    ]
    for path in registry_paths:
        if not path.is_file():
            continue
        data, error = _read_json(path)
        if error or data is None:
            continue
        entries: list[tuple[str, Any]] = []
        if isinstance(data, Mapping):
            artifacts = data.get("artifacts")
            models = data.get("models")
            if isinstance(artifacts, Mapping):
                entries.extend((str(key), value) for key, value in artifacts.items())
            elif isinstance(artifacts, list):
                entries.extend(("", value) for value in artifacts)
            if isinstance(models, Mapping):
                entries.extend((str(key), value) for key, value in models.items())
            elif isinstance(models, list):
                entries.extend(("", value) for value in models)
            else:
                for key in ("items", "entries"):
                    listing = data.get(key)
                    if isinstance(listing, list):
                        entries.extend(("", value) for value in listing)
        elif isinstance(data, list):
            entries.extend(("", value) for value in data)
        for key, entry in entries:
            if not isinstance(entry, Mapping):
                continue
            record = dict(entry)
            if key and not record.get("id"):
                record["id"] = key
            raw_path = record.get("path") or record.get("file")
            if isinstance(raw_path, str) and raw_path:
                candidate = Path(raw_path).expanduser()
                if not candidate.is_absolute():
                    candidate = root / candidate
                try:
                    resolved = str(candidate.resolve())
                except OSError:
                    resolved = str(candidate)
                by_path[resolved] = record
            qbin = record.get("qbin")
            if isinstance(qbin, str) and qbin:
                candidate = Path(qbin).expanduser()
                if not candidate.is_absolute():
                    candidate = root / candidate
                try:
                    resolved = str(candidate.resolve())
                except OSError:
                    resolved = str(candidate)
                by_path.setdefault(resolved, record)
    return by_path


def _probe_qbin(path: Path) -> tuple[bool, str]:
    try:
        with path.open("rb") as handle:
            head = handle.read(16)
    except OSError:
        return False, ""
    if head.startswith(b"QWBIN2"):
        return True, "qbin-v2"
    if head.startswith(b"QWBIN"):
        raw = head[:8].rstrip(b"\x00").decode("ascii", errors="replace")
        return True, raw.lower().replace("qwb", "qwan-") or "qbin"
    return False, ""


def collect_models(
    root: str | os.PathLike[str],
    deps: Optional[Mapping[str, str]] = None,
    *,
    max_entries: int = 400,
) -> tuple[tuple[ModelEntry, ...], tuple[str, ...]]:
    root_path = Path(root).expanduser()
    dependency_map = dict(deps or {})
    warnings: list[str] = []
    search_dirs: list[Path] = []
    for raw in (
        dependency_map.get("models_dir", "models"),
        dependency_map.get("artifacts_dir", "compiled"),
        "models",
        "compiled",
        "artifacts",
    ):
        if not raw:
            continue
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = root_path / candidate
        try:
            resolved = candidate.resolve()
        except OSError:
            resolved = candidate
        if candidate.is_dir() and _is_within(candidate, root_path):
            if all(str(existing.resolve()) != str(resolved) for existing in search_dirs):
                search_dirs.append(candidate)
    metadata = _load_registry_metadata(root_path)
    seen: set[str] = set()
    candidates: list[Path] = []
    suffix_set = set(MODEL_SUFFIXES)

    # Top-level spec/model files (model.qms, etc.).
    explicit_specs: list[Path] = []
    spec_hint = dependency_map.get("spec") or ""
    if spec_hint:
        candidate = Path(spec_hint).expanduser()
        if not candidate.is_absolute():
            candidate = root_path / candidate
        if candidate.is_file():
            explicit_specs.append(candidate)
    for name in ("model.qms",):
        candidate = root_path / name
        if candidate.is_file():
            explicit_specs.append(candidate)
    for path in explicit_specs:
        try:
            key = str(path.resolve())
        except OSError:
            key = str(path)
        if key not in seen:
            seen.add(key)
            candidates.append(path)

    for directory in search_dirs:
        files, walk_warnings, _truncated = _iter_files(
            directory,
            max_depth=3,
            max_entries=max_entries,
        )
        warnings.extend(walk_warnings)
        for path in files:
            suffix = path.suffix.lower()
            if suffix not in suffix_set:
                continue
            try:
                key = str(path.resolve())
            except OSError:
                key = str(path)
            if key in seen:
                continue
            seen.add(key)
            candidates.append(path)
            if len(candidates) >= max_entries:
                break
        if len(candidates) >= max_entries:
            break

    entries: list[ModelEntry] = []
    for path in candidates:
        try:
            stat_result = path.stat()
            size = int(stat_result.st_size)
            modified = float(stat_result.st_mtime)
        except OSError as exc:
            warnings.append(f"{path}: {exc}")
            size = 0
            modified = 0.0
        try:
            abs_key = str(path.resolve())
        except OSError:
            abs_key = str(path)
        meta = metadata.get(abs_key, {})
        suffix = path.suffix.lower()
        if suffix == ".qbin":
            kind = "qbin"
            valid, fmt = _probe_qbin(path)
            status = "ready" if valid else "invalid"
            error = "" if valid else "unrecognized qbin header"
        elif suffix == ".qms":
            kind = "spec"
            fmt = "model-spec"
            valid = True
            error = ""
            status = "ready"
            try:
                with path.open("rb") as handle:
                    head = handle.read(4096)
                if not head.strip():
                    valid = False
                    status = "empty"
                    error = "spec file is empty"
                else:
                    head.decode("utf-8")
            except UnicodeDecodeError:
                error = "spec file is not valid UTF-8"
                # Still list it as a spec with an explicit error.
            except OSError as exc:
                warnings.append(f"{path}: {exc}")
                valid = False
                status = "unreadable"
                error = str(exc)
        elif suffix in (".ckpt",):
            kind = "checkpoint"
            fmt = "checkpoint"
            valid = True
            error = ""
            status = "ready"
        elif suffix in (".qstate", ".weights"):
            kind = "state"
            fmt = suffix.lstrip(".")
            valid = True
            error = ""
            status = "ready"
        else:
            kind = "model"
            fmt = suffix.lstrip(".") or "file"
            valid = True
            error = ""
            status = "ready"
        if not path.exists():
            status = "missing"
        name = str(meta.get("name") or meta.get("title") or path.stem)
        model_id = str(meta.get("id") or name)
        entries.append(
            ModelEntry(
                name=name,
                id=model_id,
                path=str(path),
                rel_path=_relative(path, root_path),
                kind=kind,
                size=size,
                modified=modified,
                format_version=fmt or str(meta.get("format_version") or ""),
                valid=valid,
                status=status,
                source=_relative(path.parent, root_path) or ".",
                error=error,
                metadata={key: meta[key] for key in ("tags", "version", "description") if key in meta},
            )
        )
    entries.sort(key=lambda item: (-item.modified, item.rel_path))
    return tuple(entries[:max_entries]), tuple(dict.fromkeys(warnings))


# ---------------------------------------------------------------------------
# Adapter list
# ---------------------------------------------------------------------------


def _dir_size_limited(directory: Path, max_files: int = 200) -> int:
    total = 0
    count = 0
    for current, dirs, files in os.walk(directory, followlinks=False):
        dirs[:] = sorted(d for d in dirs if d not in DEFAULT_IGNORED_DIRS)
        for name in sorted(files):
            count += 1
            if count > max_files:
                return total
            try:
                total += (Path(current) / name).stat().st_size
            except OSError:
                continue
    return total


def collect_adapters(
    root: str | os.PathLike[str],
    deps: Optional[Mapping[str, str]] = None,
    *,
    max_entries: int = 200,
) -> tuple[tuple[AdapterEntry, ...], tuple[str, ...]]:
    root_path = Path(root).expanduser()
    dependency_map = dict(deps or {})
    warnings: list[str] = []
    search_dirs: list[Path] = []
    for raw in (
        dependency_map.get("adapters_dir", "adapters"),
        "adapters",
        "models/adapters",
        ".qwan/adapters",
    ):
        if not raw:
            continue
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = root_path / candidate
        if candidate.is_dir() and _is_within(candidate, root_path):
            try:
                resolved = candidate.resolve()
            except OSError:
                resolved = candidate
            if all(str(existing.resolve()) != str(resolved) for existing in search_dirs):
                search_dirs.append(candidate)

    manifest_names = {"manifest.json", "adapter.json", "adapter_config.json"}
    weight_suffixes = {
        ".safetensors",
        ".bin",
        ".pt",
        ".pth",
        ".qbin",
        ".gguf",
        ".weights",
        ".lora",
        ".npz",
    }
    entries: list[AdapterEntry] = []
    consumed_dirs: set[str] = set()
    seen_paths: set[str] = set()

    for directory in search_dirs:
        files, walk_warnings, _truncated = _iter_files(
            directory,
            max_depth=3,
            max_entries=max_entries * 4,
        )
        warnings.extend(walk_warnings)
        # First pass: manifest files define adapter entries for their directory.
        for path in files:
            if path.name.lower() not in manifest_names:
                continue
            try:
                dir_key = str(path.parent.resolve())
            except OSError:
                dir_key = str(path.parent)
            if dir_key in consumed_dirs:
                continue
            consumed_dirs.add(dir_key)
            data, error = _read_json(path)
            if error or not isinstance(data, Mapping):
                try:
                    stat_result = path.stat()
                    size = int(stat_result.st_size)
                    modified = float(stat_result.st_mtime)
                except OSError:
                    size = 0
                    modified = 0.0
                entries.append(
                    AdapterEntry(
                        id=path.parent.name,
                        name=path.parent.name,
                        path=str(path.parent),
                        rel_path=_relative(path.parent, root_path),
                        format="manifest",
                        size=size,
                        modified=modified,
                        status="invalid",
                        error=error or "adapter manifest must be an object",
                    )
                )
                continue
            adapter_id = str(
                data.get("id")
                or data.get("adapter_id")
                or data.get("name")
                or path.parent.name
            )
            name = str(data.get("name") or adapter_id)
            base_model = str(
                data.get("base_model")
                or data.get("base")
                or data.get("base_model_id")
                or data.get("model")
                or ""
            )
            tags_raw = data.get("tags")
            if isinstance(tags_raw, str):
                tags = tuple(item.strip() for item in tags_raw.split(",") if item.strip())
            elif isinstance(tags_raw, (list, tuple)):
                tags = tuple(str(item) for item in tags_raw)
            else:
                tags = ()
            try:
                size = _dir_size_limited(path.parent)
                modified = float(path.stat().st_mtime)
            except OSError as exc:
                warnings.append(f"{path.parent}: {exc}")
                size = 0
                modified = 0.0
            status = "ready"
            if data.get("enabled") is False or data.get("disabled") is True:
                status = "disabled"
            entries.append(
                AdapterEntry(
                    id=adapter_id,
                    name=name,
                    path=str(path.parent),
                    rel_path=_relative(path.parent, root_path),
                    format=str(data.get("format") or data.get("type") or "adapter"),
                    size=size,
                    modified=modified,
                    base_model=base_model,
                    status=status,
                    tags=tags,
                    metadata={
                        key: data[key]
                        for key in ("version", "rank", "alpha", "description")
                        if key in data
                    },
                )
            )
            if len(entries) >= max_entries:
                break
        if len(entries) >= max_entries:
            break
        # Second pass: standalone weight files not covered by a manifest dir.
        for path in files:
            suffix = path.suffix.lower()
            if suffix not in weight_suffixes:
                continue
            try:
                parent_key = str(path.parent.resolve())
            except OSError:
                parent_key = str(path.parent)
            in_manifest_dir = any(
                parent_key == consumed or parent_key.startswith(consumed + os.sep)
                for consumed in consumed_dirs
            )
            if in_manifest_dir:
                continue
            try:
                key = str(path.resolve())
            except OSError:
                key = str(path)
            if key in seen_paths:
                continue
            seen_paths.add(key)
            try:
                stat_result = path.stat()
                size = int(stat_result.st_size)
                modified = float(stat_result.st_mtime)
            except OSError as exc:
                warnings.append(f"{path}: {exc}")
                size = 0
                modified = 0.0
            entries.append(
                AdapterEntry(
                    id=path.stem,
                    name=path.stem,
                    path=str(path),
                    rel_path=_relative(path, root_path),
                    format=suffix.lstrip("."),
                    size=size,
                    modified=modified,
                    status="ready",
                    metadata={"standalone": True},
                )
            )
            if len(entries) >= max_entries:
                break
        if len(entries) >= max_entries:
            break

    entries.sort(key=lambda item: (-item.modified, item.rel_path))
    return tuple(entries[:max_entries]), tuple(dict.fromkeys(warnings))


# ---------------------------------------------------------------------------
# Trace list
# ---------------------------------------------------------------------------


def _truncate_text(value: Any, limit: int = 72) -> str:
    text = " ".join(str(value or "").split())
    if len(text) > limit:
        return text[: limit - 3] + "..."
    return text


def _parse_trace_file(path: Path, root_path: Path) -> TraceEntry:
    try:
        stat_result = path.stat()
        size = int(stat_result.st_size)
        modified = float(stat_result.st_mtime)
    except OSError as exc:
        size = 0
        modified = 0.0
        return TraceEntry(
            id=path.stem,
            name=path.name,
            path=str(path),
            rel_path=_relative(path, root_path),
            kind=path.suffix.lower().lstrip(".") or "trace",
            size=size,
            modified=modified,
            status="error",
            error=str(exc),
        )
    suffix = path.suffix.lower()
    try:
        with path.open("rb") as handle:
            raw = handle.read(MAX_SNIPPET_BYTES)
        text = raw.decode("utf-8", errors="replace")
        clipped = size > MAX_SNIPPET_BYTES
    except OSError as exc:
        return TraceEntry(
            id=path.stem,
            name=path.name,
            path=str(path),
            rel_path=_relative(path, root_path),
            kind=suffix.lstrip(".") or "trace",
            size=size,
            modified=modified,
            status="error",
            error=str(exc),
        )
    if not text.strip():
        return TraceEntry(
            id=path.stem,
            name=path.name,
            path=str(path),
            rel_path=_relative(path, root_path),
            kind=suffix.lstrip(".") or "trace",
            size=size,
            modified=modified,
            status="empty",
            summary="(empty trace)",
        )
    if suffix in (".jsonl", ".ndjson"):
        lines = [line for line in text.splitlines() if line.strip()]
        steps = len(lines)
        first: Mapping[str, Any] = {}
        last: Mapping[str, Any] = {}
        for candidate, target in ((lines[0] if lines else "", "first"), (lines[-1] if lines else "", "last")):
            try:
                parsed = json.loads(candidate)
            except ValueError:
                continue
            if isinstance(parsed, Mapping):
                if target == "first":
                    first = parsed
                else:
                    last = parsed
        ident = str(first.get("trace_id") or first.get("id") or last.get("id") or path.stem)
        status = str(last.get("status") or first.get("status") or "ok")
        summary = _truncate_text(
            last.get("summary")
            or last.get("message")
            or last.get("content")
            or first.get("summary")
            or first.get("prompt")
            or ""
        )
        model = str(first.get("model") or last.get("model") or "")
        created = parse_timestamp(
            first.get("created_at") or first.get("started_at") or first.get("ts")
        )
        if clipped:
            summary = (summary + " (clipped)").strip()
        return TraceEntry(
            id=ident,
            name=path.name,
            path=str(path),
            rel_path=_relative(path, root_path),
            kind="jsonl",
            size=size,
            modified=modified,
            status=status,
            steps=steps,
            summary=summary,
            model=model,
            created_at=created,
        )
    # JSON/trace file
    try:
        parsed = json.loads(text) if not clipped else None
    except ValueError as exc:
        return TraceEntry(
            id=path.stem,
            name=path.name,
            path=str(path),
            rel_path=_relative(path, root_path),
            kind=suffix.lstrip(".") or "trace",
            size=size,
            modified=modified,
            status="error",
            steps=len(text.splitlines()),
            summary=_truncate_text(text),
            error=f"invalid JSON: {exc}",
        )
    if parsed is None and clipped:
        # Large JSON file: report what we can honestly without parsing all.
        return TraceEntry(
            id=path.stem,
            name=path.name,
            path=str(path),
            rel_path=_relative(path, root_path),
            kind="json",
            size=size,
            modified=modified,
            status="ok",
            steps=max(1, text.count("\n")),
            summary="(large trace file; preview clipped)",
        )
    if isinstance(parsed, list):
        steps = len(parsed)
        ident = path.stem
        status = "ok"
        summary = ""
        model = ""
        created = None
    elif isinstance(parsed, Mapping):
        ident = str(parsed.get("trace_id") or parsed.get("id") or path.stem)
        model = str(parsed.get("model") or "")
        raw_steps = parsed.get("steps")
        raw_events = parsed.get("events")
        raw_messages = parsed.get("messages")
        if isinstance(raw_steps, list):
            steps = len(raw_steps)
        elif isinstance(raw_events, list):
            steps = len(raw_events)
        elif isinstance(raw_messages, list):
            steps = len(raw_messages)
        elif isinstance(raw_steps, int):
            steps = raw_steps
        else:
            steps = 0
        status = str(parsed.get("status") or "ok")
        summary = _truncate_text(
            parsed.get("summary")
            or parsed.get("result")
            or parsed.get("output")
            or parsed.get("prompt")
            or ""
        )
        created = parse_timestamp(
            parsed.get("created_at") or parsed.get("started_at") or parsed.get("timestamp")
        )
    else:
        ident = path.stem
        steps = 0
        status = "ok"
        summary = _truncate_text(parsed)
        model = ""
        created = None
    return TraceEntry(
        id=ident,
        name=path.name,
        path=str(path),
        rel_path=_relative(path, root_path),
        kind=suffix.lstrip(".") or "trace",
        size=size,
        modified=modified,
        status=status,
        steps=steps,
        summary=summary,
        model=model,
        created_at=created,
    )


def collect_traces(
    root: str | os.PathLike[str],
    deps: Optional[Mapping[str, str]] = None,
    *,
    max_entries: int = 100,
) -> tuple[tuple[TraceEntry, ...], tuple[str, ...]]:
    root_path = Path(root).expanduser()
    dependency_map = dict(deps or {})
    warnings: list[str] = []
    search_dirs: list[Path] = []
    raw_dirs: list[str] = []
    custom = dependency_map.get("trace_dir", "")
    if custom:
        raw_dirs.append(custom)
    raw_dirs.extend([".qwan/traces", "traces", "trace", ".qwan/reasoning/traces", ".qwan/reasoning"])
    for raw in raw_dirs:
        candidate = Path(raw).expanduser()
        if not candidate.is_absolute():
            candidate = root_path / candidate
        if candidate.is_dir() and _is_within(candidate, root_path):
            try:
                resolved = candidate.resolve()
            except OSError:
                resolved = candidate
            if all(str(existing.resolve()) != str(resolved) for existing in search_dirs):
                search_dirs.append(candidate)
    suffix_set = set(TRACE_SUFFIXES)
    seen: set[str] = set()
    files: list[Path] = []
    for directory in search_dirs:
        found, walk_warnings, _truncated = _iter_files(
            directory,
            max_depth=3,
            max_entries=max_entries * 3,
        )
        warnings.extend(walk_warnings)
        for path in found:
            if path.suffix.lower() not in suffix_set:
                continue
            try:
                key = str(path.resolve())
            except OSError:
                key = str(path)
            if key in seen:
                continue
            seen.add(key)
            files.append(path)
            if len(files) >= max_entries:
                break
        if len(files) >= max_entries:
            break
    entries = [_parse_trace_file(path, root_path) for path in files]
    entries.sort(key=lambda item: (-item.modified, item.rel_path))
    return tuple(entries[:max_entries]), tuple(dict.fromkeys(warnings))


# ---------------------------------------------------------------------------
# Index status
# ---------------------------------------------------------------------------


def _extract_count(data: Any, keys: Sequence[str]) -> Optional[int]:
    if isinstance(data, list):
        return len(data)
    if not isinstance(data, Mapping):
        return None
    for key in keys:
        value = data.get(key)
        if isinstance(value, bool):
            continue
        if isinstance(value, int):
            return value
        if isinstance(value, float):
            return int(value)
        if isinstance(value, (list, Mapping)):
            return len(value)
    return None


def _first_existing(paths: Sequence[Path]) -> tuple[Path, bool]:
    for path in paths:
        try:
            if path.is_file():
                return path, True
        except OSError:
            continue
    return paths[0], False


def _newest_corpus_mtime(root_path: Path, deps: Mapping[str, str]) -> tuple[Optional[float], int]:
    newest: Optional[float] = None
    count = 0
    for base in _corpus_roots(root_path, deps):
        if base.is_file():
            try:
                stamp = float(base.stat().st_mtime)
            except OSError:
                continue
            newest = stamp if newest is None else max(newest, stamp)
            count += 1
            continue
        files, _warnings, _truncated = _iter_files(base, max_depth=3, max_entries=1000)
        for path in files:
            try:
                stamp = float(path.stat().st_mtime)
            except OSError:
                continue
            newest = stamp if newest is None else max(newest, stamp)
            count += 1
    return newest, count


def collect_index_status(
    root: str | os.PathLike[str],
    deps: Optional[Mapping[str, str]] = None,
    *,
    models: Sequence[ModelEntry] = (),
    corpus: Optional[CorpusStats] = None,
) -> IndexStatus:
    root_path = Path(root).expanduser()
    dependency_map = dict(deps or {})
    errors: list[str] = []
    details: dict[str, Any] = {}

    # --- model registry index ------------------------------------------------
    model_index_path, model_index_exists = _first_existing(
        [
            root_path / "models" / "index.json",
            root_path / ".qwan" / "model-index.json",
            root_path / ".qwan" / "index" / "models.json",
        ]
    )
    model_count = 0
    model_updated: Optional[float] = None
    model_stale = False
    stale_models = 0
    if model_index_exists:
        data, error = _read_json(model_index_path)
        if error:
            errors.append(error)
            details["model_index_error"] = error
        else:
            count = _extract_count(data, ("models", "items", "entries", "artifacts"))
            if count is not None:
                model_count = count
            if isinstance(data, Mapping):
                model_updated = parse_timestamp(data.get("updated_at") or data.get("generated_at"))
            try:
                index_mtime = float(model_index_path.stat().st_mtime)
            except OSError:
                index_mtime = model_updated or 0.0
            if model_updated is not None:
                index_mtime = max(index_mtime, model_updated)
            for entry in models:
                if entry.kind in ("spec",):
                    continue
                if entry.modified > index_mtime + 0.001:
                    stale_models += 1
            model_stale = stale_models > 0
    # Artifact registry (.qwan/artifacts.json)
    artifact_path = root_path / ".qwan" / "artifacts.json"
    artifact_exists = False
    artifact_count = 0
    if artifact_path.is_file():
        artifact_exists = True
        data, error = _read_json(artifact_path)
        if error:
            errors.append(error)
            details["artifact_registry_error"] = error
        else:
            count = _extract_count(data, ("artifacts", "items", "entries", "models"))
            if count is not None:
                artifact_count = count

    # --- corpus/retrieval index ---------------------------------------------
    corpus_index_path, corpus_index_exists = _first_existing(
        [
            root_path / ".qwan" / "index" / "corpus.json",
            root_path / ".qwan" / "corpus-index.json",
            root_path / "index" / "corpus.json",
            root_path / "index" / "index.json",
            root_path / "data" / "index.json",
            root_path / "compiled" / "index.json",
        ]
    )
    corpus_docs = 0
    corpus_updated: Optional[float] = None
    corpus_stale = False
    stale_corpus_files = 0
    if corpus_index_exists:
        data, error = _read_json(corpus_index_path)
        if error:
            errors.append(error)
            details["corpus_index_error"] = error
        else:
            count = _extract_count(
                data,
                ("docs", "documents", "entries", "documents_count", "count", "items"),
            )
            if count is not None:
                corpus_docs = count
            if isinstance(data, Mapping):
                corpus_updated = parse_timestamp(data.get("updated_at") or data.get("built_at"))
        try:
            index_mtime = float(corpus_index_path.stat().st_mtime)
        except OSError:
            index_mtime = corpus_updated or 0.0
        newest_corpus, corpus_files_seen = _newest_corpus_mtime(root_path, dependency_map)
        if newest_corpus is not None and newest_corpus > index_mtime + 0.001:
            corpus_stale = True
            # Report a bounded count of newer files based on corpus totals.
            if corpus is not None:
                stale_corpus_files = max(1, min(corpus.files, corpus_files_seen))

    if errors:
        status = "error"
    elif not model_index_exists and not corpus_index_exists and not artifact_exists:
        status = "missing"
    elif model_index_exists and corpus_index_exists:
        status = "stale" if (model_stale or corpus_stale) else "ready"
    elif model_index_exists or corpus_index_exists or artifact_exists:
        status = "stale" if (model_stale or corpus_stale) else "partial"
    else:
        status = "missing"

    if status == "missing":
        message = "no model or corpus index found"
    elif status == "error":
        message = "index read error: " + "; ".join(errors[:2])
    elif status == "stale":
        parts: list[str] = []
        if model_stale:
            parts.append(f"{stale_models} model file(s) newer than index")
        if corpus_stale:
            parts.append("corpus newer than index")
        message = "index stale: " + ", ".join(parts)
    elif status == "partial":
        missing_parts = []
        if not model_index_exists:
            missing_parts.append("model index")
        if not corpus_index_exists:
            missing_parts.append("corpus index")
        message = "partial index: missing " + ", ".join(missing_parts)
    else:
        message = "index up to date"
    if model_index_exists and len(errors) == 0:
        details.setdefault("model_index_updated_at", model_updated)
    if corpus_index_exists and len(errors) == 0:
        details.setdefault("corpus_index_updated_at", corpus_updated)

    return IndexStatus(
        status=status,
        message=message,
        model_index_path=str(model_index_path),
        model_index_exists=model_index_exists,
        model_count=model_count,
        model_index_updated=model_updated,
        model_index_stale=model_stale,
        stale_models=stale_models,
        artifact_registry_path=str(artifact_path),
        artifact_registry_exists=artifact_exists,
        artifact_count=artifact_count,
        corpus_index_path=str(corpus_index_path),
        corpus_index_exists=corpus_index_exists,
        corpus_docs=corpus_docs,
        corpus_index_updated=corpus_updated,
        corpus_index_stale=corpus_stale,
        stale_corpus_files=stale_corpus_files,
        details=details,
    )


# ---------------------------------------------------------------------------
# Running jobs and activity
# ---------------------------------------------------------------------------


def _pid_alive(pid: Optional[int]) -> Optional[bool]:
    if pid is None or pid <= 0:
        return None
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return None
    return True


def _parse_progress(data: Mapping[str, Any]) -> Optional[float]:
    for key in ("progress", "fraction", "percent"):
        value = data.get(key)
        if isinstance(value, (int, float)) and not isinstance(value, bool):
            number = float(value)
            if key == "percent" or number > 1.0:
                number /= 100.0
            if 0.0 <= number <= 1.0:
                return number
    current = data.get("step")
    total = data.get("steps") or data.get("max_steps")
    if isinstance(current, (int, float)) and isinstance(total, (int, float)) and total > 0:
        return max(0.0, min(1.0, float(current) / float(total)))
    epoch = data.get("epoch")
    epochs = data.get("epochs")
    if isinstance(epoch, (int, float)) and isinstance(epochs, (int, float)) and epochs > 0:
        return max(0.0, min(1.0, float(epoch) / float(epochs)))
    return None


def _command_tuple(value: Any) -> tuple[str, ...]:
    if isinstance(value, (list, tuple)):
        return tuple(str(item) for item in value)
    if isinstance(value, str) and value.strip():
        import shlex

        try:
            return tuple(shlex.split(value))
        except ValueError:
            return (value,)
    return ()


def _job_from_record(
    data: Mapping[str, Any],
    *,
    path: Path,
    source: str,
    kind_hint: str = "job",
) -> JobStatus:
    ident = str(
        data.get("job_id")
        or data.get("id")
        or data.get("run_id")
        or path.stem
    )
    kind = str(data.get("kind") or data.get("job_type") or data.get("type") or kind_hint)
    raw_status = data.get("status") or data.get("state")
    status = normalize_job_state(raw_status)
    raw_pid = data.get("pid")
    pid: Optional[int] = None
    if isinstance(raw_pid, int) and not isinstance(raw_pid, bool) and raw_pid > 0:
        pid = raw_pid
    elif isinstance(raw_pid, str) and raw_pid.isdigit():
        pid = int(raw_pid)
    alive = _pid_alive(pid) if pid is not None else None
    if status in ACTIVE_JOB_STATES and alive is False:
        status = "stale"
    command = _command_tuple(data.get("command") or data.get("argv") or data.get("cmd"))
    label = str(
        data.get("label")
        or data.get("name")
        or data.get("title")
        or (data.get("command") if isinstance(data.get("command"), str) else "")
        or kind
    )
    started = parse_timestamp(data.get("started_at") or data.get("created_at") or data.get("timestamp"))
    updated = parse_timestamp(data.get("updated_at") or data.get("finished_at") or data.get("ended_at"))
    exit_code = data.get("exit_code", data.get("returncode"))
    if not isinstance(exit_code, int) or isinstance(exit_code, bool):
        exit_code_value: Optional[int] = None
    else:
        exit_code_value = exit_code
    message = str(
        data.get("message")
        or data.get("detail")
        or data.get("error")
        or data.get("stage")
        or ""
    )
    log_path = str(data.get("log_path") or data.get("log") or "")
    return JobStatus(
        id=ident,
        kind=kind,
        label=_truncate_text(label, 80),
        status=status,
        pid=pid,
        command=command,
        started_at=started,
        updated_at=updated,
        progress=_parse_progress(data),
        message=_truncate_text(message, 100),
        exit_code=exit_code_value,
        log_path=log_path,
        record_path=str(path),
        source=source,
        process_alive=alive,
        metadata={
            key: data[key]
            for key in ("run_id", "out", "dataset", "epoch", "epochs", "step", "steps")
            if key in data
        },
    )


def collect_jobs(
    root: str | os.PathLike[str],
    *,
    max_entries: int = 100,
) -> tuple[tuple[JobStatus, ...], tuple[str, ...]]:
    root_path = Path(root).expanduser()
    warnings: list[str] = []
    jobs: dict[str, JobStatus] = {}
    sources = (
        (root_path / ".qwan" / "jobs", "job", "job"),
        (root_path / ".qwan" / "runs", "run", "train"),
    )
    for directory, source, kind_hint in sources:
        if not directory.is_dir():
            continue
        files, walk_warnings, _truncated = _iter_files(
            directory,
            max_depth=1,
            max_entries=max_entries * 2,
        )
        warnings.extend(walk_warnings)
        for path in files:
            if path.suffix.lower() != ".json":
                continue
            data, error = _read_json(path)
            if error:
                warnings.append(error)
                continue
            if not isinstance(data, Mapping):
                continue
            job = _job_from_record(data, path=path, source=source, kind_hint=kind_hint)
            existing = jobs.get(job.id)
            if existing is None or source == "job":
                jobs[job.id] = job
    ordered = sorted(
        jobs.values(),
        key=lambda item: (
            0 if item.is_active else 1,
            -(item.updated_at or item.started_at or 0.0),
            item.id,
        ),
    )
    return tuple(ordered[:max_entries]), tuple(dict.fromkeys(warnings))


def collect_activity(
    root: str | os.PathLike[str],
    *,
    filetree: Sequence[FileNode] = (),
    jobs: Sequence[JobStatus] = (),
    max_entries: int = 40,
) -> tuple[tuple[ActivityEntry, ...], tuple[str, ...]]:
    root_path = Path(root).expanduser()
    warnings: list[str] = []
    entries: list[ActivityEntry] = []

    # Structured activity / audit logs
    for relative in (
        ".qwan/activity.jsonl",
        ".qwan/audit.jsonl",
        ".qwan/activity.log",
        ".qwan/audit/activity.jsonl",
    ):
        path = root_path / relative
        if not path.is_file():
            continue
        try:
            lines = path.read_text(encoding="utf-8", errors="replace").splitlines()
        except OSError as exc:
            warnings.append(f"{path}: {exc}")
            continue
        for line in lines[-120:]:
            line = line.strip()
            if not line:
                continue
            try:
                record = json.loads(line)
            except ValueError:
                continue
            if not isinstance(record, Mapping):
                continue
            timestamp = parse_timestamp(
                record.get("timestamp")
                or record.get("ts")
                or record.get("time")
                or record.get("at")
                or record.get("created_at")
            )
            entries.append(
                ActivityEntry(
                    timestamp=timestamp,
                    kind=str(record.get("kind") or record.get("type") or "activity"),
                    title=_truncate_text(
                        record.get("title")
                        or record.get("message")
                        or record.get("action")
                        or record.get("summary")
                        or "activity",
                        90,
                    ),
                    detail=_truncate_text(
                        record.get("detail") or record.get("description") or "",
                        120,
                    ),
                    path=str(record.get("path") or ""),
                    status=str(record.get("status") or ""),
                )
            )

    # Jobs/runs contribute recent training and job events.
    for job in jobs:
        stamp = job.updated_at or job.started_at
        entries.append(
            ActivityEntry(
                timestamp=stamp,
                kind=job.kind or "job",
                title=_truncate_text(f"{job.label or job.id} · {job.status}", 90),
                detail=job.message,
                path=job.record_path,
                status=job.status,
            )
        )

    # Artifact registry creation events.
    registry_path = root_path / ".qwan" / "artifacts.json"
    if registry_path.is_file():
        data, error = _read_json(registry_path)
        if error:
            warnings.append(error)
        elif isinstance(data, Mapping):
            artifacts = data.get("artifacts")
            records: list[tuple[str, Any]] = []
            if isinstance(artifacts, Mapping):
                records = [(str(key), value) for key, value in artifacts.items()]
            elif isinstance(artifacts, list):
                records = [("", value) for value in artifacts]
            for key, record in records:
                if not isinstance(record, Mapping):
                    continue
                stamp = parse_timestamp(
                    record.get("updated_at")
                    or record.get("created_at")
                    or record.get("modified_at")
                )
                title = str(
                    record.get("name")
                    or record.get("title")
                    or record.get("id")
                    or key
                    or "artifact"
                )
                entries.append(
                    ActivityEntry(
                        timestamp=stamp,
                        kind="artifact",
                        title=_truncate_text(f"Artifact {title}", 90),
                        detail=str(record.get("status") or record.get("kind") or ""),
                        path=str(record.get("path") or record.get("file") or ""),
                        status=str(record.get("status") or ""),
                    )
                )

    # Recent modified files in the filetree.
    recent_files: list[FileNode] = []
    for node in iter_file_nodes(filetree):
        if node.kind != "file":
            continue
        if node.rel_path.startswith(".qwan/") and node.name.endswith((".json", ".jsonl")):
            # Avoid duplicating job/activity files with their structured entries.
            continue
        recent_files.append(node)
    recent_files.sort(key=lambda item: (-item.modified, item.rel_path))
    for node in recent_files[:12]:
        if node.modified <= 0:
            continue
        entries.append(
            ActivityEntry(
                timestamp=node.modified,
                kind="file",
                title=_truncate_text(f"Modified {node.rel_path}", 90),
                detail=f"{node.size} bytes" if node.size is not None else "",
                path=node.path,
                status="",
            )
        )

    # Stable sort: newest first, entries without timestamp last.
    entries.sort(key=lambda item: (item.timestamp is None, -(item.timestamp or 0.0), item.title, item.path))
    deduped: list[ActivityEntry] = []
    seen_keys: set[tuple[Any, ...]] = set()
    for item in entries:
        key = (item.kind, item.title, item.path, item.status)
        if key in seen_keys:
            continue
        seen_keys.add(key)
        deduped.append(item)
        if len(deduped) >= max_entries:
            break
    return tuple(deduped), tuple(dict.fromkeys(warnings))


# ---------------------------------------------------------------------------
# Snapshot assembly
# ---------------------------------------------------------------------------


def build_project_snapshot(
    root: Optional[str | os.PathLike[str]] = None,
    *,
    start: Optional[str | os.PathLike[str]] = None,
    explicit: Optional[str | os.PathLike[str]] = None,
    env: Optional[Mapping[str, str]] = None,
    config_path: Optional[str | os.PathLike[str]] = None,
    schema: Optional[dict[str, Any]] = None,
    max_tree_depth: int = 4,
    max_tree_entries: int = 800,
    max_models: int = 400,
    max_adapters: int = 200,
    max_traces: int = 100,
    max_jobs: int = 100,
    max_activity: int = 40,
) -> ProjectSnapshot:
    """Discover a project and gather the complete home-view snapshot."""

    now = time.time()
    if root not in (None, ""):
        discovered = discover_project_root(explicit=root, env=env)
    else:
        discovered = discover_project_root(start=start, explicit=explicit, env=env)
    errors: list[str] = list(discovered.errors)
    warnings: list[str] = list(discovered.warnings)
    if discovered.status in (ProjectStatus.MISSING.value, ProjectStatus.ERROR.value) and not Path(discovered.root).is_dir():
        return ProjectSnapshot(
            root=discovered.root,
            status=discovered.status,
            initialized=False,
            explicit_root=discovered.explicit,
            marker=discovered.marker,
            config_path=discovered.config_path,
            config_format=discovered.config_format,
            snapshot_time=now,
            config=ConfigSummary(path=discovered.config_path or discovered.root, exists=False),
            warnings=tuple(dict.fromkeys(warnings)),
            errors=tuple(dict.fromkeys(errors)),
        )
    root_path = Path(discovered.root)

    # Filetree
    filetree, tree_truncated, tree_warnings = build_filetree(
        root_path,
        max_depth=max_tree_depth,
        max_entries=max_tree_entries,
    )
    warnings.extend(tree_warnings)
    file_count, dir_count = flatten_tree_count(filetree)

    # Configuration summary (qwan.json preferred, legacy TOML fallback)
    effective_config_path = config_path or discovered.config_path or None
    try:
        _document, summary = load_project_config(
            root_path,
            path=effective_config_path,
            schema=schema,
        )
    except Exception as exc:  # noqa: BLE001 - discovery boundary must degrade
        summary = ConfigSummary(
            path=str(effective_config_path or root_path / DEFAULT_PROJECT_CONFIG),
            exists=bool(effective_config_path),
            format="json" if str(effective_config_path or "").endswith(".json") else "none",
            valid=False,
            error=str(exc),
            errors=(str(exc),),
            editable=True,
        )
    if summary.errors:
        errors.extend(summary.errors)
    warnings.extend(summary.warnings)
    deps = dependency_values(summary)

    status = discovered.status
    if status == ProjectStatus.READY.value and not summary.valid:
        status = ProjectStatus.ERROR.value
    if discovered.status == ProjectStatus.UNINITIALIZED.value and summary.exists and not summary.valid:
        status = ProjectStatus.ERROR.value

    # Data panels
    corpus = collect_corpus_stats(root_path, deps)
    models, model_warnings = collect_models(root_path, deps, max_entries=max_models)
    adapters, adapter_warnings = collect_adapters(root_path, deps, max_entries=max_adapters)
    traces, trace_warnings = collect_traces(root_path, deps, max_entries=max_traces)
    index = collect_index_status(root_path, deps, models=models, corpus=corpus)
    jobs, job_warnings = collect_jobs(root_path, max_entries=max_jobs)
    activity, activity_warnings = collect_activity(
        root_path,
        filetree=filetree,
        jobs=jobs,
        max_entries=max_activity,
    )
    for extra in (
        corpus.errors,
        model_warnings,
        adapter_warnings,
        trace_warnings,
        job_warnings,
        activity_warnings,
    ):
        warnings.extend(extra)

    name = summary.name or root_path.name or discovered.root
    return ProjectSnapshot(
        root=str(root_path),
        status=status,
        initialized=discovered.initialized,
        explicit_root=discovered.explicit,
        marker=discovered.marker,
        config_path=summary.path if summary.exists else (discovered.config_path or str(root_path / DEFAULT_PROJECT_CONFIG)),
        config_format=summary.format if summary.exists else discovered.config_format,
        name=name,
        snapshot_time=now,
        filetree=filetree,
        file_count=file_count,
        dir_count=dir_count,
        filetree_truncated=tree_truncated,
        config=summary,
        corpus=corpus,
        models=models,
        adapters=adapters,
        traces=traces,
        index=index,
        jobs=jobs,
        activity=activity,
        warnings=tuple(dict.fromkeys(warnings)),
        errors=tuple(dict.fromkeys(errors)),
    )


__all__ = [
    "build_filetree",
    "build_project_snapshot",
    "collect_activity",
    "collect_adapters",
    "collect_corpus_stats",
    "collect_index_status",
    "collect_jobs",
    "collect_models",
    "collect_traces",
    "discover_project_root",
    "find_file_node",
    "iter_file_nodes",
]

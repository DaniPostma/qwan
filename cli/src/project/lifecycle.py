"""Opening, reopening, discovery, validation, and migration of QWAN projects."""

from __future__ import annotations

import copy
import json
from dataclasses import dataclass, field, replace
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Sequence, Tuple

from .create import serialize_qwan_json, tool_version
from .errors import (
    MigrationError,
    PathNotFoundError,
    ProjectConflictError,
    ProjectError,
    ProjectIOError,
    ProjectNotFoundError,
    UnsupportedSchemaVersionError,
    ValidationError,
)
from .io import atomic_write_text, read_text_file
from .layout import (
    METADATA_FILE,
    PROJECT_FILE,
    ProjectPaths,
    discover_projects as _discover_projects,
    find_project_root,
    has_project_marker,
    missing_layout_directories,
    resolve_project_paths,
)
from .templates import TEMPLATE_IDS
from .schema import (
    CURRENT_SCHEMA_VERSION,
    SUPPORTED_SCHEMA_VERSIONS,
    KnobDiff,
    SettingsSchema,
    ValidationIssue,
    deep_get,
    deep_set,
    load_schema,
)

METADATA_FORMAT = "qwan.project-metadata/1"


@dataclass
class Project:
    """An opened, validated QWAN project."""

    root: Path
    config_path: Path
    config: Dict[str, Any]
    schema: SettingsSchema
    schema_version: str
    template: Optional[str] = None
    metadata: Dict[str, Any] = field(default_factory=dict)
    diffs: List[KnobDiff] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    missing_dirs: List[str] = field(default_factory=list)
    needs_migration: bool = False
    migrated_from: Optional[str] = None

    @property
    def name(self) -> str:
        value = deep_get(self.config, "project.identity.name", "")
        return str(value or self.root.name or "qwan-project")

    @property
    def slug(self) -> str:
        value = deep_get(self.config, "project.identity.slug", "")
        return str(value or self.name)

    @property
    def description(self) -> str:
        return str(deep_get(self.config, "project.identity.description", ""))

    @property
    def paths(self) -> ProjectPaths:
        return resolve_project_paths(self.root, self.config)

    def validate(self) -> List[ValidationIssue]:
        issues = list(self.schema.validate(self.config))
        version = deep_get(self.config, "project.identity.schema_version")
        if version is not None and version not in SUPPORTED_SCHEMA_VERSIONS:
            issues.append(
                ValidationIssue(
                    "project.identity.schema_version",
                    "E_SCHEMA_VERSION",
                    f"unsupported schema version {version!r}",
                )
            )
        issues.extend(_layout_issues(self))
        return issues

    def to_dict(
        self,
        *,
        include_config: bool = False,
        include_diffs: bool = False,
        include_metadata: bool = False,
    ) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "root": self.root.as_posix(),
            "config_path": self.config_path.as_posix(),
            "name": self.name,
            "slug": self.slug,
            "description": self.description,
            "schema_version": self.schema_version,
            "latest_schema_version": CURRENT_SCHEMA_VERSION,
            "template": self.template,
            "needs_migration": self.needs_migration,
            "missing_dirs": list(self.missing_dirs),
            "paths": self.paths.as_dict(),
            "warnings": list(self.warnings),
            "schema_source": (
                self.schema.source.as_posix() if self.schema.source is not None else None
            ),
            "schema_fallback": self.schema.using_fallback,
        }
        if self.migrated_from is not None:
            data["migrated_from"] = self.migrated_from
        if include_diffs:
            data["knob_diff_count"] = len(self.diffs)
            data["knob_diffs"] = [diff.to_dict() for diff in self.diffs]
        if include_config:
            data["config"] = self.config
        if include_metadata:
            data["metadata"] = self.metadata
        return data

    def migrate(self, *, write: bool = True) -> "Project":
        """Upgrade this project's qwan.json to the current schema version."""
        migrated_config, steps = migrate_config(self.config, self.schema)
        if not steps:
            return self
        if write:
            text = serialize_qwan_json(migrated_config)
            fsync = bool(
                deep_get(migrated_config, "io.safety.fsync_on_write", True)
            )
            atomic_write_text(self.config_path, text, fsync=fsync)
            metadata = dict(self.metadata)
            metadata["schema_version"] = deep_get(
                migrated_config, "project.identity.schema_version", CURRENT_SCHEMA_VERSION
            )
            metadata_path = self.root / METADATA_FILE
            if metadata_path.is_file():
                try:
                    metadata_path_text = (
                        json.dumps(metadata, ensure_ascii=False, indent=2, sort_keys=True) + "\n"
                    )
                    atomic_write_text(metadata_path, metadata_path_text, fsync=fsync)
                except ProjectError:
                    pass
        return Project(
            root=self.root,
            config_path=self.config_path,
            config=migrated_config,
            schema=self.schema,
            schema_version=str(
                deep_get(migrated_config, "project.identity.schema_version", CURRENT_SCHEMA_VERSION)
            ),
            template=self.template,
            metadata=self.metadata,
            diffs=self.schema.diff_from_defaults(migrated_config),
            warnings=list(self.warnings) + [f"migrated: {step}" for step in steps],
            missing_dirs=list(self.missing_dirs),
            needs_migration=False,
            migrated_from=self.schema_version,
        )


def _layout_issues(project: Project) -> List[ValidationIssue]:
    issues: List[ValidationIssue] = []
    workspace = deep_get(project.config, "project.workspace", {})
    if isinstance(workspace, Mapping):
        for key in ("data_dir", "models_dir", "artifacts_dir", "cache_dir", "temp_dir"):
            value = workspace.get(key)
            if not isinstance(value, str) or not value:
                continue
            candidate = Path(value)
            if candidate.is_absolute():
                if not bool(deep_get(project.config, "project.governance.allow_absolute_paths", False)):
                    issues.append(
                        ValidationIssue(
                            f"project.workspace.{key}",
                            "E_ABSOLUTE_PATH",
                            "absolute workspace paths require project.governance.allow_absolute_paths",
                        )
                    )
        for key in ("data_dir", "models_dir"):
            value = workspace.get(key)
            if isinstance(value, str) and (
                ".." in Path(value).parts
                or Path(value).is_absolute()
                or Path(value).as_posix() == "."
            ):
                issues.append(
                    ValidationIssue(
                        f"project.workspace.{key}",
                        "E_PATH_ESCAPE",
                        "workspace directory must name a subdirectory inside the project root",
                    )
                )
    return issues


def _reject_duplicate_keys(pairs: Sequence[Tuple[str, Any]]) -> Dict[str, Any]:
    result: Dict[str, Any] = {}
    for key, value in pairs:
        if key in result:
            raise ValueError(f"duplicate object key '{key}'")
        result[key] = value
    return result


def parse_qwan_json(text: str, *, source: Optional[Path] = None) -> Dict[str, Any]:
    try:
        document = json.loads(text, object_pairs_hook=_reject_duplicate_keys)
    except json.JSONDecodeError as exc:
        location = f" in {source}" if source is not None else ""
        raise ValidationError(
            f"invalid JSON in qwan.json{location}: line {exc.lineno} column {exc.colno}: {exc.msg}",
            issues=[f"line {exc.lineno} column {exc.colno}: {exc.msg}"],
        ) from exc
    except ValueError as exc:
        raise ValidationError(f"invalid qwan.json: {exc}", issues=[str(exc)]) from exc
    if not isinstance(document, dict):
        raise ValidationError(
            "qwan.json must contain a JSON object at the top level",
            issues=["top-level value must be an object"],
        )
    return document


def _config_version(config: Mapping[str, Any]) -> str:
    value = deep_get(config, "project.identity.schema_version", None)
    if value is None:
        return "2.0.0"
    return str(value)


def _version_key(version: str) -> Tuple[int, int, int]:
    parts = version.split(".")
    if len(parts) != 3 or not all(part.isdigit() for part in parts):
        raise UnsupportedSchemaVersionError(
            f"invalid schema version '{version}' in qwan.json",
            hint=f"supported schema versions: {', '.join(SUPPORTED_SCHEMA_VERSIONS)}",
        )
    return int(parts[0]), int(parts[1]), int(parts[2])


def migrate_config(
    config: Mapping[str, Any],
    schema: SettingsSchema,
    *,
    target: str = CURRENT_SCHEMA_VERSION,
) -> Tuple[Dict[str, Any], List[str]]:
    """Return ``(migrated_config, steps)`` for a project configuration.

    Migration is intentionally conservative: it validates the version, fills
    missing knobs from the current schema defaults, bumps the schema version,
    and increments ``project.lineage.revision``. Unknown or invalid keys are
    rejected rather than silently discarded.
    """
    current = _config_version(config)
    steps: List[str] = []
    if current not in SUPPORTED_SCHEMA_VERSIONS:
        if _version_key(current) > _version_key(CURRENT_SCHEMA_VERSION):
            raise UnsupportedSchemaVersionError(
                f"qwan.json schema version {current} is newer than this CLI supports ({CURRENT_SCHEMA_VERSION})",
                hint="upgrade QWAN to open this project",
            )
        raise UnsupportedSchemaVersionError(
            f"unsupported qwan.json schema version '{current}'",
            hint=f"supported schema versions: {', '.join(SUPPORTED_SCHEMA_VERSIONS)}",
        )
    if target not in SUPPORTED_SCHEMA_VERSIONS:
        raise MigrationError(f"unsupported migration target '{target}'")
    current_key = _version_key(current)
    target_key = _version_key(target)
    if current_key > target_key:
        raise MigrationError(
            f"cannot downgrade qwan.json schema version from {current} to {target}"
        )

    result = copy.deepcopy(dict(config))
    if current_key < target_key:
        if "project" not in result or not isinstance(result["project"], dict):
            result["project"] = {}
        identity = result["project"].setdefault("identity", {})
        if not isinstance(identity, dict):
            raise MigrationError("project.identity must be an object", issues=["project.identity"])
        # Validate the pre-migration document shape against the current schema
        # after applying defaults; unknown keys are still rejected below.
        merged = schema.defaults()
        _merge_mapping(merged, result)
        # Verify all explicitly provided keys exist / validate before claiming success.
        result = merged
        identity = result["project"]["identity"]
        identity["schema_version"] = target
        lineage = result["project"].get("lineage")
        if isinstance(lineage, dict) and isinstance(lineage.get("revision"), int):
            if lineage["revision"] < 1000000:
                lineage["revision"] += 1
        steps.append(f"schema {current} -> {target}")
        steps.append("filled missing knobs from current schema defaults")
    elif deep_get(result, "project.identity.schema_version") is None:
        result.setdefault("project", {}).setdefault("identity", {})["schema_version"] = current
        steps.append(f"recorded implicit schema version {current}")

    issues = schema.validate(result)
    if issues:
        raise MigrationError(
            f"qwan.json cannot be migrated to schema {target}: {len(issues)} validation issue(s)",
            issues=[issue.format() for issue in issues[:20]],
        )
    if current_key == target_key and current != target:
        result.setdefault("project", {}).setdefault("identity", {})["schema_version"] = target
        steps.append(f"schema {current} -> {target}")
    return result, steps


def _merge_mapping(base: Dict[str, Any], override: Mapping[str, Any]) -> None:
    for key, value in override.items():
        existing = base.get(key)
        if isinstance(existing, dict) and isinstance(value, Mapping):
            _merge_mapping(existing, value)
        else:
            base[key] = copy.deepcopy(value)


def load_project_metadata(root: Path) -> Tuple[Dict[str, Any], List[str]]:
    metadata_path = Path(root) / METADATA_FILE
    warnings: List[str] = []
    if not metadata_path.is_file():
        return {}, warnings
    try:
        raw = metadata_path.read_text(encoding="utf-8")
        data = json.loads(raw)
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        warnings.append(f"ignored unreadable project metadata {metadata_path}: {exc}")
        return {}, warnings
    if not isinstance(data, dict):
        warnings.append(f"ignored project metadata {metadata_path}: expected a JSON object")
        return {}, warnings
    return data, warnings


def _resolve_open_root(
    path: Optional[str],
    *,
    cwd: Optional[str],
    exact: bool,
) -> Path:
    base = Path(cwd).expanduser().resolve() if cwd is not None else Path.cwd().resolve()
    if path is None or str(path).strip() == "":
        found = find_project_root(base)
        if found is None:
            raise ProjectNotFoundError(
                f"no QWAN project found from {base} upward",
                hint="run 'qwan wizard' to create a project or pass --project PATH",
            )
        return found
    candidate = Path(str(path)).expanduser()
    if not candidate.is_absolute():
        candidate = base / candidate
    candidate = candidate.resolve(strict=False)
    if not candidate.exists():
        raise PathNotFoundError(
            f"project path does not exist: {candidate}",
            hint="create it with 'qwan wizard PATH'",
        )
    if candidate.is_file():
        if candidate.name != PROJECT_FILE:
            raise ProjectNotFoundError(
                f"not a QWAN project file: {candidate}",
                hint="point at a project directory or its qwan.json",
            )
        return candidate.parent
    if has_project_marker(candidate):
        return candidate
    if not exact:
        found = find_project_root(candidate)
        if found is not None:
            return found
    raise ProjectNotFoundError(
        f"no {PROJECT_FILE} found in {candidate}",
        hint="run 'qwan wizard' to initialize this directory",
    )


def open_project(
    path: Optional[str] = None,
    *,
    cwd: Optional[str] = None,
    schema_path: Optional[str] = None,
    migrate: bool = False,
    exact: bool = False,
) -> Project:
    """Open an existing project, validate it, and optionally migrate it."""
    root = _resolve_open_root(path, cwd=cwd, exact=exact)
    config_path = root / PROJECT_FILE
    if not config_path.is_file():
        raise ProjectNotFoundError(
            f"no {PROJECT_FILE} found in {root}",
            hint="run 'qwan wizard' to initialize this directory",
        )
    schema = load_schema(
        explicit=Path(schema_path) if schema_path else None,
        start=root,
    )
    text = read_text_file(config_path)
    config = parse_qwan_json(text, source=config_path)
    version = _config_version(config)
    if version not in SUPPORTED_SCHEMA_VERSIONS:
        try:
            newer = _version_key(version) > _version_key(CURRENT_SCHEMA_VERSION)
        except UnsupportedSchemaVersionError:
            newer = False
        raise UnsupportedSchemaVersionError(
            (
                f"qwan.json schema version {version} is newer than supported ({CURRENT_SCHEMA_VERSION})"
                if newer
                else f"unsupported qwan.json schema version '{version}'"
            ),
            hint=f"supported schema versions: {', '.join(SUPPORTED_SCHEMA_VERSIONS)}",
        )
    metadata, warnings = load_project_metadata(root)
    template = metadata.get("template") if isinstance(metadata.get("template"), str) else None
    if template is None:
        tags = deep_get(config, "project.lineage.tags", [])
        if isinstance(tags, list):
            template = next(
                (tag for tag in tags if isinstance(tag, str) and tag in TEMPLATE_IDS),
                None,
            )
    needs_migration = _version_key(version) < _version_key(CURRENT_SCHEMA_VERSION)
    migrated_from: Optional[str] = None

    project = Project(
        root=root,
        config_path=config_path,
        config=config,
        schema=schema,
        schema_version=version,
        template=template,
        metadata=metadata,
        diffs=schema.diff_from_defaults(config),
        warnings=warnings,
        missing_dirs=missing_layout_directories(resolve_project_paths(root, config)),
        needs_migration=needs_migration,
    )
    if schema.using_fallback:
        project.warnings.append(
            "schema/qwan.schema.json was not found; used the built-in fallback schema"
        )

    issues = project.validate()
    if issues:
        raise ValidationError(
            f"qwan.json in {root} failed validation ({len(issues)} issue"
            + ("s" if len(issues) != 1 else "")
            + ")",
            issues=[issue.format() for issue in issues[:20]],
            detail="\n".join(issue.format() for issue in issues),
        )
    if not config_path.exists():
        raise ProjectNotFoundError(f"qwan.json missing in {root}")

    if migrate and needs_migration:
        project = project.migrate(write=True)
    elif needs_migration:
        project.warnings.append(
            f"project schema {version} is older than current {CURRENT_SCHEMA_VERSION}; "
            "reopen with --migrate to upgrade qwan.json"
        )
    if project.missing_dirs:
        project.warnings.append(
            "standard project folders are missing: " + ", ".join(project.missing_dirs)
        )
    return project


def reopen_project(
    path: Optional[str] = None,
    *,
    cwd: Optional[str] = None,
    schema_path: Optional[str] = None,
    migrate: bool = False,
    exact: bool = False,
) -> Project:
    """Alias for :func:`open_project` used by reopen flows."""
    return open_project(
        path,
        cwd=cwd,
        schema_path=schema_path,
        migrate=migrate,
        exact=exact,
    )


def discover_project(
    start: Optional[str] = None,
    *,
    cwd: Optional[str] = None,
    schema_path: Optional[str] = None,
    migrate: bool = False,
) -> Optional[Project]:
    """Return the nearest opened project, or ``None`` when not initialized."""
    base = Path(start).expanduser() if start is not None else (
        Path(cwd).expanduser() if cwd is not None else Path.cwd()
    )
    root = find_project_root(base)
    if root is None:
        return None
    return open_project(
        str(root),
        cwd=cwd,
        schema_path=schema_path,
        migrate=migrate,
        exact=True,
    )


def discover_project_roots(
    base: Optional[str] = None,
    *,
    max_depth: int = 3,
    skip_hidden: bool = True,
) -> List[Path]:
    root = Path(base).expanduser() if base is not None else None
    return _discover_projects(root, max_depth=max_depth, skip_hidden=skip_hidden)


def invalidate_layout_dirs(project: Project) -> List[str]:
    """Return the project's missing standard directories (no writes)."""
    return missing_layout_directories(project.paths)


def repair_layout_dirs(project: Project) -> List[str]:
    """Create any missing standard project folders; returns relative paths made."""
    paths = project.paths
    candidates = [
        paths.corpus_dir,
        paths.models_dir,
        paths.adapters_dir,
        paths.traces_dir,
        paths.indexes_dir,
        paths.logs_dir,
    ]
    # Preflight every target so a conflict does not leave a partial repair.
    for directory in candidates:
        try:
            rel = directory.relative_to(project.root)
        except ValueError as exc:
            raise ValidationError(
                f"project folder escapes project root: {directory}",
                issues=[f"{directory}: outside {project.root}"],
            ) from exc
        probe = project.root
        for part in rel.parts:
            probe = probe / part
            if probe.is_symlink():
                raise ProjectConflictError(
                    f"refusing to repair through symlinked folder '{rel.as_posix()}'",
                    hint="remove the symlink and retry",
                )
        if directory.exists() and not directory.is_dir():
            raise ProjectConflictError(
                f"expected directory at {directory}, found a file"
            )
    created: List[str] = []
    for directory in candidates:
        if not directory.exists():
            directory.mkdir(parents=True, exist_ok=True)
            try:
                created.append(directory.relative_to(project.root).as_posix())
            except ValueError:
                created.append(str(directory))
    project.missing_dirs = missing_layout_directories(paths)
    return created

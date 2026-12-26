"""Project planning and atomic creation for the QWAN first-open flow."""

from __future__ import annotations

import copy
import json
import os
import re
import stat
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from .errors import (
    ProjectConflictError,
    ProjectError,
    ProjectIOError,
    ProjectPermissionError,
    UsageError,
    ValidationError,
)
from .io import atomic_write_text, ensure_directory, is_within, validate_relative_path
from .layout import (
    METADATA_DIR,
    METADATA_FILE,
    PROJECT_FILE,
    README_FILE,
    layout_directories,
    resolve_project_paths,
)
from .schema import (
    CURRENT_SCHEMA_VERSION,
    KnobDiff,
    SettingsSchema,
    ValidationIssue,
    load_schema,
)
from .templates import (
    LAYOUT_DIRECTORIES,
    TemplateInfo,
    get_template,
    normalize_template,
)

METADATA_FORMAT = "qwan.project-metadata/1"
_SLUG_CHARS = re.compile(r"[^a-z0-9._-]+")
_MULTI_DASH = re.compile(r"-{2,}")


@dataclass(frozen=True)
class ProjectCreationOptions:
    """Inputs for planning or creating a project."""

    path: Optional[str] = None
    name: Optional[str] = None
    template: str = "chat"
    description: Optional[str] = None
    author: Optional[str] = None
    license: Optional[str] = None
    force: bool = False
    dry_run: bool = False
    include_readme: bool = True
    include_metadata: bool = True
    knob_overrides: Mapping[str, Any] = field(default_factory=dict)
    schema_path: Optional[str] = None
    cwd: Optional[str] = None


@dataclass(frozen=True)
class PlannedFile:
    path: str
    action: str  # create | overwrite
    content: str
    size_bytes: int

    def to_dict(self, *, include_content: bool = False) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "path": self.path,
            "action": self.action,
            "size_bytes": self.size_bytes,
        }
        if include_content:
            data["content"] = self.content
        return data


@dataclass(frozen=True)
class PlannedDirectory:
    path: str
    action: str  # create | exists

    def to_dict(self) -> Dict[str, str]:
        return {"path": self.path, "action": self.action}


@dataclass(frozen=True)
class ProjectPlan:
    root: Path
    name: str
    slug: str
    template: TemplateInfo
    config: Dict[str, Any]
    qwan_json_text: str
    files: Tuple[PlannedFile, ...]
    directories: Tuple[PlannedDirectory, ...]
    diffs: Tuple[KnobDiff, ...]
    template_diffs: Tuple[KnobDiff, ...]
    readme_path: Optional[str]
    metadata_path: Optional[str]
    root_action: str
    initialized: bool
    non_empty: bool
    dry_run: bool
    warnings: Tuple[str, ...] = ()

    def to_dict(self, *, include_content: bool = False) -> Dict[str, Any]:
        return {
            "root": self.root.as_posix(),
            "name": self.name,
            "slug": self.slug,
            "template": self.template.id,
            "template_title": self.template.title,
            "root_action": self.root_action,
            "initialized": self.initialized,
            "non_empty": self.non_empty,
            "dry_run": self.dry_run,
            "files": [item.to_dict(include_content=include_content) for item in self.files],
            "directories": [item.to_dict() for item in self.directories],
            "knob_diffs": [diff.to_dict() for diff in self.diffs],
            "template_knob_diffs": [diff.to_dict() for diff in self.template_diffs],
            "warnings": list(self.warnings),
            "qwan_json": self.config,
        }


@dataclass(frozen=True)
class CreationResult:
    ok: bool
    dry_run: bool
    root: Path
    name: str
    slug: str
    template: str
    config: Dict[str, Any]
    files: Tuple[PlannedFile, ...]
    created_files: Tuple[str, ...]
    overwritten_files: Tuple[str, ...]
    created_dirs: Tuple[str, ...]
    skipped: Tuple[str, ...]
    diffs: Tuple[KnobDiff, ...]
    template_diffs: Tuple[KnobDiff, ...]
    warnings: Tuple[str, ...] = ()
    errors: Tuple[str, ...] = ()

    def to_dict(self, *, include_content: bool = False) -> Dict[str, Any]:
        return {
            "ok": self.ok,
            "dry_run": self.dry_run,
            "root": self.root.as_posix(),
            "name": self.name,
            "slug": self.slug,
            "template": self.template,
            "config_path": (self.root / PROJECT_FILE).as_posix(),
            "files": [
                {
                    "path": item.path,
                    "action": item.action,
                    "size_bytes": item.size_bytes,
                    **({"content": item.content} if include_content else {}),
                }
                for item in self.files
            ],
            "created_files": list(self.created_files),
            "overwritten_files": list(self.overwritten_files),
            "created_dirs": list(self.created_dirs),
            "skipped": list(self.skipped),
            "knob_diff_count": len(self.diffs),
            "knob_diffs": [diff.to_dict() for diff in self.diffs],
            "template_knob_diffs": [diff.to_dict() for diff in self.template_diffs],
            "warnings": list(self.warnings),
            "errors": list(self.errors),
        }


def _find_repo_version(schema: SettingsSchema) -> str:
    candidates: List[Path] = []
    if schema.source is not None:
        candidates.extend([schema.source.parent.parent / "VERSION", schema.source.parent / "VERSION"])
    here = Path(__file__).resolve()
    for parent in here.parents:
        candidates.append(parent / "VERSION")
    for candidate in candidates:
        try:
            if candidate.is_file():
                value = candidate.read_text(encoding="utf-8").strip()
                if value:
                    return value
        except OSError:
            continue
    return "2.0.0"


def tool_version(schema: Optional[SettingsSchema] = None) -> str:
    return _find_repo_version(schema or load_schema())


def validate_project_name(value: Optional[str]) -> str:
    if value is None:
        return "qwan-project"
    name = str(value).strip()
    if not name:
        raise UsageError("project name must not be empty", code="E_PROJECT_NAME")
    if len(name) > 128:
        raise UsageError("project name must be at most 128 characters", code="E_PROJECT_NAME")
    if any(ch in name for ch in ("\n", "\r", "\x00")):
        raise UsageError("project name must not contain control characters", code="E_PROJECT_NAME")
    return name


def derive_slug(name: str) -> str:
    candidate = name.strip().lower()
    candidate = candidate.replace(" ", "-")
    candidate = _SLUG_CHARS.sub("-", candidate)
    candidate = _MULTI_DASH.sub("-", candidate).strip("-._")
    if not candidate:
        candidate = "qwan-project"
    if len(candidate) > 64:
        candidate = candidate[:64].rstrip("-._")
    if not candidate:
        candidate = "qwan-project"
    return candidate


def _resolve_root(options: ProjectCreationOptions) -> Path:
    cwd = Path(options.cwd).expanduser() if options.cwd is not None else Path.cwd()
    cwd = cwd.resolve(strict=False)
    raw = options.path
    if raw is None or str(raw).strip() == "":
        return cwd
    candidate = Path(str(raw)).expanduser()
    if not candidate.is_absolute():
        candidate = cwd / candidate
    return candidate.resolve(strict=False)


def _resolve_name(options: ProjectCreationOptions, root: Path) -> str:
    if options.name is not None and str(options.name).strip():
        return validate_project_name(options.name)
    if options.path is not None and str(options.path).strip() not in ("", "."):
        candidate = root.name or "qwan-project"
        return validate_project_name(candidate)
    candidate = root.name or "qwan-project"
    return validate_project_name(candidate)


def _resolve_description(options: ProjectCreationOptions, template: TemplateInfo) -> str:
    if options.description is not None:
        text = str(options.description).strip()
    else:
        text = f"Local QWAN project ({template.id}) — {template.readme_summary}"
    if len(text) > 1024:
        raise UsageError(
            "project description must be at most 1024 characters",
            code="E_DESCRIPTION",
        )
    return text


def _validate_license(schema: SettingsSchema, value: Optional[str]) -> str:
    spec = schema.knobs.get("project.identity.license")
    allowed = list(spec.enum) if spec is not None and spec.enum else [
        "MIT",
        "Apache-2.0",
        "BSD-3-Clause",
        "GPL-3.0-only",
        "proprietary",
    ]
    chosen = value if value is not None else (spec.default if spec is not None else "MIT")
    if chosen not in allowed:
        raise UsageError(
            f"unknown license '{chosen}'",
            hint="choose one of: " + ", ".join(allowed),
            code="E_LICENSE",
        )
    return str(chosen)


def build_config(
    *,
    schema: SettingsSchema,
    name: str,
    slug: str,
    description: str,
    author: Optional[str],
    license_name: str,
    template: TemplateInfo,
    knob_overrides: Optional[Mapping[str, Any]] = None,
    schema_version: Optional[str] = None,
) -> Tuple[Dict[str, Any], Tuple[KnobDiff, ...], Tuple[KnobDiff, ...]]:
    """Build a schema-valid qwan.json document from defaults + template diff."""
    defaults = schema.defaults()
    version = schema_version or CURRENT_SCHEMA_VERSION
    base_workspace = {
        "project.workspace.root": ".",
        "project.workspace.data_dir": "corpus",
        "project.workspace.models_dir": "models",
    }
    identity = {
        "project.identity.schema_version": version,
        "project.identity.name": name,
        "project.identity.slug": slug,
        "project.identity.description": description,
        "project.identity.license": license_name,
        "project.lineage.created_with": f"qwan {tool_version(schema)}",
        "project.lineage.tags": ["local", template.id],
    }
    changes: Dict[str, Any] = {}
    for mapping in (identity, base_workspace, template.knob_dict(), dict(knob_overrides or {})):
        for path, value in mapping.items():
            if path not in schema.knobs:
                raise ValidationError(
                    f"unknown schema knob '{path}'",
                    issues=[f"{path}: unknown schema knob"],
                    hint="knob paths must match schema/qwan.schema.json",
                )
            changes[path] = copy.deepcopy(value)
    if author is not None:
        changes["project.identity.author"] = str(author)[:256]

    config = schema.apply_knobs(defaults, changes, strict=True)
    # Tag lineage deterministically with the chosen template and local default.
    schema.validate_or_raise(config)
    _validate_workspace_layout(config)

    template_vs_defaults: Dict[str, Any] = {}
    for path, value in template.knob_dict().items():
        template_vs_defaults[path] = value
    template_diffs = tuple(schema.diff(defaults, schema.apply_knobs(defaults, template_vs_defaults)))
    diffs = tuple(schema.diff_from_defaults(config))
    return config, diffs, template_diffs


def _validate_workspace_layout(config: Mapping[str, Any]) -> None:
    """Refuse workspace directory overrides that would escape or alias the root."""
    workspace = config.get("project", {}).get("workspace", {}) if isinstance(config.get("project"), Mapping) else {}
    if not isinstance(workspace, Mapping):
        return
    issues: List[str] = []
    for key in ("data_dir", "models_dir"):
        value = workspace.get(key)
        if not isinstance(value, str) or not value:
            continue
        try:
            rel = validate_relative_path(value)
        except ValidationError:
            issues.append(f"project.workspace.{key}: must be a relative path inside the project root")
            continue
        if rel.as_posix() in ("", "."):
            issues.append(f"project.workspace.{key}: must name a subdirectory below the project root")
    if issues:
        raise ValidationError(
            "unsafe project workspace directory",
            issues=issues,
            hint="use a relative directory such as corpus, models, data, or model-banks",
        )


def serialize_qwan_json(config: Mapping[str, Any]) -> str:
    formats = config.get("io", {}).get("formats", {}) if isinstance(config.get("io"), Mapping) else {}
    indent = formats.get("json_indent", 2)
    sort_keys = bool(formats.get("json_sort_keys", True))
    if not isinstance(indent, int) or indent < 0:
        indent = 2
    if indent == 0:
        text = json.dumps(
            config,
            ensure_ascii=False,
            sort_keys=sort_keys,
            separators=(",", ":"),
        )
    else:
        text = json.dumps(
            config,
            ensure_ascii=False,
            sort_keys=sort_keys,
            indent=indent,
        )
    return text + "\n"


def render_readme(
    *,
    name: str,
    description: str,
    template: TemplateInfo,
    author: str,
    license_name: str,
    diffs: Sequence[KnobDiff],
) -> str:
    lines: List[str] = [
        f"# {name}",
        "",
        description,
        "",
        f"- Template: `{template.id}` ({template.title})",
        f"- Author: {author}",
        f"- License: {license_name}",
        "- Configuration: `qwan.json` (generated from `schema/qwan.schema.json` defaults)",
        f"- Tuned knobs: {len(diffs)}",
        "",
        "## Project layout",
        "",
        "```text",
        f"{name}/",
        "├── qwan.json          # project settings (schema-validated)",
        "├── README.md          # this file",
        "├── corpus/            # local text/data corpus",
        "├── models/            # model specs, compiled banks, checkpoints",
        "├── adapters/          # LoRA/adapter manifests and weights",
        "├── traces/            # saved reasoning/tool traces",
        "├── indexes/           # retrieval indexes built from corpus/",
        "├── logs/              # local run/audit/request logs",
        "└── .qwan/             # project metadata and caches",
        "```",
        "",
        "## Template knobs",
        "",
        template.description,
        "",
    ]
    if template.knobs:
        lines.append("| Knob | Value |")
        lines.append("| --- | --- |")
        for path, value in template.knobs:
            rendered = json.dumps(value, ensure_ascii=False)
            if len(rendered) > 64:
                rendered = rendered[:61] + "..."
            lines.append(f"| `{path}` | `{rendered}` |")
        lines.append("")
    lines.extend(["## Next steps", ""])
    steps = list(template.next_steps)
    steps.append(
        "Edit `qwan.json` or open this project from another shell with `qwan wizard --open`."
    )
    for index, step in enumerate(steps, 1):
        lines.append(f"{index}. {step}")
    lines.append("")
    return "\n".join(lines)


def render_metadata(
    *,
    name: str,
    slug: str,
    template: TemplateInfo,
    schema_version: str,
    created_with: str,
    diffs: Sequence[KnobDiff],
    created_at: Optional[str] = None,
) -> str:
    data: Dict[str, Any] = {
        "format": METADATA_FORMAT,
        "name": name,
        "slug": slug,
        "template": template.id,
        "schema_version": schema_version,
        "created_with": created_with,
        "created_at": created_at or datetime.now(timezone.utc).replace(microsecond=0).isoformat(),
        "config": PROJECT_FILE,
        "layout": list(LAYOUT_DIRECTORIES),
        "knob_diff_count": len(diffs),
    }
    return json.dumps(data, ensure_ascii=False, indent=2, sort_keys=True) + "\n"


def _directory_state(root: Path) -> Tuple[bool, bool, bool]:
    """Return (exists, is_dir, non_empty) for *root*."""
    if not root.exists() and not root.is_symlink():
        return False, False, False
    if root.is_symlink() and root.is_dir():
        # A symlinked directory target is followed for inspection only.
        pass
    if not root.is_dir():
        return True, False, True
    try:
        non_empty = any(root.iterdir())
    except OSError as exc:
        raise ProjectIOError(f"cannot inspect directory '{root}': {exc}") from exc
    return True, True, non_empty


def plan_project(options: ProjectCreationOptions) -> ProjectPlan:
    """Validate options and compute the complete write plan without writing."""
    template = get_template(options.template)
    schema = load_schema(
        explicit=Path(options.schema_path) if options.schema_path else None,
    )
    root = _resolve_root(options)
    name = _resolve_name(options, root)
    slug = derive_slug(name)
    description = _resolve_description(options, template)
    license_name = _validate_license(schema, options.license)
    author = str(options.author).strip() if options.author is not None else (
        schema.knobs["project.identity.author"].default
        if "project.identity.author" in schema.knobs
        else "local-user"
    )
    if not author:
        author = "local-user"

    config, diffs, template_diffs = build_config(
        schema=schema,
        name=name,
        slug=slug,
        description=description,
        author=author,
        license_name=license_name,
        template=template,
        knob_overrides=options.knob_overrides,
    )
    version = str(config["project"]["identity"]["schema_version"])
    created_with = str(config["project"]["lineage"]["created_with"])
    paths = resolve_project_paths(root, config)

    exists, is_dir, non_empty = _directory_state(root)
    if exists and not is_dir:
        raise ProjectConflictError(
            f"target path exists and is not a directory: {root}",
            hint="choose a directory path",
        )
    initialized = (root / PROJECT_FILE).is_file()
    if initialized and not options.force:
        raise ProjectConflictError(
            f"project is already initialized at {root}",
            hint="use --open to open the existing project or --force to rewrite generated files",
        )
    if exists and non_empty and not initialized and not options.force:
        raise ProjectConflictError(
            f"target directory is not empty and is not a QWAN project: {root}",
            hint="choose an empty directory or pass --force to add project files without removing existing ones",
        )

    qwan_text = serialize_qwan_json(config)
    files: List[PlannedFile] = []
    warnings: List[str] = []

    def add_file(relative: str, content: str) -> None:
        rel = validate_relative_path(relative).as_posix()
        destination = root / rel
        if not is_within(destination, root):
            raise ValidationError(f"generated path escapes project root: {relative}")
        if destination.is_symlink():
            raise ProjectConflictError(
                f"refusing to replace symlink at {destination}",
                hint="remove the symlink manually and retry",
            )
        if destination.exists() and destination.is_dir():
            raise ProjectConflictError(
                f"cannot create file '{rel}': a directory already exists there",
            )
        action = "overwrite" if destination.exists() else "create"
        files.append(
            PlannedFile(
                path=rel,
                action=action,
                content=content,
                size_bytes=len(content.encode("utf-8")),
            )
        )

    add_file(PROJECT_FILE, qwan_text)
    if options.include_readme:
        add_file(
            README_FILE,
            render_readme(
                name=name,
                description=description,
                template=template,
                author=author,
                license_name=license_name,
                diffs=diffs,
            ),
        )
    if options.include_metadata:
        metadata_dir = root / METADATA_DIR
        if metadata_dir.exists() and not metadata_dir.is_dir():
            raise ProjectConflictError(
                f"cannot create metadata directory '{METADATA_DIR}': a file exists there"
            )
        if metadata_dir.is_symlink():
            raise ProjectConflictError(
                f"refusing to write metadata through symlink '{metadata_dir}'"
            )
        add_file(
            METADATA_FILE,
            render_metadata(
                name=name,
                slug=slug,
                template=template,
                schema_version=version,
                created_with=created_with,
                diffs=diffs,
            ),
        )

    # Required first-open directories. The canonical corpus/ and models/ are
    # always present; custom workspace overrides create their target folders
    # in addition (or deduplicate when they point at a canonical name).
    directory_paths: List[Tuple[str, Path]] = [
        ("corpus", root / "corpus"),
        ("models", root / "models"),
        ("adapters", root / "adapters"),
        ("traces", root / "traces"),
        ("indexes", root / "indexes"),
        ("logs", root / "logs"),
    ]
    if paths.corpus_dir != root / "corpus":
        directory_paths.append(("workspace.data_dir", paths.corpus_dir))
    if paths.models_dir != root / "models":
        directory_paths.append(("workspace.models_dir", paths.models_dir))
    if options.include_metadata:
        directory_paths.insert(0, (METADATA_DIR, root / METADATA_DIR))
    seen_dirs: set[str] = set()
    directories: List[PlannedDirectory] = []
    for label, directory in directory_paths:
        rel = validate_relative_path(directory.relative_to(root).as_posix() if directory != root else label).as_posix()
        if rel in seen_dirs:
            continue
        seen_dirs.add(rel)
        probe = root
        for part in Path(rel).parts:
            probe = probe / part
            if probe.is_symlink():
                raise ProjectConflictError(
                    f"refusing to use symlinked project folder '{rel}'",
                    hint="remove the symlink and retry",
                )
        if directory.exists() and not directory.is_dir():
            raise ProjectConflictError(
                f"expected directory '{rel}' but a file exists at that path"
            )
        action = "exists" if directory.is_dir() else "create"
        directories.append(PlannedDirectory(path=rel, action=action))

    if schema.using_fallback:
        warnings.append(
            "schema/qwan.schema.json was not found; used the built-in fallback schema"
        )
    if exists and non_empty and options.force:
        warnings.append(
            "existing directory contents were preserved; only generated project files were written"
        )

    return ProjectPlan(
        root=root,
        name=name,
        slug=slug,
        template=template,
        config=config,
        qwan_json_text=qwan_text,
        files=tuple(files),
        directories=tuple(directories),
        diffs=diffs,
        template_diffs=template_diffs,
        readme_path=README_FILE if options.include_readme else None,
        metadata_path=METADATA_FILE if options.include_metadata else None,
        root_action="exists" if exists else "create",
        initialized=initialized,
        non_empty=non_empty,
        dry_run=bool(options.dry_run),
        warnings=tuple(warnings),
    )


def _rollback(
    *,
    root: Path,
    created_files: Sequence[Path],
    backups: Mapping[Path, Tuple[bytes, int]],
    created_dirs: Sequence[Path],
) -> None:
    for path in reversed(list(created_files)):
        try:
            path.unlink()
        except OSError:
            pass
    for path, (data, mode) in backups.items():
        try:
            path.parent.mkdir(parents=True, exist_ok=True)
            temp = path.with_name(f".{path.name}.rollback.tmp")
            temp.write_bytes(data)
            try:
                os.chmod(temp, mode)
            except OSError:
                pass
            os.replace(temp, path)
        except OSError:
            pass
    for directory in sorted(set(created_dirs), key=lambda p: len(p.parts), reverse=True):
        if directory == root and root.exists():
            # Only remove root if this operation created it and it is empty.
            try:
                directory.rmdir()
            except OSError:
                pass
        else:
            try:
                directory.rmdir()
            except OSError:
                pass


def execute_plan(plan: ProjectPlan) -> CreationResult:
    """Write a plan atomically with rollback on error."""
    if plan.dry_run:
        return CreationResult(
            ok=True,
            dry_run=True,
            root=plan.root,
            name=plan.name,
            slug=plan.slug,
            template=plan.template.id,
            config=plan.config,
            files=plan.files,
            created_files=(),
            overwritten_files=(),
            created_dirs=(),
            skipped=tuple(item.path for item in plan.directories if item.action == "exists"),
            diffs=plan.diffs,
            template_diffs=plan.template_diffs,
            warnings=plan.warnings,
        )

    root = plan.root
    root_existed = root.exists()
    created_dirs: List[Path] = []
    created_files: List[Path] = []
    overwritten_files: List[str] = []
    backups: Dict[Path, Tuple[bytes, int]] = {}
    skipped: List[str] = []
    warnings: List[str] = list(plan.warnings)

    try:
        if root.exists() and not root.is_dir():
            raise ProjectConflictError(f"target path exists and is not a directory: {root}")
        if not root_existed:
            resolved_parent = root.parent
            if not resolved_parent.exists():
                # Parent trees are created; record only the component dirs we create.
                parent_missing: List[Path] = []
                cursor = resolved_parent
                while not cursor.exists() and cursor.parent != cursor:
                    parent_missing.append(cursor)
                    cursor = cursor.parent
                ensure_directory(resolved_parent)
                created_dirs.extend(reversed(parent_missing))
            ensure_directory(root)
            created_dirs.append(root)

        for planned in plan.directories:
            destination = root / planned.path
            existed = destination.is_dir()
            if not existed:
                ensure_directory(destination)
                created_dirs.append(destination)
            else:
                skipped.append(planned.path)

        for planned in plan.files:
            destination = root / planned.path
            if destination.exists():
                if destination.is_symlink():
                    raise ProjectConflictError(f"refusing to overwrite symlink at {destination}")
                try:
                    backups[destination] = (
                        destination.read_bytes(),
                        stat.S_IMODE(destination.stat().st_mode),
                    )
                except OSError as exc:
                    raise ProjectIOError(
                        f"cannot read existing '{planned.path}' for backup: {exc}"
                    ) from exc
                existed_before = True
            else:
                existed_before = False
            fsync = bool(
                plan.config.get("io", {})
                .get("safety", {})
                .get("fsync_on_write", True)
            )
            atomic_write_text(destination, planned.content, fsync=fsync)
            if existed_before:
                overwritten_files.append(planned.path)
            else:
                created_files.append(destination)
    except ProjectError:
        _rollback(
            root=root,
            created_files=created_files,
            backups=backups,
            created_dirs=created_dirs,
        )
        raise
    except OSError as exc:
        _rollback(
            root=root,
            created_files=created_files,
            backups=backups,
            created_dirs=created_dirs,
        )
        raise ProjectIOError(f"failed to create project: {exc}") from exc

    created_rel = [
        path.relative_to(root).as_posix()
        for path in created_dirs
        if path != root and is_within(path, root)
    ]
    if root_existed:
        pass
    elif root not in created_dirs:
        created_dirs.append(root)
    return CreationResult(
        ok=True,
        dry_run=False,
        root=root,
        name=plan.name,
        slug=plan.slug,
        template=plan.template.id,
        config=plan.config,
        files=tuple(
            PlannedFile(
                path=item.path,
                action="overwrite" if item.path in overwritten_files else item.action,
                content=item.content,
                size_bytes=item.size_bytes,
            )
            for item in plan.files
        ),
        created_files=tuple(
            item.path for item in plan.files if item.path not in overwritten_files
        ),
        overwritten_files=tuple(overwritten_files),
        created_dirs=tuple(created_rel),
        skipped=tuple(dict.fromkeys(skipped)),
        diffs=plan.diffs,
        template_diffs=plan.template_diffs,
        warnings=tuple(warnings),
    )


def create_project(options: ProjectCreationOptions) -> CreationResult:
    plan = plan_project(options)
    return execute_plan(plan)


def plan_summary(plan: ProjectPlan) -> Dict[str, Any]:
    return {
        "root": plan.root.as_posix(),
        "name": plan.name,
        "slug": plan.slug,
        "template": plan.template.id,
        "files": len(plan.files),
        "directories": len(plan.directories),
        "knob_diffs": len(plan.diffs),
        "dry_run": plan.dry_run,
    }

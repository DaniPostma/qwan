"""First-open workflow orchestration for the QWAN project wizard."""

from __future__ import annotations

import copy
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Mapping, Optional, Tuple

from project import (
    CURRENT_SCHEMA_VERSION,
    CreationResult,
    Project,
    ProjectConflictError,
    ProjectCreationOptions,
    ProjectError,
    ProjectPlan,
    SettingsSchema,
    create_project,
    get_template,
    has_project_marker,
    normalize_template,
    open_project,
    plan_project,
    execute_plan,
    find_project_root,
)
from project.lifecycle import (
    migrate_config,
    repair_layout_dirs,
)
from project.layout import PROJECT_FILE

MODES = ("auto", "open", "create")


@dataclass(frozen=True)
class FirstOpenOptions:
    path: Optional[str] = None
    template: str = "chat"
    name: Optional[str] = None
    description: Optional[str] = None
    author: Optional[str] = None
    license: Optional[str] = None
    mode: str = "auto"
    force: bool = False
    dry_run: bool = False
    migrate: bool = False
    repair_layout: bool = False
    check_only: bool = False
    include_readme: bool = True
    include_metadata: bool = True
    knob_overrides: Mapping[str, Any] = field(default_factory=dict)
    schema_path: Optional[str] = None
    cwd: Optional[str] = None


@dataclass
class FirstOpenOutcome:
    action: str
    root: Path
    options: FirstOpenOptions
    project: Optional[Project] = None
    creation: Optional[CreationResult] = None
    plan: Optional[ProjectPlan] = None
    next_steps: List[str] = field(default_factory=list)
    warnings: List[str] = field(default_factory=list)
    repaired_dirs: List[str] = field(default_factory=list)
    would_repair_dirs: List[str] = field(default_factory=list)
    dry_run: bool = False

    @property
    def ok(self) -> bool:
        if self.action == "planned":
            return self.plan is not None
        return True

    def to_dict(self) -> Dict[str, Any]:
        data: Dict[str, Any] = {
            "action": self.action,
            "ok": self.ok,
            "dry_run": self.dry_run,
            "root": self.root.as_posix(),
            "template": self.options.template,
            "next_steps": list(self.next_steps),
            "warnings": list(self.warnings),
            "repaired_dirs": list(self.repaired_dirs),
            "would_repair_dirs": list(self.would_repair_dirs),
        }
        if self.project is not None:
            data["project"] = self.project.to_dict(
                include_config=False,
                include_diffs=True,
                include_metadata=bool(self.options.include_metadata),
            )
        if self.creation is not None:
            data["creation"] = self.creation.to_dict()
            data["config"] = self.creation.config
        if self.plan is not None:
            data["plan"] = self.plan.to_dict(include_content=False)
            data["config"] = self.plan.config
        return data


def _base_dir(options: FirstOpenOptions) -> Path:
    if options.cwd is not None:
        return Path(options.cwd).expanduser().resolve(strict=False)
    return Path.cwd().resolve(strict=False)


def _explicit_target(options: FirstOpenOptions) -> Optional[Path]:
    if options.path is None or str(options.path).strip() == "":
        return None
    candidate = Path(str(options.path)).expanduser()
    if not candidate.is_absolute():
        candidate = _base_dir(options) / candidate
    return candidate.resolve(strict=False)


def _existing_root(options: FirstOpenOptions) -> Optional[Path]:
    """Find an already-initialized project relevant to options.path."""
    target = _explicit_target(options)
    base = _base_dir(options)
    if target is None:
        return find_project_root(base)
    if target.is_file():
        if target.name == PROJECT_FILE:
            return target.parent
        return None
    if target.is_dir():
        if has_project_marker(target):
            return target
        return None
    return None


def _next_steps_for_open(project: Project) -> List[str]:
    steps = [
        f"cd {project.root.as_posix()}",
        "qwan doctor",
    ]
    if project.template:
        steps.insert(1, f"Inspect template preset: {project.template}")
    return steps


def _handle_open(options: FirstOpenOptions) -> FirstOpenOutcome:
    check_only = bool(options.check_only)
    project = open_project(
        options.path,
        cwd=options.cwd,
        schema_path=options.schema_path,
        migrate=bool(options.migrate) and not bool(options.dry_run) and not check_only,
        exact=False,
    )
    migrated_from: Optional[str] = None
    if options.migrate and options.dry_run and not check_only and project.needs_migration:
        try:
            preview_config, steps = migrate_config(project.config, project.schema)
        except ProjectError:
            preview_config = None
            steps = []
        if preview_config is not None:
            project = Project(
                root=project.root,
                config_path=project.config_path,
                config=preview_config,
                schema=project.schema,
                schema_version=str(preview_config["project"]["identity"]["schema_version"]),
                template=project.template,
                metadata=project.metadata,
                diffs=project.schema.diff_from_defaults(preview_config),
                warnings=list(project.warnings) + [f"dry run: would migrate ({'; '.join(steps)})"],
                missing_dirs=list(project.missing_dirs),
                needs_migration=False,
                migrated_from=project.schema_version,
            )
    if options.migrate and not options.dry_run and not check_only and project.needs_migration:
        # open_project already migrated when migrate=True; this branch is defensive.
        project = project.migrate(write=True)
    migrated_from = project.migrated_from
    repaired: List[str] = []
    would_repair: List[str] = []
    if options.repair_layout and not check_only:
        if options.dry_run:
            would_repair = list(project.missing_dirs)
        else:
            repaired = repair_layout_dirs(project)
    action = "validated" if check_only else (
        "migrated" if migrated_from is not None else "opened"
    )
    warnings = list(project.warnings)
    if options.repair_layout and not options.dry_run and repaired:
        warnings = [
            warning
            for warning in warnings
            if not warning.startswith("standard project folders are missing:")
        ]
        project.warnings = list(warnings)
    return FirstOpenOutcome(
        action=action,
        root=project.root,
        options=options,
        project=project,
        next_steps=_next_steps_for_open(project),
        warnings=warnings,
        repaired_dirs=repaired,
        would_repair_dirs=would_repair,
        dry_run=bool(options.dry_run),
    )


def _handle_create(options: FirstOpenOptions) -> FirstOpenOutcome:
    template = get_template(options.template)
    create_options = ProjectCreationOptions(
        path=options.path,
        name=options.name,
        template=template.id,
        description=options.description,
        author=options.author,
        license=options.license,
        force=options.force,
        dry_run=options.dry_run,
        include_readme=options.include_readme,
        include_metadata=options.include_metadata,
        knob_overrides=dict(options.knob_overrides),
        schema_path=options.schema_path,
        cwd=options.cwd,
    )
    plan = plan_project(create_options)
    result = execute_plan(plan)
    action = "planned" if options.dry_run else "created"
    next_steps = [
        f"cd {plan.root.as_posix()}",
        *[step for step in template.next_steps if not step.startswith("qwan wizard")],
        "qwan wizard --open",
    ]
    return FirstOpenOutcome(
        action=action,
        root=plan.root,
        options=options,
        creation=result,
        plan=plan if options.dry_run else None,
        next_steps=next_steps,
        warnings=list(result.warnings),
        dry_run=bool(options.dry_run),
    )


def first_open(options: FirstOpenOptions) -> FirstOpenOutcome:
    """Execute the auto/open/create first-open decision tree."""
    if options.mode not in MODES:
        raise ProjectError(
            f"unknown wizard mode '{options.mode}'",
            code="E_USAGE",
            exit_code=2,
        )
    # Validate template even when reopening so bad flags fail deterministically.
    options = FirstOpenOptions(
        **{
            **options.__dict__,
            "template": normalize_template(options.template),
        }
    )
    if options.mode == "open" or options.check_only:
        return _handle_open(options)
    if options.mode == "create":
        return _handle_create(options)

    existing = _existing_root(options)
    if existing is not None and not options.force:
        # Auto reopen: use explicit path if given, otherwise discovered root.
        return _handle_open(options)
    if existing is not None and options.force:
        return _handle_create(options)
    return _handle_create(options)


def validate_only(options: FirstOpenOptions) -> FirstOpenOutcome:
    return _handle_open(
        FirstOpenOptions(
            **{
                **options.__dict__,
                "template": normalize_template(options.template),
                "check_only": True,
            }
        )
    )

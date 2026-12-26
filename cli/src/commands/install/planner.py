"""Install and uninstall plan construction (pure, side-effect free)."""

from __future__ import annotations

from pathlib import Path
from typing import Dict, Iterable, List, Optional, Sequence, Set, Tuple

from .artifacts import ArtifactSource, LocalArtifactSource, sha256_bytes, sha256_file
from .models import (
    ActionKind,
    ArtifactAction,
    ChecksumPolicy,
    ComponentPlan,
    InstallManifest,
    InstallPlan,
    Operation,
    PlanIssue,
    relative_destination_is_safe,
)
from .paths import PlatformPaths
from .registry import ComponentRegistry
from .resolver import resolve

__all__ = [
    "build_install_plan",
    "build_uninstall_plan",
    "plan_install",
    "plan_uninstall",
]


def _ownership_map(manifest: InstallManifest) -> Dict[str, str]:
    owners: Dict[str, str] = {}
    for name, record in manifest.components.items():
        for file_record in record.files:
            owners[file_record.relative_path.replace("\\", "/")] = name
    return owners


def _paths_collide(a: str, b: str) -> bool:
    a_norm = a.replace("\\", "/").strip("/")
    b_norm = b.replace("\\", "/").strip("/")
    if not a_norm or not b_norm:
        return False
    return (
        a_norm == b_norm
        or a_norm.startswith(b_norm + "/")
        or b_norm.startswith(a_norm + "/")
    )


def build_install_plan(
    registry: ComponentRegistry,
    paths: PlatformPaths,
    source: Optional[ArtifactSource],
    manifest: InstallManifest,
    requested: Iterable[str] = (),
    *,
    all_components: bool = False,
    include_optional: bool = False,
    no_deps: bool = False,
    force: bool = False,
    dry_run: bool = True,
    checksum_policy: ChecksumPolicy = ChecksumPolicy.VERIFY_IF_PRESENT,
) -> InstallPlan:
    """Resolve components and produce a complete, inspectable install plan."""
    source = source or LocalArtifactSource(paths.prefix)
    resolution = resolve(
        registry,
        requested,
        all_components=all_components,
        include_optional=include_optional,
        no_deps=no_deps,
        platform=paths.platform,
    )
    plan = InstallPlan(
        operation=Operation.INSTALL,
        dry_run=dry_run,
        requested=list(resolution.requested),
        order=list(resolution.order),
        components=[],
        prefix=str(paths.prefix),
        state_dir=str(paths.state_dir),
        manifest_path=str(paths.manifest_path),
        platform=paths.platform.to_dict(),
        source_root=str(getattr(source, "root", "")) or None,
        source_url_base=getattr(source, "url_base", None),
        issues=list(resolution.issues),
        warnings=list(resolution.warnings),
        checksum_policy=checksum_policy.value,
        force=force,
    )

    if manifest.prefix and manifest.prefix != str(paths.prefix) and manifest.components:
        message = (
            f"install manifest at {paths.manifest_path} belongs to prefix "
            f"{manifest.prefix!r}, not {str(paths.prefix)!r}"
        )
        plan.issues.append(
            PlanIssue(
                code="prefix-mismatch",
                message=message,
                severity="warning" if force else "error",
                path=str(paths.manifest_path),
            )
        )

    if not resolution.order:
        if not plan.errors:
            plan.warnings.append("no components selected")
        return plan

    owners = _ownership_map(manifest)
    planned_rel_paths: Dict[str, str] = {}
    system = paths.platform.system
    platform_key = paths.platform.key

    for name in resolution.order:
        comp = registry.get(name)
        existing = manifest.components.get(name)
        if existing is not None and existing.version == comp.version and not force:
            missing_files = [f for f in existing.files if not Path(f.path).exists()]
            if not missing_files:
                plan.components.append(
                    ComponentPlan(
                        name=name,
                        version=comp.version,
                        action=ActionKind.SKIP,
                        reason="already installed at requested version",
                        installed_version=existing.version,
                        dependencies=list(resolution.dependencies.get(name, [])),
                    )
                )
                continue
            action = ActionKind.REPLACE
            reason = f"repairing {len(missing_files)} missing installed file(s)"
        elif existing is not None:
            if force and existing.version == comp.version:
                action = ActionKind.REPLACE
                reason = "forced reinstall"
            else:
                action = ActionKind.UPGRADE
                reason = f"upgrade {existing.version} -> {comp.version}"
        else:
            action = ActionKind.INSTALL
            reason = "not installed"

        tokens = paths.token_map(component_version=comp.version)
        artifact_actions: List[ArtifactAction] = []
        total_bytes = 0
        for artifact in comp.artifacts_for(system, platform_key):
            resolved = source.resolve(comp, artifact, tokens=tokens, platform=paths.platform)
            if not resolved.available:
                if resolved.optional or artifact.optional:
                    plan.issues.append(
                        PlanIssue(
                            code="optional-artifact-missing",
                            message=(
                                f"optional artifact {name}:{artifact.name} unavailable"
                                + (f" ({resolved.reason})" if resolved.reason else "")
                            ),
                            severity="warning",
                            component=name,
                            artifact=artifact.name,
                        )
                    )
                    continue
                plan.issues.append(
                    PlanIssue(
                        code="artifact-missing",
                        message=resolved.reason
                        or f"artifact {name}:{artifact.name} is unavailable",
                        severity="error",
                        component=name,
                        artifact=artifact.name,
                    )
                )
                artifact_actions.append(
                    ArtifactAction(
                        component=name,
                        artifact=artifact.name,
                        kind=artifact.kind,
                        relative_destination=resolved.destination,
                        destination=str(paths.destination(resolved.destination))
                        if relative_destination_is_safe(resolved.destination)
                        else resolved.destination,
                        source_kind="missing",
                        source_label=resolved.source_label,
                        optional=artifact.optional,
                        available=False,
                        candidates=tuple(artifact.candidates),
                    )
                )
                continue

            relative_destination = resolved.destination
            if not relative_destination_is_safe(relative_destination):
                plan.issues.append(
                    PlanIssue(
                        code="unsafe-destination",
                        message=f"unsafe destination path {relative_destination!r}",
                        severity="error",
                        component=name,
                        artifact=artifact.name,
                        path=relative_destination,
                    )
                )
                continue

            # Cross-component destination collisions.
            collision_message = None
            for other_name, other_rel in list(planned_rel_paths.items()):
                if other_name != name and _paths_collide(relative_destination, other_rel):
                    collision_message = (
                        f"destination {relative_destination!r} collides with "
                        f"{other_name} path {other_rel!r}"
                    )
                    break
            if collision_message is None:
                for owned_rel, owner in owners.items():
                    if owner != name and _paths_collide(relative_destination, owned_rel):
                        collision_message = (
                            f"destination {relative_destination!r} collides with "
                            f"installed component {owner!r} path {owned_rel!r}"
                        )
                        break
            if collision_message is not None:
                plan.issues.append(
                    PlanIssue(
                        code="destination-collision",
                        message=collision_message,
                        severity="error",
                        component=name,
                        artifact=artifact.name,
                        path=relative_destination,
                    )
                )
                continue
            planned_rel_paths[relative_destination] = name

            action_item = ArtifactAction(
                component=name,
                artifact=artifact.name,
                kind=resolved.kind,
                relative_destination=relative_destination,
                destination=str(paths.destination(relative_destination)),
                source=resolved.location if resolved.source_kind == "local" else None,
                url=resolved.url,
                source_kind=resolved.source_kind,
                source_label=resolved.source_label,
                archive_format=resolved.archive_format,
                size_bytes=resolved.size_bytes,
                sha256_expected=resolved.sha256_expected,
                sha256_content=(
                    sha256_bytes(resolved.content) if resolved.content is not None else None
                ),
                executable=resolved.executable,
                mode=resolved.mode,
                optional=resolved.optional,
                exclude=tuple(resolved.exclude),
                media_type=resolved.media_type,
                generated_content=(
                    resolved.content.decode("utf-8") if resolved.content is not None else None
                ),
                available=True,
                candidates=tuple(artifact.candidates),
            )
            artifact_actions.append(action_item)
            if action_item.size_bytes:
                total_bytes += action_item.size_bytes

            destination_path = paths.destination(relative_destination)
            if (
                destination_path.exists()
                and not destination_path.is_dir()
                and relative_destination not in owners
            ):
                # Pre-existing untracked files are backed up during apply.
                plan.warnings.append(
                    f"destination {relative_destination} already exists and is not tracked; "
                    "it will be backed up before replacement"
                )

        component_plan = ComponentPlan(
            name=name,
            version=comp.version,
            action=action,
            reason=reason,
            installed_version=existing.version if existing is not None else None,
            dependencies=list(resolution.dependencies.get(name, [])),
            artifacts=artifact_actions,
            total_bytes=total_bytes if artifact_actions else 0,
        )
        plan.components.append(component_plan)

    return plan


def plan_install(
    registry: ComponentRegistry,
    paths: PlatformPaths,
    source: Optional[ArtifactSource],
    manifest: InstallManifest,
    requested: Iterable[str] = (),
    **kwargs,
) -> InstallPlan:
    return build_install_plan(registry, paths, source, manifest, requested, **kwargs)


def _component_dependencies(registry: ComponentRegistry, manifest: InstallManifest, name: str) -> Set[str]:
    deps: Set[str] = set()
    record = manifest.components.get(name)
    if record is not None:
        deps.update(record.dependencies)
    comp = registry.lookup(name)
    if comp is not None:
        deps.update(dep.target for dep in comp.depends_on)
    return deps


def _removal_order(manifest: InstallManifest, registry: ComponentRegistry, selected: Set[str]) -> List[str]:
    """Order selected components with dependents removed before dependencies."""
    visited: Set[str] = set()
    order: List[str] = []

    def visit(name: str) -> None:
        if name in visited:
            return
        visited.add(name)
        for other in selected:
            if other == name:
                continue
            deps = _component_dependencies(registry, manifest, other)
            if name in deps:
                visit(other)
        order.append(name)

    for name in manifest.components:
        if name in selected:
            visit(name)
    # If a selected component is not in the manifest (edge case), still order it.
    for name in sorted(selected):
        if name not in visited:
            visit(name)
    return order


def build_uninstall_plan(
    registry: ComponentRegistry,
    paths: PlatformPaths,
    manifest: InstallManifest,
    requested: Iterable[str] = (),
    *,
    all_components: bool = False,
    cascade: bool = False,
    force: bool = False,
    dry_run: bool = True,
    verify_files: bool = True,
) -> InstallPlan:
    plan = InstallPlan(
        operation=Operation.UNINSTALL,
        dry_run=dry_run,
        requested=[],
        order=[],
        components=[],
        prefix=str(paths.prefix),
        state_dir=str(paths.state_dir),
        manifest_path=str(paths.manifest_path),
        platform=paths.platform.to_dict(),
        force=force,
    )

    installed_names = list(manifest.components)
    roots: List[str] = []
    if all_components:
        roots = list(installed_names)
    else:
        for raw in requested:
            name = str(raw).strip()
            if name and name not in roots:
                roots.append(name)
    plan.requested = list(roots)

    if not roots:
        plan.issues.append(
            PlanIssue(
                code="no-components",
                message="no components selected for uninstall",
                severity="error",
            )
        )
        return plan

    selected: Set[str] = set()
    for name in roots:
        if name in manifest.components:
            selected.add(name)
        elif registry.lookup(name) is not None:
            plan.issues.append(
                PlanIssue(
                    code="not-installed",
                    message=f"component {name!r} is not installed; nothing to remove",
                    severity="warning",
                    component=name,
                )
            )
        else:
            plan.issues.append(
                PlanIssue(
                    code="unknown-component",
                    message=(
                        f"unknown component {name!r}; available: {', '.join(registry.names())}"
                    ),
                    severity="error",
                    component=name,
                )
            )

    # Pull in dependents when requested, otherwise refuse to break them.
    changed = True
    while changed:
        changed = False
        for other in installed_names:
            if other in selected:
                continue
            deps = _component_dependencies(registry, manifest, other)
            hit = sorted(deps & selected)
            if not hit:
                continue
            if cascade:
                selected.add(other)
                changed = True
            else:
                plan.issues.append(
                    PlanIssue(
                        code="dependents-installed",
                        message=(
                            f"component {other!r} depends on {', '.join(hit)}; "
                            "uninstall it first, pass --cascade, or use --force"
                        ),
                        severity="warning" if force else "error",
                        component=other,
                    )
                )

    order = _removal_order(manifest, registry, selected)
    plan.order = order

    for name in order:
        record = manifest.components.get(name)
        if record is None:
            continue
        issues_before = len(plan.issues)
        existing_files = 0
        missing_files = 0
        modified_files = 0
        expected_files = record.files
        for file_record in expected_files:
            path = Path(file_record.path)
            if not path.exists():
                missing_files += 1
                if file_record.path:
                    plan.issues.append(
                        PlanIssue(
                            code="file-missing",
                            message=f"tracked file missing: {file_record.path}",
                            severity="warning",
                            component=name,
                            path=file_record.path,
                        )
                    )
                continue
            existing_files += 1
            if verify_files and file_record.sha256:
                try:
                    actual = sha256_file(path)
                except OSError as exc:
                    plan.issues.append(
                        PlanIssue(
                            code="file-unreadable",
                            message=f"could not read tracked file {file_record.path}: {exc}",
                            severity="error",
                            component=name,
                            path=file_record.path,
                        )
                    )
                    continue
                if actual != file_record.sha256:
                    modified_files += 1
                    plan.issues.append(
                        PlanIssue(
                            code="file-modified",
                            message=(
                                f"tracked file was modified since install: {file_record.path} "
                                "(use --force to remove anyway)"
                            ),
                            severity="warning" if force else "error",
                            component=name,
                            path=file_record.path,
                        )
                    )
        reason = (
            f"remove {len(record.files)} tracked file(s); "
            f"{existing_files} present, {missing_files} missing"
        )
        if modified_files:
            reason += f", {modified_files} modified"
        if name not in roots:
            reason += "; pulled in as dependent"
        plan.components.append(
            ComponentPlan(
                name=name,
                version=record.version,
                action=ActionKind.REMOVE,
                reason=reason,
                installed_version=record.version,
                dependencies=list(record.dependencies),
            )
        )
        _ = issues_before

    return plan


def plan_uninstall(
    registry: ComponentRegistry,
    paths: PlatformPaths,
    manifest: InstallManifest,
    requested: Iterable[str] = (),
    **kwargs,
) -> InstallPlan:
    return build_uninstall_plan(registry, paths, manifest, requested, **kwargs)

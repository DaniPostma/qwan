"""Checksum-based verification of installed components."""

from __future__ import annotations

from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional, Sequence

from .artifacts import sha256_file
from .models import (
    InstallManifest,
    VerificationIssue,
    VerificationReport,
    utc_now,
)
from .paths import PlatformPaths
from .registry import ComponentRegistry
from .state import ManifestStore

__all__ = [
    "verify_installation",
    "verify_component_files",
    "verify_from_store",
]


def _iter_selected(manifest: InstallManifest, components: Optional[Iterable[str]]) -> List[str]:
    if components is None:
        return list(manifest.components)
    selected: List[str] = []
    for raw in components:
        name = str(raw).strip()
        if name and name not in selected:
            selected.append(name)
    return selected


def verify_component_files(record) -> List[VerificationIssue]:
    """Return integrity issues for one installed component record."""
    issues: List[VerificationIssue] = []
    for file_record in record.files:
        path = Path(file_record.path)
        label = file_record.relative_path or file_record.path
        try:
            exists = path.exists() or path.is_symlink()
        except OSError:
            exists = False
        if not exists:
            issues.append(
                VerificationIssue(
                    component=record.name,
                    path=file_record.path,
                    kind="missing",
                    message=f"installed file is missing: {label}",
                    expected=file_record.sha256,
                )
            )
            continue
        if path.is_symlink():
            issues.append(
                VerificationIssue(
                    component=record.name,
                    path=file_record.path,
                    kind="modified",
                    message=f"installed file was replaced by a symlink: {label}",
                    expected=file_record.sha256,
                    actual="symlink",
                )
            )
            continue
        if path.is_dir():
            issues.append(
                VerificationIssue(
                    component=record.name,
                    path=file_record.path,
                    kind="modified",
                    message=f"installed file was replaced by a directory: {label}",
                    expected=file_record.sha256,
                    actual="directory",
                )
            )
            continue
        try:
            actual = sha256_file(path)
        except OSError as exc:
            issues.append(
                VerificationIssue(
                    component=record.name,
                    path=file_record.path,
                    kind="unreadable",
                    message=f"could not read installed file {label}: {exc}",
                    expected=file_record.sha256,
                )
            )
            continue
        if file_record.sha256 and actual != file_record.sha256:
            issues.append(
                VerificationIssue(
                    component=record.name,
                    path=file_record.path,
                    kind="modified",
                    message=f"installed file checksum mismatch: {label}",
                    expected=file_record.sha256,
                    actual=actual,
                )
            )
    return issues


def verify_installation(
    paths: PlatformPaths,
    manifest: InstallManifest,
    *,
    registry: Optional[ComponentRegistry] = None,
    components: Optional[Iterable[str]] = None,
    check_prefix: bool = True,
) -> VerificationReport:
    """Verify installed files and report per-component health."""
    report = VerificationReport(
        ok=True,
        prefix=str(paths.prefix),
        manifest_path=str(paths.manifest_path),
        checked_files=0,
        verified_at=utc_now(),
    )
    if check_prefix and manifest.prefix and manifest.prefix != str(paths.prefix):
        report.issues.append(
            VerificationIssue(
                component="<manifest>",
                path=str(paths.manifest_path),
                kind="prefix-mismatch",
                message=(
                    f"manifest records prefix {manifest.prefix!r}, but verification "
                    f"is using {str(paths.prefix)!r}"
                ),
                expected=manifest.prefix,
                actual=str(paths.prefix),
            )
        )

    selected = _iter_selected(manifest, components)
    for name in selected:
        record = manifest.components.get(name)
        if record is None:
            report.issues.append(
                VerificationIssue(
                    component=name,
                    path="",
                    kind="not-installed",
                    message=f"component {name!r} is not recorded in the install manifest",
                )
            )
            report.components[name] = {
                "ok": False,
                "installed": False,
                "files_checked": 0,
                "files_present": 0,
                "missing": [],
                "modified": [],
            }
            continue

        issues = verify_component_files(record)
        missing = [i.path for i in issues if i.kind in {"missing", "unreadable"}]
        modified = [i.path for i in issues if i.kind == "modified"]
        files_checked = len(record.files)
        files_present = max(0, files_checked - len(missing))
        report.checked_files += files_checked
        report.issues.extend(issues)
        registry_version = None
        if registry is not None:
            comp = registry.lookup(name)
            if comp is not None:
                registry_version = comp.version
        report.components[name] = {
            "ok": len(issues) == 0,
            "installed": True,
            "version": record.version,
            "registry_version": registry_version,
            "version_matches_registry": (
                registry_version is None or registry_version == record.version
            ),
            "installed_at": record.installed_at,
            "updated_at": record.updated_at,
            "source": record.source,
            "files_checked": files_checked,
            "files_present": files_present,
            "missing": missing,
            "modified": modified,
        }

    report.ok = not report.issues
    return report


def verify_from_store(
    paths: PlatformPaths,
    *,
    registry: Optional[ComponentRegistry] = None,
    components: Optional[Iterable[str]] = None,
) -> VerificationReport:
    """Load the manifest from ``paths`` and verify it."""
    store = ManifestStore(
        paths.manifest_path,
        prefix=str(paths.prefix),
        platform_key=paths.platform.key,
    )
    manifest = store.load(missing_ok=True)
    return verify_installation(
        paths,
        manifest,
        registry=registry,
        components=components,
    )

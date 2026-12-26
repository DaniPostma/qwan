"""Transactional plan execution with backup and rollback.

Every mutating operation runs under a process lock and a filesystem
transaction:

* artifacts are acquired and checksum-verified in a staging directory,
* existing destination files are backed up before replacement,
* the manifest is written atomically after each component,
* any failure restores the whole prefix and the original manifest.
"""

from __future__ import annotations

import os
from pathlib import Path
import secrets
import shutil
import time
from typing import Any, Dict, List, Optional, Sequence, Tuple

from .artifacts import (
    ArtifactSource,
    ChecksumHookManager,
    ChecksumPolicy,
    ChecksumResult,
    MaterializedArtifact,
    ResolvedArtifact,
    copy_tree_to_staging,
    extract_archive_to_staging,
    materialize,
    sha256_bytes,
    sha256_file,
    sha256_tree,
)
from .models import (
    ActionKind,
    ArtifactAction,
    ComponentPlan,
    ExecutionResult,
    FileRecord,
    InstallError,
    InstallManifest,
    InstallPlan,
    InstalledComponent,
    Operation,
    PlanError,
    RollbackError,
    StateError,
    utc_now,
)
from .paths import PlatformPaths
from .planner import plan_uninstall  # noqa: F401  (re-export convenience)
from .progress import NullProgress, ProgressEvent, ProgressReporter, ensure_reporter
from .registry import ComponentRegistry
from .state import (
    InstallLock,
    ManifestStore,
    clone_manifest,
    manifest_snapshot,
    write_json_atomic,
)

__all__ = ["execute_plan", "ExecutionResult"]


def _emit(
    progress: ProgressReporter,
    kind: str,
    message: str,
    *,
    component: Optional[str] = None,
    artifact: Optional[str] = None,
    current: int = 0,
    total: int = 0,
    level: str = "info",
    data: Optional[Dict[str, Any]] = None,
) -> None:
    progress.emit(
        ProgressEvent(
            kind=kind,
            message=message,
            component=component,
            artifact=artifact,
            current=current,
            total=total,
            level=level,
            data=dict(data or {}),
        )
    )


def _is_within(base: Path, target: Path) -> bool:
    try:
        base_resolved = base.resolve()
        target_resolved = target.resolve(strict=False)
        target_resolved.relative_to(base_resolved)
        return True
    except (ValueError, OSError):
        return False


def _safe_component_token(name: str) -> str:
    return "".join(ch if ch.isalnum() or ch in "._-" else "_" for ch in name)


class _Transaction:
    """Filesystem journal for one install/uninstall operation."""

    def __init__(self, paths: PlatformPaths, operation: str) -> None:
        self.paths = paths
        self.operation = operation
        self.txn_id = time.strftime("%Y%m%dT%H%M%SZ", time.gmtime()) + "-" + secrets.token_hex(4)
        self.nonce = secrets.token_hex(4)
        self.temp_dir = paths.temp_dir / self.txn_id
        self.backup_dir = paths.backup_dir / self.txn_id
        self.temp_dir.mkdir(parents=True, exist_ok=True)
        self.backup_dir.mkdir(parents=True, exist_ok=True)
        self.backups: List[Tuple[Path, Path]] = []
        self.new_files: List[Path] = []
        self.removed_files: List[Path] = []
        self.created_dirs: List[Path] = []
        self._seen_targets = set()
        self.manifest_existed_before = paths.manifest_path.exists()
        self.manifest_payload: Optional[Dict[str, Any]] = None
        if self.manifest_existed_before:
            # Read via the store so validation and normalisation match.
            store = ManifestStore(
                paths.manifest_path,
                prefix=str(paths.prefix),
                platform_key=paths.platform.key,
            )
            self.manifest_payload = manifest_snapshot(store.load(missing_ok=False))

    def workdir(self, *parts: str) -> Path:
        target = self.temp_dir.joinpath(*parts)
        target.mkdir(parents=True, exist_ok=True)
        return target

    def ensure_parent_dirs(self, directory: Path, *, base: Path) -> None:
        if not _is_within(base, directory):
            raise InstallError(
                f"refusing to create directory outside prefix: {directory}",
                code="install.unsafe-destination",
                details={"path": str(directory), "prefix": str(base)},
            )
        missing: List[Path] = []
        current = directory
        while not current.exists():
            missing.append(current)
            if current.parent == current:
                break
            current = current.parent
        if current.exists() and not current.is_dir():
            raise InstallError(
                f"destination parent is not a directory: {current}",
                code="install.unsafe-destination",
            )
        if not _is_within(base, current):
            raise InstallError(
                f"destination parent resolves outside prefix: {current}",
                code="install.unsafe-destination",
            )
        for item in reversed(missing):
            try:
                item.mkdir()
            except FileExistsError:
                if not item.is_dir():
                    raise InstallError(
                        f"destination parent is not a directory: {item}",
                        code="install.unsafe-destination",
                    )
                continue
            self.created_dirs.append(item)

    def record_before_write(self, target: Path) -> None:
        if target in self._seen_targets:
            return
        self._seen_targets.add(target)
        if target.is_symlink():
            raise InstallError(
                f"refusing to overwrite symlink at destination: {target}",
                code="install.unsafe-destination",
                details={"path": str(target)},
            )
        if target.exists():
            if target.is_dir():
                raise InstallError(
                    f"cannot replace directory with file: {target}",
                    code="install.destination-is-directory",
                    details={"path": str(target)},
                )
            backup_path = self.backup_dir / "files" / target.name
            # Disambiguate duplicate basenames in different directories.
            if backup_path.exists():
                backup_path = self.backup_dir / "files" / (
                    hashlib_name(target) + "-" + target.name
                )
            backup_path.parent.mkdir(parents=True, exist_ok=True)
            shutil.copy2(target, backup_path)
            self.backups.append((target, backup_path))
        else:
            self.new_files.append(target)

    def record_before_remove(self, target: Path) -> None:
        if target.is_symlink():
            raise StateError(
                f"refusing to remove symlink tracked as a regular file: {target}",
                code="install.uninstall-unsafe-symlink",
                details={"path": str(target)},
            )
        if not target.exists():
            return
        if target.is_dir():
            raise StateError(
                f"tracked file path is now a directory: {target}",
                code="install.uninstall-path-changed",
                details={"path": str(target)},
            )
        if target in self._seen_targets:
            return
        self._seen_targets.add(target)
        backup_path = self.backup_dir / "removed" / target.name
        if backup_path.exists():
            backup_path = self.backup_dir / "removed" / (
                hashlib_name(target) + "-" + target.name
            )
        backup_path.parent.mkdir(parents=True, exist_ok=True)
        shutil.copy2(target, backup_path)
        self.removed_files.append(target)
        self.backups.append((target, backup_path))

    def rollback(self) -> None:
        errors: List[str] = []
        # Remove files that did not exist before the transaction.
        for target in reversed(list(self.new_files)):
            try:
                if target.exists() and not target.is_dir():
                    target.unlink()
            except OSError as exc:
                errors.append(f"remove {target}: {exc}")
        # Remove tracked files deleted during uninstall.
        for target in reversed(list(getattr(self, "removed_files", []))):
            try:
                if target.exists():
                    target.unlink()
            except OSError as exc:
                errors.append(f"remove {target}: {exc}")
        # Restore backups (overwritten or removed files).
        for target, backup_path in reversed(self.backups):
            try:
                if not backup_path.exists():
                    errors.append(f"backup missing for {target}: {backup_path}")
                    continue
                target.parent.mkdir(parents=True, exist_ok=True)
                temp = target.parent / f".{target.name}.qwan-restore-{self.nonce}"
                shutil.copy2(backup_path, temp)
                os.replace(temp, target)
            except OSError as exc:
                errors.append(f"restore {target}: {exc}")
        # Remove directories we created, deepest first.
        for directory in sorted(self.created_dirs, key=lambda p: len(p.parts), reverse=True):
            try:
                if directory.exists() and directory.is_dir():
                    directory.rmdir()
            except OSError:
                # Non-empty (contains restored files or pre-existing data).
                pass
        # Restore manifest exactly as it was, or remove it if it did not exist.
        try:
            if self.manifest_payload is not None:
                write_json_atomic(self.paths.manifest_path, self.manifest_payload)
            else:
                if self.paths.manifest_path.exists():
                    self.paths.manifest_path.unlink()
        except OSError as exc:
            errors.append(f"restore manifest: {exc}")
        if errors:
            raise RollbackError(
                "rollback completed with errors: " + "; ".join(errors),
                code="install.rollback-failed",
                details={
                    "transaction_id": self.txn_id,
                    "backup_dir": str(self.backup_dir),
                    "errors": errors,
                },
            )
        self.cleanup(keep_backups=False)

    def cleanup(self, *, keep_backups: bool) -> None:
        for directory in (self.temp_dir, self.backup_dir if not keep_backups else None):
            if directory is None:
                continue
            try:
                if directory.exists():
                    shutil.rmtree(directory)
            except OSError:
                pass


def hashlib_name(path: Path) -> str:
    """Stable short directory hash used for backup filename disambiguation."""
    import hashlib

    return hashlib.sha256(str(path).encode("utf-8")).hexdigest()[:10]


def _resolved_from_action(action: ArtifactAction) -> ResolvedArtifact:
    content = action.generated_content.encode("utf-8") if action.kind == "generated" else None
    return ResolvedArtifact(
        component=action.component,
        artifact=action.artifact,
        kind=action.kind,
        source_kind=action.source_kind,
        destination=action.relative_destination,
        location=action.source if action.source is not None else action.url,
        url=action.url,
        source_label=action.source_label,
        available=action.available,
        archive_format=action.archive_format,
        size_bytes=action.size_bytes,
        sha256_expected=action.sha256_expected,
        content=content,
        exclude=tuple(action.exclude),
        media_type=action.media_type,
        executable=action.executable,
        mode=action.mode,
        optional=action.optional,
    )


def _write_file_atomic(staged: Path, target: Path, mode: Optional[int], nonce: str) -> None:
    target.parent.mkdir(parents=True, exist_ok=True)
    temp_target = target.parent / f".{target.name}.qwan-tmp-{nonce}"
    try:
        shutil.copyfile(staged, temp_target)
        if mode is not None:
            os.chmod(temp_target, mode)
        else:
            shutil.copymode(staged, temp_target)
        os.replace(temp_target, target)
    except Exception:
        try:
            if temp_target.exists():
                temp_target.unlink()
        except OSError:
            pass
        raise


def _commit_staged_file(
    txn: _Transaction,
    prefix: Path,
    staged: Path,
    relative_destination: str,
    *,
    mode: Optional[int],
    artifact_name: str,
    generated: bool,
    digest: Optional[str] = None,
    size: Optional[int] = None,
) -> FileRecord:
    if not _is_within(prefix, prefix / relative_destination):
        raise InstallError(
            f"unsafe destination path: {relative_destination!r}",
            code="install.unsafe-destination",
        )
    target = prefix / relative_destination
    txn.ensure_parent_dirs(target.parent, base=prefix)
    txn.record_before_write(target)
    _write_file_atomic(staged, target, mode, txn.nonce)
    if digest is None:
        digest = sha256_file(target)
    if size is None:
        size = target.stat().st_size
    installed_mode = target.stat().st_mode & 0o777
    return FileRecord(
        path=str(target),
        relative_path=relative_destination.replace(os.sep, "/"),
        sha256=digest,
        size=size,
        mode=installed_mode,
        artifact=artifact_name,
        generated=generated,
    )


def _prepare_generated(action: ArtifactAction, workdir: Path) -> Tuple[Path, bytes]:
    content = (action.generated_content or "").encode("utf-8")
    staged = workdir / "payload"
    staged.write_bytes(content)
    return staged, content


def _prepare_tree(action: ArtifactAction, workdir: Path, stage_root: Path, checksums: ChecksumHookManager, policy: ChecksumPolicy) -> List[Tuple[Path, str]]:
    if not action.source:
        raise InstallError(
            f"missing source path for tree artifact {action.component}:{action.artifact}",
            component=action.component,
            code="install.artifact-missing",
        )
    source_path = Path(action.source)
    checksums.verify_tree(
        source_path,
        action.sha256_expected,
        exclude=action.exclude,
        component=action.component,
        artifact=action.artifact,
        source=str(source_path),
        policy=policy,
    )
    copied = copy_tree_to_staging(
        source_path,
        stage_root / action.relative_destination,
        exclude=action.exclude,
    )
    base = stage_root / action.relative_destination
    result: List[Tuple[Path, str]] = []
    for copied_file in copied:
        rel = copied_file.relative_to(base).as_posix()
        result.append((copied_file, f"{action.relative_destination.rstrip('/')}/{rel}"))
    return result


def _prepare_archive(action: ArtifactAction, workdir: Path, stage_root: Path, checksums: ChecksumHookManager, policy: ChecksumPolicy, progress: ProgressReporter, current: int, total: int) -> List[Tuple[Path, str]]:
    resolved = _resolved_from_action(action)
    materialized = materialize(
        resolved,
        workdir,
        checksums,
        policy=policy,
        on_progress=lambda done, size: _emit(
            progress,
            "artifact-progress",
            f"fetching {action.component}:{action.artifact}",
            component=action.component,
            artifact=action.artifact,
            current=current,
            total=total,
            data={"bytes": done, "total_bytes": size},
        ),
    )
    destination_dir = stage_root / action.relative_destination
    extracted = extract_archive_to_staging(
        materialized.path,
        destination_dir,
        archive_format=action.archive_format,
    )
    result: List[Tuple[Path, str]] = []
    for extracted_file in extracted:
        rel = extracted_file.relative_to(destination_dir).as_posix()
        result.append(
            (extracted_file, f"{action.relative_destination.rstrip('/')}/{rel}")
        )
    return result


def _execute_install(
    plan: InstallPlan,
    registry: ComponentRegistry,
    paths: PlatformPaths,
    source: Optional[ArtifactSource],
    manifest: InstallManifest,
    progress: ProgressReporter,
    checksum_hooks: Optional[ChecksumHookManager],
    keep_backups: bool,
) -> ExecutionResult:
    started = time.monotonic()
    if not plan.ok:
        messages = "; ".join(issue.message for issue in plan.errors)
        raise PlanError(
            f"install plan has {len(plan.errors)} error(s): {messages}",
            code="install.plan-blocked",
            details={"issues": [issue.to_dict() for issue in plan.errors]},
        )

    if plan.dry_run:
        skipped = [c.name for c in plan.components if c.action is ActionKind.SKIP]
        for cplan in plan.components:
            if cplan.action is ActionKind.SKIP:
                _emit(
                    progress,
                    "component-skipped",
                    f"skip {cplan.name} {cplan.version} ({cplan.reason})",
                    component=cplan.name,
                )
            else:
                _emit(
                    progress,
                    "component-planned",
                    f"{cplan.action.value} {cplan.name} {cplan.version} ({cplan.reason})",
                    component=cplan.name,
                )
        _emit(progress, "done", "dry-run complete; no files were changed")
        return ExecutionResult(
            ok=True,
            applied=False,
            operation=plan.operation.value,
            dry_run=True,
            skipped=skipped,
            manifest_path=str(paths.manifest_path),
            duration_seconds=time.monotonic() - started,
        )

    checksums = checksum_hooks or ChecksumHookManager()
    try:
        policy = ChecksumPolicy.parse(plan.checksum_policy)
    except ValueError:
        policy = ChecksumPolicy.VERIFY_IF_PRESENT

    total_units = sum(
        1 for cplan in plan.components if cplan.action is not ActionKind.SKIP for _ in cplan.artifacts
    )
    current_unit = 0
    working = clone_manifest(manifest)
    store = ManifestStore(
        paths.manifest_path,
        prefix=str(paths.prefix),
        platform_key=paths.platform.key,
    )
    lock = InstallLock(paths.state_dir / "install.lock")
    installed_names: List[str] = []
    skipped_names: List[str] = []
    files_written = 0
    bytes_written = 0
    txn: Optional[_Transaction] = None

    try:
        lock.acquire()
        txn = _Transaction(paths, "install")
        _emit(
            progress,
            "transaction-start",
            f"starting install transaction {txn.txn_id}",
            data={"transaction_id": txn.txn_id},
        )
        for comp_plan in plan.components:
            if comp_plan.action is ActionKind.SKIP:
                skipped_names.append(comp_plan.name)
                _emit(
                    progress,
                    "component-skipped",
                    f"skip {comp_plan.name} {comp_plan.version} ({comp_plan.reason})",
                    component=comp_plan.name,
                )
                continue

            comp = registry.get(comp_plan.name)
            previous = working.components.get(comp_plan.name)
            _emit(
                progress,
                "component-start",
                f"{comp_plan.action.value} {comp_plan.name} {comp_plan.version}",
                component=comp_plan.name,
                current=current_unit,
                total=total_units,
            )
            staged_files: List[Tuple[Path, str, str, bool, Optional[int], Optional[str], Optional[int]]] = []
            component_workdir = txn.workdir("stage", _safe_component_token(comp_plan.name))
            stage_root = component_workdir / "tree"

            for action in comp_plan.artifacts:
                if not action.available:
                    raise InstallError(
                        f"artifact {action.component}:{action.artifact} is unavailable",
                        component=action.component,
                        code="install.artifact-missing",
                    )
                current_unit += 1
                artifact_workdir = txn.workdir(
                    "stage", _safe_component_token(comp_plan.name), _safe_component_token(action.artifact)
                )
                _emit(
                    progress,
                    "artifact-start",
                    f"preparing {comp_plan.name}:{action.artifact}",
                    component=comp_plan.name,
                    artifact=action.artifact,
                    current=current_unit - 1,
                    total=total_units,
                )
                if action.kind == "generated":
                    staged, content = _prepare_generated(action, artifact_workdir)
                    expected_generated = action.sha256_expected or action.sha256_content or sha256_bytes(content)
                    result = checksums.verify_bytes(
                        content,
                        expected_generated,
                        component=action.component,
                        artifact=action.artifact,
                        source="generated",
                        policy=policy,
                        label=f"{comp_plan.name}:{action.artifact}",
                    )
                    mode = action.mode
                    if mode is None:
                        mode = 0o755 if action.executable else 0o644
                    staged_files.append(
                        (
                            staged,
                            action.relative_destination,
                            action.artifact,
                            True,
                            mode,
                            result.actual or sha256_bytes(content),
                            len(content),
                        )
                    )
                elif action.kind == "tree":
                    pairs = _prepare_tree(action, artifact_workdir, stage_root, checksums, policy)
                    for staged_path, rel_dest in pairs:
                        staged_files.append(
                            (
                                staged_path,
                                rel_dest,
                                action.artifact,
                                False,
                                None,
                                None,
                                None,
                            )
                        )
                elif action.kind == "archive":
                    pairs = _prepare_archive(
                        action,
                        artifact_workdir,
                        stage_root,
                        checksums,
                        policy,
                        progress,
                        current_unit,
                        total_units,
                    )
                    for staged_path, rel_dest in pairs:
                        staged_files.append(
                            (
                                staged_path,
                                rel_dest,
                                action.artifact,
                                False,
                                None,
                                None,
                                None,
                            )
                        )
                else:  # file (or legacy local archive handled above)
                    resolved = _resolved_from_action(action)
                    materialized = materialize(
                        resolved,
                        artifact_workdir,
                        checksums,
                        policy=policy,
                        on_progress=lambda done, size, _c=comp_plan.name, _a=action.artifact: _emit(
                            progress,
                            "artifact-progress",
                            f"fetching {_c}:{_a}",
                            component=_c,
                            artifact=_a,
                            current=current_unit,
                            total=total_units,
                            data={"bytes": done, "total_bytes": size},
                        ),
                    )
                    mode = action.mode
                    if mode is None and action.executable:
                        mode = 0o755
                    digest = None
                    if materialized.checksum is not None and materialized.checksum.actual:
                        digest = materialized.checksum.actual
                    staged_files.append(
                        (
                            materialized.path,
                            action.relative_destination,
                            action.artifact,
                            False,
                            mode,
                            digest,
                            materialized.size_bytes,
                        )
                    )
                _emit(
                    progress,
                    "artifact-done",
                    f"verified {comp_plan.name}:{action.artifact}",
                    component=comp_plan.name,
                    artifact=action.artifact,
                    current=current_unit,
                    total=total_units,
                )

            seen_rel = set()
            for _, rel_dest, _, _, _, _, _ in staged_files:
                normalized = rel_dest.replace("\\", "/")
                if normalized in seen_rel:
                    raise InstallError(
                        f"duplicate destination {rel_dest!r} in component {comp_plan.name}",
                        component=comp_plan.name,
                        code="install.duplicate-destination",
                    )
                seen_rel.add(normalized)

            records: List[FileRecord] = []
            for staged_path, rel_dest, artifact_name, generated, mode, digest, size in staged_files:
                record = _commit_staged_file(
                    txn,
                    paths.prefix,
                    staged_path,
                    rel_dest,
                    mode=mode,
                    artifact_name=artifact_name,
                    generated=generated,
                    digest=digest,
                    size=size,
                )
                records.append(record)
                files_written += 1
                bytes_written += record.size
            records.sort(key=lambda item: item.relative_path)
            now = utc_now()
            installed_record = InstalledComponent(
                name=comp.name,
                version=comp.version,
                installed_at=previous.installed_at if previous is not None else now,
                updated_at=now,
                files=records,
                dependencies=list(comp_plan.dependencies),
                source=(
                    plan.source_root
                    or (plan.source_url_base and f"url:{plan.source_url_base}")
                    or "generated"
                ),
                platform=paths.platform.key,
                metadata={
                    "action": comp_plan.action.value,
                    "reason": comp_plan.reason,
                    "category": comp.category,
                    "title": comp.title,
                },
            )
            working.components[comp.name] = installed_record
            working.prefix = str(paths.prefix)
            working.platform = paths.platform.key
            working.record_history(
                {
                    "event": "install-component",
                    "component": comp.name,
                    "version": comp.version,
                    "action": comp_plan.action.value,
                    "files": len(records),
                    "bytes": sum(r.size for r in records),
                    "transaction_id": txn.txn_id,
                    "timestamp": now,
                }
            )
            store.save(working)
            installed_names.append(comp.name)
            _emit(
                progress,
                "component-done",
                f"installed {comp.name} {comp.version} ({len(records)} file(s))",
                component=comp.name,
                current=current_unit,
                total=total_units,
                data={"files": len(records)},
            )

        if not installed_names and not skipped_names:
            _emit(progress, "done", "nothing to install")
        else:
            _emit(progress, "done", "install complete")
        txn.cleanup(keep_backups=keep_backups)
        # Publish the resulting manifest into the caller's object.
        _copy_manifest_state(manifest, working)
        result = ExecutionResult(
            ok=True,
            applied=True,
            operation=plan.operation.value,
            dry_run=False,
            installed=installed_names,
            skipped=skipped_names,
            files_written=files_written,
            bytes_written=bytes_written,
            transaction_id=txn.txn_id,
            manifest_path=str(paths.manifest_path),
            duration_seconds=time.monotonic() - started,
        )
        lock.release()
        return result
    except Exception as exc:
        if txn is None:
            lock.release()
            raise
        try:
            txn.rollback()
        except RollbackError as rollback_exc:
            _emit(
                progress,
                "rollback-failed",
                rollback_exc.message,
                level="error",
                data=rollback_exc.to_dict(),
            )
            lock.release()
            raise rollback_exc from exc
        _emit(
            progress,
            "rollback",
            f"rolled back transaction {txn.txn_id}",
            level="warning",
            data={"transaction_id": txn.txn_id},
        )
        lock.release()
        if isinstance(exc, InstallError):
            exc.details.setdefault("rolled_back", True)
            exc.details.setdefault("transaction_id", txn.txn_id)
            raise
        raise InstallError(
            f"install failed and was rolled back: {exc}",
            code="install.execution-failed",
            details={
                "rolled_back": True,
                "transaction_id": txn.txn_id,
                "error": str(exc),
            },
        ) from exc
    finally:
        # Ensure the lock is never leaked even on unusual exceptions.
        lock.release()


def _copy_manifest_state(target: InstallManifest, source: InstallManifest) -> None:
    target.schema_version = source.schema_version
    target.manifest_version = source.manifest_version
    target.prefix = source.prefix
    target.platform = source.platform
    target.created_at = source.created_at
    target.updated_at = source.updated_at
    target.components = source.components
    target.history = source.history


def _execute_uninstall(
    plan: InstallPlan,
    registry: ComponentRegistry,
    paths: PlatformPaths,
    manifest: InstallManifest,
    progress: ProgressReporter,
    keep_backups: bool,
) -> ExecutionResult:
    started = time.monotonic()
    if not plan.ok:
        messages = "; ".join(issue.message for issue in plan.errors)
        raise PlanError(
            f"uninstall plan has {len(plan.errors)} error(s): {messages}",
            code="install.plan-blocked",
            details={"issues": [issue.to_dict() for issue in plan.errors]},
        )
    if plan.dry_run:
        for cplan in plan.components:
            _emit(
                progress,
                "component-planned",
                f"remove {cplan.name} {cplan.version} ({cplan.reason})",
                component=cplan.name,
            )
        _emit(progress, "done", "dry-run complete; no files were changed")
        return ExecutionResult(
            ok=True,
            applied=False,
            operation=plan.operation.value,
            dry_run=True,
            manifest_path=str(paths.manifest_path),
            duration_seconds=time.monotonic() - started,
        )
    if not plan.components:
        _emit(progress, "done", "nothing to uninstall")
        return ExecutionResult(
            ok=True,
            applied=False,
            operation=plan.operation.value,
            dry_run=False,
            manifest_path=str(paths.manifest_path),
            duration_seconds=time.monotonic() - started,
        )

    working = clone_manifest(manifest)
    store = ManifestStore(
        paths.manifest_path,
        prefix=str(paths.prefix),
        platform_key=paths.platform.key,
    )
    lock = InstallLock(paths.state_dir / "install.lock")
    removed_names: List[str] = []
    files_removed = 0
    candidate_dirs: List[Path] = []
    total_units = sum(len((working.components.get(c.name).files if working.components.get(c.name) else [])) for c in plan.components)
    current_unit = 0
    txn: Optional[_Transaction] = None

    try:
        lock.acquire()
        txn = _Transaction(paths, "uninstall")
        _emit(
            progress,
            "transaction-start",
            f"starting uninstall transaction {txn.txn_id}",
            data={"transaction_id": txn.txn_id},
        )
        for comp_plan in plan.components:
            record = working.components.get(comp_plan.name)
            if record is None:
                continue
            _emit(
                progress,
                "component-start",
                f"remove {record.name} {record.version}",
                component=record.name,
                current=current_unit,
                total=total_units,
            )
            for file_record in record.files:
                current_unit += 1
                target = Path(file_record.path)
                if not _is_within(paths.prefix, target):
                    raise StateError(
                        f"manifest entry {target} is outside install prefix {paths.prefix}",
                        code="install.manifest-path-outside-prefix",
                        component=record.name,
                        details={"path": str(target), "prefix": str(paths.prefix)},
                    )
                if target.is_symlink():
                    raise StateError(
                        f"refusing to remove symlink tracked as a file: {target}",
                        code="install.uninstall-unsafe-symlink",
                        component=record.name,
                        details={"path": str(target)},
                    )
                if not target.exists():
                    continue
                if target.is_dir():
                    raise StateError(
                        f"tracked file path is now a directory: {target}",
                        code="install.uninstall-path-changed",
                        component=record.name,
                        details={"path": str(target)},
                    )
                actual = sha256_file(target)
                if actual != file_record.sha256 and not plan.force:
                    raise InstallError(
                        f"tracked file was modified since install: {target} (use --force to remove anyway)",
                        component=record.name,
                        code="install.uninstall-modified",
                        details={
                            "path": str(target),
                            "expected": file_record.sha256,
                            "actual": actual,
                        },
                    )
                txn.record_before_remove(target)
                target.unlink()
                files_removed += 1
                candidate_dirs.append(target.parent)
                _emit(
                    progress,
                    "artifact-done",
                    f"removed {file_record.relative_path or file_record.path}",
                    component=record.name,
                    current=current_unit,
                    total=total_units,
                )
            working.components.pop(record.name, None)
            working.prefix = str(paths.prefix)
            working.platform = paths.platform.key
            working.record_history(
                {
                    "event": "uninstall-component",
                    "component": record.name,
                    "version": record.version,
                    "files": len(record.files),
                    "transaction_id": txn.txn_id,
                    "timestamp": utc_now(),
                }
            )
            store.save(working)
            removed_names.append(record.name)
            _emit(
                progress,
                "component-done",
                f"removed {record.name} {record.version}",
                component=record.name,
                current=current_unit,
                total=total_units,
            )
        # Prune empty directories inside the prefix, deepest first.
        prefix_resolved = paths.prefix.resolve()
        directories = sorted(
            {path for path in candidate_dirs},
            key=lambda p: len(p.parts),
            reverse=True,
        )
        for directory in directories:
            current = directory
            while True:
                try:
                    if not _is_within(paths.prefix, current):
                        break
                    if current.resolve() == prefix_resolved:
                        break
                    if current.exists() and current.is_dir():
                        try:
                            current.rmdir()
                        except OSError:
                            break
                    parent = current.parent
                    if parent == current:
                        break
                    current = parent
                except OSError:
                    break
        txn.cleanup(keep_backups=keep_backups)
        _copy_manifest_state(manifest, working)
        _emit(progress, "done", "uninstall complete")
        result = ExecutionResult(
            ok=True,
            applied=True,
            operation=plan.operation.value,
            dry_run=False,
            removed=removed_names,
            files_removed=files_removed,
            transaction_id=txn.txn_id,
            manifest_path=str(paths.manifest_path),
            duration_seconds=time.monotonic() - started,
        )
        lock.release()
        return result
    except Exception as exc:
        if txn is None:
            lock.release()
            raise
        try:
            txn.rollback()
        except RollbackError as rollback_exc:
            _emit(
                progress,
                "rollback-failed",
                rollback_exc.message,
                level="error",
                data=rollback_exc.to_dict(),
            )
            lock.release()
            raise rollback_exc from exc
        _emit(
            progress,
            "rollback",
            f"rolled back transaction {txn.txn_id}",
            level="warning",
            data={"transaction_id": txn.txn_id},
        )
        lock.release()
        if isinstance(exc, InstallError):
            exc.details.setdefault("rolled_back", True)
            exc.details.setdefault("transaction_id", txn.txn_id)
            raise
        raise InstallError(
            f"uninstall failed and was rolled back: {exc}",
            code="install.execution-failed",
            details={
                "rolled_back": True,
                "transaction_id": txn.txn_id,
                "error": str(exc),
            },
        ) from exc
    finally:
        lock.release()


def execute_plan(
    plan: InstallPlan,
    registry: ComponentRegistry,
    paths: PlatformPaths,
    source: Optional[ArtifactSource],
    manifest: InstallManifest,
    *,
    progress: Optional[ProgressReporter] = None,
    checksum_hooks: Optional[ChecksumHookManager] = None,
    keep_backups: bool = False,
) -> ExecutionResult:
    """Execute an install or uninstall plan (dry-run plans are pure)."""
    reporter = ensure_reporter(progress)
    if plan.operation is Operation.UNINSTALL:
        return _execute_uninstall(
            plan, registry, paths, manifest, reporter, keep_backups
        )
    if plan.operation is Operation.INSTALL:
        return _execute_install(
            plan,
            registry,
            paths,
            source,
            manifest,
            reporter,
            checksum_hooks,
            keep_backups,
        )
    raise PlanError(
        f"cannot execute plan for operation {plan.operation.value!r}",
        code="install.operation-unsupported",
    )

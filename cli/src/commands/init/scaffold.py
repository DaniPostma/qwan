"""Filesystem planning and atomic project scaffolding."""

from __future__ import annotations

import os
import shutil
import subprocess
import tempfile
from pathlib import Path
from typing import Callable, Dict, List, Tuple

from .models import (
    InitOptions,
    InitResult,
    PlannedFile,
    ResolvedProject,
    ValidationError,
)
from .templates import render_files
from .validation import resolve_project


ProgressCallback = Callable[[str, float], None]


def _safe_relative(rel_path: str) -> Path:
    candidate = Path(rel_path)
    if candidate.is_absolute() or ".." in candidate.parts:
        raise ValidationError([f"internal error: unsafe generated path '{rel_path}'"])
    return candidate


def plan_project(options: InitOptions) -> InitResult:
    """Validate options and compute the full file plan without writing."""
    project = resolve_project(options)
    rendered = render_files(project)
    files: List[PlannedFile] = []
    for rel_path in sorted(rendered):
        rel = _safe_relative(rel_path)
        dest = project.directory / rel
        if dest.exists() and dest.is_dir():
            raise ValidationError(
                [f"cannot create file '{rel_path}': a directory already exists there"]
            )
        action = "overwrite" if dest.exists() else "create"
        files.append(
            PlannedFile(path=rel.as_posix(), content=rendered[rel_path], action=action)
        )
    return InitResult(
        project=project,
        dry_run=project.dry_run,
        files=files,
    )


def _write_atomic(dest: Path, content: str) -> None:
    dest.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(
        prefix=f".{dest.name}.", suffix=".tmp", dir=str(dest.parent)
    )
    temp_path = Path(temp_name)
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(content)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, dest)
    except BaseException:
        try:
            temp_path.unlink()
        except OSError:
            pass
        raise


def _missing_directories(project: ResolvedProject, files: List[PlannedFile]) -> List[Path]:
    """Return directories that must be created, shallowest first."""
    needed: set[Path] = {project.directory}
    for planned in files:
        needed.add((project.directory / planned.path).parent)
    missing: List[Path] = []
    for directory in sorted(needed, key=lambda p: (len(p.parts), str(p))):
        if not directory.exists():
            missing.append(directory)
    return missing


def _git_init(
    project: ResolvedProject, result: InitResult, progress: ProgressCallback | None
) -> None:
    if not project.git:
        result.git_status = "skipped"
        result.git_message = "git repository not requested"
        return

    git_dir = project.directory / ".git"
    if git_dir.exists():
        result.git_status = "already_initialized"
        result.git_message = f"existing git repository detected at {project.directory}"
        return

    git_bin = shutil.which("git")
    if git_bin is None:
        result.git_status = "failed"
        result.errors.append(
            "git executable was not found on PATH; install git or rerun without --git"
        )
        return

    if progress:
        progress("Initializing git repository", 0.9)
    try:
        completed = subprocess.run(
            [git_bin, "init", "--quiet"],
            cwd=str(project.directory),
            capture_output=True,
            text=True,
            timeout=30,
            check=False,
        )
    except (OSError, subprocess.SubprocessError) as exc:
        result.git_status = "failed"
        result.errors.append(f"git init failed: {exc}")
        return
    if completed.returncode != 0:
        detail = (completed.stderr or completed.stdout or "").strip()
        result.git_status = "failed"
        message = f"git init exited with status {completed.returncode}"
        if detail:
            message += f": {detail}"
        result.errors.append(message)
        return
    result.git_status = "initialized"
    result.git_message = f"initialized empty git repository in {project.directory}"


def write_plan(
    plan: InitResult,
    progress: ProgressCallback | None = None,
) -> InitResult:
    """Execute a plan, writing files atomically (or reporting a dry run)."""
    project = plan.project
    result = InitResult(
        project=project,
        dry_run=project.dry_run,
        files=list(plan.files),
    )

    if project.dry_run:
        if project.git:
            if shutil.which("git") is None:
                result.warnings.append(
                    "git executable was not found on PATH; --git would fail"
                )
            result.git_status = "would_initialize"
            result.git_message = "dry run: would run 'git init' in the project directory"
        else:
            result.git_status = "skipped"
            result.git_message = "dry run: git init not requested"
        if progress:
            progress("Dry run complete", 1.0)
        return result

    try:
        if progress:
            progress("Preparing project directories", 0.05)
        missing_dirs = _missing_directories(project, result.files)
        project.directory.mkdir(parents=True, exist_ok=True)
        for directory in missing_dirs:
            directory.mkdir(parents=True, exist_ok=True)
            try:
                rel = directory.relative_to(project.directory)
                result.created_dirs.append(rel.as_posix() or ".")
            except ValueError:
                result.created_dirs.append(str(directory))
    except OSError as exc:
        result.errors.append(f"failed to create project directories: {exc}")
        return result

    total_files = max(len(result.files), 1)
    written: List[PlannedFile] = []
    for index, planned in enumerate(result.files):
        if progress:
            label = f"Writing {planned.path}"
            progress(label, 0.15 + 0.7 * (index / total_files))
        dest = project.directory / planned.path
        try:
            _write_atomic(dest, planned.content)
        except OSError as exc:
            result.errors.append(f"failed to write '{planned.path}': {exc}")
            break
        written.append(planned)
    result.files = written

    if result.errors:
        return result

    if progress:
        progress("Finalizing project", 0.88)
    _git_init(project, result, progress)
    if progress:
        progress("Project ready", 1.0)
    return result


def execute_init(
    options: InitOptions, progress: ProgressCallback | None = None
) -> InitResult:
    """Plan and execute project creation in one call."""
    plan = plan_project(options)
    return write_plan(plan, progress=progress)


def plan_summary(plan: InitResult) -> Dict[str, str]:
    """Small mapping used by Rich and Textual summaries."""
    project = plan.project
    return {
        "name": project.name,
        "model": project.model_name,
        "template": project.template,
        "directory": project.display_directory,
        "spec": project.spec_path,
        "compiled": project.compiled_path,
        "dataset": project.dataset,
        "git": "yes" if project.git else "no",
        "force": "yes" if project.force else "no",
    }

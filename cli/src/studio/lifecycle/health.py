"""Health aggregation, safe doctor fixes, and watch snapshots.

This module sits above :mod:`studio.lifecycle.doctor` and adds the pieces the
command layer needs to behave like the installer diagnostics contract:

* safe automatic fixes (``doctor --fix``) limited to missing QWAN state/cache
  directories and stale temporary files/locks;
* a stable machine-readable payload shape for ``--json`` output and NDJSON
  watch snapshots;
* interval validation and a small, injectable watch loop that never crashes
  the process when a single diagnostic run fails.
"""

from __future__ import annotations

from dataclasses import dataclass, field
import os
from pathlib import Path
import time
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .models import EXIT_FAIL, EXIT_OK, EXIT_USAGE, CheckResult, HealthReport, LifecycleError, Status, utc_now
from .paths import (
    cache_dir,
    config_dir,
    data_dir,
    toolchain_root,
    state_dir,
)


MIN_INTERVAL = 0.5
MAX_INTERVAL = 60.0
DEFAULT_INTERVAL = 2.0
STALE_TEMP_SECONDS = 24 * 60 * 60
STALE_LOCK_SECONDS = 24 * 60 * 60


SPEC_CHECK_ALIASES: dict[str, str] = {
    # Installer/runtime/studio/config layers.
    "config.load": "config.files",
    "config.values": "config.env",
    "paths.home": "installer.layout",
    "paths.write": "path.writable",
    "paths.project": "installer.layout",
    "python.version": "runtime.python",
    "deps.textual": "runtime.python",
    "deps.rich": "runtime.python",
    "terminal.tty": "path.environment",
    "terminal.color": "path.environment",
    "terminal.unicode": "path.environment",
    "toolchain.compiler": "runtime.toolchain",
    "toolchain.runtime": "runtime.toolchain",
    "toolchain.studio": "runtime.toolchain",
    "toolchain.version": "runtime.toolchain",
    "artifact.current": "runtime.toolchain",
    "backend.capabilities": "runtime.executables",
    "locks.stale": "runtime.toolchain",
    "serve.port": "config.env",
    "plugins.load": "config.files",
    "plugins.trust": "config.files",
    # Our own grouped ids are accepted verbatim as aliases.
    "installer": "installer.manifest",
    "runtime": "runtime.executables",
    "studio": "studio.assets",
    "config": "config.files",
    "completions": "completions.files",
    "path": "path.environment",
    "models": "models.directories",
    "indexes": "indexes.files",
}


@dataclass
class FixRecord:
    """One attempted safe fix."""

    action: str
    path: str
    status: str = "fixed"
    message: str = ""

    @property
    def ok(self) -> bool:
        return self.status in {"fixed", "skipped", "planned"}

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action,
            "path": self.path,
            "status": self.status,
            "message": self.message,
        }


def expand_check_selectors(selectors: Sequence[str]) -> list[str]:
    """Translate documented stable doctor ids into lifecycle check ids.

    Unknown selectors are left untouched so the doctor registry can report them
    through its selector warnings instead of silently dropping them.
    """

    expanded: list[str] = []
    for raw in selectors:
        token = str(raw or "").strip()
        if not token:
            continue
        mapped = SPEC_CHECK_ALIASES.get(token)
        expanded.append(mapped or token)
    return expanded


def validate_interval(value: Any, *, watch: bool) -> float:
    """Validate ``--interval`` and reject it when ``--watch`` is absent."""

    if not watch:
        return DEFAULT_INTERVAL
    try:
        interval = float(value)
    except (TypeError, ValueError):
        raise LifecycleError(
            f"invalid --interval value: {value!r}",
            code="E_USAGE",
            exit_code=EXIT_USAGE,
            hints=["use a number between 0.5 and 60.0 seconds"],
        )
    if interval < MIN_INTERVAL or interval > MAX_INTERVAL:
        raise LifecycleError(
            f"--interval must be between {MIN_INTERVAL:g} and {MAX_INTERVAL:g} seconds",
            code="E_USAGE",
            exit_code=EXIT_USAGE,
            hints=["use a number between 0.5 and 60.0 seconds"],
        )
    return interval


def _safe_mkdir(path: Path, action: str, *, dry_run: bool, records: list[FixRecord]) -> None:
    try:
        if path.is_dir():
            return
        if path.exists() or os.path.islink(path):
            records.append(
                FixRecord(action, str(path), "skipped", "path exists and is not a directory")
            )
            return
        if dry_run:
            records.append(FixRecord(action, str(path), "planned", "directory would be created"))
            return
        path.mkdir(parents=True, exist_ok=True)
        records.append(FixRecord(action, str(path), "fixed", "created missing directory"))
    except OSError as exc:
        records.append(
            FixRecord(action, str(path), "failed", f"{type(exc).__name__}: {exc}")
        )


def _read_pid(path: Path) -> Optional[int]:
    try:
        with open(path, "r", encoding="utf-8", errors="replace") as handle:
            first = handle.readline().strip()
    except OSError:
        return None
    if not first:
        return None
    token = first.split()[0]
    try:
        pid = int(token)
    except ValueError:
        return None
    return pid if pid > 0 else None


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return True
    return True


def _lock_is_stale(path: Path, now: float, stale_after: float) -> tuple[bool, str]:
    try:
        stat = path.stat()
    except OSError:
        return False, ""
    age = now - stat.st_mtime
    pid = _read_pid(path)
    if pid is not None:
        if not _pid_alive(pid):
            return True, f"lock owner pid {pid} is not running"
        return False, ""
    if age > stale_after:
        return True, "lock file is unreadable and older than the stale threshold"
    return False, ""


def _remove_entry(path: Path, action: str, reason: str, *, dry_run: bool, records: list[FixRecord]) -> None:
    if dry_run:
        records.append(FixRecord(action, str(path), "planned", reason))
        return
    try:
        if path.is_dir() and not path.is_symlink():
            # Only remove empty/known staging directories recursively when the
            # caller already limited scanning to a staging root; still refuse
            # to follow symlinks.
            for child in sorted(path.iterdir()):
                if child.is_dir() and not child.is_symlink():
                    _remove_entry(child, action, reason, dry_run=dry_run, records=records)
                else:
                    child.unlink()
            path.rmdir()
        else:
            path.unlink()
        records.append(FixRecord(action, str(path), "fixed", reason))
    except OSError as exc:
        records.append(
            FixRecord(action, str(path), "failed", f"{type(exc).__name__}: {exc}")
        )


def apply_safe_fixes(
    *,
    env: Optional[Mapping[str, str]] = None,
    workspace: Optional[str] = None,
    now: Optional[float] = None,
    stale_temp_seconds: float = STALE_TEMP_SECONDS,
    stale_lock_seconds: float = STALE_LOCK_SECONDS,
    dry_run: bool = False,
) -> list[FixRecord]:
    """Apply only safe, documented automatic fixes.

    Safe fixes never edit configuration, specs, models, artifacts, plugins, or
    project files.  They only create QWAN state/cache/log directories and
    remove stale temporary directories/files and dead lock files inside
    QWAN-managed locations.
    """

    current = time.time() if now is None else float(now)
    records: list[FixRecord] = []
    source = os.environ if env is None else env

    for path, action in (
        (state_dir(source), "create-state-dir"),
        (state_dir(source) / "studio", "create-studio-state-dir"),
        (cache_dir(source), "create-cache-dir"),
        (state_dir(source) / "logs", "create-logs-dir"),
    ):
        _safe_mkdir(path, action, dry_run=dry_run, records=records)

    toolchain = toolchain_root(source)
    staging = toolchain / "staging"
    if staging.is_dir():
        try:
            entries = sorted(staging.iterdir(), key=lambda item: item.name)
        except OSError:
            entries = []
        for entry in entries:
            try:
                age = current - entry.lstat().st_mtime
            except OSError:
                continue
            if age <= stale_temp_seconds:
                continue
            _remove_entry(
                entry,
                "remove-stale-staging",
                f"older than {int(stale_temp_seconds)}s",
                dry_run=dry_run,
                records=records,
            )

    # Scan a small, explicit set of QWAN-managed directories for leftover
    # temporary files matching the lifecycle naming convention.  Never recurse
    # into models, projects, config, or artifact payload trees.
    for directory, action in (
        (cache_dir(source), "remove-stale-temp"),
        (toolchain, "remove-stale-temp"),
        (state_dir(source), "remove-stale-temp"),
    ):
        if not directory.is_dir():
            continue
        try:
            entries = sorted(directory.iterdir(), key=lambda item: item.name)
        except OSError:
            continue
        for entry in entries:
            name = entry.name
            is_temp = (
                name.endswith(".tmp")
                or ".tmp-" in name
                or name.startswith("qwan-lifecycle-")
                or name.startswith(".current.tmp-")
            )
            if not is_temp:
                continue
            try:
                age = current - entry.lstat().st_mtime
            except OSError:
                continue
            if age <= stale_temp_seconds:
                continue
            _remove_entry(
                entry,
                action,
                f"stale temporary file older than {int(stale_temp_seconds)}s",
                dry_run=dry_run,
                records=records,
            )

    lock_candidates = [
        toolchain / ".lifecycle.lock",
        toolchain / "lock",
    ]
    for lock in lock_candidates:
        if not lock.is_file():
            continue
        stale, reason = _lock_is_stale(lock, current, stale_lock_seconds)
        if not stale:
            continue
        _remove_entry(
            lock,
            "remove-stale-lock",
            reason or "stale lock",
            dry_run=dry_run,
            records=records,
        )

    # Project-local temporary files created by lifecycle tooling only; the
    # project itself (config, sources, models) is never modified.
    if workspace:
        project = Path(workspace).expanduser()
        if project.is_dir():
            try:
                entries = sorted(project.iterdir(), key=lambda item: item.name)
            except OSError:
                entries = []
            for entry in entries:
                if not entry.name.startswith(".qwan-tmp-"):
                    continue
                try:
                    age = current - entry.lstat().st_mtime
                except OSError:
                    continue
                if age <= stale_temp_seconds:
                    continue
                _remove_entry(
                    entry,
                    "remove-stale-project-temp",
                    f"stale QWAN temp older than {int(stale_temp_seconds)}s",
                    dry_run=dry_run,
                    records=records,
                )

    return records


def check_status_counts(report: HealthReport) -> dict[str, int]:
    counts = {"ok": 0, "warn": 0, "fail": 0, "skip": 0}
    for check in report.checks:
        counts[check.status.value] = counts.get(check.status.value, 0) + 1
    return counts


def health_exit_code(
    report: HealthReport,
    *,
    strict: bool = False,
    permission_failure: bool = False,
) -> int:
    """Map a report to the command exit code documented by the spec."""

    if permission_failure:
        return 6
    counts = check_status_counts(report)
    if counts.get("fail", 0):
        return EXIT_FAIL
    if strict and counts.get("warn", 0):
        return EXIT_FAIL
    return EXIT_OK


def build_health_data(
    report: HealthReport,
    *,
    fixes: Optional[Sequence[FixRecord | Mapping[str, Any]]] = None,
    verbose: bool = False,
) -> dict[str, Any]:
    """Return the stable ``doctor --json`` data payload."""

    checks: list[dict[str, Any]] = []
    for check in report.checks:
        item = check.to_dict()
        if not verbose:
            # Keep ids, status, summary, hints, and fixable/detail minimally but
            # retain full check data for programmatic consumers.
            pass
        checks.append(item)
    payload: dict[str, Any] = {
        "checked_at": report.checked_at,
        "overall": report.overall.value,
        "summary": report.summary(),
        "checks": checks,
        "filtered_by": list(report.filtered_by),
        "metadata": dict(report.metadata),
    }
    if fixes is not None:
        payload["fixes"] = [
            record.to_dict() if isinstance(record, FixRecord) else dict(record)
            for record in fixes
        ]
    return payload


def render_plain_checks(report: HealthReport, *, verbose: bool = False) -> str:
    lines: list[str] = []
    for check in report.checks:
        token = check.status.value.upper()
        lines.append(f"[{token}] {check.id}: {check.summary}")
        if verbose or check.status in {Status.WARN, Status.FAIL}:
            for detail in check.details:
                lines.append(f"    {detail}")
            for hint in check.hints:
                lines.append(f"    hint: {hint}")
    summary = report.summary()
    lines.append(
        f"summary: {summary.get('ok', 0)} ok, {summary.get('warn', 0)} warn, "
        f"{summary.get('fail', 0)} fail, {summary.get('skip', 0)} skip "
        f"(overall: {report.overall.value})"
    )
    return "\n".join(lines) + "\n"


def render_watch_snapshot(
    report: HealthReport,
    *,
    sequence: int = 0,
    fixes: Optional[Sequence[FixRecord | Mapping[str, Any]]] = None,
    timestamp: Optional[str] = None,
) -> dict[str, Any]:
    """Build one watch snapshot envelope for NDJSON output."""

    return {
        "schema": "qwan.studio.lifecycle.doctor.watch.v1",
        "sequence": int(sequence),
        "timestamp": timestamp or utc_now(),
        "data": build_health_data(report, fixes=fixes),
    }


WatchRunner = Callable[[], HealthReport]
WatchEmitter = Callable[[HealthReport, int, str], None]


def run_watch(
    runner: WatchRunner,
    emitter: WatchEmitter,
    *,
    interval: float = DEFAULT_INTERVAL,
    max_iterations: Optional[int] = None,
    should_stop: Optional[Callable[[], bool]] = None,
    sleep: Callable[[float], None] = time.sleep,
    clock: Callable[[], float] = time.monotonic,
    on_error: Optional[Callable[[Exception], None]] = None,
) -> int:
    """Run a polling watch loop until stopped.

    The emitter receives ``(report, sequence, timestamp)``.  A failure in one
    run is passed to ``on_error`` and does not abort the watch; the loop ends
    when ``should_stop`` is true, ``max_iterations`` runs have completed, or
    the emitter raises ``KeyboardInterrupt``.
    """

    iterations = 0
    sequence = 0
    next_tick = clock()
    try:
        while True:
            if should_stop is not None and should_stop():
                break
            try:
                report = runner()
            except KeyboardInterrupt:
                break
            except Exception as exc:  # keep the dashboard alive on transient errors
                if on_error is not None:
                    try:
                        on_error(exc)
                    except Exception:
                        pass
                report = HealthReport(
                    checks=[
                        CheckResult(
                            id="lifecycle.watch",
                            group="runtime",
                            title="Doctor watch",
                            status=Status.FAIL,
                            summary=f"diagnostic run failed: {type(exc).__name__}: {exc}",
                            hints=["re-run without --watch to inspect the failure"],
                        )
                    ],
                    metadata={"watch_error": f"{type(exc).__name__}: {exc}"},
                )
            timestamp = utc_now()
            try:
                emitter(report, sequence, timestamp)
            except KeyboardInterrupt:
                break
            except BrokenPipeError:
                break
            sequence += 1
            iterations += 1
            if max_iterations is not None and iterations >= max_iterations:
                break
            next_tick += max(0.05, float(interval))
            remaining = next_tick - clock()
            if remaining > 0:
                try:
                    sleep(remaining)
                except KeyboardInterrupt:
                    break
            if should_stop is not None and should_stop():
                break
    except KeyboardInterrupt:
        pass
    return EXIT_OK


def first_permission_failure(report: HealthReport) -> bool:
    """Whether any check failed specifically because of a permission error."""

    needles = ("permission denied", "not writable", "cannot write", "eacces", "eperm")
    for check in report.checks:
        if check.status is not Status.FAIL:
            continue
        blob = " ".join([check.summary or "", *check.details]).lower()
        if any(needle in blob for needle in needles):
            return True
    return False


__all__ = [
    "DEFAULT_INTERVAL",
    "FixRecord",
    "MAX_INTERVAL",
    "MIN_INTERVAL",
    "SPEC_CHECK_ALIASES",
    "apply_safe_fixes",
    "build_health_data",
    "check_status_counts",
    "expand_check_selectors",
    "first_permission_failure",
    "health_exit_code",
    "render_plain_checks",
    "render_watch_snapshot",
    "run_watch",
    "validate_interval",
]

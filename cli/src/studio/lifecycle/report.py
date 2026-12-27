"""Plain, Rich, Markdown, and export renderers for lifecycle reports."""

from __future__ import annotations

import json
import os
from pathlib import Path
import tempfile
from typing import Any, Iterable, Mapping, Optional, TextIO

from .models import (
    EXIT_OK,
    HealthReport,
    Status,
    UninstallPlan,
    UninstallResult,
    UpdatePlan,
    UpdateResult,
)
from .paths import human_bytes


STATUS_GLYPHS = {
    Status.OK: "[ok]",
    Status.WARN: "[warn]",
    Status.FAIL: "[fail]",
    Status.SKIP: "[skip]",
}

STATUS_MARKERS = {
    "ok": "PASS",
    "warn": "WARN",
    "fail": "FAIL",
    "skip": "SKIP",
}


def _ensure_newline(text: str) -> str:
    return text if text.endswith("\n") else text + "\n"


def atomic_write_text(path: str | os.PathLike[str], text: str) -> Path:
    target = Path(path).expanduser()
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, temp_name = tempfile.mkstemp(prefix=f".{target.name}.", suffix=".tmp", dir=str(target.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(temp_name, target)
    except BaseException:
        try:
            os.unlink(temp_name)
        except OSError:
            pass
        raise
    return target


def render_health_text(report: HealthReport, *, verbose: bool = False) -> str:
    lines: list[str] = []
    summary = report.summary()
    lines.append(f"QWAN Studio doctor - {report.checked_at}")
    lines.append(
        f"summary: {summary.get('ok', 0)} ok, {summary.get('warn', 0)} warn, "
        f"{summary.get('fail', 0)} fail, {summary.get('skip', 0)} skip "
        f"(overall: {report.overall.value})"
    )
    if report.filtered_by:
        lines.append("filtered by: " + ", ".join(report.filtered_by))
    groups = report.grouped()
    for group in sorted(groups):
        lines.append("")
        lines.append(f"[{group}]")
        for check in groups[group]:
            marker = STATUS_MARKERS.get(check.status.value, check.status.value.upper())
            lines.append(f"  {marker:4s} {check.id:<28s} {check.summary}")
            if check.status in {Status.FAIL, Status.WARN} or verbose:
                for detail in check.details:
                    lines.append(f"       - {detail}")
                for hint in check.hints:
                    lines.append(f"       hint: {hint}")
    failing = report.failing_checks()
    if failing:
        lines.append("")
        lines.append("remediation:")
        for check in failing:
            if check.hints:
                lines.append(f"  {check.id}: {check.hints[0]}")
    return _ensure_newline("\n".join(lines))


def render_health_markdown(report: HealthReport) -> str:
    summary = report.summary()
    lines = [
        f"# QWAN Studio Doctor Report",
        "",
        f"- Checked at: `{report.checked_at}`",
        f"- Overall: **{report.overall.value.upper()}**",
        f"- Summary: {summary.get('ok', 0)} ok, {summary.get('warn', 0)} warn, "
        f"{summary.get('fail', 0)} fail, {summary.get('skip', 0)} skip",
        "",
    ]
    groups = report.grouped()
    for group in sorted(groups):
        lines.append(f"## {group}")
        lines.append("")
        lines.append("| Status | Check | Summary | Remediation |")
        lines.append("| --- | --- | --- | --- |")
        for check in groups[group]:
            hints = "<br>".join(h.replace("|", "\\|") for h in check.hints)
            summary_text = check.summary.replace("|", "\\|")
            lines.append(
                f"| {check.status.value} | `{check.id}` | {summary_text} | {hints} |"
            )
        lines.append("")
    return _ensure_newline("\n".join(lines))


def render_health_rich(report: HealthReport) -> bool:
    """Print a Rich table when Rich is available; return False otherwise."""

    try:
        from rich.console import Console
        from rich.table import Table
    except Exception:
        return False
    console = Console(highlight=False)
    summary = report.summary()
    table = Table(title=f"QWAN Studio doctor ({summary.get('ok', 0)} ok, {summary.get('warn', 0)} warn, {summary.get('fail', 0)} fail)")
    table.add_column("Status", no_wrap=True)
    table.add_column("Group", no_wrap=True)
    table.add_column("Check")
    table.add_column("Summary")
    table.add_column("Hint")
    styles = {"ok": "green", "warn": "yellow", "fail": "red", "skip": "dim"}
    for check in report.checks:
        table.add_row(
            f"[{styles.get(check.status.value, 'white')}]{check.status.value}[/]",
            check.group,
            check.id,
            check.summary,
            check.hints[0] if check.hints else "",
        )
    console.print(table)
    return True


def render_update_plan(plan: UpdatePlan) -> str:
    lines = [
        f"QWAN Studio update plan ({'dry-run' if plan.dry_run else 'ready'})",
        f"  current:          {plan.current}",
        f"  available:        {plan.available}",
        f"  channel:          {plan.channel}",
        f"  action:           {plan.action}",
        f"  update available: {'yes' if plan.update_available else 'no'}",
        f"  allowed:          {'yes' if plan.allowed else 'no'}",
    ]
    if plan.downgrade:
        lines.append("  downgrade:        yes")
    if plan.id:
        lines.append(f"  id:               {plan.id}")
    if plan.target:
        lines.append(f"  target:           {plan.target}")
    if plan.previous_id:
        lines.append(f"  previous:         {plan.previous_id}")
    if plan.artifact:
        art = plan.artifact
        if art.digest:
            lines.append(f"  artifact digest:  {art.digest}")
        if art.source:
            lines.append(f"  source:           {art.source}")
    if plan.reason:
        lines.append(f"  reason:           {plan.reason}")
    for warning in plan.warnings:
        lines.append(f"  warning:          {warning}")
    if plan.restart_hint:
        lines.append(f"  restart hint:     {plan.restart_hint}")
    return _ensure_newline("\n".join(lines))


def render_update_result(result: UpdateResult) -> str:
    lines = [
        f"QWAN Studio update: {result.action} ({result.status.value})",
        f"  current:          {result.current}",
        f"  available:        {result.available}",
        f"  channel:          {result.channel}",
        f"  update available: {'yes' if result.update_available else 'no'}",
    ]
    if result.downgrade:
        lines.append("  downgrade:        yes")
    if result.id:
        lines.append(f"  id:               {result.id}")
    if result.target:
        lines.append(f"  target:           {result.target}")
    if result.previous_id:
        lines.append(f"  previous:         {result.previous_id}")
    if result.rollback_id:
        lines.append(f"  rollback id:      {result.rollback_id}")
    if result.dry_run:
        lines.append("  dry-run:          yes (nothing written)")
    if result.checksum_verified:
        lines.append("  checksum:         verified")
    if result.signatures_verified:
        lines.append("  signature:        verified (ed25519)")
    if result.changelog:
        lines.append("")
        lines.append("changelog:")
        for line in result.changelog.rstrip().splitlines():
            lines.append(f"  {line}")
    if result.message:
        lines.append(f"  message:          {result.message}")
    if result.error:
        lines.append(f"  error:            {result.error}")
    for warning in result.warnings:
        lines.append(f"  warning:          {warning}")
    if result.restart_hint:
        lines.append(f"  restart hint:     {result.restart_hint}")
    return _ensure_newline("\n".join(lines))


def render_uninstall_plan(plan: UninstallPlan) -> str:
    lines = [f"QWAN Studio uninstall plan ({'dry-run' if plan.dry_run else 'ready'})"]
    lines.append(f"  bin dir:     {plan.bin_dir}")
    lines.append(f"  data dir:    {plan.data_dir}")
    lines.append(f"  config dir:  {plan.config_dir}")
    lines.append(f"  keep config: {'yes' if plan.keep_config else 'no'}")
    lines.append(f"  keep data:   {'yes' if plan.keep_data else 'no'}")
    if plan.manifests:
        lines.append("  manifests:   " + ", ".join(plan.manifests))
    lines.append("")
    if not plan.actions:
        lines.append("  no removable paths found")
    for action in plan.actions:
        detail = action.reason
        lines.append(
            f"  [{action.kind}/{action.category}] {action.path} "
            f"({human_bytes(action.size_bytes)}; {detail})"
        )
    if plan.preserved:
        lines.append("")
        lines.append("preserved:")
        for item in plan.preserved:
            lines.append(f"  {item.path} ({item.category}: {item.reason})")
    for warning in plan.warnings:
        lines.append(f"  warning: {warning}")
    for error in plan.errors:
        lines.append(f"  error:   {error}")
    lines.append(f"planned size: {human_bytes(plan.planned_bytes)}")
    return _ensure_newline("\n".join(lines))


def render_uninstall_result(result: UninstallResult) -> str:
    lines = [f"QWAN Studio uninstall ({result.status.value}{', dry-run' if result.dry_run else ''})"]
    for action in result.removed:
        lines.append(
            f"  {action.status:8s} {action.kind:9s} {action.path} "
            f"({human_bytes(action.bytes_freed or action.size_bytes)})"
        )
    if not result.removed:
        lines.append("  no paths were removed")
    if result.kept:
        lines.append("preserved:")
        for entry in result.kept:
            path = entry.get("path", "") if isinstance(entry, Mapping) else str(entry)
            reason = entry.get("reason", "") if isinstance(entry, Mapping) else ""
            lines.append(f"  {path} {('(' + reason + ')') if reason else ''}".rstrip())
    for warning in result.warnings:
        lines.append(f"  warning: {warning}")
    for error in result.errors:
        lines.append(f"  error:   {error}")
    lines.append(f"bytes freed: {human_bytes(result.bytes_freed)}")
    if result.leftovers:
        lines.append("leftovers:")
        for item in result.leftovers:
            lines.append(
                f"  [{item.category}/{item.kind}] {item.path} "
                f"({human_bytes(item.size_bytes)}; {item.reason})"
            )
        lines.append(f"leftover bytes: {human_bytes(result.leftover_bytes)}")
    else:
        lines.append("leftovers: none")
    if result.package_hint:
        lines.append(result.package_hint)
    return _ensure_newline("\n".join(lines))


def print_text(text: str, stream: Optional[TextIO] = None) -> None:
    import sys

    target = stream or sys.stdout
    try:
        target.write(text)
        target.flush()
    except OSError:
        pass


def export_report(
    payload: Mapping[str, Any] | HealthReport | UninstallResult | UpdateResult,
    path: str | os.PathLike[str],
    *,
    fmt: Optional[str] = None,
    rendered_text: Optional[str] = None,
) -> Path:
    """Export a diagnostic/update/uninstall report atomically to *path*.

    Format is inferred from extension unless explicitly supplied.
    """

    target = Path(path).expanduser()
    chosen = (fmt or "").strip().lower()
    if not chosen or chosen == "auto":
        ext = target.suffix.lower()
        chosen = {".json": "json", ".md": "markdown", ".markdown": "markdown", ".txt": "text", ".log": "text"}.get(ext, "text")
    if chosen in {"md"}:
        chosen = "markdown"
    if chosen not in {"json", "markdown", "text"}:
        raise ValueError(f"unsupported report format: {fmt!r}")
    if chosen == "json":
        if isinstance(payload, HealthReport):
            data = payload.to_json() + "\n"
        elif hasattr(payload, "to_dict"):
            data = json.dumps(payload.to_dict(), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
        else:
            data = json.dumps(dict(payload), indent=2, sort_keys=True, ensure_ascii=False) + "\n"
    elif chosen == "markdown":
        if isinstance(payload, HealthReport):
            data = render_health_markdown(payload)
        elif rendered_text is not None:
            data = rendered_text
        elif isinstance(payload, UninstallResult):
            data = "# QWAN Studio Uninstall Report\n\n```text\n" + render_uninstall_result(payload) + "```\n"
        elif isinstance(payload, UpdateResult):
            data = "# QWAN Studio Update Report\n\n```text\n" + render_update_result(payload) + "```\n"
        else:
            data = "# QWAN Studio Report\n\n```json\n" + json.dumps(
                payload.to_dict() if hasattr(payload, "to_dict") else dict(payload),
                indent=2,
                sort_keys=True,
                ensure_ascii=False,
            ) + "\n```\n"
    else:
        if rendered_text is not None:
            data = rendered_text
        elif isinstance(payload, HealthReport):
            data = render_health_text(payload)
        else:
            data = render_health_text(HealthReport()) if isinstance(payload, HealthReport) else json.dumps(
                payload.to_dict() if hasattr(payload, "to_dict") else dict(payload),
                indent=2,
                sort_keys=True,
                ensure_ascii=False,
            ) + "\n"
    return atomic_write_text(target, _ensure_newline(data))

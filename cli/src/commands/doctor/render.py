"""Plain-text, Markdown, and Rich renderers for doctor reports."""

from __future__ import annotations

import os
import sys
from typing import Any, Optional, TextIO

from .models import DoctorReport, FixStatus, Severity

SEVERITY_ORDER = {"fail": 0, "warn": 1, "pass": 2, "skip": 3}
SEVERITY_LABEL = {
    "pass": "PASS",
    "warn": "WARN",
    "fail": "FAIL",
    "skip": "SKIP",
}
ASCII_GLYPHS = {"pass": "[ok]", "warn": "[!]", "fail": "[x]", "skip": "[-]", "bar": "="}
UNICODE_GLYPHS = {"pass": "✔", "warn": "▲", "fail": "✖", "skip": "○", "bar": "━"}


def detect_glyph_mode(env: Optional[dict[str, str]] = None, is_tty: Optional[bool] = None) -> str:
    """Return ``unicode`` or ``ascii`` based on locale/terminal hints."""

    env = env if env is not None else os.environ
    if env.get("QWAN_ASCII") in {"1", "true", "yes", "on"}:
        return "ascii"
    lang = (env.get("LC_ALL") or env.get("LC_CTYPE") or env.get("LANG") or "").lower()
    if "utf-8" in lang or "utf8" in lang:
        return "unicode"
    encoding = (getattr(sys.stdout, "encoding", "") or "").lower().replace("-", "")
    if encoding == "utf8":
        return "unicode"
    return "ascii"


def glyphs_for(env: Optional[dict[str, str]] = None) -> dict[str, str]:
    return UNICODE_GLYPHS if detect_glyph_mode(env) == "unicode" else ASCII_GLYPHS


def render_report_text(
    report: DoctorReport,
    *,
    include_details: bool = True,
    use_glyphs: Optional[bool] = None,
) -> str:
    """Render a report as plain text (no Rich dependency)."""

    glyphs = glyphs_for() if use_glyphs is not False else ASCII_GLYPHS
    lines: list[str] = []
    lines.append("QWAN Doctor Report")
    lines.append("=" * 72)
    lines.append(f"qwan version : {report.qwan_version}")
    lines.append(f"overall      : {report.overall_severity.value.upper()} ({report.overall_status})")
    lines.append(f"exit code    : {report.exit_code}")
    lines.append(f"generated    : {report.started_at}")
    lines.append(f"duration     : {report.duration_ms:.1f} ms")
    if report.hostname:
        lines.append(f"host         : {report.hostname}")
    if report.platform_info:
        lines.append(f"platform     : {report.platform_info}")
    if report.python_info:
        lines.append(f"python       : {report.python_info}")
    if report.cwd:
        lines.append(f"cwd          : {report.cwd}")
    if report.repo_root:
        lines.append(f"repo root    : {report.repo_root}")

    summary = report.summary()
    lines.append("")
    lines.append("Summary")
    lines.append("-" * 72)
    lines.append(
        f"checks: {summary['total']} total | {summary['pass']} pass | "
        f"{summary['warn']} warn | {summary['fail']} fail | {summary['skip']} skip"
    )
    lines.append(
        f"fixes : {summary['fixes_suggested']} suggested | "
        f"{summary['fixes_planned']} planned | {summary['fixes_applied']} applied | "
        f"{summary['fixes_failed']} failed"
    )

    lines.append("")
    lines.append("Checks")
    lines.append("-" * 72)
    for result in report.results:
        icon = glyphs.get(result.severity.value, "?")
        lines.append(
            f"{icon} {SEVERITY_LABEL[result.severity.value]:4s} "
            f"{result.check_id:24s} {result.summary}"
        )
        if include_details:
            for detail in result.details:
                lines.append(f"       {detail}")
        if result.skipped_reason and result.skipped_reason not in result.summary:
            lines.append(f"       skip reason: {result.skipped_reason}")
        for fix in result.fixes:
            tag = "auto-safe" if fix.auto_applicable else "manual"
            lines.append(f"       fix ({tag}): {fix.id}: {fix.title} - {fix.description}")
            if fix.command:
                lines.append(f"         command: {fix.command}")

    if report.fix_results:
        lines.append("")
        lines.append("Fix results")
        lines.append("-" * 72)
        for fix_res in report.fix_results:
            lines.append(
                f"{fix_res.status.value.upper():8s} {fix_res.safety.value:6s} "
                f"{fix_res.fix_id}: {fix_res.title} - {fix_res.message}"
            )
    elif report.fixes_suggested:
        lines.append("")
        lines.append(
            f"{len(report.fixes_suggested)} fix suggestion(s) available; "
            "run `qwan doctor --fix` (dry-run) or `--fix --apply` to apply safe fixes."
        )

    lines.append("")
    lines.append(
        f"Result: {report.overall_severity.value.upper()} "
        f"({report.counts['fail']} fail, {report.counts['warn']} warn, "
        f"{report.counts['pass']} pass, {report.counts['skip']} skip)"
    )
    return "\n".join(lines)


def _md_escape(text: Any) -> str:
    return str(text).replace("|", "\\|").replace("\n", " ")


def _md_code(text: Any) -> str:
    value = str(text)
    if "`" in value:
        return f"`` {value} ``"
    return f"`{value}`"


def render_report_markdown(report: DoctorReport) -> str:
    """Render an exportable Markdown report."""

    summary = report.summary()
    lines: list[str] = []
    lines.append("# QWAN Doctor Report")
    lines.append("")
    lines.append(f"**Overall:** `{report.overall_severity.value.upper()}` — {report.overall_status}  ")
    lines.append(f"**Exit code:** `{report.exit_code}`  ")
    lines.append(f"**Generated:** `{report.started_at}`  ")
    lines.append(f"**Duration:** `{report.duration_ms:.1f} ms`  ")
    lines.append(f"**QWAN version:** `{report.qwan_version}`  ")
    if report.python_info:
        lines.append(f"**Python:** `{report.python_info}`  ")
    if report.platform_info:
        lines.append(f"**Platform:** {_md_escape(report.platform_info)}  ")
    if report.hostname:
        lines.append(f"**Host:** `{report.hostname}`  ")
    if report.repo_root:
        lines.append(f"**Repo root:** `{report.repo_root}`  ")
    if report.cwd:
        lines.append(f"**Working directory:** `{report.cwd}`  ")
    lines.append("")
    lines.append("## Summary")
    lines.append("")
    lines.append("| Metric | Count |")
    lines.append("|---|---:|")
    lines.append(f"| Total checks | {summary['total']} |")
    lines.append(f"| Pass | {summary['pass']} |")
    lines.append(f"| Warn | {summary['warn']} |")
    lines.append(f"| Fail | {summary['fail']} |")
    lines.append(f"| Skip | {summary['skip']} |")
    lines.append(f"| Fixes suggested | {summary['fixes_suggested']} |")
    lines.append(f"| Fixes planned | {summary['fixes_planned']} |")
    lines.append(f"| Fixes applied | {summary['fixes_applied']} |")
    lines.append(f"| Fixes failed | {summary['fixes_failed']} |")
    lines.append("")
    lines.append("## Checks")
    lines.append("")
    lines.append("| Severity | Check | Category | Summary | Duration |")
    lines.append("|---|---|---|---|---:|")
    for result in report.results:
        lines.append(
            f"| {SEVERITY_LABEL[result.severity.value]} | `{_md_escape(result.check_id)}` | "
            f"{_md_escape(result.category)} | {_md_escape(result.summary)} | "
            f"{result.duration_ms:.1f} ms |"
        )
    lines.append("")

    detailed = [r for r in report.results if r.details or r.fixes or r.error]
    if detailed:
        lines.append("## Check details")
        lines.append("")
        for result in detailed:
            lines.append(
                f"### {SEVERITY_LABEL[result.severity.value]} `{result.check_id}` — "
                f"{_md_escape(result.title)}"
            )
            lines.append("")
            lines.append(_md_escape(result.summary))
            lines.append("")
            if result.skipped_reason:
                lines.append(f"- Skip reason: {_md_escape(result.skipped_reason)}")
            if result.error:
                lines.append(f"- Error: `{_md_escape(result.error)}`")
            for detail in result.details:
                lines.append(f"- {_md_escape(detail)}")
            for fix in result.fixes:
                tag = "auto-safe" if fix.auto_applicable else "manual"
                lines.append(
                    f"- Fix `{fix.id}` ({tag}): **{_md_escape(fix.title)}** — "
                    f"{_md_escape(fix.description)}"
                )
                if fix.command:
                    lines.append(f"  - Command: `{fix.command}`")
            lines.append("")

    fixes = report.fixes_suggested
    if fixes:
        lines.append("## Remediation suggestions")
        lines.append("")
        lines.append("| Fix ID | Safety | Title | Description | Command |")
        lines.append("|---|---|---|---|---|")
        for fix in fixes:
            cmd = f"`{_md_escape(fix.command)}`" if fix.command else "—"
            safety = "safe (auto)" if fix.auto_applicable else "manual"
            lines.append(
                f"| `{_md_escape(fix.id)}` | {safety} | {_md_escape(fix.title)} | "
                f"{_md_escape(fix.description)} | {cmd} |"
            )
        lines.append("")

    if report.fix_results:
        lines.append("## Fix results")
        lines.append("")
        lines.append("| Status | Safety | Fix ID | Message |")
        lines.append("|---|---|---|---|")
        for item in report.fix_results:
            lines.append(
                f"| {item.status.value} | {item.safety.value} | `{_md_escape(item.fix_id)}` | "
                f"{_md_escape(item.message)} |"
            )
        lines.append("")

    lines.append("## Exit code semantics")
    lines.append("")
    lines.append("| Code | Meaning |")
    lines.append("|---:|---|")
    lines.append("| 0 | No failures (warnings allowed unless `--strict`) |")
    lines.append("| 1 | One or more checks failed |")
    lines.append("| 2 | `--strict` and warnings present |")
    lines.append("| 3 | Internal doctor error |")
    lines.append("| 64 | Usage error |")
    lines.append("")
    return "\n".join(lines)


def render_report_rich(
    report: DoctorReport,
    *,
    console: Any = None,
    include_details: bool = True,
) -> bool:
    """Render with Rich if available; returns False when Rich is missing."""

    try:
        from rich.console import Console
        from rich.panel import Panel
        from rich.table import Table
        from rich.text import Text
        from rich import box
    except Exception:
        return False

    if console is None:
        console = Console()
    style_by_sev = {
        "pass": "bold green",
        "warn": "bold yellow",
        "fail": "bold red",
        "skip": "dim cyan",
    }
    glyphs = glyphs_for()

    summary = report.summary()
    color = style_by_sev[report.overall_severity.value]
    header = Text()
    header.append("QWAN Doctor", style="bold")
    header.append(f"  v{report.qwan_version}  ")
    header.append(f"[{report.overall_severity.value.upper()}] ", style=color)
    header.append(report.overall_status)
    meta = (
        f"exit={report.exit_code}  duration={report.duration_ms:.1f}ms  "
        f"python={report.python_info or '?'}"
    )
    console.print(
        Panel(
            Text.assemble(header, "\n", Text(meta, style="dim")),
            title="qwan doctor",
            border_style={"pass": "green", "warn": "yellow", "fail": "red", "skip": "cyan"}[
                report.overall_severity.value
            ],
            box=box.ROUNDED,
        )
    )

    table = Table(box=box.SIMPLE_HEAVY, show_lines=include_details, expand=True)
    table.add_column("", width=4)
    table.add_column("Severity", no_wrap=True)
    table.add_column("Check", style="bold", no_wrap=True)
    table.add_column("Category", style="dim", no_wrap=True)
    table.add_column("Summary", overflow="fold")
    for result in report.results:
        sev = result.severity.value
        icon = glyphs.get(sev, "?")
        summary_text = Text(result.summary)
        if include_details and result.details:
            detail_text = "\n".join(result.details)
            summary_text.append("\n" + detail_text, style="dim")
        if include_details:
            for fix in result.fixes:
                tag = "auto-safe" if fix.auto_applicable else "manual"
                fix_line = f"\n  fix[{tag}] {fix.id}: {fix.description}"
                if fix.command:
                    fix_line += f"\n    $ {fix.command}"
                summary_text.append(fix_line, style="cyan")
        table.add_row(
            Text(icon, style=style_by_sev[sev]),
            Text(SEVERITY_LABEL[sev], style=style_by_sev[sev]),
            result.check_id,
            result.category,
            summary_text,
        )
    console.print(table)

    counts_text = (
        f"[green]{summary['pass']} pass[/]  [yellow]{summary['warn']} warn[/]  "
        f"[red]{summary['fail']} fail[/]  [cyan]{summary['skip']} skip[/]  "
        f"({summary['total']} checks)"
    )
    console.print(counts_text)
    if report.fix_results:
        fix_table = Table(title="Fix results", box=box.SIMPLE, expand=True)
        fix_table.add_column("Status", no_wrap=True)
        fix_table.add_column("Safety", no_wrap=True)
        fix_table.add_column("Fix ID", no_wrap=True)
        fix_table.add_column("Message", overflow="fold")
        for item in report.fix_results:
            fix_style = {
                FixStatus.APPLIED: "green",
                FixStatus.PLANNED: "cyan",
                FixStatus.SKIPPED: "dim",
                FixStatus.FAILED: "red",
            }.get(item.status, "")
            fix_table.add_row(
                Text(item.status.value, style=fix_style),
                item.safety.value,
                item.fix_id,
                item.message,
            )
        console.print(fix_table)
    elif report.fixes_suggested:
        console.print(
            f"[yellow]{len(report.fixes_suggested)} fix suggestion(s)[/] — "
            "run `qwan doctor --fix` for dry-run or `--fix --apply` to apply safe fixes."
        )
    return True


def print_report_text(report: DoctorReport, file: TextIO = sys.stdout, include_details: bool = True) -> None:
    rendered = render_report_text(report, include_details=include_details)
    file.write(rendered)
    if not rendered.endswith("\n"):
        file.write("\n")


def print_report(
    report: DoctorReport,
    *,
    fmt: str = "text",
    include_details: bool = True,
    file: Optional[TextIO] = None,
) -> None:
    stream = file or sys.stdout
    chosen = fmt.lower()
    if chosen == "json":
        stream.write(report.to_json() + "\n")
        return
    if chosen in {"markdown", "md"}:
        stream.write(report.to_markdown() + "\n")
        return
    # text: prefer Rich when available and stdout is interactive-ish.
    if file is None:
        try:
            from rich.console import Console

            console = Console()
            if render_report_rich(report, console=console, include_details=include_details):
                return
        except Exception:
            pass
    stream.write(render_report_text(report, include_details=include_details) + "\n")


__all__ = [
    "detect_glyph_mode",
    "glyphs_for",
    "render_report_text",
    "render_report_markdown",
    "render_report_rich",
    "print_report",
    "print_report_text",
]

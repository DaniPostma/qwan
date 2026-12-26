"""Rich/plain rendering helpers for update status, plans, and rollbacks."""

from __future__ import annotations

import sys
from typing import Optional, TextIO

from .models import CheckResult, RollbackResult, UpdatePlan, UpdateResult
from .semver import Version

_RESET = "\033[0m"
_BOLD = "\033[1m"
_DIM = "\033[2m"
_GREEN = "\033[32m"
_YELLOW = "\033[33m"
_RED = "\033[31m"
_CYAN = "\033[36m"


def _rich_console(use_rich: bool):
    if not use_rich:
        return None
    try:
        from rich.console import Console

        return Console()
    except Exception:
        return None


def _changelog_text(releases) -> str:
    blocks = []
    for release in releases:
        header = f"## {release.version}"
        if release.published_at:
            header += f" ({release.published_at})"
        body = (release.changelog or release.notes or "").strip()
        if not body:
            body = "_No release notes provided._"
        blocks.append(f"{header}\n\n{body}")
    return "\n\n".join(blocks) if blocks else "No changelog entries available."


def format_changelog(releases) -> str:
    return _changelog_text(releases)


def _print_plain(text: str, stream: Optional[TextIO] = None) -> None:
    stream = stream or sys.stdout
    try:
        stream.write(text + "\n")
        stream.flush()
    except OSError:
        pass


def render_check(
    result: CheckResult,
    *,
    use_rich: bool = True,
    include_changelog: bool = False,
    stream: Optional[TextIO] = None,
) -> None:
    console = _rich_console(use_rich)
    if console is not None:
        from rich.panel import Panel
        from rich.table import Table

        table = Table(show_header=False, box=None, padding=(0, 1))
        table.add_column("key", style="bold")
        table.add_column("value")
        table.add_row("Local version", str(result.local_version))
        table.add_row("Channel", result.channel)
        table.add_row(
            "Latest version",
            str(result.latest_version) if result.latest_version else "none available",
        )
        if result.update_available:
            status = "[bold green]update available[/bold green]"
        elif result.ahead:
            status = "[yellow]local version is ahead of feed[/yellow]"
        else:
            status = "[green]up to date[/green]"
        table.add_row("Status", status)
        if result.asset is not None:
            table.add_row("Asset", result.asset.name)
        if result.from_cache:
            source = "cached manifest (stale)" if result.stale else "cached manifest"
            table.add_row("Manifest", source)
        console.print(Panel(table, title="qwan update check", expand=False))
        for warning in result.warnings:
            console.print(f"[yellow]warning: {warning}[/yellow]")
        if include_changelog and result.target_release is not None:
            console.print(Panel(_changelog_text(result.changelog), title="Changelog"))
        return
    lines = [
        f"Local version:   {result.local_version}",
        f"Channel:         {result.channel}",
        f"Latest version:  {result.latest_version or 'none available'}",
    ]
    if result.update_available:
        lines.append("Status:          update available")
    elif result.ahead:
        lines.append("Status:          local version is ahead of feed")
    else:
        lines.append("Status:          up to date")
    if result.asset is not None:
        lines.append(f"Asset:           {result.asset.name}")
    if result.from_cache:
        lines.append(
            "Manifest:        " + ("cached (stale)" if result.stale else "cached")
        )
    for warning in result.warnings:
        lines.append(f"warning: {warning}")
    if include_changelog and result.target_release is not None:
        lines.append("")
        lines.append("Changelog:")
        lines.append(_changelog_text(result.changelog))
    _print_plain("\n".join(lines), stream)


def render_plan(
    plan: UpdatePlan,
    *,
    use_rich: bool = True,
    include_changelog: bool = True,
    stream: Optional[TextIO] = None,
) -> None:
    console = _rich_console(use_rich)
    title = "Update plan"
    if plan.dry_run:
        tail = " (dry run)"
    else:
        tail = ""
    if console is not None:
        from rich.panel import Panel
        from rich.table import Table

        table = Table(show_header=False, box=None, padding=(0, 1))
        table.add_column("key", style="bold")
        table.add_column("value")
        action = {
            "update": "update",
            "downgrade": "downgrade",
            "reinstall": "reinstall",
        }[plan.action]
        table.add_row("Action", action)
        table.add_row("Current version", str(plan.local_version))
        table.add_row("Target version", str(plan.target_version))
        table.add_row("Channel", plan.channel)
        table.add_row("Asset", f"{plan.asset.name} ({plan.asset.platform or 'any'}/{plan.asset.arch or 'any'})")
        if plan.asset.size is not None:
            table.add_row("Download size", f"{plan.asset.size} bytes")
        if plan.asset.sha256:
            table.add_row("SHA-256", plan.asset.sha256)
        table.add_row(
            "Artifact cache",
            "cached" if plan.cached_artifact else "not cached",
        )
        if plan.from_cached_manifest:
            table.add_row(
                "Manifest source",
                "cache (stale)" if plan.stale_manifest else "cache",
            )
        if plan.current_installation:
            table.add_row("Install root", plan.current_installation)
        console.print(Panel(table, title=title + tail, expand=False))
        for warning in plan.warnings:
            console.print(f"[yellow]warning: {warning}[/yellow]")
        if include_changelog and plan.changelog:
            console.print(Panel(_changelog_text(plan.changelog), title="Changelog preview"))
        return
    action = plan.action
    lines = [
        f"Update plan{tail}",
        f"  Action:          {action}",
        f"  Current version: {plan.local_version}",
        f"  Target version:  {plan.target_version}",
        f"  Channel:         {plan.channel}",
        f"  Asset:           {plan.asset.name}",
    ]
    if plan.asset.size is not None:
        lines.append(f"  Download size:   {plan.asset.size} bytes")
    if plan.asset.sha256:
        lines.append(f"  SHA-256:         {plan.asset.sha256}")
    lines.append(f"  Artifact cache:  {'cached' if plan.cached_artifact else 'not cached'}")
    if plan.from_cached_manifest:
        lines.append(
            "  Manifest:        " + ("cached (stale)" if plan.stale_manifest else "cached")
        )
    if plan.current_installation:
        lines.append(f"  Install root:    {plan.current_installation}")
    for warning in plan.warnings:
        lines.append(f"warning: {warning}")
    if include_changelog and plan.changelog:
        lines.append("")
        lines.append("Changelog preview:")
        lines.append(_changelog_text(plan.changelog))
    _print_plain("\n".join(lines), stream)


def render_update_result(
    result: UpdateResult,
    *,
    use_rich: bool = True,
    stream: Optional[TextIO] = None,
) -> None:
    console = _rich_console(use_rich)
    if result.dry_run:
        message = f"Dry run complete: would install qwan {result.installed_version}"
    else:
        message = result.message or (
            f"qwan {result.installed_version} installed successfully"
        )
    if console is not None:
        style = "green" if result.success else "red"
        console.print(f"[bold {style}]{message}[/bold {style}]")
        if result.target_path:
            console.print(f"  target: {result.target_path}")
        if result.checksums:
            for algo, digest in sorted(result.checksums.items()):
                console.print(f"  {algo}: {digest}")
        if result.signature_verified:
            console.print("  signature: verified")
        elif result.manifest_signature_verified:
            console.print("  manifest signature: verified")
        for warning in result.warnings:
            console.print(f"[yellow]warning: {warning}[/yellow]")
        return
    lines = [message]
    if result.target_path:
        lines.append(f"  target: {result.target_path}")
    for algo, digest in sorted(result.checksums.items()):
        lines.append(f"  {algo}: {digest}")
    if result.signature_verified:
        lines.append("  signature: verified")
    elif result.manifest_signature_verified:
        lines.append("  manifest signature: verified")
    for warning in result.warnings:
        lines.append(f"warning: {warning}")
    _print_plain("\n".join(lines), stream)


def render_rollback(
    result: RollbackResult,
    *,
    use_rich: bool = True,
    stream: Optional[TextIO] = None,
) -> None:
    console = _rich_console(use_rich)
    text = result.message or (
        f"Rolled back qwan from {result.from_version} to {result.to_version}"
    )
    if result.dry_run:
        text = f"Dry run: would roll back qwan from {result.from_version} to {result.to_version}"
    if console is not None:
        console.print(f"[bold green]{text}[/bold green]")
        if result.target_path:
            console.print(f"  target: {result.target_path}")
        return
    lines = [text]
    if result.target_path:
        lines.append(f"  target: {result.target_path}")
    _print_plain("\n".join(lines), stream)


def render_message(
    message: str,
    *,
    level: str = "info",
    use_rich: bool = True,
    stream: Optional[TextIO] = None,
) -> None:
    console = _rich_console(use_rich)
    if console is not None:
        style = {
            "warning": "yellow",
            "error": "red",
            "success": "green",
        }.get(level)
        if style:
            console.print(f"[{style}]{message}[/{style}]")
        else:
            console.print(message)
        return
    _print_plain(message, stream)


def render_versions(
    local: Version, channel: str, state: Optional[object] = None, *, use_rich: bool = True
) -> None:
    console = _rich_console(use_rich)
    text = f"qwan {local} (channel: {channel})"
    if console is not None:
        console.print(text)
        return
    _print_plain(text)


def confirm(prompt: str, *, assume_yes: bool, input_stream=None, output_stream=None) -> bool:
    """Ask for confirmation; non-interactive sessions fail closed."""

    if assume_yes:
        return True
    input_stream = input_stream or sys.stdin
    output_stream = output_stream or sys.stdout
    try:
        interactive = input_stream.isatty()
    except Exception:
        interactive = False
    if not interactive:
        return False
    try:
        output_stream.write(f"{prompt} [y/N] ")
        output_stream.flush()
        answer = input_stream.readline()
    except (OSError, EOFError, KeyboardInterrupt):
        return False
    return answer.strip().lower() in {"y", "yes"}

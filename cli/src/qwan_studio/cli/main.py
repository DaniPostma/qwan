"""Typer root CLI: ``qwan-studio [GLOBAL] <verb> [resource] [subcommand]`` (§6.1)."""

from __future__ import annotations

import typer

from .common import EXIT_OK
from . import commands as _cmds

app = typer.Typer(
    name="qwan-studio",
    help="QWAN Studio — compiled-reasoning workbench. Use ``qwan-studio --help`` for full help.",
    rich_help_panel=None,
)

_GLOBAL_PARAMS = {}


def _version_callback(value: bool) -> None:
    if value:
        from .. import __version__ as _v
        typer.echo(f"qwan-studio {_v}")
        raise typer.Exit(EXIT_OK)


@app.callback()
def _global_cb(
    ctx: typer.Context,
    workspace: str = typer.Option(None, "-w", "--workspace", help="Workspace root; default walks up for .qwan/"),
    bank: str = typer.Option(None, "-b", "--bank", help="Bank to use (hidden legacy alias --model)"),
    config: str = typer.Option(None, "--config", help="Replace file config layers"),
    format: str = typer.Option("human", "-f", "--format", help="human|table|json|jsonl"),
    quiet: bool = typer.Option(False, "-q", "--quiet"),
    verbose: bool = typer.Option(False, "-v", "--verbose"),
    color: str = typer.Option("auto", "--color", help="auto|always|never"),
    no_input: bool = typer.Option(False, "--no-input", help="Fail instead of prompting"),
    yes: bool = typer.Option(False, "--yes"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    daemon: str = typer.Option("auto", "--daemon", help="auto|on|off|SOCKET"),
    timeout: str = typer.Option(None, "--timeout"),
    offline: bool = typer.Option(False, "--offline"),
    read_only: bool = typer.Option(False, "--read-only"),
    no_plugins: bool = typer.Option(False, "--no-plugins"),
    version: bool = typer.Option(False, "--version", callback=_version_callback, is_eager=True),
) -> None:
    ctx.obj = {
        "workspace": workspace, "bank": bank, "config": config, "format": format,
        "quiet": quiet, "verbose": verbose, "color": color, "no_input": no_input,
        "yes": yes, "dry_run": dry_run, "daemon": daemon, "timeout": timeout,
        "offline": offline, "read_only": read_only, "no_plugins": no_plugins,
    }
# ---- subcommand registration ---------------------------------------
for _name in (
    "init_cmd", "compile_cmd", "ask_cmd", "proof_cmd", "replay_cmd",
    "bank_cmd", "dataset_cmd", "config_cmd", "runs_cmd", "meta_cmd",
):
    _mod = getattr(_cmds, _name, None)
    if _mod is not None and hasattr(_mod, "register"):
        _mod.register(app)

if __name__ == "__main__":  # pragma: no cover
    app()

"""``qwan-studio config`` layered configuration commands (§6.1.2 config)."""

from __future__ import annotations

import json
from pathlib import Path

import typer

from ...api.base import ServiceError
from ...services.config import ConfigService
from ..common import emit_error, exit_code
from ._appctx import build_ctx

app = typer.Typer(help="Read and write layered workspace/user configuration.")


def register(parent: typer.Typer) -> None:
    parent.add_typer(app, name="config")


def _svc(ctx: typer.Context) -> tuple[ConfigService, dict, object]:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    return ConfigService(g.get("workspace") or c.workspace), g, c


def _fail(exc: Exception, g: dict, fmt: str) -> None:
    err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
    emit_error(err, verbose=g.get("verbose"), json_mode=(fmt == "json"))
    raise typer.Exit(exit_code(err))


@app.command("get")
def get_cmd(ctx: typer.Context, key: str,
            origin: bool = typer.Option(False, "--origin"),
            format: str = typer.Option("human", "--format")) -> None:
    svc, g, _ = _svc(ctx)
    try:
        value, src = svc.get(key, origin=origin)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
    if format == "json":
        typer.echo(json.dumps({"key": key, "value": value, "origin": src}))
    elif origin:
        typer.echo(f"{value}  (source: {src})")
    else:
        typer.echo(str(value))


@app.command("set")
def set_cmd(ctx: typer.Context, key: str, value: str,
            workspace: bool = typer.Option(False, "--workspace"),
            user: bool = typer.Option(False, "--user"),
            format: str = typer.Option("human", "--format")) -> None:
    svc, g, c = _svc(ctx)
    if c.read_only:
        _fail(ServiceError("READ_ONLY_BLOCKED", "cannot set config in read-only mode",
                           hint="re-run without --read-only"), g, format)
    layer = "user" if user and not workspace else "workspace"
    try:
        new_value = svc.set(key, value, layer=layer)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
    path = (svc.user_dir / "config.toml") if layer == "user" else (
        svc.workspace_dir / ".qwan" / "config.toml" if svc.workspace_dir else Path(".qwan/config.toml"))
    if format == "json":
        typer.echo(json.dumps({"key": key, "value": new_value, "layer": layer, "path": str(path)}))
    else:
        typer.echo(f"{key} = {new_value}  (written to {path})")


@app.command("unset")
def unset_cmd(ctx: typer.Context, key: str,
              workspace: bool = typer.Option(False, "--workspace"),
              user: bool = typer.Option(False, "--user"),
              format: str = typer.Option("human", "--format")) -> None:
    svc, g, c = _svc(ctx)
    if c.read_only:
        _fail(ServiceError("READ_ONLY_BLOCKED", "cannot unset config in read-only mode",
                           hint="re-run without --read-only"), g, format)
    layer = "user" if user and not workspace else "workspace"
    try:
        value = svc.unset(key, layer=layer)
        _, src = svc.get(key, origin=True)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
    if format == "json":
        typer.echo(json.dumps({"key": key, "value": value, "origin": src}))
    else:
        typer.echo(f"{key} = {value}  (source: {src})")


@app.command("list")
def list_cmd(ctx: typer.Context,
             all_: bool = typer.Option(False, "--all", help="Include defaults"),
             format: str = typer.Option("table", "--format", help="table|json|toml")) -> None:
    svc, g, _ = _svc(ctx)
    try:
        rows = svc.list_with_origins()
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
    if not all_:
        rows = [r for r in rows if r["origin"] != "default"]
    if format == "json":
        typer.echo(json.dumps(rows, indent=2))
    elif format == "toml":
        from ...services.config import ConfigService as CS
        data: dict = {}
        for r in rows:
            CS._set_dotted(data, r["key"], r["value"])
        typer.echo(CS._dump_toml(data), nl=False)
    else:
        typer.echo(f"{'KEY':<30} {'VALUE':<24} ORIGIN")
        for r in rows:
            typer.echo(f"{r['key']:<30} {str(r['value']):<24} {r['origin']}")


@app.command("show")
def show_cmd(ctx: typer.Context,
             origin: bool = typer.Option(False, "--origin"),
             format: str = typer.Option("toml", "--format", help="toml|json|human")) -> None:
    svc, g, _ = _svc(ctx)
    try:
        resolved = svc.resolve()
        rows = svc.list_with_origins()
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
    if format == "json":
        origins = {r["key"]: r["origin"] for r in rows} if origin else {}
        payload = {"schema_version": 1, "kind": "config.show", "status": "ok",
                   "values": resolved, "origins": origins, "requires_restart": []}
        if origin:
            payload["rows"] = rows
        typer.echo(json.dumps(payload, indent=2))
    elif format == "toml" and not origin:
        from ...services.config import ConfigService as CS
        typer.echo(CS._dump_toml(resolved), nl=False)
    else:
        for r in rows:
            if origin:
                typer.echo(f"{r['key']} = {r['value']}  # {r['origin']}")
            else:
                typer.echo(f"{r['key']} = {r['value']}")


@app.command("validate")
def validate_cmd(ctx: typer.Context,
                 file: str = typer.Argument(None),
                 format: str = typer.Option("human", "--format")) -> None:
    svc, g, _ = _svc(ctx)
    target = Path(file) if file else (svc.workspace_dir or Path(".")) / ".qwan" / "config.toml"
    errors = svc.validate(target) if target.exists() else [f"file not found: {target}"]
    if format == "json":
        typer.echo(json.dumps({"ok": not errors, "file": str(target), "errors": errors}))
    elif errors:
        for e in errors:
            typer.echo(f"✕ {e}")
    else:
        typer.echo(f"✓ {target} is valid")
    if errors:
        raise typer.Exit(2)

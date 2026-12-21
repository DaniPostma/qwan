"""``qwan-studio replay`` (§6.1.2)."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path

import typer

from ...api.base import ServiceError
from ..common import emit, emit_error, exit_code
from ._appctx import build_ctx

app = typer.Typer(help="Replay a recorded query and compare.")


def register(parent: typer.Typer) -> None:
    parent.add_typer(app, name="replay")


@app.command()
def main(
    ctx: typer.Context,
    trace: str = typer.Argument(help="Replay artifact path or proof/session id"),
    strict: bool = typer.Option(True, "--strict/--no-strict"),
    bank: str = typer.Option(None, "--bank", "-b"),
    format: str = typer.Option("human", "--format", help="human|json"),
) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    bank_path = bank or g.get("bank")
    artifact: object = trace
    artifact_path: str | None = None
    try:
        if trace == "-":
            artifact = json.loads(__import__("sys").stdin.read())
        else:
            p = Path(trace)
            # Explicit artifact files are read here; stored ids are resolved by
            # the engine from persisted replay artifacts.
            candidate = p if p.is_file() else Path(c.workspace) / ".qwan" / "replays" / f"{trace}.json"
            if candidate.is_file():
                try:
                    artifact = json.loads(candidate.read_text(encoding="utf-8"))
                    artifact_path = str(candidate)
                except json.JSONDecodeError as exc:
                    raise ServiceError("INVALID_PARAMS", f"invalid replay artifact {candidate}: {exc}",
                                       hint="pass the JSON written by `ask --replay-out`") from exc
        if not isinstance(artifact, dict) and Path(str(artifact)).is_file() is False:
            # allow engine id lookup; keep the raw string
            pass
        res = asyncio.run(c.engine.request(
            "replay.run",
            {"artifact": artifact, "artifact_path": artifact_path or trace,
             "bank_path": bank_path, "strict": strict},
            bank_id=bank_path))
    except Exception as exc:  # noqa: BLE001
        err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))

    if format == "json":
        emit({"schema_version": 1, "kind": "replay.run.result", "status": "ok", **res}, format="json")
    else:
        for chk in res.get("checks", []):
            mark = "✓" if chk.get("match") else "✕"
            typer.echo(f"{mark} {chk.get('field')} {chk.get('expected')} → {chk.get('actual')}")
        if res.get("first_divergence"):
            typer.echo(f"first divergence: {res['first_divergence']}")
        if res.get("match"):
            typer.echo("replay matched")
    raise typer.Exit(0 if res.get("match") else 4)

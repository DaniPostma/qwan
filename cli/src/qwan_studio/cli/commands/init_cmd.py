"""``qwan-studio init`` (§6.1.2)."""

from __future__ import annotations

from pathlib import Path

import typer

from ...api.payloads import InitResult
from ...services.workspace import WorkspaceService, WorkspaceRequest
from ...store.database import Store
from ...store.repositories import Repository
from ..common import emit, emit_error, exit_code
from ._appctx import build_ctx

app = typer.Typer(help="Create a workspace.")


def register(parent: typer.Typer) -> None:
    parent.add_typer(app, name="init")


@app.command()
def main(
    ctx: typer.Context,
    directory: str = typer.Argument(".", help="Workspace directory (default '.')"),
    name: str = typer.Option(None, "--name", help="Workspace name"),
    bank: str = typer.Option(None, "--bank", help="Bank path"),
    dataset: str = typer.Option(None, "--dataset", help="Dataset path"),
    sample: bool = typer.Option(False, "--sample", help="Copy the bundled sample corpus and build a sample bank"),
    no_bank: bool = typer.Option(False, "--no-bank", help="Skip bank detection/compile"),
    format: str = typer.Option("human", "--format", help="human|json"),
) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    svc = WorkspaceService(c.store)
    try:
        result = svc.init(WorkspaceRequest(dir=directory, name=name, bank=bank, dataset=dataset,
                                           sample=sample, no_bank=no_bank))
    except Exception as exc:  # noqa: BLE001
        from ...api.base import ServiceError
        err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))
    payload = InitResult(**result)
    emit(payload, format=format)
    raise typer.Exit(0)

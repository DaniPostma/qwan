"""``qwan-studio compile`` (§6.1.2)."""

from __future__ import annotations

import asyncio
import json
import sys
import time
from pathlib import Path
from typing import Any

import typer

from ...services.compile_runner import CompileRunner
from ..common import emit, emit_error, exit_code
from ._appctx import build_ctx

app = typer.Typer(help="Compile a dataset into a .qbin bank.")


def register(parent: typer.Typer) -> None:
    parent.add_typer(app, name="compile")


@app.command()
def main(
    ctx: typer.Context,
    dataset: str = typer.Argument("dataset", help="Dataset directory (default workspace dataset/)"),
    out: str = typer.Option("compiled/qwan.qbin", "--out", "-o", help="Output bank path"),
    jobs: int = typer.Option(0, "--jobs", help="Compiler worker threads (0 = all cores)"),
    incremental: bool = typer.Option(True, "--incremental/--no-incremental"),
    explain: bool = typer.Option(False, "--explain", help="Print projected operator/section summary"),
    dry_run: bool = typer.Option(False, "--dry-run"),
    watch: bool = typer.Option(False, "--watch", help="Recompile on dataset changes"),
    no_corpus: bool = typer.Option(False, "--no-corpus"),
    no_expanded: bool = typer.Option(False, "--no-expanded"),
    no_dialogue: bool = typer.Option(False, "--no-dialogue"),
    no_code: bool = typer.Option(False, "--no-code"),
    no_scraped: bool = typer.Option(False, "--no-scraped"),
    no_dedup: bool = typer.Option(False, "--no-dedup"),
    ternary_only: bool = typer.Option(False, "--ternary-only"),
    limit: int = typer.Option(0, "--limit"),
    format: str = typer.Option("human", "--format", help="human|json|jsonl"),
) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    runner = CompileRunner()
    sources = {"corpus": not no_corpus, "expanded": not no_expanded, "dialogue": not no_dialogue,
               "code": not no_code, "scraped": not no_scraped}
    held: dict[str, Any] = {}

    async def _run():
        def emit_event(ev):
            if format == "jsonl":
                sys.stdout.write(json.dumps({"kind": "job.event", **ev}) + "\n")
                sys.stdout.flush()
            elif g.get("verbose"):
                sys.stderr.write(f"phase={ev.get('phase')} subphase={ev.get('subphase')} "
                                 f"done={ev.get('done')} total={ev.get('total')} unit={ev.get('unit')}\n")
                sys.stderr.flush()

        try:
            result = await runner.run(dataset, out, jobs=jobs, incremental=incremental,
                                      ternary_only=ternary_only, sources=sources,
                                      dry_run=dry_run, emit_event=emit_event)
        except Exception as exc:  # noqa: BLE001
            from ...api.base import ServiceError
            err = exc if isinstance(exc, ServiceError) else ServiceError("BANK_CORRUPT", str(exc))
            emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
            raise typer.Exit(exit_code(err))
        held["result"] = result

    asyncio.run(_run())
    result = held.get("result")
    if result is None:
        raise typer.Exit(1)
    if format == "json":
        emit(result.model_dump(), format="json")
    else:
        art = result.artifact
        sys.stderr.write(f"wrote {art.get('path')} ({art.get('bytes')} bytes, {art.get('digest')})\n")
        sys.stderr.flush()
        typer.echo(f"wrote {art.get('path')} ({art.get('bytes')} bytes)")
    raise typer.Exit(0)

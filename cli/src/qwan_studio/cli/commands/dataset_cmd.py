"""``qwan-studio dataset`` commands (§6.1.2 dataset)."""

from __future__ import annotations

import asyncio
import json
import sys
from pathlib import Path
from typing import Any

import typer

from ...api.base import ServiceError
from ...services.compile_runner import CompileRunner
from ...services.dataset import DatasetRequest, DatasetService
from ..common import emit, emit_error, exit_code
from ._appctx import build_ctx

app = typer.Typer(help="Curate dataset records: add, teach, dedup, validate, review, note.")

_READ_ERROR_CODES = {"READ_ONLY_BLOCKED", "INVALID_PARAMS", "CAPABILITY_GAP",
                     "PROOF_NOT_FOUND", "BANK_CORRUPT", "BANK_NOT_FOUND", "CONFIG_INVALID"}


def register(parent: typer.Typer) -> None:
    parent.add_typer(app, name="dataset")


def _fail(exc: Exception, g: dict, fmt: str) -> None:
    err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
    emit_error(err, verbose=g.get("verbose"), json_mode=(fmt == "json"))
    raise typer.Exit(exit_code(err))


def _read_text_arg(value: str, *, what: str) -> str:
    if value == "-":
        return sys.stdin.read()
    p = Path(value)
    if p.is_file():
        return p.read_text(encoding="utf-8")
    raise ServiceError("INVALID_PARAMS", f"{what} file not found: {value}",
                       hint="pass an existing file path or `-` for stdin")


def _compile_workspace(c: Any, g: dict, *, fmt: str, dry_run: bool = False) -> dict[str, Any]:
    """Recompile the workspace dataset into the configured bank."""
    ds = Path(c.workspace) / "dataset"
    out = Path(c.workspace) / "compiled" / "qwan.qbin"
    runner = CompileRunner()

    async def _go():
        return await runner.run(str(ds), str(out), dry_run=dry_run)

    try:
        res = asyncio.run(_go())
    except Exception as exc:  # noqa: BLE001
        err = exc if isinstance(exc, ServiceError) else ServiceError("BANK_CORRUPT", str(exc))
        return {"compiled": False, "error": err.to_detail().model_dump()}
    return {"compiled": not dry_run, "bank": res.artifact, "changed": res.changed,
            "dry_run": dry_run}


@app.command("add")
def add_cmd(ctx: typer.Context,
            items: list[str] = typer.Argument(..., help="Files, directories, URLs, or '-' for stdin"),
            subject: str = typer.Option(None, "--subject", "-s"),
            dry_run: bool = typer.Option(False, "--dry-run"),
            no_compile: bool = typer.Option(False, "--no-compile"),
            tag: list[str] = typer.Option(None, "--tag"),
            format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    if c.read_only:
        _fail(ServiceError("READ_ONLY_BLOCKED", "cannot add dataset records in read-only mode",
                           hint="re-run without --read-only"), g, format)
    svc = DatasetService(c.workspace, c.store)
    use_dry = dry_run or bool(g.get("dry_run"))
    try:
        res = svc.add(DatasetRequest(items=items, subject=subject, dry_run=use_dry,
                                     no_compile=no_compile, tags=tag or []))
        for item in items:
            if item == "-":
                text = sys.stdin.read()
                added = svc.add_text(text, title="stdin", subject=subject, tags=tag or [],
                                     dry_run=use_dry)
                res["added"].append(added)
                res["count"] = len(res["added"])
                if use_dry:
                    res["would_add"] = res["count"]
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if not use_dry and not no_compile:
        res["compile"] = _compile_workspace(c, g, fmt=format)
    if format == "json":
        emit(res, format="json")
    else:
        for a in res.get("added", []):
            label = "would add" if use_dry else "added"
            if a.get("kind") == "url":
                typer.echo(f"{label} {a.get('item')} (url, subject={subject or '—'})")
            else:
                typer.echo(f"{label} {a.get('id')}  {a.get('relative_path')}  "
                           f"({a.get('bytes')} bytes){'  [replaced]' if a.get('replaced') else ''}")
        for s in res.get("skipped", []):
            typer.echo(f"skipped {s.get('item')}: {s.get('reason')}")
        typer.echo(f"{res.get('count', 0)} record(s) {'planned' if use_dry else 'added'}"
                   + (f" · {res['compile'].get('bank', {}).get('path', '')}" if res.get("compile") else ""))
    raise typer.Exit(0)


@app.command("teach")
def teach_cmd(ctx: typer.Context,
              question: str = typer.Option(None, "--question", "-q"),
              answer: str = typer.Option(None, "--answer", "-a"),
              question_file: str = typer.Option(None, "--question-file"),
              answer_file: str = typer.Option(None, "--answer-file"),
              title: str = typer.Option(None, "--title"),
              text: str = typer.Option(None, "--text"),
              text_file: str = typer.Option(None, "--text-file"),
              file: str = typer.Option(None, "--file", help="Teach a document from a file"),
              source_url: str = typer.Option(None, "--source-url"),
              subject: str = typer.Option(None, "--subject", "-s"),
              tag: list[str] = typer.Option(None, "--tag"),
              dry_run: bool = typer.Option(False, "--dry-run"),
              no_compile: bool = typer.Option(False, "--no-compile"),
              format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    if c.read_only:
        _fail(ServiceError("READ_ONLY_BLOCKED", "cannot teach in read-only mode",
                           hint="re-run without --read-only"), g, format)
    use_dry = dry_run or bool(g.get("dry_run"))
    try:
        if question_file:
            question = _read_text_arg(question_file, what="question")
        if answer_file:
            answer = _read_text_arg(answer_file, what="answer")
        if text_file:
            text = _read_text_arg(text_file, what="text")
        if file:
            p = Path(file)
            if not p.is_file():
                raise ServiceError("INVALID_PARAMS", f"file not found: {file}",
                                   hint="pass an existing document path or `-` for stdin")
            body = sys.stdin.read() if file == "-" else p.read_text(encoding="utf-8")
            title = title or (p.stem if file != "-" else "stdin")
            text = body
        svc = DatasetService(c.workspace, c.store)
        res = svc.teach(question=question, answer=answer, title=title, text=text,
                        source_url=source_url, subject=subject, tags=tag or [], dry_run=use_dry)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if not use_dry and not no_compile:
        res["compile"] = _compile_workspace(c, g, fmt=format)
    if format == "json":
        emit(res, format="json")
    else:
        label = "would teach" if use_dry else "taught"
        typer.echo(f"{label} {res.get('id')}  {res.get('relative_path')}  ({res.get('bytes')} bytes)")
        if res.get("compile"):
            bank = (res["compile"].get("bank") or {}).get("path")
            if bank:
                typer.echo(f"compiled {bank}")
    raise typer.Exit(0)


@app.command("dedup")
def dedup_cmd(ctx: typer.Context,
              dry_run: bool = typer.Option(False, "--dry-run"),
              dataset: str = typer.Option(None, "--dataset"),
              format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    if c.read_only:
        _fail(ServiceError("READ_ONLY_BLOCKED", "cannot dedup in read-only mode",
                           hint="re-run without --read-only"), g, format)
    svc = DatasetService(c.workspace, c.store)
    try:
        res = svc.dedup(dry_run=dry_run or bool(g.get("dry_run")), dataset=dataset)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        emit(res, format="json")
    else:
        if res.get("dry_run"):
            typer.echo(f"would remove {res.get('removed', 0)} duplicate(s), "
                       f"reclaiming {res.get('reclaimed_bytes', 0)} bytes")
        else:
            typer.echo(f"removed {res.get('removed', 0)} duplicate(s), "
                       f"reclaimed {res.get('reclaimed_bytes', 0)} bytes")
            if res.get("tombstones"):
                typer.echo(f"tombstones: {res['tombstones']}")
    raise typer.Exit(0)


@app.command("validate")
def validate_cmd(ctx: typer.Context,
                 dataset: str = typer.Argument(None),
                 strict: bool = typer.Option(False, "--strict"),
                 format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    svc = DatasetService(c.workspace, c.store)
    try:
        res = svc.validate(dataset=dataset, strict=strict)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        emit(res, format="json")
    else:
        if res.get("ok"):
            typer.echo(f"✓ dataset valid: {res.get('records', 0)} manifest record(s), "
                       f"{res.get('documents', 0)} document(s)")
        else:
            typer.echo(f"✕ dataset validation failed: {len(res.get('errors', []))} error(s), "
                       f"{len(res.get('warnings', []))} warning(s)")
        for e in res.get("errors", []):
            typer.echo(f"  error: {e}")
        for w in res.get("warnings", []):
            typer.echo(f"  warning: {w}")
    raise typer.Exit(0 if res.get("ok") else 2)


@app.command("review")
def review_cmd(ctx: typer.Context,
               accept: str = typer.Option(None, "--accept"),
               reject: str = typer.Option(None, "--reject"),
               reason: str = typer.Option(None, "--reason"),
               list_: bool = typer.Option(False, "--list", "--inbox"),
               format: str = typer.Option("human", "--format", help="human|json|table")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    if (accept or reject) and c.read_only:
        _fail(ServiceError("READ_ONLY_BLOCKED", "cannot review records in read-only mode",
                           hint="re-run without --read-only"), g, format)
    svc = DatasetService(c.workspace, c.store)
    try:
        res = svc.review(list_inbox=list_, accept=accept, reject=reject, reason=reason)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        emit(res, format="json")
    elif res.get("updated"):
        row = res["updated"]
        typer.echo(f"{row.get('id')}: {row.get('status')}"
                   + (f" ({row.get('reason')})" if row.get("reason") else ""))
    else:
        rows = res.get("records", [])
        if not rows:
            typer.echo("0 records")
        else:
            typer.echo(f"{'ID':<20} {'KIND':<10} {'STATUS':<10} TITLE")
            for r in rows:
                typer.echo(f"{str(r.get('id','')):<20} {str(r.get('kind','')):<10} "
                           f"{str(r.get('status','')):<10} {r.get('title') or ''}")
            typer.echo(f"{len(rows)} record(s)")
    raise typer.Exit(0)


@app.command("note")
def note_cmd(ctx: typer.Context,
             text: str = typer.Argument(..., help="Note text, a file path, or '-' for stdin"),
             tag: list[str] = typer.Option(None, "--tag"),
             format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    content = text
    if text == "-":
        content = sys.stdin.read()
    elif Path(text).is_file():
        content = Path(text).read_text(encoding="utf-8")
    svc = DatasetService(c.workspace, c.store)
    try:
        res = svc.note(content, tags=tag or [], read_only=c.read_only)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        emit(res, format="json")
    else:
        typer.echo(f"noted {res.get('id')} → {res.get('path')}")
    raise typer.Exit(0)


@app.command("diff")
def diff_cmd(ctx: typer.Context,
             a: str = typer.Argument(...), b: str = typer.Argument(...),
             operators: bool = typer.Option(False, "--operators"),
             probes: str = typer.Option(None, "--probes"),
             format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    root_a = Path(a).resolve()
    root_b = Path(b).resolve()
    if not root_a.exists():
        _fail(ServiceError("INVALID_PARAMS", f"dataset not found: {a}",
                           hint="pass a dataset directory"), g, format)
    if not root_b.exists():
        _fail(ServiceError("INVALID_PARAMS", f"dataset or bank not found: {b}",
                           hint="pass a dataset directory or bank path"), g, format)
    svc = DatasetService(c.workspace, c.store)

    def _rows(root: Path) -> dict[str, dict[str, Any]]:
        if root.is_file():
            return {}
        return {str(r.get("id")): r for r in svc._read_manifest(root) if r.get("id")}

    ra = _rows(root_a)
    rb = _rows(root_b)
    added = [rb[k] for k in sorted(set(rb) - set(ra))]
    removed = [ra[k] for k in sorted(set(ra) - set(rb))]
    changed = [{"id": k, "a": ra[k], "b": rb[k]}
               for k in sorted(set(ra) & set(rb)) if ra[k].get("sha256") != rb[k].get("sha256")]
    res = {"schema_version": 1, "kind": "dataset.diff.result", "status": "ok",
           "a": str(root_a), "b": str(root_b),
           "records": {"added": len(added), "removed": len(removed),
                       "changed": len(changed), "items": {"added": added,
                                                          "removed": removed,
                                                          "changed": changed}},
           "operators": {}, "probes": {"flipped": [], "new": [], "removed": []}}
    if format == "json":
        emit(res, format="json")
    else:
        typer.echo(f"dataset diff {root_a.name} vs {root_b.name}")
        typer.echo(f"  records added {len(added)} · removed {len(removed)} · changed {len(changed)}")
        for row in added:
            typer.echo(f"  + {row.get('id')}  {row.get('path')}")
        for row in removed:
            typer.echo(f"  - {row.get('id')}  {row.get('path')}")
        for ch in changed:
            typer.echo(f"  ~ {ch['id']}")
    raise typer.Exit(0)

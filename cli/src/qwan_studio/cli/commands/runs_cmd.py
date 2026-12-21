"""``qwan-studio runs`` commands (§6.1.2 runs)."""

from __future__ import annotations

import json
import sys
import time
from typing import Any

import typer

from ...api.base import ServiceError
from ...services.runs import JobsService
from ..common import emit, emit_error, exit_code
from ._appctx import build_ctx

app = typer.Typer(help="List, inspect, attach to, cancel, promote, and resume runs.")


def register(parent: typer.Typer) -> None:
    parent.add_typer(app, name="runs")


def _fail(exc: Exception, g: dict, fmt: str) -> None:
    err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
    emit_error(err, verbose=g.get("verbose"), json_mode=(fmt == "json"))
    raise typer.Exit(exit_code(err))


def _svc(ctx: typer.Context):
    c = build_ctx(ctx)
    return JobsService(c.store), c


def _fmt_elapsed(run: dict[str, Any]) -> str:
    start = run.get("started_at") or run.get("created_at")
    end = run.get("ended_at")
    if not start:
        return "—"
    from datetime import datetime, timezone
    def _parse(s: str) -> datetime | None:
        try:
            return datetime.fromisoformat(s.replace("Z", "+00:00"))
        except Exception:
            return None
    a = _parse(start)
    b = _parse(end) if end else datetime.now(timezone.utc)
    if not a or not b:
        return "—"
    secs = max(0, int((b - a).total_seconds()))
    if secs < 60:
        return f"{secs}s"
    if secs < 3600:
        return f"{secs // 60}m{secs % 60:02d}s"
    return f"{secs // 3600}h{(secs % 3600) // 60:02d}m"


def _event_view(ev: dict[str, Any]) -> dict[str, Any]:
    out = dict(ev)
    raw = out.pop("payload_json", None)
    if raw is not None and "payload" not in out:
        try:
            out["payload"] = json.loads(raw)
        except Exception:
            out["payload"] = raw
    return out


@app.command("list")
def list_cmd(ctx: typer.Context,
             status: str = typer.Option("all", "--status", help="active|finished|all"),
             kind: str = typer.Option(None, "--kind",
                                      help="compile|train|eval|ablate|scrape"),
             limit: int = typer.Option(20, "--limit", "-n"),
             format: str = typer.Option("human", "--format", help="human|table|json")) -> None:
    g = ctx.obj or {}
    if status not in ("active", "finished", "all"):
        _fail(ServiceError("INVALID_PARAMS", f"unknown --status value {status!r}",
                           hint="use active, finished, or all"), g, format)
    if kind and kind not in ("compile", "train", "eval", "ablate", "scrape"):
        _fail(ServiceError("INVALID_PARAMS", f"unknown --kind value {kind!r}",
                           hint="use compile, train, eval, ablate, or scrape"), g, format)
    svc, _ = _svc(ctx)
    try:
        res = svc.list(status=status, kind=kind, limit=limit)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        emit(res, format="json")
    else:
        runs = res.get("runs", [])
        if not runs:
            typer.echo("no runs")
        else:
            typer.echo(f"{'RUN':<12} {'KIND':<8} {'STATUS':<11} {'SUBJECT':<18} {'ELAPSED':>8}  BANK")
            for r in runs:
                typer.echo(f"{str(r.get('id','')):<12} {str(r.get('kind','')):<8} "
                           f"{str(r.get('status','')):<11} "
                           f"{str(r.get('subject') or '—')[:18]:<18} "
                           f"{_fmt_elapsed(r):>8}  {r.get('bank_digest') or ''}")
            typer.echo(f"showing {len(runs)} run(s)")
    raise typer.Exit(0)


@app.command("show")
def show_cmd(ctx: typer.Context,
             run_id: str = typer.Argument(..., help="Run id"),
             events: bool = typer.Option(False, "--events"),
             after_seq: int = typer.Option(0, "--after-seq"),
             limit: int = typer.Option(500, "--limit", "-n"),
             format: str = typer.Option("human", "--format", help="human|table|json")) -> None:
    g = ctx.obj or {}
    svc, _ = _svc(ctx)
    try:
        res = svc.get(run_id, events=events, after_seq=after_seq, limit=limit)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        if events:
            res = dict(res)
            res["events"] = [_event_view(e) for e in res.get("events", [])]
            res["kind"] = "run.show.result"
        emit(res, format="json")
    else:
        typer.echo(f"run {res.get('id')}  {res.get('kind')}  status={res.get('status')}")
        for k in ("subject", "created_at", "started_at", "ended_at", "bank_path",
                  "bank_digest", "stop_reason", "resumable"):
            if res.get(k) is not None:
                typer.echo(f"  {k}: {res.get(k)}")
        if events:
            typer.echo("")
            evs = res.get("events") or []
            if not evs:
                typer.echo("no events")
            for ev in evs:
                p = ev.get("payload_json")
                summary = p if isinstance(p, str) and len(p) < 120 else ""
                if p:
                    try:
                        summary = json.dumps(json.loads(p), sort_keys=True)
                    except Exception:
                        summary = str(p)
                    if len(summary) > 120:
                        summary = summary[:117] + "..."
                typer.echo(f"  {int(ev.get('seq', 0)):>5}  {ev.get('phase') or '—':<12} "
                           f"{ev.get('subphase') or '':<14} {ev.get('level') or 'info':<5} {summary}")
    raise typer.Exit(0)


@app.command("attach")
def attach_cmd(ctx: typer.Context,
               run_id: str = typer.Argument(..., help="Run id"),
               after_seq: int = typer.Option(0, "--after-seq"),
               follow: bool = typer.Option(False, "--follow"),
               format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    svc, _ = _svc(ctx)
    cursor = after_seq
    terminal = {"completed", "failed", "cancelled", "interrupted"}
    try:
        while True:
            res = svc.get(run_id, events=True, after_seq=cursor)
            staff = res.get("events") or []
            for ev in staff:
                cursor = max(cursor, int(ev.get("seq", 0)))
                view = _event_view(ev)
                if format == "json":
                    sys.stdout.write(json.dumps({"kind": "job.event", **view}) + "\n")
                    sys.stdout.flush()
                else:
                    typer.echo(f"{int(view.get('seq', 0)):>5}  {view.get('phase') or '—':<12} "
                               f"{view.get('level') or 'info':<5} {view.get('payload_json') or ''}")
            if not follow or res.get("status") in terminal:
                if format == "json":
                    sys.stdout.write(json.dumps({"kind": "result", "run_id": run_id,
                                                 "status": res.get("status"),
                                                 "next_seq": cursor}) + "\n")
                    sys.stdout.flush()
                elif not follow:
                    typer.echo(f"attached {run_id}: status={res.get('status')} "
                               f"next_seq={cursor}")
                break
            time.sleep(0.5)
    except KeyboardInterrupt:
        if format == "json":
            sys.stdout.write(json.dumps({"kind": "result", "run_id": run_id,
                                         "status": "detached", "next_seq": cursor}) + "\n")
            sys.stdout.flush()
        else:
            typer.echo(f"detached (next_seq={cursor})")
        raise typer.Exit(0)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    raise typer.Exit(0)


@app.command("cancel")
def cancel_cmd(ctx: typer.Context,
               run_id: str = typer.Argument(..., help="Run id"),
               force: bool = typer.Option(False, "--force"),
               format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    svc, c = _svc(ctx)
    try:
        res = svc.cancel(run_id, force=force, read_only=c.read_only)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        emit(res, format="json")
    elif res.get("already_finished"):
        typer.echo(f"run {run_id} already {res.get('state')}")
    else:
        typer.echo(f"cancelled run {run_id}"
                   + (" (forced)" if force else "")
                   + f" · state={res.get('state')}")
    raise typer.Exit(0)


@app.command("promote")
def promote_cmd(ctx: typer.Context,
                run_id: str = typer.Argument(..., help="Run id"),
                to: str = typer.Option(None, "--to", help="Target bank path"),
                allow_regression: bool = typer.Option(False, "--allow-regression"),
                dry_run: bool = typer.Option(False, "--dry-run"),
                format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    svc, c = _svc(ctx)
    use_dry = dry_run or bool(g.get("dry_run"))
    try:
        res = svc.promote(run_id, to=to, allow_regression=allow_regression,
                          dry_run=use_dry, read_only=c.read_only)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        emit(res, format="json")
    elif res.get("dry_run"):
        typer.echo(f"would promote run {run_id}: {res.get('from')} → {res.get('to')}"
                   + (" (allow-regression)" if allow_regression else ""))
    elif res.get("already_promoted"):
        typer.echo(f"run {run_id} already promoted")
    else:
        typer.echo(f"promoted run {run_id}: {res.get('from')} → {res.get('to')}")
    raise typer.Exit(0)


@app.command("resume")
def resume_cmd(ctx: typer.Context,
               run_id: str = typer.Argument(..., help="Run id"),
               format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    svc, c = _svc(ctx)
    try:
        res = svc.resume(run_id, read_only=c.read_only)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        emit(res, format="json")
    else:
        typer.echo(f"resumed run {run_id} · state={res.get('state')}")
    raise typer.Exit(0)

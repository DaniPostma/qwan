"""``qwan-studio bank`` commands (§6.1.2 bank)."""

from __future__ import annotations

import asyncio
from pathlib import Path
from typing import Any

import typer

from ...api.base import ServiceError
from ...services.config import ConfigService
from ..common import emit, emit_error, exit_code
from ._appctx import build_ctx

app = typer.Typer(help="Inspect, search, and compare banks.")


def register(parent: typer.Typer) -> None:
    parent.add_typer(app, name="bank")


def _resolve_bank(ctx, c, g, arg: str | None) -> str:
    if arg:
        return arg
    if g.get("bank"):
        return g["bank"]
    try:
        resolved = ConfigService(c.workspace).resolve()
        configured = (resolved.get("workspace") or {}).get("bank")
    except Exception:
        configured = None
    configured = configured or "compiled/qwan.qbin"
    p = Path(configured)
    if not p.is_absolute():
        p = Path(c.workspace) / p
    return str(p)


async def _open(c, path: str) -> str:
    res = await c.engine.request("bank.open", {"path": path, "mode": "read_only"},
                                 bank_id=path)
    if isinstance(res, dict):
        return str(res.get("bank_id") or path)
    return path


def _run_or_fail(coro, g: dict, fmt: str):
    try:
        return asyncio.run(coro)
    except Exception as exc:  # noqa: BLE001
        err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
        emit_error(err, verbose=g.get("verbose"), json_mode=(fmt == "json"))
        raise typer.Exit(exit_code(err))


@app.command("inspect")
def inspect_cmd(ctx: typer.Context,
                bank: str = typer.Argument(None, help="Bank path"),
                sections: bool = typer.Option(False, "--sections", help="Show every section"),
                health: bool = typer.Option(False, "--health", help="Show health warnings"),
                format: str = typer.Option("human", "--format")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    path = _resolve_bank(ctx, c, g, bank)
    if not Path(path).exists() and not path.startswith("fake"):
        err = ServiceError("BANK_NOT_FOUND", f"bank not found: {path}",
                           hint="compile one with `qwan-studio compile` or pass --bank")
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))

    async def _go():
        bank_id = await _open(c, path)
        return await c.engine.request("bank.inspect", {"bank_id": bank_id}, bank_id=bank_id)

    res = _run_or_fail(_go(), g, format)
    if format == "json":
        emit(res, format="json")
    else:
        typer.echo(f"bank {res.get('bank_id')} · {res.get('format')} · "
                   f"{res.get('documents')} documents · {res.get('digest')}")
        typer.echo("")
        secs = res.get("sections") or []
        typer.echo(f"{'SECTION':<18} {'GROUP':<10} {'ITEMS':>8} {'SIZE':>12} {'% FILE':>7} STATUS")
        for s in secs:
            label = f"{s.get('name')} ({s.get('id')})" if sections and s.get("id") is not None else str(s.get("name"))
            pct = s.get("pct_of_file")
            pct_s = f"{pct:.1f}%" if isinstance(pct, (int, float)) else "—"
            typer.echo(f"{label:<18} {str(s.get('group','')):<10} {s.get('items',0):>8} "
                       f"{s.get('bytes',0):>12} {pct_s:>7} {s.get('status','ok')}")
        counts = res.get("counts") or {}
        if counts:
            typer.echo("")
            typer.echo("COUNTS")
            for k, v in counts.items():
                typer.echo(f"  {k:<15} {v}")
        h = res.get("health") or {}
        warnings = list(h.get("warnings") or [])
        unknown = h.get("unknown_sections") or []
        if health or warnings or unknown:
            typer.echo("")
            typer.echo("HEALTH")
            typer.echo(f"  footer_ok {h.get('footer_ok', '—')} · digest_ok {h.get('digest_ok', '—')}")
            for w in warnings:
                typer.echo(f"  ! {w}")
            for u in unknown:
                typer.echo(f"  ! unknown section {u}")


@app.command("search")
def search_cmd(ctx: typer.Context, query: str,
               bank: str = typer.Option(None, "--bank", "-b"),
               kind: str = typer.Option("doc", "--kind", help="doc|rule|symbol|operator|all"),
               limit: int = typer.Option(20, "--limit", "-n"),
               page: int = typer.Option(0, "--page"),
               source: str = typer.Option("all", "--source",
                                          help="corpus|scraped|taught|code|all"),
               format: str = typer.Option("human", "--format")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    path = _resolve_bank(ctx, c, g, bank)
    if kind not in ("doc", "rule", "symbol", "operator", "all"):
        err = ServiceError("INVALID_PARAMS", f"unknown kind {kind!r}",
                           hint="use doc, rule, symbol, operator, or all")
        emit_error(err, json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))
    offset = page * limit

    async def _go():
        bank_id = await _open(c, path)
        res = await c.engine.request("bank.search",
                                     {"bank_id": bank_id, "query": query, "kind": kind,
                                      "limit": limit + offset},
                                     bank_id=bank_id)
        hits = list(res.get("hits") or [])
        if source != "all":
            hits = [h for h in hits if h.get("source") == source]
        res["hits"] = hits[offset: offset + limit]
        res["total"] = len(hits)
        res["showing"] = len(res["hits"])
        return res

    res = _run_or_fail(_go(), g, format)
    if format == "json":
        emit(res, format="json")
    elif not res.get("hits"):
        typer.echo("0 matches")
        if page or res.get("total"):
            typer.echo(f"showing 0 of {res.get('total', 0)}")
    else:
        for h in res["hits"]:
            score = h.get("score", 0.0)
            title = h.get("title") or ""
            path_ = h.get("path") or ""
            snip = h.get("snippet") or ""
            typer.echo(f"{h.get('doc_id','')}  {score:.2f}  {title}  {path_}:{snip}")
        typer.echo(f"showing {res.get('showing', len(res['hits']))} of {res.get('total', len(res['hits']))}")


@app.command("ternary")
def ternary_cmd(ctx: typer.Context,
                bank: str = typer.Argument(None),
                lane: int = typer.Option(0, "--lane"),
                page: int = typer.Option(0, "--page"),
                page_size: int = typer.Option(16, "--page-size"),
                histogram: bool = typer.Option(False, "--histogram"),
                ablate: int = typer.Option(None, "--ablate", help="Ablate LANE in a sandboxed job"),
                compare: str = typer.Option(None, "--compare", help="Compare with another bank"),
                format: str = typer.Option("human", "--format")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    path = _resolve_bank(ctx, c, g, bank)

    async def _go():
        bank_id = await _open(c, path)
        if ablate is not None:
            return await c.engine.request("bank.ternary.ablations.start",
                                          {"bank_id": bank_id, "lane": ablate}, bank_id=bank_id)
        res = await c.engine.request("bank.ternary.page",
                                     {"bank_id": bank_id, "section": "TernW", "lane": lane,
                                      "page": page, "page_size": page_size}, bank_id=bank_id)
        if compare:
            cid = await _open(c, compare)
            other = await c.engine.request("bank.ternary.page",
                                           {"bank_id": cid, "section": "TernW", "lane": lane,
                                            "page": page, "page_size": page_size}, bank_id=cid)
            res = {"a": res, "b": other,
                   "histogram": {"a": res.get("histogram"), "b": other.get("histogram")}}
        return res

    res = _run_or_fail(_go(), g, format)
    if format == "json":
        emit(res, format="json")
        return
    if ablate is not None:
        typer.echo(f"ablation job {res.get('job_id')} started for lane {ablate}")
        return
    if compare:
        typer.echo(f"lane {lane} histogram")
        typer.echo(f"  A {res['a'].get('histogram')}")
        typer.echo(f"  B {res['b'].get('histogram')}")
        return
    hist = res.get("histogram") or {}
    typer.echo(f"section {res.get('section','TernW')} · lane {lane} · "
               f"{res.get('total_rows',0)} rows")
    if hist or histogram:
        typer.echo(f"  zero {hist.get('zero', 0):.0%}  plus {hist.get('plus', 0):.0%}  "
                   f"minus {hist.get('minus', 0):.0%}   legend: 0 + -")
    rows = res.get("rows") or []
    if not histogram:
        for r in rows:
            trits = "".join("+" if v > 0 else "-" if v < 0 else "0" for v in r.get("features", []))
            typer.echo(f"  {r.get('row', 0):>6}  {trits}")
        if res.get("next_page") is not None:
            typer.echo(f"next page: --page {res.get('next_page')}")


@app.command("contradictions")
def contradictions_cmd(ctx: typer.Context,
                       bank: str = typer.Argument(None),
                       betti: bool = typer.Option(False, "--betti"),
                       complex_: str = typer.Option("global", "--complex"),
                       timeline: bool = typer.Option(False, "--timeline"),
                       tolerance: float = typer.Option(None, "--tolerance"),
                       format: str = typer.Option("human", "--format")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    path = _resolve_bank(ctx, c, g, bank)

    async def _go():
        bank_id = await _open(c, path)
        return await c.engine.request("bank.contradictions",
                                      {"bank_id": bank_id, "betti": betti,
                                       "complex": complex_, "timeline": timeline,
                                       "tolerance": tolerance}, bank_id=bank_id)

    try:
        res = asyncio.run(_go())
    except Exception as exc:  # noqa: BLE001
        err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
        if format != "json" and err.code == "CAPABILITY_GAP":
            typer.echo("Contradictions unavailable: rebuild qwan-engine-bridge with supports_contradictions", err=True)
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))
    if format == "json":
        emit(res, format="json")
    else:
        conflicts = res.get("conflicts") or []
        typer.echo(f"{len(conflicts)} contradiction(s)")
        for c_ in conflicts:
            typer.echo(f"  {c_.get('id')}  {c_.get('subject')}  {c_.get('relation')}  "
                       f"sources={','.join(c_.get('sources') or [])}  weight={c_.get('weight')}")
        if betti and res.get("betti"):
            b = res["betti"]
            typer.echo(f"b0 {b.get('b0')}  b1 {b.get('b1')}  solver {b.get('solver')}  "
                       f"tolerance {b.get('tolerance')}")
        if timeline:
            for row in res.get("timeline") or []:
                typer.echo(f"  {row}")


@app.command("provenance")
def provenance_cmd(ctx: typer.Context,
                   cert: str = typer.Argument(..., help="Certificate path or proof id"),
                   bank: str = typer.Option(None, "--bank", "-b"),
                   format: str = typer.Option("human", "--format", help="human|json|dot")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    path = _resolve_bank(ctx, c, g, bank)
    proof_id = cert
    if Path(cert).is_file():
        import json
        try:
            data = json.loads(Path(cert).read_text(encoding="utf-8"))
            proof_id = data.get("proof_id") or cert
        except Exception:
            pass

    async def _go():
        bank_id = await _open(c, path)
        return await c.engine.request("bank.provenance",
                                      {"bank_id": bank_id, "proof_id": proof_id},
                                      bank_id=bank_id)

    res = _run_or_fail(_go(), g, format)
    if format == "json":
        emit(res, format="json")
    elif format == "dot":
        typer.echo("digraph provenance {")
        for n in res.get("nodes") or []:
            nid = n.get("id") if isinstance(n, dict) else str(n)
            label = n.get("label", nid) if isinstance(n, dict) else nid
            typer.echo(f'  "{nid}" [label="{label}"];')
        for e in res.get("edges") or []:
            if isinstance(e, dict):
                typer.echo(f'  "{e.get("from")}" -> "{e.get("to")}" [label="{e.get("rel","")}"];')
        typer.echo("}")
    else:
        typer.echo(f"provenance for {proof_id}")
        typer.echo(f"  root {res.get('root') or '—'}")
        for n in res.get("nodes") or []:
            if isinstance(n, dict):
                typer.echo(f"  → {n.get('id')}  {n.get('kind','')}  {n.get('label','')}  "
                           f"license: {n.get('license') or 'unknown'}")
            else:
                typer.echo(f"  → {n}")


@app.command("diff")
def diff_cmd(ctx: typer.Context,
             a: str = typer.Argument(...), b: str = typer.Argument(...),
             operators: bool = typer.Option(False, "--operators"),
             probes: str = typer.Option(None, "--probes"),
             format: str = typer.Option("human", "--format")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)

    async def _go():
        ida = await _open(c, a)
        ra = await c.engine.request("bank.inspect", {"bank_id": ida}, bank_id=ida)
        idb = await _open(c, b)
        rb = await c.engine.request("bank.inspect", {"bank_id": idb}, bank_id=idb)
        return {"a": ra, "b": rb}

    res = _run_or_fail(_go(), g, format)
    if format == "json":
        emit(res, format="json")
        return
    ra, rb = res["a"], res["b"]
    typer.echo(f"A {a}  docs={ra.get('documents')} digest={ra.get('digest')}")
    typer.echo(f"B {b}  docs={rb.get('documents')} digest={rb.get('digest')}")
    sa = {s.get("name"): s for s in ra.get("sections") or []}
    sb = {s.get("name"): s for s in rb.get("sections") or []}
    for name in sorted(set(sa) | set(sb)):
        ia = (sa.get(name) or {}).get("items", 0)
        ib = (sb.get(name) or {}).get("items", 0)
        if ia != ib:
            typer.echo(f"  section {name}: {ia} → {ib} ({ib - ia:+d})")
    if operators:
        ca, cb = ra.get("counts") or {}, rb.get("counts") or {}
        for k in ("rules", "symbols", "edges", "ternary_rows", "ternary_blocks"):
            if ca.get(k) != cb.get(k):
                typer.echo(f"  {k}: {ca.get(k)} → {cb.get(k)}")
    if not ra and not rb:
        typer.echo("  no differences")

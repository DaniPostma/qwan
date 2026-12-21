"""``qwan-studio proof`` (§6.1.2)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
from pathlib import Path
from typing import Any

import typer

from ...api.base import ServiceError
from ...services.proof import ProofService
from ...services.verify import VerifyService, verify_certificate
from ...verify.verifier import VerifyCheck, VerifyResult
from ...verify import cli as verify_cli
from ..common import emit, emit_error, exit_code
from ._appctx import build_ctx

app = typer.Typer(help="Inspect, export, verify, diff, and replay proofs.")


def register(parent: typer.Typer) -> None:
    parent.add_typer(app, name="proof")


async def _open_bank(engine, bank_path: str | None) -> str | None:
    if not bank_path:
        return None
    if not Path(bank_path).exists():
        raise ServiceError("BANK_NOT_FOUND", f"bank not found: {bank_path}",
                           hint="compile one with `qwan-studio compile` or pass an existing --bank")
    await engine.request("bank.open", {"path": bank_path}, bank_id=bank_path)
    return bank_path


def _read_cert_ref(ref: str) -> dict[str, Any] | None:
    if ref == "-":
        try:
            return json.loads(sys.stdin.read())
        except Exception as exc:
            raise ServiceError("CERT_SCHEMA_INVALID", f"invalid certificate on stdin: {exc}",
                               hint="pass a .qcert.json document") from exc
    if ref.startswith("{"):
        try:
            return json.loads(ref)
        except Exception:
            return None
    p = Path(ref)
    if p.exists():
        try:
            return json.loads(p.read_text(encoding="utf-8"))
        except Exception as exc:
            raise ServiceError("CERT_SCHEMA_INVALID", f"cannot read certificate {ref}: {exc}",
                               hint="pass a valid .qcert.json file") from exc
    return None


async def _resolve_cert(c, ref: str, *, bank_path: str | None = None) -> dict[str, Any]:
    cert = _read_cert_ref(ref)
    if cert is not None:
        return cert
    svc = ProofService(c.engine, c.store)
    cert = await svc.resolve_certificate(ref, bank_id=bank_path)
    if cert is None:
        if ref == "last":
            raise ServiceError("PROOF_NOT_FOUND", "no stored proof found",
                               hint="run `qwan-studio ask --proof-out proof.qcert.json` or pass a certificate path")
        raise ServiceError("PROOF_NOT_FOUND", f"no proof {ref}",
                           hint="run `qwan-studio proof show last` or pass a .qcert.json path")
    return cert


def _cert_to_show(cert: dict[str, Any]) -> dict[str, Any]:
    adm = cert.get("admission") or {}
    nodes = cert.get("nodes") or []
    edges = cert.get("edges") or []
    return {
        "schema_version": 1, "kind": "proof.get.result", "status": "ok",
        "proof_id": cert.get("proof_id"),
        "bank_id": cert.get("bank_id"),
        "bank_digest": cert.get("bank_digest"),
        "admitted": bool(adm.get("admitted", cert.get("admitted", False))),
        "abstained": bool(not adm.get("admitted", cert.get("admitted", False))),
        "goal": cert.get("goal") or "",
        "claim": cert.get("claim") or "",
        "root": cert.get("root"),
        "rejection": cert.get("rejection") or "",
        "consistency_energy": adm.get("energy", cert.get("consistency_energy")),
        "consistency_threshold": adm.get("threshold", cert.get("consistency_threshold")),
        "spectral_gap_value": adm.get("spectral_gap", cert.get("spectral_gap_value")),
        "spectral_gap_threshold": adm.get("spectral_gap_threshold", cert.get("spectral_gap_threshold")),
        "confidence": adm.get("confidence", cert.get("confidence")),
        "total_nodes": len(nodes), "total_edges": len(edges),
        "nodes": nodes, "edges": edges, "next_after": None,
        "complete": True, "certificate": cert,
    }


def _fail(exc: Exception, g: dict, fmt: str) -> None:
    err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
    emit_error(err, verbose=g.get("verbose"), json_mode=(fmt == "json"))
    raise typer.Exit(exit_code(err))


@app.command()
def show(
    ctx: typer.Context,
    cert: str = typer.Argument("last", help="Certificate path, proof id, or 'last'"),
    node: str = typer.Option(None, "--node"),
    depth: int = typer.Option(None, "--depth"),
    format: str = typer.Option("human", "--format"),
) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    bank_path = g.get("bank")
    try:
        raw = asyncio.run(_resolve_cert(c, cert, bank_path=bank_path))
        res = _cert_to_show(raw)
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
    if format == "json":
        emit(res, format="json")
        raise typer.Exit(0)
    ps = res
    e = ps.get("consistency_energy")
    gt = ps.get("spectral_gap_value")
    typer.echo(f"proof {ps.get('proof_id')}  status={'certified' if ps.get('admitted') else 'abstained'}")
    typer.echo(f"  energy {e if e is not None else '—'} ≤ "
               f"{ps.get('consistency_threshold') if ps.get('consistency_threshold') is not None else '—'}"
               f"  λ₂ {gt if gt is not None else '—'} ≥ "
               f"{ps.get('spectral_gap_threshold') if ps.get('spectral_gap_threshold') is not None else '—'}"
               f"  {ps.get('total_nodes', 0)} nodes · {ps.get('total_edges', 0)} edges")
    typer.echo(f"  goal: {ps.get('goal')}")
    typer.echo(f"  claim: {ps.get('claim')}")
    if ps.get("bank_digest"):
        typer.echo(f"  bank: {ps.get('bank_digest')}")
    nodes = ps.get("nodes") or []
    by_id = {str(n.get("id")): n for n in nodes if isinstance(n, dict)}
    root_id = ps.get("root")
    if not root_id and nodes:
        root_id = str(nodes[0].get("id"))
    children: dict[str, list[dict[str, Any]]] = {}
    for n in nodes:
        if not isinstance(n, dict):
            continue
        for pid in n.get("premises") or []:
            children.setdefault(str(pid), []).append(n)
    for e_ in ps.get("edges") or []:
        if not isinstance(e_, dict):
            continue
        frm, to = str(e_.get("from")), str(e_.get("to"))
        if frm in by_id and to in by_id:
            # Edges point root -> child in the engine representation.
            kids = children.setdefault(frm, [])
            target = by_id[to]
            if target not in kids:
                kids.append(target)
    max_depth = 50 if depth is None else max(0, min(int(depth), 50))
    seen: set[str] = set()

    def _print_tree(nid: str, level: int) -> None:
        if level > max_depth or nid in seen:
            return
        seen.add(nid)
        n = by_id.get(nid)
        if not n:
            return
        glyph = {"goal": "◎", "document": "▣", "claim": "◇", "rule": "≡"}.get(str(n.get("kind")), "•")
        ref = ""
        if n.get("doc_id") is not None:
            ref = f" doc:{n.get('doc_id')}"
        if n.get("rule_id") not in (None, 4294967295):
            ref += f" rule:{n.get('rule_id')}"
        en = n.get("energy")
        typer.echo(f"{'  ' * level}{glyph} {n.get('kind', 'node')} {nid} {n.get('relation', '')}"
                   f"{ref}  energy {en if en is not None else '—'}")
        for child in children.get(nid, []):
            _print_tree(str(child.get("id")), level + 1)

    if nodes:
        typer.echo("")
        typer.echo("DERIVATION")
        _print_tree(str(root_id), 0)
        for n in nodes:
            nid = str(n.get("id"))
            if nid not in seen:
                _print_tree(nid, 0)
    if node:
        n = by_id.get(node)
        if not n:
            err = ServiceError("PROOF_NOT_FOUND", f"node {node} not in proof",
                               hint="run `qwan-studio proof show` to list node ids")
            _fail(err, g, format)
        typer.echo("")
        typer.echo(f"NODE {node}")
        for k in ("kind", "token", "relation", "premises", "doc_id", "rule_id",
                  "provenance", "section", "energy", "weight"):
            typer.echo(f"  {k}: {n.get(k)}")
    raise typer.Exit(0)


@app.command()
def verify(
    ctx: typer.Context,
    cert: str = typer.Argument("last", help="Certificate path, proof id, or 'last'"),
    bank: str = typer.Option(None, "--bank", "-b"),
    independent: bool = typer.Option(False, "--independent", help="engine-free verification"),
    check_signature: bool = typer.Option(False, "--check-signature"),
    format: str = typer.Option("human", "--format", help="human|json|junit|sarif"),
) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    bank_path = bank or g.get("bank")
    if format not in ("human", "json", "junit", "sarif", "table"):
        err = ServiceError("INVALID_PARAMS", f"unsupported format {format!r}",
                           hint="use human, json, junit, or sarif")
        _fail(err, g, format)
    try:
        raw_cert = asyncio.run(_resolve_cert(c, cert, bank_path=bank_path))
        if bank_path and not Path(bank_path).exists():
            raise ServiceError("BANK_NOT_FOUND", f"bank not found: {bank_path}",
                               hint="compile one with `qwan-studio compile` or omit --bank")
        if independent:
            res = verify_certificate(raw_cert, bank_path=bank_path, mode="independent",
                                     require_signature=check_signature)
        else:
            async def _run():
                await _open_bank(c.engine, bank_path)
                return await c.engine.request(
                    "proof.verify",
                    {"certificate": raw_cert, "bank": {"path": bank_path or ""},
                     "mode": "engine",
                     "checks": ["schema", "digest", "references", "acyclic", "rules",
                                "provenance", "energy", "spectral_gap", "bank_digest"]},
                    bank_id=bank_path)
            res = asyncio.run(_run())
    except ServiceError as exc:
        _fail(exc, g, format)
        return
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    # Normalize engine result into proof.verify.result shape.
    ok = bool(res.get("ok"))
    if format in ("json",):
        emit({"schema_version": 1, "kind": "proof.verify.result", "status": "ok", **res}, format="json")
        raise typer.Exit(0 if ok else 4)
    if format in ("junit", "sarif"):
        checks = [VerifyCheck(id=str(c_.get("id")), ok=bool(c_.get("ok")),
                              value=c_.get("value") if isinstance(c_.get("value"), (int, float)) else None,
                              threshold=c_.get("threshold") if isinstance(c_.get("threshold"), (int, float)) else None,
                              op=c_.get("op"), detail=c_.get("detail"))
                  for c_ in res.get("checks", [])]
        vr = VerifyResult(ok=ok, reason_code=res.get("reason_code"),
                          mode=res.get("mode", "independent"), checks=checks,
                          verified_at=res.get("verified_at", ""),
                          elapsed_ms=float(res.get("elapsed_ms") or 0.0),
                          proof_id=res.get("proof_id"))
        sys.stdout.write(verify_cli.render_junit(vr) if format == "junit"
                         else verify_cli.render_sarif(vr))
        raise typer.Exit(0 if ok else 4)
    # human check table
    for chk in res.get("checks", []):
        cid = chk.get("id")
        if cid == "signature" and not chk.get("value") and chk.get("ok"):
            typer.echo("○ signature      (not present)")
            continue
        mark = "✓" if chk.get("ok") else "✕"
        val = chk.get("value")
        thr = chk.get("threshold")
        op = chk.get("op") or ""
        value_s = ""
        if val is not None and thr is not None and not isinstance(val, str):
            value_s = f" {val} {op} {thr}"
        elif chk.get("detail"):
            value_s = f" ({chk.get('detail')})"
        typer.echo(f"{mark} {str(cid):<12}{value_s}")
    verdict = "VERIFIED" if ok else "FAILED"
    if not ok and res.get("reason_code"):
        verdict += f" ({res.get('reason_code')})"
    typer.echo(f"verdict: {verdict}  mode={res.get('mode')}  elapsed={res.get('elapsed_ms')}ms")
    raise typer.Exit(0 if ok else 4)


@app.command()
def export(
    ctx: typer.Context,
    cert: str = typer.Argument("last"),
    output: str = typer.Option(None, "-o", "--out"),
    embed_evidence: bool = typer.Option(False, "--embed-evidence"),
    sign: str = typer.Option(None, "--sign"),
    allow_invalid: bool = typer.Option(False, "--allow-invalid"),
    format: str = typer.Option("human", "--format"),
) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    bank_path = g.get("bank")
    try:
        raw = asyncio.run(_resolve_cert(c, cert, bank_path=bank_path))
        document = dict(raw)
        if embed_evidence:
            evidence = document.get("evidence")
            if not evidence:
                spans = []
                for n in document.get("nodes") or []:
                    if not isinstance(n, dict):
                        continue
                    did = n.get("doc_id")
                    if did is None:
                        continue
                    text = str(n.get("token") or document.get("claim") or "")
                    spans.append({
                        "doc_id": did, "start": 0, "end": len(text), "text": text,
                        "hash": hashlib.sha256(text.encode("utf-8")).hexdigest(),
                    })
                evidence = {"spans": spans}
            document["evidence"] = evidence
            try:
                from ...verify.canonicalize import compute_proof_id
                document["proof_id"] = compute_proof_id(document)
            except Exception:
                pass
        blob = json.dumps(document, indent=2, sort_keys=True) + "\n"
        if embed_evidence and len(blob.encode("utf-8")) > 2 * 1024 * 1024:
            raise ServiceError("CERT_TOO_LARGE", "embedded evidence exceeds 2 MiB",
                               hint="export without --embed-evidence or trim cited spans")
        ver = verify_certificate(document, bank_path=bank_path, mode="independent")
        if not ver.get("ok") and not allow_invalid:
            failed = [c_.get("id") for c_ in ver.get("checks", []) if not c_.get("ok")]
            raise ServiceError("PROOF_INVALID",
                               f"certificate failed verification before export: {', '.join(failed)}",
                               hint="fix the proof or pass --allow-invalid to export anyway")
        if output == "-":
            sys.stdout.write(blob)
            raise typer.Exit(0)
        out = output or f"proof-{document.get('proof_id','unknown')}.qcert.json"
        Path(out).write_text(blob, encoding="utf-8")
        if format == "json":
            emit({"schema_version": 1, "kind": "proof.export.result", "status": "ok",
                  "path": out, "proof_id": document.get("proof_id")}, format="json")
        else:
            typer.echo(f"wrote {out}")
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
    raise typer.Exit(0)


@app.command()
def subgraph(
    ctx: typer.Context,
    proof_id: str = typer.Argument(help="Proof id"),
    node: str = typer.Option(..., "--node"),
    depth: int = typer.Option(2, "--depth"),
    max_nodes: int = typer.Option(150, "--max-nodes"),
    format: str = typer.Option("human", "--format"),
) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    bank_path = g.get("bank")

    async def _run():
        raw = await _resolve_cert(c, proof_id, bank_path=bank_path)
        nodes = raw.get("nodes") or []
        edges = raw.get("edges") or []
        by_id = {str(n.get("id")): n for n in nodes if isinstance(n, dict)}
        if node not in by_id and node not in {str(x) for x in by_id}:
            raise ServiceError("PROOF_NOT_FOUND", f"node {node} not in proof {proof_id}",
                               hint="run `qwan-studio proof show` to list node ids")
        node = str(node)
        adj: dict[str, set[str]] = {}
        for n in nodes:
            if not isinstance(n, dict):
                continue
            nid = str(n.get("id"))
            for pid in n.get("premises") or []:
                adj.setdefault(nid, set()).add(str(pid))
                adj.setdefault(str(pid), set()).add(nid)
        for e_ in edges:
            if isinstance(e_, dict):
                a, b = str(e_.get("from")), str(e_.get("to"))
                adj.setdefault(a, set()).add(b)
                adj.setdefault(b, set()).add(a)
        frontier = {node}
        chosen: set[str] = {node}
        for _ in range(max(0, int(depth))):
            nxt: set[str] = set()
            for x in frontier:
                nxt |= adj.get(x, set())
            nxt -= chosen
            if len(chosen | nxt) >= max_nodes:
                break
            chosen |= nxt
            frontier = nxt
        truncated = len(chosen) >= max_nodes
        sub_nodes = [n for n in nodes if isinstance(n, dict) and str(n.get("id")) in chosen]
        sub_edges = [e_ for e_ in edges if isinstance(e_, dict)
                     and str(e_.get("from")) in chosen and str(e_.get("to")) in chosen]
        return {"schema_version": 1, "kind": "proof.subgraph.result", "status": "ok",
                "proof_id": raw.get("proof_id") or proof_id, "center": node,
                "nodes": sub_nodes, "edges": sub_edges, "truncated": truncated,
                "total": len(chosen)}

    try:
        res = asyncio.run(_run())
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        emit(res, format="json")
    else:
        typer.echo(f"subgraph center={res['center']} nodes={len(res['nodes'])} "
                   f"edges={len(res['edges'])}{' (truncated)' if res.get('truncated') else ''}")
        for n in res["nodes"]:
            typer.echo(f"  node {n.get('id')} {n.get('kind')} {n.get('token', '')[:60]}")
        for e_ in res["edges"]:
            typer.echo(f"  edge {e_.get('from')} -> {e_.get('to')} {e_.get('rel', '')}")
    raise typer.Exit(0)


def _diff_certs(a_cert: dict[str, Any], b_cert: dict[str, Any], by: str) -> dict[str, Any]:
    adm_a = a_cert.get("admission") or {}
    adm_b = b_cert.get("admission") or {}
    na = {str(n.get("id")): n for n in (a_cert.get("nodes") or []) if isinstance(n, dict)}
    nb = {str(n.get("id")): n for n in (b_cert.get("nodes") or []) if isinstance(n, dict)}
    changes: list[dict[str, Any]] = []
    unchanged = added = removed = relabeled = re_premised = 0
    for nid, n in na.items():
        if nid not in nb:
            removed += 1
            changes.append({"kind": "node_removed", "id": nid, "a": n})
            continue
        m = nb[nid]
        same = (n.get("kind") == m.get("kind") and n.get("token") == m.get("token")
                and n.get("relation") == m.get("relation") and n.get("doc_id") == m.get("doc_id"))
        if n.get("token") != m.get("token") or n.get("relation") != m.get("relation"):
            relabeled += 1
            changes.append({"kind": "node_relabeled", "id": nid,
                            "a": {"token": n.get("token"), "relation": n.get("relation")},
                            "b": {"token": m.get("token"), "relation": m.get("relation")}})
        elif list(n.get("premises") or []) != list(m.get("premises") or []):
            re_premised += 1
            changes.append({"kind": "node_re_premised", "id": nid,
                            "a": n.get("premises"), "b": m.get("premises")})
        elif same:
            unchanged += 1
    for nid, m in nb.items():
        if nid not in na:
            added += 1
            changes.append({"kind": "node_added", "id": nid, "b": m})
    if by == "provenance":
        pa = {str(r.get("doc_id")): r for r in ((a_cert.get("provenance") or {}).get("records") or [])
              if isinstance(r, dict)}
        pb = {str(r.get("doc_id")): r for r in ((b_cert.get("provenance") or {}).get("records") or [])
              if isinstance(r, dict)}
        for did in sorted(set(pa) | set(pb), key=str):
            if did not in pb:
                changes.append({"kind": "provenance_removed", "doc_id": did, "a": pa[did]})
            elif did not in pa:
                changes.append({"kind": "provenance_added", "doc_id": did, "b": pb[did]})
            elif pa[did].get("digest") != pb[did].get("digest"):
                changes.append({"kind": "provenance_changed", "doc_id": did,
                                "a": pa[did], "b": pb[did]})
    if by == "energy":
        changes.sort(key=lambda ch: ch.get("kind", ""))
    ea = adm_a.get("energy")
    eb = adm_b.get("energy")
    ga = adm_a.get("spectral_gap")
    gb = adm_b.get("spectral_gap")
    summary = {
        "unchanged": unchanged, "added": added, "removed": removed,
        "relabeled": relabeled, "re_premised": re_premised,
        "status_changed": a_cert.get("status") != b_cert.get("status"),
        "admission": {"a": adm_a.get("admitted"), "b": adm_b.get("admitted")},
        "energy": {"a": ea, "b": eb,
                   "delta": (eb - ea) if isinstance(ea, (int, float)) and isinstance(eb, (int, float)) else None},
        "spectral_gap": {"a": ga, "b": gb,
                         "delta": (gb - ga) if isinstance(ga, (int, float)) and isinstance(gb, (int, float)) else None},
        "nodes": {"a": len(na), "b": len(nb), "delta": len(nb) - len(na)},
        "edges": {"a": len(a_cert.get("edges") or []), "b": len(b_cert.get("edges") or []),
                  "delta": len(b_cert.get("edges") or []) - len(a_cert.get("edges") or [])},
        "provenance": {
            "a": len((a_cert.get("provenance") or {}).get("records") or []),
            "b": len((b_cert.get("provenance") or {}).get("records") or []),
        },
    }
    material = None
    if a_cert.get("status") != b_cert.get("status"):
        material = {"field": "status", "a": a_cert.get("status"), "b": b_cert.get("status")}
    elif adm_a.get("admitted") != adm_b.get("admitted"):
        material = {"field": "admission", "a": adm_a.get("admitted"), "b": adm_b.get("admitted")}
    elif changes:
        material = changes[0]
    return {"a": a_cert.get("proof_id"), "b": b_cert.get("proof_id"),
            "summary": summary, "changes": changes,
            "first_material_difference": material}


@app.command()
def diff(
    ctx: typer.Context,
    a: str = typer.Argument(help="First proof id or certificate"),
    b: str = typer.Argument(help="Second proof id or certificate"),
    by: str = typer.Option("structural", "--by"),
    explain: bool = typer.Option(False, "--explain"),
    format: str = typer.Option("human", "--format"),
) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    bank_path = g.get("bank")
    if by not in ("structural", "provenance", "energy"):
        _fail(ServiceError("INVALID_PARAMS", f"unknown --by value {by!r}",
                           hint="use structural, provenance, or energy"), g, format)
    try:
        ca = asyncio.run(_resolve_cert(c, a, bank_path=bank_path))
        cb = asyncio.run(_resolve_cert(c, b, bank_path=bank_path))
        res = _diff_certs(ca, cb, by)
        res.update({"schema_version": 1, "kind": "proof.diff.result", "status": "ok"})
    except Exception as exc:  # noqa: BLE001
        _fail(exc, g, format)
        return
    if format == "json":
        emit(res, format="json")
        raise typer.Exit(0)
    s = res["summary"]
    typer.echo(f"proof diff {res['a']} vs {res['b']}  (--by {by})")
    typer.echo(f"  status {ca.get('status')} -> {cb.get('status')}"
               f"{'  (changed)' if s['status_changed'] else '  (same)'}")
    typer.echo(f"  admission {s['admission']['a']} -> {s['admission']['b']}")
    e, gap = s["energy"], s["spectral_gap"]
    typer.echo(f"  energy {e['a']} -> {e['b']}  λ₂ {gap['a']} -> {gap['b']}")
    typer.echo(f"  nodes {s['nodes']['a']} -> {s['nodes']['b']} ({s['nodes']['delta']:+d})"
               f" · edges {s['edges']['a']} -> {s['edges']['b']} ({s['edges']['delta']:+d})"
               f" · provenance {s['provenance']['a']} -> {s['provenance']['b']}")
    typer.echo(f"  unchanged {s['unchanged']} · added {s['added']} · removed {s['removed']}"
               f" · relabeled {s['relabeled']} · re-premised {s['re_premised']}")
    if explain and res.get("first_material_difference"):
        typer.echo(f"  first material difference: {json.dumps(res['first_material_difference'])}")
    raise typer.Exit(0)

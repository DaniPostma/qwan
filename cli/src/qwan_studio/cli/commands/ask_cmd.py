"""``qwan-studio ask`` (§6.1.2)."""

from __future__ import annotations

import asyncio
import hashlib
import json
import sys
import textwrap
from pathlib import Path

import typer

from ...api import engine as api_engine
from ...api.base import ServiceError
from ...services.ask import AskRequest, AskService
from ...services.config import ConfigService
from ..common import emit, emit_error, exit_code
from ._appctx import build_ctx

app = typer.Typer(help="Ask a question against a bank.")


def register(parent: typer.Typer) -> None:
    parent.add_typer(app, name="ask")


def _wrap(text: str, width: int = 62) -> list[str]:
    return textwrap.wrap(text or "", width=width) or [""]


def _panel(title: str, lines: list[str], inner: int = 62) -> str:
    """Draw a 66-column ASCII card for human ask output."""
    out = ["+-" + f" {title} ".center(inner, "-") + "-+"]
    for piece in lines:
        for sub in str(piece).split("\n"):
            shown = sub if len(sub) <= inner else sub[: inner - 1] + "…"
            out.append("| " + shown.ljust(inner) + " |")
    out.append("+" + "-" * (inner + 2) + "+")
    return "\n".join(out)


def resolve_bank(c, g: dict, explicit: str | None = None) -> str:
    bank = explicit or g.get("bank")
    if not bank:
        try:
            cfg = ConfigService(c.workspace).resolve()
            bank = (cfg.get("workspace") or {}).get("bank")
        except Exception:
            bank = None
    if not bank:
        # implicit default if the workspace has a compiled bank
        default = Path(c.workspace) / "compiled" / "qwan.qbin"
        if default.exists():
            bank = str(default)
    if not bank:
        raise ServiceError("BANK_NOT_FOUND", "no bank configured",
                           hint="pass --bank or run `qwan-studio init` first")
    p = Path(bank)
    if not p.is_absolute() and (Path(c.workspace) / p).exists():
        p = (Path(c.workspace) / p).resolve()
    return str(p)


@app.command()
def main(
    ctx: typer.Context,
    question: str = typer.Argument(None, help="Question (or '-' for stdin)"),
    bank: str = typer.Option(None, "--bank", "-b", help="Bank to use"),
    session: str = typer.Option(None, "--session", help="Persist to a session"),
    save_session: bool = typer.Option(False, "--save-session", help="Create the session if absent"),
    no_context: bool = typer.Option(False, "--no-context", help="Ignore recent turns"),
    explain: str = typer.Option(None, "--explain", help="outline|full"),
    proof_out: str = typer.Option(None, "--proof-out", help="Write .qcert.json to FILE"),
    threshold: float = typer.Option(None, "--threshold", help="Admission energy threshold"),
    spectral_gap: float = typer.Option(None, "--spectral-gap", help="Spectral gap threshold"),
    creativity: int = typer.Option(None, "--creativity", min=0, max=2),
    pushback: int = typer.Option(None, "--pushback", min=0, max=2),
    allow_abstain: bool = typer.Option(False, "--allow-abstain", help="Map abstention to exit 0"),
    timeout: str = typer.Option(None, "--timeout"),
    replay_out: str = typer.Option(None, "--replay-out", help="Write replay artifact to FILE"),
    format: str = typer.Option("human", "--format", help="human|json|jsonl"),
) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    q = question
    if q == "-" or (q is None and not sys.stdin.isatty()):
        q = sys.stdin.read().strip()
    if not q:
        err = ServiceError("NO_QUESTION", "no question provided",
                           hint='pass a question or pipe it with `-`')
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))

    try:
        bank = resolve_bank(c, g, bank)
    except Exception as exc:  # noqa: BLE001
        err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))

    if explain is not None and explain not in ("outline", "full"):
        err = ServiceError("INVALID_PARAMS", f"invalid --explain value {explain!r}",
                           hint="use outline or full")
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))

    opts = api_engine.AskOptions()
    if threshold is not None:
        opts = opts.model_copy(update={"threshold": threshold})
    if spectral_gap is not None:
        opts = opts.model_copy(update={"spectral_gap": spectral_gap})
    if creativity is not None:
        opts = opts.model_copy(update={"creativity": creativity})
    if pushback is not None:
        opts = opts.model_copy(update={"pushback": pushback})

    svc = AskService(c.engine, c.store)
    try:
        res = asyncio.run(svc.ask(AskRequest(
            question=q, bank_id=bank, session_id=session, save_session=save_session,
            use_context=not no_context, options=opts, want_proof="auto",
            timeout=float(timeout) if timeout else None), bank_id=bank))
    except Exception as exc:  # noqa: BLE001
        err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))

    inner = res.result
    if proof_out:
        if not inner.proof:
            err = ServiceError("PROOF_NOT_FOUND", "no certificate was produced for this query",
                               hint="ask a question the bank can certify, or use dataset teach")
            emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
            raise typer.Exit(exit_code(err))
        blob = json.dumps(inner.proof, indent=2, sort_keys=True) + "\n"
        if proof_out == "-":
            sys.stdout.write(blob)
        else:
            Path(proof_out).write_text(blob, encoding="utf-8")
        if proof_out == "-":
            return
    if replay_out:
        artifact = {
            "schema_version": 1, "kind": "replay", "query_id": inner.query_id,
            "question": q, "options": opts.model_dump(), "context": [],
            "bank_path": bank, "bank_digest": inner.bank_digest,
            "engine_version": inner.engine_version,
            "engine_build": inner.replay.engine_build if inner.replay else None,
            "protocol_version": inner.replay.protocol_version if inner.replay else 1,
            "client_version": __import__("qwan_studio").__version__,
            "expected": {
                "status": inner.status, "proof_id": inner.proof_id,
                "answer_sha256": hashlib.sha256(inner.answer.encode()).hexdigest()[:16],
                "reason_code": inner.reason_code,
                "energy": inner.proof_summary.energy,
                "spectral_gap": inner.proof_summary.spectral_gap,
                "node_count": inner.proof_summary.nodes,
            },
        }
        blob = json.dumps(artifact, indent=2) + "\n"
        if replay_out == "-":
            sys.stdout.write(blob)
            return
        Path(replay_out).parent.mkdir(parents=True, exist_ok=True)
        Path(replay_out).write_text(blob, encoding="utf-8")

    if format in ("json", "jsonl"):
        emit(res, format="json")
        raise typer.Exit(0)

    status = inner.status
    ps = inner.proof_summary
    quiet = bool(g.get("quiet"))
    if status == "certified":
        energy = f"{ps.energy:.2f}" if ps.energy is not None else "—"
        ethr = f"{ps.energy_threshold:.2f}" if ps.energy_threshold is not None else "—"
        gap = f"{ps.spectral_gap:.2f}" if ps.spectral_gap is not None else "—"
        gthr = f"{ps.spectral_gap_threshold:.2f}" if ps.spectral_gap_threshold is not None else "—"
        gate = (f"energy {energy} ≤ {ethr}   λ₂ {gap} ≥ {gthr}   "
                f"{ps.nodes} nodes · {ps.sources} sources")
        typer.echo(_panel("✓ CERTIFIED", _wrap(gate)))
        typer.echo("")
        typer.echo(_panel("ANSWER", _wrap(inner.answer)))
        typer.echo("")
        typer.echo(_panel("PROOF", [
            f"proof id   {inner.proof_id}",
            f"show       qwan-studio proof show {inner.proof_id}",
            f"verify     qwan-studio proof verify {inner.proof_id} --independent",
        ]))
        if not quiet:
            typer.echo(f"Next:  qwan-studio proof show {inner.proof_id}")
        if explain:
            typer.echo("")
            typer.echo("EXPLANATION")
            typer.echo(f"  goal: {q}")
            typer.echo(f"  energy: {energy} ≤ {ethr}  (gate passes)")
            typer.echo(f"  spectral gap: {gap} ≥ {gthr}  (gate passes)")
            typer.echo(f"  nodes={ps.nodes} edges={ps.edges} sources={ps.sources}")
            if explain == "full" and inner.proof:
                typer.echo("")
                typer.echo(json.dumps(inner.proof, indent=2, sort_keys=True))
    else:
        typer.echo(_panel("⊘ ABSTAINED", [f"reason   {inner.reason_code}"]))
        typer.echo("")
        typer.echo(_panel("ANSWER", _wrap(
            inner.answer or "No passage in this bank supports this question, so no certificate was produced.")))
        if inner.nearest_misses:
            typer.echo("")
            near = [f"{m.doc_id} \"{m.title}\" ({m.score})" for m in inner.nearest_misses]
            typer.echo(_panel("NEAREST MISSES", near))
        if not quiet:
            typer.echo(f"Next:    qwan-studio dataset teach --question \"{q}\" --answer-file answer.md")
        if status == "abstained" and not allow_abstain:
            raise typer.Exit(3)
    raise typer.Exit(0)

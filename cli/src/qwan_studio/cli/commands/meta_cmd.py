"""Top-level meta/health/search/stats commands (§6.1.2)."""

from __future__ import annotations

import json
import sys
import textwrap
from pathlib import Path

import typer

from ...api.base import ServiceError
from ...services.doctor import DoctorService
from ...services.search import SearchRequest, SearchService
from ...services.stats import StatsRequest, StatsService
from ..common import emit, emit_error, exit_code
from ._appctx import build_ctx

COMMANDS = [
    ("init", "Create a workspace", "qwan-studio init [DIR] [--sample]"),
    ("doctor", "Run health checks", "qwan-studio doctor [--fix] [--paths]"),
    ("config", "Read/write layered configuration", "qwan-studio config get|set|unset|list|show|validate"),
    ("version", "Print version information", "qwan-studio version"),
    ("schema", "Print JSON Schema documents", "qwan-studio schema [NAME]"),
    ("compile", "Compile a dataset into a bank", "qwan-studio compile [DATASET] [--out BANK]"),
    ("ask", "Ask a question against a bank", "qwan-studio ask [QUESTION]"),
    ("replay", "Replay a recorded query", "qwan-studio replay <TRACE|ID>"),
    ("proof", "Inspect/verify/diff/export proofs", "qwan-studio proof show|verify|export|subgraph|diff"),
    ("bank", "Inspect/search bank data", "qwan-studio bank inspect|search|ternary|contradictions|provenance|diff"),
    ("dataset", "Curate dataset records", "qwan-studio dataset add|teach|dedup|validate|review|note"),
    ("runs", "List/inspect/manage runs", "qwan-studio runs list|show|cancel|promote|resume"),
    ("daemon", "Manage the local daemon", "qwan-studio daemon start|stop|status|logs"),
    ("stats", "Local query analytics", "qwan-studio stats [--since 7d]"),
    ("search", "Search the workspace", "qwan-studio search <QUERY>"),
    ("studio", "Launch the TUI or plain renderer", "qwan-studio studio [--screen ID] [--plain]"),
    ("completions", "Generate shell completions", "qwan-studio completions bash|zsh|fish|powershell"),
    ("help", "Concise help / command list", "qwan-studio help [TOPIC|--all]"),
    ("man", "Long-form manual", "qwan-studio man [TOPIC]"),
]

MANUALS: dict[str, str] = {
    "overview": """QWAN STUDIO MANUAL — OVERVIEW

QWAN Studio is a local, proof-first workbench around a compiled reasoning bank
(.qbin). Ask a question and get either a certified answer with a verifiable
proof certificate, or an explicit abstention with nearest misses.

  dataset/                    compile                     bank (.qbin)
  +-----------+        +-------------------+        +----------------+
  | corpus    | -----> | qwan-compile      | -----> | qwan.qbin      |
  | taught    |        | dataset -> .qbin  |        |                |
  | scraped   |        +-------------------+        +----------------+
  +-----------+                                             |
                                                            | ask
                                                            v
  +-----------------------------+    +------------------------------------+
  | proof verify --independent  |<---| certified answer + proof cert      |
  +-----------------------------+    | OR abstention + nearest misses     |
                                     +------------------------------------+

Typical flow:
  1. qwan-studio init mylab --sample
  2. qwan-studio compile
  3. qwan-studio ask "How do plants make energy?"
  4. qwan-studio proof show last
  5. qwan-studio proof verify last --independent
  6. qwan-studio studio            # full TUI
""",
    "ask": """QWAN STUDIO MANUAL — ASK

qwan-studio ask [QUESTION|-] [--bank BANK] [--session ID] [--save-session]
                [--explain outline|full] [--proof-out FILE] [--replay-out FILE]
                [--threshold E] [--spectral-gap G] [--allow-abstain]

A certified answer passes two gates: consistency energy <= threshold and
spectral gap >= threshold. An abstention is not an error — it means the bank
lacks evidence; exit code 3 unless --allow-abstain is passed. Use `-` to read
the question from stdin.
""",
    "compile": """QWAN STUDIO MANUAL — COMPILE

qwan-studio compile [DATASET] [--out BANK] [--jobs N] [--incremental]
                    [--explain] [--dry-run] [--watch]
                    [--no-corpus] [--no-expanded] [--no-dialogue] [--no-code]
                    [--no-scraped] [--no-dedup] [--ternary-only] [--limit N]

Packs a dataset into one .qbin bank using qwan-compile. Output is written to
a temporary file and atomically renamed only after success; on failure the
previous bank remains intact.
""",
    "proof": """QWAN STUDIO MANUAL — PROOFS

qwan-studio proof show <CERT|ID|last>
qwan-studio proof verify <CERT|ID|last> [--independent] [--check-signature]
qwan-studio proof export <ID|last> [-o FILE] [--embed-evidence]
qwan-studio proof subgraph <ID> --node NODE [--depth N]
qwan-studio proof diff <A> <B> [--by structural|provenance|energy]

Certificates (.qcert.json, schema v2) carry the goal, claim, derivation DAG,
energy/spectral gates and provenance. `--independent` verifies without the
engine using the same code as `qwan-verify`.
""",
    "verify": """QWAN STUDIO MANUAL — VERIFY

qwan-studio proof verify <CERT> [--bank BANK] [--independent]
                        [--check-signature] [--format human|json|junit|sarif]

Checks: schema, references, acyclic, rules, provenance, energy, spectral gap,
bank digest, signature. Exit 0 if all checks pass, 4 on failure, 6 if the
certificate or bank is missing.
""",
    "bank": """QWAN STUDIO MANUAL — BANK

qwan-studio bank inspect [BANK] [--sections] [--health]
qwan-studio bank search <QUERY> [--kind doc|rule|symbol|operator|all] [--limit N]
qwan-studio bank ternary [BANK] [--lane N] [--page N] [--histogram]
qwan-studio bank contradictions [BANK] [--betti] [--complex ID]
qwan-studio bank provenance <CERT|ID> [--format human|json|dot]
qwan-studio bank diff <A> <B> [--operators]
""",
    "dataset": """QWAN STUDIO MANUAL — DATASET

qwan-studio dataset add <URL|FILE|->... [--subject S] [--dry-run] [--no-compile]
qwan-studio dataset teach --question Q --answer A | --title T --text BODY
qwan-studio dataset dedup [--dry-run]
qwan-studio dataset validate [DATASET] [--strict]
qwan-studio dataset review [--list] [--accept ID | --reject ID --reason TEXT]
qwan-studio dataset note <TEXT|-> [--tag T]

Taught documents and QA pairs are written under dataset/scraped/docs/<id>.json
and indexed in scraped/manifest.jsonl so the compiler ingests them.
""",
    "config": """QWAN STUDIO MANUAL — CONFIG

qwan-studio config get <KEY> [--origin]
qwan-studio config set <KEY> <VALUE> [--workspace|--user]
qwan-studio config unset <KEY> [--workspace|--user]
qwan-studio config list [--all] [--format table|json|toml]
qwan-studio config show [--origin]
qwan-studio config validate [FILE]

Layer order (lowest to highest): defaults -> user -> workspace -> flags.
""",
    "studio": """QWAN STUDIO MANUAL — STUDIO (TUI)

qwan-studio studio [--screen home|ask|proof|proof-diff|bank|dataset|runs|
                    eval|contradictions|verify|preferences|help]
                   [--open URL|PATH] [--plain|--print] [--no-restore]

Screens: Home, Ask, Proof, Proof Diff, Bank, Dataset, Runs, Eval, Verify,
Preferences, Help. Keys: Ctrl+P command palette, ? help, / search, q quit.
""",
    "format": """QWAN STUDIO MANUAL — OUTPUT FORMATS

--format human   readable text on stdout (default)
--format json    one versioned JSON document: schema_version, kind, status
--format jsonl   one event per line, ending with one result/error line
--format table   aligned columns for list commands
--format csv     one row per group with a header (stats)
--format junit   CI report for proof verify / eval
--format sarif   static-analysis report for proof verify

Progress and warnings always go to stderr; machine formats never include ANSI.
""",
    "limits": """QWAN STUDIO MANUAL — LIMITS

Questions: up to 8192 characters. Proof page: up to 2000 nodes per request.
Frames: protocol max 16 MiB. Terminal: minimum 60x20 for the TUI (use --plain
when smaller). Dataset documents: 32 MiB body limit in the compiler.
""",
    "runs": """QWAN STUDIO MANUAL — RUNS

qwan-studio runs list [--status active|finished|all] [--kind KIND] [--limit N]
qwan-studio runs show <RUN> [--events] [--after-seq N] [--limit N]
qwan-studio runs attach <RUN> [--follow] [--after-seq N]
qwan-studio runs cancel <RUN> [--force]
qwan-studio runs promote <RUN> [--to BANK] [--allow-regression] [--dry-run]
qwan-studio runs resume <RUN>

Long jobs (compile, train, eval, ablate, scrape) record a run id and an
append-only event stream. `attach --follow` streams new events until the run
reaches a terminal state; Ctrl-C detaches and prints the next sequence number.
""",
    "search": """QWAN STUDIO MANUAL — SEARCH

qwan-studio search <QUERY> [--scope all|bank|dataset|runs|proofs|sessions]
                          [--limit N] [--page N] [--format human|json]

Searches workspace data (banks, dataset records, runs, proofs, sessions)
without opening a bank. For document-level hits inside one bank, use
`qwan-studio bank search`.
""",
    "stats": """QWAN STUDIO MANUAL — STATS

qwan-studio stats [--since 7d|30d|90d|all] [--by reason|gate|cluster|day]
                  [--bank BANK] [--no-text] [--format human|json|csv]

Summarises local query analytics from the workspace store: certified vs
abstained counts, abstention reasons, gate outcomes, daily trend, and
question clusters. `--no-text` omits free-text question samples.
""",
    "doctor": """QWAN STUDIO MANUAL — DOCTOR

qwan-studio doctor [--fix] [--paths] [--checks ID,ID] [--format human|json]

Runs workspace health checks (paths, store, config, bank, engine) and prints
ok/warn/fail per check. `--fix` applies safe idempotent repairs. `--paths`
prints the resolved workspace, config, state, store, log, socket, bank and
dataset paths. Exit 1 if any check fails.
""",
    "replay": """QWAN STUDIO MANUAL — REPLAY

qwan-studio replay <TRACE|ID|-> [--strict/--no-strict] [--bank BANK]

Replays a recorded query artifact (written by `ask --replay-out FILE`) or a
stored replay id against the bank, and compares each recorded field
(status, proof id, answer hash, reason, energy, spectral gap, node count).
Exit 0 on a full match, 4 on divergence. Use `-` to read the artifact from
stdin.
""",
    "init": """QWAN STUDIO MANUAL — INIT

qwan-studio init [DIR] [--name NAME] [--bank PATH] [--dataset PATH]
                 [--sample] [--no-bank] [--format human|json]

Creates the workspace layout under DIR (default '.'): .qwan/ store and config,
dataset/ and compiled/. `--sample` copies the bundled sample corpus and builds
a sample bank. An existing workspace is not overwritten.
""",
    "version": """QWAN STUDIO MANUAL — VERSION & SCHEMA

qwan-studio version [--format human|json]
qwan-studio schema [NAME|all] [--version 1]

`version` reports studio, engine, protocol, bank format and schema versions.
`schema` prints bundled JSON Schema documents; names include config, engine
(alias ask), error, qcert (alias proof) and run (aliases job, eval).
""",
    "completions": """QWAN STUDIO MANUAL — COMPLETIONS

qwan-studio completions <bash|zsh|fish|powershell>

Prints a shell completion script to stdout. Example (bash):

  eval \"$(qwan-studio completions bash)\"
""",
    "menu": """QWAN STUDIO MANUAL — MAIN MENU

Run `qwan-studio` with no arguments on a TTY to open the main menu
(the Textual UI). Use `qwan-studio studio --plain` to print the same menu
as plain ASCII text, or `qwan-studio studio --screen ask` to start on a page.

Main menu entries:
  Train      ✦  teach a subject with repeated training rounds
  Scrape     ⌁  collect pages from a URL into the dataset
  Ask        ❯  ask a question; get a certificate or an abstention
  Compile    ▦  build a .qbin bank from the dataset
  Bank       ▤  browse bank sections and digest
  Proofs     ◈  inspect a proof certificate and its evidence
  Verify     ✓  check a certificate without the engine
  Settings   ⚙  change theme, keys and workspace view
  Help       ?  read the shortcut manual
  Quit       ⏻  leave QWAN Studio

Use arrow keys to move, Enter to select, Esc to go back, Ctrl+Q to quit.
""",
    "exit-codes": """QWAN STUDIO MANUAL — EXIT CODES

 0  success (including abstention with --allow-abstain)
 1  internal error
 2  usage error or invalid request
 3  abstained (no certified answer, default for ask)
 4  invalid proof/certificate, failed verification or replay divergence
 5  eval gate failed
 6  not found (bank, proof, run)
 7  conflict (dirty workspace, refused promotion, active job)
 8  permission denied or read-only blocked
 9  budget/timeout exceeded

Machine-readable errors are one JSON envelope on stdout; human errors go to
stderr as `error:` and `hint:` lines.
""",
}

_INNER = 64
_RULE = "+" + "-" * _INNER + "+"

# 5x5 block letters (pure ASCII) for the banner and the main menu.
_LOGO_FONT: dict[str, list[str]] = {
    "Q": [" ### ", "#   #", "#   #", "#  ##", " ####"],
    "W": ["#   #", "#   #", "#   #", "# # #", " # # "],
    "A": [" ### ", "#   #", "#####", "#   #", "#   #"],
    "N": ["#   #", "##  #", "# # #", "#  ##", "#   #"],
    "S": [" ####", "#    ", " ### ", "    #", "#### "],
    "T": ["#####", "  #  ", "  #  ", "  #  ", "  #  "],
    "U": ["#   #", "#   #", "#   #", "#   #", " ### "],
    "D": ["#### ", "#   #", "#   #", "#   #", "#### "],
    "I": ["#####", "  #  ", "  #  ", "  #  ", "#####"],
    "O": [" ### ", "#   #", "#   #", "#   #", " ### "],
    " ": ["  ", "  ", "  ", "  ", "  "],
}


def _logo(text: str = "QWAN STUDIO") -> str:
    """Render uppercase ASCII block letters for a short word."""
    rows = [""] * 5
    for index, ch in enumerate(text.upper()):
        glyph = _LOGO_FONT.get(ch, _LOGO_FONT[" "])
        for r in range(5):
            rows[r] += glyph[r]
        if index != len(text) - 1:
            for r in range(5):
                rows[r] += " "
    return "\n".join(row.rstrip() for row in rows)


_BANNER = (
    _logo()
    + "\n\n"
    + "  compiled-reasoning workbench  ·  proof-first  ·  local\n"
    + "  " + "-" * 60
)


def _panel(title: str, rows: list[str], *, footer: str = "") -> str:
    """Draw a 66-column ASCII panel used by help, man, doctor and version."""
    out = ["+-" + f" {title} ".center(_INNER - 2, "-") + "-+"]
    for row in rows:
        for piece in str(row).split("\n"):
            for sub in (textwrap.wrap(piece, width=_INNER - 2) or [""]):
                out.append("| " + sub.ljust(_INNER - 2) + " |")
    if footer:
        for sub in (textwrap.wrap(footer, width=_INNER - 2) or [""]):
            out.append("| " + sub.ljust(_INNER - 2) + " |")
    out.append(_RULE)
    return "\n".join(out)

_MANUAL_SUMMARIES: dict[str, str] = {
    "overview": "What QWAN Studio is and the typical flow",
    "menu": "Main menu entries and keys",
    "ask": "Ask a question and get a proof or an abstention",
    "compile": "Compile a dataset into a .qbin bank",
    "proof": "Show, verify, export, diff and slice proofs",
    "verify": "Run the engine-free proof verifier",
    "bank": "Inspect, search and compare banks",
    "dataset": "Add, teach, dedup, validate and review records",
    "config": "Layered configuration",
    "runs": "Inspect and manage long jobs",
    "search": "Search workspace data",
    "stats": "Local query analytics",
    "doctor": "Workspace health checks",
    "replay": "Replay a recorded query and compare",
    "init": "Create a workspace",
    "version": "Version and JSON Schema documents",
    "completions": "Shell completion scripts",
    "studio": "Launch the terminal UI",
    "format": "Output formats",
    "limits": "Size and terminal limits",
    "exit-codes": "Exit codes 0 to 9",
}

_MANUAL_ALIASES: dict[str, str] = {
    "proofs": "proof",
    "verify": "verify",
    "banks": "bank",
    "datasets": "dataset",
    "configs": "config",
    "runs": "runs",
    "job": "runs",
    "jobs": "runs",
    "usage": "overview",
    "formats": "format",
    "errors": "exit-codes",
    "exits": "exit-codes",
    "cli": "overview",
    "help": "overview",
    "main": "menu",
    "main-menu": "menu",
    "start": "menu",
}


def _frame_man(topic: str, text: str) -> str:
    """Wrap a manual page in an ASCII frame with header and footer."""
    lines = text.rstrip("\n").splitlines()
    if lines and lines[0].upper().startswith("QWAN STUDIO MANUAL"):
        lines = lines[1:]
    while lines and not lines[0].strip():
        lines = lines[1:]
    out = [_RULE, "| " + topic.upper().ljust(_INNER - 2) + " |", _RULE, ""]
    out.extend(lines)
    out.append("")
    out.append(_RULE)
    footer = "topics: qwan-studio man --list  help: qwan-studio help --all"
    out.append("| " + footer.ljust(_INNER - 2) + " |")
    out.append(_RULE)
    return "\n".join(out)


def _manual_topics() -> list[str]:
    return sorted(MANUALS)

_COMPLETION_COMMANDS = (
    "init doctor config version schema compile ask replay proof bank dataset "
    "runs daemon stats search studio completions help man"
)


def register(parent: typer.Typer) -> None:
    parent.command("version")(version)
    parent.command("schema")(schema)
    parent.command("doctor")(doctor)
    parent.command("help")(help_cmd)
    parent.command("man")(man)
    parent.command("completions")(completions)
    parent.command("stats")(stats)
    parent.command("search")(search)


def version(ctx: typer.Context, format: str = typer.Option("human", "--format")) -> None:
    from ... import __version__
    info = {
        "schema_version": 1, "kind": "version", "status": "ok",
        "studio": __version__, "engine": None, "protocol": 1,
        "bank_format": "qbin-v1_1", "schemas": {"v1": 1, "v2": 2}, "build": None,
    }
    # Try to get engine version cheaply only when explicitly asked for json/human full.
    try:
        import asyncio
        c = build_ctx(ctx)
        async def _caps():
            return await c.engine.capabilities()
        caps = asyncio.run(_caps())
        info["engine"] = caps.get("engine_version")
    except Exception:
        pass
    if format == "json":
        emit(info, format="json")
    else:
        engine = info["engine"] or "unavailable"
        typer.echo(_BANNER)
        typer.echo("")
        typer.echo(_panel("VERSION", [
            f"qwan-studio {info['studio']} · engine {engine} · protocol 1",
            "bank format qbin-v1_1 · schema 1",
        ]))


def _schemas_dir() -> Path | None:
    candidates = [
        Path(__file__).resolve().parents[4] / "schemas" / "v1",
        Path.cwd() / "schemas" / "v1",
        Path(__file__).resolve().parents[2] / "schemas" / "v1",
    ]
    for c in candidates:
        if c.is_dir():
            return c
    return None


def schema(ctx: typer.Context, name: str = typer.Argument("all"),
           version: int = typer.Option(1, "--version")) -> None:
    if version != 1:
        err = ServiceError("INVALID_PARAMS", f"unsupported schema version {version}",
                           hint="only schema version 1 is available")
        emit_error(err)
        raise typer.Exit(exit_code(err))
    d = _schemas_dir()
    aliases = {"ask": "engine", "proof": "qcert", "job": "run", "eval": "run"}
    key = aliases.get(name, name)
    names = ["config", "engine", "error", "qcert", "run"]
    if key != "all" and key not in names:
        err = ServiceError("PROOF_NOT_FOUND", f"unknown schema {name!r}",
                           hint="use ask, proof, job, error, run, bank, config or all")
        emit_error(err)
        raise typer.Exit(exit_code(err))
    if d is None:
        err = ServiceError("INTERNAL", "schemas directory not found",
                           hint="run from the repository root")
        emit_error(err)
        raise typer.Exit(exit_code(err))
    if key == "all":
        out = {}
        for n in names:
            p = d / f"{n}.schema.json"
            if p.exists():
                out[n] = json.loads(p.read_text(encoding="utf-8"))
        typer.echo(json.dumps(out, indent=2))
    else:
        p = d / f"{key}.schema.json"
        if not p.exists():
            err = ServiceError("PROOF_NOT_FOUND", f"schema {name!r} is not bundled",
                               hint="try `qwan-studio schema all`")
            emit_error(err)
            raise typer.Exit(exit_code(err))
        typer.echo(p.read_text(encoding="utf-8").strip())


def doctor(ctx: typer.Context,
           fix: bool = typer.Option(False, "--fix", help="Apply safe, idempotent fixes"),
           paths: bool = typer.Option(False, "--paths", help="Print resolved paths and exit"),
           checks: str = typer.Option(None, "--checks", help="Comma-separated check ids"),
           format: str = typer.Option("human", "--format")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    svc = DoctorService(c)
    only = [x for x in (checks or "").split(",") if x.strip()] or None
    import asyncio
    try:
        res = asyncio.run(svc.run(fix=fix, only=only))
    except Exception as exc:  # noqa: BLE001
        err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))
    if paths:
        if format == "json":
            emit({"schema_version": 1, "kind": "doctor.paths", "status": "ok", **res["paths"]},
                 format="json")
        else:
            typer.echo(f"workspace  {res['paths']['workspace']}")
            for k in ("config", "state", "store", "log", "socket", "bank", "dataset"):
                typer.echo(f"{k:<10} {res['paths'][k]}")
        raise typer.Exit(0)
    if format == "json":
        payload = {"schema_version": 1, "kind": "doctor.result", "status": "ok",
                   "checks": res["checks"]}
        emit(payload, format="json")
    else:
        glyph = {"ok": "✓", "warn": "!", "fail": "✕"}
        rows = [f"{chk['id']:<10} {glyph.get(chk['status'], '?')} {chk['status']:<5} {chk['detail']}"
                for chk in res["checks"]]
        fixes = [f"fix {chk['id']}: {chk['fix']}" for chk in res["checks"]
                 if chk["status"] != "ok" and chk.get("fix")]
        counts = {"ok": 0, "warn": 0, "fail": 0}
        for chk in res["checks"]:
            counts[chk["status"]] = counts.get(chk["status"], 0) + 1
        summary = (f"{len(res['checks'])} checks · {counts['ok']} ok · "
                   f"{counts['warn']} warn · {counts['fail']} fail")
        typer.echo(_BANNER)
        typer.echo("")
        typer.echo(_panel("DOCTOR", rows + ([""] + fixes if fixes else []),
                          footer=summary))
    raise typer.Exit(1 if any(c_["status"] == "fail" for c_ in res["checks"]) else 0)


def help_cmd(ctx: typer.Context,
             topic: str = typer.Argument(None, help="Command or topic"),
             all_: bool = typer.Option(False, "--all", help="List every command"),
             format: str = typer.Option("human", "--format")) -> None:
    if all_:
        if format == "json":
            emit([{"id": cid, "summary": summ, "usage": usage}
                  for cid, summ, usage in COMMANDS], format="json")
        else:
            for cid, summ, usage in COMMANDS:
                typer.echo(f"{cid} — {summ} — {usage}")
        return
    if topic:
        resolved = _MANUAL_ALIASES.get(topic, topic)
        if resolved in MANUALS:
            if format == "json":
                emit({"topic": resolved, "text": MANUALS[resolved]}, format="json")
            else:
                typer.echo(MANUALS[resolved])
            return
        for cid, summ, usage in COMMANDS:
            if cid == topic:
                if format == "json":
                    emit({"id": cid, "summary": summ, "usage": usage}, format="json")
                else:
                    typer.echo(f"{cid} — {summ}\nusage: {usage}")
                return
        import difflib
        candidates = sorted(set(MANUALS) | {cid for cid, _, _ in COMMANDS})
        close = difflib.get_close_matches(topic, candidates, n=3, cutoff=0.5)
        hint = "run `qwan-studio help --all` or `qwan-studio man --list`"
        if close:
            hint = "did you mean: " + ", ".join(close) + " · " + hint
        err = ServiceError("METHOD_NOT_FOUND", f"unknown help topic {topic!r}", hint=hint)
        emit_error(err, verbose=(ctx.obj or {}).get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))

    typer.echo(_BANNER)
    typer.echo("")
    groups = (
        ("GET STARTED", ("init", "compile", "ask", "proof", "verify")),
        ("EXPLORE", ("bank", "dataset", "runs", "search", "stats", "doctor")),
        ("INTERFACE", ("studio", "help", "man", "config", "version", "completions")),
    )
    by_id = {cid: (summ, usage) for cid, summ, usage in COMMANDS}
    for title, ids in groups:
        if title != "GET STARTED":
            typer.echo("")
        typer.echo("| " + f" {title} ".center(_INNER - 2, "=") + " |")
        for cid in ids:
            if cid in by_id:
                _summ, usage = by_id[cid]
                shown = usage if len(usage) <= _INNER - 2 else usage[: _INNER - 3] + "…"
                typer.echo("| " + shown.ljust(_INNER - 2) + " |")
        typer.echo(_RULE)
    typer.echo("")
    typer.echo("  `qwan-studio help --all`   every command with summaries")
    typer.echo("  `qwan-studio man --list`   manual topics")
    typer.echo("  `qwan-studio man menu`     main menu entries and keys")


def man(ctx: typer.Context,
        topic: str = typer.Argument("overview"),
        list_: bool = typer.Option(False, "--list", "-l", help="List manual topics"),
        format: str = typer.Option("human", "--format")) -> None:
    g = ctx.obj or {}
    topics = _manual_topics()
    if list_:
        if format == "json":
            emit({"schema_version": 1, "kind": "man.topics", "status": "ok",
                  "topics": topics,
                  "summaries": {t: _MANUAL_SUMMARIES.get(t, "") for t in topics}},
                 format="json")
        else:
            rows = [f"{t:<13} {_MANUAL_SUMMARIES.get(t, '')}" for t in topics]
            typer.echo(_BANNER)
            typer.echo("")
            typer.echo(_panel("MANUAL TOPICS", rows,
                              footer="read one: qwan-studio man <TOPIC>"))
        return
    resolved = _MANUAL_ALIASES.get(topic, topic)
    if resolved not in MANUALS:
        import difflib
        close = difflib.get_close_matches(topic, topics, n=3, cutoff=0.5)
        hint = "topics: " + ", ".join(topics)
        if close:
            hint = "did you mean: " + ", ".join(close) + " · topics: " + ", ".join(topics)
        err = ServiceError("METHOD_NOT_FOUND", f"unknown manual topic {topic!r}", hint=hint)
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))
    if format == "json":
        emit({"topic": resolved, "text": MANUALS[resolved]}, format="json")
    else:
        typer.echo(_frame_man(resolved, MANUALS[resolved]))


def completions(ctx: typer.Context, shell: str = typer.Argument("bash")) -> None:
    shell = shell.lower()
    cmds = _COMPLETION_COMMANDS
    if shell == "bash":
        typer.echo(f"_qwan_studio_complete() {{\n  COMPREPLY=( $(compgen -W \"{cmds}\" -- \"${{COMP_WORDS[COMP_CWORD]}}\") )\n}}\n"
                   "complete -F _qwan_studio_complete qwan-studio")
    elif shell == "zsh":
        typer.echo(f"#compdef qwan-studio\n_qwan_studio() {{\n  _values 'command' {cmds}\n}}\ncompdef _qwan_studio qwan-studio")
    elif shell == "fish":
        for c in cmds.split():
            typer.echo(f"complete -c qwan-studio -n __fish_use_subcommand -a {c}")
    elif shell == "powershell":
        typer.echo("Register-ArgumentCompleter -Native -CommandName qwan-studio -ScriptBlock {\n"
                   "  param($wordToComplete, $commandAst, $cursorPosition)\n"
                   f"  '{cmds}'.Split() | Where-Object {{ $_ -like \"$wordToComplete*\" }} | "
                   "ForEach-Object { [System.Management.Automation.CompletionResult]::new($_, $_, 'ParameterValue', $_) }\n}")
    else:
        err = ServiceError("INVALID_PARAMS", f"unsupported shell {shell!r}",
                           hint="use bash, zsh, fish, or powershell")
        emit_error(err)
        raise typer.Exit(exit_code(err))


def stats(ctx: typer.Context,
          since: str = typer.Option("7d", "--since", help="7d|30d|90d|all"),
          by: str = typer.Option("reason", "--by", help="reason|gate|cluster|day"),
          bank: str = typer.Option(None, "--bank", "-b"),
          no_text: bool = typer.Option(False, "--no-text"),
          format: str = typer.Option("human", "--format", help="human|json|csv")) -> None:
    if by not in ("reason", "gate", "cluster", "day"):
        err = ServiceError("INVALID_PARAMS", f"unknown --by value {by!r}",
                           hint="use reason, gate, cluster, or day")
        emit_error(err, json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))
    g = ctx.obj or {}
    c = build_ctx(ctx)
    svc = StatsService(c.store)
    try:
        res = svc.run(StatsRequest(since=since, by=by, bank=bank, no_text=no_text))
    except Exception as exc:  # noqa: BLE001
        err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))
    if format == "json":
        emit(res, format="json")
    elif format == "csv":
        typer.echo("group,count,rate")
        key = {"reason": "reason", "gate": "gate", "cluster": "cluster"}.get(by, "day")
        rows = {"reason": res["by_reason"], "gate": res["by_gate"],
                "cluster": res["clusters"], "day": res["days"]}[by]
        for r in rows:
            g_key = r.get(key) or r.get("day") or "all"
            rate = r.get("rate", "")
            typer.echo(f"{g_key},{r.get('count', r.get('total', 0))},{rate}")
    else:
        t = res["totals"]

        def _bar_rows(items: list[dict], key: str) -> list[str]:
            peak = max((r.get("count", 0) for r in items), default=0) or 1
            rows = []
            for r in items:
                n = r.get("count", 0)
                bar = "█" * max(1 if n else 0, round(12 * n / peak))
                rows.append(f"{str(r.get(key)):<18} {n:>5}  {bar:<12} {r['rate'] * 100:>5.1f}%")
            return rows

        if t["total"] == 0:
            typer.echo(_panel("STATS", [f"0 asks in window ({since})"]))
        else:
            headline = (f"{t['total']} asks in window ({since}): "
                        f"{t['certified']} certified · {t['abstained']} abstained "
                        f"({t['abstention_rate'] * 100:.1f}%) · {t['error']} error")
            typer.echo(_panel("STATS", [headline]))
            typer.echo("")
            typer.echo(_panel("BY REASON", _bar_rows(res["by_reason"], "reason")))
            typer.echo("")
            typer.echo(_panel("BY GATE", _bar_rows(res["by_gate"], "gate")))
            if res["days"]:
                typer.echo("")
                day_rows = [f"{d['day']}  total {d['total']} · certified {d['certified']} · "
                            f"abstained {d['abstained']}" for d in res["days"]]
                typer.echo(_panel("DAILY", day_rows))
            if res["clusters"]:
                typer.echo("")
                cl_rows = [f"{str(cl['cluster']):<28} {cl['count']:>5}"
                           for cl in res["clusters"]]
                typer.echo(_panel("CLUSTERS", cl_rows))


def search(ctx: typer.Context,
           query: str = typer.Argument(help="Search query"),
           scope: str = typer.Option("all", "--scope",
                                     help="all|bank|dataset|runs|proofs|sessions"),
           limit: int = typer.Option(20, "--limit", "-n"),
           page: int = typer.Option(0, "--page"),
           format: str = typer.Option("human", "--format", help="human|json")) -> None:
    g = ctx.obj or {}
    c = build_ctx(ctx)
    svc = SearchService(c.store, workspace=c.workspace)
    try:
        res = svc.query(SearchRequest(query=query, scope=scope, limit=limit, page=page,
                                      workspace=c.workspace))
    except Exception as exc:  # noqa: BLE001
        err = exc if isinstance(exc, ServiceError) else ServiceError("INTERNAL", str(exc))
        emit_error(err, verbose=g.get("verbose"), json_mode=(format == "json"))
        raise typer.Exit(exit_code(err))
    if format == "json":
        emit(res, format="json")
    else:
        total_hits = sum(grp["total"] for grp in res["groups"])
        if total_hits == 0:
            typer.echo("0 matches")
        else:
            for grp in res["groups"]:
                if not grp["hits"]:
                    continue
                typer.echo(f"{grp['scope']} ({grp['total']})")
                for h in grp["hits"]:
                    snippet = f"  {h['snippet']}" if h.get("snippet") else ""
                    typer.echo(f"  {h['id']}  {h.get('title') or ''}{snippet}")
            typer.echo(f"showing {sum(grp['showing'] for grp in res['groups'])} of {total_hits}")

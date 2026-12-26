# A45 Report — QA / Merge Gate Framework + Initial Audit (Run 2)

Owner: A45 (QA / Merge Gate). No compile, build, run, test, check, lint, or git
command was executed in this pass; all evidence is inspection-only
(`read`/`ls`/`find`/`grep`). Only `docs/swarm/qa.md` and
`docs/swarm/A45-report.md` were written.

## What shipped

- `docs/swarm/qa.md`
  - Gate criteria G1–G6: owned paths, commit prefix compliance, report
    present, no fake stubs, no third-party AI, no build/test/check invocations,
    plus merge-hygiene checks (no committed caches/artifacts; shared-file
    boundaries).
  - Review matrix for all Run 2 agents **A01–A45** with columns Report, Owned
    files, Prefix, AI refs, and Verdict.
  - Read-only audit procedure, verdict definitions (APPROVE / REJECT /
    PENDING), integration risk register R1–R10, and current Run 2 QA summary
    (no placeholders; snapshot timestamp `2026-12-26T01:02Z`).
- `docs/swarm/A45-report.md` — this report.

## Gate status (current snapshot)

**Overall: HOLD / NOT READY — 0 APPROVE, 0 REJECT, 45 PENDING.**

Only these Run 2 artifacts were present at snapshot time:

- **A44 (Integration Captain):** Run 2 report present; owned Wave 0 files
  present (`docs/swarm/{claims,coordination,labels}.md`,
  `docs/swarm/A44-report.md`, root CHANGELOG/CONTRIBUTING/CODE_OF_CONDUCT/
  SECURITY/SUPPORT/ROADMAP, `.editorconfig`, `.github/` templates/workflows/
  labels). Reserved `pyproject.toml` and `cli/src/qwan_cli/{__init__,main}.py`
  are not created (blocked on stack gate C1 and C2/C3). AI scan clean
  (negative policy statements only).
- **A45:** `docs/swarm/qa.md` and `docs/swarm/A45-report.md` written in this
  pass.
- **A08 (Design Glyphs):** two modules observed landing during the audit:
  `cli/src/design/glyphs/capabilities.py` (242 lines) and
  `cli/src/design/glyphs/unicode_width.py` (459 lines). No `TODO`/`FIXME`/
  `NotImplemented`/placeholder markers and no forbidden references found; the
  `pass` statements in `capabilities.py` are narrow `except` fallbacks, not
  stubs. A08's Run 2 report and remaining files had not landed yet, and
  `cli/src/design/glyphs/` may still be changing.
- **A01 (CLI Spec):** `docs/spec/cli-*.md`, including the gating
  `docs/spec/cli-stack.md`, are **absent**. Only Run 1 specs exist in
  `docs/spec/`. This keeps conflict-queue item C1 open.
- **Waves 1–5 otherwise:** claimed paths under `cli/src/{design,shell,commands,
  studio,platform}`, `scripts/{install,uninstall}/`, `packaging/`, `examples/`,
  `docs/assets/`, and `site/` are absent or empty parent directories. `README.md`
  and `docs/{ARCHITECTURE,DEPENDENCY,STRUCTURE,ROADMAP}.md` currently hold Run 1
  content, not Run 2 CLI docs. No `pyproject.toml` exists.

## Issues found from files present

1. **Stack gate open (C1):** `docs/spec/cli-stack.md` and all Run 2
   `cli-*.md` specs are missing; every implementation wave is blocked or
   proceeding against provisional conventions.
2. **Pre-existing forbidden-reference trees still on disk:** full-tree grep
   found `third_party/onnxruntime/` (ONNX Runtime README/headers/notices) and
   `models/embed/all-MiniLM-L6-v2/vocab.txt` present in the working tree.
   These sit outside Run 2 claims and appear to be Run 1 leftovers; their
   tracked/untracked status cannot be confirmed without git. They must be
   resolved or explicitly documented by the integrator (not introduced by Run 2
   agents in this snapshot).
3. **Run 1 reports vs Run 2 report requirement:** `docs/swarm/A01-report.md`
   through `A20-report.md` (except A14, which is absent) are Run 1 reports
   sharing filenames with the Run 2 roster. They do not satisfy Run 2 G3; the
   matrix marks them “Run 1 only”.
4. **Missing packaging/entry wiring (C2/C3/C8):** no `pyproject.toml` and no
   `cli/src/qwan_cli/` package exist, while `.github/workflows/ci.yml` assumes
   `pip install -e ".[dev]"`, ruff, mypy, and pytest.
5. **Commit prefixes unverifiable in QA pass:** no git command is permitted
   here, so every prefix cell is `unverified (no git)`; integrator must check
   commit messages follow `A<NN>: <imperative summary>`.
6. **Local ignored artifacts present:** `cli/.qwan/`, `cli/.pytest_cache/`, and
   `cli/session.qstate.weights` remain on disk; must stay uncommitted per
   `coordination.md`.
7. **A08 landing race:** files arrived while the audit ran; snapshot may not
   capture all A08 files/report. No defect found in the two visible modules.

No fake-stub or third-party-AI violation was found in any completed Run 2
submission because none is complete yet. No fabricated findings are recorded.

## What the integrator must check next

1. Confirm A01 published `docs/spec/cli-stack.md` and all `cli-*.md` specs;
   reconcile C1/C2/C9 (module layout, dependency versions, entry point).
2. Wait for Wave 1–5 agents to land then re-run the full QA matrix; verify each
   landed agent has its own Run 2 `A<NN>-report.md`, files only in claimed
   paths, no stubs, and no forbidden AI references.
3. Create/wire reserved `pyproject.toml` and
   `cli/src/qwan_cli/{__init__,main}.py` (entry `qwan = qwan_cli.main:main`) and
   align CI/release YAML with A36 packaging.
4. Resolve `third_party/onnxruntime/` and `models/embed/all-MiniLM-L6-v2/`
   (confirm git tracking; remove or document as frozen pre-existing baseline)
   and sweep the final Run 2 tree for forbidden references and committed
   artifacts/caches.
5. Verify commit prefixes and path ownership via git history for every agent
   (the one criterion QA cannot inspect read-only here).
6. Keep release validation (build core, lint, type-check, pytest, CLI smoke,
   workflow YAML parse) as explicit human/CI gates; swarm did not execute them.

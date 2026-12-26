# QWAN Swarm — Run 2 QA / Merge Gate

Owner: A45 (QA / Merge Gate). Scope: Run 2 CLI product build-out
(`docs/swarm/claims.md` Run 2 table, A01–A45).

**Verification mode:** inspection only. Per `docs/swarm/coordination.md` rule 3,
no compile, build, run, test, check, or lint command may be executed by the
swarm, and no git command is used during the QA inspection pass. Evidence is
file presence, file contents, and read-only searches (`find`/`ls`/`grep`).
Commit-prefix compliance requires git history and is therefore recorded as
**unverified (no git)** in this pass; the integrator must confirm it.

**Snapshot:** `2026-12-26T01:02Z` (UTC). Agents were still landing files while
this audit was written; the matrix below is a point-in-time snapshot, not a
final verdict. Re-audit after all agents report complete.

## 1. Gate criteria

An agent's submission is **APPROVE-eligible** only when all criteria below
pass. Any failed criterion makes the submission **REJECT** or **PENDING**
(if the agent has not finished landing yet, see §5).

| ID | Criterion | Pass evidence (inspection) | Fail / reject trigger |
|----|-----------|----------------------------|-----------------------|
| G1 | **Owned paths only** | Every shipped file for the agent is under the paths claimed in `docs/swarm/claims.md` Run 2 (plus its implicit `docs/swarm/A<NN>-report.md`), or a cross-path change is recorded in the `coordination.md` Conflict Queue. No edits to another agent's claims or to frozen Run 1 paths (`include/qbin/`, `src/`, `studio/`, root C++ build files) without an explicit coordination note. | File outside claims, cross-boundary edit without ledger note, or Run 1 core touched without authorization. |
| G2 | **Commit prefix compliance** | Each commit authored for the agent uses `A<NN>: <imperative summary>` as required by `coordination.md` rule 4. Evidence requires git history, which the QA pass does not touch. | Missing/malformed prefix; agent commits attributed to another agent; uncommitted work with no clear owner (integrator to resolve). |
| G3 | **Report present** | Run 2 `docs/swarm/A<NN>-report.md` exists and describes shipped files, contracts exposed, and open items. A Run 1 report (A01–A20) does **not** satisfy the Run 2 report requirement for Run 2 work. | No report, or only a Run 1 historical report while Run 2 files exist. |
| G4 | **No fake stubs** | No `TODO`/`FIXME`/`NotImplementedError` placeholders, empty shells, hardcoded fake outputs, or deceptive “working” claims. Honest deferrals/known gaps in reports are acceptable if clearly labeled. | Placeholder bodies presented as complete, fabricated claims, or stub modules wired as if functional. |
| G5 | **No third-party AI** | No ONNX, MiniLM, Hugging Face, sentence-transformers, external inference services/SDKs/hosted model APIs, model downloads, or AI telemetry in code, deps, comments, URLs, or docs. Negative policy statements (“no external AI”) and historical removal notes are acceptable. | Any forbidden dependency, import, endpoint, URL, model asset, or affirmative reference introduced by the agent. |
| G6 | **No build/test/check invocations** | Agent report states inspection-only verification; no new build/test/lint artifacts or tool caches from the swarm pass in claimed paths; CI YAML is authored only, not executed by the swarm. QA does not run builds/tests/checks either. | Evidence the agent ran compile/build/test/check/lint (or claims results from doing so), or committed generated artifacts/caches. |

Additional merge hygiene checked with G1/G4:

- No committed `cli/.qwan/`, `cli/.pytest_cache/`, `cli/session.qstate.weights`,
  `__pycache__/`, `.pyc`, or generated binaries; these are ignored local state.
- Shared/root files match `claims.md`: `pyproject.toml`,
  `cli/src/qwan_cli/__init__.py`, and `cli/src/qwan_cli/main.py` are reserved to
  A44/integrator; `README.md` is A39 only; `docs/spec/` is A01 only;
  `docs/swarm/` ledgers belong to A44/A45; product docs under `docs/` are A42.

## 2. Review matrix — Run 2 agents A01–A45

Columns: **Report** = Run 2 report state; **Owned files** = Run 2 claimed path
state; **Prefix** = commit prefix; **AI refs** = forbidden-reference scan;
**Verdict** = current gate state.

Snapshot note: `cli/src/design/glyphs/capabilities.py` and `unicode_width.py`
(A08) landed at `01:02Z` while the audit was being written; the report and
other A08 files had not landed in this snapshot.

| Agent | Role (short) | Report | Owned files | Prefix | AI refs | Verdict |
|-------|--------------|--------|-------------|--------|---------|---------|
| A01 | CLI spec / stack gate | Run 1 only; Run 2 report absent | Run 2 `docs/spec/cli-*.md` absent (Run 1 specs only) | unverified (no git) | clean in existing specs (negative-only) | PENDING — stack gate not landed |
| A02 | Design tokens | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A03 | Design widgets | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A04 | Design layout | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A05 | Design motion | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A06 | Design input | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A07 | Design themes | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A08 | Design glyphs | Run 2 report absent (Run 1 only) | partial — `cli/src/design/glyphs/{capabilities,unicode_width}.py` landed | unverified (no git) | clean (no forbidden refs) | PENDING — report/rest of files landing |
| A09 | Shell palette | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A10 | Shell toasts | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A11 | Shell splash | Run 1 only; Run 2 report absent | absent (`cli/src/shell/splash/` empty) | unverified (no git) | none introduced | PENDING — not landed |
| A12 | Shell help | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A13 | Shell errors | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A14 | Shell complete | none (Run 1 report also absent) | absent | unverified (no git) | none introduced | PENDING — not landed |
| A15 | Command: init | Run 1 only; Run 2 report absent | absent (`cli/src/commands/init/` empty) | unverified (no git) | none introduced | PENDING — not landed |
| A16 | Command: compile | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A17 | Command: train (non-TUI) | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A18 | Command: train TUI | Run 1 only; Run 2 report absent | absent (`tui/` absent) | unverified (no git) | none introduced | PENDING — not landed |
| A19 | Command: chat | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A20 | Command: inspect tensors | Run 1 only; Run 2 report absent | absent | unverified (no git) | none introduced | PENDING — not landed |
| A21 | Command: inspect model | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A22 | Command: doctor | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A23 | Command: install | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A24 | Command: update | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A25 | Command: serve | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A26 | Command: bench | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A27 | Command: config | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A28 | Command: models | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A29 | Command: pack | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A30 | Command: studio | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A31 | Studio: graph | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A32 | Studio: explorer | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A33 | Studio: train | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A34 | Studio: settings | none | absent | unverified (no git) | none introduced | PENDING — not landed |
| A35 | Install scripts | none | absent (`scripts/install/` absent) | unverified (no git) | none introduced | PENDING — not landed |
| A36 | Packaging | none | absent (`packaging/` absent) | unverified (no git) | none introduced | PENDING — not landed |
| A37 | Platform layer | none | absent (`cli/src/platform/` absent) | unverified (no git) | none introduced | PENDING — not landed |
| A38 | Uninstall | none | absent (`scripts/uninstall/`, command absent) | unverified (no git) | none introduced | PENDING — not landed |
| A39 | README | none | README present but still Run 1 engine content; Run 2 CLI docs not landed | unverified (no git) | clean (negative-only) | PENDING — Run 2 README not landed |
| A40 | Examples | none | absent (`examples/` absent) | unverified (no git) | none introduced | PENDING — not landed |
| A41 | Docs assets | none | absent (`docs/assets/` absent) | unverified (no git) | none introduced | PENDING — not landed |
| A42 | Docs (product) | none | Run 1 docs present (ARCHITECTURE/DEPENDENCY/STRUCTURE/ROADMAP); no Run 2 product docs yet | unverified (no git) | clean (negative-only) | PENDING — Run 2 docs not landed |
| A43 | Site | none | absent (`site/` absent) | unverified (no git) | none introduced | PENDING — not landed |
| A44 | Integration captain | present — `A44-report.md` (Run 2) | present — claims/coordination/labels, root docs, `.github/`; reserved `pyproject.toml` and `qwan_cli` entry not created (blocked on C1/C2/C3) | unverified (no git) | clean (negative-only) | PENDING — Wave 0 plumbing landed; stack gate and reserved files open |
| A45 | QA / merge gate | present — `A45-report.md` + this file | present — `docs/swarm/qa.md`, `docs/swarm/A45-report.md` | unverified (no git) | clean (negative-only) | PENDING — QA framework + snapshot landed; nothing implementation-ready to approve |

### Snapshot tallies

- Run 2 reports present: **2** (A44, A45). Run 1 historical reports present:
  **19** (A01–A13, A15–A20; A14 absent). No report: **24** (A14, A21–A43).
- Run 2 owned implementation files present: **2** (A08 glyph modules only,
  still landing) plus A44 plumbing and A45 QA docs.
- APPROVE verdicts: **0**. REJECT verdicts: **0** (no completed submission to
  reject yet). PENDING: **45**.

## 3. Audit procedure (per agent and per merge wave)

All steps are read-only inspection; never run builds, tests, linters, or git.

1. **Read the report.** Confirm `docs/swarm/A<NN>-report.md` exists and starts
   with the Run 2 role (not Run 1). Extract shipped files, contracts, open
   items, and the agent's verification statement.
2. **Compare files to claims.** List claimed paths from `claims.md` Run 2 and
   confirm every shipped file is inside them (plus the implicit report path).
   Note any cross-path entry in `coordination.md`.
3. **Check shared boundaries.** Confirm A17/A18 train/tui split, A42 excludes
   `docs/spec/` and `docs/swarm/`, A41 owns `docs/assets/`, A44 owns reserved
   `pyproject.toml` and `qwan_cli/{__init__,main}.py`, and no Run 1 core edits.
4. **Scan for forbidden references.** Search claimed files for
   `onnx`, `minilm`, `hugging ?face`, `sentence[-_ ]?transformers`,
   `external inference`, hosted AI SDK/API names, and model-download URLs;
   exclude vendored/historical trees only when recording pre-existing baseline
   findings. Confirm any hit is a negative policy statement or removal note.
5. **Scan for fake stubs.** Search for `TODO`, `FIXME`, `NotImplemented`,
   placeholder/fake output markers, and empty modules; read suspicious hits in
   context. Confirm reports label open items honestly.
6. **Check hygiene.** Confirm no committed local caches/artifacts
   (`cli/.qwan/`, `cli/.pytest_cache/`, `cli/session.qstate.weights`,
   `__pycache__/`, `.pyc`, binaries, weights).
7. **Check verification restraint.** Confirm the report does not claim
   executed build/test/lint results and no Tool-generated artifacts from swarm
   execution appear.
8. **Record commit prefix (integrator only, requires git).** Verify each
   commit message matches `A<NN>: <imperative summary>` and touches only that
   agent's claims. QA matrix keeps `unverified (no git)` until then.
9. **Set verdict** in the matrix using §5, update tallies, and record any issue
   in `A45-report.md` or the next QA snapshot without fabricating absent data.

## 4. Integration risk register

| ID | Risk | Current evidence (snapshot) | Required integrator action |
|----|------|-----------------------------|----------------------------|
| R1 | **Stack gate still open (C1)** | `docs/spec/cli-stack.md` absent; no `docs/spec/cli-*.md` present | Wait for A01 to publish stack + command specs; reconcile provisional layout/deps before accepting implementation. |
| R2 | **Most Run 2 files not landed** | Only A08 glyph files, `cli/src` empty parent dirs, no scripts/packaging/examples/site/docs-assets; no Run 2 impl reports | Re-run gate after waves land; do not merge/approve partial trees as complete. |
| R3 | **Root packaging/entry missing (C2/C3)** | No `pyproject.toml`, no `cli/src/qwan_cli/{__init__,main}.py`, no command dispatch | Integrator creates/wires reserved files after stack spec; confirm console entry `qwan = qwan_cli.main:main`. |
| R4 | **Pre-existing forbidden-reference tree** | `third_party/onnxruntime/` and `models/embed/all-MiniLM-L6-v2/` remain on disk; `tools/dataset/scraped/` contains AI references | Confirm tracked/untracked status via git; remove or document as frozen pre-existing baseline (not Run 2); do not let Run 2 reference them. |
| R5 | **Report ambiguity** | `A01-report.md`–`A20-report.md` (except A14) are Run 1 reports but share Run 2 agent IDs; Run 2 work has separate reports with same filenames | A Run 2 agent overwriting its report must preserve/clarify Run 1 history per A44; QA must read content, not just existence. |
| R6 | **Commit prefixes unverified** | No git command allowed in QA pass; all matrix prefix cells unverified | Integrator runs `git log` review per agent/path and records results before final merge. |
| R7 | **CI references missing packaging** | `.github/workflows/ci.yml` runs `pip install -e ".[dev]"`, ruff, mypy, pytest; no `pyproject.toml` exists yet | Integrator must align workflow with A36/A44 `pyproject.toml` and note workflows are unexecuted (C8). |
| R8 | **Local ignored artifacts present** | `cli/.qwan/`, `cli/.pytest_cache/`, `cli/session.qstate.weights` exist on disk | Ensure `.gitignore` excludes and no commit includes them; do not delete as part of swarm work. |
| R9 | **Cross-boundary documentation overlap** | A39 README, A42 product docs, A44 root docs/ledgers, A01 specs, A45 QA share `docs/`/root | Enforce claims exclusions during merge; check for duplicated/conflicting ROADMAP/README content. |
| R10 | **No runtime verification yet** | Swarm is inspection-only; CI/tests/builds unexecuted | Human/CI must run build, lint, type, unit, and CLI smoke/release checks before release; document failures honestly. |

## 5. Verdict definitions

- **APPROVE** — Agent is finished landing; G1–G6 all pass by inspection
  (G2 recorded as verified by integrator git review or explicitly waived with
  reason); report matches actual files; no unresolved reject issues.
- **REJECT** — Evidence shows a gate violation: out-of-claims edits, missing
  report for landed files, fake stubs/placeholder delivery, forbidden
  third-party AI reference, build/test/check execution or artifacts, or
  malformed commit prefix. Requires the owning agent (or integrator for
  reserved plumbing) to fix and a fresh audit.
- **PENDING** — Agent has not finished landing (files/report absent or partial,
  dependency gate open). Not a rejection; cannot be merged as complete until
  re-audited. Structural blockers (e.g. missing stack spec) may be marked
  **BLOCKED** in commentary but are counted under PENDING in this snapshot.

Approval of individual agents does not imply release approval; final Run 2
merge gate also requires all 45 rows APPROVE and release validation per R10.

## 6. Run 2 QA summary (current snapshot)

- **Overall gate: HOLD / NOT READY.** No implementation submission is complete
  enough to approve in this snapshot. The stack gate (`docs/spec/cli-stack.md`,
  A01) is still open, and Waves 1–5 have barely begun landing (two A08 glyph
  modules observed mid-write).
- **What has landed:** A44 Wave 0 coordination (`claims.md`, `coordination.md`,
  `labels.md`), root repository plumbing (CHANGELOG, CONTRIBUTING,
  CODE_OF_CONDUCT, SECURITY, SUPPORT, ROADMAP, `.editorconfig`), `.github/`
  templates/workflows/labels, and `A44-report.md`; A45 QA framework and
  report; A08 `design/glyphs/` helper modules mid-landing.
- **Issues observed:** pre-existing `third_party/onnxruntime/` and
  `models/embed/all-MiniLM-L6-v2/` on disk (baseline risk R4); missing stack
  spec (R1); missing packaging/entry files (R3); Run 1/Run 2 report filename
  ambiguity (R5).
- **No violations attributable to a completed Run 2 agent submission** were
  found in files present at snapshot time; no fake stubs were found in the two
  landed A08 files (the `pass` occurrences are narrow `except` fallbacks, not
  stubs), and A44/A45 docs contain only negative “no external AI” statements.
- **Status:** agents still landing. Re-audit required after each wave merges;
  next snapshot should update every row, verify commit prefixes via integrator
  git review, and re-scan the full Run 2 tree for forbidden references, stubs,
  and artifacts.

# A44 Report — Integration Captain (Run 2 Repo Plumbing & Coordination)

Owner: A44 (Run 2 Integration Captain). No compile, build, run, test, check,
lint, or git command was executed in this pass; verification was by file
inspection only. `README.md`, `docs/spec/`, and other agents' paths were not
modified.

## What shipped

### Swarm coordination

- `docs/swarm/claims.md`
  - Preserved the full Run 1 historical table and shared conventions.
  - Added the Run 2 section claiming exclusive paths for all 45 agents
    A01–A45 exactly per the Run 2 roster (Foundation A01–A08; Shell A09–A14;
    Commands A15–A30; Studio A31–A34; Install/Packaging A35–A36; Platform A37;
    Uninstall A38; README A39; Examples A40; Docs assets A41; Product docs
    A42; Site A43; A44 plumbing; QA A45).
  - Recorded A17/A18 boundary (`tui/` exclusive to A18) and A44-reserved
    shared files (`pyproject.toml`, `cli/src/qwan_cli/__init__.py`,
    `cli/src/qwan_cli/main.py`).
- `docs/swarm/coordination.md`
  - Added Run 2 rules, the stack gate (`docs/spec/cli-stack.md` from A01
    published first), provisional shared conventions (Python source root
    `cli/src/`, entry package `qwan_cli`, console entry
    `qwan = qwan_cli.main:main`, TUI stack Textual + Rich, no external AI, no
    builds/tests), dependency order, wave plan Waves 0–6, and a 10-item
    conflict queue (C1–C10).
  - Preserved the Run 1 wave log and legacy-purge/build handoff notes.
- `docs/swarm/labels.md` — label taxonomy for areas, types, status, priority,
  size, swarm agent/wave labels, kept in sync with `.github/labels.yml`.

### Root plumbing

- `CHANGELOG.md` — Keep a Changelog format with `[Unreleased]` Run 2 entries
  and `[2.0.0]` Run 1 engine/rebuild entries, with explicit "swarm did not
  build/test" status notes.
- `CONTRIBUTING.md` — contribution rules, layout, environment, review
  checklist, no external AI, no committed artifacts, honest verification.
- `CODE_OF_CONDUCT.md` — Contributor Covenant v2.1 text with attribution and
  enforcement contact routed through `SECURITY.md`.
- `SECURITY.md` — supported versions, private GitHub vulnerability reporting,
  in-scope/out-of-scope, safe harbor, release hygiene.
- `SUPPORT.md` — docs index, issue/discussion channels, security and conduct
  routing, required report details.
- `ROADMAP.md` — updated product roadmap: design goals, Run 1 engine track,
  Run 2 CLI product track, milestones M1–M10, non-goals, 2.x release gates.
  `docs/ROADMAP.md` remains a pointer to root `ROADMAP.md`.
- `.editorconfig` — UTF-8/LF/final-newline defaults with Python, C++,
  TS/JS/JSON/YAML, Markdown, Makefile, shell, and TOML indentation rules.

### `.github/`

- `ISSUE_TEMPLATE/bug_report.yml` — issue form with area, version,
  environment, reproduction, expected/actual, install method, checklist.
- `ISSUE_TEMPLATE/feature_request.yml` — issue form with area, problem,
  proposal, alternatives, scope, local/self-contained checklist.
- `ISSUE_TEMPLATE/config.yml` — disables blank issues, links to support,
  private security policy, and contributing guide.
- `PULL_REQUEST_TEMPLATE.md` — summary, ownership, type, honest verification,
  path/no-external-AI/no-artifacts/security checklist.
- `workflows/ci.yml` — written YAML (not run) for `core-build`,
  `cli-lint` (ruff), `cli-type` (mypy), and `cli-test` (pytest, Python
  3.11/3.12).
- `workflows/release.yml` — written YAML (not run) for Python sdist/wheel
  build + twine check, C++ core bundle build, and tag-gated GitHub release
  publication with manual dry-run input.
- `labels.yml` — machine-readable label catalog matching
  `docs/swarm/labels.md` (area/type/status/priority/size + support labels).

## Open items / conflicts

- **C1 stack gate:** `docs/spec/cli-stack.md` is still pending from A01. All
  Run 2 implementation work is gated on it. The Python layout (`cli/src/`
  root, `qwan_cli` entry package, feature packages under `cli/src/`) and
  Textual + Rich stack in the ledger are provisional until A01 publishes; if
  the spec differs, update `claims.md`/`coordination.md` before agents code.
- **C2 `pyproject.toml`:** not created in this pass because packaging metadata
  (dependencies, versions, package discovery, entry point) depends on the
  stack gate. A44 reserves root `pyproject.toml`; A36 packaging should
  coordinate before generating metadata. Console entry remains
  `qwan = qwan_cli.main:main`.
- **C3 `qwan_cli` entry package:** `cli/src/qwan_cli/__init__.py` and `main.py`
  are unclaimed and reserved to the integrator. No agent currently owns
  command dispatch wiring; integrator should create them after stack/command
  specs land (or assign an explicit owner via coordination note).
- **C4 A17/A18 overlap:** resolved in claims; A18 exclusively owns
  `cli/src/commands/train/tui/`, A17 owns the rest of
  `cli/src/commands/train/`.
- **C5 README:** A39 owns `README.md`; A44 did not edit it. A39 should cover
  the `qwan` CLI, TUI stack, install paths, and honest status.
- **C6–C7 docs boundaries:** resolved in claims (root `ROADMAP.md` A44;
  `docs/ROADMAP.md` pointer retained; `docs/spec/` A01; `docs/swarm/` A44/A45;
  product docs A42; `docs/assets/` A41).
- **C8 CI/release validation deferred:** workflow YAML is authored but
  unexecuted. Jobs assume `pyproject.toml` with `[dev]` extras providing
  ruff/mypy/pytest and the C++ core targets from Run 1. Revisit once
  packaging/CLI sources land.
- **C9 dependency versions:** Textual/Rich versions and allowed dependency set
  must come from A01 `cli-stack.md`; no versions were pinned in repo plumbing.
- **Issue template contact URLs** in `.github/ISSUE_TEMPLATE/config.yml` use
  `https://github.com/qwan/qwan/...` as the assumed repository path; adjust to
  the canonical remote if different.
- **Labels:** `.github/labels.yml` is a catalog only; actual GitHub label
  provisioning/sync is a maintainer/CI action not run here.

## Integrator notes

1. Confirm A01 `docs/spec/cli-stack.md` landed and reconcile the provisional
   module layout (top-level feature packages under `cli/src/` vs under
   `cli/src/qwan_cli/`) plus dependency/version constraints. Update C1/C2/C9
   in `coordination.md`.
2. Create `pyproject.toml` and `cli/src/qwan_cli/{__init__,main}.py` once the
   stack/layout contract is final; wire console entry `qwan` and command
   dispatch to A15–A30 modules.
3. Verify agents stayed inside claims; especially check `cli/src/commands/train/`
   vs `tui/`, and ensure no Run 2 agent modified Run 1 core paths or
   `README.md` (A39 only).
4. After source landing, run a repository sweep (excluding ignored local
   dirs) for external AI/model references, committed binaries/weights/data,
   and leftover placeholders; only negative "no external AI" statements should
   remain.
5. Validate GitHub issue forms/workflows with a YAML parser and run the CI
   jobs in a real environment; update release assets path assumptions
   (`build/qwan-compile`, `build/qwan-run`, `include/qbin/`) if the C++ build
   output locations changed.
6. Ensure `docs/swarm/qa.md` (A45) reflects that all verification was
   inspection-only during swarm passes and lists end-to-end build/test/CLI
   smoke as release gates.

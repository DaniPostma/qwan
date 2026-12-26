# QWAN Swarm — Path Claims

Maintained by the Run 2 Integration Captain (A44). All paths below are
exclusive to the listed agent. Cross-path edits require a note in
`docs/swarm/coordination.md`.

## Run 1 (historical)

Run 1 delivered the self-based engine (`qbin` v2, compiler, runtime, training,
studio) and the baseline specifications. This section is kept for the record;
Run 1 paths are no longer active claims for Run 2 agents.

| Agent | Role | Owned paths | Wave | Status |
|-------|------|-------------|------|--------|
| A01 | Architect / Spec | `docs/spec/` | 1 | done — specs landed |
| A02 | Qbin Format Core | `include/qbin/`, `src/qbin/format/` | 2 | done |
| A03 | Qbin Writer + Reader | `src/qbin/io/` | 2 | done |
| A04 | Qbin Index Layer | `src/qbin/index/` | 2 | done |
| A05 | Qbin Tensor Store | `src/qbin/tensors/` | 2 | done |
| A06 | Qbin Graph Store | `src/qbin/graph/` | 2 | done |
| A07 | Tokenizer | `src/tokenizer/` | 2 | done |
| A08 | Compiler Frontend | `src/compiler/frontend/` | 3 | done |
| A09 | Compiler IR + Passes | `src/compiler/ir/` | 3 | done |
| A10 | Compiler Backend | `src/compiler/backend/` | 3 | done |
| A11 | Runtime Dense | `src/runtime/dense/` | 3 | done |
| A12 | Runtime Ops | `src/runtime/ops/` | 3 | done |
| A13 | Runtime Attention | `src/runtime/attention/` | 3 | done |
| A14 | Runtime Loader + Scheduler | `src/runtime/loader/` | 4 | done |
| A15 | Training | `src/train/` | 4 | done |
| A16 | Studio Design System + Shell | `studio/src/design/`, `studio/src/shell/`, `studio/index.html`, `studio/src/main.ts` | 4 | done |
| A17 | Studio Graph / Model View | `studio/src/views/graph/` | 4 | done |
| A18 | Studio Train + Inspect | `studio/src/views/train/`, `studio/src/views/inspect/` | 4 | done |
| A19 | Studio Compiler Bridge | `studio/src/compiler-bridge/` | 5 | done |
| A20 | Integration Captain | `docs/` (except `docs/spec/`, `docs/swarm/A01-report.md`), `README.md`, `ROADMAP.md`, `docs/swarm/coordination.md`, `docs/swarm/claims.md`, `docs/swarm/A20-report.md`, root build files, legacy v1 purge | 0/1/5 | done — legacy purge + docs/build rewrite landed |

### Run 1 shared conventions

- Agent reports: `docs/swarm/A<NN>-report.md` (written by that agent).
- C++ standard: C++17 + pthreads, no third-party AI or inference runtime
  dependencies.
- Qbin v2 specification authority: `docs/spec/qbin-v2.md`.
- Neural IR authority: `docs/spec/neural-ir.md`.
- Model spec language authority: `docs/spec/model-spec-language.md`.
- Tokenizer authority: `docs/spec/tokenizer.md`.
- Public headers live under `include/qbin/`; install layout places them in
  `$(PREFIX)/include/qbin/`.

## Run 2 — CLI Product Build-Out

Run 2 builds the `qwan` Python CLI product, its Textual/Rich TUI design system
and shell, all command modules, the CLI studio, install/packaging scripts,
documentation, examples, site, and QA docs. Paths are exclusive to the listed
agent for the duration of Run 2.

| Agent | Role | Owned paths | Wave | Status |
|-------|------|-------------|------|--------|
| A01 | CLI Spec (Foundation) | `docs/spec/cli-*.md` | 0 | claimed — stack gate |
| A02 | Design Tokens | `cli/src/design/tokens/` | 1 | claimed |
| A03 | Design Widgets | `cli/src/design/widgets/` | 1 | claimed |
| A04 | Design Layout | `cli/src/design/layout/` | 1 | claimed |
| A05 | Design Motion | `cli/src/design/motion/` | 1 | claimed |
| A06 | Design Input | `cli/src/design/input/` | 1 | claimed |
| A07 | Design Themes | `cli/src/design/themes/` | 1 | claimed |
| A08 | Design Glyphs | `cli/src/design/glyphs/` | 1 | claimed |
| A09 | Shell Palette | `cli/src/shell/palette/` | 2 | claimed |
| A10 | Shell Toasts | `cli/src/shell/toasts/` | 2 | claimed |
| A11 | Shell Splash | `cli/src/shell/splash/` | 2 | claimed |
| A12 | Shell Help | `cli/src/shell/help/` | 2 | claimed |
| A13 | Shell Errors | `cli/src/shell/errors/` | 2 | claimed |
| A14 | Shell Complete | `cli/src/shell/complete/` | 2 | claimed |
| A15 | Command: Init | `cli/src/commands/init/` | 3 | claimed |
| A16 | Command: Compile | `cli/src/commands/compile/` | 3 | claimed |
| A17 | Command: Train (non-TUI) | `cli/src/commands/train/` (excluding `tui/`) | 3 | claimed |
| A18 | Command: Train TUI | `cli/src/commands/train/tui/` | 3 | claimed |
| A19 | Command: Chat | `cli/src/commands/chat/` | 3 | claimed |
| A20 | Command: Inspect Tensors | `cli/src/commands/inspect/tensors/` | 3 | claimed |
| A21 | Command: Inspect Model | `cli/src/commands/inspect/model/` | 3 | claimed |
| A22 | Command: Doctor | `cli/src/commands/doctor/` | 3 | claimed |
| A23 | Command: Install | `cli/src/commands/install/` | 4 | claimed |
| A24 | Command: Update | `cli/src/commands/update/` | 4 | claimed |
| A25 | Command: Serve | `cli/src/commands/serve/` | 4 | claimed |
| A26 | Command: Bench | `cli/src/commands/bench/` | 4 | claimed |
| A27 | Command: Config | `cli/src/commands/config/` | 4 | claimed |
| A28 | Command: Models | `cli/src/commands/models/` | 4 | claimed |
| A29 | Command: Pack | `cli/src/commands/pack/` | 4 | claimed |
| A30 | Command: Studio | `cli/src/commands/studio/` | 4 | claimed |
| A31 | Studio: Graph | `cli/src/studio/graph/` | 5 | claimed |
| A32 | Studio: Explorer | `cli/src/studio/explorer/` | 5 | claimed |
| A33 | Studio: Train | `cli/src/studio/train/` | 5 | claimed |
| A34 | Studio: Settings | `cli/src/studio/settings/` | 5 | claimed |
| A35 | Install Scripts | `scripts/install/` | 5 | claimed |
| A36 | Packaging | `packaging/` | 5 | claimed |
| A37 | Platform Layer | `cli/src/platform/` | 1 | claimed |
| A38 | Uninstall | `scripts/uninstall/`, `cli/src/commands/uninstall/` | 5 | claimed |
| A39 | README | `README.md` | 5 | claimed |
| A40 | Examples | `examples/` | 5 | claimed |
| A41 | Docs Assets | `docs/assets/` | 5 | claimed |
| A42 | Docs (product) | `docs/` (excluding `docs/spec/`, `docs/swarm/`) | 5 | claimed |
| A43 | Site | `site/` | 5 | claimed |
| A44 | Integration Captain | `docs/swarm/claims.md`, `docs/swarm/coordination.md`, `docs/swarm/A44-report.md`, `docs/swarm/labels.md`, `CHANGELOG.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, `SECURITY.md`, `SUPPORT.md`, `ROADMAP.md`, `.github/`, `.editorconfig`; reserved shared: `pyproject.toml`, `cli/src/qwan_cli/__init__.py`, `cli/src/qwan_cli/main.py` | 0/6 | active |
| A45 | QA Docs | `docs/swarm/qa.md` | 6 | claimed |

### Run 2 shared conventions

- Agent reports: `docs/swarm/A<NN>-report.md` (written by that agent; included
  in that agent's implicit report path even where the table lists only module
  paths).
- Spec authority: `docs/spec/cli-*.md`, with `docs/spec/cli-stack.md` (A01)
  published first and binding on all Run 2 implementation agents.
- Python source root: `cli/src/`. Entry package: `qwan_cli`
  (`cli/src/qwan_cli/__init__.py`, `cli/src/qwan_cli/main.py`, console entry
  `qwan = qwan_cli.main:main` reserved to A44/integrator).
- Feature packages under `cli/src/` (`design`, `shell`, `commands`, `studio`,
  `platform`) follow the exact claimed paths above and are imported from the
  `cli/src` root; any import-layout adjustment must follow
  `docs/spec/cli-stack.md` and be recorded in `docs/swarm/coordination.md`.
- TUI stack: Textual for interactive screens/widgets, Rich for console output
  and non-TUI fallbacks; no other third-party UI framework without an A01
  stack-spec update.
- No external AI/model/inference services, SDKs, or hosted APIs anywhere; all
  behavior must be local and self-contained.
- No agent compiles, builds, runs, tests, checks, or lints during swarm passes;
  verification is by inspection and review (see `docs/swarm/coordination.md`).
- A17 owns `cli/src/commands/train/` excluding `cli/src/commands/train/tui/`;
  A18 owns `cli/src/commands/train/tui/` exclusively.
- Shared/root files not listed above are coordinated through A44 and recorded
  in the conflict queue in `docs/swarm/coordination.md`.

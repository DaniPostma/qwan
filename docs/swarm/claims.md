# QWAN Swarm — Path Claims

Maintained by A20 (Integration Captain). All paths below are exclusive to the
listed agent. Cross-path edits require a note in `docs/swarm/coordination.md`.

| Agent | Role | Owned paths | Wave | Status |
|-------|------|-------------|------|--------|
| A01 | Architect / Spec | `docs/spec/` | 1 | claimed; specs pending |
| A02 | Qbin Format Core | `include/qbin/`, `src/qbin/format/` | 2 | claimed |
| A03 | Qbin Writer + Reader | `src/qbin/io/` | 2 | claimed |
| A04 | Qbin Index Layer | `src/qbin/index/` | 2 | claimed |
| A05 | Qbin Tensor Store | `src/qbin/tensors/` | 2 | claimed |
| A06 | Qbin Graph Store | `src/qbin/graph/` | 2 | claimed |
| A07 | Tokenizer | `src/tokenizer/` | 2 | claimed |
| A08 | Compiler Frontend | `src/compiler/frontend/` | 3 | claimed |
| A09 | Compiler IR + Passes | `src/compiler/ir/` | 3 | claimed |
| A10 | Compiler Backend | `src/compiler/backend/` | 3 | claimed |
| A11 | Runtime Dense | `src/runtime/dense/` | 3 | claimed |
| A12 | Runtime Ops | `src/runtime/ops/` | 3 | claimed |
| A13 | Runtime Attention | `src/runtime/attention/` | 3 | claimed |
| A14 | Runtime Loader + Scheduler | `src/runtime/loader/` | 4 | claimed |
| A15 | Training | `src/train/` | 4 | claimed |
| A16 | Studio Design System + Shell | `studio/src/design/`, `studio/src/shell/`, `studio/index.html`, `studio/src/main.ts` | 4 | claimed |
| A17 | Studio Graph / Model View | `studio/src/views/graph/` | 4 | claimed |
| A18 | Studio Train + Inspect | `studio/src/views/train/`, `studio/src/views/inspect/` | 4 | claimed |
| A19 | Studio Compiler Bridge | `studio/src/compiler-bridge/` | 5 | claimed |
| A20 | Integration Captain | `docs/` (except `docs/spec/`, `docs/swarm/A01-report.md`), `README.md`, `ROADMAP.md`, `docs/swarm/coordination.md`, `docs/swarm/claims.md`, `docs/swarm/A20-report.md`, root build files, legacy v1 purge | 0/1/5 | active; legacy purge + docs/build rewrite landed |

## Shared conventions

- Agent reports: `docs/swarm/A<NN>-report.md` (written by that agent).
- C++ standard: C++17 + pthreads, no third-party AI or inference runtime
  dependencies.
- Qbin v2 specification authority: `docs/spec/qbin-v2.md`.
- Neural IR authority: `docs/spec/neural-ir.md`.
- Model spec language authority: `docs/spec/model-spec-language.md`.
- Tokenizer authority: `docs/spec/tokenizer.md`.
- Public headers live under `include/qbin/`; install layout places them in
  `$(PREFIX)/include/qbin/`.

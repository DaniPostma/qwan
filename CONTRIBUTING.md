# Contributing to QWAN

Thanks for helping improve QWAN. The project is rebuilt around a self-contained
architecture: one repository owns the `qbin` v2 format, compiler, runtime,
training, tokenizer, studio, and the `qwan` CLI. All model behavior must be
self-based and in-repo.

## Ground rules

1. **No external AI/model services.** Do not add dependencies, APIs, URLs, or
   generated behavior that call hosted models or external AI/inference
   runtimes. Negative statements documenting this rule are fine.
2. **Respect path ownership during swarm work.** Active claims are recorded in
   `docs/swarm/claims.md`; cross-cutting changes and conflicts go in
   `docs/swarm/coordination.md`.
3. **No build artifacts in patches.** Do not commit `build/`, `compiled/`,
   `*.qbin`, Python caches, model weights, datasets, or local `.qwan` state.
4. **Honest status.** Do not claim tests, benchmarks, throughput, or accuracy
   that were not actually run and recorded.
5. **Small, focused changes.** Keep commits scoped with the
   `A<NN>: <imperative summary>` prefix when working in swarm waves; otherwise
   use a clear imperative summary.

## Repository layout

```text
include/qbin/, src/        C++17 core: qbin v2, tokenizer, compiler, runtime, train
studio/                    static TypeScript/HTML studio
cli/src/                   Python CLI (`qwan_cli`, design, shell, commands, studio, platform)
docs/spec/                 authoritative specifications (engine and CLI)
docs/                      product docs, assets, swarm ledgers
scripts/install|uninstall/ POSIX installer and uninstaller scripts
packaging/                 distribution packaging metadata and assets
examples/                  runnable examples
site/                      project website sources
.github/                   issue templates, PR template, labels, CI/release workflows
```

## Development environment

- **Core:** C++17 compiler and pthreads only. See `Makefile` and
  `CMakeLists.txt` for targets (`make`, `make compiler`, `make test`,
  `make install-sys`).
- **CLI:** Python 3.11+; the TUI stack is Textual + Rich. See
  `docs/spec/cli-stack.md` (published by A01) for the authoritative dependency
  and module-layout contract.
- **Studio:** static TypeScript/HTML with no checked-in build dependency.

## Before opening a pull request

Humans and CI should run the relevant checks. Swarm agents must not run
builds, tests, checks, or linters during swarm passes; they review by
inspection and leave verification to integration/CI.

For human contributors, once the corresponding sources/tests are present:

```sh
# Core
make -j
make test

# CLI (after packaging metadata lands)
python -m pip install -e ".[dev]"
ruff check cli/src
mypy cli/src
pytest
```

No command above is claimed to have been run by the swarm. CI workflow
definitions live in `.github/workflows/`.

## Pull requests

- Fill out `.github/PULL_REQUEST_TEMPLATE.md`.
- Describe what changed, which paths/agents are involved, and how it was
  verified (inspection only, or actual commands with results).
- Link the tracking issue or swarm report.
- Confirm there are no external AI/model dependencies and no committed
  binaries, weights, datasets, or caches.
- Update `CHANGELOG.md` under `[Unreleased]` for user-visible changes.

## Reporting bugs and security issues

- Use the issue templates in `.github/ISSUE_TEMPLATE/`.
- Report vulnerabilities privately as described in `SECURITY.md`; do not open a
  public issue for security problems.
- Community expectations are in `CODE_OF_CONDUCT.md`; support channels are
  listed in `SUPPORT.md`.

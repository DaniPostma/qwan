# QWAN Documentation

QWAN is a self-contained, self-based neural retrieval and inference engine:
one portable **qbin v2** bank plus a local C++17 runtime, a declarative model
compiler, a byte-level tokenizer and trainer, a static HTML/TypeScript studio,
and a Python command-line workbench (`qwan`).

Everything needed to tokenize, compile, execute, and train a model lives in
this repository. There is **no external AI service, hosted inference API,
downloaded third-party model, or third-party inference runtime** in the design
or the default workflow. The CLI/TUI is built with Python 3.11+, Textual
(interactive) and Rich (console output and plain fallbacks).

> **Status honesty.** Run 1 landed the engine sources and normative specs but
> was not compiled, built, run, or tested by the swarm. Run 2 is landing the
> Python CLI/TUI, install/packaging assets, docs, examples, and site. Unless a
> page reports measured output, treat command examples as the documented
> contract, and check the release status in `ROADMAP.md` and
> `docs/swarm/coordination.md` before relying on a feature in production.

## Start here

| If you want to… | Read |
| --- | --- |
| Understand what QWAN is and run a first project | [Getting started](getting-started.md) |
| Install the CLI and/or the native C++ core | [Installation](installation.md) |
| Look up every command and flag | [CLI reference](cli-reference.md) |
| Create and organise a project | [Projects guide](guides/projects.md) |
| Turn a `.qms` model spec into a `.qbin` | [Compiling guide](guides/compiling.md) |
| Train parameters locally | [Training guide](guides/training.md) |
| Chat with a compiled model | [Chat guide](guides/chat.md) |
| Run the local HTTP server | [Serving guide](guides/serving.md) |
| Measure performance without hype | [Benchmarking guide](guides/benchmarking.md) |
| Package and distribute a model safely | [Publishing guide](guides/publishing.md) |
| Inspect tensors, graph, index, and metadata | [Inspecting guide](guides/inspecting.md) |
| Configure the CLI and project defaults | [Configuration guide](guides/config.md) |
| Extend QWAN with local plugins | [Plugins guide](guides/plugins.md) |
| Fix a problem | [Troubleshooting guide](guides/troubleshooting.md) |

## Reference

| Topic | Document |
| --- | --- |
| Command-line interface (`qwan`, `qwan-compile`, `qwan-run`) | [CLI reference](cli-reference.md) |
| HTTP API and C++/Python adapter interfaces | [API reference](api-reference.md) |
| Product architecture and module map | [Architecture overview](architecture/overview.md) |
| Existing engine architecture notes | [ARCHITECTURE.md](ARCHITECTURE.md) |
| qbin v2 binary format at a glance | [qbin v2 overview](qbin-v2-overview.md) |
| Normative engine specs | [`docs/spec/`](spec/architecture.md) |
| Build/install layout and repository tree | [DEPENDENCY.md](DEPENDENCY.md), [STRUCTURE.md](STRUCTURE.md) |
| Release roadmap and gates | [`ROADMAP.md`](ROADMAP.md), root `../ROADMAP.md` |
| Frequently asked questions | [FAQ](faq.md) |
| How QWAN compares with other tools | [Comparisons](comparisons.md) |
| Migrating from v1 and changing CLI workflows | [Migration guide](migration-guide.md) |

## Normative specifications

The authoritative design documents live under [`docs/spec/`](spec/architecture.md):

- [`spec/qbin-v2.md`](spec/qbin-v2.md) — every byte of the `.qbin` v2
  container: header, footer, directory, checksums, sections, validation.
- [`spec/neural-ir.md`](spec/neural-ir.md) — tensor dtypes, graph ops 1–23,
  attributes, folding/fusion, reference execution, and backward rules.
- [`spec/model-spec-language.md`](spec/model-spec-language.md) — the `.qms`
  declarative model language, diagnostics, and limits.
- [`spec/tokenizer.md`](spec/tokenizer.md) — byte-level BPE + unigram
  tokenizer, normalization, training, and sections 16–19.
- [`spec/architecture.md`](spec/architecture.md) — one-page map across specs.
- [`spec/migration-v1-to-v2.md`](spec/migration-v1-to-v2.md) — legacy v1/v1.1
  layout, removed dependencies, and conversion procedures.

If a product guide and a normative spec disagree, the spec wins. When a
product guide describes CLI behavior that is still landing, the command
specifications under `docs/spec/cli-*.md` (published by the Run 2 spec owner)
are the contract; see `docs/swarm/coordination.md` for current status.

## Community and project files

- [`../README.md`](../README.md) — project overview and quick build.
- [`../CONTRIBUTING.md`](../CONTRIBUTING.md) — contribution workflow and rules.
- [`../SECURITY.md`](../SECURITY.md) — vulnerability reporting.
- [`../SUPPORT.md`](../SUPPORT.md) — support channels.
- [`../CODE_OF_CONDUCT.md`](../CODE_OF_CONDUCT.md) — community standards.
- [`../CHANGELOG.md`](../CHANGELOG.md) — release history and swarm status notes.
- [`../ROADMAP.md`](../ROADMAP.md) — milestones and release gates.

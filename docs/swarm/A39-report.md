# A39 Report — README.md Chief (Run 2)

Owner: A39. Only `README.md` and this report were modified. No compile, build,
run, test, check, lint, or git command was executed; verification was by
inspection of existing repository files.

## What shipped

Rewrote `README.md` as a product-focused front door for QWAN while keeping its
status claims conservative:

- Hero section with tagline, value proposition, static status/version/stack
  badges, and a preview-status callout.
- Honest status table separating in-tree engine/source state, Run 2 preview
  surfaces, packaging, and unexecuted CI/release verification.
- 30-second quickstart split into human-run native-core commands and preview
  CLI workflow, with a note to confirm CLI flags against `cli-*.md` / `--help`.
- Install section covering `curl | sh`, Homebrew, Docker, Nix, pip/wheel, and
  source builds; unpublished channels are explicitly marked as targets with no
  claimed public URL or package.
- Command tour with 25 command/view entries from the Run 2 command plan,
  explicitly labelled as preview and pointing to CLI specs for exact syntax.
- TUI feature grid and three clearly labelled illustrative ASCII layout
  previews (not captured output).
- Architecture diagram, qbin v2 highlights, developer workflow (human/CI only;
  swarm no-build rule stated), repository map, docs links, contributing/
  security/license links, and FAQ.
- Cross-links to `examples/`, `site/`, `docs/`, `docs/spec/`, `ROADMAP.md`,
  `CHANGELOG.md`, `SUPPORT.md`, `CONTRIBUTING.md`, `CODE_OF_CONDUCT.md`, and
  `SECURITY.md`.

## Sources inspected

- Existing `README.md`, `ROADMAP.md`, `CHANGELOG.md`, `VERSION`,
  `CONTRIBUTING.md`, `SECURITY.md`, `SUPPORT.md`, `Makefile`,
  `docs/ARCHITECTURE.md`, `docs/DEPENDENCY.md`, `docs/STRUCTURE.md`,
  `docs/ROADMAP.md`.
- Engine specs under `docs/spec/`: `architecture.md`, `qbin-v2.md`,
  `model-spec-language.md`, `tokenizer.md`, and `migration-v1-to-v2.md`.
- Coordination context: `docs/swarm/claims.md`,
  `docs/swarm/coordination.md`, `docs/swarm/A44-report.md`.
- Workflow YAML under `.github/workflows/` and current CLI/source layout.

## Gaps and handoff notes

- `docs/spec/cli-*.md`, root `pyproject.toml`, `examples/`, `site/`,
  `scripts/`, `packaging/`, and product docs under `docs/` were not present at
  inspection time. The README links to their intended landing locations and
  marks the CLI/install surfaces as preview/planned.
- No `LICENSE` file exists in the snapshot. The README states that licensing
  terms are undeclared rather than linking to a missing file; maintainers
  should add a license and update the license line/link.
- No public install URL, Homebrew formula, container image, Nix flake, or
  PyPI package exists yet, so the README intentionally does not provide a fake
  `curl` URL or runnable remote install commands.
- Exact CLI flags/subcommand spelling must be reconciled against
  `docs/spec/cli-*.md` once published. The README explicitly defers to those
  specs and `--help`.
- No external AI/inference dependencies or claims were added; only explicit
  negative statements about absent external AI/inference dependencies appear.

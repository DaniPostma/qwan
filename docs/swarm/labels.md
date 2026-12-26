# QWAN Label Taxonomy

Owner: A44 (Run 2 Integration Captain). The machine-readable copy used for
GitHub label provisioning lives at `.github/labels.yml`. Keep both in sync.

## Area labels

| Label | Color | Description |
|-------|-------|-------------|
| `area/core` | `1f6feb` | C++17 engine: qbin v2, compiler, runtime, tokenizer, training |
| `area/studio` | `8250df` | Static TypeScript/HTML studio and CLI studio views |
| `area/design` | `d876e3` | CLI design system: tokens, widgets, layout, motion, input, themes, glyphs |
| `area/shell` | `bfd4f2` | CLI shell: palette, toasts, splash, help, errors, completion |
| `area/commands` | `0e8a16` | `qwan` command modules under `cli/src/commands/` |
| `area/platform` | `5319e7` | Platform abstraction, config/state paths, OS integration |
| `area/install` | `fbca04` | Install/uninstall scripts and packaging |
| `area/docs` | `0075ca` | README, docs, docs assets, swarm ledgers, QA docs |
| `area/site` | `c5def5` | Project website under `site/` |
| `area/examples` | `d4c5f9` | Examples under `examples/` |
| `area/ci` | `ededed` | GitHub workflows, templates, labels, repository plumbing |

## Type labels

| Label | Color | Description |
|-------|-------|-------------|
| `type/bug` | `d73a4a` | Something is broken or incorrect |
| `type/feature` | `a2eeef` | New capability or enhancement |
| `type/docs` | `0075ca` | Documentation-only change |
| `type/chore` | `cfd3d7` | Maintenance, plumbing, or tooling |
| `type/security` | `b60205` | Security issue or hardening (do not file public exploit details) |
| `type/spec` | `1d76db` | Specification change under `docs/spec/` |
| `type/qa` | `f9d0c4` | QA checklist, verification, or test planning |
| `question` | `d876e3` | Usage question or support request |
| `good first issue` | `7057ff` | Good entry point for new contributors |
| `help wanted` | `008672` | Maintainers welcome community help |

## Status labels

| Label | Color | Description |
|-------|-------|-------------|
| `status/claimed` | `0e8a16` | Path or task claimed by a swarm agent |
| `status/blocked` | `b60205` | Waiting on a dependency or stack gate |
| `status/needs-review` | `fbca04` | Ready for integrator or maintainer review |
| `status/ready` | `006b75` | Verified and ready to merge or release |
| `status/wontfix` | `ffffff` | Out of scope or intentionally not planned |

## Priority labels

| Label | Color | Description |
|-------|-------|-------------|
| `priority/p0` | `b60205` | Release blocker or security-critical |
| `priority/p1` | `d93f0b` | High priority for the current milestone |
| `priority/p2` | `fbca04` | Normal priority |
| `priority/p3` | `cfd3d7` | Nice to have |

## Size labels

| Label | Color | Description |
|-------|-------|-------------|
| `size/s` | `c2e0c6` | Small change (roughly 1 module or < 150 lines) |
| `size/m` | `bfdadc` | Medium change (a small package or 150–600 lines) |
| `size/l` | `fef2c0` | Large change (multiple modules or > 600 lines) |
| `size/xl` | `f9d0c4` | Extra large change (cross-cutting or new subsystem) |

## Swarm agent labels

Agents use `agent/aNN` (for example, `agent/a01` … `agent/a45`) to route
review; these are generated per active swarm roster rather than hardcoded in
`.github/labels.yml`. Run 2 wave labels use `wave/0` through `wave/6`.

## Usage rules

- Every issue/PR should carry one `area/*` and one `type/*` label; PRs during
  swarm waves also carry the relevant `agent/*` and `wave/*` labels.
- Do not use `type/security` for exploit details; follow `SECURITY.md`.
- Keep `.github/labels.yml` as the source of truth for automatic label sync;
  update this document in the same change.

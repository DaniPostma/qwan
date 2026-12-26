# A36 (Packaging) Report

Packaging for the `qwan` Python/Textual CLI product. All writes are confined
to `packaging/` and this report. No compile, build, run, test, check, lint, or
git commands were performed; verification was inspection-only.

## Shipped files

| File | Purpose |
|---|---|
| `packaging/Formula/qwan.rb` | Homebrew formula: git tag `v2.0.0`, Python 3.12 virtualenv, Textual/Rich resource closure with PyPI SHA-256s, completions (bash/zsh/fish) and man page install, version/help test hook |
| `packaging/aur/PKGBUILD` | AUR `qwan` package: tag tarball source, wheel build/install, runtime deps `python-textual`/`python-rich`, installs man page and completions, docs |
| `packaging/aur/.SRCINFO` | Matching AUR metadata for `qwan` 2.0.0-1 (`any`) |
| `packaging/Dockerfile` | Multi-stage Docker build: `python:3.12-slim-bookworm` builder produces wheel + dependency wheelhouse; runtime stage installs offline as non-root `qwan` user, copies man/completions, entrypoint `qwan` |
| `packaging/nix/flake.nix` | Flake outputs for packages/apps/devShell across Linux/macOS (x86_64/aarch64); expects flake source at repo root and delegates to `packaging/nix/package.nix` |
| `packaging/nix/package.nix` | `buildPythonApplication` derivation with pyproject build, Textual/Rich deps, `pythonImportsCheck = [ "qwan_cli" ]`, `installShellFiles` man + completions |
| `packaging/debian/control` | Debian source/binary `qwan` metadata: debhelper 13, pybuild pyproject plugin, Python Textual/Rich Depends, `Architecture: all` |
| `packaging/debian/rules` | `dh` + pybuild rules; installs man page and bash/zsh/fish completions into `debian/tmp`; skips upstream pytest suite (run in CI) |
| `packaging/debian/qwan.install` | Maps `usr/bin/qwan`, `qwan_cli`, dist-info, man page, and completion assets into the `.deb` |
| `packaging/debian/changelog` | `qwan (2.0.0-1) unstable` entry dated 2026-12-26 |
| `packaging/debian/copyright` | DEP-5 copyright with MIT license text |
| `packaging/debian/source/format` | `3.0 (quilt)` |
| `packaging/rpm/qwan.spec` | `noarch` RPM spec using `pyproject-rpm-macros`, tag source, Textual/Rich Requires, man + completions install, changelog |
| `packaging/completions/qwan.bash` | Bash completion covering top-level commands, inspect/config/models subcommands, common flags |
| `packaging/completions/qwan.zsh` | Zsh `_qwan` completion with command/subcommand/option handling |
| `packaging/completions/qwan.fish` | Fish completion with commands, subcommands, and options |
| `packaging/man/qwan.1` | `qwan` 2.0.0 manual page (commands, global options, files, exit status, examples) |
| `packaging/README.md` | Per-format build/release procedures, artifact names, checksum requirements, shared asset install paths, and release gate checklist |

## Contracts inherited / assumed

- Version `2.0.0` from root `VERSION`; release tag `v2.0.0`.
- Python 3.11+; source root `cli/src/`; package `qwan_cli`; entry point
  `qwan = qwan_cli.main:main`.
- Runtime stack Textual + Rich, no hosted model/AI or external inference
  dependencies.
- Canonical repository URL taken from local git remote:
  `https://github.com/DaniPostma/qwan`.
- License metadata set to MIT because no root `LICENSE` was present.

## Open items / notes for integrator

- Root `pyproject.toml` and `docs/spec/cli-stack.md` had not landed at
  packaging time. Formula resources were resolved from PyPI for current
  Textual 8.2.8 / Rich 15.0.0 plus transitive deps; README directs
  maintainers to rerun `brew update-python-resources` once package metadata
  and the PEP 517 build backend are final.
- No root `LICENSE` exists; add a matching MIT LICENSE (or reconcile all
  packaging license fields) before release.
- `packaging/aur/PKGBUILD` and `.SRCINFO` use `sha256sums=('SKIP')` because
  the `v2.0.0` tag archive does not yet exist. README documents the release
  step to fill the real SHA-256 and regenerate `.SRCINFO`.
- The Nix flake expects to be copied to the repository root so `src = self`
  contains the full source tree; README documents this staging step.
- Debian `rules` skips the upstream test suite because the `[dev]`/pytest
  environment is not guaranteed in Debian build-deps; run tests in CI.
- Nothing was built or tested; all platform recipes remain to be validated
  in release CI/target environments.

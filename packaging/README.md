# QWAN packaging

This directory contains distribution packaging for the `qwan` Python CLI
product. Nothing here was built, tested, or executed during the swarm pass;
these are complete source definitions to be built by maintainers and release
CI once the Python package metadata lands.

## Product contract assumed by these files

| Item | Value |
|------|-------|
| Package / command name | `qwan` |
| Version | `2.0.0` (from root `VERSION`) |
| Release tag | `v2.0.0` |
| Python floor | 3.11+ |
| Entry point | `qwan = qwan_cli.main:main` |
| Python source root | `cli/src/` (`qwan_cli` package) |
| Runtime stack | Textual (interactive TUI) + Rich (console output) |
| Direct dependencies | `textual`, `rich` |
| Repository | `https://github.com/DaniPostma/qwan` |
| License metadata | MIT (keep in sync with the root `LICENSE` once added) |
| Shared assets | `packaging/completions/qwan.{bash,zsh,fish}`, `packaging/man/qwan.1` |

The authoritative package metadata must come from root `pyproject.toml` and
`docs/spec/cli-stack.md` when those land. If the stack spec chooses different
version constraints or license identifiers, update the version strings and
dependency names in all files below together. The formula resource pins were
resolved from PyPI for Textual 8.2.8 and Rich 15.0.0 with their transitive
dependencies; `rich` and `textual` ranges are intentionally not duplicated in
the system packages because the distro/Homebrew/nixpkgs package sets provide
them.

## Release artifacts and checksums

The canonical Python release is produced from the repository root with:

```sh
python -m build                      # writes dist/
twine check dist/*
sha256sum dist/* > dist/SHA256SUMS
```

Expected artifacts for version `2.0.0`:

| Artifact | Purpose |
|----------|---------|
| `dist/qwan-2.0.0.tar.gz` | Python source distribution (sdist) |
| `dist/qwan-2.0.0-py3-none-any.whl` | Pure-Python wheel with console entry point `qwan` |
| `dist/SHA256SUMS` | SHA-256 checksums for all Python release files |
| `qwan-2.0.0.tar.gz` (GitHub tag archive) | Source archive used by AUR, RPM, and release tarball consumers |
| `qwan-core-v2.0.0-linux-x86_64.tar.gz` | Existing release workflow core bundle (`qwan-compile`, `qwan-run`, headers) |

Every distribution that consumes a downloadable artifact records its SHA-256
in the package recipe (or in a release manifest). Verify with
`sha256sum -c SHA256SUMS` before publishing. The GitHub tag archive checksum
should be added to the release notes and copied into `PKGBUILD` and the RPM
source manifest as part of the release checklist; the AUR recipe uses `SKIP`
only because the tag archive does not exist at packaging-authoring time.

## Homebrew

File: `packaging/Formula/qwan.rb`

- Build/install: Homebrew checks out the `v2.0.0` git tag, creates an isolated
  Python 3.12 virtualenv, installs the pinned runtime resources, and runs the
  package install. `bash_completion.install`, `zsh_completion.install`, and
  `fish_completion.install` install the completion scripts as `qwan`,
  `_qwan`, and `qwan.fish`; `man1.install` installs `qwan.1`.
- Release procedure:
  1. Cut tag `v2.0.0` and confirm the repository archive is accessible.
  2. From a Homebrew checkout run `brew update-python-resources packaging/Formula/qwan.rb`
     after `pyproject.toml` lands (the checked-in resources are the expected
     Textual/Rich dependency closure, including any PEP 517 build backend).
  3. Run `brew audit --new --formula packaging/Formula/qwan.rb` and
     `brew install --build-from-source ./packaging/Formula/qwan.rb`.
- Required artifacts/checksums: git tag `v2.0.0` (no tarball checksum needed
  for the git URL), plus SHA-256 entries for each resource tarball. Submit to
  the project tap or homebrew-core only after bottle/audit checks pass.
- Test hook: `qwan --version` must contain `2.0.0` and `qwan --help` must
  include `Usage`.

## AUR (Arch Linux)

Files: `packaging/aur/PKGBUILD`, `packaging/aur/.SRCINFO`

- Build/install: `makepkg` downloads the `v2.0.0` GitHub tag archive, builds a
  wheel with `python -m build --wheel --no-isolation`, installs it with
  `python -m installer`, and installs the man page and completions into
  `/usr/share/man/man1/qwan.1`,
  `/usr/share/bash-completion/completions/qwan`,
  `/usr/share/zsh/site-functions/_qwan`, and
  `/usr/share/fish/vendor_completions.d/qwan.fish`.
- Runtime dependencies: `python`, `python-textual`, `python-rich`. Build
  dependencies: `python-build`, `python-installer`, `python-wheel`,
  `python-setuptools`, `python-hatchling`.
- Release procedure:
  1. Confirm tag `v2.0.0` exists and download the archive.
  2. Replace `sha256sums=('SKIP')` with the real archive SHA-256 (or run
     `updpkgsums`), then regenerate metadata with
     `makepkg --printsrcinfo > .SRCINFO`.
  3. Validate with `namcap PKGBUILD` and `namcap qwan-2.0.0-1-any.pkg.tar.zst`
     in a clean Arch chroot/container, then upload `PKGBUILD` and `.SRCINFO`
     to the AUR.
- Required artifacts/checksums: GitHub tag tarball
  `qwan-2.0.0.tar.gz` with its SHA-256 recorded in both `PKGBUILD` and
  `.SRCINFO` (matching values).

## Docker

File: `packaging/Dockerfile`

- Multi-stage build:
  - `builder` (`python:3.12-slim-bookworm`) installs `build`, builds the
    `qwan` wheel from `pyproject.toml` + `cli/`, then uses `pip wheel` to
    collect the complete dependency closure into `/wheels`.
  - `runtime` copies only `/wheels`, installs `qwan==2.0.0` offline with
    `--no-index --find-links`, installs the man page and shell completions
    under `/usr/share`, creates an unprivileged `qwan` user, and sets
    `ENTRYPOINT ["qwan"]` with default command `--help`.
- Build from the repository root (the build context must contain
  `pyproject.toml`, `README.md`, `cli/`, and `packaging/`):

  ```sh
  docker build -f packaging/Dockerfile \
    --build-arg QWAN_VERSION=2.0.0 \
    --build-arg VCS_REF="$(git rev-parse --short HEAD)" \
    --build-arg BUILD_DATE="$(date -u +%Y-%m-%dT%H:%M:%SZ)" \
    -t ghcr.io/danipostma/qwan:2.0.0 .
  ```

- Release procedure: build multi-arch (`linux/amd64`, `linux/arm64`) with
  Buildx, push the version tag and `latest`, and record the image digest.
- Required artifacts/checksums: build context at tag `v2.0.0`; published
  container image digest (`sha256:...`) in release notes; optional source
  archive SHA-256 from the release checksum manifest. The build stage needs
  network access to PyPI for the Python dependency closure; the runtime stage
  installs offline from `/wheels`.

## Nix

Files: `packaging/nix/flake.nix`, `packaging/nix/package.nix`

- `flake.nix` provides `packages.<system>.qwan` / `default`,
  `apps.<system>.qwan` / `default`, and `devShells.<system>.default` for
  `x86_64-linux`, `aarch64-linux`, `x86_64-darwin`, and `aarch64-darwin`.
  It expects the flake source to be the repository root so `src = self`
  contains `pyproject.toml` and `cli/`. Copy it into place for builds:

  ```sh
  cp packaging/nix/flake.nix ./flake.nix
  nix build .#qwan
  nix flake check
  ./result/bin/qwan --version
  ```

  Remove the temporary root `flake.nix`/`flake.lock` from the worktree (or
  commit them deliberately if the project adopts root Nix packaging).
- `package.nix` uses `buildPythonApplication` with `pyproject = true`,
  `hatchling`/`setuptools`/`wheel` build inputs, `textual` and `rich` runtime
  dependencies, `pythonImportsCheck = [ "qwan_cli" ]`, and
  `installShellFiles` to install the man page and bash/zsh/fish completions.
- Release procedure: tag `v2.0.0`, generate `flake.lock`, run
  `nix flake check --all-systems`, build all four systems, and optionally
  publish to a binary cache. Keep `version` in `package.nix` in sync with
  `VERSION`.
- Required artifacts/checksums: the repository tree at tag `v2.0.0` (source
  comes from `self`, so no fixed-output source hash is needed); Nix store
  paths / binary-cache nar hashes are recorded by `nix build` output.

## Debian / Ubuntu

Files: `packaging/debian/{control,rules,qwan.install,changelog,copyright,source/format}`

- Packaging metadata: source package `qwan`, binary package `qwan`
  (`Architecture: all`), debhelper compat 13, `pybuild` with the
  `pyproject` plugin, dependency on `python3-textual` and `python3-rich`.
  `rules` installs the man page and completion scripts into `debian/tmp`;
  `qwan.install` maps `usr/bin/qwan`, `qwan_cli`, the dist-info directory, the
  man page, and completions into the binary package.
- Build procedure (from a clean source tree containing this packaging as
  `debian/`):
  1. Export/rename upstream source to `qwan_2.0.0.orig.tar.xz` or
     `.orig.tar.gz` and place `packaging/debian` at the source root as
     `debian/`.
  2. Build with `dpkg-buildpackage -us -uc -b` (binary) or
     `dpkg-buildpackage -us -uc -S` (source) on a Debian/Ubuntu host with the
     build dependencies installed.
  3. Lint and test install in a clean chroot/container with `lintian` and
     `autopkgtest`; install the resulting `.deb` and check `qwan --version`,
     `man qwan`, and completion loading.
- Release artifacts: `qwan_2.0.0.orig.tar.gz` (pristine upstream source),
  `qwan_2.0.0-1.debian.tar.xz`, `qwan_2.0.0-1.dsc`,
  `qwan_2.0.0-1_all.deb`, and their checksums in the repository/archive
  manifest (`.changes`/`.buildinfo` files record hashes automatically).
- Required checksums: SHA-256 of the orig tarball and resulting `.deb`/source
  files for release notes and repository upload.

## RPM (Fedora / RHEL / openSUSE compatible)

File: `packaging/rpm/qwan.spec`

- Builds a `noarch` RPM from the GitHub tag archive `v2.0.0` with the
  `pyproject-rpm-macros` flow (`%pyproject_buildrequires`,
  `%pyproject_wheel`, `%pyproject_install`). Declares
  `python3-textual` and `python3-rich` runtime requirements and installs the
  man page plus bash/zsh/fish completions under standard `/usr/share`
  locations.
- Build procedure:
  1. Place `qwan-2.0.0.tar.gz` (from the tag archive) in the RPM `SOURCES`
     directory; `rpmbuild`/`fedpkg`/`osc` will verify its checksum from the
     source manifest (`sources` file in Fedora dist-git).
  2. Build with `rpmbuild -ba packaging/rpm/qwan.spec` (or `fedpkg local` in
     dist-git).
  3. Validate with `rpmlint packaging/rpm/qwan.spec` and install the built
     RPM in a clean container to test `qwan --version` and completion/man
     packaging.
- Required artifacts/checksums: `qwan-2.0.0.tar.gz` with SHA-256 recorded in
  the dist-git `sources` manifest and mirrored in release notes; resulting
  `.src.rpm` and `.noarch.rpm` checksums for release publication.

## Shared completion and manual install locations

| Asset | Source | Typical install path |
|-------|--------|----------------------|
| Bash completion | `packaging/completions/qwan.bash` | `/usr/share/bash-completion/completions/qwan` |
| Zsh completion | `packaging/completions/qwan.zsh` | `/usr/share/zsh/site-functions/_qwan` or `/usr/share/zsh/vendor-completions/_qwan` |
| Fish completion | `packaging/completions/qwan.fish` | `/usr/share/fish/vendor_completions.d/qwan.fish` |
| Man page | `packaging/man/qwan.1` | `/usr/share/man/man1/qwan.1` |

Homebrew, Nix, Arch, Debian, RPM, and Docker definitions all install these
assets; keep the source files as the single copies and update the mapping in
each recipe if a distribution's search path differs.

## Pre-release checks (release gate)

All of these require a real environment and were not run by the swarm:

1. `pyproject.toml` exists at the repository root with package name `qwan`,
   version `2.0.0`, Python `>=3.11`, `textual`/`rich` dependencies, the
   `qwan = qwan_cli.main:main` entry point, and sources from `cli/src/`.
2. `python -m build`, `twine check`, wheel install in a fresh venv, and
   `qwan --version` / `qwan --help` smoke tests pass.
3. The MIT license text in `packaging/debian/copyright` and the license
   metadata in the other recipes match a committed root `LICENSE`.
4. Release tag `v2.0.0` exists and the checksum entries marked `SKIP`
   (only `packaging/aur/PKGBUILD` / `.SRCINFO`) are replaced with the tag
   archive SHA-256.
5. Each platform recipe is built and smoke-tested on its target platform, and
   completion files pass the shell's completion loader or syntax check.

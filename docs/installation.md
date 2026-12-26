# Installation

QWAN has two installable layers:

| Layer | Artifacts | Required for |
| --- | --- | --- |
| **Native C++ core** | `qwan-compile`, `qwan-run`, `libqwan.a`, headers under `include/qbin/`, pkg-config/CMake package files | Compiling `.qms` specs, executing `.qbin` v2 banks, embedding the runtime in C++ |
| **Python CLI / TUI** | `qwan` console script, `qwan_cli` package, Textual/Rich UI, command modules, CLI studio views | Interactive and scripted workflows (`init`, `train`, `chat`, `inspect`, `serve`, `bench`, `config`, …) |

The layers are independent: you can use the C++ core without Python, or
install the CLI and point it at engine binaries you built separately.

> **Status.** The C++ source tree and build scripts landed in Run 1; the
> Python CLI, install/uninstall scripts, and packaging assets are being landed
> in Run 2. Per swarm rules none of these paths were compiled, built, run, or
> tested during the swarm passes. Exact dependency pins and Python layout are
> governed by `docs/spec/cli-stack.md` and `pyproject.toml` once published;
> see `docs/swarm/coordination.md` for the stack-gate status.

## Requirements

### Native core

- C++17 compiler (`g++` or `clang++`)
- POSIX threads (`-pthread`)
- GNU make **or** CMake ≥ 3.16
- Linux, macOS, or another POSIX-like platform for the mmap runtime
  (a read-into-memory fallback exists for environments without POSIX `mmap`)

No third-party AI libraries, inference runtimes, or model downloads are used
or required.

### Python CLI

- Python **3.11+**
- `pip` (or `pipx`/`uv` for isolated installs)
- Textual (interactive TUI) and Rich (console formatting/fallback), installed
  from the package metadata declared by the repository
- No external AI SDK, hosted inference client, or network service

Non-interactive paths degrade to Rich or plain text when the TUI stack is not
importable or when `--plain`/`--no-tui` is passed.

---

## Install the native core

### Make (primary)

```sh
make -j                 # build/libqwan.a, build/qwan-compile, build/qwan-run
make lib                # build/libqwan.a only
make compiler           # build/qwan-compile only
make run                # build/qwan-run only
make qbin               # compile dataset/ -> compiled/qwan.qbin
make test               # runs tests/smoke.sh when present
make example            # builds examples/embed.cpp when present
```

Install into any prefix:

```sh
make install-sys PREFIX="$HOME/.local"
# packaging/staging:
make install-sys PREFIX=/usr DESTDIR="$PWD/pkgroot"
```

The install layout is:

```text
$PREFIX/bin/qwan-compile
$PREFIX/bin/qwan-run
$PREFIX/lib/libqwan.a
$PREFIX/lib/pkgconfig/qwan.pc
$PREFIX/lib/cmake/qwan/qwanConfig.cmake
$PREFIX/lib/cmake/qwan/qwanConfigVersion.cmake
$PREFIX/include/qbin/...
$PREFIX/share/qwan/                  (created for shared assets)
```

Ensure `$PREFIX/bin` is on `PATH` when using a non-standard prefix:

```sh
export PATH="$HOME/.local/bin:$PATH"
```

### CMake

```sh
cmake -S . -B build -DCMAKE_INSTALL_PREFIX="$HOME/.local"
cmake --build build -j
cmake --install build
```

Consume the installed package from another CMake project:

```cmake
find_package(qwan CONFIG REQUIRED)
target_link_libraries(app PRIVATE qwan::qwan)
```

If the prefix is non-standard, pass `-DCMAKE_PREFIX_PATH="$HOME/.local"` when
configuring your project.

### pkg-config

```sh
g++ -std=c++17 app.cpp $(pkg-config --cflags --libs qwan) -o app
```

Or without a build system:

```sh
g++ -std=c++17 -I"$HOME/.local/include" app.cpp \
    "$HOME/.local/lib/libqwan.a" -pthread -o app
```

See [DEPENDENCY.md](DEPENDENCY.md) for the embedding contract and
[API reference](api-reference.md) for the C++ and Python adapter interfaces.

---

## Install the Python CLI

> **Status:** `pyproject.toml` and `cli/src/qwan_cli/` are being finalized by
> the Run 2 integrator/packaging agents. The commands below show the intended
> install paths; use the checked-in metadata once it lands.

### From the repository with pip

```sh
python3 -m venv .venv
. .venv/bin/activate
python3 -m pip install --upgrade pip
python3 -m pip install .
qwan --version
```

Development/editable install (also useful inside the repository):

```sh
python3 -m pip install -e .
python3 -m pip install -e '.[dev]'   # ruff, mypy, pytest when declared
```

The console entry point is `qwan = qwan_cli.main:main`.

### Isolated install with pipx

```sh
pipx install .
# or, once a wheel/sdist bundle is available locally:
pipx install ./dist/qwan-*.whl
```

pipx puts `qwan` in its own virtual environment and exposes the `qwan`
command on your `PATH`.

### Offline / air-gapped install

1. Build or obtain a wheel/sdist bundle for the CLI and its allowed
   dependencies (`Textual`, `Rich`, and anything declared in `pyproject.toml`),
   plus the native core binaries built on a compatible host.
2. Copy the bundle into the target environment.
3. Install without index access:

```sh
python3 -m pip install --no-index --find-links ./wheels qwan
```

```sh
make -j && make install-sys PREFIX="$HOME/.local"
```

QWAN does not require network access at runtime for tokenization, compilation,
inference, training, serving, or inspection.

### Install and uninstall scripts

Run 2 ships repository install/uninstall scripts under `scripts/install/` and
`scripts/uninstall/` (plus packaging assets under `packaging/`). Their
intended use:

```sh
./scripts/install/install.sh --help
./scripts/install/install.sh --prefix "$HOME/.local"
./scripts/uninstall/uninstall.sh --prefix "$HOME/.local"
```

The scripts are convenience wrappers around the Python package and native
build/install steps; `qwan install` and `qwan uninstall` provide the same
operations through the CLI. See the [CLI reference](cli-reference.md) for
flags, `--dry-run`, and safety behavior. Because these scripts were authored
without being executed by the swarm, review them and prefer `--dry-run` first.

---

## Verify

```sh
qwan --version
qwan doctor
qwan doctor --json
qwan-compile --help
qwan-run --help
pkg-config --modversion qwan
```

If `qwan doctor` cannot find the native core, either put `qwan-compile` and
`qwan-run` on `PATH`, or configure their paths in `qwan.toml` / environment:

```toml
[paths]
compiler = "$HOME/.local/bin/qwan-compile"
runtime = "$HOME/.local/bin/qwan-run"
```

```sh
export QWAN_COMPILER="$HOME/.local/bin/qwan-compile"
export QWAN_RUNTIME="$HOME/.local/bin/qwan-run"
```

## Uninstall

```sh
qwan uninstall --dry-run
qwan uninstall
```

Or by layer:

```sh
make uninstall-sys PREFIX="$HOME/.local"
python3 -m pip uninstall qwan
./scripts/uninstall/uninstall.sh --prefix "$HOME/.local"
```

`qwan uninstall` removes binaries and package files; user config and project
state are preserved unless `--purge` is passed. See
[CLI reference](cli-reference.md#qwan-uninstall) and
[Configuration](guides/config.md) for state locations.

## Next steps

- [Getting started](getting-started.md)
- [Configuration guide](guides/config.md)
- [Troubleshooting](guides/troubleshooting.md)

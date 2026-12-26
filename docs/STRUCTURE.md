# Project structure

```text
QWAN/
├── README.md
├── ROADMAP.md               architecture roadmap and wave status
├── Makefile                 primary C++17 + pthread build
├── CMakeLists.txt           optional CMake build + install/export
├── qwan.pc.in               pkg-config template
├── VERSION
├── .gitignore
├── cmake/
│   ├── qwanConfig.cmake.in  CMake package template
│   └── qwanConfigVersion.cmake.in
├── include/qbin/            public qbin v2 + runtime headers (agents A02/A14)
├── src/
│   ├── qbin/                format core, writer/reader, index, tensor/graph stores
│   ├── tokenizer/           self-based tokenizer
│   ├── compiler/
│   │   ├── frontend/        declarative spec parser
│   │   ├── ir/              neural IR + passes
│   │   ├── backend/         qbin v2 emission
│   │   └── main.cpp         qwan-compile entry point (or *_main.cpp)
│   ├── runtime/
│   │   ├── dense/           dense kernels
│   │   ├── ops/             runtime ops
│   │   ├── attention/       attention kernels
│   │   ├── loader/          loader + scheduler
│   │   └── main.cpp         qwan-run bridge/CLI entry (or cli/, bridge/)
│   └── train/               self-based training loop
├── studio/                  rebuilt TypeScript/HTML studio (no checked-in deps)
├── examples/                optional consumer/embedding examples
├── tests/                   smoke and end-to-end tests
├── docs/
│   ├── ARCHITECTURE.md      self-based design and data flow
│   ├── DEPENDENCY.md        install and consume libqwan
│   ├── STRUCTURE.md         this file
│   ├── ROADMAP.md           pointer to ../ROADMAP.md
│   ├── spec/                authoritative specs (A01)
│   └── swarm/               claims, coordination, agent reports
├── compiled/                generated .qbin banks (gitignored)
├── build/                   generated objects/binaries (gitignored)
└── dataset/                 local input corpus (gitignored)
```

The legacy v1 headers (`include/qwan/`), runtime/compiler/bridge sources under
`src/qwan_*` and `tools/`, old Python TUI studio under `cli/`, experimental
`apps/qwan-llm/` app, and obsolete v1 docs were purged during the A20
integration pass. Local ignored directories (dataset, models, third_party,
compiled, build, caches) are intentionally left on disk and out of git.

## Build targets

```sh
make -j                 # libqwan.a + build/qwan-compile + build/qwan-run
make lib                # static library only
make compiler           # build/qwan-compile
make run                # build/qwan-run
make qbin               # dataset -> compiled/qwan.qbin
make test               # runs tests/smoke.sh when present
make example            # builds examples/embed.cpp when present
make install-sys PREFIX="$HOME/.local"
make uninstall-sys PREFIX="$HOME/.local"
make clean
```

CMake mirrors the same targets and install layout. The Makefile discovers
sources with wildcards over the planned directories:

- library: `src/qbin/**`, `src/tokenizer/**`, `src/compiler/{frontend,ir,backend}/**`,
  `src/runtime/{dense,ops,attention,loader}/**`, `src/train/**` (excluding
  `main.cpp` / `*_main.cpp`),
- `qwan-compile`: compiler `main.cpp` / `*_main.cpp`,
- `qwan-run`: runtime `main.cpp` / `*_main.cpp` or `src/runtime/{cli,bridge}/**`.

Build requirements are a C++17 compiler, pthreads, and GNU make or CMake ≥ 3.16.
The studio is plain TypeScript/HTML with no build dependency checked into the
repository.

## Rules

- No external model or inference runtime may be added; implementation remains
  self-based and in-repo.
- Public headers belong under `include/qbin/`; implementation belongs under the
  claimed `src/` module directories.
- `dataset/`, `models/`, `third_party/`, `compiled/`, and `build/` are local or
  generated and never committed.
- Spec authority lives in `docs/spec/`; docs here describe layout, build, and
  data flow without overriding the specs.
- `docs/swarm/` is the coordination ledger for path ownership and handoffs.

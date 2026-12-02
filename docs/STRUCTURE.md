# Project structure

```text
QWAN/
├── README.md
├── Makefile                 primary build (no dependencies)
├── CMakeLists.txt           optional CMake build + install/export
├── qwan.pc.in               pkg-config template for the dependency
├── VERSION
├── .gitignore
├── cmake/
│   └── qwanConfig.cmake.in  CMake package config template
├── include/qwan/
│   ├── qbin.hpp             public Model API + .qbin format records
│   └── qbin_c.h             C API for bindings
├── src/
│   └── qwan_runtime.cpp     libqwan: mmap loader, BM25, planner
├── tools/
│   ├── qwan_compile.cpp     dataset -> .qbin compiler
│   └── qwan_studio.cpp      compile-side CLI + terminal app
├── examples/
│   ├── embed.cpp            single-file embedding example
│   └── consumer/            find_package(qwan) example project
├── tests/
│   └── smoke.sh             end-to-end compile + inspect test
├── docs/
│   ├── QBIN_FORMAT.md       binary format and API
│   ├── DEPENDENCY.md        install and consume libqwan
│   ├── GATEWAY.md           optional external review, disabled by default
│   └── STRUCTURE.md         this file
├── config/
│   └── gateway.example.json optional, disabled
├── compiled/                generated .qbin models (gitignored)
├── build/                   generated objects/binaries (gitignored)
├── apps/qwan-llm/           separate experimental CLI (not in the dataset)
└── dataset/                 input corpus
    ├── data/                corpus, expanded, dialogue, python
    ├── reasoning/           math, thinking, traces, specs
    ├── personality/         persona, patterns, memory rules
    └── metadata/            pins, manifests, licenses, provenance
```

## Commands

```sh
make -j                 # libqwan.a + build/qwan-studio
make install            # CLI + library + headers + pkg-config
make qbin               # full dataset -> compiled/qwan.qbin
make test               # smoke test + selftest when a model exists
make example            # build/examples/embed.cpp
make tree               # print the project tree
make organize           # dry-run tree cleanup
make organize-apply     # perform safe root-file moves
```

## Rules

- `qwan-studio` is compile-side only. Querying belongs in `libqwan`.
- `dataset/` is input data. The organizer never touches it.
- New content goes under `dataset/data/`; reasoning data under
  `dataset/reasoning/`; replies and tone under `dataset/personality/`;
  manifests, pins, licenses, and provenance under `dataset/metadata/`.
- Every manifest path is relative to `dataset/`.
- `build/` and `compiled/` are generated. They are safe to delete.
- New runtime code goes in `src/`, public headers in `include/qwan/`.
- New command-line tools go in `tools/`.
- New documentation goes in `docs/`.
- `qwan-studio organize` only moves clearly misplaced root files, never
  overwrites, and defaults to a dry run.

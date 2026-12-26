# Using QWAN as a dependency

QWAN is split into two parts:

| Piece | What it is |
| --- | --- |
| `qwan-compile` / `qwan-run` | Compiler-side CLI (declarative spec -> qbin v2) and runtime bridge/CLI. |
| `libqwan` + `include/qbin/` | Runtime dependency. Loads and executes a qbin v2 bank inside your own C++17 program. |

Nothing in the runtime dependency requires the original dataset, the compiler,
a network connection, an external inference runtime, or downloaded model
weights. You give `libqwan` a qbin v2 path and it maps/loads it locally.

## Install it anywhere

```sh
make install-sys PREFIX="$HOME/.local"
# or:
cmake -S . -B build -DCMAKE_INSTALL_PREFIX="$HOME/.local"
cmake --build build -j
cmake --install build
```

`PREFIX` can be any directory — a project-local vendor folder, `~/.local`,
`/usr/local`, a sysroot, etc. Use `DESTDIR` for packaging.

The install layout is:

```text
$PREFIX/bin/qwan-compile
$PREFIX/bin/qwan-run
$PREFIX/lib/libqwan.a
$PREFIX/lib/pkgconfig/qwan.pc
$PREFIX/lib/cmake/qwan/qwanConfig.cmake
$PREFIX/include/qbin/...
```

The install targets are wired for the new source tree; they require the
compiler/runtime/library sources from the swarm build-out to be present.

## Use it (pkg-config)

```sh
g++ -std=c++17 app.cpp $(pkg-config --cflags --libs qwan) -o app
```

## Use it (CMake)

```cmake
find_package(qwan CONFIG REQUIRED)
target_link_libraries(app PRIVATE qwan::qwan)
```

If you installed to a non-standard prefix:

```sh
cmake -S . -B build -DCMAKE_PREFIX_PATH="$HOME/.local"
```

## Use it (no build system)

```sh
g++ -std=c++17 -I"$HOME/.local/include" app.cpp \
    "$HOME/.local/lib/libqwan.a" -pthread -o app
```

## API surface

The public headers live under `include/qbin/` as the format-core and runtime
agents land them. The intended shape is:

- open/load a qbin v2 bank from a path,
- inspect metadata, sections, tokenizer, graph, and tensor summaries,
- execute/query through the runtime executor and session state.

The C++ API, optional C bindings if provided, and binary layout are specified
under `docs/spec/` (`qbin-v2.md` is the format authority). No legacy v1
headers are installed or supported.

## Notes

- Runtime requirements are standard C++17 and pthreads only.
- A qbin v2 bank is self-contained; there is no server and no dataset path
  needed at query time.
- The design and data flow are described in `docs/ARCHITECTURE.md`.

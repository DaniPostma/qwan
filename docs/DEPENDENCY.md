# Using `.qbin` as a dependency

There are two separate pieces:

| Piece | What it is |
| --- | --- |
| `qwan-studio` | The compile-side CLI/app. Builds and validates `.qbin` files. |
| `libqwan` + headers | The runtime dependency. Consumes `.qbin` from your own program. |

Nothing in the dependency requires the dataset, the compiler, or a network
connection. You give it a `.qbin` path and it opens it with `mmap`.

## Install it anywhere

```sh
make install PREFIX="$HOME/.local"
# or:
cmake -S . -B build -DCMAKE_INSTALL_PREFIX="$HOME/.local"
cmake --build build -j
cmake --install build
```

This installs:

```text
$PREFIX/bin/qwan-studio
$PREFIX/lib/libqwan.a
$PREFIX/lib/pkgconfig/qwan.pc
$PREFIX/include/qwan/qbin.hpp
$PREFIX/include/qwan/qbin_c.h
```

`PREFIX` can be any directory — a project-local vendor folder, `~/.local`,
`/usr/local`, a sysroot, etc. Use `DESTDIR` for packaging.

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

An example consumer lives in `examples/consumer/`.

## Use it (no build system)

```sh
g++ -std=c++17 -I"$HOME/.local/include" app.cpp \
    "$HOME/.local/lib/libqwan.a" -lm -o app
```

## API sketch

```cpp
#include <qwan/qbin.hpp>

std::string error;
auto model = qwan::Model::open("model.qbin", error);
if (!model) { /* error */ }

std::cout << model->inspect();       // counts and sections
std::cout << model->ask("prompt");   // retrieve/plan from the compiled bank
```

The C API is in `qwan/qbin_c.h` for other languages/bindings:

```c
void* m = qwan_open("model.qbin");
char* answer = qwan_ask(m, "prompt");
qwan_free(answer);
qwan_close(m);
```

## Notes

- The runtime is a compiled retrieval + symbolic planning engine, not a
  transformer.
- One `Model` per thread. Session memory is per instance (`reset()`,
  `topic()`, `turns()`).
- The `.qbin` format is documented in `docs/QBIN_FORMAT.md`.

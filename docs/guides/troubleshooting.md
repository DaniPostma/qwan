# Troubleshooting Guide

Start with the built-in diagnostics:

```sh
qwan --version
qwan doctor
qwan doctor --project . --json
qwan doctor --model out/model.qbin --deep
```

`qwan doctor` checks Python and optional UI imports, native binaries,
configuration syntax, project state, model format/checksums, and writable
output directories. It never sends data over the network. If a command fails
with `--json`, inspect `error.code`, `error.message`, and any `diagnostics[]`
records; exit codes are listed in the
[CLI reference](../cli-reference.md#exit-codes).

> **Swarm verification note.** The native core and CLI sources were authored
> without being compiled, built, run, or tested by the swarm. If a fresh
> build fails before you reach the behaviors below, check the release gates in
> `ROADMAP.md` and the integration notes in `docs/swarm/` before treating it
> as a local misconfiguration.

## First-line diagnosis

| Symptom | Likely cause | What to do |
| --- | --- | --- |
| `qwan: command not found` | CLI not on `PATH` | Activate the venv or add the install prefix bin dir to `PATH`; see [Installation](../installation.md). |
| `python3: No module named qwan_cli` | Package not installed/venv not active | `python3 -m pip install .` in the project venv; check `qwan doctor`. |
| Exit `2` with usage text | Unknown option/command or missing argument | Run `qwan <command> --help`; quote values containing spaces. |
| Exit `4` | Validation/config/spec error | Read diagnostics; run `qwan config validate` / `qwan compile --check`. |
| Exit `5` (`legacy_v1` / unsupported version) | v1 `.qbin` or newer incompatible bank | Convert/rebuild per [Migration guide](../migration-guide.md). |
| Exit `3` (not found) | Wrong path/name, missing model/session/template | Check the path; run `qwan models list`; `QWAN_DEFAULT_MODEL` may be stale. |
| Exit `8` | Missing capability, offline/network refusal, port bind issue | See sections below. |
| `qwan doctor` says engine binaries missing | Core not built or not on `PATH` | Build with `make -j`, set `paths.compiler`/`paths.runtime` or `QWAN_COMPILER`/`QWAN_RUNTIME`. |

## Native build and binaries

### `make` reports “no library sources found” or “no entry point found”

The Makefile discovers sources by wildcard over the planned tree
(`src/qbin`, `src/tokenizer`, `src/compiler`, `src/runtime`, `src/train`).
Check that the Run 1/2 source files are present and that entry points exist at
the expected locations (`src/compiler/main.cpp` or `*_main.cpp`;
`src/runtime/main.cpp`, `*_main.cpp`, or `cli/`/`bridge/`). See
[STRUCTURE.md](../STRUCTURE.md) and `docs/swarm/coordination.md` for current
integration status.

### Compile errors in C++ sources

Requirements are a C++17 compiler and pthreads only. Confirm:

```sh
g++ --version
make -j V=1   # or inspect the failing compiler command output directly
```

No external inference libraries are needed or allowed; if a build command asks
for one, you are building stale/legacy files—check `CMakeLists.txt`/`Makefile`
and remove unrelated generated artifacts under `build/`.

### `qwan-compile`/`qwan-run` not found at runtime

```sh
ls build/qwan-compile build/qwan-run
export PATH="$PWD/build:$PATH"
# or configure explicitly:
export QWAN_COMPILER="$PWD/build/qwan-compile"
export QWAN_RUNTIME="$PWD/build/qwan-run"
```

In `qwan.toml`:

```toml
[paths]
compiler = "/abs/path/build/qwan-compile"
runtime = "/abs/path/build/qwan-run"
```

Verify with `qwan doctor --json`.

## Compilation and spec diagnostics

Diagnostics look like:

```text
model.qms:6:12: error[QMS0208]: op 'linear' with has_bias=true requires 3 arguments, found 2
```

| Area | Tips |
| --- | --- |
| Missing `qms 2.0;` or bad header | The spec must start with `qms 2.0;`; imports come before `model` blocks. |
| `QMS0001`/`QMS0003`/`QMS0004` | Lexical/syntax problems: check punctuation, comments, strings, UTF-8 validity, and 1-based line/column in the message. |
| `QMS01xx` unresolved/type/shape | Check declaration order, spelling, namespaces/imports, and that tensor/graph dimensions agree. |
| `QMS020x` op/attribute errors | Check built-in op arity/attributes (e.g. `linear` with `has_bias = true` needs 3 args; unknown attributes are rejected). |
| `QMS0212`/`QMS0201` quant/dtype errors | `i8`/`i4` tensors require a `quant = … { scales = …; zero_points = …; }` clause; `u32`/`bool` tensors are not representable in v2.0. |
| `QMS0301` training plan | Ensure `dataset`, `loss`, `optimizer`, `epochs`, `batch_size` are valid and paths are local (no URLs). |
| `vocab_size` vs `merge_count` | For the default trainer, `vocab_size` must equal `268 + merge_count`; set both explicitly or let vocab size match. |
| `QMS0303` limits | Reduce rank/size/nesting; see limits table in [`model-spec-language.md`](../spec/model-spec-language.md#13-language-limits-v20). |

The `.qms` surface grammar and the Run 1 C++ frontend’s native dialect differ;
reconciliation is tracked as an integration item. If a valid example from
[`model-spec-language.md`](../spec/model-spec-language.md) is rejected, record
the exact diagnostic and report it via [SUPPORT.md](../../SUPPORT.md); do not
hand-edit `.qbin` bytes to work around it.

### Output not written / refuses to overwrite

- Compilation writes atomically only after successful validation; check
  diagnostics first.
- Use `--force` to overwrite an existing output path (or choose a new `--out`).
- `--check`/`--dry-run` intentionally writes nothing.

## qbin format and inspection failures

| Diagnostic | Cause | Fix |
| --- | --- | --- |
| `legacy_v1` / bad magic | File is a legacy v1/v1.1 `.qbin` or not a qbin file | v2 readers never parse v1; rebuild from source/spec or convert per [Migration guide](../migration-guide.md). |
| `CHECKSUM_MISMATCH` | Corrupted/truncated/edited file or section; header/footer/directory/file mismatch | Restore from backup/recompile. Do not patch bytes by hand; verify with `qwan inspect model --verify`. |
| `UnsupportedVersion` | Newer major/minor than the reader, or unknown required section | Upgrade the runtime or rebuild for the supported version; strict mode rejects newer minors. |
| `BAD_DIRECTORY`/`Misaligned`/`Overlap`/`Bounds` | Malformed container or interrupted copy | Recompile; validate the original artifact. |
| `qwan inspect` reports format invalid but `--no-verify` works | Checksum/integrity failure | Treat the file as corrupt; recompile from the spec. |
| `--strict` fails with warnings | Warnings (e.g. unused import) promoted | Address warnings or run without `--strict` only if the warnings are acceptable. |

## Compile/run performance surprises

- Remove stale output directories before comparing compile timings.
- Check whether the file is cold (first mmap/load) vs warm; `qwan bench`
  separates load from steady-state timing.
- Thread count comes from config/CLI (`--threads`); ensure you are not
  oversubscribing cores. Record threads and hardware in reports (see
  [Benchmarking](../guides/benchmarking.md)).
- Do not expect published performance claims: none exist until measured.

## Training problems

| Symptom | Likely cause | Fix |
| --- | --- | --- |
| `--dry-run` fails on dataset path | Relative path resolved wrong or file missing | Use a path relative to the spec/project or an absolute local path; confirm `dataset` is not a URL. |
| Training is non-deterministic | Different seed/order/toolchain | Fix `--seed`, same dataset bytes, `--no-shuffle` for exact order; record version. |
| Loss is NaN/diverging | Learning rate too high / bad data scaling / invalid labels | Lower `--lr`, check label ranges/`ignore_index`, inspect data. |
| Out of memory / killed | Batch/sequence/context too large for host RAM | Lower `--batch-size`, `--micro-batch-size`, `--max-seq-len`; use `--grad-accum`. |
| Early stopping triggers immediately | Patience too low / eval set noisy | Increase `--early-stop-patience`, check `--eval` path and `early_stop_min_delta`. |
| Checkpoint resume fails | Checkpoint version/corruption/mismatched spec | Rerun from a fresh checkpoint; verify file integrity; ensure parameters/optimizer match. |
| `--resume` ignores progress | Wrong path or new run | Use the exact checkpoint path; inspect JSON logs for `step`/`epoch`. |
| Quantized tensor training error | `i8`/`i4` tensors are not trainable in v2.0 | Train float tensors, then compile/quantize for inference. |
| TUI doesn’t open | Non-TTY/no Textual/disabled | Use `--no-tui`/`--plain`, check `QWAN_NO_TUI`, verify optional dependencies with `qwan doctor`. |

Training never mutates the loaded `.qbin`; if the output bank looks unchanged,
confirm you passed `--out`/training produced a compiler input and recompile
it.

## Chat and serving problems

| Symptom | Cause | Fix |
| --- | --- | --- |
| `qwan chat` says model missing/invalid | Wrong positional path, `QWAN_DEFAULT_MODEL` points elsewhere, bank corrupt | Pass the explicit path; run `qwan inspect model FILE --verify`. |
| Chat replies are generic/empty | Bank lacks a chat-capable graph, or template is retrieval-only | Check `qwan inspect graph`; use a language-model project or appropriate model. |
| Session not found on `--resume` | Different project/scope or cleared sessions | `qwan chat --list-sessions`; pass `--session` explicitly. |
| Arrow keys/glyphs look wrong | Terminal encoding/glyph mode | Set `QWAN_GLYPH_MODE=ascii` or `--glyph-mode ascii`; ensure UTF-8 locale for unicode mode. |
| Colors missing/too bright | `NO_COLOR`/non-TTY/theme | Use `--color always` or choose a theme; `--plain` for straight output. |
| `serve` fails to bind | Port in use, permission denied for <1024, invalid host | Use `--port 0` or another port ≥1024; use `127.0.0.1`; check firewall. |
| `serve` binds but curl fails | Different port (ephemeral), wrong host, token required | Read the actual port from the `serve_started` event; send `Authorization: Bearer …` or `X-API-Key` if `--token` is set; check `GET /v1/info`. |
| HTTP `413` | Body exceeds `max_body_bytes` or input exceeds `max_input_chars` | Increase `--max-body-bytes` / `--max-input-chars` or reduce request payload. |
| HTTP `401` | `--token`/`QWAN_SERVE_TOKEN` set and missing/wrong credential | Supply the matching bearer/X-API-Key token or unset it (`--no-auth` disables configured auth). |
| HTTP `403` | `/v1/compile` sent `path` with `allow_local_paths=false` | Send `source`/`qms` inline, or opt in with `--allow-local-paths`. |
| HTTP `404`/`429` | Unknown route or model id mismatch; rate limit exceeded | Use the routes in [API reference](../api-reference.md#http-api); raise `--rate-limit`/`--rate-window`/`--rate-burst` or disable with `--no-rate-limit`. |
| HTTP `502`/`504` | Adapter command/module failed or timed out | Check adapter logs; raise `--adapter-timeout` or fix the local adapter command. |
| `/v1/compile` always stubbed | Bundled `local` adapter does not invoke the native compiler | Configure `--adapter-command`/`--compile-command` or `--adapter module:factory`. |

Security reminder: keep the default `127.0.0.1` bind; `--token` (or
`QWAN_SERVE_TOKEN`) is only a local shared token. See
[Serving](../guides/serving.md#binding-security-and-privacy).

## Configuration problems

```sh
qwan config path
qwan config validate --project .
qwan config list --show-origin
```

- **Unknown key/invalid value:** diagnostics name the file/key; fix the TOML
  or remove the override. Enum values are case-sensitive.
- **Wrong value wins:** check precedence (CLI/env > local overlay > project >
  user > defaults) and `--profile`.
- **Project config not found:** run from the project root or pass
  `--project PATH`/set `QWAN_PROJECT`.
- **Parser errors:** TOML strings need quotes; arrays use `[1, 2]`; booleans
  are `true`/`false` (not `yes`/`no`).
- **Config file edited by an older version:** back it up and run `qwan config
  validate`, then update keys per [Configuration](../guides/config.md).

## Install, packaging, and environment

| Symptom | Cause | Fix |
| --- | --- | --- |
| `pip install .` fails building metadata | Missing/incomplete `pyproject.toml` or unsupported Python | Use Python 3.11+; check `docs/swarm/coordination.md` for packaging status; install from a complete checkout/bundle. |
| UI imports fail (`textual`/`rich`) | Optional deps not installed in active env | Install the package with declared dependencies in the same venv; non-TUI commands/`--plain` still work where supported. |
| `qwan install`/`uninstall --dry-run` shows unexpected paths | Wrong `--prefix`/scope | Inspect and rerun with explicit `--prefix`; use `--user` vs `--system` deliberately. |
| Install script fails | Not executable/permissions/missing build deps | Review script first; run `bash scripts/install/install.sh --help`; ensure prefix is writable; build core with `make`. |
| `pkg-config qwan` not found | Prefix not in `PKG_CONFIG_PATH` | `export PKG_CONFIG_PATH="$HOME/.local/lib/pkgconfig"`; verify `qwan.pc` was installed. |
| CMake `find_package(qwan)` fails | Prefix not in `CMAKE_PREFIX_PATH` | `cmake -DCMAKE_PREFIX_PATH="$HOME/.local" ...`. |
| Offline install tries network | pip resolving index deps | Use `pip install --no-index --find-links ./wheels qwan` with local wheels; QWAN itself makes no runtime network calls. |

## Plugins and wrappers

- A wrapper fails unexpectedly: run the underlying command with `--json` and
  inspect exit code/stderr; don’t parse human output.
- Local plugins are disabled unless listed in `[plugins].enabled`; verify the
  path exists and is local. Do not install plugins from untrusted sources.
- See [Plugins](../guides/plugins.md) for the trust/security model.

## Benchmark anomalies

- High variance: close background processes, increase `--iterations`, use
  `--warmup`, pin threads; check thermal throttling.
- Baseline comparison warns about environment mismatch: compare only on the
  same CPU/OS/build or record the difference explicitly.
- Compile suite fails without spec: pass `--spec model.qms` or run from the
  project root.
- Missing report fields: ensure you are using the same CLI/version for both
  runs; fields are additive in `qwan-bench-v1`.

## Getting help

When reporting a problem, include:

1. `qwan --version` and `qwan doctor --json` output.
2. Exact command, OS/CPU, Python version, and install method.
3. Relevant diagnostics (redact secrets/personal data).
4. For model issues: `qwan inspect model FILE --json` (or at least format
   version/error code) and whether the bank is v2.
5. Whether the failure is a build/test failure (swarm did not verify builds)
   or a usage/config issue.

Use the channels in [SUPPORT.md](../../SUPPORT.md). Report security issues
privately per [SECURITY.md](../../SECURITY.md). See also the [FAQ](../faq.md)
and [Migration guide](../migration-guide.md).

## Next steps

- [Installation](../installation.md)
- [Configuration](config.md)
- [CLI reference](../cli-reference.md)
- [FAQ](../faq.md)

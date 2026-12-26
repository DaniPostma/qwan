# API Reference

This page documents the interfaces other local code can program against:

- the local HTTP API served by `qwan serve` (configuration and application
  layer under `cli/src/commands/serve/`),
- Python adapter contracts used by the CLI chat REPL, training dashboard, and
  studio data feeds,
- the C++17 `libqwan` loader/executor/trainer headers,
- the QWAN Studio compiler bridge wire protocol (version 1) and transports.

> **Status honesty.** The sources for these interfaces were authored by the
> swarm without being compiled, built, run, or tested end to end. The serve
> modules (`cli/src/commands/serve/`, including `server.py` and `cli.py`) and
> the CLI entry point (`cli/src/qwan_cli/`) were still landing when this was
> written; `docs/spec/cli-*.md` were not yet published. Treat this page as
> the documented contract from the source modules; for the effective CLI
> options use `qwan <command> --help` and for generated HTTP schemas use
> `GET /openapi.json` once the server is running. Run 2 CLI specification
> documents (`docs/spec/cli-*.md`) are authoritative when published.

## Contents

- [HTTP API](#http-api)
- [Python adapter interfaces](#python-adapter-interfaces)
  - [Chat backend protocol](#chat-backend-protocol)
  - [Training adapter](#training-adapter)
  - [Training run-control hooks](#training-run-control-hooks)
- [C++ API (`libqwan`)](#c-api-libqwan)
- [Studio compiler bridge protocol](#studio-compiler-bridge-protocol)

---

## HTTP API

Implemented by `qwan serve` (`cli/src/commands/serve/app.py`). The server is a
local, read-only wrapper over a configured `.qbin` or a user-supplied local
adapter. It never contacts an external AI service, model hub, or telemetry
collector.

### Base URL, headers, and authentication

- Default bind: `http://127.0.0.1:8080` (`host = 127.0.0.1`, `port = 8080`).
- `Authorization: Bearer <token>` **or** `X-API-Key: <token>` if `auth_token`
  / `token` (`QWAN_SERVE_TOKEN` / `QWAN_SERVE_AUTH_TOKEN`) is configured.
  Auth is checked with constant-time comparison; missing/invalid credentials
  return `401` with `WWW-Authenticate: Bearer`.
- `X-Request-Id` may be supplied (1..128 printable characters); otherwise the
  server generates `req_<16 hex>`. The response always includes
  `X-Request-Id`.
- Rate-limit responses carry `X-RateLimit-Limit`, `X-RateLimit-Remaining`,
  `X-RateLimit-Reset`, and on `429` a `Retry-After` header.
- CORS defaults to `*`; configure `cors.origins` to narrow it. `OPTIONS` is
  answered with `204` (preflight) and bypasses auth/rate limiting.
- JSON responses are `application/json; charset=utf-8`, terminated by `\n`.
  `GET /health`, `/v1/models`, and `/v1/info` also support `text/plain` when
  `Accept: text/plain` or `?format=plain|text` is used; errors use plain text
  in that mode.
- Request bodies must be a UTF-8 JSON object. The configured
  `max_body_bytes` (default 1 MiB) and `max_input_chars` (default 65,536)
  are enforced by the HTTP layer/application, returning `413` for oversized
  bodies or input.

### Error shape

```json
{
  "error": {
    "code": "invalid_request",
    "message": "Human-readable description.",
    "type": "invalid_request_error",
    "request_id": "req_0123456789abcdef",
    "details": {}
  }
}
```

`details` is omitted when empty. `type` is derived from HTTP status:
`invalid_request_error` (400), `authentication_error` (401),
`permission_error` (403), `not_found_error` (404), `method_not_allowed`
(405), `payload_too_large` (413), `unsupported_media_type` (415),
`unprocessable_entity` (422), `rate_limit_error` (429), `server_error` (500),
`adapter_error` (502), `service_unavailable` (503), `timeout_error` (504).

Common statuses: `400` malformed/validation errors; `401` auth; `403` local
path access disabled (`allow_local_paths=false`); `404` unknown route or
model id mismatch; `405` wrong method (with `Allow`); `413` body/input too
large; `429` rate limit; `500` unexpected server error; `502` adapter error,
invalid adapter response, or adapter command failure; `503` adapter command
unavailable; `504` adapter command timeout.

### Routes

| Method | Path | Response |
| --- | --- | --- |
| `GET`, `HEAD` | `/health` | Health JSON (or plain text) |
| `GET`, `HEAD` | `/v1/models` | Model list |
| `GET`, `HEAD` | `/v1/info` | Public info/capabilities |
| `GET`, `HEAD` | `/metrics` | Prometheus text (`text/plain; version=0.0.4`) |
| `GET`, `HEAD` | `/openapi.json` | Generated OpenAPI 3.0.3 document |
| `POST` | `/v1/generate` | Certified answer or formal abstention |
| `POST` | `/v1/compile` | Compile-adapter result (`status: "stub"` for the bundled adapter) |
| `POST` | `/v1/tokenize` | Tokenization result |

#### `GET /health`

Response `200`:

```json
{
  "status": "ok",
  "service": "qwan-serve",
  "version": "2.0.0",
  "uptime_seconds": 12.345,
  "time": "2026-01-01T00:00:00.000Z",
  "adapter": "local",
  "workers": 4,
  "model": {
    "id": "model",
    "configured": true,
    "available": true,
    "valid": true,
    "exists": true,
    "format": "qbin2",
    "version": "2.0",
    "size": 1048576,
    "errors": []
  },
  "requests": {"total": 3, "in_flight": 0}
}
```

`status` is `degraded` when a model path is configured but not
available/valid, otherwise `ok`. `model.id` is `model_name` if configured,
else the model path stem, else `qwan`. The health route does not require a
model to be configured; it reports `configured: false`.

#### `GET /v1/models`

Response `200`:

```json
{
  "object": "list",
  "data": [
    {
      "id": "model",
      "object": "model",
      "created": 0,
      "owned_by": "qwan",
      "adapter": "local",
      "capabilities": ["compile", "generate", "tokenize"],
      "model_file": {
        "configured": true,
        "path": "out/model.qbin",
        "available": true,
        "exists": true,
        "size": 1048576,
        "valid": true,
        "format": "qbin2",
        "version": "2.0",
        "created_unix": 0,
        "section_count": 12,
        "feature_bits": 15,
        "errors": []
      }
    }
  ]
}
```

When no model is configured, `model_file` is
`{"configured": false, "available": false, "path": null}`. Adapter
`command`/`compile_command` details are replaced by boolean
`command_configured` / `compile_command_configured` flags in public output.

#### `GET /v1/info`

Response `200` is the secret-free server snapshot; it includes `service`,
`version`, `started_at`, `uptime_seconds`, `endpoint` (`host`, `port`,
`workers`, `max_body_bytes`, `max_input_chars`, `adapter_timeout`), `model`,
`adapter` (`name`, `timeout_seconds`), `auth` (`enabled`, `schemes`),
`cors`, `rate_limit`, `routes` (method/path list), `metrics`, `request_log`
statistics, `openapi: "/openapi.json"`, and `metrics_endpoint: "/metrics"`.
The API token is never included.

#### `GET /metrics`

Prometheus text exposition (`0.0.4`) containing process/service up status,
request counts/durations, adapter errors, auth failures, rate limiting, and
outcome metrics. See `cli/src/commands/serve/metrics.py` for the exact metric
names and labels in your installed version.

#### `GET /openapi.json`

Returns the OpenAPI 3.0.3 document built by
`cli/src/commands/serve/openapi.py`: paths, component schemas (`Health`,
`ModelSummary`, `Model`, `ModelList`, `Info`, `GenerateRequest`, `Proof`,
`Abstention`, `GenerateResponse`, `CompileRequest`, `CompileResponse`,
`TokenizeRequest`, `TokenizeResponse`, `Error`), security schemes, plus
`x-qwan-auth-required`, `x-qwan-adapter`, and `x-qwan-rate-limit`.

#### `POST /v1/generate`

Request fields (at least one query source is required):

| Field | Type | Notes |
| --- | --- | --- |
| `query` / `prompt` / `input` | string | Query text; first non-null wins. Must be non-empty and within `max_input_chars`. |
| `messages` | array | OpenAI-style `{role, content}` objects. When no query field is given, the last `user` message (or last message) becomes the query. |
| `model` | string | Optional; must match the served model id, `qwan`, or configured `model_name`, else `404 model_not_found`. |
| `max_tokens` | integer | Optional `1..8192`. |
| `options` | object | Adapter-specific deterministic options. |

The adapter receives `query`, `prompt`, `model`, `model_id`, `model_file`,
`max_tokens`, `options`, `request_id`, and (when supplied) `messages`.

The adapter must return either a `proof` or an `abstention` (never both,
never neither). Response `200`:

```json
{
  "id": "gen_...",
  "object": "qwan.generation",
  "created": 0,
  "request_id": "req_...",
  "model": "qwan-local",
  "adapter": "local",
  "status": "certified",
  "answer": "string or null",
  "proof": {"type": "qwan.proof", "certificate": {}, "nodes": [], "edges": []},
  "abstention": null,
  "usage": {"prompt_tokens": 12, "completion_tokens": 34, "total_tokens": 46},
  "latency_ms": 1.234,
  "metadata": {}
}
```

- `status: "certified"` means `proof` is present and `abstention` is `null`.
- `status: "abstained"` means `proof` is `null` and `abstention` is an object
  with at least `reason` (non-empty), `code` (defaults to `QWAN_ABSTAINED`),
  `message`, and `details` (defaults to `{}`).
- `usage` is normalized; missing counts are estimated from the byte fallback
  tokenizer/answer.
- The bundled `local` adapter abstains (`no_model_configured`,
  `model_unavailable`, or `runtime_unavailable`) because no native executor
  is attached; it never fabricates an answer.

There is no streaming mode or `/v1/chat/completions` route in this contract.
Adapter failures return `502`; adapter command timeouts return `504`.

#### `POST /v1/compile`

Request fields:

| Field | Type | Notes |
| --- | --- | --- |
| `source` / `qms` | string | `.qms` source text. Required unless `path` is used. |
| `path` | string | Local source path; allowed only when `allow_local_paths=true`, else `403 local_path_disabled`. |
| `filename` | string | Logical filename for diagnostics/artifact naming. |
| `options` | object | Adapter-specific options. |
| `model` | string | Optional served-model check (same rules as generate). |

Response `200` for the bundled stub adapter:

```json
{
  "id": "cmp_...",
  "object": "qwan.compilation",
  "created": 0,
  "request_id": "req_...",
  "model": "model",
  "adapter": "local",
  "status": "stub",
  "ok": true,
  "stub": true,
  "compiled": false,
  "source_sha256": "…",
  "byte_length": 123,
  "filename": "model.qms",
  "artifact": {
    "format": "qbin2",
    "filename": "model.qbin",
    "produced": false,
    "source_sha256": "…",
    "byte_length": 123,
    "note": "local stub compile adapter did not invoke the native compiler"
  },
  "diagnostics": [],
  "warnings": ["Local stub compile adapter only validates request shape and hashes the source."],
  "metadata": {"adapter": "local"}
}
```

A real `compile` adapter may set `status` to `"compiled"`, provide
`artifact`, and set `compiled: true`. The server normalizes optional fields
and preserves adapter diagnostics/warnings. It does not invoke the native
compiler unless the configured adapter does.

#### `POST /v1/tokenize`

Request:

```json
{
  "text": "hello",
  "mode": "unigram",
  "parse_special": true,
  "add_bos": false,
  "add_eos": false,
  "raw_bytes": false,
  "max_tokens": 0
}
```

- `text` (or alias `input`) must be a string within `max_input_chars`.
- `mode` is one of `unigram`, `bpe`, `bytes`, `raw` (default `unigram`).
- Boolean fields must be booleans if supplied.
- `max_tokens` is a non-negative integer; `0` means no truncation.

Response `200`:

```json
{
  "object": "qwan.tokenization",
  "model": "model",
  "adapter": "local",
  "text": "hello",
  "mode": "bytes",
  "requested_mode": "unigram",
  "fallback": true,
  "raw_bytes": false,
  "parse_special": true,
  "token_ids": [104, 101, 108, 108, 111],
  "ids": [104, 101, 108, 108, 111],
  "tokens": ["h", "e", "l", "l", "o"],
  "pieces": [{"id": 104, "text": "h", "kind": "byte", "byte": 104}],
  "count": 5,
  "vocab_size": 268,
  "special_count": 12
}
```

Without a compiled tokenizer adapter, the server uses the deterministic
byte fallback (fixed 12-special + 256-byte v2 layout), sets the effective
`mode` to `bytes`, and reports `fallback: true` when `unigram`/`bpe` was
requested. `vocab_size`/`special_count` are included when the adapter reports
them.

### Adapter configuration summary

- `local` (default): bundled inspection/tokenize/abstention/stub adapter.
- `command` or `command:<cmd>` / `adapter_command`: run a local executable
  directly (no shell). `{operation}` and `{model}` placeholders are
  substituted; otherwise the operation name is appended. Request JSON is sent
  on stdin and one JSON response object is read from stdout. A separate
  `compile_command` can be supplied.
- `module:factory` (or importable module defining `create_adapter`/`Adapter`):
  local Python adapter object implementing `generate`, optional `compile`,
  `tokenize`, `model_info`, `close`. The factory must accept `(config)` or no
  arguments. `generate` is required.

### Example: local script client (Python standard library)

```python
import json, urllib.request

req = urllib.request.Request(
    "http://127.0.0.1:8080/v1/generate",
    data=json.dumps({"query": "hello", "max_tokens": 64}).encode(),
    headers={"Content-Type": "application/json"},
    method="POST",
)
with urllib.request.urlopen(req) as resp:
    body = json.load(resp)
print(body["status"], body.get("abstention"))
```

---

## Python adapter interfaces

### Chat backend protocol

Source: `cli/src/commands/chat/backend.py`.

`ChatEngine` consumes any `BackendAdapter`:

```python
class BackendAdapter:
    name: str
    label: str
    is_demo: bool
    model: str

    def stream(self, messages, *, system="", model=None, mode="chat",
               temperature=0.7, max_tokens=1024) -> Iterator[BackendChunk]: ...
    def cancel(self) -> None: ...
    def close(self) -> None: ...
    def describe(self) -> str: ...
```

Each `BackendChunk` carries `text` (delta), `done` (terminal), optional
`error`, and optional `GenerationStats` (`prompt_tokens`, `completion_tokens`,
`duration_s`, `backend`, `model`, `demo`, `cancelled`). Helpers:
`BackendChunk.delta(text)`, `BackendChunk.finish(stats)`,
`BackendChunk.fail(message)`.

Two bundled implementations:

- `LocalEchoBackend` (`name="echo"`, `is_demo=True`) — deterministic labelled
  demo; never a language model; used when no runtime is configured.
- `StdioJsonlBackend` (`name="stdio"`, protocol `qwan-chat-jsonl/1`) — spawns
  a local runtime command with `shell=False` and exchanges newline-delimited
  JSON. Request written to child stdin:

  ```json
  {
    "protocol": "qwan-chat-jsonl/1",
    "type": "chat",
    "model": "qwan-local",
    "system": "",
    "mode": "chat",
    "temperature": 0.7,
    "max_tokens": 1024,
    "messages": [{"role": "user", "content": "Hello"}]
  }
  ```

  Child response frames (one JSON object per line):

  ```json
  {"type": "delta", "text": "Hello"}
  {"type": "stats", "prompt_tokens": 12, "completion_tokens": 34,
   "duration_s": 0.6, "tokens_per_second": 56.7}
  {"type": "done"}
  {"type": "error", "message": "..."}
  ```

  Delta aliases `token`, `content`, and `text` are accepted with text in
  `text`/`content`/`delta`; stats aliases `usage`/`metrics` are accepted;
  done aliases `end`/`finish`/`completed`; unknown frame types are ignored.
  Plain non-JSON lines are yielded as text deltas. A clean child exit after
  text output completes the turn. The child is terminated on cancel/timeout
  (`timeout_s`, default 120 s). `QWAN_CHAT_PROTOCOL` is set for the child.

Backend selection (`resolve_backend`) uses `echo` for the demo,
`stdio` requiring a configured runtime command (`--runtime`,
`QwanChatConfig.runtime_command`, `QWAN_CHAT_RUNTIME`, or
`QWAN_CHAT_BACKEND_CMD`), and `auto` preferring a configured/detected
(`qwan-runtime-chat`, `qwan-runtime`, `qwan-rt`) runtime, otherwise falling
back to the clearly labelled demo backend with a notice. Runtime commands
are parsed as JSON string arrays or shell-like strings via
`parse_runtime_command` and must be available; otherwise the demo fallback is
labelled, never silently presented as real output.

### Training adapter

Source: `cli/src/studio/train/adapters.py`, `models.py`. This is the local
event/metrics feed contract for the training dashboard (`RunStore`) and is
separate from the C++ `qwan::train::Trainer` callbacks below.

`TrainerMetricsAdapter.ingest(event)` accepts a mapping, a callback object
with `to_dict()`, or an object with `__dict__`, with optional nested
`payload`/`data` mapping. Event types (aliases in parentheses):

| Event `type` | Required/optional fields | Effect |
| --- | --- | --- |
| `train.run` (`run`) | `run_id`/`id`, optional `name`, `description`, `config`, `status` | Create/update a non-demo run (source `trainer`). |
| `train.metric` (`metric`, `metrics`) | `run_id`, `kind`/`metric`/`name` (or `kind`+`step`+`value`), `step`, `value`/`val`, optional `epoch`, `split` (`train`/`val`/`eval`), `label`, `timestamp` | Ingest a metric point. Kinds normalize to `loss`, `lr`, `grad_norm`, `tokens_per_sec`, `accuracy`, or `custom`. |
| `train.status` (`status`) | `run_id`, `status`/`state` (`queued`, `running`, `paused`, `completed`, `failed`, `stopped` and aliases), optional `error`/`message` | Set run status; appends a log line. |
| `train.checkpoint` (`checkpoint`) | `run_id`, `checkpoint` or checkpoint fields (`id`, `kind`, `step`, `epoch`, losses, `path`, ...) | Add `CheckpointInfo` to the run. |
| `train.log` (`log`) | `run_id`, `message`/`msg`/`text`, optional `level`, `step`, `epoch`, `timestamp`, `source` | Append a `LogEntry`; levels normalize to `debug`/`info`/`warn`/`error`. |

Callback-style convenience methods on the adapter: `on_metric`, `on_loss`,
`on_status`, `on_log`, `on_checkpoint`, `on_run`; `CallbackTrainerAdapter`
also offers `step(run_id, step, metrics, epoch=None)` to ingest a mapping of
metric name to value. `ingest_many(events)` returns the ingested count. Failed
events set `last_error` and return `False` rather than corrupting the store.

`JSONLTrainerAdapter(path, store=None, adapter=None, from_start=True)` tails a
newline-delimited JSON file (e.g. written by the trainer's `--json-logs`),
parses complete lines, and feeds them through `TrainerMetricsAdapter.poll()`;
invalid JSON lines increment `parse_errors` and set `last_error`. File
truncation/rotation resets the offset; `reset()`/`read_all()` reprocess from
the beginning. `MockTrainerFeed` provides deterministic demo ticks for
`is_demo=True` runs only.

### Training run-control hooks

Source: `cli/src/studio/train/hooks.py`.

`TrainControlHooks` is an optional `runtime_checkable` protocol:

```python
class TrainControlHooks(Protocol):
    def start(self, run_id, config): ...
    def pause(self, run_id): ...
    def resume(self, run_id): ...
    def stop(self, run_id): ...
    def load_checkpoint(self, run_id, checkpoint_id): ...
    def snapshot(self, payload, path): ...
```

`CallbackHooks` adapts optional callables for any subset of these methods
(missing methods are no-ops returning `None`). `CompositeHooks` fans a call
out to multiple hook objects in order and returns the list of results.
`dispatch_hook(hooks, name, *args)` invokes the named method when present,
accepting a single object or a list/tuple (wrapped in `CompositeHooks`). Hook
exceptions are surfaced as dashboard notices rather than crashing the TUI.

---

## C++ API (`libqwan`)

> **Status.** These headers are Run 1 engine sources; the swarm did not
> compile or link them. The signature summary below mirrors the checked-in
> headers. The build targets (`make lib`, install layout) are described in
> [CLI reference](cli-reference.md#engine-executables-native) and
> [DEPENDENCY.md](DEPENDENCY.md).

Link the static library (`build/libqwan.a`) with `-pthread` and C++17. Header
namespaces differ by area: container format headers in `include/qbin/` use
`namespace qbin`; runtime/loader and training headers under `src/` use
`namespace qwan::runtime` and `namespace qwan::train`.

### Container helpers (`include/qbin/`, `namespace qbin`)

- `format.hpp` — header/footer/directory constants and record helpers for
  qbin v2.
- `section.hpp` — section IDs/kinds/flags and payload layout helpers.
- `crc.hpp` — CRC32C (Castagnoli) and CRC32 (IEEE) helpers.
- `varint.hpp` — unsigned varint encode/decode.
- `version.hpp` — version compatibility checks.
- `mmap.hpp` — read-only mapped-file helper.
- `status.hpp` — status/error types.

See [`docs/spec/qbin-v2.md`](spec/qbin-v2.md) for byte-level semantics.

### Runtime loader (`src/runtime/loader/loader.hpp`, `namespace qwan::runtime`)

Core types:

- `MappedFile` — read-only mmap owner; exposes `data()`, `size()`, `path()`,
  `valid()`.
- `LoadOptions` — `verify_checksums`, `verify_file_crc`, `verify_zero_gaps`,
  `verify_tensor_crc`, `allow_unknown_required`, `validate_graph`,
  `require_tensors`, `require_graph`, `require_tokenizer`,
  `max_minor_supported`, `allow_minor_forward`, `allow_unknown_sections`.
- `LoadError` — `LoadErrorCode` enum plus `message`, `section_id`; helper
  `load_error_code_name()` and `to_string()`.
- `VersionInfo`, `SectionInfo`, `RuntimeTensor`, `GraphNode`, `GraphEdge`,
  `Graph`, `TokenizerData`, `IndexHandles`, `RuntimeModel` — zero-copy views
  over the mapped file (`ByteSpan` data, section directory lookup, string
  pool, metadata map, tensors by name/id, graph, tokenizer tables, index
  handles).
- `ValidationReport` — `valid`, `file_size`, `section_count`, `errors`.

`Loader` entry points:

```cpp
bool load(const std::string& path, const LoadOptions& options,
          std::shared_ptr<RuntimeModel>& out_model, LoadError& error);
bool load(const std::string& path, const LoadOptions& options, LoadError& error);
bool reload(LoadError& error);
bool reload(const std::string& path, const LoadOptions& options, LoadError& error);
bool validate_only(const std::string& path, const LoadOptions& options,
                   ValidationReport& report);
static bool probe_version(const std::string& path, VersionInfo& info, LoadError& error);
std::shared_ptr<const RuntimeModel> model() const;
bool loaded() const;
```

`probe_qbin_version()` and `check_version_compatible()` are also free
functions in the same namespace. Loading is read-only; a failed load does not
replace the previously loaded model. Keep the `RuntimeModel`/`MappedFile`
alive for the lifetime of any `ByteSpan` into it.

### Graph executor (`src/runtime/loader/executor.hpp`, `namespace qwan::runtime`)

- `ExecutorOptions` — `auto_register_builtins`, `parallel`, `threads`,
  `load_balance`, `split_waves`, `max_nodes_per_wave`, `stop_on_error`,
  `plan` (`PlanOptions`).
- `BuiltinKernels::register_all(KernelRegistry&)` and `op_names()`.
- `GraphExecutor`:
  - `init(std::shared_ptr<const RuntimeModel>, std::string& error)` builds
    schedule, tensor metadata, memory plan, and arena.
  - `load_model(path, load_options, error)`, `reload_model(...)`.
  - Input bindings: `bind_input(name_or_id, Tensor, error)`,
    `bind_input_tensor(tensor_id, Tensor, error)`,
    `bind_input_buffer(name_or_id, dtype, shape, data, bytes, error)`,
    `bind_input_owned(name_or_id, dtype, shape, std::vector<uint8_t> data, error)`.
  - Output bindings: `bind_output(name_or_id, Tensor, error)`,
    `bind_output_buffer(name_or_id, uint8_t* data, uint64_t bytes, error)`,
    `bind_output_owned(name_or_id, dtype, shape, error)`.
  - `clear_input_bindings()` / `clear_output_bindings()` / `clear_bindings()`.
  - `run(error)` or `run_with_bindings(map<tensor_id, Tensor>, error)`.
  - Result access: `output(name_or_id)`, `output_by_id(id)`,
    `copy_output(name_or_id, vector<uint8_t>&, error)`,
    `graph_input_ids()`, `graph_output_ids()`, `tensor_metadata(id, out)`.
  - Introspection: `kernels()`, `model()`, `plan()`, `schedule()`,
    `planner()`, `arena()`, `options()`, `set_options()`, `last_report()`.

Name lookup resolves model tensor name, then aliases (node name / `node:out`),
then decimal tensor id. Built-in kernels cover the neural IR ops in
[`docs/spec/neural-ir.md`](spec/neural-ir.md). The executor does not mutate
the mapped `.qbin`; owned buffers are allocated internally.

### Training (`src/train/`, `namespace qwan::train`)

`training_loop.hpp`:

- `ObjectiveKind` — `MLM` (0), `Causal` (1).
- `TrainerConfig` — objective, vocab size, `MLMConfig`/`CausalConfig`,
  shuffle/mask seed, epochs, batch size, max sequence length, shuffle/drop
  last, evaluate-each-epoch, log interval, early stopping
  (`early_stop_patience`, `early_stop_min_delta`), history retention,
  checkpoint intervals/path, `GradAccumConfig`, `OptimizerConfig`,
  `LRScheduleConfig`.
- `ModelHooks` — `forward(const TokenBatch&, vector<float>& logits)`,
  `backward(const vector<float>& grad_logits)`, optional
  `set_mode(bool training)`. Gradients are written into the bound
  parameters' `grad` arrays.
- `CheckpointHooks` — `save(const CheckpointState&, path, error*)`,
  `load(CheckpointState&, path, error*)`.
- `LogRecord` — step, epoch, loss, eval_loss, lr, valid_tokens, is_eval.
- `EpochStats` — epoch, steps, micro_batches, valid_tokens, mean_loss,
  eval_loss, has_eval, early_stopped.
- `Trainer(TrainerConfig, ModelHooks, vector<Parameter>&)` methods:
  `set_train_data(vector<vector<int32_t>>)`, `set_eval_data(...)`,
  `set_logger(...)`, `set_checkpoint_hooks(...)`, `train(error*)`,
  `train_epoch(epoch, out_stats*, error*)`, `evaluate(&loss, error*)`,
  `train_microbatch(batch, error*)`, `flush_gradients(&stepped, error*)`,
  `export_checkpoint()`, `import_checkpoint(state, error*)`,
  `save_checkpoint(path, error*)`, `resume_from_checkpoint(path, error*)`,
  plus accessors for step/epoch/history/optimizer/accumulator/scheduler and
  config. `validate_trainer_config()` validates configuration.

`checkpoint_bridge.hpp`:

- `CheckpointState` — `step`, `epoch`, `OptimizerConfig`,
  `vector<OptimizerParamState>`, `LRScheduleConfig`, `Parameter` values
  (gradients ignored), metadata string map.
- `CheckpointBridge` — deterministic qbin-v2-layout serialization with
  sections `256` Metadata, `257` Optimizer, `258` Schedule, `259` Parameters
  (payload version 1, CRC32C + CRC32, 64-byte alignment):
  `serialize(state, vector<uint8_t>&, error*)`,
  `deserialize(bytes, state, error*)`, `save_file(path, state, error*)`,
  `load_file(path, state, error*)`, and inner-payload helpers
  `serialize_section_payload` / `deserialize_section_payload`.

---

## Studio compiler bridge protocol

Source: `studio/src/compiler-bridge/protocol.ts` and `transport.ts`.
`PROTOCOL_VERSION = 1`. The wire protocol is line-oriented NDJSON and maps
onto server-sent events (`text/event-stream`); each frame is one JSON object
with a discriminating `type`.

### Client → bridge messages

| `type` | Fields |
| --- | --- |
| `compile-request` | `protocolVersion: 1`, `jobId`, `specSource` (≤ 4 MiB), `options: CompileOptions`, optional `submittedUnix` |
| `cancel` | `jobId`, optional `reason` |

`jobId` must match `^[A-Za-z0-9_.:-]{1,128}$`.

`CompileOptions` defaults and constraints:

| Field | Default | Constraint |
| --- | --- | --- |
| `modelName` | `"qwan-model"` | non-empty, ≤ 128 chars, no control chars |
| `quantization` | `"fp32"` | `fp32` \| `int8` \| `int4` |
| `alignment` | `64` | power of two, `64..65536` |
| `includeTokenizer` | `true` | boolean |
| `includeIndex` | `true` | boolean |
| `includePatterns` | `true` | boolean |
| `outputPath` | `"compiled/qwan-model.qbin"` | non-empty, ≤ 1024 chars, no control chars |
| `datasetPath` | omitted | optional non-empty string |
| `tokenizerPath` | omitted | optional non-empty string |
| `threads` | omitted | optional integer `1..4096` |

`defaultCompileOptions()` derives `compiled/<sanitized-modelName>.qbin` when
`modelName` is overridden without `outputPath`. `sanitizeModelName()` trims,
replaces unsafe characters with `-`, and truncates to 96 chars.

### Bridge → client messages

| `type` | Fields |
| --- | --- |
| `progress` | `jobId`, `stage`, `progress` (0..1), optional `message`, `seq`, `timestamp` |
| `diagnostic` | `jobId`, `diagnostic` (`severity`: `error`/`warning`/`info`, `code` ≤ 64, `message`, optional `file`, `line`, `column`/`col`) |
| `log` | `jobId`, `level` (`debug`/`info`/`warning`/`error`), `message`, optional `timestamp` |
| `result` | `jobId`, `status: "ok"`, `preview`, `backend`, `outputPath`, `size`, `sections`, `checksums`, `manifest`, `diagnostics`, optional `logs`, `previewLabel` |
| `error` | `jobId`, `error` (`code`, `message`, optional `diagnostics`, `retryable`, `detail`) |
| `canceled` | `jobId`, optional `reason` |

Progress stages include `queued`, `preflight`, `parse`, `lower`, `layout`,
`checksums`, `write`, `manifest`, `done`, `cancel`. Terminal server messages
are `result`, `error`, and `canceled` (`isTerminalServerMessage`).

`BuildChecksums` carries 8-hex-digit `fileCrc32c` and `fileCrc32` plus
optional `headerCrc32c`, `directoryCrc32c`, `footerCrc32c`.
`SectionSummary` carries `id` (0..65535), `kind` (0..255), `name`, `offset`,
`size`, `count`, `alignment` (power of two ≥ 64), `crc32c`, `crc32`,
`payloadVersion`, optional `flags`.
`BuildManifest` carries `format: "qbin-v2"`, `version`, `preview`,
`createdUnix`, `flags`, `featureBits`, `sectionCount` (must equal
`sections.length`), `fileSize`, `footerOffset`, `alignment`, `modelName`,
`quantization`, `includes` (`tokenizer`/`index`/`patterns`), `sections`,
optional `notes`.

Validators exported by `protocol.ts`: `validateDiagnostic`,
`validateCompileOptions`, `validateCompileRequest`, `validateProgressMessage`,
`validateDiagnosticMessage`, `validateLogMessage`, `validateSectionSummary`,
`validateChecksums`, `validateManifest`, `validateResultMessage`,
`validateErrorMessage`, `validateCancelMessage`, `validateCanceledMessage`,
`validateServerMessage`, `validateClientMessage`,
`parseServerMessageJson`, `isValidJobId`. All return `{ok: true, value}` or
`{ok: false, errors}`.

### Transports

`CompileTransport` interface: `id` (`http` | `stdio` | `preview`), `label`,
`preview` boolean, and `compile(request, handlers)` returning
`{promise, cancel(reason?)}`. `handlers` supplies `onProgress`,
`onDiagnostic`, optional `onLog`; the promise resolves to exactly one
`CompileOutcome`: `{kind: "result", result}`, `{kind: "error", error}`, or
`{kind: "canceled", reason?}`.

| Transport | Behavior |
| --- | --- |
| `LocalHttpTransport` (`http`) | `POST /api/compile` (configurable endpoint) with `Content-Type: application/json` and `Accept: application/x-ndjson, text/event-stream, application/json`. Streams NDJSON or SSE frames; handles single JSON responses, inactivity timeout (default 120 s, `0` disables), best-effort cancel POST to `${endpoint}/cancel`, HTTP error codes (`HTTP_<status>`), network errors, and incomplete streams (`INCOMPLETE_STREAM`). |
| `StdioBridgeTransport` (`stdio`) | WebSocket NDJSON framing to a local stdio bridge daemon (default `ws://127.0.0.1:8765/stdio` or same-host `/api/stdio`). Sends the compile request line, streams frames, sends a `cancel` line on cancel, resolves `TIMEOUT`/`CONNECTION_CLOSED`/`NETWORK_ERROR` fail-safe. |
| `InProcessPreviewTransport` (`preview`) | Deterministic client-side preflight + synthetic manifest for UI preview. Never runs the native compiler and always sets `preview: true`, `backend: "in-process-preview"`, a clear `previewLabel`, and `PREVIEW001`/`PREVIEW_ONLY` diagnostics. Reports `PREFLIGHT_FAILED` when client-side preflight has errors. |

`createTransport(kind, options)` constructs a transport; `TRANSPORT_IDS` and
`isTransportId()` expose the supported ids. `LocalHttpTransport` and
`StdioBridgeTransport` validate requests first (`INVALID_REQUEST` on
protocol errors) and never report `preview: false` on the preview transport.
Checksum helpers `crc32cBytes`, `crc32Bytes`, `crc32cHex`, and `crc32Hex` are
exported from `transport.ts`.

See [Projects guide](guides/projects.md#studio) and the
[CLI reference](cli-reference.md#qwan-studio) for how `qwan studio --bridge`
selects a transport.

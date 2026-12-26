# Run 2 A25 — `qwan serve` HTTP API server

## Scope and constraints

All implementation lives under `cli/src/commands/serve/`; this report is the only
file written outside that package. The package is Python 3.10+, standard-library
HTTP/runtime code, with optional Textual + Rich for the live request-log TUI and
Rich snapshot fallback. It performs no network-hosted inference and no build,
test, lint, or git commands were run during delivery (per swarm rules).

## Files shipped

| File | Responsibility |
| --- | --- |
| `cli/src/commands/serve/__init__.py` | Public package exports and `__version__ = "2.0.0"`. |
| `cli/src/commands/serve/config.py` | `ServeConfig`, `CORSConfig`, `RateLimitConfig`, `ConfigError`; JSON/TOML file, `QWAN_SERVE_*` env, and CLI layering; aliases (`model`/`bank`, `auth_token`/`token`/`api_token`); secret redaction. |
| `cli/src/commands/serve/metrics.py` | Thread-safe counters/gauges/histogram and Prometheus 0.0.4 text exposition (`Metrics`). |
| `cli/src/commands/serve/logstore.py` | Bounded thread-safe request log ring buffer (`RequestLogStore`, `RequestLogEntry`), filtering/snapshots, plain and JSONL formatting, atomic JSONL export. |
| `cli/src/commands/serve/rate_limit.py` | Per-client token-bucket rate limiter (`RateLimiter`, `RateLimitDecision`) with `X-RateLimit-*` and `Retry-After` headers. |
| `cli/src/commands/serve/tokenizer.py` | Deterministic v2 byte/special tokenizer fallback (`ByteTokenizer`) with 12 specials, byte tokens 12..267, normalization, special parsing, BOS/EOS, truncation, encode/decode. |
| `cli/src/commands/serve/adapters.py` | `BaseRuntimeAdapter`, `LocalRuntimeAdapter`, `CommandRuntimeAdapter`, module adapter wrapper/factory; `.qbin` v2 structural inspection (magic, header, footer, CRC32C, directory/sections). |
| `cli/src/commands/serve/openapi.py` | OpenAPI 3.0.3 document builder, JSON renderer, and atomic exporter covering every route and schema. |
| `cli/src/commands/serve/output.py` | `OutputWriter` for plain-text or JSON-lines events/requests on stdout and optional JSONL file. |
| `cli/src/commands/serve/app.py` | HTTP-agnostic `ServeApplication`: routing, auth, CORS, rate limiting, request validation, adapter normalization, metrics, log-store recording, graceful idle helper. |
| `cli/src/commands/serve/server.py` | `ServeRequestHandler`, `ServeHTTPServer` (bounded `ThreadPoolExecutor`), `ServeController`, signal handling and graceful shutdown, `run_serve`. |
| `cli/src/commands/serve/tui.py` | Optional Textual live request-log app (`ServeLogApp`), Rich table snapshot helper, and lazy fallback when Textual is absent. |
| `cli/src/commands/serve/cli.py` | `argparse` command (`qwan serve`), config resolution, OpenAPI export (`--openapi PATH` / `-`), `main()`/`run()` entry points. |
| `docs/swarm/A25-report.md` | This report. |

## Routes and contracts

All routes return JSON by default, with `text/plain` for `GET /health`,
`/v1/models`, `/v1/info` when requested via `Accept: text/plain` or
`?format=plain`. Errors use `{"error": {"code", "message", "type", "request_id",
"details"?}}` (or a plain error line). Every response carries `X-Request-Id`.
Content-Length bodies are required; transfer-encoded bodies are rejected with
`400`. Request bodies are bounded by `max_body_bytes`; query/text lengths by
`max_input_chars`.

- `GET /health` — status (`ok`/`degraded`), version, uptime, adapter, workers,
  model availability summary, request gauges.
- `GET /v1/models` — OpenAI-style model list wrapping the adapter model info.
- `GET /v1/info` — secret-free runtime config, capabilities, routes, auth/CORS
  /rate-limit summary, metrics snapshot, request-log stats.
- `GET /metrics` — Prometheus text exposition (`qwan_up`, request counters/
  histogram, generation/compile/tokenize counters, rate-limit/auth/adapter
  error counters).
- `GET /openapi.json` — live OpenAPI 3.0.3 document (token never included;
  auth requirement advertised via `x-qwan-auth-required`).
- `POST /v1/generate` — accepts `query`/`prompt`/`input` or `messages`,
  optional `model`, `max_tokens` (1..8192), `options`. Adapter result must be
  exactly `proof` (status `certified`) or `abstention` (status `abstained`,
  structured `reason`/`code`/`message`); free-form unproved answers are rejected.
- `POST /v1/compile` — accepts `source`/`qms`, optional `filename`, `options`,
  or local `path` only when `allow_local_paths` is enabled. Returns compile
  status, artifact (may be null), diagnostics, warnings, source digest/length.
- `POST /v1/tokenize` — accepts `text`/`input`, `mode` (`unigram`, `bpe`,
  `bytes`, `raw`), `parse_special`, `add_bos`, `add_eos`, `raw_bytes`,
  `max_tokens`; returns `token_ids`/`ids`, `tokens`, `pieces`, `count`, mode
  and fallback metadata.
- `OPTIONS *` — unauthenticated CORS preflight returning `204` with CORS headers
  when origin is allowed.

Policy order for non-OPTIONS requests: rate limit → token auth → dispatch.
Auth accepts `Authorization: Bearer <token>` or `X-API-Key: <token>` using
constant-time comparison. CORS supports exact origins, wildcard origin patterns,
credential restrictions, configured methods/headers, and can be disabled.
Malformed paths/trailing slashes are canonicalized for route matching; unknown
routes return `404`; wrong methods return `405` with `Allow`.

## Configuration and CLI

Layering (lowest to highest): defaults → `--config PATH` (JSON, or TOML on
Python 3.11+) → `QWAN_SERVE_*` environment → explicit CLI flags.

Key CLI flags: `--host`, `--port` (0 chooses a free port), `--model`/`--bank`,
`--model-name`, `--workers`, `--cors-origin` (repeatable), `--no-cors`,
`--cors-methods`, `--cors-headers`, `--token`/`--api-token`, `--no-auth`,
`--rate-limit`, `--rate-window`, `--rate-burst`, `--no-rate-limit`, `--adapter`,
`--adapter-command`, `--compile-command`, `--adapter-timeout`,
`--max-body-bytes`, `--max-input-chars`, `--shutdown-timeout`,
`--log-store-size`, `--log-format`, `--json`, `--plain`, `--log-file`,
`--tui`/`--no-tui`, `--allow-local-paths`, `--openapi`/`--export-openapi`
(`-` prints to stdout), `--version`.

Environment variables mirror the config: `QWAN_SERVE_HOST`, `_PORT`, `_MODEL`,
`_BANK`, `_MODEL_NAME`, `_WORKERS`, `_CORS_ORIGINS`, `_TOKEN`/`_AUTH_TOKEN`,
`_RATE_LIMIT`, `_RATE_WINDOW`, `_RATE_BURST`, `_RATE_LIMIT_ENABLED`,
`_ADAPTER`, `_ADAPTER_COMMAND`, `_COMPILE_COMMAND`, `_MAX_BODY_BYTES`,
`_MAX_INPUT_CHARS`, `_LOG_FORMAT`, `_LOG_FILE`, `_TUI`, `_ALLOW_LOCAL_PATHS`.
Validation rejects conflicting aliases, invalid bounds, wildcard CORS with
credentials, and unknown config keys.

## Runtime adapters

- `LocalRuntimeAdapter` (default, `--adapter local`): inspects a configured
  `.qbin` v2 artifact locally, tokenizes with `ByteTokenizer`, and returns:
  - generate: formal structured abstention (`runtime_unavailable`, or
    `no_model_configured`/`model_unavailable` when applicable); never fabricates
    an answer or proof.
  - compile: explicit `status: "stub"`, `stub: true`, `compiled: false`,
    `artifact.produced: false` after source-shape prechecks, SHA-256 digest,
    and diagnostics. It does not claim to have run the native compiler.
  - tokenize: deterministic local byte/special tokenizer with fallback metadata.
- `CommandRuntimeAdapter` (`--adapter-command`, `--compile-command`,
  `--adapter command:<cmd>`): executes a local command directly (no shell),
  substitutes `{operation}`/`{model}` or appends operation, sends one JSON
  request on stdin, reads JSON from stdout (allows a final JSON line after
  diagnostics), enforces timeout, and maps failures to structured 502/503/504
  adapter errors.
- Module adapter (`--adapter module:factory`): imports a local Python factory
  accepting `(config)` or no args (or a `create_adapter`/`Adapter` symbol),
  normalizes object methods through `_ExternalAdapterWrapper`, and falls back
  to local compile/tokenize when omitted.
- Existing adapters are still normalized by the application layer, so any
  adapter returning malformed responses produces a `502 adapter_invalid_response`
  rather than leaking invalid output.

## Server lifecycle, logging, and TUI

`ServeHTTPServer` uses `ThreadingHTTPServer` with a bounded worker executor
(`workers`), rejects new requests once stopping, and closes connections safely.
`ServeController` runs `serve_forever` in a background thread and `stop()`
sets the stop flag, shuts down the loop, waits up to `shutdown_timeout` for
in-flight requests to drain, closes the server/executor, and closes the
application (adapter + output). `run_serve` installs `SIGINT`/`SIGTERM` handlers
on the main thread, restores previous handlers on exit, and emits startup,
stopping, and stopped events.

Console output supports `--plain` and `--json` (newline-delimited JSON objects)
and optional `--log-file` JSONL for both events and requests. The bounded
`RequestLogStore` records method, path, query, route, status, duration, client,
byte counts, outcome, error, user-agent, rate-limit flag, model, and timestamp;
it supports seq/status/outcome/search filtering, stats, plain formatting, and
atomic JSONL export.

When `--tui` is requested, Textual is available, and stdout is a TTY,
`ServeLogApp` runs a live filterable request table with pause, clear, refresh,
export, and quit bindings, showing server config/stats in the header. If
Textual is unavailable or stdout is not a TTY, the server continues in
plain/JSON console mode. `render_log_table_rich` provides a Rich one-shot
snapshot/report fallback. Request logging and TUI access are thread-safe.

## Open items / notes

- Native proof-producing inference is not bundled in `qwan serve`: the local
  adapter deliberately abstains for generation until a backend is attached via
  `--adapter-command`/`--compile-command` or a module adapter. This is the
  intended safe contract, not a hidden stub answer.
- The local compile adapter is intentionally an explicit deterministic stub;
  real compilation requires attaching a local compile adapter/command.
- No compile/build/run/test/lint/git validation was performed, per the Run 2
  swarm instruction for this task. Type annotations and imports were reviewed
  statically; integration with any surrounding CLI dispatcher outside
  `cli/src/commands/serve/` remains for the integrator.

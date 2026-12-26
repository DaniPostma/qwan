# Serving Guide

`qwan serve` exposes a local QWAN model bank over an HTTP API for local tools
and scripts. It is a loopback-oriented local wrapper: no hosted service, no
external AI provider, no model downloads, and no telemetry.

> **Status.** The Run 2 serve implementation in `cli/src/commands/serve/`
> provides configuration (`config.py`), CLI parsing (`cli.py`), the
> standard-library threaded HTTP launcher (`server.py`), routing/application
> layer (`app.py`), adapters (`adapters.py`), tokenizer fallback, metrics,
> request log, rate limiter, optional TUI, and OpenAPI generator. The swarm
> did not run the server or test these modules, and the top-level `qwan`
> console entry point (`cli/src/qwan_cli/`) is still pending. The routes,
> request shapes, and policies below are the implementation-backed contract;
> verify against your installed build and `GET /openapi.json`. The full
> reference is in [API reference: HTTP API](../api-reference.md#http-api).

## Quick start

```sh
qwan serve out/model.qbin --host 127.0.0.1 --port 8080
```

A serve configuration can also come from a flat JSON/TOML file (`--config`)
or `QWAN_SERVE_*` environment variables; explicit arguments win. The server
does not download models or call external services. It logs a
`serve_started` event with the actual URL/port (`--log-format json` for
machine-readable output), and Ctrl+C/SIGTERM drains in-flight requests up to
`shutdown_timeout`.

With the server running, test the local endpoints:

```sh
curl -s http://127.0.0.1:8080/health
curl -s http://127.0.0.1:8080/v1/models
curl -s http://127.0.0.1:8080/openapi.json
curl -s http://127.0.0.1:8080/v1/generate \
  -H 'Content-Type: application/json' \
  -d '{"query":"Hello","max_tokens":64}'
```

If `auth_token` is configured (`QWAN_SERVE_TOKEN` /
`QWAN_SERVE_AUTH_TOKEN`, config, or `--token` / `--api-token`), send either
`Authorization: Bearer <token>` or `X-API-Key: <token>`. The token is a local
shared guard, not a multi-user account system. It is never returned by the
API or included in configuration dumps.

## Configuration

Canonical fields come from `ServeConfig` in
`cli/src/commands/serve/config.py`. Aliases accepted there:

- `model` and `bank` are aliases for the local `.qbin` path.
- `token` and `auth_token` are aliases for the shared bearer token.
- `api_token`, `cors_origins`, and `rate_limiting` are accepted mapping keys
  when loading JSON/TOML or environment configuration.

| Key / option | Default | Description |
| --- | --- | --- |
| `model` / `bank` | none | Local `.qbin` v2 artifact to make available. |
| `model_name` | stem of model path or `qwan` | Public model ID; also accepts `qwan`. |
| `host` | `127.0.0.1` | Bind address. Non-loopback binds expose the API to the network. |
| `port` | `8080` | Listen port (`0..65535`). `0` is validated by config; the launcher may use it for an ephemeral port. |
| `workers` | `4` | Worker hint, validated `1..512`. |
| `auth_token` / `token` | none | Optional shared token for bearer / `X-API-Key` auth. |
| `cors.origins` | `["*"]` | Allowed CORS origins. Empty disables CORS; `["*"]` cannot combine with `allow_credentials`. |
| `cors.allow_methods` | `GET, POST, OPTIONS` | Advertised CORS methods. |
| `cors.allow_headers` | `Authorization, Content-Type, X-API-Key, X-Request-Id` | Advertised CORS request headers. |
| `cors.expose_headers` | request ID / rate-limit headers | Advertised CORS response headers. |
| `cors.allow_credentials` | `false` | CORS credentials flag. |
| `cors.max_age` | `600` | CORS preflight cache seconds. |
| `rate_limit.enabled` | `true` | Enable per-client token-bucket rate limiting. |
| `rate_limit.limit` | `120` | Requests per window. |
| `rate_limit.window_seconds` | `60.0` | Window duration. |
| `rate_limit.burst` | same as `limit` | Token-bucket capacity. |
| `max_body_bytes` | `1048576` | Maximum request body size (`>= 1`). |
| `max_input_chars` | `65536` | Maximum query/text input length (`>= 1`). |
| `adapter` | `local` | Runtime/compiler adapter: `local`, `command`, `command:<cmd>`, or `module:factory`. |
| `adapter_command` | none | Local executable used for adapter operations (JSON on stdin/stdout). |
| `compile_command` | none | Optional separate executable for `compile` operations. |
| `adapter_timeout` | `60.0` | Adapter subprocess timeout in seconds. |
| `shutdown_timeout` | `10.0` | Graceful shutdown wait (`>= 0`). |
| `log_format` | `plain` | Console event format: `plain` or `json`. |
| `log_file` | none | Append JSONL request/event log to this local path. |
| `log_store_size` | `2000` | In-memory request log entries for `/v1/info`. |
| `allow_local_paths` | `false` | Allow `/v1/compile` to read a local `path` supplied by a client. |
| `trust_proxy_headers` | `false` | Use `X-Forwarded-For` for client identity/rate limiting. |
| `tui` | `false` | Serve TUI mode flag. |

The CLI parser in `cli.py` exposes `--config`, `--host`, `--port`,
`--model`/`--bank`, `--model-name`, `--workers`, `--cors-origin`, `--no-cors`,
`--cors-methods`, `--cors-headers`, `--token`/`--api-token`, `--no-auth`,
`--rate-limit`, `--rate-window`, `--rate-burst`, `--no-rate-limit`,
`--adapter`, `--adapter-command`, `--compile-command`, `--adapter-timeout`,
`--max-body-bytes`, `--max-input-chars`, `--shutdown-timeout`,
`--log-store-size`, `--log-format`, `--json`, `--plain`, `--log-file`,
`--tui`/`--no-tui`, `--allow-local-paths`, `--openapi`/`--export-openapi`,
and `--version`. A `--config` file is a flat `ServeConfig` mapping (not the
global TOML `[serve]` table); `api_token`, `cors_origins`, and `rate_limiting`
are accepted as aliases.

Environment variables (`QWAN_SERVE_*`) accepted by `config_from_env`:
`QWAN_SERVE_HOST`, `QWAN_SERVE_PORT`, `QWAN_SERVE_MODEL`,
`QWAN_SERVE_BANK`, `QWAN_SERVE_MODEL_NAME`, `QWAN_SERVE_WORKERS`,
`QWAN_SERVE_CORS_ORIGINS`, `QWAN_SERVE_TOKEN`, `QWAN_SERVE_AUTH_TOKEN`,
`QWAN_SERVE_RATE_LIMIT`, `QWAN_SERVE_RATE_WINDOW`,
`QWAN_SERVE_RATE_BURST`, `QWAN_SERVE_RATE_LIMIT_ENABLED`,
`QWAN_SERVE_ADAPTER`, `QWAN_SERVE_ADAPTER_COMMAND`,
`QWAN_SERVE_COMPILE_COMMAND`, `QWAN_SERVE_MAX_BODY_BYTES`,
`QWAN_SERVE_MAX_INPUT_CHARS`, `QWAN_SERVE_LOG_FORMAT`,
`QWAN_SERVE_LOG_FILE`, `QWAN_SERVE_TUI`, and
`QWAN_SERVE_ALLOW_LOCAL_PATHS`.

## HTTP API summary

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/health` | Liveness/readiness, uptime, adapter name, model availability. JSON or `text/plain`. |
| `GET` | `/v1/models` | List the local model descriptor (OpenAI-style list envelope). |
| `GET` | `/v1/info` | Secret-free server/config/route/rate-limit/metrics/log statistics. |
| `GET` | `/metrics` | Prometheus text exposition (`qwan-serve` metrics). |
| `GET` | `/openapi.json` | Generated OpenAPI 3.0.3 document for this server. |
| `POST` | `/v1/generate` | Run the configured runtime adapter; returns a certified proof or a formal abstention. |
| `POST` | `/v1/compile` | Pass `.qms` source to the configured compile adapter; the bundled local adapter returns `status: "stub"` and `artifact.produced: false`. |
| `POST` | `/v1/tokenize` | Tokenize text with the configured tokenizer or the deterministic byte fallback. |

`OPTIONS` is handled as CORS preflight (`204`). Unknown routes return `404`;
wrong methods return `405` with an `Allow` header. The server does not expose
`/v1/chat/completions`, `/v1/embeddings`, or `/v1/retrieve` in this contract.
The full schemas, error format, and request/response examples are in
[API reference: HTTP API](../api-reference.md#http-api).

### Bundled local adapter behavior

The default `local` adapter is deliberately honest:

- `GET /health`, `/v1/models`, and `/v1/info` inspect the configured `.qbin`
  header/footer/directory locally and report availability/validity/errors.
- `POST /v1/generate` returns `status: "certified"` only when an adapter
  returns a proof; otherwise it returns `status: "abstained"` with a
  structured `abstention` (for example `runtime_unavailable` because no native
  runtime executor is attached). It never fabricates an answer.
- `POST /v1/compile` with the bundled adapter returns `status: "stub"`,
  `stub: true`, `compiled: false`, a source SHA-256, and diagnostics; it does
  not invoke the native compiler.
- `POST /v1/tokenize` uses the fixed v2 byte fallback (12 specials plus bytes
  268-token layout) and sets `fallback: true` when a requested `unigram`/`bpe`
  mode falls back to bytes.

To run a real local runtime or compiler, configure `--adapter-command`,
`--compile-command`, or a local Python `module:factory`. Adapter commands run
without a shell, receive request JSON on stdin, and must print one JSON object
on stdout. An adapter module/factory implements methods such as `generate`,
`compile`, `tokenize`, `model_info`, and optional `close`.

## Binding, security, and privacy

- **Loopback default:** `127.0.0.1` is the default host. Binding `0.0.0.0` or
  a LAN address exposes the model to your network; do so only on trusted
  networks with a firewall and `auth_token`.
- **Local-only auth:** bearer / `X-API-Key` tokens use constant-time
  comparison. This is a shared local token, not accounts, roles, or TLS. Put
  a reverse proxy in front for non-loopback deployments that need TLS/real
  authentication.
- **Rate limiting and CORS:** the default token bucket is 120 requests per
  60 s per client identity. CORS defaults to `*` with credentials disabled.
  Tighten `cors.origins` for browser deployments.
- **No external AI:** the server does not contact upstream inference
  services, model hubs, or telemetry collectors. Adapter commands/modules are
  local code you configure.
- **Request logs:** access/request logs store method, path, status, duration,
  bytes, outcome, client identity, and error text; request bodies and prompts
  are not stored. `/v1/info` exposes aggregate metrics and request-log
  statistics only.
- **Read-only model:** requests never modify the loaded `.qbin`; compile
  requests are handled by an adapter and may write only where that local
  adapter writes. `allow_local_paths` is off by default.

## Running alongside the CLI

You can run `qwan serve` on a loopback port and point local scripts at it
while using `qwan inspect`/`qwan bench` separately. For benchmarking the same
binary locally, see [Benchmarking](benchmarking.md); for one-off terminal chat
use [Chat](chat.md).

## Next steps

- [API reference](../api-reference.md#http-api) — full route/request/response
  contract and adapter interfaces.
- [Inspecting](inspecting.md) — inspect the bank the server loads.
- [Configuration](config.md) — layered CLI configuration.
- [Troubleshooting](troubleshooting.md) — port binding, model load, timeout
  issues.

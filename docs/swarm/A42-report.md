# A42 — Product Documentation (Run 2)

## Scope delivered

Complete cross-linked product documentation tree under `docs/`, excluding the
owned Run 1 specs (`docs/spec/`), shared swarm records (`docs/swarm/` other
than this report), and docs assets (`docs/assets/`). Existing
`docs/ARCHITECTURE.md`, `DEPENDENCY.md`, `STRUCTURE.md`, and `docs/ROADMAP.md`
were left untouched as Run 1/integration records.

### Top-level pages

- `docs/index.md` — documentation hub and reading paths.
- `docs/getting-started.md` — first project, compile, train, chat, serve, studio.
- `docs/installation.md` — CLI/native install, packaging, verification.
- `docs/cli-reference.md` — command/flag reference, environment variables,
  exit codes, native engine executables, maintenance notes.
- `docs/api-reference.md` — HTTP API, Python adapter protocols, C++ `libqwan`
  interfaces, Studio compiler bridge protocol v1.
- `docs/faq.md`, `docs/comparisons.md`, `docs/migration-guide.md`,
  `docs/qbin-v2-overview.md`.

### Guides

- `docs/guides/projects.md`, `compiling.md`, `training.md`, `chat.md`,
  `serving.md`, `benchmarking.md`, `publishing.md`, `inspecting.md`,
  `config.md`, `plugins.md`, `troubleshooting.md`.

### Architecture

- `docs/architecture/overview.md` — product architecture, module map, data
  flows, invariants, and links to the untouched engine notes/specs.

## Contract details reconciled

- **Serving/HTTP:** `docs/guides/serving.md`, `docs/api-reference.md`, and the
  `qwan serve` section of `docs/cli-reference.md` were reconciled against the
  landed `cli/src/commands/serve/` source:
  - routes are `GET /health`, `GET /v1/models`, `GET /v1/info`, `GET /metrics`,
    `GET /openapi.json`, `POST /v1/generate`, `POST /v1/compile`,
    `POST /v1/tokenize`, plus `OPTIONS` preflight (no `/v1/chat/completions`,
    `/v1/completions`, `/v1/embeddings`, or `/v1/retrieve`, and no streaming);
  - defaults come from `ServeConfig`: host `127.0.0.1`, port `8080`, workers
    `4`, CORS `["*"]`, rate limit `120/60s`, max body `1048576`, max input
    chars `65536`, adapter `local`;
  - shared auth is `auth_token`/`token` (`--token`/`--api-token`,
    `QWAN_SERVE_TOKEN`/`QWAN_SERVE_AUTH_TOKEN`, bearer or `X-API-Key`), not
    `--api-key`/`QWAN_API_KEY`;
  - CLI options now match `cli/src/commands/serve/cli.py` (`--config`,
    `--host`, `--port`, `--model`/`--bank`, `--model-name`, `--workers`, CORS
    group, auth group, rate-limit group, adapter group, limits/shutdown,
    logging/TUI, `--allow-local-paths`, `--openapi`, `--version`);
  - the bundled `local` adapter inspects `.qbin`, uses the deterministic byte
    tokenizer fallback, formally abstains on `/v1/generate`, and returns a
    `stub` result with `artifact.produced: false` on `/v1/compile`.
- **Configuration:** `docs/guides/config.md` distinguishes the global TOML
  `[serve]` schema (`host`, `port=8080`, `workers`, `max_connections`,
  `cors_origins`, `request_timeout`) from `qwan serve --config`'s flat
  `ServeConfig` mapping, and documents `QWAN_SERVE_*` token/env overrides.
- **Troubleshooting/FAQ/comparisons/plugins/architecture:** stale
  `/v1/retrieve`, `/v1/chat/completions`, `--api-key`, `QWAN_API_KEY`,
  `--port 8000`, `--request-timeout`, and port-500/422 assumptions were
  replaced with the actual routes, statuses (`401`, `403`, `404`, `413`, `429`,
  `502`, `504`), flags, and env names.
- **C++ namespaces:** container headers under `include/qbin/` use
  `namespace qbin`; loader/executor use `qwan::runtime`; trainer/checkpoint use
  `qwan::train`. Fixed the `qbin::runtime::Loader` typo.
- **Minor fixes:** `Olla` → `Ollama` in comparisons and `transfer.ts` →
  `transport.ts` in plugins.

## Honesty / verification status

- No build, compile, run, test, lint, or git command was performed by A42.
- Run 1 engine and Run 2 CLI/packaging sources were authored without being
  compiled/run/tested by the swarm; docs state this where relevant.
- `docs/spec/cli-*.md` (A01) and the top-level `cli/src/qwan_cli/` entry
  package (A44) were not present when this report was written. The serve
  modules (`config.py`, `cli.py`, `server.py`, `app.py`, `adapters.py`,
  OpenAPI/metrics/tokenizer/logstore/rate-limit) were present and used as the
  contract source for the serve docs, but were not executed.
- CLI reference entries for commands whose implementation/spec was still
  landing remain documented-contract descriptions and should be regenerated
  or checked against `--help` and `docs/spec/cli-*.md` after integration.
- Markdown links/anchors were manually reviewed; no automated docs checker
  was run due to the no-check/no-lint rule.

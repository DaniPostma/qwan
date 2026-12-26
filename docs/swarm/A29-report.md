# A29 Report — Run 3: Scraper Framework

Owner: A29 (Run 3). Owned paths written: `src/scrape/framework/` and this
report only. This Run 3 report replaces the earlier Run 2 `pack`/`unpack`
report for A29.

No compile, build, run, test, check, lint, or git command was executed for this
pass. Verification was limited to file inspection and manual static review.
See "Verification limitations" below. No TODO/FIXME placeholders or stubs
remain.

## Architecture summary

The framework is a dependency-free C++17 crawler core under namespace
`qwan::scrape`. It is source-agnostic: it has no site names, source-specific
URLs, embedded HTTP stack, HTML parser, or corpus writer. Responsibilities are
split at explicit integration boundaries:

- **Framework (this deliverable)**: source adapter plugin API, generic
  `sitemap` / `feed` / `link_list` / `html` adapters, URL parsing and
  canonicalization, scope/filter rules, seen-store deduplication, frontier and
  host scheduler, robots.txt parser/cache and fetch orchestration, concurrency
  and per-host rate limits, retries/backoff with jitter and `Retry-After`,
  deterministic checkpoints/resume, structured events/stats, cancellation, and
  an async runner loop.
- **A30 (fetch/parse)**: implements `FetchClient` (asynchronous HTTP(S) fetch)
  and optionally `HtmlLinkParser`. The framework never performs network I/O
  itself; the engine emits `FetchRequest` values and consumes `FetchResponse`
  values.
- **A31 (pipeline)**: implements/adapts `DocumentSink` to receive
  `FetchedDocument` values (URL, status, headers, content type, body, depth,
  content hash) for cleaning, chunking, dedup, quality, and corpus output.

The engine is a deterministic state machine: callers drive it with
`poll_dispatch(now)` and `complete_task(task, response, now)`. `CrawlerRunner`
is the ready-made event loop that drives the engine with futures returned by a
`FetchClient`, injected `Clock`/`Sleeper`, and optional cancellation token.
Because time, randomness, sleeps, fetch results, and parser results are all
injected, tests can replay the entire crawl deterministically with fake
implementations.

## Shipped files

| File | Contents |
| --- | --- |
| `types.hpp` | Core value types: `TimeMs`, `TaskKind`, `HttpHeader`, `FetchRequest`, `FetchResponse`, `CrawlTask`, `FetchedDocument`, string helpers. |
| `json.hpp/.cpp` | In-tree minimal JSON DOM/parser/serializer (no third-party JSON dependency) used for config, checkpoints, adapter cursors, and stats. |
| `clock.hpp/.cpp` | Injectable `Clock`/`SystemClock`/`FakeClock`, `Rng`/`SplitMix64Rng` with checkpointable state, `CancellationSource`/`CancellationToken`, `Sleeper`/`RealSleeper`/`FakeSleeper`, UTC timestamp formatting. |
| `url.hpp/.cpp` | RFC 3986-style URL parsing, normalization/canonicalization, relative resolution, origin/host keys, path+query extraction, stable FNV-1a 64-bit hash, percent encoding. |
| `robots.hpp/.cpp` | RFC 9309-style robots.txt parser (groups, Allow/Disallow, `*`/`$` wildcards, Crawl-delay, Sitemap), evaluator, and origin-keyed cache. |
| `scope.hpp/.cpp` | `ScopeRules` / `ScopeMatcher`: host allow lists and seed-host restriction, wildcard hosts/subdomains, schemes, path prefixes, glob allow/deny patterns, denied extensions/query params, query toggle, depth and URL-length limits, offsite redirect option, JSON round-trip. |
| `config.hpp/.cpp` | `RateLimitConfig`, `RetryPolicy` (exponential backoff, jitter, Retry-After), `CrawlLimits`, `CheckpointConfig`, `CrawlerConfig`, validation, JSON load/save. |
| `frontier.hpp/.cpp` | `SeenStore` with per-URL state/depth/attempts/timestamps/reason and JSON persistence, `HostScheduler` (per-host rate slot, crawl-delay, concurrency, request counts), `Frontier` priority/sequence-ready queue with extraction and checkpoint sorting. |
| `stats.hpp/.cpp` | Structured `CrawlEvent` and `CrawlStats` (global + per-source + status counts), observer `EventBus`, `StatsCollector`, stats JSON. |
| `fetch.hpp` | Integration interfaces: `FetchClient`, `SyncFetchClient` wrapper, `DocumentSink`, `CallbackDocumentSink`, `HtmlLinkParser`. |
| `checkpoint.hpp/.cpp` | `CrawlCheckpoint` model and JSON serialization; atomic file save (temp file + fsync + rename) and load. |
| `adapters.hpp/.cpp` | `SourceAdapter` interface, `AdapterServices`, `AdapterSeed`/`AdapterLink`/`AdapterOutput`, built-in generic adapters, `AdapterRegistry` with built-in registration, XML/entity/text helpers. |
| `crawl.hpp/.cpp` | `CrawlerEngine` state machine, `CrawlerRunner` async loop, all scheduling/retry/robots/redirect/limit/checkpoint logic. |
| `framework.hpp` | Umbrella header including all public framework headers. |

## Public API overview

### Source adapters

`SourceAdapter` is the plugin interface. A custom adapter implements:

- `kind()` — stable registry key;
- `configure(json, error)` — validate adapter-specific config;
- `seeds()` — initial `AdapterSeed{url, kind, priority, depth}` entries;
- `entry_kind()`;
- `on_response(response, task, AdapterOutput*, error)` — inspect a successful
  response and emit `AdapterLink{url, kind, priority}` candidates (URLs may be
  relative to the response's final URL and are resolved by the engine);
- optional `save_cursor()` / `load_cursor()` for checkpoint persistence;
- optional `is_document_kind(kind)` to mark which task kinds should be handed
  to the `DocumentSink`;
- optional `bind_services()` and `flush()` hooks.

`AdapterRegistry` maps kind names to factories. `AdapterRegistry::builtins()`
preloads four source-agnostic adapters:

| Kind | Config keys | Behavior |
| --- | --- | --- |
| `sitemap` | `sitemaps` (alias `urls`), `follow_sitemap_index` (default true), `max_child_sitemaps` (0 = unlimited), `plain_text` (default true) | Parses `<urlset><url><loc>` and `<sitemapindex>` nested sitemaps; falls back to one-URL-per-line plain text; emits Page links or nested Sitemap tasks. |
| `feed` | `feeds` (alias `urls`), `follow_pagination` (default true) | Parses RSS 2.0 and Atom feed XML; emits entry links and optional `rel="next"` pagination links. |
| `link_list` | `urls` (alias `links`), `file` (newline-delimited file path) | Seeds a user-provided URL list directly as Page tasks; records processed count/last URL cursor. |
| `html` | `seeds` (aliases `start_urls`, `urls`) | Follows links from HTML pages using the injected A30 `HtmlLinkParser`, or a small built-in `<a>`/`<area>`/`<link>` href scanner when no parser is supplied. Skips fragments, `javascript:`, and `mailto:`. |

Adapters can also be supplied directly to the engine through
`CrawlerEngine::add_source(id, unique_ptr<SourceAdapter>, scope, error)`.

### Engine

`CrawlerEngine` public surface:

- Construction/lifecycle: `CrawlerEngine(config, clock, rng)`, `start(error)`,
  `done()`, `limit_reached()`, `cancelled()`, `cancel()`, `cancel_token()`,
  `finalize(now)`.
- Source setup: `add_source`, `add_source_json`, `add_sources_json`,
  `source_ids`, `set_global_scope`, `set_url_normalize_options`.
- Service wiring: `set_services`, `set_html_parser`, `set_document_sink`,
  `add_observer`, `remove_observer`, `events()`.
- Deterministic driving: `poll_dispatch(now)`,
  `complete_task(task, response, now)`, `make_fetch_request(task)`,
  `next_wake_ms()`.
- Checkpoints: `snapshot(now)`, `restore_checkpoint(cp, error)`,
  `save_checkpoint(path, error)`, `load_checkpoint(path, error)`.
- Inspection: `stats()`, `stats_json()`, `seen()`, `frontier()`,
  `frontier_size()`, `in_flight_count()`.

Source JSON shape:

```json
{
  "id": "docs-sitemap",
  "kind": "sitemap",
  "enabled": true,
  "config": { "sitemaps": ["https://example.org/sitemap.xml"] },
  "scope": {
    "restrict_to_seed_hosts": true,
    "allowed_hosts": ["example.org"],
    "deny_path_prefixes": ["/private/"],
    "max_depth": 4
  }
}
```

`add_sources_json` accepts either a JSON array of source objects or an object
containing a `"sources"` array. Disabled sources (`"enabled": false`) are
skipped. Each source gets its own adapter instance, scope/matcher, and cursor;
the global scope is applied in addition to the source scope (both must allow).
Seed hosts are derived from the adapter's seeds; source scopes default to
restricting to those seed hosts unless overridden.

### Runner

```cpp
CrawlerRunner runner(engine, fetch_client, clock, sleeper);
CrawlerRunResult result = runner.run(external_token, options);
```

`CrawlerRunOptions` controls poll slice (`poll_interval_ms`), final checkpoint
(`checkpoint_on_finish`), and draining of in-flight futures after cancellation
(`drain_on_cancel`). `CrawlerRunResult` reports `completed`, `cancelled`,
`limited`, `error`, and final `CrawlStats`.

### A30/A31 integration hooks

- A30 implements `FetchClient::fetch(request, cancel)` returning
  `std::future<FetchResponse>`, or uses `SyncFetchClient` to wrap a synchronous
  handler (with optional inline execution for deterministic tests). Responses
  set `ok` for transport success, `status_code`, headers, body, optional
  `final_url`, `retry_after_ms`, `redirect_count`, `cancelled`, and `error`.
- A30 may implement `HtmlLinkParser::extract_links(body, content_type,
  base_url, out)`; the engine injects it through `set_html_parser` /
  `AdapterServices`.
- A31 implements `DocumentSink::on_document(FetchedDocument&&)` (or uses
  `CallbackDocumentSink`) and calls `engine.set_document_sink(...)`. The engine
  catches and counts sink exceptions (`sink_errors`), invoking optional
  `on_error` without aborting the crawl.
- The engine handles same-task redirects, retries, robots checks, scope
  filtering, dedup, and rate limits before invoking adapters/sinks. A30 fetch
  implementations that follow redirects internally should report the final URL
  and redirect count; the engine validates the final URL against scope and
  deduplicates the requested task URL.

## Configuration reference

`crawler_config_from_json(value, &cfg, &error)` and
`crawler_config_to_json(cfg)` provide JSON round-trip; `CrawlerConfig::validate`
checks invariants. Top-level shape:

```json
{
  "rate": {
    "max_concurrency": 4,
    "max_host_concurrency": 1,
    "default_host_delay_ms": 0,
    "max_host_delay_ms": 60000,
    "respect_crawl_delay": true,
    "robots_enabled": true,
    "user_agent": "qwan-crawler/1.0",
    "robots_ttl_ms": 3600000,
    "robots_failure_mode": "disallow"
  },
  "retry": {
    "max_attempts": 3,
    "base_delay_ms": 500,
    "max_delay_ms": 30000,
    "multiplier": 2.0,
    "jitter": 0.2,
    "honor_retry_after": true,
    "retry_transport_errors": true,
    "retry_statuses": [429, 500, 502, 503, 504]
  },
  "limits": {
    "max_requests": 0,
    "max_documents": 0,
    "max_queue": 0,
    "max_requests_per_host": 0,
    "max_depth": -1
  },
  "checkpoint": {
    "enabled": true,
    "path": "",
    "interval_ms": 30000,
    "every_results": 0,
    "save_on_cancel": true,
    "save_on_complete": true
  },
  "follow_redirects": true,
  "max_redirects": 5,
  "timeout_ms": 15000,
  "rng_seed": 42
}
```

Limits with value `0` mean unlimited except delay/interval fields where `0` is
a valid zero delay/event-only checkpointing. `max_depth = -1` means unlimited;
seeds are depth 0. `max_requests` counts robots.txt fetches as well as content
requests; `max_requests_per_host` is enforced against the host scheduler's
request counter. Reaching `max_requests` or `max_documents` sets the engine's
limit flag and stops further dispatch while allowing in-flight futures to
finish.

## Behavior details and guarantees

- **URL canonicalization**: lower-cases scheme/host, removes default ports,
  normalizes percent encoding, resolves dot segments, optionally strips
  trailing slashes, normalizes/sorts query pairs, drops configured tracking
  params (`utm_*`, `gclid`, `fbclid`, etc.) and empty pairs, strips fragments by
  default. Invalid or non-hierarchical URLs are rejected with reasons.
- **Dedup/seen store**: one canonical URL entry per source-crawl universe;
  states `queued`, `inflight`, `retry`, `done`, `failed`, `skipped`; stores
  depth, attempts, last status, timestamps, and reason. Duplicate links are
  counted as deduped and not requeued. Failed URLs are not retried by a later
  discovered duplicate in the same run (explicit task retries reuse the task
  and update the same seen entry).
- **Scope/filter**: global and per-source scopes both apply. Filters reject
  with specific reasons (`scheme-disallowed`, `host-disallowed`,
  `path-denied`, `pattern-denied`, `extension-denied`, `query-param-denied`,
  `query-disallowed`, `max-depth`, `url-too-long`, etc.). Redirect targets may
  leave allowed hosts only when `allow_offsite_redirects` is enabled on the
  relevant scope(s).
- **Frontier/scheduling**: ready tasks are selected by earliest dispatch time,
  then priority (higher first), then insertion sequence. Global concurrency and
  per-host concurrency are enforced by `HostScheduler`; per-host slots respect
  `default_host_delay_ms`, robots `Crawl-delay`, and `max_host_delay_ms`.
- **robots.txt**: when enabled, a host's robots.txt is fetched before any page
  request for that host and cached per origin with TTL. Group/user-agent
  selection uses longest matching product token, wildcard `*` fallback, and
  longest-match Allow/Disallow precedence with Allow winning ties (RFC 9309).
  2xx responses are parsed; 4xx (except 429) allow all; 5xx/transport/invalid
  responses follow `robots_failure_mode` (`allow` or `disallow`). robots.txt
  content is not checkpointed and is refetched after resume.
- **Retries/backoff**: retryable HTTP statuses from `RetryPolicy` and transport
  errors (when enabled) are retried up to `max_attempts`. Delay is
  exponential from `base_delay_ms` with `multiplier`, capped by `max_delay_ms`,
  +/- jitter using the injected `Rng`, and optionally raised to honor
  `Retry-After` delta-seconds (capped by `max_delay_ms`). The task is requeued
  with `earliest_ms = now + delay`, so the deterministic engine and runner both
  respect backoff. Jitter consumes the RNG deterministically, and RNG state is
  checkable/checkpointed for `SplitMix64Rng`.
- **Redirects**: when `follow_redirects` is enabled, 3xx responses with
  `Location` are resolved relative to the final/request URL, normalized,
  checked against scope/robots/dedup as a new task, and capped by
  `max_redirects`; loops (target equal to current URL) fail cleanly. Missing
  `Location` and too many redirects fail with reasons.
- **Limits**: `max_queue` drops newly discovered URLs (counted as
  `queue_dropped`) without marking them seen, so they may be enqueued again if
  rediscovered; `max_documents` counts only documents actually delivered to a
  configured sink; reaching it stops further link enqueueing and dispatch.
- **Events/stats**: event types include `run_started`, `run_finished`,
  `task_enqueued`, `task_dispatched`, `task_completed`, `task_skipped`,
  `task_failed`, `task_retry`, `task_cancelled`, `document_emitted`,
  `sink_error`, `adapter_error`, `url_filtered`, `robots_disallowed`,
  `robots_fetched`, `queue_dropped`, `checkpoint_saved`,
  `checkpoint_failed`, `checkpoint_restored`, `cancel_requested`.
  `CrawlStats` exposes global counters, HTTP status map, per-source counters,
  and start/finish timestamps.

## Checkpoint and resume contract

`CrawlCheckpoint` version 1 serializes: pending frontier tasks plus non-robots
in-flight tasks, `SeenStore`, per-source adapter cursors, host scheduler states
(in-flight reset to 0), RNG state, next task/sequence IDs, stats, and source IDs.
File writes use a sibling `.tmp` file, `fsync`, and atomic rename, with parent
directory creation. On restore:

- host in-flight counts and robots.cache/loaded state are reset; robots rules
  are refetched on resume;
- pending tasks are reinserted into the frontier and marked queued in the seen
  store; IDs are bumped past restored tasks;
- adapter cursors are loaded and restored; stats are restored with `finished`
  cleared;
- callers should configure sources before loading a checkpoint and should call
  `start()` (or `CrawlerRunner::run`, which starts when needed) so initial seeds
  are reconciled against the restored seen store. Because restored seen entries
  prevent duplicate seeding, resume continues from the saved frontier without
  re-fetching completed URLs.

Runner writes periodic/event checkpoints through `CheckpointConfig` and can
save on cancel/complete according to `save_on_cancel` / `save_on_complete`.
Checkpoint failures are counted and emitted as events; they do not abort a
running crawl.

## Build integration

No build files were modified (outside write scope). The integrator must add
the framework translation units to the project build target. Expected compile
sources:

```
src/scrape/framework/adapters.cpp
src/scrape/framework/checkpoint.cpp
src/scrape/framework/clock.cpp
src/scrape/framework/config.cpp
src/scrape/framework/crawl.cpp
src/scrape/framework/frontier.cpp
src/scrape/framework/json.cpp
src/scrape/framework/robots.cpp
src/scrape/framework/scope.cpp
src/scrape/framework/stats.cpp
src/scrape/framework/url.cpp
```

Dependencies are C++17 standard library; `checkpoint.cpp` uses
`std::filesystem` and POSIX `open`/`fsync`/`close` guarded by `#if !_WIN32`
(the Windows path relies on `std::filesystem::rename` fallback). Existing repo
CMake globs did not include `src/scrape/**` at the time of this pass. Include
directory usage is header-relative within `src/scrape/framework/` and uses
`namespace qwan::scrape`.

Integration wiring for A30/A31:

1. Implement an A30 `FetchClient` adapter around `qwan::scrape::fetch::Fetcher`
   (returning `std::future<FetchResponse>`—for example via `std::async` or an
   existing async worker), mapping status/headers/body/final URL/Retry-After to
   `FetchResponse`. A30's `fetch::normalize_url`/`resolve_url` and the
   framework's canonicalization are independent; the framework canonicalizes
   seeds and discovered links itself.
2. Implement `HtmlLinkParser` using A30's `parse_html` link extraction (or omit
   it to use the built-in href scanner).
3. Implement `DocumentSink` to forward `FetchedDocument` bodies to A31's
   `ScrapePipeline::process_bytes` / `extract_content` workflow, or directly to
   the A31 ingestion API.

## Verification limitations and known notes

- Per task hard rules, no compile, build, run, test, check, lint, or git
  command was executed. All code is hand-written and manually reviewed;
  compile/link correctness and runtime behavior are therefore unverified.
- The framework deliberately contains no network transport, TLS, HTTP parser,
  HTML parser, or corpus storage. It delegates those to A30/A31; integration
  adapters still need to be implemented and tested in the integrator's build.
- XML/HTML scanning in adapters is a deliberately lightweight tolerant tag
  scanner rather than a full XML/HTML parser; sitemap/feed/HTML edge cases may
  need A30's parser or a custom adapter. robots.txt parsing supports common
  RFC 9309 constructs but is not a full standards conformance suite.
- `Retry-After` support parses delta-seconds only; HTTP-date `Retry-After`
  values are ignored (the computed backoff is still used).
- Robots.txt responses are not retried by the retry policy; failures are
  resolved via `robots_failure_mode` (2xx parsed, 4xx except 429 allow all,
  other failures use configured allow/disallow).
- Adapter cursors are validated/applied for sources already registered when
  `restore_checkpoint` is called; configure sources before restoring a
  checkpoint. Cursors for source IDs not present are ignored. If multiple
  cursors are restored, a later cursor validation failure can leave earlier
  adapters with loaded cursors even though the restore reports failure.
- `CrawlerRunner` saves a final checkpoint before calling `finalize()`, so the
  persisted stats may show `finished=false`; on resume `finished` is cleared
  anyway and final run completion is derived from the runner loop. Checkpoint
  saving failures are recorded and emitted but do not abort the crawl.
- `drain_on_cancel=false` stops waiting for pending futures; futures that use
  `std::async` may still block during destruction by the C++ runtime, so a
  fully non-blocking cancellation requires a fetch client whose future
  destruction is non-blocking.

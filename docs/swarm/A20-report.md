# A20 Report — Run 3 Tool Use / Function Calling

## Scope

Implemented the Run 3 A20 reasoning tool-use subsystem entirely under
`src/reasoning/tools/`, with this report at `docs/swarm/A20-report.md`.
No files outside those owned paths were modified. This report replaces the
stale Run 2 qbin tensor-viewer report that previously occupied this path.

The subsystem is self-contained C++17 standard-library code. It uses relative
includes between modules and does not depend on existing repository headers.
The only platform-specific implementation is the constrained local shell
(POSIX), and HTTP fetching is deliberately an injectable transport interface
rather than a bundled network client.

## Shipped files

| File | Purpose |
|---|---|
| `src/reasoning/tools/json.hpp`, `json.cpp` | `Json` value type with ordered object members, strict and lenient parsers (comments, trailing commas, single quotes, unquoted keys, Python literals), deterministic compact/pretty serializer, and best-effort `repair_json_text`. |
| `src/reasoning/tools/schema.hpp`, `schema.cpp` | JSON-schema-like `Schema` model, JSON schema import/export, validation/coercion/default application, `schema_skeleton`, `repair_arguments`, and human-readable schema description. |
| `src/reasoning/tools/policy.hpp`, `policy.cpp` | `PermissionPolicy`, allow/deny/confirm tool rules, path root restrictions, shell executable/argv/metacharacter checks, network URL/host checks, and host confirmation callback support. |
| `src/reasoning/tools/trace.hpp`, `trace.cpp` | Structured trace events, memory/JSONL/composite trace sinks, `TraceLogger`, string truncation, and sensitive-key redaction. |
| `src/reasoning/tools/sandbox.hpp`, `sandbox.cpp` | `Sandbox` hook interface plus no-op, policy-backed, and composite sandbox implementations. |
| `src/reasoning/tools/registry.hpp`, `registry.cpp` | `Tool`, `ToolSpec`, `ToolContext`, `ToolResult`, and `ToolRegistry` with registration, schema export, validation/normalization, authorization, sandbox checks, invocation, exception containment, and tracing. |
| `src/reasoning/tools/call_codec.hpp`, `call_codec.cpp` | `ToolCall` parsing/generation/repair for canonical and OpenAI-style envelopes, fenced/prose extraction, truncated JSON balancing, argument repair, example generation, and tool-calling prompt builders. |
| `src/reasoning/tools/messages.hpp`, `messages.cpp` | Transcript message model, tool-result envelope rendering, assistant/tool message construction, injection helpers, and transcript JSON/role parsing and rendering. |
| `src/reasoning/tools/executor.hpp`, `executor.cpp` | `Planner`, `Plan`, `ToolExecutor`, dependency scheduling and cycle detection, retry/backoff, argument repair retries, step-result references, transcript injection, and `run_turn`. |
| `src/reasoning/tools/builtin_utils.hpp` | Internal helpers for schema construction, numeric parsing, canonical paths, path-policy checks, effective read/write limits, and denied results. |
| `src/reasoning/tools/builtin_tools.hpp`, `builtin_tools.cpp` | Built-in tool configuration/declarations, `LocalCorpus`, `HttpTransport` interface, and `register_builtin_tools`. |
| `src/reasoning/tools/file_tools.cpp` | `FileReadTool`, `FileWriteTool`, and `FileListTool` implementations. |
| `src/reasoning/tools/shell_tool.cpp` | `ShellTool` constrained command execution implementation. |
| `src/reasoning/tools/http_fetch.cpp` | `HttpFetchTool` validation, policy enforcement, transport invocation, and response handling. |
| `src/reasoning/tools/corpus_search.cpp` | `LocalCorpus` loading/indexing/search and `CorpusSearchTool` implementation. |
| `src/reasoning/tools/tools.hpp` | Umbrella public header including all public subsystem headers. |

## Architecture and behavior

### Registry pipeline

`ToolRegistry::call` runs a deterministic pipeline:

1. Look up the tool and return `unknown_tool` if absent.
2. Resolve policy, sandbox, and trace defaults into a local copy of
   `ToolContext`, so default resolution does not mutate or stick to the
   caller-owned context.
3. Validate and normalize arguments against the registered schema
   (coercion, defaults, and dropping declared-unknown fields according to
   registry settings). Failures return `invalid_arguments` with structured
   issue metadata and a `ValidationFailed` trace event.
4. Evaluate `PermissionPolicy` (including host confirmation). Denials return
   `permission_denied` or `confirmation_denied`; missing confirmation support
   is a denial.
5. Check cancellation.
6. Build a `SandboxRequest` and let the tool populate resource hints
   (`path`, `argv`, `command`, `url`, `host`), then run sandbox `check`,
   `before_invoke`, and (after invocation) `after_invoke` hooks. Denials return
   `sandbox_denied`; sandbox cleanup exceptions do not hide the tool result.
7. Invoke the tool, catching standard and unknown exceptions as
   `execution_error`.
8. Attach `duration_ms` and `tool` metadata, emit invocation trace events, and
   return the `ToolResult`.

`ToolRegistry::call_raw` additionally accepts raw JSON text, parses it
leniently, traces parse failures, and delegates to the same pipeline.
Registry lookup operations are mutex-protected, tool listings/specs are sorted
by name, and `tools_json()` / `tools_envelope_json()` provide deterministic
function-calling schema payloads.

### JSON, schema, calls, and messages

- `Json` preserves insertion order for object members and offers strict
  parsing plus lenient parsing/repair helpers. Serialization is deterministic,
  with compact and pretty modes.
- Schema validation supports scalar coercion, defaults, required/unknown
  property handling, array constraints, numeric bounds/multiples, string
  length/pattern checks, enum/const, and bounded issue collection. Argument
  repair writes a repaired value even when incoming text was unparsable, and
  generated skeletons/examples honor `const`, defaults, enums, required fields,
  and `minLength` placeholders.
- `parse_tool_calls` accepts canonical call objects, OpenAI-style function
  envelopes, alias argument keys, code fences, and prose-wrapped calls. It can
  limit call count/input size, extract balanced JSON, balance truncated text,
  and optionally validate/repair calls against a `ToolRegistry`. Prompt builders
  render a deterministic tool-calling system block and per-tool schema guides.
- Tool results are injected as canonical JSON content: successful outcomes use
  `{"ok":true,"content":...}` and failures use
  `{"ok":false,"error_code":"...","error":"...","retryable":...}`.
  `ToolResultInjectionOptions` controls pretty output, metadata inclusion, and
  optional content truncation while preserving valid envelope JSON.

### Planner, executor, and retries

- `Planner` builds a `Plan` from parsed calls, plan JSON, or model text (parsing
  calls against a registry when supplied). Plan JSON accepts step aliases for
  tool/name, arguments/args/parameters, and depends_on/deps.
- `ToolExecutor` validates plan structure, detects dependency cycles, executes
  ready steps once dependencies succeed, marks dependents skipped when a
  dependency fails, and supports optional steps and `stop_on_error`.
- Retry attempts are configurable through `RetryPolicy`: total attempts,
  backoff delay/multiplier, validation-repair retries, permission/sandbox retry
  toggles, and sleep suppression. Validation failures can trigger argument
  repair before retrying; non-retryable outcomes such as cancellation,
  confirmation denial, and unknown tools are not retried.
- Step arguments can reference successful prior results using
  `{{steps.<step_id>}}`, field access such as
  `{{steps.<step_id>.<field>}}`, and array indexes such as
  `{{steps.<step_id>.<field>[0]}}`. A whole-string reference preserves the
  referenced JSON value; embedded references stringify non-string values.
  Unresolved/malformed references fail the step with `unresolved_reference`.
- Successful step content is collected in `ExecutionResult::results` keyed by
  step id. When a transcript is supplied, assistant/tool result messages are
  appended per step (unless disabled) and execution start/end/retry/skip events
  are traced. Cancellation via the shared atomic flag transitions pending work
  to `Cancelled` and propagates without retrying.
- `run_turn` parses model output, plans calls, executes them, and optionally
  injects the assistant call and tool result messages into the transcript.

### Built-in tools

All built-ins are registered through `register_builtin_tools` and can be
enabled/disabled individually through `BuiltinToolsOptions`.

| Tool | Category / flags | Behavior |
|---|---|---|
| `file_read` | `filesystem`, read-only, non-mutating, idempotent | Canonicalizes paths, enforces path policy and effective read byte limits, supports offset/length, rejects directories and policy-exceeding limits, returns bounded content plus metadata. |
| `file_write` | `filesystem`, mutating | Canonicalizes paths, enforces write policy and effective write limits, optional directory creation, optional atomic write via temporary file + rename, append support, and bounded content. |
| `file_list` | `filesystem`, read-only, non-mutating, idempotent | Lists files, directories, symlinks, and other entries relative to the requested directory with optional recursion, hidden-file inclusion, `kind` filtering (`all`/`file`/`dir`), case-insensitive filename substring filtering, deterministic path sorting, and configurable default/hard entry limits. |
| `shell` | `shell`, shell access, mutating | POSIX fork/exec implementation with command-string and argv modes, policy checks on executable and arguments, denied-command/substring/metacharacter controls, canonical cwd workspace confinement, stdin/stdout/stderr byte caps, timeout/poll loop, process-group kill on timeout/cancellation/output overflow, and SIGPIPE handling. Nonzero process exit is reported in a successful payload with exit metadata; policy/launch failures are errors. Non-POSIX builds return `unsupported`. |
| `http_fetch` | `network`, network access, read-only | Validates http/https URL and host, method, headers, body, timeout, and byte limits; enforces network policy/host allowlists; requires a configured policy or explicit `allow_without_policy`; uses injected `HttpTransport`. Missing transport returns `not_configured`; transport exceptions return `transport_error`; any completed HTTP response returns a success payload carrying `status_code`, headers, and (possibly truncated) body. No real network client is included. |
| `corpus_search` | `retrieval`, read-only | Searches a shared `LocalCorpus` in `bm25` or `lexical` mode with deterministic tie-breaking, configurable top-k/query/snippet limits, tokenization, and bounded snippets. Corpus loading supports adding documents or text files/directories with recursive traversal, extension filtering, size limits, and rejection of binary/NUL-containing or oversized files. |

## Public API highlights

```cpp
#include "reasoning/tools/tools.hpp"  // or include individual headers directly

using namespace qwan::reasoning::tools;

ToolRegistry registry;
PermissionPolicy policy = PermissionPolicy::deny_all();
policy.allow_tool("file_read");
policy.add_path_root("/workspace/project");
registry.set_default_policy(&policy);

BuiltinToolsOptions builtins;
builtins.http_transport = my_transport;  // host-supplied HttpTransport*
register_builtin_tools(registry, builtins);

ToolContext context;
context.workspace = "/workspace/project";

Json read_args = Json::object();
read_args.set("path", Json::string("/workspace/project/README.md"));
ToolResult read = registry.call("file_read", read_args, context);
// Raw argument text can instead be passed through registry.call_raw(...).
```

Key entry points:

- JSON/schema: `parse_json`, `repair_json_text`, `schema_from_json`,
  `schema_to_json`, `validate_json`, `validate_and_coerce`,
  `schema_skeleton`, `repair_arguments`, `describe_schema`.
- Policy/sandbox/trace: `PermissionPolicy::evaluate/authorize/check_path/
  check_shell_argv/check_shell_command/check_network`, `Sandbox` subclasses,
  `MemoryTraceSink`, `JsonlFileTraceSink`, `CompositeTraceSink`,
  `TraceLogger`, `sanitize_for_trace`.
- Registry/tools: `ToolRegistry::register_tool/unregister_tool/tool_specs/
  tools_json/validate_arguments/call/call_raw`, `FileReadTool`,
  `FileWriteTool`, `FileListTool`, `ShellTool`, `HttpFetchTool`,
  `CorpusSearchTool`, `LocalCorpus`, `register_builtin_tools`.
- Call/message handling: `parse_tool_calls`, `parse_arguments_text`,
  `repair_tool_call_arguments`, `tool_call_from_json`,
  `generate_example_arguments`, `build_tool_calling_prompt`,
  `render_tool_result_content`, `inject_tool_result(s)`, `render_transcript`.
- Planning/execution: `Planner`, `ToolExecutor::execute/execute_calls/
  run_turn`, `resolve_step_references`, `plan_to_json`, `plan_from_json`.

## Safety and default policy notes

- A default-constructed `PermissionPolicy` denies unlisted tools
  (`default_tool_decision = Deny`). Hosts must allowlist tools explicitly, or
  opt into `PermissionPolicy::permissive()` deliberately.
- Path restrictions are off by default unless `restrict_paths`/roots are
  configured; built-ins still canonicalize paths and apply configured policy
  and byte limits. Shell execution denies by default because the shell command
  allowlist is empty unless populated (or set to `"*"`). Network access is
  denied by default; `HttpFetchTool` also refuses network operation when no
  policy is present unless `HttpFetchConfig::allow_without_policy` is set.
- Tool-defined resource hints are populated before sandbox checks. The registry
  restores tool category flags on the sandbox request so tools cannot weaken
  the registry's read-only/mutating/network/shell declarations.
- Trace logging supports key redaction and bounded strings; `JsonlFileTraceSink`
  reports open failures through `ok()`/`error()`.

## Verification statement

Per the Run 3 swarm hard rules, no compile, build, run, test, check, lint, or
git command was executed. No runtime behavior or test pass is claimed. Work was
verified by source inspection only: reviewing public headers and
implementations, checking cross-module signatures and includes, manually
walking validation, permission, sandbox, retry, cancellation, path handling,
and output-limit control flow, and grepping for stub markers (`TODO`/`FIXME`).
The files have not been compiled in this environment, so the integrator should
expect to resolve any compiler diagnostics discovered during the first build.

## Integration notes

1. **Build-system wiring is outside this agent's ownership.** The root
   `CMakeLists.txt` currently globs `src/qbin`, `src/tokenizer`,
   `src/compiler`, `src/runtime`, and `src/train`, but not
   `src/reasoning/**/*.cpp`. The integrator must add a recursive glob for
   `src/reasoning/*.cpp` (and expose `src/` or
   `src/reasoning/tools/` as an include directory for consumers using either
   `#include "reasoning/tools/tools.hpp"` or direct tool headers). The modules
   themselves use relative includes and require only C++17 plus `Threads` where
   already linked by the root project.
2. **POSIX shell requirement.** `ShellTool` fully executes only on
   Unix/macOS with POSIX process APIs and reports `unsupported` elsewhere.
   Hosts should enforce OS/container isolation in addition to the built-in
   command allowlist and workspace confinement when running untrusted models.
3. **HTTP transport injection.** `http_fetch` intentionally has no network
   client. Hosts must supply an `HttpTransport` implementation, e.g. a
   restricted helper process, through `BuiltinToolsOptions::http_transport` or
   the `HttpFetchTool` constructor. With a null transport, calls validate and
   authorize but fail with `not_configured`. Network policy is required by
   default; configure host allowlists/denylists on the policy (or explicitly
   opt into `allow_without_policy` at the embedding boundary).
4. **Policy configuration.** Before registering/enabling tools, populate the
   host `PermissionPolicy` with intended tool allowlists, path roots, shell
   commands, and network hosts. Remember that all `ToolContext` callers share
   whatever policy pointers they pass, and registry defaults are resolved into a
   local context copy per call.
5. **Corpus loading.** Construct one `std::shared_ptr<LocalCorpus>`, populate it
   through `add_document`, `add_file`, or `add_directory` (with size/binary
   safeguards), then pass it via `BuiltinToolsOptions::corpus` so
   `corpus_search` and host code observe the same corpus. If omitted, the
   registered tool owns an empty corpus.
6. **Result references and execution.** Use
   `{{steps.<id>.<json-path>[index]}}` in step arguments only for steps listed
   as dependencies (the executor only exposes successful prior results; cycle
   detection and dependency ordering still apply). Set
   `RetryPolicy::sleep_between_retries = false` for deterministic/offline
   hosts, and provide a shared `std::atomic<bool>` cancellation flag through
   `ToolContext::cancelled` for cooperative shutdown.
7. **Runtime validation pending.** Since no build or execution was permitted
   here, compile and smoke testing of all 26 source/header files, the POSIX
   shell path, transcript injection, and transport adapter integration remain
   for the integrator. No claim is made that the code has passed a compiler or
   runtime test yet.

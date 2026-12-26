# A14 Report — Shell Completion (`cli/src/shell/complete/`)

Scope: `cli/src/shell/complete/**` and this report only. Per swarm rules no
compile, build, run, test, check, lint, or git command was executed. Python
3.10+ standard library only; no external AI/network dependencies; no TODO
stubs.

## Shipped files

- `__init__.py` — package exports and public API surface.
- `model.py` — completion spec model:
  - `CompletionCandidate` (raw value, description, kind, display, nospace,
    priority, deterministic sort key, dict/coercion helpers).
  - `OptionSpec` (canonical name, aliases, description, value-taking flag,
    value kind, choices, repeatable, hidden, optional provider), `ArgumentSpec`
    (positional kind/choices/provider/repeatable/required), `CommandSpec`
    (subcommands, aliases, options, arguments, hidden), `CompletionSpec`
    (program metadata, commands, global options, path resolution, JSON
    round-trip).
  - `CompletionContext`, `CompletionRequest`, `CompletionResult`.
- `providers.py` — dynamic providers and `ProviderRegistry`:
  - **models** — scans `QWAN_MODELS_DIR`, `QWAN_MODEL_DIR`,
    `QWAN_MODEL_PATH`, project `models/`, `.qwan/models/`, and
    `~/.qwan/models/` for local model artifacts (bounded depth/limit,
    deduplicated).
  - **paths** — file / directory / path completion relative to the completion
    working directory, including `~`, absolute paths, hidden-file rules,
    directory trailing slash and descriptions.
  - **config keys** — built-in QWAN keys plus optional `.qwan/config.schema.json`
    discovery and caller-supplied keys.
  - **themes** — built-in list plus optional probing of `design.themes`
    (registries/functions if present) and caller-supplied themes.
  - **commands / flags / choices** — dynamic command/flag/choice providers.
  - `discover_model_names`, `complete_paths`, `load_config_keys`,
    `discover_themes`, `DEFAULT_PROVIDERS`.
- `quoting.py` — safe quoting for bash/zsh (POSIX single quoting), fish
  (fish-specific escaping), and PowerShell (single-quoted literals with `''`
  escaping), plus shell normalization, description sanitization, and the
  callback line encode/decode helpers.
- `cache.py` — thread-safe `TTLCache` (LRU + expiry + tag invalidation) and
  `CompletionCache` (spec cache, provider cache, response cache), spec digest
  helper, and `DEFAULT_CACHE`.
- `registry.py` — command registry integration:
  - `CommandRegistry` mutable registry with version counter, snapshot cache,
    register/unregister, global options, merge, list/get, `to_spec()`.
  - `spec_from_registry` supports `CompletionSpec`, mappings, command
    objects/descriptions, and `argparse.ArgumentParser` trees.
  - `command_spec_from_object`, `merge_specs`.
  - registry cache keys include the registry version counter (or version
    attribute) to avoid stale specs.
- `engine.py` — `CompletionEngine` parser/evaluator:
  - parses command paths, aliases, options (`--opt value`, `--opt=value`,
    attached short values, `--` end-of-options), pending option values,
    positional indices, and repeatable arguments;
  - completes commands/subcommands/aliases, flags/options, option choices,
    `--opt=value` forms, positional arguments, and dynamic kinds;
  - applies prefix filtering, deduplication, deterministic ordering, and a
    candidate cap; supports `complete_line` / `complete_argv` helpers.
- `builtins.py` — complete default `qwan` completion spec for `init`, `compile`,
  `train`, `chat`, `inspect model/tensors`, `doctor`, `install`, `update`,
  `uninstall`, `serve`, `bench`, `config get/set/unset/list/edit`,
  `models list/info/verify/scan/add/remove`, `pack`, `unpack`, `studio`, and
  `completions init/script/refresh`, with global options, descriptions,
  choices, value kinds, and model/path/config/theme providers.
- `generators.py` — script generators:
  - `generate_bash`, `generate_zsh`, `generate_fish`, `generate_powershell`;
  - `generate_script` / `complete_script`, `generate_all`,
    `completion_file_name`, `write_script`;
  - scripts invoke `qwan completions __complete --shell <shell> -- <words...>`;
    bash uses `printf %q` quoting, zsh uses `_describe` with colon escaping,
    fish emits `value<TAB>description`, PowerShell emits
    `CompletionResult` objects with quoting and descriptions.
- `callback.py` — hidden completion callback
  `qwan completions __complete --shell ... [--cwd ...] [--no-cache] -- <words...>`.
  Emits tab-separated `value<TAB>description<TAB>kind` lines; errors are
  reported to stderr with exit code 1.
- `installer.py` — install helpers and command handler:
  - `detect_shell`, `shell_rc_path`, `completion_script_path`, `rc_snippet`,
    `source_snippet`, marker block management (`install_rc_block`),
    `init_completions` returning `InitResult`, and `run_completions_command`.
  - `qwan completions init [SHELL]` installs a completion script under the
    XDG/user config location and adds/replaces a guarded marker block in the
    shell rc file (fish script is placed in the auto-loaded
    `~/.config/fish/completions/qwan.fish`); `--print` prints the generated
    script, `--snippet` prints only the rc snippet, `--rc FILE` targets a
    custom rc, `--force`/`--no-cache` supported.
  - `qwan completions script [SHELL] [-o FILE]` prints or writes a script;
    `qwan completions refresh` clears caches.

## Integration contract

- Dispatcher should route `qwan completions <args>` to
  `shell.complete.run_completions_command(argv, spec=..., registry=...)`
  (or `run_completion_callback` for `__complete` directly).
- Pass the real command spec/registry either by constructing
  `CompletionEngine.from_registry(registry)` or by passing `spec=`/`registry=`
  to the handler. The default spec is used when none is supplied.
- Dynamic providers can be customized via `ProviderRegistry.register(kind,
  provider)` or per-option/argument `provider=callable(request)` (one-argument
  `request`, or `(prefix, request)` two-argument callables are accepted).
- Generated scripts use the hidden callback protocol, so static spec updates
  are picked up immediately through the callback/cache invalidation; dynamic
  model/path completions are cached briefly (2s TTL by default) and can be
  cleared with `qwan completions refresh`.

## Verification notes / open items

- No runtime validation was performed due to the swarm no-run rule; syntax and
  imports were verified by reading. Integrator/CI should smoke-test:
  - `qwan completions init bash --print` and each shell generator;
  - `qwan completions __complete --shell bash -- compile --mo`;
  - `qwan completions init zsh --rc <temp>` marker idempotence;
  - PowerShell native completer behavior with empty trailing current token.
- A01's `docs/spec/cli-stack.md` and command modules were not present in the
  checkout when this package was written; `builtins.py` provides a default
  spec aligned with the claimed Run 2 command names and can be replaced/merged
  with the authoritative registry.

# A37 Report — Cross-Platform Layer

Status: implementation complete (code only). Per swarm rules no compile,
build, run, test, check, lint, or git command was executed; verification was
by file inspection only. Files written are confined to `cli/src/platform/` and
this report.

Python floor: 3.10+ (`from __future__ import annotations`, stdlib only, no
third-party dependencies, no external AI/network features).

## Files delivered

| File | Purpose |
|---|---|
| `cli/src/platform/os_detect.py` | Linux / macOS / Windows / WSL / BSD detection, distro + WSL version + container metadata |
| `cli/src/platform/arch.py` | CPU architecture normalisation, pointer width, endianness, target triples |
| `cli/src/platform/terminal.py` | TTY, colour depth (none/16/256/truecolor), unicode/emoji, dimensions, CI/SSH/tmux/screen, `NO_COLOR`/`FORCE_COLOR` |
| `cli/src/platform/paths.py` | XDG / macOS Application Support / Windows AppData directories, path safety/normalisation, line endings |
| `cli/src/platform/shell.py` | Shell detection, shell-specific quoting, executable/PATH lookup with Windows `PATHEXT`, PATH mutators |
| `cli/src/platform/proc.py` | Signal helpers, process existence/termination, safe subprocess wrapper with timeout/cancel/output caps |
| `cli/src/platform/env.py` | Secret redaction/sanitization, environment merge, child-env builder, boolean flags |
| `cli/src/platform/__init__.py` | Curated public re-exports and package documentation |

## Shadowing guard

The package is named `platform` by the claim path. No module in this package
imports the stdlib `platform` module; OS and CPU detection use `os`, `sys`,
`struct`, `/proc`, `/etc/os-release`, and environment variables directly.
Submodules are named `os_detect`, `arch`, `terminal`, `paths`, `shell`, `proc`,
`env` and are imported relatively from `__init__.py`.

Integration note for A44/A45: if any consumer puts `cli/src` ahead of the
stdlib on `sys.path` and later imports stdlib `platform` (directly or via a
third-party package), Python will resolve to this package. The package itself
is import-safe; the CLI bootstrap should avoid or order around that shadowing
if it relies on stdlib `platform` elsewhere.

## Public contracts

All detectors accept injected inputs (`env` mapping, `os_info`, streams,
`size`, `sys_platform`, `/proc`/`os-release` text) so doctor/tests can simulate
platforms without mutating the host. Results are frozen dataclasses with
`to_dict()` for JSON/diagnostics (`OSInfo`, `ArchInfo`, `TerminalCapabilities`,
`ShellInfo`, `AppPaths`, `CommandResult`).

### OS / arch (`os_detect`, `arch`)

- `detect_os(env=None, sys_platform=None, ...)` -> `OSInfo` with `OSFamily`
  (`LINUX`, `MACOS`, `WINDOWS`, `WSL`, BSDs, `UNIX`, `UNKNOWN`), `is_posix`,
  `is_windows`, `is_macos`, `is_linux`, `is_wsl`, `is_bsd`, `is_cygwin`,
  `is_msys`, `is_container`, `wsl_version`, `wsl_distro_name`, distro fields.
- WSL detection: `WSL_DISTRO_NAME`/`WSL_INTEROP`/`WSLENV`, `/proc/version`,
  `/proc/sys/kernel/osrelease`; WSL2 identified by `microsoft-standard`/`WSL2`.
- Container detection: `/.dockerenv`, `/run/.containerenv`, cgroup markers,
  env markers.
- Cached host helpers: `current_os()`, `is_windows()`, `is_macos()`,
  `is_linux()`, `is_wsl_platform()`, `is_posix()`.
- `parse_os_release`, `is_wsl`, `is_container`, `normalize_platform_name`.
- `detect_architecture(machine=None, env=None, pointer_size=None,
  byteorder=None)` -> `ArchInfo`; aliases normalised to x86_64/x86/arm64/arm/
  ppc*/s390x/riscv*/loong64/mips*/wasm*/unknown; `host_triple()` emits
  e.g. `x86_64-unknown-linux-gnu`, `aarch64-apple-darwin`,
  `x86_64-pc-windows-msvc`.

### Terminal (`terminal`)

- `detect_terminal(env=None, stdin=None, stdout=None, stderr=None, size=None,
  encoding=None, is_ci=None, is_windows=None, fallback_size=(80, 24))`
  -> `TerminalCapabilities`.
- Colour precedence: truthy `FORCE_COLOR` (2 -> >=256, 3 -> truecolor) forces
  colour even over `NO_COLOR`/CI/non-TTY/`TERM=dumb`; `FORCE_COLOR=0/false/
  no/off`, non-empty `NO_COLOR`, or `CLICOLOR=0` disable colour; otherwise
  colour requires TTY stdout, non-`dumb` TERM and non-CI. Depth is derived from
  `COLORTERM`, `TERM`, `TERM_PROGRAM`, Windows Terminal/ConEmu/VTE hints, then
  16-colour ANSI fallback.
- Also reports unicode/emoji/hyperlinks, width/height (`COLUMNS`/`LINES` then
  `os.get_terminal_size` then fallback), CI provider, SSH (`SSH_CONNECTION`/
  `SSH_CLIENT`/`SSH_TTY`), tmux/screen, Windows Terminal, VS Code.
- Helpers: `terminal_size`, `detect_ci`, `detect_multiplexer`, `is_ssh_session`,
  `color_enabled`, `strip_ansi`.
- `ColorDepth` is `IntEnum`: `NONE=0`, `ANSI16=1`, `ANSI256=2`, `TRUECOLOR=3`
  with `.color_count` and `.label`.

### Paths and line endings (`paths`)

- Directory rules (`config_dir`, `data_dir`, `cache_dir`, `state_dir`,
  `log_dir`, `runtime_dir`, plus `app_paths()` -> `AppPaths`):
  - Linux/WSL: `$XDG_CONFIG_HOME/qwan` (`~/.config/qwan`), `$XDG_DATA_HOME/qwan`
    (`~/.local/share/qwan`), `$XDG_CACHE_HOME/qwan` (`~/.cache/qwan`),
    `$XDG_STATE_HOME/qwan` (`~/.local/state/qwan`), logs under state, runtime
    under `$XDG_RUNTIME_DIR/qwan` (or per-user temp fallback).
  - macOS: `~/Library/Application Support/QWAN` (config/data; state under
    `State/`), `~/Library/Caches/QWAN`, `~/Library/Logs/QWAN`.
  - Windows: `%APPDATA%\QWAN` (config), `%LOCALAPPDATA%\QWAN` and subfolders
    `Cache`, `State`, `Logs`, `Run`; fallbacks derive from the home directory.
  - XDG variables are ignored when relative, per the XDG spec.
- `app_paths(..., config_filename="config.toml", state_filename="state.json",
  cache_filename="cache.json", log_filename="qwan.log")`; `AppPaths.ensure()`
  creates directories with `0o700` defaults.
- Path helpers: `expand_vars` (`$VAR`, `${VAR}`, `%VAR%`, `$$`; unknown vars
  preserved), `expand_path` (`~`), `home_dir`, `normalize_path`,
  `normalize_path_string`, `to_posix_path`/`from_posix_path`,
  `paths_equal`, `is_subpath`, `relative_path`, `is_absolute_path`,
  `looks_windows_path`, `safe_join` (rejects absolute components, drive/UNC
  prefixes, `..` in either separator style, NUL, and base escapes),
  `sanitize_filename` (Windows reserved names, invalid chars, truncation
  preserving extension), `safe_relative_path`.
- PATH string utilities: `split_path_list` (strips surrounding Windows
  quotes), `join_path_list`, `dedupe_path_list`, `normalize_path_list`.
- Line endings: `LineEnding`, `detect_line_ending`, `detect_newline`,
  `normalize_newlines`/`convert_line_endings`, `to_lf`/`to_crlf`/`to_cr`,
  `platform_line_ending`, `normalize_text_for_platform`,
  `ensure_trailing_newline`, `strip_trailing_newlines`.

### Shell / executables (`shell`)

- `detect_shell(env=None, os_info=None, shell_path=None,
  parent_process=None)` -> `ShellInfo(kind, name, path, family)`. Priority:
  explicit path, `SHELL`, parent hint, Windows `COMSPEC`, `/proc/<ppid>/comm`,
  then `/bin/sh` / `cmd.exe`. `ShellKind` covers sh/bash/zsh/fish/dash/ksh/csh/
  tcsh/nu/powershell/pwsh/cmd/xonsh/unknown.
- Quoting: `quote_posix` (`shlex.quote`), `quote_fish`, `quote_powershell`,
  `quote_cmd` (Windows backslash/quote rules; rejects `%`, `!`, CR/LF/NUL—use
  `shell=False` argv for such input), `quote_nu`, `quote_arg`, `join_command`.
- Executable lookup: `find_executable`/`which`, `find_all_executables`/
  `which_all`, `require_executable` (`ExecutableNotFoundError`),
  `is_executable`, `path_entries`, `default_pathext`, `executable_name`.
  Current directory is never implicitly searched; names with separators are
  resolved directly; Windows lookup honours `PATHEXT` case-insensitively.
- PATH mutators return new env dicts without mutating the input:
  `prepend_path`, `append_path`, `remove_from_path`; sanitizers
  `sanitize_path_entries`, `sanitize_path_value` (drop empty/relative by
  default and dedupe, preserving order).

### Processes and subprocess (`proc`)

- Signals: `SignalName`, `signal_number("TERM"|"SIGTERM"|...)`, `signal_name`,
  `available_signals`, `send_signal(pid, sig, group=False)` (returns False for
  missing target; rejects non-positive PIDs), `signal_process_group`.
- Process helpers: `process_exists`/`pid_alive`, `process_group_exists`,
  `current_pid`, `parent_pid`, `process_group_id`, `parent_process_name`
  (`/proc/<pid>/comm` on Linux, otherwise `None`), `terminate_process`
  (SIGTERM then SIGKILL after timeout), `kill_process`.
- `run_command(args, *, timeout=None, cancel=None, cwd=None, env=None,
  input=None, encoding="utf-8", errors="replace", shell=False, check=False,
  new_process_group=True, max_output_bytes=16 MiB, grace_period=0.5,
  poll_interval=0.02)` -> `CommandResult`.
  - Safe default `shell=False`, argv-only; `shell=True` requires a single
    string explicitly.
  - `stdin` is `DEVNULL` unless `input` is supplied; stdout/stderr are drained
    on daemon threads with per-stream output caps (`truncated` flag).
  - Timeout/cancellation starts the child in a new session/process group
    (POSIX `start_new_session`, Windows `CREATE_NEW_PROCESS_GROUP`), sends
    polite termination, waits `grace_period`, then escalates to SIGKILL /
    `taskkill /T /F` fallback. Cancellation token may be a `threading.Event`
    or zero-argument callable; cancellation before spawn returns immediately
    without spawning.
  - `CommandResult` fields: `argv`, `returncode`, `stdout`, `stderr`,
    `duration_s`, `timed_out`, `cancelled`, `truncated`, `signal`; properties
    `ok`, `output`, `combined_output`; `check()` raises `CommandError` when
    not ok.
  - Spawn errors propagate as `OSError`; decoding uses the requested
    encoding/errors after validating the codec name up front.

### Environment (`env`)

- `is_sensitive_env_name(name)` uses token/substring/exact heuristics;
  preserves non-secrets such as `PWD`, `AUTHOR`, `SSH_AUTH_SOCK`, and
  `GIT_AUTHOR_NAME`; flags tokens like `*_TOKEN`, `*_SECRET`, `*_PASSWORD`,
  `*_KEY`, `API_KEY`, `AWS_ACCESS_KEY_ID`, `NPM_CONFIG_..._AUTH`, etc.
- `redact_env`/`redact_environment` mask secret values for logs;
  `describe_env` returns count, keys, sensitive key names, and redacted map.
- `sanitize_environment`/`sanitize_env` supports `allow`, `deny` (names or
  globs), `keep` (exempt from heuristics, not from explicit deny),
  `strip_sensitive=True`, `strip_dangerous=False` (`DANGEROUS_ENV_VARS`
  loader/interpreter injection variables), `extra_sensitive` (names/globs or
  predicate), `drop_empty`, `case_insensitive` (default true on Windows).
  Never mutates the source mapping.
- `build_child_env` sanitizes then applies `overrides`/`unset`; `merge_env`
  handles case-insensitive key collisions on Windows; `env_flag` and
  `env_value` parse flags/values with Windows case-insensitive fallback.

## Integration notes / open items

- Callers using `run_command` should pass `env=build_child_env(...)` (or
  `sanitize_environment(...)`) explicitly when spawning untrusted tools; the
  wrapper does not automatically strip environment variables so callers can
  pass the inherited environment unchanged when required.
- For arguments containing Windows `%`/`!` or line breaks, avoid
  `quote_cmd`/`shell=True`; use `run_command([...], shell=False)`.
- `parent_process_name` only uses `/proc`; on macOS/Windows shell detection
  relies on `SHELL`/`COMSPEC`/parent hints or platform defaults.
- No tests/build/lint were run per swarm rules; A45 QA should exercise the
  injected detectors and wrapper edge cases (timeouts, cancel-before-start,
  cancel-mid-run, truncated output, Windows path simulation) during the QA
  phase.

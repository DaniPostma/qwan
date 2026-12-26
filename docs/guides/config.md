# Configuration Guide

QWAN configuration is layered and local: built-in defaults, a user config
file, project configuration, a local overlay, environment variables, and
command-line flags. There are no cloud profiles and no remote settings sync.

> **Status.** The `qwan config` command is landing with the Run 2 CLI; the
> paths and keys below define the documented contract used throughout these
> docs. Authoritative path/dependency details are governed by the Run 2 stack
> specification once published; run `qwan config list --show-origin` to see
> the effective values of your installed version.

## Where configuration lives

| Scope | Path | Purpose |
| --- | --- | --- |
| User/global | `$XDG_CONFIG_HOME/qwan/config.toml` or `~/.config/qwan/config.toml` | Your defaults across projects. |
| Project | `<project>/qwan.toml` | Shared settings committed with a project. |
| Local overlay | `<project>/.qwan/local.toml` | Personal, machine-specific overrides (ignored by git). |
| Explicit | `--config PATH` / `QWAN_CONFIG` | Replace the user config file for this invocation. |
| Project root | `--project PATH` / `QWAN_PROJECT` | Select the project without changing directory. |

Related local state directories (not configuration):

- `~/.local/share/qwan/` — managed local models registry, saved sessions when
  not project-scoped, shared assets.
- `~/.cache/qwan/` — caches (temporary; safe to delete).
- `~/.local/state/qwan/` — logs/state when enabled.
- `<project>/.qwan/` — project state: sessions, local overlay, benchmark
  history, studio queue, lock files.

## Precedence

Lowest to highest:

1. Built-in defaults.
2. User config (`~/.config/qwan/config.toml`; or `--config PATH` which replaces
   this layer).
3. Project config (`qwan.toml`).
4. Local overlay (`.qwan/local.toml`).
5. Environment variables (`QWAN_*`, `XDG_*` for path resolution, `NO_COLOR`).
6. Command-line flags.
7. Active profile `[profiles.<name>]` values applied on top of the user config
   when `--profile NAME` is given (before project/local/CLI).

If a higher-priority value is invalid, the CLI reports a config diagnostic and
exits `4`; it does not silently ignore it.

## TOML schema

Unknown keys are rejected by `qwan config validate` (warnings) and `--strict`
(failure). All keys are optional unless marked.

```toml
[project]
name = "my-project"
spec = "model.qms"
dataset = "data/train.bin"
output = "out/model.qbin"

[compiler]
out = "out/model.qbin"
quantization = "fp32"        # fp32 | int8 | int4
alignment = 64               # 64 | 128 | 256 | 512
include_tokenizer = true
include_index = true
include_patterns = true
manifest = "out/model.manifest.json"
threads = 1
strict = false
force = false

[runtime]
threads = 1
max_context = 4096
verify_checksums = true
strict = false

[training]
checkpoint = "out/run.ckpt"
epochs = 1
batch_size = 1
micro_batch_size = 1
grad_accum = 1
lr = 0.0003
optimizer = "adamw"          # sgd | adamw
momentum = 0.0
weight_decay = 0.0
seed = 0
shuffle = true
drop_last = false
max_steps = 0
max_seq_len = 0
eval_every = 1
early_stop_patience = 0
early_stop_min_delta = 0.0
checkpoint_every_steps = 0
checkpoint_every_epochs = 0
json_logs = false

[chat]
model = "out/model.qbin"     # or a registered model name
mode = "chat"                # chat | code | explain | concise
system = "You are QWAN, a local assistant. Be concise and helpful."
session = ""                 # empty = new timestamped session
max_context = 4096
max_tokens = 512
temperature = 0.7
top_p = 0.95
stream = true

[serve]
host = "127.0.0.1"
port = 8080
workers = 1                  # global config schema default; ServeConfig default is 4
max_connections = 128
cors_origins = []            # global config schema; ServeConfig defaults to ["*"]
request_timeout = 30.0

[bench]
suite = "latency"
iterations = 10
warmup = 2
batch_sizes = [1]
seq_lens = [128]
threads = [1]

[ui]
theme = "qwan-dark"
glyph_mode = "auto"          # auto | ascii | unicode | nerd
color = "auto"               # auto | always | never
tui = true

[paths]
compiler = ""                # empty = auto-detect qwan-compile on PATH
runtime = ""                 # empty = auto-detect qwan-run on PATH
models_dir = ""              # empty = XDG data qwan/models
state_dir = ""               # empty = project .qwan or XDG state

[plugins]
paths = []                   # local directories/files to search (trusted only)
enabled = []                 # explicit allowlist of plugin names

[plugins.settings.<name>]
# Free-form settings passed to one local plugin.
```

### Profiles

Define named variants in the user config:

```toml
[profiles.fast]
[profiles.fast.runtime]
threads = 8

[profiles.ci]
[profiles.ci.ui]
tui = false
color = "never"
```

```sh
qwan --profile fast bench out/model.qbin
qwan --profile ci compile model.qms --check
```

Profile values are merged over the user config; project/local/CLI still win.

## Using `qwan config`

```sh
qwan config path
qwan config list --show-origin
qwan config get compiler.alignment
qwan config set compiler.alignment 128 --project .
qwan config set training.epochs 5 --local
qwan config unset training.epochs --local
qwan config edit --global
qwan config validate --project .
qwan config reset --local --yes
```

Scope flags: `--global` (user config, default for writes unless overridden),
`--project [PATH]` (project `qwan.toml`), `--local` (project local overlay).
`--json` works with `list`/`get`; `--dry-run` shows the file change without
writing. Values are parsed as TOML types (integers, floats, booleans, arrays,
strings); quote strings containing spaces in TOML syntax.

## Environment variable reference

| Variable | Equivalent/use |
| --- | --- |
| `QWAN_CONFIG` | `--config` |
| `QWAN_PROJECT` | `--project` |
| `QWAN_COMPILER` | `paths.compiler` |
| `QWAN_RUNTIME` | `paths.runtime` |
| `QWAN_DEFAULT_MODEL` | default model for chat/serve/bench/studio |
| `QWAN_NO_TUI` | `ui.tui = false` |
| `QWAN_GLYPH_MODE` / `QWAN_GLYPHS` | `ui.glyph_mode` |
| `QWAN_NERD_FONT` | opt in to Nerd Font glyphs when supported |
| `NO_COLOR` | `ui.color = "never"` (when `color = "auto"`) |
| `QWAN_LOG_LEVEL` | log threshold |
| `QWAN_SERVE_TOKEN` / `QWAN_SERVE_AUTH_TOKEN` | `serve.auth_token` shared bearer token for `qwan serve` (prefer env over storing secrets in files) |
| `QWAN_SERVE_*` | `qwan serve` configuration overrides (`HOST`, `PORT`, `MODEL`, `WORKERS`, `CORS_ORIGINS`, `ADAPTER`, `MAX_BODY_BYTES`, `LOG_FORMAT`, …); see the [Serving guide](serving.md#configuration) |
| `QWAN_SEED` | default seed for training/bench when supported |
| `QWAN_HOME` | base data directory when XDG vars are unset |
| `XDG_CONFIG_HOME` | config root (`$XDG_CONFIG_HOME/qwan/config.toml`) |
| `XDG_DATA_HOME` | data root (`$XDG_DATA_HOME/qwan/`) |
| `XDG_CACHE_HOME` | cache root (`$XDG_CACHE_HOME/qwan/`) |
| `XDG_STATE_HOME` | state root (`$XDG_STATE_HOME/qwan/`) |
| `EDITOR` / `VISUAL` | editor for `qwan config edit` |

## Configuration recipes

**Work fully offline/non-interactive in CI:**

```toml
[ui]
tui = false
color = "never"

[compiler]
strict = true
force = false
```

```sh
QWAN_NO_TUI=1 qwan --profile ci compile model.qms --check
```

**Run on a 4-thread machine:**

```toml
[runtime]
threads = 4

[compiler]
threads = 4
```

**Point at locally built engine binaries:**

```toml
[paths]
compiler = "/home/me/qwan/build/qwan-compile"
runtime = "/home/me/qwan/build/qwan-run"
```

## Validation and security

- `qwan config validate` checks syntax, unknown keys, enum values, numeric
  ranges (e.g. `alignment` must be 64/128/256/512; `port` 1–65535; `lr > 0`),
  and conflicting settings.
- `qwan serve --config FILE` uses its own flat `ServeConfig` mapping (JSON, or
  TOML on Python 3.11+), distinct from the global TOML `[serve]` table.
- Do not store serve tokens in committed config files; prefer
  `QWAN_SERVE_TOKEN` / `QWAN_SERVE_AUTH_TOKEN` or a permission-restricted
  config (`chmod 600`). `ServeConfig.to_dict()` redacts the token by default.
- `qwan config` never fetches remote configuration and does not expand
  environment variables inside TOML values except documented path `~`/`$VAR`
  handling for path keys. Use environment variables for secrets.
- Local plugin paths are trusted code; see [Plugins](plugins.md).

## Next steps

- [CLI reference](../cli-reference.md#qwan-config)
- [Plugins](plugins.md)
- [Troubleshooting](troubleshooting.md)

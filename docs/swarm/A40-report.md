# A40 Report — Examples, demo workspace, and terminal casts (Run 2)

Owner: A40. Wrote only under `examples/` and `docs/swarm/A40-report.md`. No
compile, build, run, test, check, lint, or git command was executed; all
verification was by reading source, docs, and the authored files.

## What shipped

### Runnable example scripts

- `examples/01-quickstart.sh` — version, `doctor --plain`, copy the demo
  workspace, compile `model.qms`, run one prompt with `qwan run`.
- `examples/02-compile-model.sh` — compile `tiny-mlp`, `tiny-classifier`, and
  `tiny-embedder`; inspect model summaries and tensor tables; optional output
  directory as `$1`.
- `examples/03-train-demo.sh` — compile the demo model, doctor, two-epoch
  `qwan train --no-tui`, inspect the bank and any checkpoint banks.
- `examples/04-chat-session.sh` — scripted `qwan chat` session (here-doc with
  `/help`, prompts, `/stats`, `/clear`, `/quit`) using `--backend echo
  --plain --no-save --store`, then one-shot `qwan run`.
- `examples/06-doctor-and-serve.sh` — doctor, compile, background
  `qwan serve` on loopback, readiness loop, `curl` checks for `/v1/health`,
  `/v1/models`, `/v1/chat/completions`, and cleanup trap.
- `examples/07-config-and-models.sh` — isolated project/XDG/model-registry
  state via `XDG_CONFIG_HOME`, `QWAN_HOME`, `QWAN_MODELS_DIR`; exercises
  `config path/list/get/set/validate` and `models ls/import/info/tag/export`.

All scripts stay inside `examples/.demo-run/` or `examples/.demo-out/` at
runtime and reset their own subdirectory on each run.

### Sample models

- `examples/models/tiny-mlp.qms` — inline-weight biased linear layer.
- `examples/models/tiny-classifier.qms` — linear, gelu, linear with
  cross-entropy loss.
- `examples/models/tiny-embedder.qms` — byte-level tokenizer, embedding,
  RMSNorm, projection.
- `examples/demo-workspace/model.qms` — `TinyStoryLM` with residual block and
  a complete `train` block.

All specs use byte-level tokenizers (`vocab_size = 268`, `merge_count = 0`)
and `zeros()`/`ones()`/inline initializers, so they need no external weight
files.

### Sample config and demo workspace

- `examples/qwan.toml` — schema-compatible standalone user config covering
  all sections in `cli/src/commands/config/schema.py`.
- `examples/demo-workspace/qwan.toml` — project config following the
  `qwan init` generated shape (including `schema = 1`, `[project]`, `[model]`,
  `[dataset]`) plus schema-compatible `[general]` and `[compile]` sections.
- `examples/demo-workspace/data/train.txt` — short story corpus.
- `examples/demo-workspace/data/prompts.jsonl` — sample prompts.
- `examples/demo-workspace/README.md` and `.gitignore`.

### TUI walkthrough and casts

- `examples/05-inspect.tui.txt` — illustrative 100x30 inspect workbench
  screens: overview, tensor table, tensor stats/histogram, graph tab, and
  the plain-text fallback.
- `examples/casts/01-splash-studio.cast` — splash, Studio home, workspace
  discovery.
- `examples/casts/02-compile-inspect.cast` — compile `tiny-mlp.qms`, model
  summary, tensor table.
- `examples/casts/03-train-demo.cast` — live trainer, epoch metrics,
  checkpoints.
- `examples/casts/04-chat-session.cast` — chat banner, `/help`, streamed
  echo reply, `/stats`, `/temp`, `/clear`, second prompt, `/save`, `/quit`.
- `examples/casts/05-doctor-serve.cast` — `doctor --plain`, compile, serve
  startup, `/v1/health`, `/v1/models`, `/v1/chat/completions`, shutdown.

All casts are Asciinema v2 JSONL: header line with dimensions/title/env,
followed by `[time, "o", text]` events with nondecreasing timestamps, ANSI
color sequences, and `\r\n` output. They are scripted illustrations, not
captured runs from a real machine.

### Documentation

- `examples/README.md` — requirements, directory map, per-script details,
  exact commands, sample specs/configs, demo workspace usage, cast playback
  (`asciinema play examples/casts/<file>.cast`), and troubleshooting.
- This report.

## CLI contracts used

Verified against checked-in source where it exists:

- `cli/src/commands/chat/cli.py` — `--model/-m`, `--backend auto|echo|stdio`,
  `--plain`, `--no-save`, `--store`, `--continue`, `--export`, `--no-banner`;
  `qwan chat` takes the model via `--model` (not positional) and the demo
  backend is `--backend echo`.
- `cli/src/commands/chat/slash.py` — `/help`, `/model`, `/clear`, `/save`,
  `/load`, `/sessions`, `/system`, `/temp`, `/stats`, `/export`, `/quit`.
- `cli/src/commands/compile/cli.py` — `qwan compile <spec.qms> --out <bank>`.
- `cli/src/commands/train/cli.py` — `--dataset`, `--epochs`, `--batch-size`,
  `--seed`, `--checkpoint-dir`, `--no-tui`.
- `cli/src/commands/inspect/model/__init__.py` — `qwan inspect model <bank>`
  with `--tui`, `--plain`, `--no-tui`; `inspect tensors` prints the tensor
  directory (TUI is on the model explorer, so the earlier tensors `--tui`
  hint was removed).
- `cli/src/commands/models/cli.py` — actual subcommands are `ls`, `info`,
  `rm`, `import [--name]`, `export`, `tag`, `trash`, `index`, `browse`/`tui`.
  Script 07 uses these rather than the older `list/show/remove/path/verify`
  wording in `docs/cli-reference.md`.
- `cli/src/commands/config/schema.py` — validated all keys used in
  `examples/qwan.toml`; removed the non-schema `schema = 1` key from that
  standalone user-config sample.
- `cli/src/commands/studio/cli.py` — `--workspace` exists for the studio hint.
- `docs/cli-reference.md`, `docs/guides/serving.md`, `docs/guides/config.md`,
  `docs/guides/inspecting.md` — used for `config` and `serve` command shapes
  and HTTP routes.

## Verification performed

- Read all authored files after writing.
- Cross-checked every referenced command and flag against the source/docs
  above.
- Replaced the invalid `qwan inspect tensors --tui` suggestion in
  `02-compile-model.sh`, `02-compile-inspect.cast`, and
  `05-inspect.tui.txt`.
- Changed the serve script/cast health endpoint to the documented
  `/v1/health`.
- Confirmed the forbidden third-party model terms do not appear in any
  authored example or this report.
- Casts were generated as JSON objects per event (so escaping and JSONL
  structure are well formed) and timestamps were asserted nondecreasing at
  generation time; no player execution was performed.

## Open items and uncertainties

- **`qwan config` and `qwan serve` implementations:** at inspection time only
  support modules existed (`cli/src/commands/config/{schema,io,paths,...}.py`,
  `cli/src/commands/serve/{config,metrics}.py`), not the command entry
  points. Script 07 and script 06 follow `docs/cli-reference.md` /
  `docs/guides/*` (`config path/list/get/set/validate --project`, `serve
  --model --host --port`, `/v1/health`, `/v1/models`,
  `/v1/chat/completions`). Reconcile flags/routes if the landed CLI differs.
- **Docs vs. landed `models` CLI:** `docs/cli-reference.md` describes
  `list/show/register/remove/path/verify/prune`, while
  `cli/src/commands/models/cli.py` implements `ls/info/rm/import/export/tag/
  trash/index/browse`. The example uses the landed implementation. Docs and
  CLI should be reconciled by their owners.
- **Config sample shape mismatch:** `qwan init` writes `schema = 1`,
  `[project]`, `[model]`, `[dataset]` into project `qwan.toml`, which are not
  keys in `cli/src/commands/config/schema.py`. The demo workspace keeps that
  generated project shape as the init-compatible sample; the standalone
  `examples/qwan.toml` is strict schema-only.
- **`inspect tensors --tui`:** only the model explorer exposes the TUI in the
  landed inspect code; docs may later add separate TUI surfaces. Examples now
  point users at `qwan inspect model --tui`.
- **Runtime behavior:** scripts may need minor flag updates if command
  entry points change before release; no end-to-end execution was allowed in
  this swarm pass.

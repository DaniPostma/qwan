# QWAN Studio onboarding

First-run flow for QWAN Studio:

1. **Splash** — welcome, `qwan.json` explainer, “why 1000 knobs?” help, RBNN neural retrieval network + instant-train overview, docs links, examples, skip.
2. **Project** — project name, template (`chat`, `rag`, `train`, `agent`, `custom`), directory, model identifier, description, dataset, checkpoint, git/train/force/dry-run options. Shows the template's directories.
3. **Preset** — curated starting presets (including `neural-rag`, `agent-workbench`, `instant-train`) that fill the template and knob draft.
4. **Knobs** — diff-style review of the high-signal `qwan.json` knobs against schema defaults; edit, toggle, cycle, reset, or skip.
5. **Retrieval** — RBNN neural retrieval network and instant-train intro: choose retrieval mode (`hybrid`, `dense`, `bm25`, `off`), index backend, corpus directory, and instant-train. Skip with defaults never blocks creation.
6. **Ready** — project creation summary, files, directories, `qwan.json` path, quick-action commands (Open in Studio is primary), copy, re-run/reset.

## Run it

```bash
python -m studio.onboarding
python -m studio.onboarding --plain
python -m studio.onboarding --status --json
python -m studio.onboarding --list-presets
python -m studio.onboarding --why-knobs
python -m studio.onboarding --examples
python -m studio.onboarding --preset tiny-lab --name my-model --yes
python -m studio.onboarding --template rag --retrieval hybrid --instant-train --yes
python -m studio.onboarding --template chat --retrieval off --skip-knobs --yes
python -m studio.onboarding --skip-retrieval --yes
python -m studio.onboarding --skip
python -m studio.onboarding --reset
```

Interactive TTY runs launch the Textual UI when Textual is installed. Non-TTY,
`--plain`, `--json`, or a host without Textual uses the plain/Rich renderer and
never blocks for input. Every step accepts skip/continue with defaults.

## Templates

| Template | Init mapping | Directories | Default preset |
|---|---|---|---|
| `chat` | `language-model` | `data`, `compiled`, `out`, `docs` | `local-assistant` |
| `rag` | `embedding` | `corpus`, `data`, `artifacts`, `compiled`, `out`, `docs` | `neural-rag` |
| `train` | `language-model` | `data`, `out`, `compiled`, `docs`, `artifacts` | `instant-train` |
| `agent` | `language-model` | `data`, `tools`, `adapters`, `compiled`, `out`, `docs` | `agent-workbench` |
| `custom` | `blank` | `data`, `compiled`, `out`, `docs` | `blank` |

Legacy template names (`language-model`, `classifier`, `embedding`, `blank`,
`local-assistant`, ...) alias to these canonical templates.

## Retrieval + instant-train

The retrieval step writes validated schema knobs: `retrieval_index.backend.*`,
`retrieval_index.chunking.chunk_size`, `retrieval_index.scoring.top_k`,
`retrieval_index.query.*`, `corpus.sources.*`, `training.loop.enabled/max_steps`,
`adapters.lora.enabled`, and `fast_weights.delta.delta_enabled`. The corpus
directory is created for retrieval-enabled projects.

## State and files

* State: `${XDG_CONFIG_HOME:-~/.config}/qwan/studio/onboarding.json`
* Completion marker: `$QWAN_HOME/onboarding-complete`, or `$QWAN_CONFIG_DIR/onboarding-complete` when set, else `${XDG_STATE_HOME:-${XDG_CONFIG_HOME:-~/.config}}/qwan/onboarding-complete` (matching `shell.splash.context`)
* Overrides: `QWAN_ONBOARDING_STATE`, `QWAN_ONBOARDING_MARKER`, `QWAN_CONFIG_DIR`, `QWAN_ONBOARDING_THEME`
* Project files are written through the defensive `commands.init` adapter (with a local fallback scaffold), then reviewed knobs are written to `<project>/qwan.json`.
* Ready screen primary action: `qwan studio --workspace <project>`.

## Embedding

The package works without Textual for model, validation, persistence, and
rendering. Inside `qwan studio`, the optional view loader can use
`mount(host, context)`, `create_view(context)`, `build_view(context)`,
`make_view(context)`, `create_studio_view(context)`, or `StudioView`.

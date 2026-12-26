# QWAN Studio onboarding

First-run flow for QWAN Studio:

1. **Splash** — welcome, `qwan.json` explainer, “why 1000 knobs?” help, docs links, examples, skip.
2. **Project** — project name, template, directory, model identifier, description, dataset, checkpoint, git/train/force/dry-run options.
3. **Preset** — curated starting presets that fill the template and knob draft.
4. **Knobs** — diff-style review of the high-signal `qwan.json` knobs against schema defaults; edit, toggle, cycle, reset, or skip.
5. **Ready** — project creation summary, files, `qwan.json` path, quick-action commands, copy, re-run/reset.

## Run it

```bash
python -m studio.onboarding
python -m studio.onboarding --plain
python -m studio.onboarding --status --json
python -m studio.onboarding --list-presets
python -m studio.onboarding --why-knobs
python -m studio.onboarding --examples
python -m studio.onboarding --preset tiny-lab --name my-model --yes
python -m studio.onboarding --skip
python -m studio.onboarding --reset
```

Interactive TTY runs launch the Textual UI when Textual is installed. Non-TTY,
`--plain`, `--json`, or a host without Textual uses the plain/Rich renderer and
never blocks for input.

## State and files

* State: `${XDG_CONFIG_HOME:-~/.config}/qwan/studio/onboarding.json`
* Completion marker: `$QWAN_HOME/onboarding-complete`, or `$QWAN_CONFIG_DIR/onboarding-complete` when set, else `${XDG_STATE_HOME:-${XDG_CONFIG_HOME:-~/.config}}/qwan/onboarding-complete` (matching `shell.splash.context`)
* Overrides: `QWAN_ONBOARDING_STATE`, `QWAN_ONBOARDING_MARKER`, `QWAN_CONFIG_DIR`, `QWAN_ONBOARDING_THEME`
* Project files are written through the defensive `commands.init` adapter (with a local fallback scaffold), then reviewed knobs are written to `<project>/qwan.json`.

## Embedding

The package works without Textual for model, validation, persistence, and
rendering. Inside `qwan studio`, the optional view loader can use
`mount(host, context)`, `create_view(context)`, `build_view(context)`,
`make_view(context)`, `create_studio_view(context)`, or `StudioView`.

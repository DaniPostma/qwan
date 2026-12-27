# QWAN Studio project wizard

Reusable project-creation view shared by Studio and first-run onboarding.
Five steps: `template → details → preset → preview → ready`.

- **Template** — `chat`, `rag`, `train`, `agent`, or `custom`. Legacy names
  (`language-model`, `classifier`, `embedding`, `blank`, ...) are aliased.
  Templates map to a `commands.init` scaffold, default preset, directories,
  and retrieval defaults.
- **Details** — project name, target directory, model identifier, description,
  dataset, checkpoint, train/git/force/dry-run options.
- **Preset** — curated schema-validated presets (`local-assistant`,
  `neural-rag`, `agent-workbench`, `instant-train`, `tiny-lab`, `blank`, ...).
- **Preview** — RBNN retrieval mode/backend/corpus, instant-train and
  open-in-studio toggles, directory plan, and the knob diff against schema
  defaults.
- **Ready** — created files/directories, `qwan.json` path, and quick actions
  with Open in Studio (`qwan studio --workspace <dir>`) as the primary handoff.

Every step supports skip/continue-with-defaults; skipping never blocks.

## Run

```bash
python -m studio.views.wizard
python -m studio.views.wizard --template rag --name notes --yes
python -m studio.views.wizard --template agent --preset agent-workbench --set retrieval_index.scoring.top_k=8 --yes
python -m studio.views.wizard --template train --instant-train --no-open-studio --yes --plain
python -m studio.views.wizard --list-templates --json
python -m studio.views.wizard --list-presets
python -m studio.views.wizard --show-template rag --plain
python -m studio.views.wizard --name demo --template chat --preview --json
```

On a TTY with Textual installed, the standalone CLI launches `WizardApp`.
Non-TTY, `--plain`, `--json`, `--step`, `--preview`, or hosts without Textual
use the headless controller/renderers and never block for input.

## Package layout

| Module | Role |
|---|---|
| `models.py` | `WizardDraft`, `WizardPreview`, `WizardResult`, `DiffEntry`, step metadata, validation |
| `templates.py` | `TemplateSpec`, canonical template registry, directory planning, init mapping |
| `presets.py` | preset resolution and application onto `WizardDraft` |
| `diff.py` | knob diff preview, grouping, and override application |
| `handlers.py` | `WizardHandlers` UI-agnostic controller (creation, retrieval, handoff) |
| `render.py` | plain-text and Rich renderers for all five screens |
| `screen.py` | optional Textual `WizardView` / `WizardScreen` / `WizardApp` and view factories |
| `app.py` | standalone argparse CLI / `python -m studio.views.wizard` |

## Embedding

```python
from studio.views.wizard import WizardHandlers, render_wizard_plain

handlers = WizardHandlers(cwd=".", initial_draft={"template": "rag", "name": "notes"})
while handlers.step_id != "ready":
    print(render_wizard_plain(handlers))
    assert handlers.next_step()
print(render_wizard_plain(handlers))
```

For Studio, the optional view loader can use `mount(host, context)`,
`create_view(context)`, `build_view(context)`, `make_view(context)`,
`create_studio_view(context)`, or `WizardView`.

Core modules import without Textual or Rich; `screen` symbols are resolved
lazily from the package. Creation reuses the onboarding `InitAdapter`,
`OnboardingStore`, and `write_qwan_json`, so `qwan.json` written by the wizard
is schema-validated and identical in shape to onboarding output.

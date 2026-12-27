# Run A25 report — settings schema, first-run onboarding, project wizard

## Objective

Deliver the consolidated A25 scope entirely inside `cli/`:

1. **Settings schema** — publish `cli/schema/qwan.schema.json` first with the
   full typed knob catalogue plus presets, profiles, validation, and migration
   metadata; publish `cli/docs/spec/settings.md`.
2. **First-run onboarding** — finish the six-step flow
   (`splash → project → preset → knobs → retrieval → ready`) across models,
   catalog/presets, workflow, plain/Rich renderers, optional Textual UI,
   standalone CLI, adapters, state persistence, and documentation.
3. **Project wizard view** — complete `cli/src/studio/views/wizard/` as a
   reusable five-step project-creation package shared with onboarding.
4. **Coordination and report** — update claims/coordination, keep commits
   prefixed `A25:`, and reach the 22-commit floor.

## Scope and constraints honored

- All new A25 changes are confined to `cli/`. No file outside `cli/` was
  created, edited, staged, or committed by this run.
- No compile, build, run, test, check, or lint command was executed (including
  `py_compile`); verification was static review only.
- No third-party AI tooling was used.
- No TODO/FIXME stubs were introduced.
- Every onboarding and wizard step permits skip/continue-with-defaults, and
  non-TTY/headless paths never block for input.
- Commit floor: **25 feature/fix `A25:` commits** in this run plus the report
  and final coordination/status commits (well above the floor of 22 new
  commits; 29 `A25:` commits in repository history including 4 from prior
  runs before this run's finalization commits).

## 1. Settings schema and spec

### `cli/schema/qwan.schema.json` (published first)

- **1110 knobs** across **37 sections** and **185 groups**.
- **24 section aliases** for legacy/short names (for example `sparsity`,
  `index`, `studio`, `keys`).
- `x-qwan-presets` — curated starting presets shared by onboarding and the
  wizard (`local-assistant`, `tiny-lab`, `neural-rag`, `agent-workbench`,
  `instant-train`, `blank`, plus existing curated presets).
- `x-qwan-profiles` — layered settings profiles.
- `x-qwan-validation` — schema-level validation metadata.
- `x-qwan-migration` — migration notes/version mapping.
- `retrieval_index.*`, `corpus.sources.*`, `training.loop.*`,
  `adapters.lora.enabled`, and `fast_weights.delta.delta_enabled` knobs used
  by the retrieval/instant-train steps are present and schema-valid.

### `cli/docs/spec/settings.md`

- Documents the 1110-knob catalogue, section/alias layout, preset/profile
  layers, validation rules, and migration behavior.
- Explains RBNN (local hybrid lexical + dense neural retrieval network) and
  instant-train (short warm start with LoRA adapters and fast delta weights).

## 2. First-run onboarding (`cli/src/studio/onboarding/`)

### Flow

`FLOW_STEPS = ("splash", "project", "preset", "knobs", "retrieval", "ready")`

1. **Splash** — welcome, `qwan.json` explainer, “why 1000 knobs?” help, RBNN
   and instant-train overview, docs links, examples, skip.
2. **Project** — project name, wizard template, directory, model identifier,
   description, dataset, checkpoint, train/git/force/dry-run options, plus
   template directory preview.
3. **Preset** — curated presets including `neural-rag`, `agent-workbench`,
   and `instant-train`; applying a preset fills template, knob draft, and
   retrieval defaults.
4. **Knobs** — diff-style review against schema defaults; edit/toggle/cycle/
   reset or skip. Skipping knob review jumps to the retrieval step.
5. **Retrieval** — RBNN retrieval mode (`hybrid`, `dense`, `bm25`, `off`),
   backend (`builtin`, `ann`, `exact`, `disk`), relative corpus path, and
   instant-train. Applying writes schema-valid retrieval/training/adapter
   knobs. Skip restores preset defaults and continues to creation.
6. **Ready** — creation summary, files/directories, `qwan.json` path,
   quick actions with **Open in Studio** (`qwan studio --workspace <dir>`) as
   the primary action, plus compile/train/retrieval-index/doctor/docs
   secondaries, copy, re-run/reset, and quit.

Creation happens on the retrieval → ready transition after
`apply_retrieval_knobs()`. Skip paths never block project creation.

### Canonical templates

| Wizard template | Legacy init mapping | Directories | Default preset | Retrieval default |
|---|---|---|---|---|
| `chat` | `language-model` | `data`, `compiled`, `out`, `docs` | `local-assistant` | `off` |
| `rag` | `embedding` | `corpus`, `data`, `artifacts`, `compiled`, `out`, `docs` | `neural-rag` | `hybrid` |
| `train` | `language-model` | `data`, `out`, `compiled`, `docs`, `artifacts` | `instant-train` | `off` |
| `agent` | `language-model` | `data`, `tools`, `adapters`, `compiled`, `out`, `docs` | `agent-workbench` | `off` |
| `custom` | `blank` | `data`, `compiled`, `out`, `docs` | `blank` | `off` |

Legacy template names (`language-model`, `classifier`, `embedding`, `blank`,
etc.) remain accepted through `TEMPLATE_ALIASES`. `init_template_for()` maps
canonical templates to `commands.init` scaffold names.

### Modules touched

- `models.py` — retrieval step metadata, template metadata/aliases/directories/
  init mapping, retrieval fields on draft/profile, retrieval validation and
  normalization, `open_in_studio_command()`.
- `catalog.py` — retrieval knobs, new presets and aliases, RBNN/instant-train
  explainer content, `retrieval_intro()`.
- `workflow.py` — retrieval validation/navigation, `skip_knob_review()` and
  `skip_retrieval()`, profile persistence of retrieval/template fields,
  Open-in-Studio primary action.
- `render.py` — retrieval screen plain/Rich renderers, new template copy,
  RBNN/instant-train copy, retrieval fields and directory summary on ready.
- `ui.py` — `RetrievalStep`, controls and key bindings, template selector
  information, open-studio ready action, optional Textual handling.
- `app.py` — `--retrieval`, `--retrieval-backend`, `--corpus-path`,
  `--instant-train/--no-instant-train`, `--open-studio/--no-open-studio`,
  `--skip-retrieval`, six-step headless flow, updated help/JSON payload.
- `adapters.py` — canonical-to-init template mapping, new-template fallback
  scaffolds, template/corpus/artifact directory planning and creation, and
  retrieval/instant-train details in generated `qwan.toml`/`README.md`.
- `state.py` — completion marker/profile includes template, retrieval mode and
  enablement, instant-train, and open-in-studio fields.
- `__init__.py` — exports for new constants/helpers/renderers and lazy
  `RetrievalStep`.
- `README.md` — six-step flow, template table, CLI flags, retrieval fields,
  state files, handoff contract.

### CLI additions

```
--template {chat,rag,train,agent,custom}
--retrieval {hybrid,dense,bm25,off}
--retrieval-backend {builtin,ann,exact,disk}
--corpus-path REL_PATH
--instant-train / --no-instant-train
--open-studio / --no-open-studio
--skip-retrieval
```

Headless (`--yes`) drives all six steps, defaults missing values, and honors
skip flags without prompting. Non-TTY, `--plain`, and `--json` paths never
block for input.

## 3. Project wizard (`cli/src/studio/views/wizard/`)

Steps: `template → details → preset → preview → ready`.

| File | Deliverable |
|---|---|
| `models.py` | `WizardDraft`, `WizardPreview`, `WizardResult`, `DiffEntry`, step metadata, draft/retrieval validation |
| `templates.py` | `TemplateSpec`, `TEMPLATES` registry (`chat`, `rag`, `train`, `agent`, `custom`), directory planning, init mapping, metadata helpers |
| `presets.py` | preset listing/resolution, template filtering, and `apply_preset()` onto `WizardDraft` |
| `diff.py` | `compute_diff()`, `changed_entries()`, `diff_counts()`, grouping, `render_diff_preview()`, `apply_knob_overrides()` |
| `handlers.py` | `WizardHandlers` controller: template/preset/retrieval mutations, knob edit/toggle/cycle/reset, diff preview, validation/navigation, project creation via `InitAdapter`, `qwan.json` via `write_qwan_json`, profile persistence via `OnboardingStore`, next steps/open-in-studio, cancel/reset/snapshot |
| `render.py` | plain-text and Rich renderers for all five screens, JSON snapshot helper |
| `screen.py` | optional Textual `WizardView`/`WizardScreen`/`WizardApp`, template/preset pickers, details form, retrieval mode/backend/corpus/instant-train/open-studio controls, knob diff view, copy and Open in Studio actions, lazy view factories |
| `app.py` | standalone argparse CLI: headless `--yes`, `--plain`, `--json`, `--preview`, `--step`, `--list-templates`, `--list-presets`, `--show-template`, `--show-preset`, `--preset`, repeated `--set PATH=VALUE`/`--knob`, template/details flags, retrieval/instant/open-studio flags, `--skip-knobs`, `--skip-retrieval`, `--skip-all`, `--dry-run`, `--no-state`, `--no-textual` |
| `__main__.py` | `python -m studio.views.wizard` entry point |
| `__init__.py` | public exports plus lazily resolved screen/CLI symbols so the package imports without Textual/Rich |
| `README.md` | step descriptions, CLI examples, module layout, embedding contract |

### Shared contracts

- The wizard shares onboarding's template metadata/aliases, preset catalogue,
  knob catalogue, `InitAdapter`, `OnboardingStore`, and `write_qwan_json`, so
  `qwan.json` and generated scaffolds match between first-run onboarding and
  Studio project creation.
- Creation creates template directories plus `corpus/` when retrieval is
  enabled and `artifacts/` when instant-train is on.
- `ready` exposes Open in Studio (`qwan studio --workspace <dir>`) as the
  primary next step when enabled, with compile/train/retrieval-build/doctor/docs
  as secondary actions.
- Skip/continue-with-defaults is implemented at every step; headless and
  non-TTY paths never block.

## Commit log (25 feature/fix `A25:` commits this run; report and finalization commits follow)

```
896deca A25: preserve explicit retrieval flags and overrides when skipping retrieval in wizard CLI
2db2e35 A25: document project wizard steps, package layout, CLI usage, and embedding contract
dd6dc4e A25: export project wizard models, templates, presets, diff, handlers, renderers, lazy UI/CLI
d339195 A25: add python -m studio.views.wizard entry point
3eeb708 A25: add standalone wizard CLI with headless flow, JSON/plain output, overrides, retrieval flags
46e68dc A25: add optional Textual wizard view, template/preset/retrieval controls, and open-in-studio action
b9af298 A25: add project wizard plain and Rich renderers for all five screens
d89b754 A25: add wizard handlers for templates, presets, retrieval, diff preview, creation, handoff
f5fba0c A25: add wizard knob diff preview, grouping, and override application
dbb3fc5 A25: add project wizard preset resolution and draft application helpers
92653e2 A25: add project wizard template registry, directory planning, and metadata helpers
d4fce3d A25: add project wizard models, diff entries, preview/result types, validation
8985b12 A25: document six-step onboarding, wizard templates, RBNN retrieval, instant-train, open-studio handoff
bca3e33 A25: export retrieval helpers, templates metadata, RetrievalStep, and retrieval renderers
502dc06 A25: persist template, retrieval, instant-train, and open-studio fields in completion marker
34684ed A25: map wizard templates to init, scaffold new templates, create template/corpus dirs
4a08507 A25: add retrieval, corpus, instant-train, open-studio CLI flags and six-step headless flow
21e4037 A25: add Textual retrieval step with RBNN/instant-train controls, new template selector, open-studio ready
39dfa6f A25: render retrieval intro step, new wizard templates, RBNN and instant-train copy, open-studio handoff
8c93816 A25: finish retrieval-aware onboarding flow, skip handling, profile persistence, open-in-studio handoff
d826017 A25: add RBNN and instant-train presets, retrieval knobs, and explainer content
02d6a27 A25: add retrieval step, chat/rag/train/agent/custom templates, RBNN and instant-train draft fields
59c2c41 A25: publish settings spec covering 1110 knobs, RBNN, presets, profiles, validation, migration
577c04c A25: claim first-run onboarding, project wizard, and settings schema paths
b960106 A25: publish cli/schema/qwan.schema.json first with 1110 knobs, profiles, validation, migration
```

## Verification note

Per the run rules, **no compile, build, run, test, check, or lint command was
executed**. Verification was done by static inspection of imports, symbol
names, signatures, schema knob paths, dataclass fields, and cross-module
contracts (for example `InitAdapter.create`, `write_qwan_json`,
`OnboardingStore.complete`, catalog knob paths, template/preset ids, and export
lists). Interactive Textual execution and CLI invocation remain to be verified
by the project's normal CI/test suite.

## Delivered file summary (all under `cli/`)

- Schema/spec: `cli/schema/qwan.schema.json`, `cli/docs/spec/settings.md`.
- Onboarding package: `cli/src/studio/onboarding/{models,catalog,workflow,render,ui,app,adapters,state,__init__}.py`, `cli/src/studio/onboarding/README.md`.
- Wizard package: `cli/src/studio/views/wizard/{models,templates,presets,diff,handlers,render,screen,app,__main__,__init__}.py`, `cli/src/studio/views/wizard/README.md`.
- Coordination/report: `cli/docs/swarm/claims.md`, `cli/docs/swarm/coordination.md`, `cli/docs/swarm/A25-report.md`.

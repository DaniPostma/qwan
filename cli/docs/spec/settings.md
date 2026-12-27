# QWAN Settings Schema (`qwan.json`)

**Owner:** A48 / consolidated A25  
**Status:** published  
**Schema:** `cli/schema/qwan.schema.json`  
**Schema version:** `3.0.0`  
**Schema id:** `https://qwan.local/schema/qwan.schema.json`

## 1. Purpose

`qwan.json` is the complete, typed description of a QWAN project. It records
identity, model shape, inference, quantization, retrieval, training, studio
layout, CLI behavior, paths, logging, privacy, and update policy in one local
file. Nothing in the file calls a hosted service and no setting enables
third-party AI by default.

The bundled schema contains **1,110 leaf knobs across 37 sections and 185
groups**. Every leaf carries:

| Field | Meaning |
|---|---|
| `type` | JSON type: `string`, `integer`, `number`, `boolean`, `array` |
| `minimum` / `maximum` | Numeric bounds where applicable |
| `enum` | Closed choice set where applicable |
| `default` | Validated fallback used when a key is omitted |
| `description` | One-line explanation of what the knob changes |
| `example` | A realistic non-default or representative value |
| `tags` | Section/group discovery tags used by the studio settings browser |

The schema is published at `cli/schema/qwan.schema.json` and is the source of
truth for the onboarding knob catalogue, the studio settings browser, and
validation in `qwan config` / `qwan compile` / `qwan train`.

## 2. Path syntax

Knob paths use dotted `section.group.knob` notation in CLI output, onboarding
review, and schema metadata. The on-disk `qwan.json` nests those segments as
objects:

```
inference.decoding.temperature = 0.7
```

```json
{
  "inference": {
    "decoding": {
      "temperature": 0.7
    }
  }
}
```

Section aliases accepted by tooling and documented in
`x-qwan-section-aliases`:

| Friendly section | Schema section |
|---|---|
| `model` | `model` |
| `inference` | `inference` |
| `quant` | `quant` |
| `sparsity` | `sparsity_moe` |
| `kvcache` | `kvcache` |
| `spec-decode` | `spec_decode` |
| `early-exit` | `early_exit` |
| `batching` | `batching_scheduler` |
| `reasoning` | `reasoning_latent` |
| `personality` | `personality` |
| `tools` | `tools` |
| `training` | `training` |
| `adapters` | `adapters` |
| `scraping` | `scraping_fetch_parse` |
| `corpus` | `corpus` |
| `index` | `retrieval_index` |
| `studio` | `studio_ui` |
| `cli` | `cli` |
| `keys` | `security_signing` |
| `logging` | `logging` |
| `privacy` | `telemetry_privacy` |
| `paths` | `paths` |
| `updates` | `updates_install` |

The full schema also includes `project`, `io`, `kernels_simd_igpu`,
`cot_modes`, `fast_weights`, `onepass`, `online`, `optim`, `fewshot`,
`distill`, `pipeline`, `qbin`, `compiler`, `security_signing`, and
`experiments`.

## 3. Retrieval network and instant-train knobs

The neural retrieval network (RBNN) is configured under `retrieval_index`,
`corpus`, and `scraping_fetch_parse`; instant-train uses `training.loop`,
`training.optimizer`, `adapters`, `fast_weights`, and `pipeline`. High-signal
defaults surfaced during onboarding:

| Knob | Default | Purpose |
|---|---|---|
| `retrieval_index.backend.enabled` | `true` | Enable local index build and query |
| `retrieval_index.backend.index_type` | `bm25` | `bm25`, `dense`, `hybrid`, `sparse`, `minhash` |
| `retrieval_index.backend.backend` | `builtin` | `builtin`, `ann`, `exact`, `disk` |
| `retrieval_index.backend.index_path` | `artifacts/index.qidx` | Compiled local index path |
| `retrieval_index.chunking.chunk_size` | `512` | Target chunk size |
| `retrieval_index.chunking.chunk_overlap` | `64` | Overlap between chunks |
| `retrieval_index.scoring.top_k` | `8` | Scored results per query |
| `retrieval_index.query.cite_sources` | `true` | Attach source references |
| `retrieval_index.query.max_context_chunks` | `8` | Chunks inserted into context |
| `corpus.sources.paths` | `["dataset"]` | Local corpus inputs |
| `corpus.splitting.output_dir` | `artifacts/corpus` | Prepared corpus splits |
| `training.loop.epochs` | `3` | Passes over training data |
| `training.loop.max_steps` | `10000` | Optimizer-step ceiling |
| `adapters.lora.enabled` | `false` | Low-rank instant adaptation |
| `fast_weights.delta.delta_enabled` | `false` | Fast delta weight patches |

Onboarding presets may set a hybrid RBNN index or an instant-train profile.
Every value remains editable later.

## 4. Presets

Presets live under `x-qwan-presets`. Each preset records a description and a
flat map of knob paths to values:

- `local-default` — private local workstation baseline
- `local-minimal` — smallest footprint
- `cpu-fast` — SIMD CPU inference
- `igpu-balanced` — integrated GPU balance
- `throughput` — high-throughput serving
- `low-memory` — quantization and context paging
- `deterministic-ci` — reproducible CI
- `offline-audit` — hardened offline deployment

Onboarding presets (`local-assistant`, `tiny-lab`, `retrieval-notes`,
`neural-rag`, `classifier`, `agent-workbench`, `instant-train`,
`edge-embedder`, `blank`) expand into schema-valid knob values.

## 5. Profiles

Profiles live under `x-qwan-profiles`. A profile may extend one or more
presets or profiles and then override specific values:

```json
{
  "x-qwan-profiles": {
    "prod": {
      "extends": ["local-default", "throughput"],
      "values": { "online.serving.enabled": true }
    }
  }
}
```

Bundled profiles: `local`, `dev`, `ci`, `prod`, `experimental`, `auditor`.
Cycle detection is required; extensions apply in declaration order.

## 6. Validation

`x-qwan-validation` defines the contract:

1. **Unknown keys** — rejected (`E_KNOB_UNKNOWN`), controlled by
   `project.behavior.strict_mode` (default `true`).
2. **Types** — `E_KNOB_TYPE` when a JSON value does not match the leaf type.
   Booleans are never accepted as integers/numbers.
3. **Ranges** — `E_KNOB_RANGE` when a value is outside `minimum`/`maximum`.
4. **Enums** — `E_KNOB_ENUM` when a value is not one of the listed choices.
5. **Presets** — every preset value must resolve to an existing knob and
   satisfy its type and bounds before a project is created.
6. **Profiles** — extensions must not cycle; later values override earlier
   ones in declaration order.
7. **Required on write** — `project.identity.name` and
   `project.identity.slug` are always populated.
8. **Merge order** — schema defaults, preset, extended profile values, project
   `qwan.json`, environment overrides, then CLI flags.

## 7. Migration

`x-qwan-migration` describes idempotent upgrades. Supported versions are
`2.0.0`, `2.1.0`, and `3.0.0`; `project.identity.schema_version` records the
version accepted by the project.

- `2.0.0 -> 2.1.0`: rename legacy tuple-style paths and add
  `project.identity.slug`.
- `2.1.0 -> 3.0.0`: move flat model/runtime keys into section groups and
  introduce profile inheritance.

Renamed paths (also listed in the schema):

| Legacy path | Current path |
|---|---|
| `model.dim` | `model.architecture.hidden_size` |
| `model.layers` | `model.architecture.num_layers` |
| `runtime.batch_size` | `inference.runtime.batch_size` |
| `runtime.num_threads` | `inference.runtime.num_threads` |
| `retrieval.index_dir` | `retrieval_index.backend.index_path` |
| `telemetry.enabled` | `telemetry_privacy.telemetry.enabled` |
| `updates.offline_only` | `updates_install.channels.offline_only` |

Removed keys return a migration hint rather than silently disappearing.
Migration writes a `.bak` copy beside the original file and is safe to run
twice.

## 8. File locations and layering

- Project file: `<project>/qwan.json`
- Generated scaffold settings: `<project>/qwan.toml`
- User config: `${XDG_CONFIG_HOME:-~/.config}/qwan/config.toml`
- Studio onboarding state:
  `${XDG_CONFIG_HOME:-~/.config}/qwan/studio/onboarding.json`

Precedence is defaults -> preset -> profile -> project `qwan.json` ->
environment -> CLI flags. `qwan config validate` reports unknown, out-of-range,
and enum errors with the knob path and fix hint. `qwan config show --effective`
prints the merged result.

## 9. Onboarding contract

Onboarding never asks a new user to read all 1,110 knobs. It:

1. explains the 1000-knob file and why defaults matter;
2. collects project identity and a template (`chat`, `rag`, `train`, `agent`,
   `custom`);
3. lets the user pick a preset that fills the knob draft;
4. reviews only the changed high-signal knobs against schema defaults, with a
   skip option that keeps the preset untouched;
5. introduces the RBNN neural retrieval network and instant-train options;
6. creates the project, writes validated `qwan.json`, and offers an
   open-in-studio handoff.

Every knob remains editable in the studio settings browser or directly in
`qwan.json` after creation.

# QWAN Master Settings (`qwan.json`) — Specification

Status: **normative for Run 3**. Schema: [`schema/qwan.schema.json`](../../schema/qwan.schema.json)
(`$id`: `https://qwan.local/schema/qwan.schema.json`, JSON Schema draft 2020-12).
Scope: the complete local project settings tree in `qwan.json`, its resolution,
validation, presets/profiles, migration, subsystem consumption, and CLI/Studio
integration.

This document defines the master settings contract. Command-specific flags and
the separate CLI command config remain governed by `cli-precedence.md` and the
other `docs/spec/cli-*.md` files; where a master setting is named, this schema is
the authority for the key, type, bounds, default, and example.

---

## 1. Purpose and design

QWAN is a local compiler, runtime, trainer, retrieval stack, serving surface,
CLI, and Studio. The settings tree makes every project-level decision explicit,
typed, inspectable, and reproducible without requiring a hosted service or
external runtime.

The schema is deliberately a **tree of three path components**:

```text
<file>
└── <section>                 project, model, inference, … (37 sections)
    └── <group>               identity, decoding, batching, … (5 per section)
        └── <knob>            a typed, bounded, documented leaf (6 per group)
```

The effective path of a leaf is `section.group.knob`, for example
`inference.decoding.temperature`. The file itself nests the same way:

```json
{
  "inference": {
    "decoding": {
      "temperature": 0.2
    }
  }
}
```

Design requirements:

1. **Strict and typed.** Unknown keys, wrong types, out-of-range values, and
   invalid enum choices are errors, not silent fallbacks.
2. **Safe by default.** Every leaf has a valid default in the schema. An empty
   `qwan.json` resolves to the full local-first baseline.
3. **Local-first.** Network, telemetry, remote registries, updates, and hosted
   calls default to disabled or local paths. Enabling anything outbound is an
   explicit choice.
4. **One name, one meaning.** A knob has exactly one path and one owner section.
   The same concept is never spelled two different ways in two subsystems.
5. **Inspectable provenance.** Every effective value records its layer and
   origin: default, profile/preset, system, user, project, project-local, env,
   or CLI.
6. **Cheap to ignore.** A project can set ten knobs and never see the other
   1100; profiles and presets provide the common bundles.

---

## 2. Why 1000+ knobs?

The schema contains **1110 knobs**, arranged as **37 sections × 5 groups × 6
knobs**. This is not padding or repeated placeholder settings. Each leaf maps to
a real decision in a distinct part of the local stack: a filesystem policy, a
compiler pass, a quantization parameter, a cache eviction rule, a scheduler
limit, a training hyperparameter, a security boundary, or an interface
preference.

The alternative — scattering a few hundred hard-coded constants, ad-hoc
environment variables, and undocumented command flags across C++, Python, and
Studio — would be smaller only on paper:

- **Discoverability.** One schema powers help text, search, generated settings
  UI, JSON export, and diagnostics. `qwan config explain PATH` and the Studio
  Settings view can explain every control without a separate registry.
- **Reproducibility.** A project can be rebuilt on another machine from one
  validated file. Unset knobs resolve to deterministic defaults, not whatever
  happened to be in a shell profile.
- **Subsystem ownership without file-format drift.** Kernel, compiler, trainer,
  retrieval, scraping, serving, Studio, and security teams each own named
  groups and consume an immutable resolved snapshot rather than parsing files.
- **Profiles instead of friction.** Most users start with `local`/`dev`/`ci` or
  a preset such as `low-memory` and override only what matters. The length of
  the full schema is not the length of a typical config.
- **Migration and validation.** Explicit keys and types make versioned
  migration, layer diagnostics, redaction, and compatibility rules possible.

A blank `qwan.json` is valid and inherits every default. A minimal project
usually sets fewer than twenty knobs. The full tree is available for operators,
benchmarkers, and integrators who need exact control.

---

## 3. File discovery and precedence

### 3.1 Canonical locations

The canonical project file is `.qwan/qwan.json` under the project root
(`paths.roots.project_file` default). A root-level `qwan.json` is accepted only
as a compatibility fallback when `.qwan/qwan.json` is absent; when both exist,
`.qwan/qwan.json` wins and the root file is not silently merged.

| Rank (high → low) | Source | Default location | Notes |
|---:|---|---|---|
| 1 | CLI overrides | `--set PATH=VALUE`, mapped command flags | Per invocation only; never persisted unless `config set` is used. |
| 2 | Environment | `QWAN_<SECTION>__<GROUP>__<KNOB>` | Parsed strictly using the leaf type. |
| 3 | Project-local file | `<project>/.qwan/qwan.local.json` | Machine-specific overlay, intended to be gitignored. |
| 4 | Project file | `<project>/.qwan/qwan.json` (fallback `<project>/qwan.json`) | Committed project settings. |
| 5 | User file | `${XDG_CONFIG_HOME:-~/.config}/qwan/qwan.json` on Linux/BSD; platform equivalent on macOS/Windows | Per-user settings. |
| 6 | System file | `/etc/qwan/qwan.json` on Linux/BSD; platform equivalent on macOS/Windows | Administrator defaults. |
| 7 | Active preset/profile overlay | Defined in the schema (`x-qwan-presets`, `x-qwan-profiles`) | Resolved before file layers; see Section 5. |
| 8 | Built-in schema defaults | `default` on every leaf | Always present. |

**Explicit mode.** `--config FILE` (or `QWAN_CONFIG=FILE`) selects exactly one
file. Auto-discovery of the project-local, project, user, and system files is
disabled for that invocation. Precedence is then: CLI overrides > environment >
explicit file > active preset/profile > schema defaults. `--no-config` disables
all file layers; environment and CLI overrides still apply.

Project root discovery starts at `--cwd` if supplied, otherwise the current
directory, and walks upward to the first directory containing `.qwan/` or a
`qwan.json` fallback. It does not merge parent project files above that root.

### 3.2 Merge semantics

Merge is performed recursively at object level:

| JSON shape | Rule |
|---|---|
| Object | Deep merge key by key; an absent higher-layer key inherits the lower-layer value. |
| Scalar (`string`, `number`, `integer`, `boolean`) | Higher layer replaces the lower value wholesale. |
| Array | Higher layer replaces the entire array. Arrays are never concatenated or deduplicated across layers. |
| Unknown key | Error in every loaded layer, including a layer shadowed by a higher one (unless that layer is excluded with `--config`/`--no-config`). |
| Missing key | Resolves from the next lower layer, ending at the schema default. |
| `null` | Not a value type in this schema; using `null` is a type error. |

Duplicate JSON keys within one object are a parse error (QSET002), not
"last one wins". JSON must be UTF-8. Trailing commas and comments are not valid
JSON. `~` at the start of a path value expands to the user's home directory;
other environment interpolation is not performed in values.

### 3.3 Environment mapping

An environment variable addresses a leaf by flattening its three path
components with double underscores:

```text
QWAN_<SECTION>__<GROUP>__<KNOB>
```

Uppercase letters are used; underscores that are part of a component name are
preserved. Examples:

| Leaf path | Environment variable |
|---|---|
| `inference.decoding.temperature` | `QWAN_INFERENCE__DECODING__TEMPERATURE` |
| `project.behavior.offline_only` | `QWAN_PROJECT__BEHAVIOR__OFFLINE_ONLY` |
| `telemetry_privacy.local_only.block_outbound_network` | `QWAN_TELEMETRY_PRIVACY__LOCAL_ONLY__BLOCK_OUTBOUND_NETWORK` |
| `kernels_simd_igpu.igpu.enabled` | `QWAN_KERNELS_SIMD_IGPU__IGPU__ENABLED` |

Environment values are parsed as strict JSON scalars/arrays for their target
type: booleans accept `true`/`false`/`1`/`0`; numbers use JSON number syntax;
arrays use a JSON array literal; strings are used literally (empty string is
valid only where `minLength` allows zero). Invalid environment values produce a
diagnostic naming the variable and target path.

Process-control variables are reserved and are not leaf knobs: `QWAN_CONFIG`,
`QWAN_PROFILE`, `QWAN_NO_PROFILE`, and `QWAN_PRESET`.

### 3.4 CLI overrides

`--set PATH=VALUE` is repeatable and may address any leaf. The value parser uses
the leaf type exactly as in Section 3.3. Common flags (`--model`, `--device`,
`--threads`, `--seed`, `--offline`, `--theme`, and similar command options) are
mapped to leaf paths by the command layer and appear as CLI-origin values in
`config explain`. Flags that control the process itself (`--json`, `--plain`,
`--cwd`, `--config`) are not stored as knobs.

---

## 4. Schema structure

### 4.1 Root and metadata

`schema/qwan.schema.json` is a JSON Schema draft 2020-12 document. The root is
an `object` with `additionalProperties: false`. Its `properties` object has
exactly 37 section properties; each section is an object with
`additionalProperties: false` and five group properties; each group is an object
with `additionalProperties: false` and six leaf properties.

Root annotations (not instance data):

| Keyword | Value | Meaning |
|---|---|---|
| `$schema` | `https://json-schema.org/draft/2020-12/schema` | Dialect. |
| `$id` | `https://qwan.local/schema/qwan.schema.json` | Stable schema identity. |
| `x-qwan-schema-version` | `3.0.0` | Version of this schema document. |
| `x-qwan-knob-count` | `1110` | Exact leaf count (37 × 5 × 6). |
| `x-qwan-path-syntax` | `section.group.knob` | Dotted path convention. |
| `x-qwan-presets` | 8 named overlays | Reusable value bundles (Section 5). |
| `x-qwan-profiles` | 6 named overlays with inheritance | Named project modes (Section 5). |

These `x-qwan-*` keys are schema annotations; they are **not** accepted as
instance keys in `qwan.json` because the root has `additionalProperties: false`.

### 4.2 Leaf shape

Every leaf is a JSON Schema primitive or array descriptor with all of the
following keys:

| Key | Requirement |
|---|---|
| `type` | One of `boolean`, `integer`, `number`, `string`, or `array`. |
| Bounds or enum | Numbers have `minimum` and `maximum`; integers are integral; strings either have `enum` or `minLength`/`maxLength`; booleans have `enum: [true, false]`; arrays have `items`, `minItems`, and `maxItems`. |
| `default` | Present on every leaf and valid under the leaf's own constraints. |
| `description` | Concise statement of the decision controlled. |
| `example` | One valid non-null value that satisfies the constraints. It is illustrative, not applied automatically. |
| `tags` | Exactly two strings: the section name and the group name. |

Example leaf (from `model.architecture`):

```json
"hidden_size": {
  "type": "integer",
  "minimum": 64,
  "maximum": 65536,
  "default": 2048,
  "description": "Hidden-state embedding width.",
  "example": 4096,
  "tags": ["model", "architecture"]
}
```

### 4.3 Naming, units, and numeric conventions

- Path components use lowercase `snake_case`; values that name modes, devices,
  formats, or policies use lowercase enum strings (hyphenated only where it is
  an established codec/mode name).
- Suffixes encode units: `_ms` milliseconds, `_s`/`_seconds` seconds (integer
  where named `_s` in a timeout, otherwise the type's stated range), `_bytes`
  bytes, `_kb`/`_mb`/`_gb` binary-sized memory/storage units, `_tokens` token
  counts, `_pct` percentages on a 0–100 scale.
- Ratios, probabilities, weights, and split fractions use `0`–`1` inclusive
  unless a wider range is explicitly stated.
- Ranges are inclusive. `minimum` and `maximum` are required for numeric leaves
  and `minLength`/`maxLength` for non-enum strings; there are no unbounded
  numeric or string leaves.
- An array default is a complete default array (often `[]`); arrays in a higher
  layer replace the lower array rather than appending.
- Path strings are either absolute, `~`-prefixed, or relative to the project
  root/file location according to `paths.resolution`. Empty string is used only
  where the schema states `minLength: 0` (for example "no override").
- Tags are the stable consumer index: `tags[0]` is the section and `tags[1]` is
  the group. Subsystem resolvers use the dotted path as the only key.

### 4.4 Section catalog

Every section has exactly five groups and six knobs per group (30 leaves).

| # | Section | Groups (6 knobs each) | Primary consumers |
|---:|---|---|---|
| 1 | `project` | identity, workspace, behavior, lineage, governance | CLI context, project loader, compiler metadata, Studio |
| 2 | `model` | architecture, vocabulary, normalization, context, output | A07 tokenizer, A08 frontend, A09 IR, A10 backend, A11–A15 |
| 3 | `io` | files, formats, memory, streaming, safety | A03/A04/A05/A14, CLI file commands |
| 4 | `inference` | decoding, sampling, limits, modes, runtime | runtime executor, `chat`, `serve`, Studio |
| 5 | `quant` | scheme, granularity, calibration, mixed, runtime | A05 tensors, A10 backend, quantized kernels |
| 6 | `sparsity_moe` | sparsity, pruning, moe, routing, kernels | A09 passes, A10/A11 kernels, A15 training |
| 7 | `kvcache` | capacity, layout, eviction, quantization, reuse | A11 attention, A14 loader/scheduler |
| 8 | `spec_decode` | mode, draft, verify, tree, tuning | runtime inference, `serve` |
| 9 | `early_exit` | strategy, confidence, layers, calibration, rollout | runtime inference, calibration tools |
| 10 | `batching_scheduler` | batching, scheduling, queueing, priorities, limits | A14 scheduler, local server |
| 11 | `kernels_simd_igpu` | dispatch, cpu, simd, igpu, memory | A11–A13 kernel dispatch and allocators |
| 12 | `reasoning_latent` | budget, mode, latent, verification, traces | `src/reasoning`, inference, Studio traces |
| 13 | `cot_modes` | prompting, formats, control, verification, safety | chat prompt builder, reasoning runtime |
| 14 | `personality` | identity, tone, style, boundaries, memory | chat prompt builder, session memory |
| 15 | `tools` | registry, execution, sandbox, formats, policy | tool dispatcher, CLI tool commands |
| 16 | `training` | loop, optimizer, data, precision, checkpoints | A15 trainer, `train` command |
| 17 | `fast_weights` | format, loading, delta, cache, safety | A05/A14 loader, fast-weight cache |
| 18 | `adapters` | lora, serving, registry, routing, lifecycle | runtime adapter loader, local serving |
| 19 | `onepass` | mode, streaming, cache, quality, output | long-context execution path |
| 20 | `online` | serving, transport, safety, resilience, observability | local `serve` bridge and HTTP surface |
| 21 | `optim` | memory, compute, graph, fusion, compile | A09 graph passes, A11 kernels, compiler |
| 22 | `fewshot` | selection, formatting, budget, evaluation, stores | prompt builder, retrieval, evaluation |
| 23 | `distill` | teacher, student, loss, schedule, data | A15 trainer, distillation command |
| 24 | `pipeline` | stages, orchestration, caching, validation, recovery | build/compile/train/package orchestration |
| 25 | `retrieval_index` | backend, chunking, scoring, fusion, query | A04 index, `docs`/retrieval query path |
| 26 | `scraping_fetch_parse` | fetch, robots, parse, browser, storage | `src/scrape`, ingest commands |
| 27 | `corpus` | sources, cleaning, splitting, dedup, stats | dataset preparation, tokenizer training |
| 28 | `qbin` | format, sections, compression, integrity, writer | A02/A03 format, A10 writer, A14 loader |
| 29 | `compiler` | frontend, ir, optimization, backend, diagnostics | A08 frontend, A09 IR, A10 backend |
| 30 | `studio_ui` | appearance, layout, motion, views, accessibility | Studio shell, views, settings preview |
| 31 | `cli` | behavior, output, shell, commands, prompting | CLI parser, renderers, plugins, prompts |
| 32 | `paths` | roots, models, artifacts, tmp, resolution | path resolver, config discovery, commands |
| 33 | `logging` | destinations, levels, rotation, format, audit | logging facade, audit trail |
| 34 | `telemetry_privacy` | telemetry, consent, redaction, retention, local_only | telemetry hooks, redaction, network policy |
| 35 | `updates_install` | channels, checks, install, removal, rollback | installer/updater commands and scripts |
| 36 | `security_signing` | signing, verification, secrets, policy, sandbox | signature verifier, secret provider, sandbox |
| 37 | `experiments` | flags, rollout, benchmarks, compare, safety | benchmark harness, feature gates |

---

## 5. Presets, profiles, and inheritance

Presets and profiles are **schema-defined overlays** stored under
`x-qwan-presets` and `x-qwan-profiles`. Each has a `description` and a `values`
object keyed by full dotted leaf paths. Profiles additionally have an ordered
`extends` list whose entries may name a preset or another profile.

### 5.1 Built-in presets

| Preset | Purpose | Representative overrides |
|---|---|---|
| `local-default` | Private local workstation baseline | offline mode, strict mode, telemetry off, model verification on |
| `local-minimal` | Smallest footprint | batch size 1, 2 threads, small KV cache, small logs |
| `cpu-fast` | SIMD-capable CPU execution | CPU backend, auto ISA, autotune, auto matmul |
| `igpu-balanced` | Integrated GPU balance | iGPU enabled, iGPU device, 512 MB shared memory, speculation off |
| `throughput` | High-throughput local serving | larger batches, continuous batching, speculation, streaming off |
| `low-memory` | Constrained memory | quantization on, 4-bit weights, smaller KV cache, checkpoint activations |
| `deterministic-ci` | Reproducible CI | strict mode, deterministic runtime, warnings as errors, JSONL logs |
| `offline-audit` | Hardened offline deployment | outbound blocking, signing, audit log, offline updates |

### 5.2 Built-in profiles

| Profile | Extends | Adds |
|---|---|---|
| `local` | `local-default` | No additional values; baseline selection. |
| `dev` | `local-default` | `project.behavior.default_profile=dev`, debug logging, temperature 0.7 |
| `ci` | `deterministic-ci` | `default_profile=ci`, JSON non-TTY output, no destructive confirms |
| `prod` | `local-default`, `throughput` | `default_profile=prod`, online serving on, audit log, info logging |
| `experimental` | `dev` | `default_profile=experimental`, experimental flags, latent hybrid mode, one-pass on |
| `auditor` | `offline-audit` | prompt audit off, tool verification on, dry-run removal default |

`extends` is processed left-to-right, then the profile's own `values` are applied
last. A named overlay may be extended by another profile; duplicate values are
replaced at the later position. An unknown overlay name, an inheritance cycle, a
duplicate cycle edge, or a `values` key that is not a valid leaf path is an
error (QSET007/QSET008).

### 5.3 Selection and effective order

1. `--profile NAME` chooses the active profile; `--no-profile` chooses no
   profile and conflicts with an explicit `--profile`.
2. Otherwise `QWAN_PROFILE` selects the profile; `QWAN_NO_PROFILE=1` suppresses
   profiles (environment conflict without a resolving flag is QSET011).
3. Otherwise the effective `project.behavior.default_profile` from the merged
   base file layers selects one of `local`, `dev`, `ci`, `prod`, `experimental`,
   or `auditor`.
4. If no file exists and no selector is given, `local` applies.

`--preset NAME` is repeatable and applies one or more presets after the active
profile within the same overlay tier; later `--preset` entries override earlier
ones. Presets and profiles sit **below file layers** (rank 7 in Section 3.1).
An explicit value in a project or user file therefore wins over a preset or
profile value; environment and CLI overrides win over everything. This keeps
profiles as reproducible defaults rather than a hidden higher-priority file.

Selection provenance is recorded per leaf: `{source: "profile", profile: "dev",
via: ["local-default"]}` or `{source: "preset", preset: "low-memory"}`.

---

## 6. Validation and diagnostics

### 6.1 Validation phases

1. **Discovery and parse.** Locate layers, enforce UTF-8, parse JSON, reject
   duplicate keys, check size/read/permission failures.
2. **Schema validation.** Walk every loaded file and every profile/preset
   value against the schema: types, enums, bounds, lengths, array limits, and
   unknown keys. All errors are collected up to the configured diagnostic limit
   (default 100).
3. **Selection and inheritance.** Resolve profile/preset names, `extends`, and
   cycle checks; detect conflicting process selectors.
4. **Merge and semantic checks.** Deep-merge in precedence order, apply strict
   environment/CLI parsing, detect secret material in files, and check migration
   version requirements.

Validation is eager for all loaded layers. A lower shadowed layer with an
invalid value still fails validation, because a future override removal must not
silently activate corrupt settings. Only layers excluded by `--config` or
`--no-config` are skipped.

### 6.2 Diagnostic model

Diagnostics are structured records with these fields:

| Field | Meaning |
|---|---|
| `code` | Stable `QSETnnn` identifier. |
| `severity` | `error` or `warning`. |
| `file` | Source filename, or `<env>`/`<cli>`/`<schema>`. |
| `layer` | `default`, `profile`, `preset`, `system`, `user`, `project`, `project-local`, `explicit`, `env`, or `cli`. |
| `path` | Dotted path plus JSON Pointer, e.g. `inference.decoding.temperature` (`/inference/decoding/temperature`). |
| `message` | Human-readable explanation. |
| `expected` | Expected type, enum, range, or shape. |
| `actual` | Actual value or redacted placeholder; never prints secrets. |
| `suggestion` | Optional nearest valid key or constraint hint. |

Stable codes:

| Code | Meaning |
|---|---|
| `QSET001` | Configuration file unreadable, missing when explicitly named, invalid UTF-8, or invalid path. |
| `QSET002` | JSON syntax error or duplicate object key. |
| `QSET003` | Unknown section, group, or knob; nearest-key suggestion when available. |
| `QSET004` | Wrong type, wrong array item type, or `null` used as a value. |
| `QSET005` | Value not in the allowed enum. |
| `QSET006` | Numeric bound, string length, or array length violation. |
| `QSET007` | Unknown profile/preset, invalid `extends`, or inheritance cycle. |
| `QSET008` | A profile/preset value violates the target leaf schema. |
| `QSET009` | Secret material detected in a configuration file or exported override. |
| `QSET010` | Unsupported or future schema version, or migration required. |
| `QSET011` | Conflicting selectors or layers (for example `--profile` with `--no-profile`). |
| `QSET012` | Internal schema-authoring defect: a default, example, or preset violates its own schema. |

Human output uses `file:path: severity[code]: message` with optional expected,
actual, and suggestion lines. `--json` emits a JSON object with `diagnostics`
and `valid`; JSONL emits one record per line. Configuration failures exit with
status **3**, matching the CLI config error contract; selector conflicts that
are usage errors exit with status **2** when no config layer is involved. A
successful validation with warnings exits 0.

Warnings include the legacy root `qwan.json` fallback being used and an
importer skipping comments/metadata. Any unknown key is an error, never a
warning.

### 6.3 Secret detection

A literal credential, bearer token, private key block, or value matching the
secret provider patterns in a JSON string is rejected with QSET009 unless the
leaf is explicitly a **path or identifier** leaf (for example
`security_signing.signing.key_path`). Diagnostics never echo a suspected secret:
`actual` is replaced with `"[REDACTED]"`. See Section 10.

---

## 7. Versioning and migration

### 7.1 Versions

- The schema document version is `x-qwan-schema-version = "3.0.0"`.
- A project file declares `project.identity.schema_version` with allowed values
  `2.0.0`, `2.1.0`, and `3.0.0`; new files MUST write `3.0.0`.
- A normal 3.0 reader accepts `3.0.0` files. Files declaring `2.0.0` or `2.1.0`
  require an explicit migration pass before normal resolution and report
  QSET010 with the command to run. A file declaring an unknown or future version
  is rejected with QSET010.
- Schema minors add optional knobs, default-preserving clarifications, or new
  presets/profiles. Renames, removals, type changes, bound tightening that
  invalidates a previously valid value, or changed default semantics require a
  major schema version and a migration path.
- Adding knobs updates `x-qwan-knob-count`, the section catalog in this spec,
  and the release report. The exact current count is 1110.

### 7.2 Migration procedure

`qwan config migrate` (equivalently the import path's `--migrate`) performs a
deterministic, offline migration:

1. Read and parse the source file without modifying it.
2. Apply ordered version steps (`2.0.0 → 2.1.0 → 3.0.0`). Each step maps known
   legacy ungrouped or renamed keys to canonical `section.group.knob` paths,
   supplies the documented default for a newly split key, and leaves already
   valid canonical keys unchanged.
3. Validate the entire result against the current schema. Unknown legacy keys,
   ambiguous renames, and incompatible values fail with QSET003/QSET010; there
   is no silent drop.
4. Write the migrated `project.identity.schema_version = "3.0.0"` and atomic
   output. In-place migration requires a backup (default
   `<file>.bak.<timestamp>`), preserves permissions, and only replaces the target
   after validation succeeds.

`qwan config validate` never mutates a file. Migration never fetches a remote
mapping table and never consults a hosted service; mappings are shipped with
the local CLI and schema package.

---

## 8. Settings-to-subsystem consumption mapping

The resolver is the single reader of `qwan.json`. Subsystems receive an
immutable effective snapshot (or a typed section/group view) and MUST NOT open
configuration files directly. Each value is fetched by canonical dotted path;
provenance is available for diagnostics and Studio display.

| Consumer area | Code/spec area | Sections consumed | How values are used |
|---|---|---|---|
| Tokenizer | `src/tokenizer`, `tokenizer.md` | `model.vocabulary`, `corpus` | Vocabulary size, tokenizer mode, special IDs, normalization, corpus splits and dedup. |
| Compiler frontend | `src/compiler/frontend`, `model-spec-language.md` | `compiler.frontend`, `compiler.diagnostics`, `paths` | Syntax strictness, import paths, AST limits, diagnostic format and limits. |
| IR and passes | `src/compiler/ir`, `src/compiler/backend`, `neural-ir.md` | `model.architecture`, `model.normalization`, `optim.*`, `quant`, `sparsity_moe`, `early_exit.layers`, `compiler.ir`, `compiler.optimization`, `compiler.backend` | Shape/type checks, folding, fusion, quantization registration, sparse patterns, target emission. |
| Format and writer | `src/qbin`, `qbin-v2.md` | `qbin.*`, `io.*`, `paths.models`, `paths.artifacts`, `security_signing.signing` | Container sections, ordering, compression, checksums, atomic writes, signatures. |
| Runtime loader | `src/runtime`, `qbin-v2.md` | `io`, `fast_weights`, `adapters`, `kvcache`, `security_signing`, `paths` | Mapping, zero-copy access, lazy weights, adapter mounting, cache allocation, verification. |
| Kernels and accelerators | `src/runtime`, kernel agents | `kernels_simd_igpu`, `optim.compute`, `optim.memory`, `quant.runtime`, `sparsity_moe.kernels`, `kvcache.layout` | Backend, ISA, thread count, tile size, arena, dequantization, sparse/expert kernels. |
| Scheduler and serving | `src/runtime`, `cli/src/commands/serve`, `cli/src/shell` | `batching_scheduler`, `online`, `inference.limits`, `kvcache.capacity`, `kvcache.reuse` | Queueing, continuous batching, prefill chunks, limits, transport, rate limits, health checks. |
| Chat and generation | chat module, prompt builder, runtime | `inference.decoding`, `inference.sampling`, `inference.modes`, `inference.runtime`, `kvcache`, `spec_decode`, `early_exit`, `cot_modes`, `personality`, `fewshot`, `reasoning_latent` | Sampling, templates, limits, tools rounds, reasoning depth, persona, example selection. |
| Tools and scraping | tool dispatcher, `src/scrape` | `tools.*`, `scraping_fetch_parse.*`, `security_signing.sandbox`, `telemetry_privacy.local_only` | Registry, sandbox, timeouts, fetch policy, parsing, browser limits, network isolation. |
| Retrieval and corpus | `src/qbin/index`, retrieval/CLI docs, `corpus` pipeline | `retrieval_index`, `corpus`, `fewshot.stores`, `paths.models.index_dir` | Chunking, BM25/dense fusion, query expansion, split ratios, dedup, source discovery. |
| Compiler/training pipelines | pipeline orchestrator, `src/train`, `train` command | `training`, `distill`, `pipeline`, `optim.memory`, `optim.graph`, `corpus`, `io` | Stage order, optimizer, precision, checkpoints, distillation losses, caching, recovery. |
| Reasoning and traces | `src/reasoning`, Studio trace view | `reasoning_latent`, `cot_modes`, `experiments.flags`, `telemetry_privacy.redaction`, `logging` | Budgets, recurrent state, verification, trace storage, redaction, kill switches. |
| CLI | `cli/src/qwan_cli` equivalents, CLI specs | `cli`, `paths`, `logging`, `telemetry_privacy`, `updates_install`, `security_signing` | Format, width, pager, completions, history, config discovery, output fallback, audit. |
| Studio and settings UI | `cli/src/studio/settings`, Studio shell/views | `studio_ui`, `cli`, `logging`, `telemetry_privacy`, `security_signing.secrets` | Theme, layout, motion, accessibility, searchable scrollable settings, layer badges, import/export. |
| Privacy and governance | logging/telemetry/security modules | `telemetry_privacy`, `logging`, `security_signing`, `project.governance`, `updates_install` | Consent, local-only network rules, redaction, retention, signing, update verification, rollback. |
| Experiments and benchmarks | benchmark harness, feature gates | `experiments`, `optim`, `inference.runtime`, `logging` | Flag activation, rollout limits, repeats/warmup, comparison metric, regression tracking, kill switch. |

**Coverage rule.** Every leaf is validated and exposed even if a downstream
consumer has not yet been wired to read it. Unread knobs still round-trip through
config get/set/export and appear in Studio; they never silently change behavior.
When a subsystem begins consuming a leaf, it uses the exact path from this
schema and its documented default. No subsystem may introduce an alternate
configuration key for a concept already owned by this schema without a
documented migration in Section 7.

**No alternate defaults.** A subsystem MUST NOT override a schema default with a
different hard-coded fallback. If a default must change, change the schema
default and record the version impact.

---

## 9. CLI and Studio integration

### 9.1 CLI surface

The `qwan config` command family and related commands operate on the master
tree:

| Command | Behavior |
|---|---|
| `qwan config get PATH [--effective] [--source]` | Print the resolved value (and optionally its provenance). |
| `qwan config set PATH VALUE [--scope user|project|project-local] [--dry-run]` | Validate and write one leaf to the chosen layer; `--dry-run` reports the planned write. |
| `qwan config unset PATH [--scope ...]` | Remove a file-level override so lower layers/defaults resolve. |
| `qwan config explain PATH` | Show the full layer stack, selected profile/preset, and shadowed candidates. |
| `qwan config validate [--json]` | Run all validation phases without writing; exit 3 on errors. |
| `qwan config migrate [--in-place] [--dry-run]` | Upgrade 2.x documents to 3.0.0 atomically with backup. |
| `qwan config import FILE [--replace] [--dry-run]` | Validate an external JSON/TOML document and merge/write it to a scope. |
| `qwan config export [--effective|--overrides] [--format json|toml]` | Deterministic export of resolved values or file overrides. |
| `qwan config profile use NAME` | Set `project.behavior.default_profile` in the selected scope. |
| `qwan studio settings` | Open the Studio Settings view over the same manager, or print plain/JSON output in non-TUI modes. |

Global selectors accepted where applicable: `--config FILE`, `--no-config`,
`--profile NAME`, `--no-profile`, `--preset NAME` (repeatable), `--set
PATH=VALUE` (repeatable), `--json`, `--plain`, and `--color
auto|always|never`. `--json` output includes `effective`, `layers`,
`diagnostics`, and optional `provenance`; `--plain` and non-TTY output must work
without Textual or Rich imports.

### 9.2 Studio Settings view

The Studio Settings surface uses the same schema and resolver:

- Every leaf can be searched by dotted path, description, label, enum choice, or
  tag; sections/groups form categories and collapsible groups.
- Rows show the effective value, source badge (`DEFAULT`, `PROFILE`, `SYSTEM`,
  `USER`, `PROJECT`, `LOCAL`, `ENV`, `CLI`), dirty marker, lock/restart hint, and
  inline validation text.
- Editing stages pending values without writing; validation blocks save/export
  while any pending value is invalid. Discard restores the resolved value.
- Save writes one selected scope atomically and preserves unrelated keys;
  removing a value resets it to lower-layer/default resolution. Import/export
  dialogs use the same parser/serializer as CLI, including dry-run and strict
  unknown-key handling.
- Theme, accent, density, motion, and reduced-motion changes preview immediately
  from pending values; saving persists to the chosen scope. Studio preferences
  in this schema are separate from command-specific `studio.settings.toml`
  toggles and are merged through the mapping in Section 8.
- Keyboard-only navigation, screen-reader hints, high contrast, and ASCII
  fallback follow `studio_ui.accessibility`; failures must degrade to a readable
  plain-text list of diagnostics.

### 9.3 Relationship to the CLI command config

The Run 2 command configuration (`qwan.toml`, `qwan.local.toml`, and user/system
config files described in `cli-precedence.md`) remains the home of command
behavior and existing CLI-only preferences. When both systems name the same
policy, the master setting resolved from `qwan.json` supplies the subsystem
value; explicit CLI flags and environment variables still win as defined in
Section 3. For the CLI/Studio sections, `qwan config import` can seed master
leaves from an existing command config, and `qwan config explain` reports any
divergence as a warning rather than silently merging two files. This prevents
two independent precedence chains from fighting over the same leaf.

---

## 10. Import, export, and secrets

### 10.1 Formats and mapping

- **Supported formats:** JSON (`.json`) and TOML (`.toml`). No YAML, network
  import, or remote schema fetch is supported.
- JSON uses the nested `section.group.knob` object shape. TOML uses the same
  nested tables: `[inference.decoding]`, `temperature = 0.2`.
- Import accepts either an effective document, an overrides-only document, or a
  partial tree. Partial trees deep-merge into the chosen scope unless
  `--replace` is given; `--replace` clears that scope's known keys first, then
  writes the imported tree. Arrays replace.
- Import validates before writing, rejects unknown keys, rejects `null`, and
  reports diagnostics with source file/line/column where available.
- Export defaults to `--effective` with all 1110 leaves in schema order and
  deterministic key ordering. `--overrides` exports only keys explicitly set in
  file layers (not defaults, profiles, environment, or CLI), suitable for a
  committed `qwan.json`. JSON uses two-space indentation unless a caller requests
  compact output; TOML tables are emitted in schema section/group order.
- Export/import never includes environment variables, CLI overrides, secret
  values, or the schema's `x-qwan-*` annotations. File writes are atomic and
  honor permissions/backup rules from `paths` and `io`.

### 10.2 Secrets handling

- Secret **values** are never stored in `qwan.json`, exported files, logs,
  diagnostics, traces, or Studio snapshots. Leaves that mention security name
  only paths, identifiers, providers, and policy modes.
- Runtime secrets are resolved by the configured provider
  (`security_signing.secrets.provider`): local file, environment prefix
  `QWAN_SECRET_`, keyring service, or interactive prompt. Resolution happens at
  use time, is never cached into the settings snapshot, and is never printed.
- Import/validation rejects credential-looking literals in non-path leaves with
  QSET009. Suspected values are redacted before any diagnostic or error
  message leaves the process.
- Export refuses to run if it detects a secret in a non-secret leaf or if an
  override contains a value matching a credential pattern; `--redact` is not a
  license to export secrets. Logs and traces apply
  `telemetry_privacy.redaction` and `logging.format.redact_secrets`.
- Secret-bearing environment variables are not listed in `config export`.
  Process listings, shell history, and audit records follow the same policy;
  `audit_include_prompts` is false by default.

---

## 11. Examples

### 11.1 Minimal committed project file

`.qwan/qwan.json`:

```json
{
  "project": {
    "identity": {
      "name": "docs-agent",
      "slug": "docs-agent"
    },
    "behavior": {
      "default_profile": "dev",
      "offline_only": true
    }
  },
  "model": {
    "architecture": {
      "hidden_size": 2048,
      "num_layers": 24
    },
    "vocabulary": {
      "vocab_size": 32000,
      "tokenizer": "unigram"
    }
  },
  "inference": {
    "decoding": {
      "strategy": "sampling",
      "temperature": 0.2,
      "top_p": 0.9
    },
    "runtime": {
      "device": "cpu",
      "num_threads": 4
    }
  },
  "telemetry_privacy": {
    "telemetry": {
      "enabled": false
    }
  }
}
```

Every omitted leaf resolves to its schema default. `dev` contributes only below
these file values, so the explicit `temperature` remains `0.2`.

### 11.2 Equivalent TOML fragment

```toml
[project.identity]
name = "docs-agent"
slug = "docs-agent"

[project.behavior]
default_profile = "dev"
offline_only = true

[inference.decoding]
strategy = "sampling"
temperature = 0.2
top_p = 0.9

[telemetry_privacy.telemetry]
enabled = false
```

### 11.3 Selection and one-off override

```sh
# Validate without changing files
qwan config validate --json

# Explain where a value came from
qwan config explain inference.decoding.temperature --profile dev

# One-off CLI override, highest priority
qwan --set inference.decoding.temperature=0.0 chat --model model.qbin

# Environment override (strictly parsed as a number)
QWAN_INFERENCE__DECODING__TOP_P=0.85 qwan chat --model model.qbin

# Compose presets and persist only the explicit override
qwan config set inference.runtime.device igpu --scope project-local
qwan config export --overrides > project-overrides.json
```

### 11.4 Diagnostic sample

```text
.qwan/qwan.json:inference.decoding.temperature: error[QSET006]:
  value 9 is above maximum 5 (expected number 0..5); suggestion: use 0..5
.qwan/qwan.json:telemetry_privacy.telegram.enabled: error[QSET003]:
  unknown key 'telegram' in section 'telemetry_privacy'; suggestion: telemetry
```

No values are written while any error is present. After correction, validation
exits 0 and the origin of each value is available from `config explain` or the
Studio source badge.

---

## 12. Conformance

1. A conforming reader MUST reject unknown keys, wrong types, out-of-range or
   out-of-enum values, invalid profile/preset inheritance, and duplicate JSON
   keys, with the diagnostic codes in Section 6.
2. A conforming resolver MUST apply the layer order and merge rules in Section 3,
   record provenance, and expose the exact 1110 leaf paths of the schema.
3. A conforming writer MUST emit valid JSON or TOML for the selected scope,
   preserve unrelated keys, write atomically, and never persist secrets,
   environment overrides, or CLI overrides as file values.
4. A conforming subsystem MUST obtain settings from the resolver snapshot, use
   the schema's default when a value is absent, and never invent a conflicting
   alias key. It MUST NOT read `qwan.json` directly.
5. A conforming Studio surface MUST use the same schema, validation, provenance,
   profile semantics, and secret redaction as the CLI; it MUST remain usable in
   `--plain`/non-TTY mode without Textual or Rich.
6. A conforming migration MUST be offline, deterministic, validated before
   write, and leave an unmodified source unless an explicit atomic in-place
   operation is requested with a backup.

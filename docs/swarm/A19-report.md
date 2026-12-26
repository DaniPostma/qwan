# A19 Report — Personality Engine (Run 3)

Owner: A19 (Run 3, Reasoning/Personality Engine).
Paths written: `src/reasoning/personality/**` and this report only.
No build, compile, run, test, check, lint, or git command was executed
(swarm rules); verification was by manual inspection only.

All code is C++17 standard-library only, with no third-party AI, JSON, or
network dependency. No TODO stubs are present.

## Files shipped

| File | Purpose |
|------|---------|
| `src/reasoning/personality/traits.hpp/.cpp` | `TraitId`, `TraitVector`: seven canonical traits (Big Five OCEAN + HEXACO honesty-humility/emotionality), Big Five/HEXACO constructors, arbitrary sorted custom traits, clamping/validation, RMS distance/similarity, blending, `name=value` summaries, name normalization. |
| `src/reasoning/personality/style.hpp/.cpp` | `Voice`/`Tone` enums with name aliases, `StyleKnobs` (verbosity, humor, warmth, formality, precision, directness, empathy, enthusiasm), schema verbosity-level mapping, 12-dimension `StyleConditioningVector` (magnitude, unit, distance, cosine, rendering), `StyleConditioningConfig` (`none`/`unit`/`centered`, scale, trait signal toggle, creativity bias) and raw vector derivation. |
| `src/reasoning/personality/settings.hpp/.cpp` | `SettingValue` variant, ordered `SettingsMap`, typed getters, scalar/list/`key = value`/`key: value` flat settings parsing, master-schema key constants, extension key constants, and known-key validation. |
| `src/reasoning/personality/schema_keys.cpp` | Generated sorted registry of all 1111 distinct keys from the current `schema/qwan.schema.json` (1110 leaf knobs matching `x-qwan-knob-count`, plus one preset/profile key path), lookup/count, and deterministic FNV-1a 64-bit fingerprint. |
| `src/reasoning/personality/guidance.hpp/.cpp` | Opt-in `CreativityGuidanceConfig`, `SamplingGuidance`, deterministic creativity score, and resolver reading `inference.decoding.*`, `inference.limits.max_new_tokens`, and `reasoning_latent.*`. Disabled guidance echoes configured values unchanged. |
| `src/reasoning/personality/profile.hpp` | Aggregate `PersonalityProfile` (name, description, traits, style knobs, conditioning config, creativity config, metadata) with validation, clamping, equality, and schema id compatibility. |
| `src/reasoning/personality/presets.hpp/.cpp` | Built-in presets: `balanced` (default), `concise`, `mentor`, `analyst`, `creative`, `friendly`, `formal`, `supportive`, `researcher`, `playful`, `stoic`; aliases/tags; `PresetRegistry` with custom add/remove/find. |
| `src/reasoning/personality/prompt.hpp/.cpp` | Deterministic `SystemPromptAssembler` producing `PromptAssembly` (sections, metadata, char/token estimates, UTF-8-safe truncation). Reads schema keys for identity, language/formatting, reasoning/COT modes, boundaries, memory, offline behavior, and tone/style. |
| `src/reasoning/personality/drift.hpp/.cpp` | Lexical `StyleObservation` extraction, configurable `DriftDetectorConfig`, windowed `DriftDetector` with conversation baseline option, streaming `push`/`report`, severity/trend/dominant-dimension reporting, corrective instruction rendering, JSON-friendly report structures. |
| `src/reasoning/personality/serialization.hpp/.cpp` | Stdlib-only JSON parser/writer (sorted object keys, UTF-8 escapes/surrogates), `to_json`/`from_json` for traits, style knobs, conditioning config, creativity config, profiles and settings maps, drift report export, atomic `.tmp` + rename profile file save/read. |
| `src/reasoning/personality/integration.hpp/.cpp` | `StudentModelHints`, bounded trait adaptation, `PromptOptions` settings override, `GenerationGuidance` bridge combining sampling guidance, style-conditioning vector, system prompt, and drift reminder. |
| `src/reasoning/personality/engine.hpp/.cpp` | `PersonalityEngine` facade: profile/presets, atomic settings apply/overlay, settings text parsing, prompt/guidance/style accessors, streaming and batch drift analysis, student adaptation, profile serialization/file save/load. |
| `src/reasoning/personality/personality.hpp` | Umbrella include and module version constants. |

## Public API overview

Namespace: `qwan::reasoning::personality`.

- Traits: `TraitVector::big_five(...)`, `TraitVector::hexaco(...)`, `get`/`set`
  by `TraitId` or normalised name, custom-trait `set_custom`/`custom`/
  `erase_custom`, `distance`, `similarity`, `blended`, `summary`.
- Style: `StyleKnobs`, `verbosity_from_level`, `verbosity_level_from_value`,
  `StyleConditioningConfig::build`, `derive_style_conditioning`,
  `StyleConditioningVector`.
- Settings/schema: `SettingsMap`, `parse_flat_settings`,
  `parse_setting_value`, schema key constants, `schema_setting_keys()`,
  `schema_setting_fingerprint()`, `is_known_personality_setting_key`.
- Guidance: `derive_creativity_score`,
  `resolve_creativity_guidance`,
  `resolve_creativity_guidance_with_settings`.
- Prompt: `SystemPromptAssembler::assemble` overloads,
  `PromptOptions`, `PromptAssembly`, `estimate_prompt_tokens`.
- Presets: `builtin_presets`, `find_builtin_preset`,
  `profile_from_preset`, `PresetRegistry`, `PersonalityPreset`.
- Drift: `TraitVector`/`StyleKnobs`-driven `DriftDetector`,
  `expected_observation`, `DriftReport`, `ConversationTurn`.
- Serialization: `serialize_profile`/`deserialize_profile`,
  `write_profile_file`/`read_profile_file`, component `to_json`/`from_json`,
  `to_json(const DriftReport&)`.
- Integration: `StudentModelHints`, `StudentAdaptationConfig`,
  `StudentAdaptationResult`, `student_blend_weight`,
  `blend_traits_with_student_hints`, `apply_student_hints`,
  `build_generation_guidance`, `GenerationGuidance`.
- Engine facade (`PersonalityEngine`): `set_profile`, `load_preset`,
  `register_preset`/`remove_preset`, `set_settings`/`set_settings_text`,
  `apply_settings`/`apply_settings_text`, `clear_settings`,
  `system_prompt`/`system_prompt_with_drift`, `guidance`,
  `style_conditioning`, `generation_guidance`, `analyze_drift`,
  `push_turn`, `drift_report`, `drift_needs_correction`, `drift_reminder`,
  `reset_drift`, `clear_conversation`, `set_drift_config`,
  `adapt_to_student`, `serialize_profile`/`deserialize_profile`,
  `save_profile_file`/`load_profile_file`.

## Settings and 1000-knob schema integration

The generated schema registry covers all 1111 distinct key paths in the current
schema (`x-qwan-knob-count` is 1110; the extra key comes from preset/profile
references). The fingerprint is computed at runtime from the sorted list.

Prompt assembly consumes the existing master-settings paths directly:

- `inference.modes.system_prompt`
- `personality.identity.{enabled,name,role,pronouns,backstory}`
- `personality.tone.{warmth,formality,humor,directness,empathy,enthusiasm}`
- `personality.style.{verbosity,emoji_level,sentence_length,formatting,language,avoid_phrases}`
- `personality.boundaries.{refuse_harmful,ask_clarifying,admit_uncertainty,no_fabrication,privacy_first,max_personal_disclosure}`
- `personality.memory.{remember_preferences,persist_memory,memory_scope}`
- `cot_modes.prompting.{enabled,system_prefix,instruction,default_mode}`
- `cot_modes.formats.{show_work,show_answer_only}`
- `cot_modes.verification.require_citations`
- `reasoning_latent.mode.{style,verbosity}`
- `project.behavior.offline_only`

Sampling/creativity guidance consumes:

- `inference.decoding.{temperature,top_p,top_k,min_p}`
- `inference.limits.max_new_tokens`
- `reasoning_latent.mode.{style,verbosity,temp_reasoning,top_p_reasoning}`
- `reasoning_latent.budget.max_reasoning_tokens`

Personality-engine extension keys (optional overlays, accepted with or without
the `reasoning.personality.` prefix for several fields):

- `reasoning.personality.preset` / `personality.preset`
- `reasoning.personality.voice` / `personality.voice`
- `reasoning.personality.tone` / `personality.tone_name`
- `reasoning.personality.{verbosity,humor,warmth,formality,precision,directness,empathy,enthusiasm}`
- `reasoning.personality.traits.<canonical>` and `personality.traits.<canonical>`
- `reasoning.personality.custom_traits.<name>` and `personality.custom_traits.<name>`
- `reasoning.personality.style_conditioning.{scale,normalization,include_trait_signal,creativity_bias}` (also `personality.style_conditioning.*` aliases)
- `reasoning.personality.creativity.{enabled,temperature_span,top_p_span,min_temperature,max_temperature,min_top_p,max_top_p,creativity_bias,adjust_top_p,adjust_reasoning_temperature,adjust_max_tokens}` (also `personality.creativity.*` aliases)
- `reasoning.personality.prompt.max_chars`

`PersonalityEngine::apply_settings` is atomic: it builds a candidate profile,
applies preset + schema knobs + extensions, clamps, validates, and only then
commits the profile and merges the overlay into the active settings map.
Invalid enum values, malformed types, unknown preset/canonical trait names, or
malformed extension suffixes return `false` with `error` set and leave all
state unchanged. Numeric trait/tone values are clamped to `[0, 1]`. Unknown
schema keys are retained in `settings` for prompt/guidance consumers. A preset
key resets the candidate profile first, then later keys in the same overlay
override that preset.

## Reasoning/student model integration

- `GenerationGuidance` combines: `SamplingGuidance` from opt-in creativity
  guidance, the 12-d `StyleConditioningVector` produced from traits+knobs,
  the assembled system prompt, optional drift corrective reminder, and
  metadata. This is the intended adapter for the reasoning loop/student model.
- `StudentModelHints` carries an observed trait vector, a `[0, 1]` confidence,
  source/rationale strings. Adaptation is explicit and bounded:
  `student_blend_weight` = `confidence * max_trait_weight` (default max
  `0.35`, floor `0.10`, configurable), clamps to `[0, 1]`, preserves profile
  identity/style/conditioning/creativity/metadata, and only blends traits.
  The engine resets drift observations when the profile changes.
- `GenerationGuidance::prompt_has_drift_reminder` and metadata report whether a
  corrective reminder was embedded; the free `build_generation_guidance`
  overload accepting a `DriftReport` renders the reminder when severity is
  Warning or higher.

## Behavior notes

- Default `PersonalityEngine` starts on the `balanced` preset with empty
  settings. `set_settings` replaces the flat settings map only;
  `apply_settings` maps overlays onto the profile and merges settings.
- Creativity guidance is opt-in (`CreativityGuidanceConfig::enabled = false`
  by default, and `creative`/`playful` presets enable it). With guidance
  disabled, sampling values from settings are echoed unchanged and
  `creativity_applied == false`. `reasoning.personality.creativity.enabled`
  can opt in via settings; an explicit `false` setting overrides a preset's
  enabled flag for the active map.
- Drift detection is deterministic lexical analysis (no inference/tokens): it
  extracts seven observable style dimensions from assistant turns, compares
  against the expected profile observation or an optional opening-turn
  baseline, and reports Stable/Watch/Warning/Critical plus trend and dominant
  shifted dimensions.
- Serialization uses sorted object keys for deterministic JSON output. Profile
  files are written to `path + ".tmp"` and atomically renamed over the target.
- Built-in preset list and aliases are available through `preset_names()` and
  `PersonalityEngine::presets()`.

## Known limits / follow-ups

- No CMake/build-file changes were made; an integrator must add
  `src/reasoning/personality/*.cpp` to the library sources in the build.
- No compile or runtime test was run in this task due to swarm rules, so the
  integrator should build and smoke-test the translation units before wiring
  into the runtime.
- `schema_keys.cpp` is a generated snapshot of the current schema; regenerate
  it if `schema/qwan.schema.json` changes. `x-qwan-knob-count` is retained as
  a report constant and is not used to truncate the 1111-key registry.
- Drift detection and student adaptation are heuristic/lexical only, not
  learned or semantically validated; thresholds/weights are configurable.
- The `DriftReport` serializer is export-only (`to_json`); no
  `DriftReport` JSON parser is provided. Serialization covers profiles,
  component configs, settings maps, and drift report export.
- `style_conditioning` coordinates are emitted as a numeric vector; actual
  consumption (e.g. prefix/projection into a latent or embedding) belongs to
  the reasoning/student-model integrator.

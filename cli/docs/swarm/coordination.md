# Coordination

Cross-cutting changes and outside-of-scope requests live here. No files outside `/home/dxn1/QWAN/cli/` are touched without a note here.

## Blockers / requests

- (none yet)

## Change notes

- A50: initialized swarm scaffold (claims.md, coordination.md). A21 claimed Retrieval Dashboard default screen.
- A04 (consolidated design architect/spec + tokens): **COMPLETE** — owns `cli/docs/spec/studio-design.md`, `cli/src/studio/design/tokens/`, and `cli/docs/swarm/A04-report.md`. Extended the design spec across principles, token taxonomy, widget inventory/states, layout, motion, themes, accessibility and executable visual-bar checklist; completed tokens package with `states.py`, transition primitives, eight canonical JSON mirrors, `assets.py` loader/snapshot validator, and validation wiring. All edits stay inside `cli/`; verification was static only (no compile/build/run/test/check/lint). Report: `cli/docs/swarm/A04-report.md`.
- A03 (consolidated lifecycle run): claiming `cli/src/studio/lifecycle/`, `cli/src/commands/doctor/`, `cli/src/commands/update/`, `cli/src/commands/uninstall/`, and routing glue in `cli/src/studio/entry/` + `cli/src/qwan_cli/main.py`. Goal: one shared doctor check engine for both `qwan doctor` and `qwan-studio doctor` (with terminal color/unicode/nerd-font/mouse/truecolor checks), signed update parity with TUI progress/changelog/rollback, and uninstall leftover reporting. All edits stay inside `cli/`; static verification only.
- A25 (consolidated Run A25): **COMPLETE** — owns `cli/src/studio/onboarding/`, `cli/src/studio/views/wizard/`, `cli/schema/qwan.schema.json`, `cli/docs/spec/settings.md`, and `cli/docs/swarm/A25-report.md`. Schema published first (`b960106`). Onboarding flow extended to splash -> project details -> preset -> knob review -> retrieval intro (RBNN neural retrieval network + instant-train) -> ready, with templates chat/rag/train/agent/custom and open-in-studio handoff. Project wizard package complete: models, templates, presets, knob diff preview, handlers, plain/Rich renderers, optional Textual view/app, standalone CLI, README, and package exports. All edits stay inside `cli/`; 25 feature/fix `A25:` commits this run plus report/status finalization commits. Report: `cli/docs/swarm/A25-report.md`. Verification was static only; CI/tests remain for the normal pipeline.

# Coordination

Cross-cutting changes and outside-of-scope requests live here. No files outside `/home/dxn1/QWAN/cli/` are touched without a note here.

## Blockers / requests

- (none yet)

## Change notes

- A50: initialized swarm scaffold (claims.md, coordination.md). A21 claimed Retrieval Dashboard default screen.
- A04 (consolidated design architect/spec + tokens): owns `cli/docs/spec/studio-design.md` and `cli/src/studio/design/tokens/`; will publish the extended design spec, complete the tokens package, and write `cli/docs/swarm/A04-report.md`. All edits stay inside `cli/`.
- A25 (consolidated Run A25): owns `cli/src/studio/onboarding/`, `cli/src/studio/views/wizard/`, `cli/schema/qwan.schema.json`, `cli/docs/spec/settings.md`, and `cli/docs/swarm/A25-report.md`. Schema published first (`b960106`). Onboarding flow extended to splash -> project details -> preset -> knob review -> retrieval intro (RBNN neural retrieval network + instant-train) -> ready, with templates chat/rag/train/agent/custom and open-in-studio handoff. Project wizard package exposes matching templates, directory creation, preset knobs, diff preview, ready screen, and open-in-studio. All edits stay inside `cli/`.

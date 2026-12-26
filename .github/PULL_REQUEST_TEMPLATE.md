## Summary

<!-- What changed and why? Keep it concise. -->

## Scope and ownership

- Agent / role (if swarm work):
- Claimed paths touched:
- Cross-path changes or coordination notes:

Closes #

## Type of change

- [ ] Bug fix
- [ ] New feature
- [ ] Documentation / spec
- [ ] Packaging / install / CI
- [ ] Refactor / chore

## Verification

<!-- Be honest: state exactly what was and was not run. Swarm agents must not
run builds, tests, checks, or linters; write "inspection only" if so. -->

- [ ] Inspection only (swarm pass)
- [ ] Ran relevant checks locally (list commands and results below)

```text
# commands and results
```

## Checklist

- [ ] Paths respect `docs/swarm/claims.md` and conflicts are noted in `docs/swarm/coordination.md`.
- [ ] No external AI/model/inference dependencies, hosted APIs, or downloads were added.
- [ ] No build artifacts, binaries, `qbin` files, model weights, datasets, caches, or secrets are included.
- [ ] Docs updated (product docs, `docs/spec/` if a contract changed, `CHANGELOG.md` under `[Unreleased]`).
- [ ] Status claims are honest; unverified behavior is not described as tested.
- [ ] Security implications considered (see `SECURITY.md` for private reporting).

# Security Policy

## Supported versions

| Version | Supported |
| ------- | --------- |
| 2.x     | Yes       |
| 1.x     | No        |

QWAN 2.x is a self-contained local toolchain: the `qbin` v2 artifact, compiler,
runtime, tokenizer, training loop, studio, and `qwan` CLI run locally with no
external AI/model service and no network dependency for model execution.

## Reporting a vulnerability

Do **not** open a public GitHub issue for security problems.

Report vulnerabilities privately through GitHub's **Report a secret or
security vulnerability** flow:

1. Open the repository's **Security** tab.
2. Select **Report a vulnerability** (private security advisory).
3. Include a description, affected version/commit, reproduction steps or
   proof-of-concept, impact, and any suggested fix.

If private advisories are unavailable, contact the maintainers via the
repository's listed maintainer contact rather than a public channel.

Please allow maintainers time to triage and coordinate a fix before public
disclosure. We aim to acknowledge reports within 5 business days and provide a
status update within 10 business days, though this is a best-effort target for
a volunteer project.

## In scope

- Memory-safety or denial-of-service issues in the C++17 parser/runtime when
  reading untrusted `qbin` v2 files (bounds checks, mmap/section validation,
  checksum handling, integer overflow).
- Path traversal, arbitrary file write/delete, or unsafe shell handling in the
  `qwan` CLI, install/uninstall scripts, packaging assets, or studio bridge.
- Command/argument injection, unsafe config parsing, or credential/secret
  leakage in CLI output or logs.
- Supply-chain or dependency issues in declared Python/Node metadata.

## Out of scope

- Vulnerabilities in local model weights, datasets, or examples supplied by the
  user outside the repository.
- Issues requiring an already-compromised machine or malicious local
  administrator.
- Missing hardening without a concrete security impact.
- Third-party AI/model services: QWAN does not use them and does not accept
  reports about integrations that are not part of the repository.

## Safe harbor

We support good-faith security research that avoids privacy violations,
service disruption, and data destruction. Test only against your own local
copies and artifacts.

## Release and dependency hygiene

- Never commit secrets, tokens, private keys, model weights, or datasets.
- Report dependency or packaging concerns using the same private channel.
- CI and release workflows are reviewed before enabling publication jobs.

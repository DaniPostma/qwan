# Support

Thanks for using QWAN. This page explains where to get help and how to report
problems.

## Documentation

- **Root overview:** [`README.md`](README.md)
- **Roadmap:** [`ROADMAP.md`](ROADMAP.md)
- **Architecture:** [`docs/ARCHITECTURE.md`](docs/ARCHITECTURE.md)
- **Authoritative specs:** [`docs/spec/`](docs/spec/) (qbin v2, neural IR,
  model spec language, tokenizer, and CLI specs)
- **Dependency and structure notes:** [`docs/DEPENDENCY.md`](docs/DEPENDENCY.md),
  [`docs/STRUCTURE.md`](docs/STRUCTURE.md)
- **Swarm ledgers and QA:** [`docs/swarm/`](docs/swarm/)
- **Product docs:** [`docs/`](docs/)

## Getting help

1. Search existing issues and documentation first.
2. For reproducible bugs, open an issue using the
   [bug report template](.github/ISSUE_TEMPLATE/bug_report.yml).
3. For feature ideas, use the
   [feature request template](.github/ISSUE_TEMPLATE/feature_request.yml).
4. For usage questions or design discussion, use GitHub Discussions if enabled
   for the repository; otherwise open a feature/help issue with the `question`
   label.

## Security issues

Do not report vulnerabilities in public issues. Follow [`SECURITY.md`](SECURITY.md)
and use GitHub's private vulnerability reporting flow.

## Conduct concerns

Community standards are in [`CODE_OF_CONDUCT.md`](CODE_OF_CONDUCT.md). Report
concerns privately through the channel described there and in `SECURITY.md`.

## Scope and expectations

- QWAN is a local, self-contained toolchain. Support does not cover hosted
  model APIs or third-party AI services; the project does not use them.
- This is a volunteer project; responses are best-effort.
- When asking for help, include: OS, Python/C++ toolchain versions, the command
  run (if any), full error output, and whether a `qbin` artifact was involved.
- Never paste secrets, private keys, or sensitive local file contents.
- Honest status: swarm-built code may not yet be built or tested end-to-end;
  include what you actually ran so maintainers can reproduce it.

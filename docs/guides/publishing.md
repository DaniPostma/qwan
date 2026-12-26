# Publishing Guide

QWAN artifacts are local files. Publishing means packaging a compiled `.qbin`
with provenance, checksums, and documentation so someone else can verify and
run it offline—not uploading to a hosted model hub.

> **Status.** `qwan pack` and the packaging assets under `packaging/` are
> landing in Run 2; the swarm did not execute them. This guide defines the
> intended artifact contract and a safe manual process you can follow with
> standard file tools today.

## What to publish

| Artifact | Include? | Notes |
| --- | --- | --- |
| `model.qbin` | Yes | The single executable model bank (qbin v2). |
| Build manifest (`*.manifest.json`) | Yes | Sections, sizes, counts, checksums, build options; enables reproducibility checks. |
| Model card / README | Yes | Intended use, limitations, data provenance/licensing, tokenizer/training settings, hardware/run instructions. |
| Config used (`qwan.toml`) | Usually | Remove machine-specific absolute paths or secrets. |
| `.qms` spec | Optional | Include when you want recipients to be able to rebuild/train; may reveal design details. |
| Dataset/checkpoints | No (by default) | Large and often licensed separately; do not bundle unless license permits. |
| Local state (`.qwan/`, sessions, caches) | Never | Contains local sessions/state not meant for distribution. |

Never publish files containing secrets, local paths/usernames you do not want
exposed, or datasets/licenses you cannot redistribute.

## Pack a model

```sh
qwan compile model.qms --out out/model.qbin --manifest out/model.manifest.json
qwan pack out/model.qbin --name demo --version 1.0.0 \
  --include MODEL_CARD.md,LICENSE --out dist/demo.qwanpack
```

`qwan pack` produces a bundle containing the bank, manifest, selected files,
and checksums (default archive; `--no-zip`/`--zip` control directory vs archive
output). Options: `--checksum crc32c|sha256`, `--checksum-file PATH`,
`--force`, `--dry-run`. There is no signing key infrastructure; a detached
checksum file plus your release-signing process (detached signatures/hashes
published through your own channel) covers integrity.

Preview first:

```sh
qwan pack out/model.qbin --dry-run
qwan pack out/model.qbin --out dist/demo.qwanpack --checksum-file dist/demo.crc32c
```

## Verify before publishing

```sh
# Full container and checksum validation
qwan inspect model out/model.qbin --verify --checksums --json

# Tensor/graph/index sanity
qwan inspect tensors out/model.qbin
qwan inspect graph out/model.qbin
qwan inspect index out/model.qbin

# Local environment/doctor
qwan doctor --model out/model.qbin --strict
```

Ensure the manifest matches the bank (`qwan inspect` emits the same section
table/checksums). If the bank includes patterns/reasoning/index/data sections
whose license/contents must be disclosed, state that in the model card.

## Model card template

```markdown
# <Model name> (<version>)

## Summary
- Format: qbin v2 (magic `QWBIN2\0\0`, version 2.0)
- Runtime: QWAN 2.x local C++ runtime (CPU, C++17 + pthreads)
- Size / checksum: <bytes> / crc32c <hex>
- Quantization: fp32 | int8 | int4
- Tokenizer: byte-level BPE/unigram, vocab_size <N>, normalization nfkc_v1

## Intended use
...

## How it was built
- Source revision / QWAN version:
- `qms` spec summary / compile command:
- Training data + preprocessing (and license):
- Training parameters (objective, epochs, optimizer, seed):
- Build manifest: attached

## Limitations and risks
...

## Evaluation
Measured behavior/tests and their exact commands, or state that no evaluation
has been performed. Do not claim accuracy/performance without data.

## License and provenance
...

## Verify and run
```sh
qwan inspect model model.qbin --verify
qwan chat model.qbin
```
```

## Distribute offline

Options, in order of simplicity:

1. **Packed bundle** — share the `*.qwanpack` and detached checksum file via
   your normal file/release channel; recipients verify the checksum and inspect
   before running.
2. **Loose files** — distribute `model.qbin`, its manifest, and the model card
   with published checksums; recipients run `qwan models import model.qbin`.
3. **Project archive** — include `model.qms`, `qwan.toml`, a small sample
   dataset, and the source-side instructions so recipients compile locally with
   their own engine build.

QWAN has no central hosted model registry or remote download command. Any
"download" is your own distribution mechanism; the CLI operates on local files
and does not fetch third-party models.

## Licensing and provenance

- Record licenses for datasets, weights, and any included files. Keep
  attribution/license texts inside the bundle (`--include`).
- If you trained from local data, document collection/preprocessing and any
  privacy constraints.
- The qbin format/specs are part of this repository; the model weights and
  data carry their own terms.
- Do not include removed legacy v1 artifacts or externally sourced components
  that v2 dropped; v2 models must be self-contained qbin v2 files.

## Security review checklist

- [ ] No secrets, tokens, personal session data, or absolute private paths in
      bundled text files or metadata.
- [ ] Model card discloses data provenance/license and limitations.
- [ ] Checksums verified after copying (`sha256sum`, detached CRC32C, or
      `qwan inspect --verify`).
- [ ] Manifest included and matches the bank.
- [ ] Recipients know to run `qwan inspect`/`doctor` before execution.
- [ ] Bundle contents reviewed (`tar -tf`/unzip listing) before release.

## Next steps

- [Benchmarking](benchmarking.md) — attach honest measured numbers if you
  publish performance claims.
- [Inspecting](inspecting.md) — verification details.
- [CLI reference](../cli-reference.md#qwan-pack) — `pack` options.
- [API reference](../api-reference.md) — embedding the runtime in your own
  product.

# Migration Guide

This guide covers two migrations:

1. **Legacy QWAN `.qbin` v1 / v1.1 files → qbin v2**.
2. **Legacy QWAN workflow/CLI habits → the Run 2 `qwan` CLI**.

The normative source for the format migration is
[`docs/spec/migration-v1-to-v2.md`](spec/migration-v1-to-v2.md). If this guide
and that specification disagree, the specification wins.

> **Status.** The v2-only runtime rejects legacy files with a `legacy_v1`
> diagnostic and has no silent fallback parser. The swarm did not compile,
> run, or test the v2 reader or any migration tooling, and no automatic
> converter is shipped in the Run 2 command set. Treat the procedures below as
> documented contracts and validate every rebuilt bank locally with
> `qwan compile --check` and `qwan inspect model --verify`.

## Part 1: Migrating v1/v1.1 `.qbin` banks to v2

### Why v2 is not backward-compatible

v2 is a new container and semantic model, not a reskin of v1. Key changes:

- **Container:** magic changes from `QWANBIN\0` (v1) or `QWANB11\0` (v1.1)
  to `QWBIN2\0\0`; the header grows from 64/168 bytes to 128 bytes; a 64-byte
  footer with end magic `QEND2\0\0\0` is added; directory entries grow to
  64 bytes; payloads are 64-byte aligned with zeroed gaps.
- **Integrity:** v1 had only per-section IEEE CRC32. v2 adds header,
  directory, footer, and whole-file CRC32C plus per-section CRC32C and CRC32.
  All checksum fields are mandatory.
- **Strings:** v1 `StrRef{off,len}` slices into an undeduplicated blob become
  32-bit IDs into a sorted, deduplicated string pool with per-string CRC32C.
- **Tokenizer:** the legacy hashing tokenizer and legacy generative vocab are
  gone. v2 defines fixed special IDs 0–11, byte tokens 12–267, learned tokens
  268+, and a byte-level BPE/unigram model stored in sections 16–19.
- **Index:** flat `{doc,tf}` postings and hash-sorted vocab are replaced by a
  BM25-configured index (sections 64–70) with block-encoded varint postings,
  skip lists, explicit doc-ID map, and a `tokenizer_crc` that must match the
  tokenizer config.
- **Neural model:** tensors with quantization metadata (sections 32–33) and a
  typed graph (sections 48–52) are new. v1 had no equivalent. `i8`/`i4`
  tensors require explicit scales and zero points.
- **Removed legacy content:** templates, native machine-code sections,
  generative transition/MTP/ternary tables, bipolar hypervector reasoning
  tables, and state-rule sections have no v2 consumer and are dropped unless
  you deliberately reconstruct their behavior as a neural graph. External
  inference dependencies and remote model-loading hooks from v1 are removed
  from v2 entirely — see the normative specification for the exact list and
  rationale.
- **Hash fix:** v2 FNV-1a 64 uses the standard offset basis
  `14695981039346656037`. Legacy hashes used a nonstandard basis and **must be
  recomputed**, not copied.

A v2 reader that opens a v1/v1.1 file fails with a clear legacy-version
diagnostic (mapped to exit code `5` in the CLI) and points to this migration
path. It will not misparse the file.

### Choose a migration path

| Path | When to use | Result |
| --- | --- | --- |
| **A — Rebuild from source** (recommended) | You still have the dataset, `.qms` spec, local weights, and tokenizer inputs | A full v2 bank with tokenizer, graph/tensors (if declared), and index |
| **B — Convert a legacy `.qbin`** | The original dataset is unavailable and you only need retrieval/pattern content | A retrieval/pattern-oriented v2 bank with a new v2 tokenizer/index; graph/tensors absent |

There is no `qwan migrate` command in the documented Run 2 roster. Path B
requires a separate offline converter you control; it must never be invoked by
the v2 runtime at query time.

### Path A — rebuild from source (recommended)

1. **Inventory sources.** Keep local dataset inputs, any local tensor/weight
   files, and your authored model declarations. Remove references to removed
   external inference packages, model weights, and external hook binaries from
   build files, scripts, and configs.
2. **Author or port `model.qms`.** Follow
   [`spec/model-spec-language.md`](spec/model-spec-language.md): start with
   `qms 2.0;`, declare the `model`, tokenizer settings (`vocab_size`,
   `mode = "unigram"` or `"bpe"`, `merge_count`, normalization), tensors
   (`f32`/`f16`/`i8`/`i4`/`i32`/`u8` only), exactly one graph using the 23
   canonical ops, and an optional `train` block. A retrieval-only model may
   omit tensors/graph.
3. **Train/derive the v2 tokenizer.** Produce sections 16–19 with the chosen
   vocabulary size and merge budget. Record the tokenizer fingerprint/CRC; the
   index's `tokenizer_crc` must equal the tokenizer config CRC when an index is
   present.
4. **Build the v2 index.** Tokenize documents with the v2 tokenizer (default
   unigram mode), compute term statistics, and write sections 64–70 with BM25
   parameters (`k1`, `b`, `avgdl`), block-encoded postings, skip lists, and a
   dense document-ID map with stable unique external IDs.
5. **Compile the neural parts (if any).** Compile the `.qms` to tensors
   (32–33) and graph (48–52), quantizing weights to i8/i4 with explicit
   quantization metadata if desired. Quantized tensors are not trainable.
6. **Convert optional tables.** Map patterns, aliases, pins, cues, type
   schema, and (optionally) symbols/rules/evidence into sections 80–84 and
   96–103 where they have valid v2 mappings. Drop the legacy-only content
   listed above.
7. **Emit the v2 bank.** Write deterministically (sorted strings/terms/edges,
   zeroed padding, no host pointers), compute all checksums, verify, and
   validate with the v2 loader. Do not hand-patch `.qbin` bytes.

In CLI terms, the workflow is:

```sh
qwan compile model.qms --check --strict
qwan compile model.qms --dataset data --out out/model.qbin --manifest out/model.manifest.json
qwan inspect model out/model.qbin --verify --json
qwan inspect tokenizer out/model.qbin
qwan inspect index out/model.qbin
```

### Path B — convert a legacy `.qbin` (retrieval/pattern content only)

Use this only when sources are gone and you do not need a neural graph.

1. **Parse the legacy container strictly.** Verify legacy magic/header,
   section bounds/counts, file size, and each section CRC32. Reject truncated
   or overlapping sections.
2. **Extract and remap strings.** Resolve legacy string slices, validate
   UTF-8 where text is expected, build a sorted/deduplicated v2 string pool,
   and remap references to v2 string IDs.
3. **Map metadata/patterns/aliases/pins/cues.** Preserve numeric weights,
   flags, and priorities; default new v2 fields; record metadata such as
   `migration.source` and any dropped content.
4. **Convert documents.** Assign dense doc IDs in legacy record order, copy
   content bytes to section 66, compute `content_crc32c` and `token_count`,
   preserve unique stable external IDs, and build the section 70 doc map.
5. **Re-tokenize and rebuild the index.** Legacy term hashes are not reusable.
   Train or supply a v2 tokenizer (sections 16–19) and rebuild sections 64–70
   for each document's content. A byte-token-only minimal model is acceptable
   when no corpus tokenizer is available.
6. **Convert optional tables if mappable.** Map cues (84), type schema (102),
   and symbols/rules/evidence (96–101) only when references remain valid and
   acyclic. Omit lossy items and record the omission in `Meta`.
7. **Never copy** templates, native code, legacy generative vocab/transition
   tables, MTP, ternary blocks, hypervector operators, legacy intent
   embeddings, or state rules. Legacy inline numeric embeddings may only be
   imported as tagged `f32`/`f16` tensor data if you decode and document them.
8. **Validate the result** with strict/full v2 validation, content
   byte-checks, posting consistency, tokenizer round-trip checks, and document
   ID spot checks.

### Converter acceptance checklist

A migrated bank is acceptable when:

- [ ] The v2 reader opens it in strict/full-validation mode with no warnings.
- [ ] Counts (`doc_count`, `term_count`, `posting_count`, pattern/rule counts)
      match the source and appear in `qwan inspect`.
- [ ] Document content slices are byte-identical to their source and
      `content_crc32c` matches.
- [ ] Posting lists decode to sorted unique doc IDs with `tf >= 1` consistent
      with `doc_freq`/`posting_count`.
- [ ] Tokenizer encode/decode round-trips match the v2 tokenizer vectors.
- [ ] If a graph/tensors were migrated, numeric conformance passes the
      tolerances in [`spec/neural-ir.md`](spec/neural-ir.md) and the index's
      `tokenizer_crc` equals the tokenizer config CRC.
- [ ] No legacy v1/v1.1 magic, native code, templates, or removed dependency
      configuration remains in the output or build.

### Rollback and coexistence

- Keep original v1 sources and artifacts outside the v2 output path. v2 files
  use `QWBIN2\0\0` and cannot be confused with v1.
- Do not expect the v2 runtime to read v1; keep an old reader binary separate
  only if you must access legacy artifacts during the transition. No v2 source
  may depend on it.
- Validate migrated models with `qwan inspect model FILE --verify` and
  `qwan inspect tensors FILE` before deleting old artifacts or publishing.

## Part 2: Migrating legacy workflows and CLI habits to `qwan`

The Run 2 CLI formalizes workflows that may previously have been ad-hoc
scripts or separate tools. The table maps common legacy habits to the
documented `qwan` commands. Exact flags are in the
[CLI reference](cli-reference.md); verify installed behavior with
`qwan <command> --help`.

| Legacy pattern | Run 2 workflow | Notes |
| --- | --- | --- |
| Hand-edited/generated setup files in arbitrary paths | `qwan init NAME --template …` then `qwan compile` | Scaffolds `model.qms`, `qwan.toml`, `data/`, `out/`, `.qwan/`; refuses to overwrite non-empty dirs without `--force`. |
| Separate build/search/inference invocations with ad-hoc paths | Project-scoped `qwan compile`, `qwan train`, `qwan chat`, `qwan serve`, `qwan bench` | Commands resolve project files/config via `--project`/`QWAN_PROJECT`; use `qwan.toml` for shared defaults. |
| Legacy hashing tokenization or generative vocab tables | `.qms` tokenizer block + sections 16–19 | v2 tokenizer is byte-level BPE/unigram with fixed special/byte IDs; old tables are not imported as tokenizers. |
| Legacy flat postings / hash-sorted vocab | v2 BM25 index sections 64–70 | Rebuild by the Path A/B procedures above. |
| External inference hooks/model loading | Built-in C++17 runtime + local qbin only | Removed by design; no external inference runtime or model hub calls. |
| Environment variables or scattered shell exports for paths | `qwan.toml`, user config, `--config`, `--project`, `QWAN_*` | Config precedence and keys are in the [Configuration guide](guides/config.md). |
| Ad-hoc model copies under arbitrary directories | `qwan models register/import/list/verify` | Local registry only; no remote downloads. |
| Manual checksum/dir listings | `qwan inspect model|tensors|sections|graph|tokenizer|index|meta` | `qwan inspect` verifies checksums by default; use `--json` for scripts. |
| Custom bash/Python orchestration parsing human output | Add `--json`; check stable exit codes | Diagnostics go to stderr, one JSON document on stdout; see [CLI reference](cli-reference.md#exit-codes). |
| Ad-hoc test/benchmark scripts | `qwan bench --suite … --out report.json --record` | Reports include host/build/model identifiers; no unmeasured performance claims. |
| Unversioned packaging tarballs | `qwan pack` with manifest and checksum | Self-contained offline bundle; see [Publishing guide](guides/publishing.md). |
| Old interactive scripts assuming a rich TTY always exists | `--plain`, `--no-tui`, `--non-interactive`, `QWAN_NO_TUI=1`, `NO_COLOR` | Interactive commands fall back to Rich/plain output without a TTY. |

### CLI migration checklist

- [ ] Decide whether you are migrating **data/format** (Part 1) or just
      **command usage** (Part 2); a legacy `.qbin` cannot be used with v2
      commands directly.
- [ ] Move shared settings into `qwan.toml` (project) or
      `~/.config/qwan/config.toml` (user), not shell snippets.
- [ ] Replace relative-path assumptions with project-relative paths or
      `--project PATH`.
- [ ] Update scripts to pass `--json` and branch on documented exit codes
      (`0`, `2`, `3`, `4`, `5`, `6`, `7`, `8`) instead of grepping text.
- [ ] Remove any legacy external inference/model-download steps from build
      scripts, CI, or configs.
- [ ] Recompile specs with `qwan compile model.qms --check --strict`, then
      verify outputs with `qwan inspect model FILE --verify`.
- [ ] Re-run benchmarks on the new build/host and compare with full reports;
      do not carry legacy performance claims forward.

### Exit-code mapping for migration failures

| Code | Meaning during migration |
| ---: | --- |
| `2` | Bad CLI usage (unknown option, missing argument). |
| `3` | Missing spec/model/checkpoint/config key or binary. |
| `4` | Invalid `.qms`, config, or compile/training diagnostic. |
| `5` | Unsupported/incompatible format, including legacy v1 `.qbin` (`legacy_v1`). |
| `8` | Missing capability or unavailable backend/offline request. |

## Next steps

- [qbin v2 overview](qbin-v2-overview.md)
- [Compiling guide](guides/compiling.md)
- [Inspecting guide](guides/inspecting.md)
- [Configuration guide](guides/config.md)
- [API reference](api-reference.md)
- Normative migration specification:
  [`docs/spec/migration-v1-to-v2.md`](spec/migration-v1-to-v2.md)

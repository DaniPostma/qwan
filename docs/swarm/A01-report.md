# A01 (Architect / Spec) Report

## Shipped files

All files are under my claimed paths (`docs/spec/`, `docs/swarm/A01-report.md`).
No project code was compiled, built, tested, checked, or executed; no git
commands were run.

| file | contents |
|---|---|
| `docs/spec/qbin-v2.md` | Complete `.qbin` v2 binary format: magic `QWBIN2\0\0`, 128-byte header, 64-byte directory entries, 64-byte footer, section kinds/IDs, CRC32C + CRC32 checksums, varint encoding, alignment/zero-copy rules, string pool, typed metadata, tokenizer tables, tensors (f32/f16/i8/i4/i32/u8 with per-tensor/per-channel/per-group scales and zero points), graph topology/attrs, BM25 inverted index with blocks/skip lists/doc-id map, pattern/reasoning tables, version negotiation, full validation procedure, mmap rules, limits, worked byte examples, writer determinism checklist. |
| `docs/spec/neural-ir.md` | Graph IR: dtypes/shapes/broadcast/layout, quantized tensors, op codes 1–23 (`INPUT`, `OUTPUT`, `CONST`, `MATMUL`, `LINEAR`, `EMBEDDING`, `LAYERNORM`, `RMSNORM`, `RELU`, `GELU`, `SILU`, `SOFTMAX`, `ATTENTION`, `CROSS_ENTROPY`, `MSE`, `ADD`, `MUL`, `RESHAPE`, `TRANSPOSE`, `CONCAT`, `CAST`, `QUANTIZE`, `DEQUANTIZE`), attributes, shape inference/validation, constant folding, fusion patterns, deterministic reference execution and tolerance, backward semantics. |
| `docs/spec/tokenizer.md` | Self-contained byte-level BPE + unigram tokenizer: fixed special IDs 0–11, byte tokens 12–267, learned tokens 268+, `nfkc_v1` normalization and pretokenizer v1, special matching, BPE/unigram encode, decode, deterministic tie-breaks, trainer (BPE merges + unigram forward-backward/EM), qbin sections 16–19, worked examples. |
| `docs/spec/migration-v1-to-v2.md` | Legacy v1/v1.1 format as implemented in `include/qwan/qbin.hpp` / `qbin_v1_1_format.hpp`, motivation, explicit removal of legacy external inference dependencies and hosted hooks, section-by-section concept mapping, incompatible changes, Path A rebuild / Path B converter procedures, acceptance tests. |
| `docs/spec/model-spec-language.md` | `.qms` language: lexer tokens/keywords/escapes/comments, EBNF grammar, version/import/namespace rules, `meta`/`tokenizer`/`tensor`/`op`/`graph`/`train` sections, expressions and precedence, builtin op/attribute schema, semantic validation rules, `QMSxxxx` diagnostics (human + JSONL), limits, examples and error examples. |
| `docs/spec/architecture.md` | One-page map tying all specs together, compile/runtime flow, file overview, invariants, agent-to-spec implementation table. |
| `docs/swarm/A01-report.md` | This report. |

## Key decisions (contract for implementers)

- **Format identity:** v2 is a clean break: new magic/version, 128-byte header,
  64-byte directory entries, 64-byte footer, 64-byte section alignment,
  checksums at every level (header, directory, footer, file, sections).
  Legacy magics are rejected with a migration pointer, never parsed as v2.
- **Section IDs are grouped and fixed:** 1 Meta, 2 Strings; 16–19 tokenizer;
  32–33 tensors; 48–52 graph (`GraphMeta`, `GraphNodes`, `GraphEdges`,
  `GraphAttrs`, `GraphAttrData`); 64–70 index (`IndexConfig`, `IndexDocs`,
  `IndexDocContent`, `IndexTerms`, `IndexPostings`, `IndexSkip`,
  `IndexDocMap`); 80–84 patterns; 96–103 optional reasoning. Reserved ranges
  are documented; unknown optional sections are skipped, unknown `REQUIRED`
  sections are rejected.
- **String pool:** sorted unique entries, ID 0 = empty string, 16-byte
  entries with CRC32C; all records use 32-bit string IDs (no `StrRef` slices).
- **Tokenizer is fixed-layout:** specials 0–11 with literal names, byte
  tokens 12–267 (ID 12+b), learned tokens 268+ assigned strictly by merge
  rank; one shared vocab with BPE merge ranks and Q16.16 unigram scores.
- **Tensor metadata:** `TensorDesc` is 128 bytes with inline 8 dims, dtype,
  row/col layout, quant scheme/axis/group; scales f32 and zero points i32
  live in section 33 pointed to by section-relative offsets (64-byte aligned).
  Quantized i8/i4 require explicit scales and zero points.
- **Graph representation:** exactly one graph per v2.0 file; nodes must be
  topologically sorted; edges sorted by `(dst_node, dst_slot)`; constants are
  `CONST` nodes with a `tensor` attribute; `INPUT`/`OUTPUT` nodes carry
  names; attributes are per-node contiguous slices with node-local key sort.
- **Model spec vs byte format separation:** `.qms` has no byte offsets; A08
  produces AST/IR, A10/A03 serialize. Builtin op schema tables must be shared
  between A08 and A09/A10 to prevent drift.
- **Determinism:** deterministic writer ordering, zero padding/reserved
  fields, standard FNV-1a 64 offset basis (`0xcbf29ce484222325`), integer-only
  encode-time unigram scoring, fixed tie-break rules.
- **No external inference deps:** v2 tree uses only native code and one
  `.qbin`; removed external components are only named in
  `migration-v1-to-v2.md` as required.

## Open items / notes for integrator and A02+

1. **A02/A03 must treat this spec as byte authority.** In particular, verify
   all static sizes from `qbin-v2.md` tables in header/format code (header
   128, directory 64, footer 64, Meta 32, tokenizer config 64/vocab 16/
   merges 16/scores 8, tensor desc 128, graph meta 32/node 64/edge 32/attr
   32, index config 64/doc 64/term 40/skip 16/doc-map entry 16, pattern
   header 16/record 32, alias 16, pin 32, cue 24, symbols 32, edge 16, rule
   24, type 32, intent 16, string header 40/entry 16).
2. **A04 index:** posting blocks use 4-byte alignment and 16-byte headers;
   skip entries are 16 bytes; `block_off` and `postings_off` point at block
   headers; term ordering is `(token_hash, token_bytes)`. Full validation
   versus lazy validation behavior is specified in `qbin-v2.md` §19.
3. **A05/A10 tensors:** `i4` packing is low nibble = even linear index, high
   nibble = odd (final unused high nibble = 0); quantized `LINEAR` uses
   weight `[out,in]` with `per_channel(axis=0)` by convention. `u32`/`bool`
   tensors are not representable in v2.0; `.qms` rejects them. A future
   extension needs a new dtype code/payload version.
4. **A06/A14 graph:** `GraphNode.in_edge_count` is the node arity for fixed
   ops and >=1 for `CONCAT`; each input slot must have exactly one incoming
   edge; edges must be contiguous/sorted per node. Standard attribute names
   and allowed value types are frozen in `neural-ir.md` §3.1/§4/§7.
5. **A07/A10 tokenizer:** default `vocab_size` must equal `268 +
   merge_count` in v2.0 (language currently enforces consistency; if
   corpus-limited training yields fewer merges, the compiler must rewrite
   both fields or reject). The tokenizer trainer's float64 EM is normative in
   algorithm/tie-break, with score quantization Q16.16 and
   `vocab_crc32c`/`IndexConfig.tokenizer_crc`/`Meta.tokenizer.fingerprint`
   all required to agree.
6. **A08 parser:** grammar has two context-sensitive spots documented in
   `model-spec-language.md`: parsing `version_directive` `FLOAT` spelling and
   distinguishing `optimizer = ident { ... }` from general expressions in
   `train`. The grammar is otherwise recursive-descent friendly; source spans
   should be retained for every node/attr for diagnostics. Use the stable
   `QMSxxxx` codes and JSONL schema.
7. **A15 training:** the `.qbin` stores forward graph only in v2.0; train
   sections are consumed by A15 together with the `.qms` source (or an
   in-memory plan). Trainable tensors are float tensors consumed in
   weight/bias/embedding/norm parameter slots; quantized tensors are never
   trainable. Checkpoints/new models go through the writer, never in-place.
8. **Migration/A20:** Path B conversion cannot preserve legacy tokenizer
   hashes or generative ternary/transition tables; those are explicitly
   dropped or must be rebuilt as a new `.qms`/graph. Legacy FNV-1a offset
   basis differs from standard v2 hashing, so recompute hashes rather than
   copying.
9. **No unresolved spec blockers** were identified. If implementation finds a
   needed op/attribute or payload field not listed, raise it through
   `docs/swarm/coordination.md` rather than inventing a private layout; any
   addition must update `qbin-v2.md` and `neural-ir.md` together.

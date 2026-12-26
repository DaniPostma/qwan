# Inspecting Guide

`qwan inspect` opens a qbin v2 bank through the loader and reports what is
actually in it: container integrity, metadata, tokenizer, tensors, graph,
index, and patterns. It never writes to the bank.

> **Status.** The Run 2 `qwan inspect` command is landing in waves; the
> loader/format sources under Run 1 landed without being compiled or tested by
> the swarm. Flags and output follow the contract in the
> [CLI reference](../cli-reference.md#qwan-inspect). Machine-readable consumers
> should pass `--json` and treat fields as additive.

## Commands

| Invocation | What it shows |
| --- | --- |
| `qwan inspect FILE` / `qwan inspect model FILE` | Summary: format/version/flags, section table, counts, checksums, key metadata. |
| `qwan inspect tensors FILE` | Tensor directory: name, dtype, shape, layout, quant scheme, data offsets/size. |
| `qwan inspect sections FILE` | Full section directory with IDs/kinds/offsets/sizes/counts/CRCs. |
| `qwan inspect graph FILE` | Graph meta/nodes/edges/attrs, inputs/outputs, op names. |
| `qwan inspect tokenizer FILE` | Tokenizer config, vocab/merge/score counts, special IDs, fingerprint/CRC. |
| `qwan inspect index FILE` | BM25 config (k1/b/avgdl/block size), doc/term/posting/skip/doc-map counts. |
| `qwan inspect meta FILE` | Metadata records and string-pool summary. |

Aliases `summary` and `header` map to `model`. Common options:

| Option | Default | Description |
| --- | --- | --- |
| `--section ID\|NAME` | all | Restrict detail to one section. |
| `--tensor NAME\|ID` | none | Show one tensor (with `tensors`). |
| `--node ID\|NAME` | none | Show one graph node (with `graph`). |
| `--limit N` | 100/all | Cap rows displayed. |
| `--offset N` | `0` | Pagination offset. |
| `--verify` / `--no-verify` | verify on | Verify CRC32C/CRC32 at header/directory/footer/file/section levels. |
| `--strict` | off | Reject newer minor versions/unknown required sections strictly. |
| `--checksums` | off | Show stored/computed checksum fields. |
| `--json` | off | JSON output. |

Exit codes: `0` on success (warnings possible), `4` on invalid/corrupt format,
`5` on legacy v1 or unsupported version, `3` if the file is missing. See
[exit codes](../cli-reference.md#exit-codes).

## Examples

```sh
qwan inspect model out/model.qbin
qwan inspect model out/model.qbin --verify --checksums
qwan inspect tensors out/model.qbin --json > tensors.json
qwan inspect tensors out/model.qbin --tensor embed --limit 1
qwan inspect graph out/model.qbin --node logits
qwan inspect sections out/model.qbin --section 67
qwan inspect tokenizer out/model.qbin --json
qwan inspect index out/model.qbin
qwan inspect meta out/model.qbin --section 1
```

## Reading the summary

A valid v2 bank reports:

- **Magic/version**: `QWBIN2\0\0`, major 2, minor 0. A v1/legacy magic is
  rejected with a `legacy_v1` error pointing at the migration guide—never
  parsed as v2.
- **Flags**: `LE` and `ZERO_COPY_CLEAN` required; `STRICT_CHECKSUMS` and
  `DETERMINISTIC_BUILD` are informational. Unknown flag bits are rejected.
- **Feature bits**: informational only; always trust the section directory.
- **Checksums**: header CRC32C, directory CRC32C, footer CRC32C, whole-file
  CRC32C, and per-section CRC32C + CRC32. `--verify` recomputes them; mismatch
  reports which level failed.
- **Sections**: ID, kind, flags (`REQUIRED`/`BLOB`), offset, size, count,
  alignment, payload version, checksums. Section IDs: 1 Meta, 2 Strings;
  16–19 Tokenizer; 32–33 Tensors; 48–52 Graph; 64–70 Index; 80–84 Patterns;
  96–103 optional Reasoning.
- **Metadata**: typed key/value records (`u64`, `i64`, `f64`, `bool`, `string`,
  `bytes`). Look for build/format/tokenizer/graph fingerprint entries.

## Tensors

`qwan inspect tensors` lists every tensor declared in the directory (section
32), including:

- name and ID, dtype (`f32`, `f16`, `i8`, `i4`, `i32`, `u8`), shape, layout;
- flags (trainable is a plan/compile flag; quantized tables are not trainable);
- for quantized `i8`/`i4`: scheme (`per_tensor`/`per_channel`/`per_group`),
  axis, group size, scale/zero-point locations;
- data offset/size and checksums; database pointers are never exposed—only
  section-relative/file offsets.

Use `--tensor NAME` to focus one tensor. The runtime maps weights read-only
and dequantizes at execution when required by reference semantics.

## Graph

`qwan inspect graph` shows the single serialized graph:

- nodes in topological order with op name/code, name, input/output slots, and
  typed attributes; `INPUT`/`CONST`/`OUTPUT` nodes are explicit;
- edges sorted by `(dst_node, dst_slot)`; each input slot has exactly one
  incoming edge;
- graph inputs/outputs lists.

Op codes are 1–23 (`INPUT` through `DEQUANTIZE`) per
[`neural-ir.md`](../spec/neural-ir.md). Dynamic dimensions are stored as `0`
and bound at runtime. If the bank has no graph, the command reports that
clearly rather than failing.

## Tokenizer

`qwan inspect tokenizer` reports section 16 config (vocab size, merge count,
mode, normalization/pretokenization versions, special/byte defaults) and the
size of sections 17–19 (vocab, merges, scores). It also shows the tokenizer
CRC/fingerprint. The runtime index must use the same tokenizer fingerprint;
mismatches are reported during validation.

## Index

`qwan inspect index` reports section 64 `IndexConfig`:

- `k1`, `b`, `avgdl`, block size (64 in v2.0 writers);
- doc count, term count, posting count, skip count, doc-map count;
- tokenizer CRC and postings/skip sizes matching sections 68/69.

It summarizes local BM25 contents; no document text is printed unless a
specific view/export option requests it. A bank without an index reports
`index: absent`.

## Patterns and optional reasoning

Pattern/alias/pin/cue tables (80, 82, 83, 84) and optional reasoning tables
(96–103) are reported by count/section summaries in `sections`/`model` and in
`--json` where present. They are optional; absence is normal for pure neural
graphs.

## JSON output and exit behavior

`--json` emits one JSON document to stdout (diagnostics/logs to stderr). Shape
(when successful):

```json
{
  "ok": true,
  "file": "out/model.qbin",
  "format": "qbin-v2",
  "version": "2.0",
  "flags": 3,
  "feature_bits": 47,
  "file_size": 0,
  "footer_offset": 0,
  "sections": [],
  "metadata": {},
  "counts": {"sections": 0, "tensors": 0, "graph_nodes": 0, "docs": 0},
  "verified": true
}
```

On failure:

```json
{"ok": false, "error": {"code": "CHECKSUM_MISMATCH", "message": "..."}}
```

Fields are additive; scripts should check `ok` and the relevant counts rather
than assuming a fixed section order.

## Next steps

- [qbin v2 overview](../qbin-v2-overview.md) — container layout at a glance.
- [`qbin-v2.md`](../spec/qbin-v2.md) — normative byte layout.
- [Compiling](compiling.md) — producing and verifying banks.
- [Troubleshooting](troubleshooting.md) — corrupted/legacy banks.

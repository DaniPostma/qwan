# A29 Report — Command: Pack / Unpack

Owner: A29 (Run 2, Wave 4). Scope written: `cli/src/commands/pack/` and this
report only. No compile, build, run, test, check, lint, or git command was
executed; verification was by file inspection. No TODO stubs remain.

## Shipped files

| file | contents |
|---|---|
| `cli/src/commands/pack/__init__.py` | Public API exports (`pack_bundle`, `unpack_bundle`, `verify_bundle`, signing/viewer/CLI helpers), package version. |
| `cli/src/commands/pack/__main__.py` | `python -m commands.pack` entry point. |
| `cli/src/commands/pack/errors.py` | Stable error hierarchy + exit codes: `PackError`, `BundleFormatError` (2), `ManifestError` (2), `IntegrityError` (3), `PathSafetyError` (4), `SignatureError` (5), `UsageError` (6), each with JSON `to_dict()`. |
| `cli/src/commands/pack/models.py` | `BundleHeader`, `BundleEntry`, `BundleInfo`, `VerifyIssue`, `VerifyReport`, `PackResult`, `UnpackResult` dataclasses with JSON serialization. |
| `cli/src/commands/pack/compression.py` | Streaming `store`/`deflate` (zlib)/`lzma` (XZ) codecs, `auto` selection, level validation, per-blob CRC, strict stream EOF/trailing-byte checks, MIME guess. |
| `cli/src/commands/pack/manifest.py` | Manifest schema constants, `manifest_json_schema()` (draft 2020-12), canonical deterministic JSON, member path validation, entry classification, manifest builder + strict validator. |
| `cli/src/commands/pack/format.py` | QWPACK v1 container header/manifest/payload reader/writer, `pack_bundle`, `collect_source_files`, streaming `iter_entry_data`, atomic output writer. |
| `cli/src/commands/pack/signing.py` | Detached signature interface + sidecar implementation: `SignatureProvider` protocol, `HmacSignatureProvider`, `CallableSignatureProvider` hook, provider registry, key loading (`key-file`/`key-env`/`key-hex`), signing payload, atomic sign/verify. |
| `cli/src/commands/pack/verify.py` | Structural + payload checksum verification report, detached signature verification, raising helper. |
| `cli/src/commands/pack/unpack.py` | Safe extraction with preflight conflict/symlink checks, atomic per-file writes, mode preservation, `--only` filtering. |
| `cli/src/commands/pack/progress.py` | Rich progress reporter (lazy import), silent no-op, simple fallback, context manager. |
| `cli/src/commands/pack/viewer.py` | Rich summary/table renderer, plain-text fallback, interactive Textual `PackViewerApp` (entries table with path/kind/compression/sizes/CRC32/SHA-256/mode + detail panel). |
| `cli/src/commands/pack/cli.py` | Argparse CLI for `qwan pack` (create/list/verify/view/extract/sign) and `qwan unpack`; default subcommand `create`; JSON output; Rich error/result rendering; parser registration helpers. |

## QWPACK v1 container contract

Little-endian layout: 104-byte header, UTF-8 canonical JSON manifest, then
concatenated entry blobs at payload-relative offsets.

Header struct `<8sHHIQQI32sQQII12s`:

- `magic` `8s` = `QWBNDL1\0`
- `format_version` `u16` = `1`
- `header_size` `u16` = `104`
- `flags` `u32` = `0` (unknown flags rejected)
- `manifest_offset` `u64` = `104`
- `manifest_size` `u64`
- `manifest_crc32` `u32` (IEEE CRC-32 of manifest bytes)
- `manifest_sha256` `32s`
- `payload_offset` `u64` = `manifest_offset + manifest_size`
- `payload_size` `u64`
- `entry_count` `u32`
- `header_crc32` `u32` (CRC-32 of header with this field zeroed)
- `reserved` `12s` = zero bytes

Each manifest entry records `path`, `kind` (`qbin`/`asset`/`manifest`/
`config`/`license`/`other`), uncompressed `size`, `compressed_size`,
`compression`, uncompressed `crc32` + `sha256`, compressed `blob_crc32`,
payload-relative `offset`, permission `mode`, optional `mime`/`role`. Offsets
must be contiguous and non-overlapping; sizes/totals/entry count must match
the header and bundle totals. `bundle.id` is a deterministic SHA-256 over
format/version/name/entry metadata. `model.primary`/`model.qbins` summarize
packed `.qbin` files; `assets` lists asset paths; `metadata` is arbitrary
JSON. Compression defaults to `auto` (store tiny/<64B files and already
compressed extensions, deflate otherwise) with `store`, `deflate`, `lzma`,
levels 0–9, and optional `--deterministic` / `SOURCE_DATE_EPOCH` timestamp.

## Verification and safety contracts

- **Verify (`verify_bundle`)**: header magic/version/size/CRC/reserved/bounds,
  manifest CRC/SHA/JSON/schema, entry path safety/duplicates/case collisions,
  contiguous offsets, header/manifest entry counts and payload totals, each
  blob CRC/size, decompressed size/CRC/SHA-256, decompressor EOF/trailing
  bytes, and optional detached signature. Returns structured `VerifyReport`
  with per-entry issues; CLI exit codes distinguish format (2), integrity (3),
  path safety (4), and signature (5) failures.
- **Pack (`pack_bundle`)**: rejects symlinks/non-regular sources, walks
  directories deterministically, supports include/exclude globs, detects
  collisions, skips the output/signature if inside the source tree, validates
  the manifest before writing, uses a temp payload + temp final bundle and
  `os.replace` with `fsync` for atomic output. Existing outputs require
  `--force`.
- **Unpack (`unpack_bundle`)**: verifies by default before touching disk;
  re-validates every member path (rejects absolute paths, drive/device names,
  backslashes, NUL/control chars, empty/`.`/`..` segments, trailing dot/space);
  rejects symlinked destination/parents and existing symlink/special targets
  even with `--force`; preflights file/directory path conflicts and existing
  files; creates parents with `lstat` checks; writes each file to an exclusive
  temp file in the target directory, fsyncs, chmods, re-checks the target,
  then `os.replace`; supports `--only` globs and `--no-verify` (per-entry
  stream checks still enforced).
- **Signing hooks**: detached sidecar JSON (`<bundle>.sig`, schema
  `qwan.bundle.signature`, version 1) carries `algorithm`, `key_id`,
  `bundle_sha256`, `bundle_size`, `created_at`, base64 `signature`. Signed
  payload is canonical JSON `{domain: "qwan-bundle-signature-v1",
  bundle_sha256, bundle_size, key_id, algorithm}`. Integrations can implement
  `SignatureProvider` (`algorithm`, `key_id`, `sign(payload)`,
  `verify(payload, signature)`), wrap callables with
  `CallableSignatureProvider`, or register factories via `register_provider`.
  Built-in `hmac-sha256` uses constant-time comparison. Signature writes are
  atomic and require `--force` to overwrite.

## CLI surface / integration

- `qwan pack create [SOURCES...] [-o FILE] [--name N] [--compression auto|store|deflate|lzma] [--level 0-9] [--include G --exclude G] [--metadata K=V] [--description S] [--deterministic] [--force] [--key-file|--key-env|--key-hex] [--key-id ID] [--signature FILE] [--view [--plain]] [--json] [--no-progress]`
  (`qwan pack SOURCES...` defaults to `create`).
- `qwan pack list BUNDLE [--json]` (aliases `ls`, `inspect`).
- `qwan pack verify BUNDLE [--signature FILE] [key args] [--json]`
  (alias `check`).
- `qwan pack view BUNDLE [--plain] [--json]` (aliases `show`; Textual TUI on
  TTY, Rich/plain table otherwise).
- `qwan pack extract BUNDLE [-d DEST] [--force] [--only G] [--no-verify] [--signature FILE] [key args] [--json]`.
- `qwan pack sign BUNDLE [-o SIG] [--force] [key args] [--json]`.
- `qwan unpack BUNDLE [-d DEST] ...` (default destination
  `./<name>.unpacked`).
- JSON mode emits result/error objects to stdout and suppresses progress;
  errors remain machine-readable via `{"ok": false, "error": {code, message, details}}`.
- Integration hooks: `add_pack_subparser(subparsers)`,
  `add_unpack_subparser(subparsers)`, `pack_command(args)`,
  `unpack_command(args)`, `pack_main(argv)`, `unpack_main(argv)`, `main(argv)`;
  subparsers set `args.func` for dispatchers that call it directly. All Rich
  and Textual imports are lazy; the package imports with stdlib only.

## Open items / notes

1. `docs/spec/cli-stack.md` was not present during this pass; the module uses
   the provisional layout (`cli/src/commands/pack/`), Python 3.10+ syntax, and
   only stdlib at import time plus lazy Rich/Textual imports. Integrator may
   wire `add_pack_subparser` / `add_unpack_subparser` into `qwan_cli.main` and
   optionally reuse `output` JSON conventions.
2. No end-to-end `qwan pack` smoke test was run (swarm rule); release gates
   should exercise create/list/verify/view/unpack/sign, corrupt-byte detection,
   traversal/symlink fixtures, and Textual viewer in a real environment.
3. Signing is hook-based: only HMAC-SHA256 is built in (stdlib); asymmetric
   providers are intentionally left to integrations implementing
   `SignatureProvider` or registering a factory. Sidecar signatures sign the
   whole bundle digest, not individual entries.
4. Extraction is atomic per file and verifies the whole bundle first by
   default; a crash mid-extraction can leave already-replaced files (no
   cross-tree staging directory rollback). Existing output files require
   `--force` unless extracted into a fresh destination.
5. The container is a custom QWPACK format rather than zip/tar, chosen for
   deterministic canonical manifests, explicit per-entry compressed/uncompressed
   checksums, and strict header validation. Manifest schema is documentation +
   validator + `manifest_json_schema()`; no schema file was written outside the
   owned pack path.

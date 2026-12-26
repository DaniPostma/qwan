# QWAN Installer — Artifacts, Manifests, Checksums, and Signatures

Status: **normative, Run 4**. Owner: A01 (Installer Architect / Spec).
Elaborates [`installer-spec.md`](installer-spec.md); any conflict resolves in
favor of `installer-spec.md`. This document defines the exact prebuilt
release artifact, payload manifest, release manifest, checksum and signature
encodings, trust-store format, verification algorithms, package-manager asset
mappings, and provenance/license rules. All JSON and text formats are
normative wire formats; implementations MUST reject malformed input rather
than guessing.

The keywords MUST, MUST NOT, REQUIRED, SHALL, SHALL NOT, SHOULD, SHOULD NOT,
MAY, and OPTIONAL are interpreted as described in RFC 2119 / RFC 8174.

---

## 1. Release asset set

For a release version `<version>` (SemVer 2.0 without leading `v`), the
release base publishes:

| Asset | Required | Purpose |
|---|---|---|
| `qwan-studio-<version>-linux-x86_64.tar.gz` | For Linux x86_64 | Prebuilt installer artifact. |
| `qwan-studio-<version>-linux-arm64.tar.gz` | For Linux arm64 | Prebuilt installer artifact. |
| `qwan-studio-<version>-macos-x86_64.tar.gz` | For macOS x86_64 | Prebuilt installer artifact. |
| `qwan-studio-<version>-macos-arm64.tar.gz` | For macOS arm64 | Prebuilt installer artifact. |
| `SHA256SUMS` | Yes | Digest list for the published release assets. |
| `SHA256SUMS.sig` | Yes | Detached Ed25519 signature over the exact bytes of `SHA256SUMS`. |
| `qwan-release.json` | Yes | Signed channel/release manifest used by `--version latest`, `--channel`, and `update --check`. |
| `qwan-release.json.sig` | Yes | Detached Ed25519 signature over the exact bytes of `qwan-release.json`. |
| `install.sh` | Yes | POSIX bootstrap script (not executed from the network before download; user explicitly pipes it to `sh`). |
| `install.sh.sig` | SHOULD | Detached signature over `install.sh` for out-of-band verification; never required by the script to install an artifact. |

A release MAY include additional architecture artifacts, a musl variant, or
prebuilt optional native components (`qwan-compile`, `qwan-run`, `qwan-train`)
inside the platform artifact. Extra assets MUST also be listed in
`SHA256SUMS` and `qwan-release.json`. A release MUST NOT omit an artifact for
a platform+architecture that `qwan-release.json` declares supported.

Asset names match:

```text
qwan-studio-<semver>-<os>-<arch>.tar.gz
```

with `<os>` in `linux|macos`, `<arch>` in `x86_64|arm64`. No aliases are
published under other names for the shell installer; the platform installer
resolves the exact canonical name.

### 1.1 Archive layout

The tar.gz archive has exactly one top-level directory with the artifact stem
without `.tar.gz` (for example
`qwan-studio-2.0.0-linux-x86_64/`). The archive contains no leading `./` on
member names beyond the top-level directory prefix, no absolute path, no `..`
component, no device/FIFO/hardlink member, and no symlink member (the
installer rejects all non-regular, non-directory members). The payload inside
that directory is:

```text
qwan-studio-<version>-<os>-<arch>/
  manifest.json                              # payload manifest, Section 2
  bin/qwan-studio                            # executable launcher (0755)
  bin/qwan                                   # executable compatibility launcher (0755)
  bin/qwan-tui                               # optional compatibility launcher (0755)
  libexec/qwan/                              # bundled runtime + application files
    ...                                      # prebuilt only; may include Python
                                             # runtime/libs and native wheels
  share/qwan/completions/
    qwan-studio.bash
    qwan-studio.zsh
    qwan-studio.fish
    qwan.bash
    qwan.zsh
    qwan.fish
    _qwan-studio                             # zsh compdef file (may be same bytes as .zsh)
    _qwan
  share/qwan/man/man1/
    qwan-studio.1
    qwan.1
  share/qwan/notices/
    LICENSE
    NOTICE
    <third-party notices>
  share/qwan/README.md                       # optional product readme
```

The archive MUST NOT include `install-manifest.json`, `state.json`, `current`
or any installer state, version-directory wrapper named `versions/`, user
configuration, model files, or pre-existing owner/group metadata. The
installer maps the archive's `bin/`, `libexec/`, `share/`, and `manifest.json`
into `$LIB_DIR/versions/<version>/` and creates the stable launchers and
symlink layout from [`installer-spec.md`](installer-spec.md) §4.2.

`bin/qwan-studio`, `bin/qwan`, and `bin/qwan-tui` are the only required
executables; `libexec/qwan` contains the bundled application entry point(s).
The launchers MUST locate the payload relative to themselves as specified in
`installer-spec.md` §4.3. A launcher MAY be a shell wrapper, but it MUST be
POSIX `sh` compatible, contain no absolute build-machine paths, and MUST NOT
invoke package managers or compilers.

### 1.2 Tar and gzip determinism

Release archives MUST be reproducible for a fixed source revision and build
toolchain:

- File order sorted by byte-wise path (LC_ALL=C), directories before contents
  or sorted consistently; no duplicate members.
- `mtime` normalized to the release timestamp (`SOURCE_DATE_EPOCH`, integer
  seconds, UTC) or a fixed constant; the same value is used in gzip header
  with no original filename/comment.
- `uid=0`, `gid=0`, `uname=""`, `gnu=""` (or empty strings).
- Modes normalized: directories `0755`; regular files `0644` except
  executables (`bin/*` launchers, native binaries, executable scripts)
  `0755`. No setuid, setgid, sticky bits.
- gzip level 9 with no filename header; no trailing garbage; valid CRC/ISIZE.
- No compiled Python bytecode (`.pyc`) unless it is hash-based,
  checked-hash deterministic, records no source mtime, and its path/hash is
  listed in `manifest.json`. Runtime execution against immutable version
  directories MUST disable bytecode writes or redirect caches to the user
  cache/state directory; it MUST NOT create files inside
  `$LIB_DIR/versions/<ver>/`.
- All text files use LF line endings; no host-specific temporary paths,
  build usernames, random IDs, or current-time timestamps in payload headers.

---

## 2. Payload manifest (`manifest.json`)

`manifest.json` is at the artifact top level and inside the installed
version directory. It is the artifact's self-description and integrity
inventory. It is covered by the archive digest (and therefore by
`SHA256SUMS` + signature); it is not self-signed separately.

### 2.1 Canonical JSON

All manifests and signed JSON documents use canonical JSON:

- UTF-8, no BOM, no comments, no trailing commas, LF at end of file.
- Object keys sorted lexicographically by Unicode code point; no duplicate
  keys.
- No insignificant whitespace (separators `,` and `:`), except a single
  trailing LF.
- Numbers are integers where schema says integer; no floats, `NaN`,
  `Infinity`, or exponential notation.
- Strings are valid UTF-8 escaped per RFC 8259; paths use `/` and are
  relative to the payload root, with no `./` prefix and no trailing `/`.
- Boolean values are `true`/`false`; null only where schema permits.

Implementations MUST reject duplicate keys, invalid UTF-8, non-canonical
control characters, and unknown top-level schema versions. Unknown optional
fields inside a known schema version MAY be ignored only where marked
extensible; consumers MUST preserve unknown fields only in their own
non-normative state, never trust them for safety decisions.

### 2.2 Schema

```json
{
  "schema": 1,
  "kind": "qwan-payload-manifest",
  "version": "2.0.0",
  "release_tag": "v2.0.0",
  "source": {
    "repository": "https://github.com/DaniPostma/qwan",
    "revision": "<40-or-64-hex git commit>"
  },
  "platform": {
    "os": "linux",
    "arch": "x86_64"
  },
  "compatibility": {
    "min_os": "12.0",
    "min_glibc": "2.28",
    "min_kernel": "4.14",
    "libc": "glibc",
    "python": "3.11",
    "terminal": "ansi-or-ascii-tier"
  },
  "entrypoints": {
    "studio": "bin/qwan-studio",
    "qwan": "bin/qwan",
    "qwan_tui": "bin/qwan-tui"
  },
  "assets": {
    "completions": [
      "share/qwan/completions/_qwan",
      "share/qwan/completions/_qwan-studio",
      "share/qwan/completions/qwan-studio.bash",
      "share/qwan/completions/qwan-studio.fish",
      "share/qwan/completions/qwan-studio.zsh",
      "share/qwan/completions/qwan.bash",
      "share/qwan/completions/qwan.fish",
      "share/qwan/completions/qwan.zsh"
    ],
    "man_pages": [
      "share/qwan/man/man1/qwan-studio.1",
      "share/qwan/man/man1/qwan.1"
    ],
    "notices": [
      "share/qwan/notices/LICENSE",
      "share/qwan/notices/NOTICE"
    ]
  },
  "license": "MIT",
  "built_at": "2026-12-26T00:00:00Z",
  "file_count": 1234,
  "total_bytes": 45678901,
  "files": [
    {
      "path": "bin/qwan",
      "type": "file",
      "size": 512,
      "mode": 493,
      "sha256": "<64 lowercase hex>"
    },
    {
      "path": "bin/qwan-studio",
      "type": "file",
      "size": 512,
      "mode": 493,
      "sha256": "<64 lowercase hex>"
    }
  ]
}
```

Field requirements:

| Field | Rule |
|---|---|
| `schema` | Integer `1` for this specification. A future incompatible layout bumps schema and artifact name policy in a new spec revision. |
| `kind` | Exact string `qwan-payload-manifest`. |
| `version` | Exact SemVer of the artifact; MUST equal the version in the artifact filename and the installed version directory name. |
| `release_tag` | `v<version>`; informational consistency check. |
| `source.repository` | Canonical project repository URL without credentials. |
| `source.revision` | Lowercase hex commit id (40 for SHA-1 git, 64 for SHA-256 git); exact length matches algorithm. |
| `platform.os` | `linux` or `macos`; MUST match artifact filename and detected/staged target. |
| `platform.arch` | `x86_64` or `arm64`; MUST match artifact filename and staged target. |
| `compatibility` | Object of minimum requirements. `min_os` is macOS product version; `min_glibc`/`min_kernel` apply to Linux and are omitted or null on macOS; `libc` is `glibc` for standard Linux, `macos` for macOS; `python` declares the bundled runtime floor (informational when the runtime is fully bundled, normative when the platform interpreter is used); `terminal` describes TUI capability assumptions. Installer compares declared minimums against detected environment and rejects incompatible artifacts with exit `14`. |
| `entrypoints` | Relative paths to required launchers; all MUST exist among `files` and be executable (`mode` has owner-execute). `studio` MUST equal `bin/qwan-studio`; `qwan` MUST equal `bin/qwan`; `qwan_tui` when present MUST equal `bin/qwan-tui`. |
| `assets` | Sorted lists of relative paths for completion files, man pages, and notices. Required entries are `qwan-studio` and `qwan` completions (bash/zsh/fish or zsh `_` aliases), both man pages, and `LICENSE` + `NOTICE` notices. |
| `license` | SPDX identifier for the QWAN application (`MIT` unless superseded by a release-wide license change). |
| `built_at` | UTC ISO-8601 timestamp rounded to seconds, informational only. It MUST NOT affect ordering, extraction, or reproducibility of file bytes; release CI MAY set it from `SOURCE_DATE_EPOCH` for deterministic manifests. |
| `file_count` / `total_bytes` | Exact counts over `files`; used for pre-extraction sanity limits and post-extraction verification. |
| `files` | Sorted by `path` in C-locale byte order; one entry per regular file in the payload, including `manifest.json`? **No** — `manifest.json` does not list itself. Every other file MUST be listed exactly once. |

Each file entry has:

- `path`: relative path under the payload root, `/` separators, no leading
  `./`, no empty components, no `.` or `..`, no NUL, no newline, not
  `manifest.json`.
- `type`: exact string `"file"`. Symlinks, directories, devices, and other
  types are not permitted in `files`; directories are implicit.
- `size`: non-negative integer exact byte length.
- `mode`: integer permission bits; only `0644` (420) or `0755` (493) are
  permitted for regular files and `0755` for executables. The installer
  strips group/other write bits and validates the observed mode is no broader
  than declared.
- `sha256`: 64 lowercase hex digits of the file's exact bytes.

### 2.3 Validation algorithm

After safe extraction into private staging, but before any activation:

1. Parse via canonical JSON; reject schema/kind mismatch, malformed hashes,
   duplicate paths, unsorted `files`, path traversal, and missing required
   fields.
2. Confirm `version` and `platform` match the resolved artifact name and the
   expected target.
3. Confirm `compatibility` is satisfied by the current platform (or the
   explicitly overridden test/staging target only where documented; override
   never skips the launcher probe).
4. Walk the extracted tree (without following symlinks): every file MUST be
   listed in `files`, every listed file MUST exist as a regular file, sizes
   MUST match, SHA-256 MUST match, and modes MUST be normalized as declared.
   Header/manifest-walk order does not matter because staging is private;
   reject any extra file (except the top-level manifest itself), missing
   file, or non-regular entry.
5. Confirm `file_count` and `total_bytes` match the observed values and stay
   within configured safety limits.
6. Confirm required entrypoints/assets exist and launchers are executable.
7. Run the staged launcher probe (`bin/qwan-studio --version` and `--help`,
   and `bin/qwan --version`) with a clean environment and stdin
   `/dev/null`, per `installer-spec.md` §5.5/§10.2.

Any failure is exit `8` (integrity) unless the sole failure is an unsupported
compatibility constraint, which is exit `14`; nothing is activated and the
previous installation remains untouched.

---

## 3. Checksum file (`SHA256SUMS`)

New releases publish a canonical checksum file with LF line endings, exactly
one trailing LF, and entries sorted by filename in C-locale byte order:

```text
<64-lowercase-hex><two spaces><basename>
```

Requirements:

- Exactly two ASCII space characters between digest and filename. No leading
  `./`, no directory components, no tabs, no CRLF, no trailing spaces, no
  duplicate filenames.
- Only files published in the same release base for the shell installer and
  release metadata MAY be listed; at minimum every artifact, `install.sh`,
  `qwan-release.json`, and `SHA256SUMS.sig` (the signature file itself may be
  omitted to avoid recursive listing; if included its digest is verified as a
  normal file). `SHA256SUMS` MUST NOT list itself.
- Lines beginning with `#` are not part of the canonical v2 format; the
  compatibility parser MAY skip `#` comments, blank trailing lines, and BSD
  `SHA256 (file) = digest` or `digest *file` forms, but MUST normalize the
  digest to lowercase 64 hex and require the extracted filename to equal the
  selected asset basename with no path traversal. Malformed entries cause
  exit `8` whenever they relate to the selected asset or if the file has
  ambiguous duplicate entries.

Selection of the artifact entry:

1. Compute the canonical basename for the resolved platform from the release
   manifest/filename rule.
2. Find exactly one entry whose filename equals that basename. Zero entries
   → exit `4` (artifact/checksum entry not found for this platform); more
   than one → exit `8`.
3. If `--sha256`/`QWAN_SHA256` is also supplied, it MUST equal the selected
   entry; disagreement → exit `8`. If no checksum file is available but an
   explicit pinned SHA-256 is supplied for an offline/local artifact, the
   pinned digest satisfies the mandatory checksum requirement; signature
   policy still applies unless explicitly overridden.

Digest calculation uses the complete downloaded bytes and standard SHA-256.
Supported hash tools and fallbacks are specified in
`installer-spec.md` §5.3; output is parsed as exactly 64 hex digits and never
trusted via shell word-splitting.

---

## 4. Signatures and trust anchors

### 4.1 Algorithm and key encoding

- Algorithm: Ed25519 per RFC 8032 (strict verification: canonical point
  encodings, `S < L`, reject small-order/invalid points, reject malformed
  lengths). Pure-Python RFC 8032 verification as in
  `cli/src/commands/update/verify.py` is conformant.
- Public key: 32 raw bytes, encoded in trust stores as base64 (standard or
  URL-safe with optional prefix `ed25519:`) or 64 hex chars with optional
  `hex:`. Private/signing keys MUST NEVER appear in the repository, artifact,
  trust store, or installed files.
- Signature: 64 raw bytes, encoded in JSON as standard base64 without
  whitespace (padding optional on input, required canonical on output).
- `key_id`: 64 lowercase hex characters equal to
  `SHA-256(raw 32-byte public key)`. Short display forms (first 16 hex chars)
  MAY be printed, but stored `key_id` values and trust-store keys MUST be the
  full 64-hex fingerprint for new releases. A trust store MAY also contain an
  entry keyed by a legacy arbitrary id mapping to a key; its fingerprint is
  computed from the key bytes and used for display/recording.

### 4.2 Detached signature envelope

`SHA256SUMS.sig`, `qwan-release.json.sig`, and `install.sh.sig` use a
canonical JSON envelope:

```json
{
  "algorithm": "ed25519",
  "key_id": "<64-hex sha256 of raw public key>",
  "signature": "<base64 of 64-byte Ed25519 signature>",
  "signed": {
    "name": "SHA256SUMS",
    "size": 512,
    "sha256": "<64-hex sha256 of exact signed bytes>"
  },
  "schema": 1
}
```

Rules:

- The signed message is the **exact raw bytes** of the named file, with no
  normalization, stripping, or reserialization. `signed.name` is the base
  filename, `signed.size` is its byte length, and `signed.sha256` its digest;
  all three MUST agree with the downloaded/signed file before cryptographic
  verification, otherwise exit `8`.
- `schema` MUST be integer `1`; `algorithm` MUST be `ed25519` (lowercase).
  Unknown algorithms are rejected with exit `8`.
- A compatibility parser MAY accept a single raw signature token (base64 or
  hex, 64 bytes) with no envelope and try all active trusted keys; release
  automation MUST emit the envelope above.
- Multiple signatures MAY be published by publishing additional files
  `SHA256SUMS.sig.2`, `SHA256SUMS.sig.3` or a future schema; the v2 installer
  requires at least one valid trusted signature for `SHA256SUMS.sig`. For key
  rotation, include the old and new keys in the installer/trust store and
  publish signatures from both during a transition window; replacement of the
  pinned key set happens in a new installer script release with release notes.

### 4.3 Trust store (`--trusted-keys FILE`, `QWAN_TRUSTED_KEYS`)

The trust store is a canonical JSON document (or a path to one; an inline
JSON string MAY be accepted via `QWAN_TRUSTED_KEYS`):

```json
{
  "schema": 1,
  "keys": [
    {
      "key_id": "<64-hex fingerprint>",
      "algorithm": "ed25519",
      "public_key": "<base64 32 bytes or hex:...>",
      "status": "active",
      "not_before": "2026-01-01T00:00:00Z",
      "not_after": null,
      "comment": "QWAN release key 2026"
    }
  ]
}
```

- `status`: `active` (accepted), `retired` or `revoked` (rejected for new
  signatures; a revoked key fails verification even over a previously valid
  checksum). Missing status defaults to `active`.
- `not_before`/`not_after` if present are UTC ISO-8601; an envelope is
  rejected outside the key's validity window. Revocation/expiry checks use
  the current UTC time and never depend on the artifact timestamp.
- A simplified mapping form `{"<key_id>": "<base64-or-hex>"}` and a list of
  key strings MAY be accepted by the compatibility parser; new tooling emits
  the object form. Unknown fields are ignored only for forward-compatible
  metadata; an entry with an unsupported `algorithm` fails with exit `8`.
- Default trust: the bootstrap script embeds the official release public
  keys and fingerprints (no private material), and writes them to a signed
  trust context or passes them inline to the verification step. The product
  updater reads its bundled official key(s) from the installed payload and
  MAY merge user-supplied trusted keys from
  `${XDG_CONFIG_HOME:-$HOME/.config}/qwan/trusted-keys.json` only when
  signature policy requires/allows user keys; explicit `--trusted-keys`
  replaces or augments per the documented option semantics (default: merge
  with official keys, and require at least one valid signature; a signature
  by an unknown key fails only if no trusted key validates, except that a
  signature attributed to a known key that fails verification is always a
  hard tamper failure).
- If a signature is present but its `key_id`/fingerprint is not found in the
  trusted set, verification fails with exit `8` under strict/default
  network policy. `--trusted-keys` with multiple active keys accepts any
  active key that verifies.

### 4.4 Verification procedure

For a signed file `F` and signature `F.sig`:

1. Read `F.sig` as canonical JSON (or compatibility raw token). Reject
   malformed JSON, unknown schema/algorithm, invalid base64/hex, or
   signature length ≠ 64 bytes → exit `8`.
2. Check `signed.name == basename(F)` (for `SHA256SUMS`), size, and SHA-256
   of `F` match the envelope → mismatch exit `8`.
3. Resolve candidate public key by `key_id` in the active trust set (or try
   all active keys for raw token). Missing, revoked, or expired key → exit
   `8`; immediately reject a known key whose signature fails (tamper
   indicator), do not fall back to ignoring it.
4. Verify Ed25519 over the exact bytes of `F`; failure → exit `8`.
5. Only after success use the checksum entries in `SHA256SUMS` and record
   the verifying key fingerprint in `state.json` and
   `install-manifest.json`.

For release artifacts:

1. Download artifact, `SHA256SUMS`, and `SHA256SUMS.sig` into private temp.
2. Verify `SHA256SUMS.sig` over raw `SHA256SUMS` and select/compare the
   artifact digest (order per `installer-spec.md` §5.5; extraction and
   activation happen only after both checks pass).
3. If `--sha256` is supplied, verify it matches the signed entry and the
   artifact.
4. Never fetch or trust a trusted-keys file over the same untrusted channel
   as an artifact unless it is itself signed by an already pinned key.
5. On any failure remove temp files; never execute artifact content; leave
   the current installation unchanged.

`--no-signature` skips steps 1–2 of signature verification only, prints a
stderr warning naming the artifact and the unsigned policy, and still
requires SHA-256; it is rejected for default HTTPS network policy unless an
explicit local/offline source or development override is documented (exit
`2` for forbidden flag combination if attempted against the official
network default). `--require-signature` requires a signature even for local
paths. Policy precedence: CLI flag > environment (`QWAN_REQUIRE_SIGNATURE`,
`QWAN_NO_SIGNATURE`) > default (online official = required; explicit local
file = required if checksums signature is available, otherwise requires
`--no-signature` or a pinned digest + explicit local policy documented in
`installer-spec.md` §5.4). Conflicting `--require-signature` and
`--no-signature` fail with exit `2`.

---

## 5. Release manifest (`qwan-release.json`)

`qwan-release.json` is the signed channel index used for latest resolution,
channel eligibility checks, and `qwan-studio update --check`. It is signed
with the same detached envelope rules (`qwan-release.json.sig`). It is
versioned in the schema itself, and a new release publishes a new signed
manifest at the release base (or a channel-specific path declared by the
bootstrap defaults).

### 5.1 Schema

```json
{
  "schema": 1,
  "kind": "qwan-release-manifest",
  "version": "2.0.0",
  "tag": "v2.0.0",
  "channel": "stable",
  "channels": ["stable"],
  "released_at": "2026-12-26T00:00:00Z",
  "source": {
    "repository": "https://github.com/DaniPostma/qwan",
    "revision": "<40-or-64-hex>"
  },
  "required_signatures": 1,
  "assets": [
    {
      "name": "qwan-studio-2.0.0-linux-x86_64.tar.gz",
      "kind": "archive",
      "format": "tar.gz",
      "platform": "linux",
      "arch": "x86_64",
      "size": 45678901,
      "sha256": "<64 lowercase hex>",
      "url": "qwan-studio-2.0.0-linux-x86_64.tar.gz",
      "min_os": null,
      "min_glibc": "2.28",
      "min_kernel": "4.14"
    }
  ],
  "checksums": {
    "name": "SHA256SUMS",
    "sha256": "<64 lowercase hex>"
  },
  "signature": {
    "name": "SHA256SUMS.sig",
    "sha256": "<64 lowercase hex>"
  },
  "notices": {
    "license": "MIT",
    "url": "share/qwan/notices/NOTICE"
  }
}
```

Rules:

- `version` is the release of the manifest itself; `channels` contains all
  channels for which this version is eligible (`stable`, `beta`). `channel`
  is the primary channel (for `stable`, beta releases set
  `channels: ["beta"]` and `channel: "beta"`; `stable` MUST NOT list a
  prerelease).
- `assets` names/sizes/digests MUST match `SHA256SUMS` for each listed file;
  a mismatch between manifest and checksum file is exit `8`.
- `url` is relative to the release base for canonical manifests. Absolute
  HTTPS URLs MAY be accepted only when their host matches the configured
  release base or allowlist; credentials/traversal are rejected. An installer
  may resolve assets from the configured `--release-url` base using `name`
  when `url` is relative.
- Channel resolution picks the highest SemVer version whose `channels`
  includes the requested channel and whose manifest signature verifies. A
  manifest signed by an untrusted key is rejected; an unsigned manifest is
  never used for resolution. If two artifacts/versions tie or a platform
  entry is missing, fail exit `4`/`8`, never silently choose another
  platform.
- `required_signatures` defaults to `1`; a release requiring multiple
  distinct trusted signatures (multi-sig) MUST publish compatible additional
  signature envelopes and the installer enforces the declared minimum
  against trusted keys.
- `update --check` compares SemVer of current installation against the
  resolved version for the requested channel and prints
  current/latest/up-to-date/update-available; exit `0` if comparison
  succeeded, including when an update is available (per CLI contract), and
  transport/signature failures use exit `10`/`8`.

### 5.2 Update cache

Cached manifests/artifacts under `$CACHE_DIR` are stored with sidecar digests
and verification metadata (source URL without credentials, key fingerprint,
time fetched). Every cache entry is reverified for digest and signature
before use; cache poisoning is therefore equivalent to network tampering and
fails exit `8`. Expired/corrupt cache entries are removed/re-fetched unless
`--offline`, in which case a cache miss is exit `10`. `--offline` never
accepts unsigned or digest-mismatched cached data.

---

## 6. Package-manager asset mapping

Package recipes ship the same canonical completion, man, and notice assets
described in `installer-platforms.md` §4. The artifact-to-package mapping is:

| Package output | Source in repository / artifact | Installed path |
|---|---|---|
| `qwan-studio` command | Bundled entry point `qwan_cli`/Studio front door; wrapper in package | `/usr/bin/qwan-studio` or package store `bin/qwan-studio`; Homebrew/Nix `bin/` prefixes |
| `qwan` command | Same bundled app compatibility entry point | `/usr/bin/qwan` / package store `bin/qwan` |
| `qwan-tui` alias | Optional wrapper/symlink to `qwan-studio` where policy permits | `/usr/bin/qwan-tui` or store `bin/qwan-tui` |
| bash completions | `packaging/completions/qwan-studio.bash`, `qwan.bash` | `/usr/share/bash-completion/completions/qwan-studio`, `qwan`; Homebrew `etc/bash_completion.d` or `share/bash-completion/completions`; Nix `$out/share/bash-completion/completions` |
| zsh completions | `packaging/completions/qwan-studio.zsh`/`_qwan-studio`, `qwan.zsh`/`_qwan` | `/usr/share/zsh/site-functions/_qwan-studio`, `_qwan`; Nix `$out/share/zsh/site-functions` |
| fish completions | `packaging/completions/qwan-studio.fish`, `qwan.fish` | `/usr/share/fish/vendor_completions.d/qwan-studio.fish`, `qwan.fish`; Nix `$out/share/fish/vendor_completions.d` |
| man pages | `packaging/man/qwan-studio.1`, `qwan.1` | `/usr/share/man/man1/qwan-studio.1`, `qwan.1`; Nix `$out/share/man/man1`; Homebrew `share/man/man1` |
| notices | `LICENSE`, `NOTICE`, third-party notices | `/usr/share/doc/qwan/` or package metadata; must be present in distro legal section |
| shell rc edits | None | Package scripts MUST NOT write rc files or user config |
| ownership manifest/current symlink | None | Package manager owns files; no `$LIB_DIR` layout in `/usr` |
| updates | Package manager | `qwan-studio update` detects package-managed installation and exits `5`/`7` with `E_PACKAGE_MANAGED` and the package-manager command; never replaces package-owned files |

Distro packages MAY resolve Python dependencies from distro packages
instead of bundling them inside the wheel-based artifact, but the runtime
contract (`qwan-studio`, XDG paths, completion/man assets, no network at
first launch) must match. Docker images install prebuilt wheels offline from
`/wheels` in the runtime stage and expose `qwan-studio` entrypoint; the
container itself is treated as package-managed by the update command.

Release CI MUST verify package artifacts and shell artifacts come from the
same tagged source revision and report matching `qwan-studio --version`
strings (version and commit line where available).

---

## 7. Provenance, license, and release gate

Every published release MUST pass this gate before the asset set is
considered releasable:

1. **Source pinning.** Every artifact records `source.revision`; the tag
   points to that revision; package recipes use the same revision and
   non-placeholder checksums. The build provenance record (release notes or
   signed manifest) names the build workflow, toolchain versions, and the
   `SOURCE_DATE_EPOCH` used.
2. **License inclusion.** Every artifact carries `LICENSE`, `NOTICE`, and
   third-party license/notice files covering the bundled runtime and all
   Python/native dependencies. A machine-readable license list (SPDX ids)
   MUST be present in `share/qwan/notices/` or an SBOM referenced by the
   release notes; generated SBOM attached to the release MUST list direct and
   transitive components and licenses. If a dependency's license forbids
   binary redistribution in this form, the release is blocked.
3. **No secret leakage.** Artifacts, manifests, and signatures contain no
   signing private keys, tokens, credentials, or build-host environment
   dumps. `qwan-release.json` and `SHA256SUMS` contain no URL credentials or
   query tokens.
4. **Checksums/signatures published together.** `SHA256SUMS` and
   `SHA256SUMS.sig` are generated only after all artifacts are immutable,
   cover every published asset, and verify with the embedded official keys.
   `qwan-release.json` and its signature are published/updated atomically
   with the channel pointer by the release workflow.
5. **Reproducibility smoke.** Release pipeline SHOULD rebuild at least one
   artifact in a clean environment from the tagged revision with the same
   toolchain and `SOURCE_DATE_EPOCH` and compare SHA-256 to the published
   artifact; mismatches must be explained or fixed before publication.
6. **Prebuilt guarantee.** Release pipeline build steps occur only on
   trusted build hosts. The published artifact contains the complete
   runtime; no installer/update path performs compilation, dependency
   resolution, or source download. A release that cannot produce a platform
   artifact omits that platform from `qwan-release.json` and must not claim
   support for it in install guidance.
7. **Trust-key rotation.** Release notes and the bootstrap script update
   keys together in a signed installer release; revoked keys remain listed
   as `revoked` or are removed in a new script, and at least one valid
   trusted signature is required at all times.

---

## 8. Error mapping summary

| Condition | Exit |
|---|---:|
| Malformed/canonical-JSON failure in manifest, release manifest, trust store, or signature envelope | 8 |
| Artifact digest mismatch or conflicting pinned digest/checksum/signature metadata | 8 |
| Missing/untrusted/revoked/expired signature, bad signature bytes, signed metadata mismatch | 8 |
| Checksum/signature file missing for a required policy | 8 for security verification failure when policy required and file absent; 4 when the release itself has no artifact/checksum entry for the requested platform/version |
| Payload mismatch, missing/extra files, unsafe names/archive members, size/count overflow | 8 |
| Platform/arch/libc/min-OS mismatch declared by manifest | 14 |
| Unknown/unavailable release manifest or selected version/assets | 4 |
| Download/TLS/timeout/offline cache miss failures | 10 |
| Invalid flags/env, `--no-signature` with conflicting or forbidden policy | 2 |
| Required checksum/signature policy omitted by bug in invocation | 2 for invalid option combination, never silently downgraded |

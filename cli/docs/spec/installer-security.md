# Installer Checksum & Signature Verification Specification

**Owner:** A01  
**Status:** published  
**Companion to:** [`installer-spec.md`](installer-spec.md), [`installer-artifacts.md`](installer-artifacts.md)

## 1. Integrity model

Two independent controls protect installation:

1. **SHA-256 checksum** detects corruption and truncated/mismatched downloads.
   It is mandatory on every install and update, including `--offline` cache
   installs and `--dry-run` (dry-run verifies before reporting what it would
   do when the artifact is already downloaded).
2. **Detached OpenPGP signature** authenticates the artifact against the QWAN
   release key. Signature verification is mandatory whenever a `.sig` file is
   published alongside the artifact and `gpg` (or `gpgv`) is available.

The installer MUST NOT execute or extract an artifact that fails either check.
A checksum file served by the same origin as the artifact protects against
accidental corruption, not a malicious mirror; the signature is the
authenticity boundary. Failure of either check is exit code 8 (`E_INTEGRITY`).

## 2. Download procedure

For a concrete artifact `A` (or via the release manifest for `latest`):

1. Fetch `manifest.json` and `manifest.json.sig`/`SHA256SUMS` first; select
   the concrete artifact name and expected SHA-256.
2. Download `A` to a private temporary file (`umask 077`).
3. Download `A.sha256` (short sidecar) and `A.sig` (detached signature), when
   published. Record HTTP status; a missing sidecar on a release that
   declares one in `manifest.json` is an integrity failure (exit 8), not a
   silent skip.
4. Run checksum verification (§3) then signature verification (§4).
5. Only after both pass, scan archive paths (§5) and extract.

All downloads use `curl -fsSL --proto '=https' --tlsv1.2` (or `wget --https-only`
fallback) with retry (`--retry 3 --retry-delay 2`), timeouts, and a maximum
size guard. Plain `http://` is rejected unless the user passes
`--allow-http` explicitly (intended only for `file://`/local mirrors in
tests; it prints a prominent warning and is recorded in `install.json` as
`"insecure_transport": true`).

Cache layout for `--offline` / repeat installs:
`${XDG_CACHE_HOME:-~/.cache}/qwan/downloads/<artifact>` with sidecar files and
a `.verified` marker containing the verified digest. A cached artifact is
re-verified on every use; the marker only avoids redundant network fetches
and is never trusted without recomputing SHA-256.

## 3. SHA-256 verification

1. Compute the digest with `sha256sum` (Linux), `shasum -a 256` (macOS), or
   `openssl dgst -sha256` fallback. If none is available, fail closed with
   exit 7 and an install hint; do not fall back to an unverified install.
2. Compare case-insensitively against:
   - the digest in `<artifact>.sha256` (first whitespace-delimited field);
   - the digest recorded in `manifest.json` and in `install.json` if updating
     an existing installation;
   - when `SHA256SUMS` is fetched, the matching line for the artifact.
3. All sources that are present MUST agree. Any mismatch, malformed hex
   (must be exactly 64 hex characters), missing file, or disagreement between
   manifest and sidecar fails with `E_CHECKSUM_MISMATCH`, exit 8, printing
   expected and actual digests (safe to show) and the temporary path removed.
4. Local artifacts passed via `--artifact <path>` are verified the same way:
   sidecar files are looked up next to the artifact, and an optional
   `--sha256 <hex>` must match when supplied. Users may pass `--sha256`
   together with a downloaded URL to pin the digest explicitly; if unpinned
   URL installs verify against the release manifest/sidecar.

Error envelope in JSON mode:

```json
{
  "schema_version": "1.0",
  "ok": false,
  "status": "error",
  "command": "install",
  "data": null,
  "error": {
    "code": "E_CHECKSUM_MISMATCH",
    "message": "SHA-256 mismatch for qwan-studio-2.0.0-linux-amd64.tar.gz",
    "exit_code": 8,
    "hint": "Re-download from the official release URL; the download may be corrupted",
    "expected": "<hex>",
    "actual": "<hex>"
  }
}
```

## 4. Signature verification

### 4.1 Key material

The release signing key is published at `https://qwan.dev/release-key.asc`
and in the repository at `cli/packaging/keys/qwan-release.asc` (fingerprint
recorded in the release manifest and this spec as
`QWAN_RELEASE_KEY_FINGERPRINT`). The key is a dedicated signing-only OpenPGP
key; the private key never exists in CI logs or installer assets.

At install time:

1. If `QWAN_RELEASE_KEY` points to a local armored key file, import/use it
   from a temporary `GNUPGHOME` (never mutate the user's keyring).
2. Otherwise use a temporary `GNUPGHOME` containing the key fetched from the
   configured release key URL, verified against the pinned fingerprint
   compiled into `install.sh`/`install.ps1` and also checked against the
   fingerprint in `manifest.json`.
3. If the key cannot be fetched (offline with cached artifact), use the key
   cached under `${XDG_CACHE_HOME:-~/.cache}/qwan/keys/` and verify its
   fingerprint. If no key is available, see §4.4.

### 4.2 Verification command

With `gpgv` (preferred, read-only):

```sh
gpgv --homedir "$TMP_GNUPGHOME" --keyring "$TMP_KEYRING" "<artifact>.sig" "<artifact>"
```

Otherwise with `gpg --batch --no-default-keyring --keyring "$TMP_KEYRING" --verify`.
Verification MUST check the signer fingerprint equals the pinned release
fingerprint; a valid signature from another key is a failure. `gpgv`/`gpg`
must be run with `--no-tty` and must never prompt for a passphrase.

Also verify `SHA256SUMS.sig` when `SHA256SUMS` is used to source digests.
`manifest.json` may itself be signed as `manifest.json.sig`; when present it
is verified before trusting its artifact digests.

### 4.3 Outcomes

| Situation | Result |
|---|---|
| Valid signature by pinned fingerprint | Record `signature: {present: true, verified: true, fingerprint}` in `install.json`; continue. |
| Signature present, verification fails (bad signature, wrong key, unknown key, malformed) | **Fail closed**, `E_SIGNATURE_INVALID`, exit 8. Never retry silently with a different key. |
| `gpg`/`gpgv` unavailable, `.sig` present | Fail closed unless user explicitly passes `--no-signature` (see §4.4). Report `E_SIGNATURE_UNVERIFIABLE`, exit 8, with hint to install GnuPG or use `--no-signature` knowingly. |
| Release manifest says `signing: null` (unsigned pre-release/dev build) | Allowed only when the artifact URL/channel is `dev`/local or `--allow-unsigned` is given; records `signature: {present: false, verified: false}` and prints a warning. Stable channels always publish signatures. |

### 4.4 Explicit bypass flags

- `--no-signature`: skips only signature verification; checksum is still
  mandatory. Prints a warning and records `"signature": {"verified": false,
  "bypassed": true}` in `install.json`. Intended for air-gapped caches where
  only checksums are available.
- `--insecure`: accepted only for development builds; implies `--no-signature`
  and allows `http://` URLs. It NEVER skips SHA-256. Must be documented as
  unsafe and is refused unless combined with `--channel dev` or a local
  `--artifact`.
- No flag skips SHA-256. `--skip-verify` is intentionally not provided.

## 5. Archive path and extraction safety

Before extraction:

1. List entries and reject any entry whose name starts with `/`, contains a
   `..` path component, contains a NUL/newline, is a hard link to an
   external path, or is a device/FIFO/socket.
2. Reject absolute symlink targets and symlink targets escaping the extraction
   root; relative symlinks inside the root are permitted.
3. Reject archives containing more entries or larger uncompressed size than
   the manifest declares (zip/tar bomb guard; default limits: 100,000 entries,
   2 GiB uncompressed).
4. Extract with `umask 022` into the staging directory, strip setuid/setgid
   bits, and validate every file against `manifest.json` `files[]` digests and
   modes before activation.
5. On any failure remove the staging directory and leave any existing
   installation untouched.

## 6. Update and rollback interaction

`--update` uses the same verification pipeline for the new artifact. It
records the previous version in `install.json` as `previous_version` and
keeps the previous immutable version directory for one rollback (`--rollback`
or automatic rollback if activation fails after the `current` swap fails
before shim replacement). Signature/checksum failure exits 8 before any
files under `<prefix>` are modified, so the existing version remains active.

## 7. Doctor checks

`qwan-studio --doctor` verifies the recorded install state without network
access by default:

- recomputes SHA-256 of `share/qwan/install.json`'s active `manifest.json`
  and key payload files against recorded digests, reporting mismatches as
  errors (exit 8 if run as a gate);
- reports whether `signature.verified` is true for the active version;
- checks that both shims recorded in `install.json.shims` (`qwan` and
  `qwan-studio`) exist, are executable, and contain the QWAN shim marker;
- `--doctor --online` (future-compatible extension point implemented only
  when lifecycle provides it) may check the release key status; offline
  behavior is the default and never contacts the network implicitly.

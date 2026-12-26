"""Checksum and signature verification for manifests and release assets.

The module ships a small pure-Python Ed25519 *verification* implementation
(RFC 8032) so update integrity checks work without third-party crypto
dependencies. Only verification is implemented; signing keys never live in the
client.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import json
import os
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Mapping, Optional, Tuple

from .errors import ChecksumError, ManifestError, SignatureError, VerificationError
from .models import Asset, UpdateManifest, VerificationReport
from .util import hash_file

# ---------------------------------------------------------------------------
# Pure-Python Ed25519 verification
# ---------------------------------------------------------------------------

_P = 2**255 - 19
_L = 2**252 + 27742317777372353535851937790883648493
_D = (-121665 * pow(121666, _P - 2, _P)) % _P
_I = pow(2, (_P - 1) // 4, _P)

# Extended twisted Edwards coordinates (X, Y, Z, T).
_Point = Tuple[int, int, int, int]

_BASE_X = 15112221349535400772501151409588531511454012693041857206046113283949847762202
_BASE_Y = 46316835694926478169428394003475163141307993866256225615783033603165251855960
_BASE: _Point = (_BASE_X % _P, _BASE_Y % _P, 1, (_BASE_X * _BASE_Y) % _P)
_IDENTITY: _Point = (0, 1, 1, 0)


def _point_add(p: _Point, q: _Point) -> _Point:
    x1, y1, z1, t1 = p
    x2, y2, z2, t2 = q
    a = ((y1 - x1) * (y2 - x2)) % _P
    b = ((y1 + x1) * (y2 + x2)) % _P
    c = (2 * _D * t1 * t2) % _P
    d = (2 * z1 * z2) % _P
    e = (b - a) % _P
    f = (d - c) % _P
    g = (d + c) % _P
    h = (b + a) % _P
    x3 = (e * f) % _P
    y3 = (g * h) % _P
    t3 = (e * h) % _P
    z3 = (f * g) % _P
    return (x3, y3, z3, t3)


def _point_mul(scalar: int, point: _Point) -> _Point:
    result = _IDENTITY
    addend = point
    n = scalar
    while n > 0:
        if n & 1:
            result = _point_add(result, addend)
        addend = _point_add(addend, addend)
        n >>= 1
    return result


def _point_equal(p: _Point, q: _Point) -> bool:
    x1, y1, z1, _ = p
    x2, y2, z2, _ = q
    return (x1 * z2 - x2 * z1) % _P == 0 and (y1 * z2 - y2 * z1) % _P == 0


def _decode_point(data: bytes) -> Optional[_Point]:
    if len(data) != 32:
        return None
    y = int.from_bytes(data, "little") & ((1 << 255) - 1)
    if y >= _P:
        return None
    sign = data[31] >> 7
    y2 = (y * y) % _P
    u = (y2 - 1) % _P
    v = (_D * y2 + 1) % _P
    try:
        v_inv = pow(v, _P - 2, _P)
    except ValueError:
        return None
    x2 = (u * v_inv) % _P
    x = pow(x2, (_P + 3) // 8, _P)
    if (x * x - x2) % _P != 0:
        x = (x * _I) % _P
    if (x * x - x2) % _P != 0:
        return None
    if x == 0 and sign:
        return None
    if (x & 1) != sign:
        x = _P - x
    return (x, y, 1, (x * y) % _P)


def _encode_point(point: _Point) -> bytes:
    x, y, z, _ = point
    z_inv = pow(z, _P - 2, _P)
    x = (x * z_inv) % _P
    y = (y * z_inv) % _P
    encoded = y | ((x & 1) << 255)
    return encoded.to_bytes(32, "little")


def ed25519_public_key_from_seed(seed: bytes) -> bytes:
    """Derive a public key from a 32-byte seed (useful for test/tooling)."""

    if len(seed) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")
    digest = hashlib.sha512(seed).digest()
    scalar = int.from_bytes(digest[:32], "little")
    scalar &= (1 << 254) - 8
    scalar |= 1 << 254
    return _encode_point(_point_mul(scalar, _BASE))


def ed25519_verify(public_key: bytes, message: bytes, signature: bytes) -> bool:
    """Verify an Ed25519 signature over *message* using *public_key*."""

    if len(public_key) != 32 or len(signature) != 64:
        return False
    r_bytes = signature[:32]
    s = int.from_bytes(signature[32:], "little")
    if s >= _L:
        return False
    a_point = _decode_point(public_key)
    r_point = _decode_point(r_bytes)
    if a_point is None or r_point is None:
        return False
    h = int.from_bytes(
        hashlib.sha512(r_bytes + public_key + message).digest(), "little"
    ) % _L
    lhs = _point_mul(s, _BASE)
    rhs = _point_add(r_point, _point_mul(h, a_point))
    return _point_equal(lhs, rhs)


# ---------------------------------------------------------------------------
# Encoding helpers and trust store
# ---------------------------------------------------------------------------


def _strip_algorithm_prefix(value: str) -> Tuple[str, str]:
    text = value.strip()
    if ":" in text and text.split(":", 1)[0].lower() in {
        "ed25519",
        "b64",
        "base64",
        "hex",
    }:
        prefix, rest = text.split(":", 1)
        return prefix.lower(), rest.strip()
    return "", text


def decode_public_key(value: str) -> bytes:
    """Decode a 32-byte Ed25519 public key from hex or base64 text."""

    if not value or not isinstance(value, str):
        raise SignatureError("public key must be a non-empty string")
    prefix, text = _strip_algorithm_prefix(value)
    raw: Optional[bytes] = None
    try:
        if prefix == "hex" or (
            len(text) == 64 and all(ch in "0123456789abcdefABCDEF" for ch in text)
        ):
            raw = bytes.fromhex(text)
        else:
            padded = text + "=" * (-len(text) % 4)
            raw = base64.b64decode(padded, altchars=b"-_" if "-" in text or "_" in text else None, validate=True)
    except (ValueError, binascii.Error):
        raw = None
    if raw is None or len(raw) != 32:
        raise SignatureError("invalid Ed25519 public key encoding")
    return raw


def decode_signature(value: str) -> bytes:
    """Decode a 64-byte Ed25519 signature from hex or base64 text."""

    if not value or not isinstance(value, str):
        raise SignatureError("signature must be a non-empty string")
    prefix, text = _strip_algorithm_prefix(value)
    raw: Optional[bytes] = None
    try:
        if prefix == "hex" or (
            len(text) == 128 and all(ch in "0123456789abcdefABCDEF" for ch in text)
        ):
            raw = bytes.fromhex(text)
        else:
            padded = text + "=" * (-len(text) % 4)
            raw = base64.b64decode(
                padded,
                altchars=b"-_" if "-" in text or "_" in text else None,
                validate=True,
            )
    except (ValueError, binascii.Error):
        raw = None
    if raw is None or len(raw) != 64:
        raise SignatureError("invalid Ed25519 signature encoding")
    return raw


class TrustStore:
    """Mapping of trusted key ids to Ed25519 public keys."""

    def __init__(self, keys: Optional[Mapping[str, bytes]] = None) -> None:
        self._keys: Dict[str, bytes] = dict(keys or {})

    def __len__(self) -> int:
        return len(self._keys)

    def __bool__(self) -> bool:
        return bool(self._keys)

    def __contains__(self, key_id: object) -> bool:
        return key_id in self._keys

    @property
    def key_ids(self) -> List[str]:
        return sorted(self._keys)

    def add(self, key_id: str, public_key: bytes) -> None:
        if len(public_key) != 32:
            raise SignatureError(f"key {key_id!r} is not a 32-byte Ed25519 key")
        self._keys[str(key_id)] = bytes(public_key)

    def get(self, key_id: str) -> Optional[bytes]:
        return self._keys.get(key_id)

    def items(self) -> Iterable[Tuple[str, bytes]]:
        return self._keys.items()

    @classmethod
    def from_dict(cls, data: Any) -> "TrustStore":
        store = cls()
        if isinstance(data, Mapping):
            raw_keys = data.get("keys", data)
            if isinstance(raw_keys, Mapping):
                for key_id, value in raw_keys.items():
                    if isinstance(value, Mapping):
                        key_id = str(value.get("key_id", key_id))
                        value = value.get("public_key") or value.get("key") or value.get("value")
                    store.add(str(key_id), decode_public_key(str(value)))
                return store
            if isinstance(raw_keys, (list, tuple)):
                for entry in raw_keys:
                    if not isinstance(entry, Mapping):
                        raise SignatureError("trusted key entry must be an object")
                    key_id = entry.get("key_id") or entry.get("id") or entry.get("name")
                    public = (
                        entry.get("public_key")
                        or entry.get("key")
                        or entry.get("value")
                    )
                    if not key_id or not public:
                        raise SignatureError(
                            "trusted key entry requires key_id and public_key"
                        )
                    algorithm = str(entry.get("algorithm", "ed25519")).lower()
                    if algorithm not in {"ed25519", "ed25519-verify"}:
                        raise SignatureError(
                            f"unsupported trusted key algorithm {algorithm!r}"
                        )
                    store.add(str(key_id), decode_public_key(str(public)))
                return store
        if isinstance(data, (list, tuple)):
            return cls.from_dict({"keys": data})
        raise SignatureError("invalid trusted key document")

    @classmethod
    def from_file(cls, path: "str | Path") -> "TrustStore":
        file_path = Path(path).expanduser()
        try:
            data = json.loads(file_path.read_text(encoding="utf-8"))
        except FileNotFoundError:
            return cls()
        except (OSError, ValueError) as exc:
            raise SignatureError(
                f"cannot read trusted key file {file_path}: {exc}"
            ) from exc
        return cls.from_dict(data)

    @classmethod
    def from_env(cls, variable: str = "QWAN_UPDATE_TRUSTED_KEYS") -> "TrustStore":
        raw = os.environ.get(variable, "").strip()
        if not raw:
            return cls()
        if raw.startswith("{") or raw.startswith("["):
            try:
                return cls.from_dict(json.loads(raw))
            except ValueError as exc:
                raise SignatureError(f"{variable} is not valid JSON") from exc
        return cls.from_file(raw)

    @classmethod
    def load_default(
        cls,
        install_root: "str | Path | None" = None,
        *,
        config_dir: "str | Path | None" = None,
        explicit_file: "str | Path | None" = None,
    ) -> "TrustStore":
        if explicit_file:
            store = cls.from_env()
            file_store = cls.from_file(explicit_file)
            merged = cls({**dict(store.items()), **dict(file_store.items())})
            return merged
        env_store = cls.from_env()
        candidates: List[Path] = []
        if install_root is not None:
            candidates.append(Path(install_root).expanduser() / "trusted-keys.json")
        if config_dir is not None:
            candidates.append(Path(config_dir).expanduser() / "trusted-keys.json")
        else:
            xdg = os.environ.get("XDG_CONFIG_HOME")
            base = Path(xdg).expanduser() if xdg else Path.home() / ".config"
            candidates.append(base / "qwan" / "trusted-keys.json")
        keys: Dict[str, bytes] = dict(env_store.items())
        for candidate in candidates:
            try:
                file_store = cls.from_file(candidate)
            except SignatureError:
                raise
            for key_id, key in file_store.items():
                keys.setdefault(key_id, key)
        return cls(keys)


# ---------------------------------------------------------------------------
# Verification policy and routines
# ---------------------------------------------------------------------------


@dataclass
class VerificationPolicy:
    """Policy controlling how strict update verification must be."""

    require_checksum: bool = True
    require_signature: bool = False
    require_asset_signature: bool = False
    trusted_keys: TrustStore = field(default_factory=TrustStore)
    max_artifact_bytes: Optional[int] = None

    @property
    def has_trusted_keys(self) -> bool:
        return bool(self.trusted_keys)


@dataclass
class SignatureCheck:
    verified: bool
    key_ids: List[str]
    required: int
    present: bool


def verify_manifest_signatures(
    manifest: UpdateManifest,
    policy: VerificationPolicy,
) -> SignatureCheck:
    """Verify manifest-level detached signatures.

    Rules:
    - Unsigned manifests pass unless ``require_signature`` is set.
    - Signed manifests must verify with at least ``required_signatures``
      distinct trusted keys.
    - A signature attributed to a trusted key that fails verification is a
      hard failure even if another signature is valid (tamper indicator).
    - Signed manifests with no trusted keys available cannot be verified and
      are rejected.
    """

    signatures = manifest.signatures
    if not signatures:
        if policy.require_signature:
            raise SignatureError(
                "release manifest is unsigned but a signature is required"
            )
        return SignatureCheck(verified=False, key_ids=[], required=0, present=False)
    required = max(1, manifest.required_signatures)
    if policy.require_signature:
        required = max(required, 1)
    if not policy.trusted_keys:
        raise SignatureError(
            "release manifest is signed but no trusted keys are configured"
        )
    payload = manifest.signing_payload()
    valid_keys: List[str] = []
    unknown: List[str] = []
    for sig in signatures:
        algorithm = sig.algorithm.lower()
        if algorithm not in {"ed25519", "ed25519-verify"}:
            raise SignatureError(
                f"unsupported manifest signature algorithm {sig.algorithm!r}"
            )
        key = policy.trusted_keys.get(sig.key_id)
        if key is None:
            unknown.append(sig.key_id)
            continue
        try:
            raw_sig = decode_signature(sig.signature)
        except SignatureError:
            raise
        if not ed25519_verify(key, payload, raw_sig):
            raise SignatureError(
                f"manifest signature verification failed for key {sig.key_id!r}"
            )
        if sig.key_id not in valid_keys:
            valid_keys.append(sig.key_id)
    if len(valid_keys) < required:
        detail = ""
        if unknown:
            detail = f"; unknown key ids: {', '.join(unknown)}"
        raise SignatureError(
            f"manifest requires {required} trusted signature(s), "
            f"found {len(valid_keys)}{detail}"
        )
    return SignatureCheck(
        verified=True,
        key_ids=valid_keys,
        required=required,
        present=True,
    )


def verify_asset_checksums(
    path: "str | Path",
    asset: Asset,
    policy: VerificationPolicy,
) -> Dict[str, str]:
    """Stream-hash *path* and compare against all declared asset digests."""

    file_path = Path(path)
    if not file_path.is_file():
        raise ChecksumError(f"downloaded artifact not found: {file_path}")
    if asset.size is not None:
        actual_size = file_path.stat().st_size
        if actual_size != asset.size:
            raise ChecksumError(
                f"artifact size mismatch for {asset.name}: "
                f"expected {asset.size}, got {actual_size}"
            )
    if policy.max_artifact_bytes is not None:
        actual_size = file_path.stat().st_size
        if actual_size > policy.max_artifact_bytes:
            raise ChecksumError(
                f"artifact {asset.name} exceeds maximum allowed size "
                f"({actual_size} > {policy.max_artifact_bytes})"
            )
    declared: List[Tuple[str, str]] = []
    if asset.sha256:
        declared.append(("sha256", asset.sha256.lower()))
    if asset.sha512:
        declared.append(("sha512", asset.sha512.lower()))
    if not declared:
        if policy.require_checksum:
            raise ChecksumError(
                f"artifact {asset.name} has no checksum in the manifest"
            )
        return {}
    verified: Dict[str, str] = {}
    for algorithm, expected in declared:
        if len(expected) not in {64, 128} or any(
            ch not in "0123456789abcdef" for ch in expected
        ):
            raise ChecksumError(
                f"artifact {asset.name} has malformed {algorithm} digest"
            )
        actual = hash_file(file_path, algorithm)
        if actual.lower() != expected:
            raise ChecksumError(
                f"{algorithm} checksum mismatch for {asset.name}",
                detail=f"expected {expected}, got {actual}",
            )
        verified[algorithm] = actual
    return verified


def verify_asset_signature(
    path: "str | Path",
    asset: Asset,
    policy: VerificationPolicy,
) -> List[str]:
    """Verify an optional asset-level detached signature over raw file bytes."""

    signature = asset.signature
    if signature is None:
        if policy.require_asset_signature:
            raise SignatureError(
                f"artifact {asset.name} is unsigned but an asset signature is required"
            )
        return []
    if not policy.trusted_keys:
        raise SignatureError(
            f"artifact {asset.name} is signed but no trusted keys are configured"
        )
    algorithm = signature.algorithm.lower()
    if algorithm not in {"ed25519", "ed25519-verify"}:
        raise SignatureError(
            f"unsupported asset signature algorithm {signature.algorithm!r}"
        )
    try:
        raw_sig = decode_signature(signature.signature)
    except SignatureError:
        raise
    message = Path(path).read_bytes()
    if signature.key_id:
        key = policy.trusted_keys.get(signature.key_id)
        if key is None:
            raise SignatureError(
                f"asset signature references unknown key {signature.key_id!r}"
            )
        if not ed25519_verify(key, message, raw_sig):
            raise SignatureError(
                f"asset signature verification failed for {asset.name} "
                f"(key {signature.key_id!r})"
            )
        return [signature.key_id]
    valid: List[str] = []
    for key_id, key in policy.trusted_keys.items():
        if ed25519_verify(key, message, raw_sig):
            valid.append(key_id)
    if not valid:
        raise SignatureError(
            f"asset signature for {asset.name} did not verify with any trusted key"
        )
    return sorted(valid)


def verify_artifact(
    path: "str | Path",
    asset: Asset,
    policy: VerificationPolicy,
) -> VerificationReport:
    report = VerificationReport()
    report.checksums = verify_asset_checksums(path, asset, policy)
    key_ids = verify_asset_signature(path, asset, policy)
    if key_ids:
        report.signature_verified = True
        report.signature_key_ids = key_ids
    return report


def verify_release_manifest(
    manifest: UpdateManifest,
    policy: VerificationPolicy,
) -> VerificationReport:
    check = verify_manifest_signatures(manifest, policy)
    report = VerificationReport()
    report.manifest_signature_verified = check.verified
    report.manifest_key_ids = list(check.key_ids)
    return report

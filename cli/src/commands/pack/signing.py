"""Detached signature interface for QWPACK bundles.

Signatures are stored in a separate sidecar file (default ``<bundle>.sig``)
so the container bytes stay canonical and unsigned bundles remain valid. The
signed payload is canonical JSON over the domain separator, bundle SHA-256,
bundle size, and provider key id::

    {"bundle_sha256": "<hex>", "bundle_size": N,
     "domain": "qwan-bundle-signature-v1", "key_id": "..."}

Third-party signers plug in by implementing :class:`SignatureProvider` and
either passing an instance to :func:`sign_bundle_file` /
:func:`verify_bundle_file` or registering a factory with
:func:`register_provider`.
"""

from __future__ import annotations

import base64
import binascii
import hashlib
import hmac
import json
import os
import tempfile
from dataclasses import dataclass
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Callable, Mapping, Protocol, runtime_checkable

from .compression import iter_file_chunks, sha256_hex
from .errors import SignatureError, UsageError
from .manifest import canonical_json_bytes

SIGNATURE_SCHEMA = "qwan.bundle.signature"
SIGNATURE_SCHEMA_VERSION = 1
SIGNATURE_DOMAIN = "qwan-bundle-signature-v1"

SIGNATURE_ALGORITHM_HMAC_SHA256 = "hmac-sha256"


@runtime_checkable
class SignatureProvider(Protocol):
    """Interface implemented by detached-signature backends.

    ``key_id`` may be an empty string for anonymous providers. ``sign`` and
    ``verify`` operate on the canonical signing payload returned by
    :func:`signing_payload`.
    """

    algorithm: str
    key_id: str

    def sign(self, payload: bytes) -> bytes:
        ...

    def verify(self, payload: bytes, signature: bytes) -> bool:
        ...


class HmacSignatureProvider:
    """Built-in symmetric signer using HMAC-SHA256 (stdlib only)."""

    algorithm = SIGNATURE_ALGORITHM_HMAC_SHA256

    def __init__(self, key: bytes, *, key_id: str = "default") -> None:
        if not isinstance(key, (bytes, bytearray)) or not key:
            raise SignatureError("HMAC signing key must be non-empty bytes")
        self._key = bytes(key)
        self.key_id = key_id or "default"

    def sign(self, payload: bytes) -> bytes:
        return hmac.new(self._key, payload, hashlib.sha256).digest()

    def verify(self, payload: bytes, signature: bytes) -> bool:
        expected = hmac.new(self._key, payload, hashlib.sha256).digest()
        return hmac.compare_digest(expected, signature)


class CallableSignatureProvider:
    """Adapter that turns plain callables into a signing hook."""

    def __init__(
        self,
        *,
        algorithm: str,
        key_id: str,
        sign_fn: Callable[[bytes], bytes],
        verify_fn: Callable[[bytes, bytes], bool],
    ) -> None:
        if not algorithm:
            raise SignatureError("Signature algorithm must be non-empty")
        self.algorithm = algorithm
        self.key_id = key_id
        self._sign_fn = sign_fn
        self._verify_fn = verify_fn

    def sign(self, payload: bytes) -> bytes:
        result = self._sign_fn(payload)
        if not isinstance(result, (bytes, bytearray)):
            raise SignatureError("Signature hook sign() must return bytes")
        return bytes(result)

    def verify(self, payload: bytes, signature: bytes) -> bool:
        return bool(self._verify_fn(payload, signature))


_PROVIDER_FACTORIES: dict[str, Callable[..., SignatureProvider]] = {}


def register_provider(name: str, factory: Callable[..., SignatureProvider]) -> None:
    """Register a named signature backend factory for integrations."""
    if not name or not callable(factory):
        raise UsageError("Provider name and factory callable are required")
    _PROVIDER_FACTORIES[name] = factory


def available_providers() -> list[str]:
    return sorted(_PROVIDER_FACTORIES)


def create_provider(name: str, **kwargs: Any) -> SignatureProvider:
    factory = _PROVIDER_FACTORIES.get(name)
    if factory is None:
        raise UsageError(
            f"Unknown signature provider: {name!r}",
            details={"available": available_providers()},
        )
    return factory(**kwargs)


def _hmac_provider_factory(**kwargs: Any) -> SignatureProvider:
    return make_hmac_provider(**kwargs)


register_provider("hmac-sha256", _hmac_provider_factory)
register_provider("hmac", _hmac_provider_factory)


def read_hmac_key(
    *,
    key_file: str | os.PathLike[str] | None = None,
    key_env: str | None = None,
    key_hex: str | None = None,
) -> bytes:
    """Load HMAC key material from exactly one source."""
    supplied = [source for source in (key_file, key_env, key_hex) if source]
    if len(supplied) != 1:
        raise UsageError(
            "Specify exactly one signing key source (--key-file, --key-env, or --key-hex)"
        )
    if key_file is not None:
        path = Path(key_file)
        try:
            raw = path.read_bytes()
        except OSError as exc:
            raise SignatureError(
                f"Cannot read signing key file: {exc}",
                details={"path": str(path)},
            ) from exc
        # Allow a single trailing newline from text editors / echo.
        if raw.endswith(b"\r\n"):
            raw = raw[:-2]
        elif raw.endswith(b"\n"):
            raw = raw[:-1]
        if not raw:
            raise SignatureError(
                "Signing key file is empty", details={"path": str(path)}
            )
        return raw
    if key_env is not None:
        value = os.environ.get(key_env)
        if not value:
            raise SignatureError(
                f"Signing key environment variable is unset or empty: {key_env}",
                details={"env": key_env},
            )
        return value.encode("utf-8")
    assert key_hex is not None
    try:
        raw = bytes.fromhex(key_hex)
    except ValueError as exc:
        raise SignatureError("--key-hex is not valid hexadecimal") from exc
    if not raw:
        raise SignatureError("Signing key must not be empty")
    return raw


def make_hmac_provider(
    *,
    key_file: str | os.PathLike[str] | None = None,
    key_env: str | None = None,
    key_hex: str | None = None,
    key_id: str = "default",
) -> HmacSignatureProvider:
    return HmacSignatureProvider(
        read_hmac_key(key_file=key_file, key_env=key_env, key_hex=key_hex),
        key_id=key_id,
    )


@dataclass(frozen=True)
class DetachedSignature:
    algorithm: str
    key_id: str
    bundle_sha256: str
    bundle_size: int
    signature: str
    created_at: str
    schema: str = SIGNATURE_SCHEMA
    schema_version: int = SIGNATURE_SCHEMA_VERSION

    def to_dict(self) -> dict[str, Any]:
        return {
            "schema": self.schema,
            "schema_version": self.schema_version,
            "algorithm": self.algorithm,
            "key_id": self.key_id,
            "bundle_sha256": self.bundle_sha256,
            "bundle_size": self.bundle_size,
            "created_at": self.created_at,
            "signature": self.signature,
        }

    @classmethod
    def from_dict(cls, raw: Any) -> "DetachedSignature":
        if not isinstance(raw, dict):
            raise SignatureError("Signature document must be a JSON object")
        if raw.get("schema") != SIGNATURE_SCHEMA:
            raise SignatureError(
                "Signature schema identifier is missing or unsupported",
                details={"schema": raw.get("schema")},
            )
        if raw.get("schema_version") != SIGNATURE_SCHEMA_VERSION:
            raise SignatureError(
                "Signature schema version is unsupported",
                details={"schema_version": raw.get("schema_version")},
            )
        required = (
            "algorithm",
            "key_id",
            "bundle_sha256",
            "bundle_size",
            "signature",
            "created_at",
        )
        for field in required:
            if field not in raw:
                raise SignatureError(
                    f"Signature document is missing {field!r}",
                    details={"field": field},
                )
        if not isinstance(raw["bundle_size"], int) or raw["bundle_size"] < 0:
            raise SignatureError("Signature bundle_size must be a non-negative integer")
        if not isinstance(raw["algorithm"], str) or not raw["algorithm"]:
            raise SignatureError("Signature algorithm must be a non-empty string")
        if not isinstance(raw["key_id"], str):
            raise SignatureError("Signature key_id must be a string")
        if not isinstance(raw["bundle_sha256"], str) or len(raw["bundle_sha256"]) != 64:
            raise SignatureError("Signature bundle_sha256 must be 64 hex characters")
        if not isinstance(raw["signature"], str) or not raw["signature"]:
            raise SignatureError("Signature value must be a base64 string")
        if not isinstance(raw["created_at"], str):
            raise SignatureError("Signature created_at must be a string")
        return cls(
            algorithm=raw["algorithm"],
            key_id=raw["key_id"],
            bundle_sha256=raw["bundle_sha256"].lower(),
            bundle_size=raw["bundle_size"],
            signature=raw["signature"],
            created_at=raw["created_at"],
        )


@dataclass(frozen=True)
class SignatureInfo:
    signature: DetachedSignature
    signature_path: str
    bundle_path: str
    verified: bool


@dataclass(frozen=True)
class SignatureVerification:
    """JSON-serializable signature verification result."""

    ok: bool
    algorithm: str
    key_id: str
    bundle_sha256: str
    bundle_size: int
    signature_path: str
    created_at: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "verified": self.ok,
            "algorithm": self.algorithm,
            "key_id": self.key_id,
            "bundle_sha256": self.bundle_sha256,
            "bundle_size": self.bundle_size,
            "signature_path": self.signature_path,
            "created_at": self.created_at,
        }


def signing_payload(
    bundle_sha256: str, bundle_size: int, key_id: str, *, algorithm: str = ""
) -> bytes:
    """Build the canonical bytes covered by a detached signature."""
    document: dict[str, Any] = {
        "domain": SIGNATURE_DOMAIN,
        "bundle_sha256": bundle_sha256.lower(),
        "bundle_size": int(bundle_size),
        "key_id": key_id,
    }
    if algorithm:
        document["algorithm"] = algorithm
    return canonical_json_bytes(document)


def default_signature_path(bundle_path: str | os.PathLike[str]) -> Path:
    return Path(str(bundle_path) + ".sig")


def _bundle_digest_and_size(path: Path) -> tuple[str, int]:
    try:
        size = path.stat().st_size
        digest = hashlib.sha256()
        with path.open("rb") as handle:
            for chunk in iter_file_chunks(handle):
                digest.update(chunk)
    except OSError as exc:
        raise SignatureError(
            f"Cannot read bundle for signing: {exc}", details={"path": str(path)}
        ) from exc
    return digest.hexdigest(), size


def _atomic_write_json(path: Path, data: bytes) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(
        dir=str(path.parent), prefix=f".{path.name}.", suffix=".tmp"
    )
    tmp_path = Path(tmp_name)
    try:
        with os.fdopen(fd, "wb") as handle:
            handle.write(data)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(tmp_path, path)
    except BaseException:
        try:
            tmp_path.unlink()
        except OSError:
            pass
        raise


def sign_bundle_file(
    bundle_path: str | os.PathLike[str],
    provider: SignatureProvider,
    signature_path: str | os.PathLike[str] | None = None,
    *,
    overwrite: bool = False,
) -> SignatureInfo:
    """Create a detached signature sidecar for ``bundle_path`` atomically."""
    bundle = Path(bundle_path)
    if not bundle.is_file():
        raise SignatureError(
            "Bundle to sign does not exist", details={"path": str(bundle)}
        )
    if not isinstance(provider.algorithm, str) or not provider.algorithm:
        raise SignatureError("Signature provider algorithm must be non-empty")
    if not hasattr(provider, "key_id") or not isinstance(provider.key_id, str):
        raise SignatureError("Signature provider must expose a string key_id")
    target = Path(signature_path) if signature_path else default_signature_path(bundle)
    if target.exists() and not overwrite:
        raise UsageError(
            "Signature output already exists (use --force to overwrite)",
            details={"path": str(target)},
        )
    digest, size = _bundle_digest_and_size(bundle)
    payload = signing_payload(digest, size, provider.key_id, algorithm=provider.algorithm)
    raw_signature = provider.sign(payload)
    if not isinstance(raw_signature, (bytes, bytearray)) or not raw_signature:
        raise SignatureError("Signature provider returned empty or non-bytes signature")
    document = DetachedSignature(
        algorithm=provider.algorithm,
        key_id=provider.key_id,
        bundle_sha256=digest,
        bundle_size=size,
        signature=base64.b64encode(bytes(raw_signature)).decode("ascii"),
        created_at=datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ"),
    )
    _atomic_write_json(target, canonical_json_bytes(document.to_dict()))
    return SignatureInfo(
        signature=document,
        signature_path=str(target),
        bundle_path=str(bundle),
        verified=True,
    )


def load_signature(signature_path: str | os.PathLike[str]) -> DetachedSignature:
    path = Path(signature_path)
    try:
        raw = path.read_bytes()
    except OSError as exc:
        raise SignatureError(
            f"Cannot read detached signature: {exc}", details={"path": str(path)}
        ) from exc
    try:
        parsed = json.loads(raw.decode("utf-8"))
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise SignatureError(
            f"Detached signature is not valid UTF-8 JSON: {exc}",
            details={"path": str(path)},
        ) from exc
    return DetachedSignature.from_dict(parsed)


def verify_bundle_file(
    bundle_path: str | os.PathLike[str],
    signature_path: str | os.PathLike[str] | None,
    provider: SignatureProvider,
    *,
    require_key_id: bool = True,
) -> SignatureVerification:
    """Verify a detached signature sidecar against a bundle file.

    Raises :class:`SignatureError` on any mismatch; returns
    :class:`SignatureVerification` on success.
    """
    bundle = Path(bundle_path)
    if not bundle.is_file():
        raise SignatureError(
            "Bundle to verify does not exist", details={"path": str(bundle)}
        )
    target = Path(signature_path) if signature_path else default_signature_path(bundle)
    document = load_signature(target)
    if document.algorithm != provider.algorithm:
        raise SignatureError(
            "Signature algorithm does not match provider",
            details={
                "signature": document.algorithm,
                "provider": provider.algorithm,
            },
        )
    if require_key_id and document.key_id != provider.key_id:
        raise SignatureError(
            "Signature key id does not match provider",
            details={
                "signature_key_id": document.key_id,
                "provider_key_id": provider.key_id,
            },
        )
    digest, size = _bundle_digest_and_size(bundle)
    if document.bundle_sha256 != digest:
        raise SignatureError(
            "Signed bundle SHA-256 does not match current bundle",
            details={
                "signed": document.bundle_sha256,
                "actual": digest,
            },
        )
    if document.bundle_size != size:
        raise SignatureError(
            "Signed bundle size does not match current bundle",
            details={"signed": document.bundle_size, "actual": size},
        )
    try:
        raw_signature = base64.b64decode(document.signature, validate=True)
    except (ValueError, binascii.Error) as exc:
        raise SignatureError("Signature value is not valid base64") from exc
    payload = signing_payload(
        document.bundle_sha256,
        document.bundle_size,
        document.key_id,
        algorithm=document.algorithm,
    )
    try:
        valid = bool(provider.verify(payload, raw_signature))
    except Exception as exc:  # signing hooks are untrusted extension points
        raise SignatureError(
            f"Signature provider raised during verification: {exc}"
        ) from exc
    if not valid:
        raise SignatureError(
            "Detached signature verification failed",
            details={
                "path": str(bundle),
                "signature_path": str(target),
                "algorithm": document.algorithm,
                "key_id": document.key_id,
            },
        )
    return SignatureVerification(
        ok=True,
        algorithm=document.algorithm,
        key_id=document.key_id,
        bundle_sha256=digest,
        bundle_size=size,
        signature_path=str(target),
        created_at=document.created_at,
    )


def verify_signature_or_raise(
    bundle_path: str | os.PathLike[str],
    signature_path: str | os.PathLike[str] | None,
    provider: SignatureProvider,
    *,
    require_key_id: bool = True,
) -> SignatureVerification:
    return verify_bundle_file(
        bundle_path, signature_path, provider, require_key_id=require_key_id
    )


def signature_document_to_dict(document: DetachedSignature) -> dict[str, Any]:
    return document.to_dict()


def provider_from_mapping(mapping: Mapping[str, Any]) -> SignatureProvider:
    """Small hook helper: build a provider from a config mapping.

    ``{"type": "hmac-sha256", "key_file": "...", "key_id": "..."}`` is
    supported out of the box; registered factories are looked up by ``type``.
    """
    if not isinstance(mapping, Mapping):
        raise UsageError("Provider configuration must be a mapping")
    kind = str(mapping.get("type", "hmac-sha256"))
    kwargs = {k: v for k, v in mapping.items() if k != "type"}
    return create_provider(kind, **kwargs)


__all__ = [
    "CallableSignatureProvider",
    "DetachedSignature",
    "HmacSignatureProvider",
    "SIGNATURE_ALGORITHM_HMAC_SHA256",
    "SignatureInfo",
    "SignatureProvider",
    "SignatureVerification",
    "available_providers",
    "create_provider",
    "default_signature_path",
    "load_signature",
    "make_hmac_provider",
    "provider_from_mapping",
    "read_hmac_key",
    "register_provider",
    "sign_bundle_file",
    "signing_payload",
    "verify_bundle_file",
    "verify_signature_or_raise",
]

# Unused import guard for type checkers; sha256_hex is re-exported for hooks.
_ = sha256_hex

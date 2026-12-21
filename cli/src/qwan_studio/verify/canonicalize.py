"""JCS canonicalization, ``proof_id``, and Ed25519 signature verification.

This module is engine-free: it imports only the standard library. It is used by
:mod:`qwan_studio.verify.verifier` and ships inside the standalone ``qwan-verify``
wheel, which depends on Pydantic/stdlib only.

Canonicalization (JSON Canonicalization Scheme subset, RFC 8785-aligned):

* dictionaries: keys sorted by UTF-8 bytes, compact separators (no whitespace)
* arrays: order preserved
* strings: UTF-8, double-quote/backslash/control characters escaped
* integers: serialized as-is; booleans as ``true``/``false``; ``null``
* floats: shortest round-trip decimal, never exponential notation

``proof_id`` = ``"prf_"`` + first 12 hex of ``sha256(canonical_body)`` where the
canonical body is the certificate with the ``proof_id`` and ``signature``
fields removed. A signature, when present, is an Ed25519 signature over the
canonical payload *minus* ``signature`` (``proof_id`` is included).
"""

from __future__ import annotations

import hashlib
import math
from typing import Any

__all__ = [
    "P",
    "D",
    "ORDER_L",
    "B",
    "canonicalize",
    "canonicalize_bytes",
    "compute_proof_id",
    "expected_proof_id",
    "ed25519_verify",
    "ed25519_sign",
    "ed25519_public",
    "canonical_ed25519_message",
]

# ---------------------------------------------------------------------------
# Ed25519 curve parameters (RFC 8032). All arithmetic mod p = 2**255 - 19.
# ---------------------------------------------------------------------------

P: int = 2 ** 255 - 19
# d = -121665 / 121666 (mod p) for the curve -x^2 + y^2 = 1 + d x^2 y^2
D: int = (-121665 * pow(121666, -1, P)) % P
# i such that i^2 = -1 (p == 5 mod 8, 2 is a non-residue): i = 2**((p-1)/4)
I: int = pow(2, (P - 1) // 4, P)
ORDER_L: int = 2 ** 252 + 27742317777372353535851937790883648493
_IDENTITY: tuple[int, int] = (0, 1)

# Standard Ed25519 base point B (y = 4/5 mod p, sign bit of x clear). The
# encoding below is the canonical little-endian point encoding; it is decoded
# at import time and self-checked against 5*y == 4 (mod p).
_BASE_ENCODING: bytes = bytes.fromhex("58" + "66" * 31)


def _inv(a: int) -> int:
    return pow(a % P, P - 2, P)


def _xrecover(y: int) -> int:
    # x^2 = (y^2 - 1) / (d y^2 + 1)   (curve: -x^2 + y^2 = 1 + d x^2 y^2)
    u = (y * y - 1) % P
    v = (D * y * y + 1) % P
    return _sqrt(u * _inv(v) % P)


def _sqrt(a: int) -> int:
    if a == 0:
        return 0
    cand = pow(a, (P + 3) // 8, P)
    if (cand * cand - a) % P != 0:
        cand = (cand * I) % P
    return cand


def _add(p1: tuple[int, int], p2: tuple[int, int]) -> tuple[int, int]:
    """Unified twisted-Edwards addition (a = -1). Works for doubling too."""
    x1, y1 = p1
    x2, y2 = p2
    x1x2y1y2 = (x1 * x2 % P) * (y1 * y2 % P) % P
    den1 = (1 + D * x1x2y1y2) % P
    den2 = (1 - D * x1x2y1y2) % P
    x3 = ((x1 * y2 + x2 * y1) % P) * _inv(den1) % P
    y3 = ((y1 * y2 + x1 * x2) % P) * _inv(den2) % P
    return (x3, y3)


def _scalar_mult(k: int, point: tuple[int, int]) -> tuple[int, int]:
    k %= ORDER_L
    result = _IDENTITY
    addend = point
    while k:
        if k & 1:
            result = _add(result, addend)
        addend = _add(addend, addend)
        k >>= 1
    return result


def _decode_point(enc: bytes) -> tuple[int, int]:
    if len(enc) != 32:
        raise ValueError("Ed25519 point encoding must be 32 bytes")
    y = int.from_bytes(enc, "little") & ((1 << 255) - 1)
    x = _xrecover(y)
    sign_bit = (enc[31] >> 7) & 1
    # Choose the root whose least-significant bit matches the sign bit:
    # x mod 2 == sign_bit (Ed25519 sign convention).
    if (x & 1) != sign_bit:
        x = (-x) % P
    # Validate that the point actually lies on the curve.
    if (-x * x + y * y - 1 - D * x * x % P * y * y % P) % P != 0:
        raise ValueError("Ed25519 point not on curve")
    return (x, y)


def _encode_point(point: tuple[int, int]) -> bytes:
    x, y = point
    enc = bytearray(y.to_bytes(32, "little"))
    if x & 1:
        enc[31] |= 0x80
    return bytes(enc)


def _base_point() -> tuple[int, int]:
    B = _decode_point(_BASE_ENCODING)
    # Self-check: the base point must satisfy 5 * y == 4 (mod p), i.e. y = 4/5.
    if (5 * B[1]) % P != 4 % P:
        raise ValueError("base point constant is not y = 4/5")
    return B


B: tuple[int, int] = _base_point()


# ---------------------------------------------------------------------------
# JCS canonicalization
# ---------------------------------------------------------------------------


def _number(n: float) -> str:
    if not math.isfinite(n):
        raise ValueError("non-finite numbers are not JCS-canonical")
    s = repr(n)
    if "e" in s or "E" in s:
        # JCS forbids exponential notation; emit the exact decimal expansion.
        s = format(__import__("decimal").Decimal(n), "f")
    return s


def _encode(obj: Any) -> str:
    if obj is None:
        return "null"
    if obj is False:
        return "false"
    if obj is True:
        return "true"
    if isinstance(obj, int) and not isinstance(obj, bool):
        return str(obj)
    if isinstance(obj, float):
        return _number(obj)
    if isinstance(obj, str):
        return _string(obj)
    if isinstance(obj, list):
        return "[" + ",".join(_encode(item) for item in obj) + "]"
    if isinstance(obj, dict):
        items = sorted(obj.items(), key=lambda kv: kv[0].encode("utf-8"))
        return "{" + ",".join(_encode(k) + ":" + _encode(v) for k, v in items) + "}"
    raise TypeError(f"cannot canonicalize {type(obj)!r}")


def _string(s: str) -> str:
    out = ['"']
    for ch in s:
        code = ord(ch)
        if ch == '"':
            out.append('\\"')
        elif ch == "\\":
            out.append("\\\\")
        elif code == 0x08:
            out.append("\\b")
        elif code == 0x0C:
            out.append("\\f")
        elif code == 0x0A:
            out.append("\\n")
        elif code == 0x0D:
            out.append("\\r")
        elif code == 0x09:
            out.append("\\t")
        elif code < 0x20:
            out.append("\\u%04x" % code)
        else:
            out.append(ch)
    out.append('"')
    return "".join(out)


def canonicalize(obj: Any) -> str:
    """Return the canonical JSON string for ``obj`` (sorted keys, compact)."""
    return _encode(obj)


def canonicalize_bytes(obj: Any) -> bytes:
    """Return the canonical JSON bytes (UTF-8) for ``obj``."""
    return canonicalize(obj).encode("utf-8")


# ---------------------------------------------------------------------------
# proof_id
# ---------------------------------------------------------------------------


def _payload_body(cert: dict[str, Any]) -> dict[str, Any]:
    """Certificate minus ``proof_id`` and ``signature`` (the signed/hashed body)."""
    return {k: v for k, v in cert.items() if k not in ("proof_id", "signature")}


def compute_proof_id(cert: dict[str, Any]) -> str:
    """``prf_`` + first 12 hex of sha256(canonical body)."""
    digest = hashlib.sha256(canonicalize_bytes(_payload_body(cert))).hexdigest()
    return "prf_" + digest[:12]


def expected_proof_id(cert: dict[str, Any]) -> str:
    """Alias for :func:`compute_proof_id` (kept for readable call sites)."""
    return compute_proof_id(cert)


# ---------------------------------------------------------------------------
# Ed25519 signature helpers
# ---------------------------------------------------------------------------


def _clamp_seed(seed: bytes) -> int:
    if len(seed) != 32:
        raise ValueError("Ed25519 seed must be 32 bytes")
    h = bytearray(hashlib.sha512(bytes(seed)).digest())
    h[0] &= 248
    h[31] &= 63
    h[31] |= 64
    return int.from_bytes(bytes(h[:32]), "little")


def ed25519_public(seed: bytes) -> bytes:
    """Derive the 32-byte public key for a 32-byte secret seed."""
    a = _clamp_seed(seed)
    return _encode_point(_scalar_mult(a, B))


def ed25519_sign(seed: bytes, message: bytes) -> bytes:
    """Sign ``message`` with a 32-byte secret seed (RFC 8032). Returns 64 bytes."""
    h = hashlib.sha512(bytes(seed)).digest()
    a = _clamp_seed(bytes(seed))
    r = int.from_bytes(hashlib.sha512(h[32:] + message).digest(), "little") % ORDER_L
    R = _scalar_mult(r, B)
    r_enc = _encode_point(R)
    a_enc = _encode_point(_scalar_mult(a, B))
    h_am = (
        int.from_bytes(hashlib.sha512(r_enc + a_enc + message).digest(), "little")
        % ORDER_L
    )
    s = (r + h_am * a) % ORDER_L
    return r_enc + s.to_bytes(32, "little")


def canonical_ed25519_message(cert: dict[str, Any]) -> bytes:
    """Canonical payload minus ``signature`` (what a signature covers)."""
    return canonicalize_bytes({k: v for k, v in cert.items() if k != "signature"})


def ed25519_verify(public_key: bytes, signature: bytes, message: bytes) -> bool:
    """Verify an Ed25519 signature. Constant-time-ish; returns False on any error."""
    try:
        if len(public_key) != 32 or len(signature) != 64:
            return False
        s = int.from_bytes(signature[32:], "little")
        if s >= ORDER_L:
            return False
        A = _decode_point(public_key)
        R = _decode_point(signature[:32])
        h = (
            int.from_bytes(
                hashlib.sha512(signature[:32] + public_key + message).digest(),
                "little",
            )
            % ORDER_L
        )
        left = _scalar_mult(s, B)
        right = _add(R, _scalar_mult(h, A))
        return _encode_point(left) == _encode_point(right)
    except Exception:
        return False

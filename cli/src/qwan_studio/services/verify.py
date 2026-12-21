"""QWAN Studio ``verify`` service.

Delegates to the engine-free :mod:`qwan_studio.verify` package. The ``verify``
command's ``--independent`` path uses this service; the engine path is routed to
the engine boundary by :class:`services.proof.ProofService`.
"""

from __future__ import annotations

from typing import Any

from ..api.base import ServiceError
from ..verify import VerifyCertificate

__all__ = ["verify_certificate", "VerifyService"]


def verify_certificate(
    cert: str | dict[str, Any],
    bank_path: str | None = None,
    mode: str = "independent",
    checks: list[str] | None = None,
    require_signature: bool = False,
) -> dict[str, Any]:
    """Verify a certificate and return a ``proof.verify.result``-shaped dict.

    ``mode="independent"`` uses the engine-free verifier (stdlib + Pydantic).
    """
    result = VerifyCertificate(
        cert,
        bank_path=bank_path,
        mode=mode,
        checks=checks,
        require_signature=require_signature,
    )
    return result.model_dump()


class VerifyService:
    """Small object wrapper so services can inject/mocking the verifier."""

    def verify_certificate(self, cert: str | dict[str, Any], *,
                           bank_path: str | None = None,
                           mode: str = "independent",
                           checks: list[str] | None = None,
                           require_signature: bool = False) -> dict[str, Any]:
        if mode != "independent":
            raise ServiceError("VERIFY_MODE_UNKNOWN", f"unsupported verify mode {mode!r}",
                               hint="use the independent verifier")
        return verify_certificate(cert, bank_path=bank_path, mode=mode,
                                  checks=checks, require_signature=require_signature)

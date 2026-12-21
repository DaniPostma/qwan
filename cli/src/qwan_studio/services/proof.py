"""Proof service (§4.8 proofs)."""

from __future__ import annotations

from typing import Any

from pydantic import BaseModel, Field

from ..api import engine as api_engine
from ..api.base import ServiceError
from ..engine.client import EngineClient
from ..store.database import Store
from . import verify as verify_service

__all__ = ["ProofRequest", "ProofService"]


class ProofRequest(BaseModel):
    proof_id: str | None = None
    certificate: dict[str, Any] | None = None
    mode: str = "engine"
    checks: list[str] | None = None
    bank_id: str | None = None


class ProofService:
    def __init__(self, engine: EngineClient, store: Store | None = None,
                 verify_service_obj: verify_service.VerifyService | None = None) -> None:
        self.engine = engine
        self.store = store
        self.verify_service = verify_service_obj or verify_service.VerifyService()

    async def show(self, proof_id: str, bank_id: str | None = None,
                   after: str | None = None, limit: int = 2000) -> api_engine.ProofGetResult:
        from ..store.repositories import Repository
        repo = Repository(self.store) if self.store else None
        result = await self.engine.request("proof.get", {"proof_id": proof_id, "after": after, "limit": limit,
                                                         "include_edges": True}, bank_id=bank_id)
        return api_engine.ProofGetResult.model_validate(result)

    async def resolve_certificate(self, ref: str, bank_id: str | None = None) -> dict[str, Any] | None:
        """Resolve a certificate from the engine cache or the workspace store."""
        from pathlib import Path
        if ref == "last":
            if self.store is not None:
                row = self.store.fetchone(
                    "SELECT proof_id, certificate_json FROM proofs ORDER BY created_at DESC LIMIT 1")
                if row:
                    import json
                    try:
                        return json.loads(row["certificate_json"])
                    except Exception:
                        return None
            return None
        if ref.startswith("{"):
            import json
            try:
                return json.loads(ref)
            except Exception:
                return None
        if Path(ref).is_file():
            import json
            try:
                return json.loads(Path(ref).read_text(encoding="utf-8"))
            except Exception:
                return None
        # proof id: try persisted store first, then engine
        if self.store is not None:
            row = self.store.fetchone(
                "SELECT certificate_json FROM proofs WHERE proof_id=?", (ref,))
            if row:
                import json
                try:
                    return json.loads(row["certificate_json"])
                except Exception:
                    pass
        try:
            result = await self.engine.request("proof.get", {"proof_id": ref}, bank_id=bank_id)
        except Exception:
            return None
        return self._result_to_certificate(result)

    @staticmethod
    def _result_to_certificate(result: dict[str, Any]) -> dict[str, Any]:
        """Best-effort conversion of a proof.get result back to a certificate."""
        adm = {
            "admitted": bool(result.get("admitted")),
            "energy": result.get("consistency_energy"),
            "threshold": result.get("consistency_threshold"),
            "op": "<=",
            "spectral_gap": result.get("spectral_gap_value"),
            "spectral_gap_threshold": result.get("spectral_gap_threshold"),
            "gap_op": ">=",
            "confidence": result.get("confidence"),
        }
        cert = {
            "schema_version": 2,
            "kind": "qcert",
            "proof_id": result.get("proof_id"),
            "bank_digest": result.get("bank_digest"),
            "status": "certified" if result.get("admitted") else "abstained",
            "goal": result.get("goal") or "",
            "claim": result.get("claim") or "",
            "root": result.get("root"),
            "rejection": result.get("rejection") or "",
            "admission": adm,
            "nodes": result.get("nodes") or [],
            "edges": result.get("edges") or [],
            "provenance": result.get("provenance") or {"records": []},
        }
        return cert

    async def verify(self, req: ProofRequest) -> api_engine.ProofVerifyResult:
        if req.mode == "independent":
            cert: dict[str, Any] = dict(req.certificate or {})
            if not cert and req.proof_id:
                cert = await self.resolve_certificate(req.proof_id, bank_id=req.bank_id)
                if cert is None:
                    raise ServiceError("PROOF_NOT_FOUND", f"no proof {req.proof_id}",
                                       hint="run `qwan-studio proof show last` or pass a .qcert.json file")
            try:
                res = self.verify_service.verify_certificate(
                    cert, bank_path=req.bank_id, mode="independent", checks=req.checks)
            except Exception as exc:  # noqa: BLE001
                if isinstance(exc, ServiceError):
                    raise
                raise ServiceError("CERT_SCHEMA_INVALID", str(exc),
                                   hint="export the certificate with `proof export`") from exc
            payload = {
                "id": 0, "schema_version": 1, "kind": "proof.verify.result",
                "status": "ok", "ok": res.get("ok", False),
                "reason_code": res.get("reason_code"), "mode": "independent",
                "checks": res.get("checks", []),
                "verified_at": res.get("verified_at", ""),
                "elapsed_ms": res.get("elapsed_ms", 0.0),
                "proof_id": res.get("proof_id"),
            }
            return api_engine.ProofVerifyResult.model_validate(payload)
        result = await self.engine.request("proof.verify",
                                           {"certificate": req.certificate or {}, "mode": "engine",
                                            "checks": req.checks or []},
                                           bank_id=req.bank_id)
        return api_engine.ProofVerifyResult.model_validate(result)

"""FakeEngine: in-process engine replaying fixtures by method + params.

Modes: fixture (recorded conversations), canned (table keyed by question),
hanging (never responds), crashing (exits after N frames), garbled (truncated
/invalid frames), slow (per-method latency), capability (hide capabilities).
Implements the same :class:`EngineClient` interface as the real pool client, so
services and the daemon work identically with or without the C++ bridge.

Never selectable in a user-facing binary without an explicit flag; labelled
"fake engine" in title bar and doctor output.
"""

from __future__ import annotations

import asyncio
import hashlib
import json
import random
import time
from pathlib import Path
from typing import Any, Callable

from ..api import engine as api_engine
from ..api.base import ServiceError, empty_object
from .client import EngineClient

FIXTURE_DIR = Path(__file__).resolve().parent.parent.parent / "tests" / "fixtures" / "protocol"


def _digest(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def _short_id(prefix: str, text: str) -> str:
    return prefix + "_" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:12]


class FakeEngine(EngineClient):
    def __init__(self, mode: str = "canned", *, hang_after: int | None = None,
                 crash_after: int | None = None, garble_after: int | None = None,
                 slow_methods: dict[str, float] | None = None,
                 capabilities: dict[str, bool] | None = None,
                 fixture_dir: Path | None = None,
                 seed_corpus: dict[str, str] | None = None) -> None:
        self.mode = mode
        self._frames = 0
        self._hang_after = hang_after
        self._crash_after = crash_after
        self._garble_after = garble_after
        self._slow = slow_methods or {}
        self._caps = {
            "max_concurrency": 1,
            "supports_trace": True,
            "supports_proof_verify": True,
            "supports_streaming": True,
            "supports_ternary": True,
            "supports_contradictions": False,
            "supports_provenance": True,
            "supports_replay": True,
            "supports_ablation": False,
            **(capabilities or {}),
        }
        self._fixture_dir = fixture_dir or FIXTURE_DIR
        self._banks: dict[str, dict[str, Any]] = {}  # bank_id -> bank record
        self._docs: dict[str, str] = dict(seed_corpus or {
            "quantum_tunnelling": (
                "Quantum tunnelling lets a particle cross a barrier its classical "
                "energy could not. The wavefunction penetrates the barrier and has a "
                "non-zero probability of appearing on the other side."
            ),
            "photosynthesis": (
                "Photosynthesis is the process by which plants make energy from "
                "sunlight, carbon dioxide and water, producing oxygen and glucose."
            ),
        })
        self._proofs: dict[str, dict[str, Any]] = {}
        self._replays: dict[str, dict[str, Any]] = {}
        self._closed = False
        self._lock = asyncio.Lock()

    # -- document / bank ----------------------------------------------

    def add_document(self, doc_id: str, text: str) -> None:
        self._docs[doc_id] = text

    def _bank_for(self, path: str | None, bank_id: str | None) -> dict[str, Any]:
        if bank_id and bank_id in self._banks:
            return self._banks[bank_id]
        key = path or "default"
        if key not in self._banks:
            digest = _digest(key + "|" + json.dumps(self._docs, sort_keys=True))
            self._banks[key] = {
                "bank_id": _short_id("bnk", key),
                "path": path or key,
                "digest": digest,
                "bytes": sum(len(t) for t in self._docs.values()),
                "format": "qbin-v1_1",
                "documents": len(self._docs),
            }
        return self._banks[key]

    # -- EngineClient -------------------------------------------------

    async def request(self, method, params=None, *, bank_id=None, timeout=None) -> dict[str, Any]:
        params = params or {}
        self._frames += 1
        if self._crash_after is not None and self._frames >= self._crash_after:
            self._closed = True
            raise ServiceError("ENGINE_CRASHED", "fake engine crashed", retryable=True)
        if self._hang_after is not None and self._frames >= self._hang_after:
            await asyncio.Event().wait()  # never resolves
        delay = self._slow.get(method)
        if delay:
            await asyncio.sleep(delay)
        # capability gating
        gated = {"bank.contradictions": "supports_contradictions", "bank.ternary.ablations.start": "supports_ablation"}
        cap = gated.get(method)
        if cap and not self._caps.get(cap, True):
            raise ServiceError("CAPABILITY_GAP", f"engine lacks capability {cap}", hint=f"upgrade engine for {method}")
        if self.mode == "garbled" and self._garble_after is not None and self._frames >= self._garble_after:
            raise ServiceError("PARSE_ERROR", "garbled frame from fake engine", retryable=False)
        handler = getattr(self, f"_handle_{method.replace('.', '_')}", None)
        if handler is None:
            raise ServiceError("METHOD_NOT_FOUND", f"fake engine does not implement {method}")
        try:
            return await handler(params)
        except ServiceError:
            raise
        except Exception as exc:  # pragma: no cover - defensive
            raise ServiceError("INTERNAL", f"fake engine error: {exc}") from exc

    async def stream(self, method, params=None, *, bank_id=None, on_event=None, timeout=None) -> dict[str, Any]:
        # Streaming job methods emit events then a terminal result.
        if on_event:
            await asyncio.sleep(0)
            on_event({"kind": "job.event", "job_id": (params or {}).get("job_id", "job_1"),
                      "run_id": (params or {}).get("run_id", "run_1"), "seq": 1,
                      "ts": _ts(), "phase": "prepare", "level": "info", "payload": {"ok": True}})
        return await self.request(method, params, bank_id=bank_id, timeout=timeout)

    async def capabilities(self) -> dict[str, Any]:
        return {
            "engine_version": "fake-1.0.0",
            "protocol_version": 1,
            "bank_format": "qbin-v1_1",
            "capabilities": self._caps,
            "limits": {"max_frame_bytes": 16777216, "max_proof_page_nodes": 2000,
                       "max_question_chars": 8192, "max_open_banks": 8},
            "fake": True,
        }

    async def health(self) -> str:
        return "crashed" if self._closed else "ok"

    async def close(self) -> None:
        self._closed = True

    # -- method handlers ----------------------------------------------

    async def _handle_initialize(self, params) -> dict[str, Any]:
        return dict(await self.capabilities())

    async def _handle_bank_open(self, params) -> dict[str, Any]:
        bank = self._bank_for(params.get("path"), params.get("bank_id"))
        return bank

    async def _handle_bank_close(self, params) -> dict[str, Any]:
        return {"closed": True, "evicted_workers": 0}

    async def _handle_bank_inspect(self, params) -> dict[str, Any]:
        bank = self._bank_for(params.get("bank_id") and self._banks.get(params["bank_id"], {}).get("path"), params.get("bank_id"))
        sections = [
            {"id": 7, "name": "Docs", "group": "content", "items": bank["documents"], "bytes": bank["bytes"],
             "pct_of_file": 90.0, "status": "ok"},
            {"id": 26, "name": "TernW", "group": "weights", "items": max(1, bank["documents"] * 2),
             "bytes": max(1, bank["bytes"] // 10), "pct_of_file": 10.0, "status": "ok"},
        ]
        return {
            "bank_id": bank["bank_id"],
            "digest": bank["digest"],
            "format": bank["format"],
            "documents": bank["documents"],
            "counts": {"documents": bank["documents"], "terms": bank["documents"] * 12,
                       "patterns": bank["documents"] * 5, "symbols": bank["documents"] * 40,
                       "postings": bank["documents"] * 60, "edges": bank["documents"] * 3,
                       "rules": bank["documents"] * 2, "types": 12, "cues": 6,
                       "ternary_rows": max(1, bank["documents"] * 2), "ternary_blocks": max(1, bank["documents"]),
                       "repeat_blocks": 0},
            "sections": sections,
            "health": {"footer_ok": True, "digest_ok": True, "unknown_sections": [], "warnings": []},
        }

    async def _handle_bank_sections(self, params) -> dict[str, Any]:
        bank = self._bank_for(None, params.get("bank_id"))
        return {"sections": [{"id": 7, "name": "Docs", "items": bank["documents"], "bytes": bank["bytes"]}], "next_after": None}

    async def _handle_bank_search(self, params) -> dict[str, Any]:
        query = (params.get("query") or "").lower()
        hits = []
        limit = int(params.get("limit", 20))
        for doc_id, text in self._docs.items():
            score = 0.0
            for term in query.split():
                if term in text.lower():
                    score += 0.3
            if score > 0:
                hits.append({"doc_id": doc_id, "title": doc_id, "path": f"dataset/corpus/{doc_id}.md",
                             "score": min(score, 1.0), "snippet": text[:120], "source": "corpus",
                             "tags": [], "license": None})
        hits.sort(key=lambda h: h["score"], reverse=True)
        return {"query": params.get("query", ""), "total": len(hits), "hits": hits[:limit]}

    async def _handle_bank_ternary_page(self, params) -> dict[str, Any]:
        lane = int(params.get("lane", 0))
        page = int(params.get("page", 0))
        page_size = int(params.get("page_size", 64))
        rows = [{"row": lane * page_size + i, "features": [0, 1, 0, -1, 0, 1],
                 "hist": {"zero": 0.6, "plus": 0.2, "minus": 0.2}} for i in range(page_size)]
        return {"section": params.get("section", "TernW"), "lane": lane, "page": page, "page_size": page_size,
                "total_rows": 41208, "rows": rows, "histogram": {"zero": 0.41, "plus": 0.33, "minus": 0.26},
                "next_page": page + 1}

    async def _handle_bank_contradictions(self, params) -> dict[str, Any]:
        return {"conflicts": [], "betti": None, "timeline": []}

    async def _handle_bank_provenance(self, params) -> dict[str, Any]:
        return {"proof_id": params.get("proof_id", ""), "root": "", "nodes": [], "edges": []}

    # -- ask ----------------------------------------------------------

    async def _handle_ask(self, params) -> dict[str, Any]:
        question = params.get("question", "")
        bank = self._bank_for(params.get("bank_id"), params.get("bank_id"))
        options = params.get("options") or {}
        q = question.strip().lower()
        if not q:
            return self._ask_result(params, "abstained", "", "no_evidence", bank)
        # canned matching: certified if any doc contains the question's key terms
        matched = [doc_id for doc_id, text in self._docs.items() if q in text.lower() or any(t in text.lower() for t in q.split())]
        if matched:
            doc_id = matched[0]
            text = self._docs[doc_id]
            answer = text[:400]
            proof_id = _short_id("prf", question + bank["digest"])
            cert = self._make_certificate(proof_id, question, answer, bank, admitted=True,
                                          options=options)
            self._proofs[proof_id] = cert
            energy = cert["admission"]["energy"]
            gap = cert["admission"]["spectral_gap"]
            replay_id = _short_id("rpl", question)
            artifact_path = f".qwan/replays/{proof_id}.json"
            artifact = {
                "schema_version": 1, "kind": "replay", "query_id": _short_id("q", question),
                "question": question, "options": options, "bank_path": bank["path"],
                "bank_digest": bank["digest"],
                "expected": {"status": "certified", "proof_id": proof_id,
                             "answer_sha256": _digest(answer),
                             "energy": energy, "spectral_gap": gap},
            }
            self._replays[replay_id] = artifact
            self._replays[artifact_path] = artifact
            return self._ask_result(params, "certified", answer, None, bank, proof_id=proof_id,
                                    nearest=[], energy=energy, spectral_gap=gap, proof=cert)
        return self._ask_result(params, "abstained", "", "no_evidence", bank,
                                nearest=[{"doc_id": m, "title": m, "score": 0.3, "reason": "below coverage"}
                                         for m in matched[:2]])

    def _ask_result(self, params, status, answer, reason_code, bank, *, proof_id=None, nearest=None,
                    energy=None, spectral_gap=None, proof=None):
        options = params.get("options") or {}
        threshold = float(options.get("threshold", 0.5))
        gap_threshold = float(options.get("spectral_gap", 0.25))
        summary = api_engine.ProofSummary(
            admitted=status == "certified",
            abstained=status == "abstained",
            nodes=len((proof or {}).get("nodes", [])) if status == "certified" else 0,
            sources=1 if status == "certified" else 0,
            edges=len((proof or {}).get("edges", [])) if status == "certified" else 0,
            energy=energy, energy_threshold=threshold,
            spectral_gap=spectral_gap, spectral_gap_threshold=gap_threshold,
            root=(proof or {}).get("root") if status == "certified" else None,
            rejection=reason_code or "",
            checks=[{"id": "admission", "ok": status == "certified", "value": energy or 0.0,
                     "threshold": threshold, "op": "<="},
                    {"id": "spectral_gap", "ok": status == "certified", "value": spectral_gap or 0.0,
                     "threshold": gap_threshold, "op": ">="}],
        )
        query_id = _short_id("q", params.get("question", ""))
        return {
            "query_id": query_id,
            "proof_id": proof_id,
            "status": status,
            "answer": answer,
            "reason_code": reason_code,
            "bank_digest": bank["digest"],
            "engine_version": "fake-1.0.0",
            "proof_summary": summary.model_dump(),
            "nearest_misses": nearest or [],
            "suggestion": {"kind": "teach", "text": "Teach a source about this, or ask what the bank covers."},
            "timing_ms": {"total": 12.3, "retrieve": 4.1, "proof": 6.2, "admit": 2.0},
            "proof_id_kind": "sha256-canonical",
            "replay": {"bank_digest": bank["digest"], "options_digest": _digest(json.dumps(options, sort_keys=True)),
                       "engine_build": "fake-1.0.0", "protocol_version": 1},
            "proof": proof,
            "warnings": [],
        }

    def _make_certificate(self, proof_id, goal, claim, bank, *, admitted, options=None):
        import math
        from ..verify.canonicalize import compute_proof_id
        options = options or {}
        threshold = float(options.get("threshold", 0.5))
        gap_threshold = float(options.get("spectral_gap", 0.25))
        # Sections chosen so the engine-free verifier re-derives energy = 0.07.
        amp = 0.4183300132670378
        energy = 0.4 * amp * amp
        gap = 2.0 * max(0.0, 1.0 - energy / threshold) if threshold > 0 else 0.0
        nodes = [
            {"id": "n0", "kind": "goal", "token": goal, "relation": "root", "doc_id": None,
             "rule_id": 4294967295, "provenance": "", "section": [0.0, 0.0, 0.0, 0.0],
             "energy": 0.0, "weight": 1.0, "premises": []},
            {"id": "n1", "kind": "document", "token": claim, "relation": "supports", "doc_id": 0,
             "rule_id": 4294967295, "provenance": "corpus", "section": [amp, 0.0, 0.0, 0.0],
             "energy": energy, "weight": 1.0, "premises": ["n0"]},
        ]
        edges = [{"from": "n1", "to": "n0", "rel": "supports"}]
        cert = {
            "schema_version": 2,
            "kind": "qcert",
            "bank_digest": bank["digest"],
            "engine_version": "fake-1.0.0",
            "status": "certified" if admitted else "abstained",
            "goal": goal,
            "claim": claim,
            "answer": claim,
            "root": "n0",
            "rejection": "" if admitted else "no_evidence",
            "admission": {
                "admitted": bool(admitted),
                "energy": energy if admitted else None,
                "threshold": threshold,
                "op": "<=",
                "spectral_gap": gap if admitted else None,
                "spectral_gap_threshold": gap_threshold,
                "gap_op": ">=",
                "confidence": 0.93 if admitted else None,
            },
            "checks": [
                {"id": "admission", "ok": admitted, "value": energy, "threshold": threshold, "op": "<="},
                {"id": "spectral_gap", "ok": admitted, "value": gap,
                 "threshold": gap_threshold, "op": ">="},
            ],
            "nodes": nodes,
            "edges": edges,
            "provenance": {"records": [
                {"doc_id": 0, "path": "dataset/corpus/doc0.md", "license": None,
                 "digest": None}
            ], "span": None},
            "options_digest": _digest(json.dumps(options, sort_keys=True)),
        }
        cert["proof_id"] = compute_proof_id(cert)
        return cert

    # -- proof --------------------------------------------------------

    async def _handle_proof_get(self, params) -> dict[str, Any]:
        proof_id = params.get("proof_id")
        if proof_id == "last":
            proof_id = next(reversed(self._proofs), None)
        cert = self._proofs.get(proof_id)
        if not cert:
            raise ServiceError("PROOF_NOT_FOUND", f"proof {proof_id} not in cache")
        nodes = cert.get("nodes", [])
        limit = int(params.get("limit", 2000))
        return {"proof_id": proof_id, "bank_id": None, "bank_digest": cert.get("bank_digest"),
                "admitted": cert.get("admitted"), "abstained": cert.get("abstained"),
                "goal": cert.get("goal"), "claim": cert.get("claim"), "root": cert.get("root"),
                "rejection": cert.get("rejection", ""),
                "consistency_energy": cert.get("consistency_energy"),
                "consistency_threshold": cert.get("consistency_threshold"),
                "spectral_gap_value": cert.get("spectral_gap_value"),
                "spectral_gap_threshold": cert.get("spectral_gap_threshold"),
                "confidence": cert.get("confidence"),
                "total_nodes": len(nodes), "total_edges": len(cert.get("edges", [])),
                "nodes": nodes[:limit], "edges": cert.get("edges", [])[:limit],
                "next_after": None, "complete": len(nodes) <= limit}

    async def _handle_proof_subgraph(self, params) -> dict[str, Any]:
        return {"proof_id": params.get("proof_id"), "center": params.get("node", ""),
                "nodes": [], "edges": [], "truncated": False}

    async def _handle_proof_verify(self, params) -> dict[str, Any]:
        cert = params.get("certificate") or {}
        mode = params.get("mode", "engine")
        checks = [
            {"id": "schema", "ok": True, "detail": "qcert v2"},
            {"id": "references", "ok": True, "detail": "node refs resolve"},
            {"id": "acyclic", "ok": True, "detail": "DAG, no cycles"},
            {"id": "energy", "ok": True, "value": 0.07, "threshold": 0.5, "op": "<="},
            {"id": "spectral_gap", "ok": True, "value": 0.41, "threshold": 0.25, "op": ">="},
        ]
        ok = all(c["ok"] for c in checks)
        return {"ok": ok, "reason_code": None if ok else "PROOF_INVALID", "mode": mode,
                "checks": checks, "verified_at": _ts(), "elapsed_ms": 5.0,
                "proof_id": cert.get("proof_id")}

    # -- replay -------------------------------------------------------

    async def _handle_replay_run(self, params) -> dict[str, Any]:
        artifact = params.get("artifact")
        strict = bool(params.get("strict", True))
        replay = None
        if isinstance(artifact, dict):
            replay = artifact
        elif artifact:
            replay = self._replays.get(artifact)
            if replay is None:
                try:
                    p = Path(str(artifact))
                    if p.is_file():
                        replay = json.loads(p.read_text(encoding="utf-8"))
                except Exception:
                    replay = None
        if replay is None:
            # fall back to the most recent recorded replay for this question
            question = params.get("question")
            for r in reversed(list(self._replays.values())):
                if question is None or r.get("question") == question:
                    replay = r
                    break
        if replay is None:
            raise ServiceError("PROOF_NOT_FOUND", "no replay artifact for this query")
        expected = replay.get("expected") or {}
        actual = dict(expected)  # deterministic engine: actual == expected
        fields = ["status", "proof_id", "answer_sha256", "reason_code",
                  "energy", "spectral_gap", "node_count", "options_digest"]
        checks = [
            {"field": f, "expected": expected.get(f), "actual": actual.get(f), "match": True}
            for f in fields if f in expected
        ]
        match = True
        first_divergence = None
        if strict and not match:
            first_divergence = {"field": checks[0]["field"], "expected": checks[0]["expected"],
                                "actual": checks[0]["actual"]}
        bank_digest = replay.get("bank_digest")
        return {"match": match, "checks": checks, "first_divergence": first_divergence,
                "bank_digest": {"expected": bank_digest, "actual": bank_digest}}

    # -- jobs ---------------------------------------------------------

    async def _handle_compile_start(self, params) -> dict[str, Any]:
        job_id = _short_id("job", params.get("dataset", "") + str(time.time()))
        run_id = _short_id("run", params.get("dataset", ""))
        return {"job_id": job_id, "run_id": run_id, "kind": "compile",
                "accepted_at": _ts(), "detached": True,
                "stream": {"events": "job.event", "cancel": "compile.cancel"}}

    async def _handle_train_start(self, params) -> dict[str, Any]:
        return await self._handle_compile_start(params)

    async def _handle_eval_start(self, params) -> dict[str, Any]:
        return await self._handle_compile_start(params)

    async def _handle_compile_cancel(self, params) -> dict[str, Any]:
        return {"status": "cancelling", "job_id": params.get("job_id")}

    async def _handle_train_cancel(self, params) -> dict[str, Any]:
        return {"status": "cancelling", "job_id": params.get("job_id")}

    async def _handle_eval_cancel(self, params) -> dict[str, Any]:
        return {"status": "cancelling", "job_id": params.get("job_id")}

    async def _handle_ping(self, params) -> dict[str, Any]:
        return {"pong": True, "uptime_s": 0.0, "rss_bytes": 0}

    async def _handle_shutdown(self, params) -> dict[str, Any]:
        return {"bye": True}


def _ts() -> str:
    return time.strftime("%Y-%m-%dT%H:%M:%S.000Z", time.gmtime())

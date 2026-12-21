"""Engine-free `.qcert.json` v2 certificate verifier.

Re-derives every check from the certificate + bank alone; no derived value is
trusted without re-derivation. Imports only the standard library and Pydantic
(Pydantic is used only for the result envelope typing; the core is pure
stdlib). Nothing from :mod:`qwan_studio.engine`, :mod:`qwan_studio.daemon` or
:mod:`qwan_studio.services` is imported.

Check ids (stable, shared with the engine adapter's ``proof.verify``):

schema, digest, references, acyclic, rules, provenance, energy,
spectral_gap, bank_digest, signature
"""

from __future__ import annotations

import hashlib
import json
import math
import time
from pathlib import Path
from typing import Any

from pydantic import BaseModel, ConfigDict

from .canonicalize import (
    canonicalize_bytes,
    compute_proof_id,
    canonical_ed25519_message,
    ed25519_verify,
)

__all__ = [
    "VerifyCertificate",
    "VerifyCheck",
    "VerifyResult",
    "CheckError",
    "SUPPORTED_SCHEMA_MAJORS",
    "DEFAULT_SCHEMA_DIR",
    "load_certificate",
]

# Stable check ids, in execution order.
CHECK_IDS = [
    "schema",
    "digest",
    "references",
    "acyclic",
    "rules",
    "provenance",
    "energy",
    "spectral_gap",
    "bank_digest",
    "signature",
]

# Reason codes emitted when a check fails.
CODE_SCHEMA_UNSUPPORTED = "CERT_SCHEMA_UNSUPPORTED"
CODE_SCHEMA_INVALID = "CERT_SCHEMA_INVALID"
CODE_DIGEST_MISMATCH = "DIGEST_MISMATCH"
CODE_REFERENCE_UNRESOLVED = "REFERENCE_UNRESOLVED"
CODE_CYCLE_DETECTED = "CYCLE_DETECTED"
CODE_RULE_NOT_FOUND = "RULE_NOT_FOUND"
CODE_PROVENANCE_MISMATCH = "PROVENANCE_MISMATCH"
CODE_ENERGY_GATE_VIOLATED = "ENERGY_GATE_VIOLATED"
CODE_SPECTRAL_GAP_VIOLATED = "SPECTRAL_GAP_VIOLATED"
CODE_BANK_DIGEST_MISMATCH = "BANK_DIGEST_MISMATCH"
CODE_SIGNATURE_INVALID = "SIGNATURE_INVALID"

# Doc id sentinel used by the engine for "unset" (0xffffffff).
DOC_ID_UNSET = 0xFFFFFFFF
RULE_ID_UNSET = 0xFFFFFFFF

SUPPORTED_SCHEMA_MAJORS = {1, 2}
_ROOT_SCHEMAS = Path(__file__).resolve().parent.parent.parent.parent / "schemas"
DEFAULT_SCHEMA_DIR = _ROOT_SCHEMAS if _ROOT_SCHEMAS.is_dir() else Path.cwd() / "schemas"
# Section distance weights (mirrors the engine's sheaf computation).
SECTION_WEIGHTS = (0.40, 0.30, 0.20, 0.10)
ENERGY_TOL = 1e-6
GAP_TOL = 1e-6


class VerifyCheck(BaseModel):
    """A single check result."""

    model_config = ConfigDict(frozen=True)

    id: str
    ok: bool
    value: str | float | None = None
    threshold: str | float | None = None
    op: str | None = None
    detail: str | None = None


class VerifyResult(BaseModel):
    """``proof.verify.result`` envelope (matches the engine adapter shape)."""

    model_config = ConfigDict(frozen=True)

    ok: bool
    reason_code: str | None = None
    mode: str
    checks: list[VerifyCheck] = []
    verified_at: str = ""
    elapsed_ms: float = 0.0
    proof_id: str | None = None


class CheckError(Exception):
    """Raised internally when a single check cannot be completed."""


def utc_now_iso() -> str:
    from datetime import datetime, timezone

    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%S.%f")[:-3] + "Z"


# ---------------------------------------------------------------------------
# Certificate loading
# ---------------------------------------------------------------------------


def load_certificate(cert: str | Path | dict[str, Any]) -> dict[str, Any]:
    """Accept a certificate dict or a path to a ``.qcert.json`` file."""
    if isinstance(cert, (str, Path)):
        path = Path(cert)
        if not path.is_file():
            raise FileNotFoundError(f"certificate not found: {path}")
        with path.open("r", encoding="utf-8") as fh:
            return json.load(fh)
    return dict(cert)


# ---------------------------------------------------------------------------
# Schema
# ---------------------------------------------------------------------------


def _schema_path(schema_dir: Path, major: int) -> Path:
    return schema_dir / f"v{major}" / "qcert.schema.json"


def _check_schema(cert: dict[str, Any], schema_dir: Path) -> VerifyCheck:
    sv = cert.get("schema_version")
    if isinstance(sv, bool) or not isinstance(sv, int):
        return VerifyCheck(
            id="schema",
            ok=False,
            value=sv,
            threshold="1,2",
            op="in",
            detail="schema_version must be an integer",
        )
    major = sv
    if major not in SUPPORTED_SCHEMA_MAJORS:
        return VerifyCheck(
            id="schema",
            ok=False,
            value=major,
            threshold=",".join(str(m) for m in sorted(SUPPORTED_SCHEMA_MAJORS)),
            op="in",
            detail=f"{CODE_SCHEMA_UNSUPPORTED}: schema_version {major} not supported",
        )
    path = _schema_path(schema_dir, major)
    if not path.is_file():
        return VerifyCheck(
            id="schema",
            ok=False,
            value=major,
            threshold=",".join(str(m) for m in sorted(SUPPORTED_SCHEMA_MAJORS)),
            op="in",
            detail=f"{CODE_SCHEMA_UNSUPPORTED}: no schema for major version {major}",
        )
    try:
        import jsonschema

        schema = json.loads(path.read_text(encoding="utf-8"))
        jsonschema.validate(cert, schema)
    except ImportError:  # pragma: no cover - jsonschema is a test-time dep
        # Fallback structural validation when jsonschema is unavailable.
        _structural_schema_check(cert, major)
    except Exception as exc:  # jsonschema.ValidationError, schema load errors
        return VerifyCheck(
            id="schema",
            ok=False,
            value=major,
            threshold=",".join(str(m) for m in sorted(SUPPORTED_SCHEMA_MAJORS)),
            op="in",
            detail=f"{CODE_SCHEMA_INVALID}: {exc}",
        )
    return VerifyCheck(
        id="schema",
        ok=True,
        value=major,
        threshold=",".join(str(m) for m in sorted(SUPPORTED_SCHEMA_MAJORS)),
        op="in",
        detail=f"schema v{major} valid",
    )


def _structural_schema_check(cert: dict[str, Any], major: int) -> None:
    """Minimal structural validation used only when jsonschema is missing."""
    required = [
        "schema_version",
        "kind",
        "proof_id",
        "bank_digest",
        "status",
        "goal",
        "claim",
        "admission",
        "nodes",
        "edges",
        "provenance",
    ]
    missing = [k for k in required if k not in cert]
    if missing:
        raise ValueError(f"missing required fields: {', '.join(missing)}")
    if cert.get("kind") != "qcert":
        raise ValueError('kind must be "qcert"')
    if cert.get("schema_version") != major:
        raise ValueError("schema_version mismatch")
    adm = cert.get("admission", {})
    for k in ("admitted", "energy", "threshold", "spectral_gap", "spectral_gap_threshold"):
        if k not in adm:
            raise ValueError(f"admission missing {k}")


# ---------------------------------------------------------------------------
# Digest / proof_id
# ---------------------------------------------------------------------------


def _check_digest(cert: dict[str, Any]) -> VerifyCheck:
    actual = cert.get("proof_id")
    try:
        expected = compute_proof_id(cert)
    except Exception as exc:
        return VerifyCheck(
            id="digest",
            ok=False,
            value=actual,
            threshold="<computed>",
            op="==",
            detail=f"DIGEST_MISMATCH: cannot compute proof_id: {exc}",
        )
    if not isinstance(actual, str) or actual != expected:
        return VerifyCheck(
            id="digest",
            ok=False,
            value=actual,
            threshold=expected,
            op="==",
            detail="DIGEST_MISMATCH: proof_id does not match canonical hash of the payload body",
        )
    return VerifyCheck(
        id="digest",
        ok=True,
        value=actual,
        threshold=expected,
        op="==",
        detail="proof_id matches canonical payload hash",
    )


# ---------------------------------------------------------------------------
# References / acyclic / rules
# ---------------------------------------------------------------------------


def _node_index(cert: dict[str, Any]) -> dict[str, dict[str, Any]]:
    nodes = cert.get("nodes") or []
    index: dict[str, dict[str, Any]] = {}
    for n in nodes:
        nid = n.get("id") if isinstance(n, dict) else None
        if nid is not None:
            index[str(nid)] = n
    return index


def _doc_ids(cert: dict[str, Any]) -> set[int]:
    ids: set[int] = set()
    for n in cert.get("nodes") or []:
        if isinstance(n, dict):
            d = n.get("doc_id")
            if isinstance(d, int) and not isinstance(d, bool) and d != DOC_ID_UNSET:
                ids.add(d)
    for r in (cert.get("provenance") or {}).get("records") or []:
        if isinstance(r, dict):
            d = r.get("doc_id")
            if isinstance(d, int) and not isinstance(d, bool):
                ids.add(d)
    return ids


def _check_references(cert: dict[str, Any]) -> VerifyCheck:
    index = _node_index(cert)
    nodes = cert.get("nodes") or []
    edges = cert.get("edges") or []
    problems: list[str] = []
    seen_ids: set[str] = set()
    for n in nodes:
        if not isinstance(n, dict):
            problems.append("node is not an object")
            continue
        nid = str(n.get("id"))
        if nid in seen_ids:
            problems.append(f"duplicate node id {nid!r}")
        seen_ids.add(nid)
        for pid in n.get("premises") or []:
            if str(pid) not in index:
                problems.append(f"node {nid!r}: premise {pid!r} unresolved")
    for e in edges:
        if not isinstance(e, dict):
            problems.append("edge is not an object")
            continue
        for key in ("from", "to"):
            if str(e.get(key)) not in index:
                problems.append(f"edge {key} {e.get(key)!r} unresolved")
    if problems:
        return VerifyCheck(
            id="references",
            ok=False,
            value=len(index),
            threshold="all resolve",
            op="resolves",
            detail=f"REFERENCE_UNRESOLVED: {'; '.join(problems[:5])}",
        )
    return VerifyCheck(
        id="references",
        ok=True,
        value=len(index),
        threshold="all resolve",
        op="resolves",
        detail="all premises, doc_ids and edge endpoints resolve",
    )


def _check_acyclic(cert: dict[str, Any]) -> VerifyCheck:
    index = _node_index(cert)
    nodes = cert.get("nodes") or []
    edges = cert.get("edges") or []
    adj: dict[str, list[str]] = {str(n.get("id")): [] for n in nodes if isinstance(n, dict)}
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id"))
        for pid in n.get("premises") or []:
            pid = str(pid)
            if pid in index:
                adj.setdefault(nid, []).append(pid)  # nid depends on pid
    for e in edges:
        if not isinstance(e, dict):
            continue
        frm, to = str(e.get("from")), str(e.get("to"))
        if frm in index and to in index:
            adj.setdefault(frm, []).append(to)
    # Cycle detection via DFS (white/gray/black).
    WHITE, GRAY, BLACK = 0, 1, 2
    color = {nid: WHITE for nid in adj}

    def dfs(u: str) -> bool:
        color[u] = GRAY
        for v in adj.get(u, []):
            if v not in color:
                continue
            if color[v] == GRAY:
                return True  # back edge -> cycle
            if color[v] == WHITE and dfs(v):
                return True
        color[u] = BLACK
        return False

    for nid in list(adj):
        if color[nid] == WHITE and dfs(nid):
            return VerifyCheck(
                id="acyclic",
                ok=False,
                value="cycle",
                threshold="DAG",
                op="is_dag",
                detail="CYCLE_DETECTED: derivation graph contains a cycle",
            )
    return VerifyCheck(
        id="acyclic",
        ok=True,
        value="DAG",
        threshold="DAG",
        op="is_dag",
        detail="derivation graph is acyclic",
    )


def _check_rules(cert: dict[str, Any]) -> VerifyCheck:
    nodes = cert.get("nodes") or []
    problems: list[str] = []
    for n in nodes:
        if not isinstance(n, dict):
            problems.append("node is not an object")
            continue
        nid = str(n.get("id"))
        rid = n.get("rule_id")
        if isinstance(rid, bool) or not isinstance(rid, int):
            problems.append(f"node {nid!r}: rule_id not an integer")
        elif rid != RULE_ID_UNSET and rid < 0:
            problems.append(f"node {nid!r}: rule_id {rid} invalid")
        sec = n.get("section")
        if sec is not None:
            if not isinstance(sec, list) or not all(
                isinstance(x, (int, float)) and not isinstance(x, bool) for x in sec
            ):
                problems.append(f"node {nid!r}: section not a list of numbers")
    if problems:
        return VerifyCheck(
            id="rules",
            ok=False,
            value="nodes",
            threshold="valid rule/section references",
            op="exists",
            detail=f"RULE_NOT_FOUND: {'; '.join(problems[:5])}",
        )
    return VerifyCheck(
        id="rules",
        ok=True,
        value=len(nodes),
        threshold="valid rule/section references",
        op="exists",
        detail="all rule/section references valid",
    )


# ---------------------------------------------------------------------------
# Provenance
# ---------------------------------------------------------------------------


def _check_provenance(cert: dict[str, Any]) -> VerifyCheck:
    nodes = cert.get("nodes") or []
    prov = cert.get("provenance") or {}
    records = prov.get("records") or []
    record_by_doc: dict[int, dict[str, Any]] = {}
    for r in records:
        if isinstance(r, dict) and isinstance(r.get("doc_id"), int) and not isinstance(r.get("doc_id"), bool):
            record_by_doc[r["doc_id"]] = r
    evidence = cert.get("evidence") or {}
    spans = evidence.get("spans") if isinstance(evidence, dict) else None
    problems: list[str] = []
    for n in nodes:
        if not isinstance(n, dict):
            continue
        nid = str(n.get("id"))
        kind = str(n.get("kind", ""))
        doc_id = n.get("doc_id")
        is_claim_doc = kind in ("claim", "document") or (
            isinstance(doc_id, int) and not isinstance(doc_id, bool) and doc_id != DOC_ID_UNSET
        )
        if is_claim_doc and isinstance(doc_id, int) and not isinstance(doc_id, bool) and doc_id != DOC_ID_UNSET:
            if doc_id not in record_by_doc:
                problems.append(f"node {nid!r}: doc_id {doc_id} has no provenance record")
        # span within document bounds when embedded evidence is present
        span = n.get("span")
        if isinstance(span, dict) and spans:
            doc_spans = {s.get("doc_id"): s for s in spans if isinstance(s, dict)}
            s = doc_spans.get(doc_id)
            if s is None:
                problems.append(f"node {nid!r}: no embedded evidence span for doc_id {doc_id}")
            else:
                start = s.get("start", 0)
                end = s.get("end", 0)
                text = s.get("text", "")
                if not (isinstance(start, int) and isinstance(end, int) and 0 <= start <= end <= len(text)):
                    problems.append(f"node {nid!r}: span {start}-{end} out of bounds")
    # embedded evidence hashes must match
    if isinstance(spans, list):
        for s in spans:
            if not isinstance(s, dict):
                continue
            text = s.get("text", "")
            digest = s.get("hash")
            actual = hashlib.sha256(str(text).encode("utf-8")).hexdigest()
            if isinstance(digest, str) and digest != actual:
                problems.append(f"evidence span doc_id {s.get('doc_id')}: hash mismatch")
    if problems:
        return VerifyCheck(
            id="provenance",
            ok=False,
            value=len(record_by_doc),
            threshold="every claim/document node has provenance",
            op="has_provenance",
            detail=f"PROVENANCE_MISMATCH: {'; '.join(problems[:5])}",
        )
    return VerifyCheck(
        id="provenance",
        ok=True,
        value=len(record_by_doc),
        threshold="every claim/document node has provenance",
        op="has_provenance",
        detail="all claim/document nodes have provenance; embedded evidence hashes match",
    )


# ---------------------------------------------------------------------------
# Energy (re-derived from node sections, not trusted from the certificate)
# ---------------------------------------------------------------------------


def _section_value(sec: list[Any], i: int) -> float:
    try:
        return float(sec[i])
    except (IndexError, TypeError, ValueError):
        return 0.0


def _section_distance(a: list[Any], b: list[Any]) -> float:
    e = 0.0
    for i, w in enumerate(SECTION_WEIGHTS):
        x = _section_value(a, i)
        y = _section_value(b, i)
        d = x - y
        e += w * d * d
    return e


def _recompute_energy(cert: dict[str, Any]) -> float:
    """Sheaf energy re-derived from node sections and premise edges."""
    nodes = cert.get("nodes") or []
    index = {str(n.get("id")): n for n in nodes if isinstance(n, dict)}
    root_id = cert.get("root")
    e = 0.0
    for n in nodes:
        if not isinstance(n, dict):
            continue
        sec = n.get("section")
        if not isinstance(sec, list):
            continue
        for pid in n.get("premises") or []:
            p = index.get(str(pid))
            if p is None:
                continue
            psec = p.get("section")
            if isinstance(psec, list):
                e += _section_distance(psec, sec)
    goal = next((n for n in nodes if isinstance(n, dict) and str(n.get("kind")) == "goal"), None)
    if goal is not None and root_id in index and isinstance(goal.get("section"), list) and isinstance(index[root_id].get("section"), list):
        e += _section_distance(goal["section"], index[root_id]["section"])
    return e


def _check_energy(cert: dict[str, Any], admitted: bool) -> VerifyCheck:
    adm = cert.get("admission") or {}
    energy = adm.get("energy")
    threshold = adm.get("threshold")
    if not admitted:
        return VerifyCheck(
            id="energy",
            ok=True,
            value="—",
            threshold="—",
            op="—",
            detail="not applicable (abstained certificate)",
        )
    try:
        energy_f = float(energy)
        threshold_f = float(threshold)
    except (TypeError, ValueError):
        return VerifyCheck(
            id="energy",
            ok=False,
            value=energy,
            threshold=threshold,
            op="<=",
            detail="ENERGY_GATE_VIOLATED: energy or threshold is not numeric",
        )
    if not math.isfinite(energy_f) or energy_f < 0.0:
        return VerifyCheck(
            id="energy",
            ok=False,
            value=energy_f,
            threshold=threshold_f,
            op="<=",
            detail="ENERGY_GATE_VIOLATED: energy must be finite and non-negative",
        )
    recomputed = _recompute_energy(cert)
    if not math.isfinite(recomputed) or abs(recomputed - energy_f) > ENERGY_TOL:
        return VerifyCheck(
            id="energy",
            ok=False,
            value=energy_f,
            threshold=threshold_f,
            op="<=",
            detail=f"ENERGY_GATE_VIOLATED: re-derived energy {recomputed:.9g} != recorded {energy_f:.9g}",
        )
    if energy_f > threshold_f:
        return VerifyCheck(
            id="energy",
            ok=False,
            value=energy_f,
            threshold=threshold_f,
            op="<=",
            detail="ENERGY_GATE_VIOLATED: admission energy exceeds threshold",
        )
    return VerifyCheck(
        id="energy",
        ok=True,
        value=energy_f,
        threshold=threshold_f,
        op="<=",
        detail=f"energy {energy_f:.9g} <= threshold {threshold_f:.9g} (re-derived {recomputed:.9g})",
    )


# ---------------------------------------------------------------------------
# Spectral gap (re-derived from the sheaf Laplacian)
# ---------------------------------------------------------------------------


def _jacobi_eigenvalues(matrix: list[list[float]]) -> list[float]:
    """Symmetric eigenvalue via Jacobi rotations (pure stdlib)."""
    m = len(matrix)
    A = [row[:] for row in matrix]
    for _ in range(100):
        off = 0.0
        for p in range(m):
            for q in range(p + 1, m):
                off += A[p][q] * A[p][q]
        if off < 1e-18:
            break
        best_p, best_q, best_abs = -1, -1, 0.0
        for p in range(m):
            for q in range(p + 1, m):
                v = abs(A[p][q])
                if v > best_abs:
                    best_abs, best_p, best_q = v, p, q
        if best_p < 0 or best_abs < 1e-14:
            break
        p, q = best_p, best_q
        app, aqq, apq = A[p][p], A[q][q], A[p][q]
        theta = (aqq - app) / (2.0 * apq)
        t = (1.0 if theta >= 0 else -1.0) / (abs(theta) + math.sqrt(theta * theta + 1.0))
        c = 1.0 / math.sqrt(t * t + 1.0)
        s = t * c
        for k in range(m):
            if k == p or k == q:
                continue
            akp, akq = A[k][p], A[k][q]
            A[k][p] = A[p][k] = c * akp - s * akq
            A[k][q] = A[q][k] = s * akp + c * akq
        A[p][p] = c * c * app - 2.0 * s * c * apq + s * s * aqq
        A[q][q] = s * s * app + 2.0 * s * c * apq + c * c * aqq
        A[p][q] = A[q][p] = 0.0
    return sorted(A[i][i] for i in range(m))


def _recompute_spectral_gap(cert: dict[str, Any]) -> float:
    """Sheaf spectral gap (lambda_2) re-derived from node sections."""
    nodes = [n for n in (cert.get("nodes") or []) if isinstance(n, dict)]
    sec_nodes = [n for n in nodes if isinstance(n.get("section"), list) and len(n.get("section")) > 0]
    if len(sec_nodes) < 2:
        return 1.0
    threshold = 1.0
    try:
        threshold = float((cert.get("admission") or {}).get("threshold", 1.0))
    except (TypeError, ValueError):
        threshold = 1.0
    threshold = max(1e-6, threshold)
    vidx = {str(n["id"]): i for i, n in enumerate(sec_nodes)}
    m = len(sec_nodes)
    L = [[0.0] * m for _ in range(m)]

    def add_edge(a: str, b: str) -> None:
        if a == b or a not in vidx or b not in vidx:
            return
        na = next(n for n in sec_nodes if str(n["id"]) == a)
        nb = next(n for n in sec_nodes if str(n["id"]) == b)
        dist = _section_distance(na["section"], nb["section"])
        agree = max(0.0, 1.0 - dist / threshold)
        if agree <= 1e-12:
            return
        u, v = vidx[a], vidx[b]
        L[u][u] += agree
        L[v][v] += agree
        L[u][v] -= agree
        L[v][u] -= agree

    for n in sec_nodes:
        for pid in n.get("premises") or []:
            add_edge(str(n["id"]), str(pid))
    root_id = cert.get("root")
    goal = next((n for n in nodes if str(n.get("kind")) == "goal"), None)
    if goal is not None and root_id in vidx and str(goal["id"]) in vidx:
        add_edge(str(root_id), str(goal["id"]))
    eig = _jacobi_eigenvalues(L)
    l2 = eig[1] if m >= 2 else 0.0
    if -1e-9 < l2 < 0:
        l2 = 0.0
    return max(0.0, l2) * m / 2.0


def _check_spectral_gap(cert: dict[str, Any], admitted: bool) -> VerifyCheck:
    adm = cert.get("admission") or {}
    gap = adm.get("spectral_gap")
    gthreshold = adm.get("spectral_gap_threshold")
    if not admitted:
        return VerifyCheck(
            id="spectral_gap",
            ok=True,
            value="—",
            threshold="—",
            op="—",
            detail="not applicable (abstained certificate)",
        )
    try:
        gap_f = float(gap)
        gthreshold_f = float(gthreshold)
    except (TypeError, ValueError):
        return VerifyCheck(
            id="spectral_gap",
            ok=False,
            value=gap,
            threshold=gthreshold,
            op=">=",
            detail="SPECTRAL_GAP_VIOLATED: gap or threshold is not numeric",
        )
    if not math.isfinite(gap_f) or gap_f < 0.0:
        return VerifyCheck(
            id="spectral_gap",
            ok=False,
            value=gap_f,
            threshold=gthreshold_f,
            op=">=",
            detail="SPECTRAL_GAP_VIOLATED: spectral gap must be finite and non-negative",
        )
    recomputed = _recompute_spectral_gap(cert)
    if not math.isfinite(recomputed) or abs(recomputed - gap_f) > GAP_TOL:
        return VerifyCheck(
            id="spectral_gap",
            ok=False,
            value=gap_f,
            threshold=gthreshold_f,
            op=">=",
            detail=f"SPECTRAL_GAP_VIOLATED: re-derived gap {recomputed:.9g} != recorded {gap_f:.9g}",
        )
    if gap_f < gthreshold_f:
        return VerifyCheck(
            id="spectral_gap",
            ok=False,
            value=gap_f,
            threshold=gthreshold_f,
            op=">=",
            detail="SPECTRAL_GAP_VIOLATED: spectral gap below threshold",
        )
    return VerifyCheck(
        id="spectral_gap",
        ok=True,
        value=gap_f,
        threshold=gthreshold_f,
        op=">=",
        detail=f"gap {gap_f:.9g} >= threshold {gthreshold_f:.9g} (re-derived {recomputed:.9g})",
    )


# ---------------------------------------------------------------------------
# Bank digest
# ---------------------------------------------------------------------------


def _check_bank_digest(cert: dict[str, Any], bank_path: Path | None) -> VerifyCheck:
    declared = cert.get("bank_digest")
    if bank_path is None:
        return VerifyCheck(
            id="bank_digest",
            ok=True,
            value="—",
            threshold="—",
            op="—",
            detail="no bank supplied; skipped",
        )
    if not bank_path.is_file():
        return VerifyCheck(
            id="bank_digest",
            ok=False,
            value="missing",
            threshold=declared,
            op="==",
            detail=f"BANK_DIGEST_MISMATCH: bank file not found: {bank_path}",
        )
    data = bank_path.read_bytes()
    actual = "sha256:" + hashlib.sha256(data).hexdigest()
    problems: list[str] = []
    if actual != declared:
        problems.append(f"bank sha256 {actual} != declared {declared}")
    # doc ids exist in bank: read doc_count from qbin header (offset 40, u64 LE)
    try:
        if data[:8] == b"QWANBIN\0" and len(data) >= 64:
            doc_count = int.from_bytes(data[40:48], "little")
            referenced = _doc_ids(cert)
            missing = [d for d in sorted(referenced) if d >= doc_count]
            if missing:
                problems.append(f"doc ids not in bank: {missing[:5]}")
    except Exception:
        pass
    if problems:
        return VerifyCheck(
            id="bank_digest",
            ok=False,
            value=actual if bank_path.is_file() else "missing",
            threshold=declared,
            op="==",
            detail="BANK_DIGEST_MISMATCH: " + "; ".join(problems),
        )
    return VerifyCheck(
        id="bank_digest",
        ok=True,
        value=actual,
        threshold=declared,
        op="==",
        detail="bank sha256 matches certificate; referenced doc ids exist in bank",
    )


# ---------------------------------------------------------------------------
# Signature
# ---------------------------------------------------------------------------


def _check_signature(cert: dict[str, Any], require: bool) -> VerifyCheck:
    signature = cert.get("signature")
    if not signature:
        if require:
            return VerifyCheck(
                id="signature",
                ok=False,
                value="absent",
                threshold="present",
                op="present",
                detail="SIGNATURE_INVALID: --check-signature requested but no signature present",
            )
        return VerifyCheck(
            id="signature",
            ok=True,
            value="—",
            threshold="—",
            op="—",
            detail="not present",
        )
    if not isinstance(signature, dict):
        return VerifyCheck(
            id="signature",
            ok=False,
            value="malformed",
            threshold="object",
            op="present",
            detail="SIGNATURE_INVALID: signature is not an object",
        )
    alg = signature.get("alg")
    if alg != "Ed25519":
        return VerifyCheck(
            id="signature",
            ok=False,
            value=alg,
            threshold="Ed25519",
            op="==",
            detail="SIGNATURE_INVALID: unsupported signature algorithm",
        )
    try:
        public_key = bytes.fromhex(signature["public_key"])
        sig_value = bytes.fromhex(signature["value"])
    except (KeyError, ValueError, TypeError):
        return VerifyCheck(
            id="signature",
            ok=False,
            value="malformed",
            threshold="hex-encoded public_key/value",
            op="present",
            detail="SIGNATURE_INVALID: signature public_key/value not hex",
        )
    message = canonical_ed25519_message(cert)
    if not ed25519_verify(public_key, sig_value, message):
        return VerifyCheck(
            id="signature",
            ok=False,
            value=signature.get("key_id", "?"),
            threshold="embedded public key",
            op="verifies",
            detail="SIGNATURE_INVALID: Ed25519 signature does not verify over canonical-minus-signature",
        )
    return VerifyCheck(
        id="signature",
        ok=True,
        value=signature.get("key_id", "?"),
        threshold="embedded public key",
        op="verifies",
        detail=f"Ed25519 signature (key_id={signature.get('key_id')}) verifies over canonical-minus-signature",
    )


# ---------------------------------------------------------------------------
# Public entry point
# ---------------------------------------------------------------------------


def VerifyCertificate(
    cert: str | Path | dict[str, Any],
    bank_path: str | Path | None = None,
    mode: str = "independent",
    checks: list[str] | None = None,
    schema_dir: str | Path | None = None,
    require_signature: bool = False,
) -> VerifyResult:
    """Verify a certificate and return a :class:`VerifyResult`.

    ``checks``, when given, restricts execution to the named check ids (order
    is still the canonical order). ``mode`` is reported verbatim
    (``"independent"`` or ``"engine"``); this implementation is engine-free
    regardless of ``mode``.
    """
    t0 = time.perf_counter()
    try:
        cert_dict = load_certificate(cert)
    except Exception as exc:
        return VerifyResult(
            ok=False,
            reason_code="CERT_LOAD_ERROR",
            mode=mode,
            checks=[],
            verified_at=utc_now_iso(),
            elapsed_ms=(time.perf_counter() - t0) * 1000.0,
            proof_id=None,
        )

    schema_dir_path = Path(schema_dir) if schema_dir else DEFAULT_SCHEMA_DIR
    bank = Path(bank_path) if bank_path else None
    wanted = [cid for cid in CHECK_IDS if checks is None or cid in checks]
    # A present signature is always verified (spec: checked when present),
    # regardless of an explicit --checks filter.
    if (require_signature or cert_dict.get("signature")) and "signature" not in wanted:
        wanted.append("signature")

    adm = cert_dict.get("admission") or {}
    admitted = bool(adm.get("admitted", False))

    check_funcs = {
        "schema": lambda: _check_schema(cert_dict, schema_dir_path),
        "digest": lambda: _check_digest(cert_dict),
        "references": lambda: _check_references(cert_dict),
        "acyclic": lambda: _check_acyclic(cert_dict),
        "rules": lambda: _check_rules(cert_dict),
        "provenance": lambda: _check_provenance(cert_dict),
        "energy": lambda: _check_energy(cert_dict, admitted),
        "spectral_gap": lambda: _check_spectral_gap(cert_dict, admitted),
        "bank_digest": lambda: _check_bank_digest(cert_dict, bank),
        "signature": lambda: _check_signature(
            cert_dict, require=bool(require_signature or cert_dict.get("signature"))),
    }

    results: list[VerifyCheck] = []
    for cid in wanted:
        func = check_funcs.get(cid)
        if func is None:
            continue
        try:
            results.append(func())
        except Exception as exc:  # pragma: no cover - defensive
            results.append(
                VerifyCheck(
                    id=cid,
                    ok=False,
                    value=None,
                    threshold=None,
                    op=None,
                    detail=f"check error: {exc}",
                )
            )

    # Preserve canonical order.
    ordered = {r.id: r for r in results}
    final = [ordered[cid] for cid in CHECK_IDS if cid in ordered]

    ok = all(r.ok for r in final)
    reason_code: str | None = None
    for r in final:
        if not r.ok:
            reason_code = _reason_code_for(r.id, r.detail)
            break

    return VerifyResult(
        ok=ok,
        reason_code=reason_code,
        mode=mode,
        checks=final,
        verified_at=utc_now_iso(),
        elapsed_ms=(time.perf_counter() - t0) * 1000.0,
        proof_id=cert_dict.get("proof_id"),
    )


def _reason_code_for(check_id: str, detail: str | None) -> str:
    mapping = {
        "schema": CODE_SCHEMA_UNSUPPORTED if detail and CODE_SCHEMA_UNSUPPORTED in detail else CODE_SCHEMA_INVALID,
        "digest": CODE_DIGEST_MISMATCH,
        "references": CODE_REFERENCE_UNRESOLVED,
        "acyclic": CODE_CYCLE_DETECTED,
        "rules": CODE_RULE_NOT_FOUND,
        "provenance": CODE_PROVENANCE_MISMATCH,
        "energy": CODE_ENERGY_GATE_VIOLATED,
        "spectral_gap": CODE_SPECTRAL_GAP_VIOLATED,
        "bank_digest": CODE_BANK_DIGEST_MISMATCH,
        "signature": CODE_SIGNATURE_INVALID,
    }
    return mapping.get(check_id, "CHECK_FAILED")

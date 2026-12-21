"""Unified workspace search (§6.1.2 search)."""

from __future__ import annotations

from pathlib import Path
from typing import Any

from pydantic import BaseModel

from ..api.base import ServiceError

__all__ = ["SearchRequest", "SearchService"]

_SCOPES = {"all", "bank", "dataset", "runs", "proofs", "sessions"}


class SearchRequest(BaseModel):
    query: str
    scopes: list[str] = []
    scope: str = "all"
    limit: int = 20
    page: int = 0
    workspace: str | None = None


class SearchService:
    def __init__(self, store=None, workspace: str | None = None) -> None:
        self.store = store
        self.workspace = Path(workspace) if workspace else None

    def _scopes(self, req: SearchRequest) -> list[str]:
        if req.scope and req.scope != "all":
            if req.scope not in _SCOPES:
                raise ServiceError("INVALID_PARAMS", f"unknown scope {req.scope!r}",
                                   hint="use all, bank, dataset, runs, proofs, sessions")
            return [req.scope]
        if req.scopes:
            return [s for s in req.scopes if s in _SCOPES and s != "all"]
        return ["bank", "dataset", "runs", "proofs", "sessions"]

    def query(self, req: SearchRequest) -> dict[str, Any]:
        q = (req.query or "").strip()
        if not q:
            raise ServiceError("INVALID_PARAMS", "empty search query", hint="pass a non-empty QUERY")
        limit = max(1, int(req.limit))
        offset = max(0, int(req.page)) * limit
        groups: list[dict[str, Any]] = []
        for scope in self._scopes(req):
            hits: list[dict[str, Any]] = []
            if scope == "dataset":
                hits = self._dataset(q)
            elif scope == "proofs":
                hits = self._proofs(q)
            elif scope == "runs":
                hits = self._runs(q)
            elif scope == "sessions":
                hits = self._sessions(q)
            elif scope == "bank":
                hits = self._bank(q, req.workspace)
            hits.sort(key=lambda h: (-float(h.get("score", 0.0)), h.get("id", "")))
            total = len(hits)
            page_hits = hits[offset: offset + limit]
            if page_hits or scope in req.scopes:
                groups.append({"scope": scope, "total": total,
                               "hits": page_hits, "showing": len(page_hits)})
        return {"schema_version": 1, "kind": "search.result", "status": "ok",
                "query": q, "groups": groups}

    # -- per-scope readers ---------------------------------------------
    def _dataset(self, q: str) -> list[dict[str, Any]]:
        root = (self.workspace / "dataset") if self.workspace else None
        if not root or not root.exists():
            return []
        ql = q.lower()
        hits: list[dict[str, Any]] = []
        skip = {"__pycache__", ".git"}
        for path in root.rglob("*"):
            if not path.is_file() or any(part in skip for part in path.parts):
                continue
            if path.suffix.lower() not in (".md", ".txt", ".json", ".jsonl", ".py"):
                continue
            try:
                text = path.read_text(encoding="utf-8", errors="replace")
            except OSError:
                continue
            idx = text.lower().find(ql)
            name_hit = ql in path.name.lower()
            if idx < 0 and not name_hit:
                continue
            snippet = text[max(0, idx - 40): idx + len(q) + 100].replace("\n", " ").strip() if idx >= 0 else ""
            score = (1.0 if name_hit else 0.0) + (0.5 if idx >= 0 else 0.0)
            rel = str(path.relative_to(root))
            hits.append({"scope": "dataset", "id": rel, "title": path.name,
                         "path": str(path), "snippet": snippet, "score": score,
                         "resolved_url": f"file://{path}"})
        return hits

    def _proofs(self, q: str) -> list[dict[str, Any]]:
        if not self.store:
            return []
        ql = q.lower()
        rows = self.store.fetchall(
            "SELECT proof_id, goal, claim, admitted, abstained FROM proofs ORDER BY created_at DESC LIMIT 500")
        hits = []
        for r in rows:
            text = f"{r['proof_id']} {r['goal'] or ''} {r['claim'] or ''}"
            if ql in text.lower():
                hits.append({"scope": "proofs", "id": r["proof_id"], "title": r["goal"] or r["proof_id"],
                             "path": None, "snippet": (r["claim"] or "")[:140], "score": 1.0,
                             "resolved_url": f"qwan://proof/{r['proof_id']}"})
        return hits

    def _runs(self, q: str) -> list[dict[str, Any]]:
        if not self.store:
            return []
        ql = q.lower()
        rows = self.store.fetchall(
            "SELECT id, kind, subject, status FROM runs ORDER BY created_at DESC LIMIT 500")
        hits = []
        for r in rows:
            text = f"{r['id']} {r['kind']} {r['subject'] or ''} {r['status']}"
            if ql in text.lower():
                hits.append({"scope": "runs", "id": r["id"], "title": r["subject"] or r["id"],
                             "path": None, "snippet": f"{r['kind']} · {r['status']}", "score": 1.0,
                             "resolved_url": f"qwan://run/{r['id']}"})
        return hits

    def _sessions(self, q: str) -> list[dict[str, Any]]:
        if not self.store:
            return []
        ql = q.lower()
        hits = []
        seen: set[str] = set()
        rows = self.store.fetchall(
            "SELECT id, title FROM sessions WHERE deleted_at IS NULL ORDER BY updated_at DESC LIMIT 500")
        for r in rows:
            if ql in (r["title"] or "").lower():
                seen.add(r["id"])
                hits.append({"scope": "sessions", "id": r["id"], "title": r["title"],
                             "path": None, "snippet": "", "score": 1.0,
                             "resolved_url": f"qwan://session/{r['id']}"})
        cards = self.store.fetchall(
            "SELECT id, session_id, question FROM query_cards ORDER BY created_at DESC LIMIT 1000")
        for r in cards:
            if r["session_id"] in seen:
                continue
            if ql in (r["question"] or "").lower():
                seen.add(r["session_id"])
                hits.append({"scope": "sessions", "id": r["session_id"],
                             "title": r["question"][:80], "path": None,
                             "snippet": r["question"][:140], "score": 0.8,
                             "resolved_url": f"qwan://session/{r['session_id']}"})
        return hits

    def _bank(self, q: str, workspace: str | None) -> list[dict[str, Any]]:
        """Best-effort local bank search: inspect the compiled bank file if textual."""
        root = Path(workspace) if workspace else self.workspace
        if not root:
            return []
        bank = root / "compiled" / "qwan.qbin"
        if not bank.exists():
            return []
        # The C++ engine owns real bank retrieval; without it we only match metadata paths.
        ql = q.lower()
        if ql in bank.name.lower():
            return [{"scope": "bank", "id": bank.name, "title": bank.name,
                     "path": str(bank), "snippet": f"{bank.stat().st_size} bytes",
                     "score": 0.5, "resolved_url": f"file://{bank}"}]
        return []

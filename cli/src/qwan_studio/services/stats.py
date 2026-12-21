"""Local analytics over persisted query cards (§6.1.2 stats)."""

from __future__ import annotations

import json
from collections import Counter, defaultdict
from datetime import datetime, timedelta, timezone
from typing import Any

from pydantic import BaseModel

from ..api.base import ServiceError

__all__ = ["StatsRequest", "StatsService"]

_WINDOWS = {"7d": 7, "30d": 30, "90d": 90}


class StatsRequest(BaseModel):
    since: str = "7d"
    by: str = "reason"
    bank: str | None = None
    no_text: bool = False


class StatsService:
    def __init__(self, store) -> None:
        self.store = store

    def run(self, req: StatsRequest) -> dict[str, Any]:
        if req.since not in _WINDOWS and req.since != "all":
            raise ServiceError("INVALID_PARAMS", f"unknown window {req.since!r}",
                               hint="use 7d, 30d, 90d, or all")
        sql = ("SELECT id, question, status, reason_code, bank_digest, timing_json, created_at "
               "FROM query_cards")
        params: list[Any] = []
        clauses: list[str] = []
        if req.since != "all":
            cutoff = (datetime.now(timezone.utc)
                      - timedelta(days=_WINDOWS[req.since])).strftime("%Y-%m-%dT%H:%M:%S.000Z")
            clauses.append("created_at >= ?")
            params.append(cutoff)
        if req.bank:
            clauses.append("bank_digest = ?")
            params.append(req.bank)
        if clauses:
            sql += " WHERE " + " AND ".join(clauses)
        sql += " ORDER BY created_at ASC"
        rows = [dict(r) for r in self.store.fetchall(sql, tuple(params))] if self.store else []

        totals = {"total": len(rows), "certified": 0, "abstained": 0,
                  "error": 0, "cancelled": 0, "pending": 0}
        reasons: Counter[str] = Counter()
        gates: Counter[str] = Counter()
        days: dict[str, dict[str, int]] = defaultdict(lambda: {"total": 0, "certified": 0, "abstained": 0})
        clusters: dict[str, list[dict[str, Any]]] = defaultdict(list)

        for row in rows:
            status = row.get("status") or "pending"
            if status in totals:
                totals[status] += 1
            else:
                totals["pending"] += 1
            reason = row.get("reason_code") or ("certified" if status == "certified" else "unknown")
            reasons[reason] += 1
            gate = reason if status != "certified" else "admission"
            gates[gate] += 1
            day = (row.get("created_at") or "")[:10]
            if day:
                days[day]["total"] += 1
                if status in ("certified", "abstained"):
                    days[day][status] += 1
            cluster_key = "all"
            if req.by == "cluster":
                words = [w.lower() for w in (row.get("question") or "").split()
                         if len(w) > 3][:3]
                cluster_key = " ".join(words) or "uncategorized"
            clusters[cluster_key].append({
                "id": row.get("id"),
                "question": None if req.no_text else row.get("question"),
                "status": status,
                "reason_code": row.get("reason_code"),
            })

        total = totals["total"]
        totals["abstention_rate"] = round(totals["abstained"] / total, 4) if total else 0.0
        by_reason = [{"reason": k, "count": v,
                      "rate": round(v / total, 4) if total else 0.0}
                     for k, v in sorted(reasons.items(), key=lambda kv: (-kv[1], kv[0]))]
        by_gate = [{"gate": k, "count": v,
                    "rate": round(v / total, 4) if total else 0.0}
                   for k, v in sorted(gates.items(), key=lambda kv: (-kv[1], kv[0]))]
        day_rows = [{"day": d, **counts} for d, counts in sorted(days.items())]
        cluster_rows = [{"cluster": k, "count": len(v), "items": v[:5]}
                        for k, v in sorted(clusters.items(), key=lambda kv: (-len(kv[1]), kv[0]))]

        return {
            "schema_version": 1,
            "kind": "stats.result",
            "status": "ok",
            "window": req.since,
            "totals": totals,
            "by_reason": by_reason,
            "by_gate": by_gate,
            "clusters": cluster_rows if req.by == "cluster" else [],
            "days": day_rows if req.by == "day" else [],
        }

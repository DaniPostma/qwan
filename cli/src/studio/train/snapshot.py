"""Training snapshot export (JSON) and replay helpers."""

from __future__ import annotations

import json
import os
import tempfile
from typing import Any, Mapping

from .models import (
    CheckpointInfo,
    LogEntry,
    MetricPoint,
    MetricSeries,
    TrainRunState,
    TrainStoreState,
    _json_number,
)
from .util import dumps_strict, json_safe, now_iso

SNAPSHOT_SCHEMA = "qwan.studio.train.snapshot.v1"


def _get_state(store_or_state: Any) -> TrainStoreState:
    if isinstance(store_or_state, TrainStoreState):
        return store_or_state
    get_state = getattr(store_or_state, "get_state", None)
    if callable(get_state):
        return get_state()
    state = getattr(store_or_state, "state", None)
    if isinstance(state, TrainStoreState):
        return state
    raise TypeError("expected a RunStore, TrainStoreState, or snapshot mapping")


def _downsample_points(points: list[MetricPoint], max_points: int) -> list[MetricPoint]:
    if max_points <= 0 or len(points) <= max_points:
        return list(points)
    if max_points == 1:
        return [points[-1]]
    out: list[MetricPoint] = []
    span = len(points) - 1
    last_idx = -1
    for i in range(max_points):
        idx = int(round(i * span / (max_points - 1)))
        if idx == last_idx:
            continue
        out.append(points[idx])
        last_idx = idx
    return out


def run_snapshot(
    run: TrainRunState,
    *,
    max_points: int = 2000,
    max_logs: int = 500,
    include_series: bool = True,
    include_logs: bool = True,
) -> dict[str, Any]:
    payload: dict[str, Any] = {
        "id": run.id,
        "name": run.name,
        "description": run.description,
        "status": run.status,
        "is_demo": run.is_demo,
        "source": run.source,
        "config": run.config.to_dict(),
        "summary": run.summary.to_dict(),
        "started_at": run.started_at,
        "updated_at": run.updated_at,
        "error": run.error,
        "selected_checkpoint_id": run.selected_checkpoint_id,
        "compare_checkpoint_ids": list(run.compare_checkpoint_ids),
        "checkpoints": [cp.to_dict() for cp in run.checkpoints],
        "sparkline": [_json_number(v) for v in run.sparkline],
    }
    if include_series:
        series_payload: list[dict[str, Any]] = []
        for series in run.series:
            pts = _downsample_points(series.points, max_points)
            series_payload.append(
                {
                    "id": series.id,
                    "label": series.label,
                    "kind": series.kind,
                    "split": series.split,
                    "color": series.color,
                    "points": [p.to_dict() for p in pts],
                    "total_points": len(series.points),
                    "downsampled": len(pts) != len(series.points),
                }
            )
        payload["series"] = series_payload
    if include_logs:
        logs = run.logs[-max_logs:] if max_logs > 0 else []
        payload["logs"] = [entry.to_dict() for entry in logs]
        payload["total_logs"] = len(run.logs)
    return payload


def build_snapshot(
    store_or_state: Any,
    *,
    generated_at: str | None = None,
    max_points: int = 2000,
    max_logs: int = 500,
    include_series: bool = True,
    include_logs: bool = True,
    extra: Mapping[str, Any] | None = None,
) -> dict[str, Any]:
    state = _get_state(store_or_state)
    payload: dict[str, Any] = {
        "schema": SNAPSHOT_SCHEMA,
        "generated_at": generated_at or now_iso(),
        "revision": state.revision,
        "selected_run_id": state.selected_run_id,
        "demo_mode": state.demo_mode,
        "bridge_connected": state.bridge_connected,
        "notice": state.notice,
        "runs": [
            run_snapshot(
                run,
                max_points=max_points,
                max_logs=max_logs,
                include_series=include_series,
                include_logs=include_logs,
            )
            for run in state.runs
        ],
    }
    if extra:
        payload["extra"] = json_safe(dict(extra))
    return payload


def write_snapshot(payload: Mapping[str, Any], path: str) -> str:
    """Atomically write a snapshot JSON file, creating parent directories."""
    target = os.path.abspath(os.path.expanduser(path))
    directory = os.path.dirname(target) or "."
    os.makedirs(directory, exist_ok=True)
    serialized = dumps_strict(dict(payload), indent=2) + "\n"
    fd, temp_path = tempfile.mkstemp(prefix=".qwan-train-snapshot-", suffix=".tmp", dir=directory, text=True)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as handle:
            handle.write(serialized)
            handle.flush()
            os.fsync(handle.fileno())
        os.replace(temp_path, target)
    except Exception:
        try:
            os.unlink(temp_path)
        except OSError:
            pass
        raise
    return target


def export_snapshot(
    store_or_state: Any,
    path: str | None = None,
    *,
    max_points: int = 2000,
    max_logs: int = 500,
    include_series: bool = True,
    include_logs: bool = True,
) -> dict[str, Any]:
    """Build a snapshot and optionally write it to ``path``.

    Returns the snapshot payload; when written, ``payload["_export_path"]``
    is not injected (use the return of :func:`write_snapshot` for the path).
    """
    payload = build_snapshot(
        store_or_state,
        max_points=max_points,
        max_logs=max_logs,
        include_series=include_series,
        include_logs=include_logs,
    )
    if path:
        write_snapshot(payload, path)
    return payload


def parse_snapshot(text_or_mapping: str | Mapping[str, Any]) -> dict[str, Any]:
    if isinstance(text_or_mapping, str):
        try:
            data = json.loads(text_or_mapping)
        except json.JSONDecodeError as exc:
            raise ValueError(f"invalid snapshot JSON: {exc}") from exc
    else:
        data = dict(text_or_mapping)
    schema = data.get("schema")
    if schema != SNAPSHOT_SCHEMA:
        raise ValueError(f"unsupported snapshot schema: {schema!r}")
    if not isinstance(data.get("runs"), list):
        raise ValueError("snapshot is missing a runs list")
    return data


def snapshot_to_state(data: Mapping[str, Any]) -> TrainStoreState:
    """Reconstruct a TrainStoreState from a snapshot payload (for replay)."""
    payload = parse_snapshot(data)
    runs: list[TrainRunState] = []
    for raw in payload.get("runs", []):
        if not isinstance(raw, Mapping):
            continue
        run = TrainRunState(
            id=str(raw.get("id", "")),
            name=str(raw.get("name", raw.get("id", "run"))),
            description=str(raw.get("description", "")),
            status=str(raw.get("status", "queued")),
            config=TrainRunState.from_dict(raw).config,
            summary=TrainRunState.from_dict(raw).summary,
            series=[
                MetricSeries(
                    id=str(s.get("id", "")),
                    label=str(s.get("label", "")),
                    kind=str(s.get("kind", "custom")),
                    split=s.get("split"),
                    color=s.get("color"),
                    points=[MetricPoint.from_dict(p) for p in s.get("points", []) if isinstance(p, Mapping)],
                )
                for s in raw.get("series", [])
                if isinstance(s, Mapping)
            ],
            checkpoints=[CheckpointInfo.from_dict(c) for c in raw.get("checkpoints", []) if isinstance(c, Mapping)],
            selected_checkpoint_id=raw.get("selected_checkpoint_id"),
            compare_checkpoint_ids=[str(c) for c in raw.get("compare_checkpoint_ids", []) or []],
            started_at=int(raw.get("started_at", 0) or 0),
            updated_at=int(raw.get("updated_at", 0) or 0),
            error=raw.get("error"),
            is_demo=bool(raw.get("is_demo", False)),
            source=str(raw.get("source", "import")),
            logs=[LogEntry.from_dict(e) for e in raw.get("logs", []) if isinstance(e, Mapping)],
            sparkline=[float(v) for v in raw.get("sparkline", []) or [] if isinstance(v, (int, float))],
        )
        runs.append(run)
    return TrainStoreState(
        runs=runs,
        selected_run_id=payload.get("selected_run_id"),
        demo_mode=bool(payload.get("demo_mode", False)),
        bridge_connected=bool(payload.get("bridge_connected", False)),
        notice=payload.get("notice"),
        revision=int(payload.get("revision", 0) or 0),
    )


def snapshot_to_text(payload: Mapping[str, Any], width: int = 100) -> str:
    """Compact human-readable summary of a snapshot payload."""
    from .render import render_text_dashboard

    state = snapshot_to_state(payload)
    from rich.console import Console

    console = Console(width=max(40, width), force_terminal=False, color_system=None, record=True)
    console.print(render_text_dashboard(state, width=width, chart_height=8, include_charts=False))
    return console.export_text().rstrip() + "\n"

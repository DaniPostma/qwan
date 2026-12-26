"""Checkpoint metadata discovery, resume resolution, and run history I/O."""

from __future__ import annotations

import json
import os
import re
import threading
import time
import uuid
from dataclasses import dataclass, field
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Dict, Iterable, Iterator, List, Optional, Tuple

from .errors import NotFoundError
from .log_parser import TrainEvent

CHECKPOINT_EXTENSIONS = (".qbin", ".ckpt", ".checkpoint", ".chk", ".bin")
HISTORY_FILENAMES = ("history.jsonl", "metrics.jsonl", "events.jsonl", "log.jsonl")
HISTORY_JSON_FILENAMES = ("training_history.json", "history.json")
SIDECAR_SUFFIXES = (".json", ".meta.json", ".metadata.json")

_STEP_RE = re.compile(r"(?:^|[_\-.])step[_-]?(\d+)(?:$|[_\-.])", re.IGNORECASE)
_EPOCH_RE = re.compile(r"(?:^|[_\-.])epoch[_-]?(\d+)(?:$|[_\-.])", re.IGNORECASE)
_LOSS_RE = re.compile(r"(?:^|[_\-.])loss[_-]?(\d+(?:\.\d+)?)", re.IGNORECASE)


@dataclass
class CheckpointInfo:
    path: str
    name: str
    kind: str = "unknown"
    step: Optional[int] = None
    epoch: Optional[int] = None
    loss: Optional[float] = None
    eval_loss: Optional[float] = None
    lr: Optional[float] = None
    size_bytes: Optional[int] = None
    modified_at: Optional[str] = None
    modified_ts: float = 0.0
    metadata: Dict[str, Any] = field(default_factory=dict)
    metadata_source: Optional[str] = None
    valid: bool = True
    error: Optional[str] = None

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "path": self.path,
            "name": self.name,
            "kind": self.kind,
            "step": self.step,
            "epoch": self.epoch,
            "loss": self.loss,
            "eval_loss": self.eval_loss,
            "lr": self.lr,
            "size_bytes": self.size_bytes,
            "modified_at": self.modified_at,
            "valid": self.valid,
        }
        if self.metadata:
            out["metadata"] = dict(self.metadata)
        if self.metadata_source:
            out["metadata_source"] = self.metadata_source
        if self.error:
            out["error"] = self.error
        return out

    def sort_key(self) -> Tuple[int, int, float, str]:
        return (
            self.step if self.step is not None else -1,
            self.epoch if self.epoch is not None else -1,
            self.modified_ts,
            self.path,
        )


def _iso_from_ts(ts: float) -> str:
    return datetime.fromtimestamp(ts, tz=timezone.utc).isoformat().replace("+00:00", "Z")


def _sidecar_candidates(path: Path) -> List[Path]:
    out: List[Path] = []
    for suffix in SIDECAR_SUFFIXES:
        out.append(path.with_name(path.name + suffix))
        out.append(path.with_suffix(suffix))
    # Dedupe while preserving order; drop duplicates of the checkpoint itself.
    seen = set()
    result: List[Path] = []
    for cand in out:
        if cand == path or str(cand) in seen:
            continue
        seen.add(str(cand))
        result.append(cand)
    return result


def load_checkpoint_metadata(path: Path) -> Tuple[Dict[str, Any], Optional[str], Optional[str]]:
    """Load a JSON sidecar for a checkpoint.

    Returns ``(metadata, source_path, error)``.  Missing sidecars are not an
    error (filename/stat metadata is still used).
    """

    for candidate in _sidecar_candidates(path):
        if not candidate.is_file():
            continue
        try:
            raw = candidate.read_text(encoding="utf-8")
            data = json.loads(raw)
        except (OSError, ValueError) as exc:
            return {}, str(candidate), f"invalid sidecar {candidate.name}: {exc}"
        if not isinstance(data, dict):
            return {}, str(candidate), f"sidecar {candidate.name} must contain a JSON object"
        return data, str(candidate), None
    return {}, None, None


def _infer_from_name(path: Path) -> Tuple[str, Optional[int], Optional[int], Optional[float]]:
    name = path.stem.lower()
    step: Optional[int] = None
    epoch: Optional[int] = None
    loss: Optional[float] = None
    m = _STEP_RE.search(name)
    if m:
        step = int(m.group(1))
    m = _EPOCH_RE.search(name)
    if m:
        epoch = int(m.group(1))
    m = _LOSS_RE.search(name)
    if m:
        try:
            loss = float(m.group(1))
        except ValueError:
            loss = None
    kind = "unknown"
    if any(tok in name for tok in ("latest", "last")):
        kind = "latest"
    elif "best" in name:
        kind = "best"
    elif "final" in name:
        kind = "final"
    elif step is not None:
        kind = "step"
    elif epoch is not None:
        kind = "epoch"
    elif "resume" in name:
        kind = "resume"
    return kind, step, epoch, loss


def _coerce_int(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            f = float(value)
        except (TypeError, ValueError):
            return None
        return int(f) if f.is_integer() else None


def _coerce_float(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return float(value)
    except (TypeError, ValueError):
        return None


def read_checkpoint_info(path: Path) -> CheckpointInfo:
    """Build metadata for one checkpoint file or directory."""

    stat_error: Optional[str] = None
    try:
        stat = path.stat()
        size = stat.st_size if path.is_file() else None
        mtime = stat.st_mtime
    except OSError as exc:
        size = None
        mtime = 0.0
        stat_error = str(exc)

    kind, step, epoch, loss = _infer_from_name(path)
    info = CheckpointInfo(
        path=str(path),
        name=path.name,
        kind=kind,
        step=step,
        epoch=epoch,
        loss=loss,
        size_bytes=size,
        modified_ts=mtime,
        modified_at=_iso_from_ts(mtime) if mtime else None,
        valid=stat_error is None,
        error=stat_error,
    )
    if path.is_dir():
        meta_file = path / "metadata.json"
        if meta_file.is_file():
            meta, source, err = load_checkpoint_metadata(meta_file.with_suffix(""))
            if not meta:
                # metadata.json itself has no checkpoint suffix; read directly.
                try:
                    loaded = json.loads(meta_file.read_text(encoding="utf-8"))
                    meta = loaded if isinstance(loaded, dict) else {}
                    source = str(meta_file)
                    err = None if isinstance(loaded, dict) else "metadata.json must be an object"
                except (OSError, ValueError) as exc:
                    meta, source, err = {}, str(meta_file), str(exc)
            info.metadata = meta
            info.metadata_source = source
            if err:
                info.valid = False
                info.error = err
            if meta:
                nested = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else {}
                merged = {**nested, **meta}
                parsed_step = _coerce_int(merged.get("step", merged.get("global_step")))
                if parsed_step is not None:
                    info.step = parsed_step
                parsed_epoch = _coerce_int(merged.get("epoch"))
                if parsed_epoch is not None:
                    info.epoch = parsed_epoch
                parsed_loss = _coerce_float(merged.get("loss", merged.get("train_loss")))
                if parsed_loss is not None:
                    info.loss = parsed_loss
                info.eval_loss = _coerce_float(merged.get("eval_loss", merged.get("val_loss")))
                info.lr = _coerce_float(merged.get("lr", merged.get("learning_rate")))
                explicit_kind = merged.get("kind") or merged.get("checkpoint_kind")
                if isinstance(explicit_kind, str) and explicit_kind.strip():
                    info.kind = explicit_kind.strip().lower()
        return info

    meta, source, err = load_checkpoint_metadata(path)
    if err:
        info.valid = False
        info.error = err
    if meta:
        info.metadata = dict(meta)
        info.metadata_source = source
        nested = meta.get("metadata") if isinstance(meta.get("metadata"), dict) else {}
        merged = {**nested, **meta}
        info.step = _coerce_int(merged.get("step", merged.get("global_step")))
        if info.step is None:
            info.step = step
        info.epoch = _coerce_int(merged.get("epoch"))
        if info.epoch is None:
            info.epoch = epoch
        raw_loss = merged.get("loss", merged.get("train_loss"))
        info.loss = _coerce_float(raw_loss)
        if info.loss is None:
            info.loss = loss
        info.eval_loss = _coerce_float(merged.get("eval_loss", merged.get("val_loss")))
        info.lr = _coerce_float(merged.get("lr", merged.get("learning_rate")))
        explicit_kind = merged.get("kind") or merged.get("checkpoint_kind")
        if isinstance(explicit_kind, str) and explicit_kind.strip():
            info.kind = explicit_kind.strip().lower()
    return info


def is_checkpoint_path(path: Path, root: Optional[Path] = None) -> bool:
    if not path.is_file():
        return False
    if path.name.endswith(".json") or path.name.endswith(".jsonl"):
        return False
    suffix = path.suffix.lower()
    if suffix in CHECKPOINT_EXTENSIONS:
        return True
    if root is not None:
        for side in (".json", ".meta.json", ".metadata.json"):
            if (path.parent / (path.name + side)).is_file() or path.with_suffix(side).is_file():
                return True
    return False


def discover_checkpoints(checkpoint_dir: Path | str, *, include_invalid: bool = True) -> List[CheckpointInfo]:
    """Discover checkpoint files under a directory, sorted oldest -> newest."""

    root = Path(checkpoint_dir).expanduser()
    if not root.exists() or not root.is_dir():
        return []
    candidates: List[Path] = []
    seen = set()
    try:
        entries = sorted(root.rglob("*"))
    except OSError:
        return []
    for path in entries:
        is_meta_dir = path.is_dir() and (path / "metadata.json").is_file()
        if not is_meta_dir and not is_checkpoint_path(path, root):
            continue
        key = str(path)
        if key in seen:
            continue
        seen.add(key)
        candidates.append(path)
    infos = [read_checkpoint_info(p) for p in candidates]
    if not include_invalid:
        infos = [i for i in infos if i.valid]
    infos.sort(key=lambda i: i.sort_key())
    return infos


def latest_checkpoint(checkpoint_dir: Path | str, *, include_invalid: bool = False) -> Optional[CheckpointInfo]:
    infos = discover_checkpoints(checkpoint_dir, include_invalid=include_invalid)
    if not infos:
        return None
    return infos[-1]


def resolve_resume(value: Optional[str], checkpoint_dir: Path | str) -> Optional[str]:
    """Resolve ``--resume`` (explicit path, name, or 'latest') to a file path."""

    if value is None:
        return None
    text = str(value).strip()
    if not text:
        return None
    lowered = text.lower()
    if lowered in ("none", "null", "false", "0"):
        return None
    root = Path(checkpoint_dir).expanduser()
    if lowered in ("latest", "auto", "true", "1", "last"):
        latest = latest_checkpoint(root)
        if latest is None:
            raise NotFoundError(
                f"no checkpoints found in {root} to resume from",
                details={"checkpoint_dir": str(root)},
            )
        return latest.path
    path = Path(text).expanduser()
    if path.exists():
        return str(path)
    candidate = root / text
    if candidate.exists():
        return str(candidate)
    # Also allow matching by checkpoint name anywhere under checkpoint_dir.
    if root.is_dir():
        for info in reversed(discover_checkpoints(root)):
            if info.name == text:
                return info.path
    raise NotFoundError(
        f"resume checkpoint not found: {text}",
        details={"resume": text, "checkpoint_dir": str(root)},
    )


def discover_history(checkpoint_dir: Path | str) -> List[Dict[str, Any]]:
    """Read persisted training history records from a checkpoint directory."""

    root = Path(checkpoint_dir).expanduser()
    if not root.exists() or not root.is_dir():
        return []
    records: List[Dict[str, Any]] = []
    seen_files = set()
    for name in HISTORY_FILENAMES:
        path = root / name
        if not path.is_file():
            continue
        seen_files.add(path)
        try:
            with path.open("r", encoding="utf-8", errors="replace") as handle:
                for lineno, line in enumerate(handle, start=1):
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        obj = json.loads(line)
                    except ValueError:
                        continue
                    if isinstance(obj, dict):
                        obj.setdefault("_source", name)
                        records.append(obj)
        except OSError:
            continue
    for name in HISTORY_JSON_FILENAMES:
        path = root / name
        if not path.is_file():
            continue
        seen_files.add(path)
        try:
            obj = json.loads(path.read_text(encoding="utf-8", errors="replace"))
        except (OSError, ValueError):
            continue
        items: Iterable[Any]
        if isinstance(obj, list):
            items = obj
        elif isinstance(obj, dict) and isinstance(obj.get("records"), list):
            items = obj["records"]
        elif isinstance(obj, dict) and isinstance(obj.get("events"), list):
            items = obj["events"]
        else:
            items = [obj]
        for item in items:
            if isinstance(item, dict):
                item.setdefault("_source", name)
                records.append(item)
    # Per-run metadata snapshots (runs/*.json) are useful history metadata.
    runs_dir = root / "runs"
    if runs_dir.is_dir():
        try:
            for path in sorted(runs_dir.glob("*.json")):
                try:
                    obj = json.loads(path.read_text(encoding="utf-8", errors="replace"))
                except (OSError, ValueError):
                    continue
                if isinstance(obj, dict):
                    obj.setdefault("_source", f"runs/{path.name}")
                    records.append(obj)
        except OSError:
            pass
    def _ts(record: Dict[str, Any]) -> float:
        value = record.get("timestamp")
        try:
            return float(value) if value is not None else 0.0
        except (TypeError, ValueError):
            return 0.0

    records.sort(key=_ts)
    return records


def history_events(checkpoint_dir: Path | str) -> List[TrainEvent]:
    """Convert discovered history records into ``TrainEvent`` objects."""

    events: List[TrainEvent] = []
    for record in discover_history(checkpoint_dir):
        kind = str(record.get("kind") or record.get("type") or "log").lower()
        if kind in ("run_start", "run_end", "run_meta", "metadata"):
            continue
        event = TrainEvent(kind="log")
        event.kind = kind
        event.step = _coerce_int(record.get("step"))
        event.epoch = _coerce_int(record.get("epoch"))
        event.loss = _coerce_float(record.get("loss"))
        event.eval_loss = _coerce_float(record.get("eval_loss"))
        event.lr = _coerce_float(record.get("lr"))
        event.grad_norm = _coerce_float(record.get("grad_norm"))
        event.tokens_per_sec = _coerce_float(record.get("tokens_per_sec"))
        event.valid_tokens = _coerce_int(record.get("valid_tokens"))
        event.elapsed = _coerce_float(record.get("elapsed"))
        event.eta = _coerce_float(record.get("eta"))
        event.checkpoint = record.get("checkpoint")
        event.checkpoint_kind = record.get("checkpoint_kind")
        event.message = record.get("message")
        ts = _coerce_float(record.get("timestamp"))
        if ts is not None:
            event.timestamp = ts
        events.append(event)
    return events


class RunHistoryWriter:
    """Append-only JSONL history/metadata writer for one training run.

    The writer never raises on I/O failures; it records the failure in
    ``errors`` so training can continue even if the checkpoint volume is
    read-only.  Each record carries ``run_id`` and a wall-clock timestamp.
    """

    def __init__(
        self,
        checkpoint_dir: Path | str,
        *,
        run_id: Optional[str] = None,
        enabled: bool = True,
        filename: str = "history.jsonl",
    ) -> None:
        self.checkpoint_dir = Path(checkpoint_dir).expanduser()
        self.run_id = run_id or make_run_id()
        self.enabled = enabled
        self.filename = filename
        self.path = self.checkpoint_dir / filename
        self.errors: List[str] = []
        self._lock = threading.Lock()
        self._handle: Optional[Any] = None
        self._started = False
        self.records_written = 0

    def _open(self) -> bool:
        if self._handle is not None:
            return True
        if not self.enabled:
            return False
        try:
            self.checkpoint_dir.mkdir(parents=True, exist_ok=True)
            self._handle = self.path.open("a", encoding="utf-8")
            return True
        except OSError as exc:
            self.errors.append(f"cannot open history file {self.path}: {exc}")
            self.enabled = False
            return False

    def _write(self, record: Dict[str, Any]) -> None:
        if not self.enabled:
            return
        with self._lock:
            if not self._open():
                return
            assert self._handle is not None
            try:
                self._handle.write(json.dumps(record, sort_keys=True, ensure_ascii=False) + "\n")
                self._handle.flush()
                self.records_written += 1
            except OSError as exc:
                self.errors.append(f"cannot write history record: {exc}")
                self.enabled = False
                try:
                    self._handle.close()
                except OSError:
                    pass
                self._handle = None

    def record_run_start(self, config: Any, *, argv: Optional[List[str]] = None) -> None:
        self._started = True
        record = {
            "kind": "run_start",
            "type": "run_start",
            "run_id": self.run_id,
            "timestamp": time.time(),
            "argv": list(argv or []),
            "config": config.to_dict() if hasattr(config, "to_dict") else config,
        }
        self._write(record)

    def record_event(self, event: TrainEvent) -> None:
        record = event.to_dict()
        record["run_id"] = self.run_id
        record.setdefault("timestamp", time.time())
        self._write(record)

    def record_run_end(
        self,
        *,
        exit_code: int,
        status: str,
        elapsed: Optional[float] = None,
        message: Optional[str] = None,
        final_step: Optional[int] = None,
        final_epoch: Optional[int] = None,
        checkpoint: Optional[str] = None,
    ) -> None:
        record: Dict[str, Any] = {
            "kind": "run_end",
            "type": "run_end",
            "run_id": self.run_id,
            "timestamp": time.time(),
            "exit_code": int(exit_code),
            "status": status,
        }
        if elapsed is not None:
            record["elapsed"] = elapsed
        if message:
            record["message"] = message
        if final_step is not None:
            record["step"] = final_step
        if final_epoch is not None:
            record["epoch"] = final_epoch
        if checkpoint:
            record["checkpoint"] = checkpoint
        self._write(record)

    def close(self) -> None:
        with self._lock:
            if self._handle is not None:
                try:
                    self._handle.close()
                except OSError as exc:
                    self.errors.append(f"cannot close history file: {exc}")
                finally:
                    self._handle = None

    def __enter__(self) -> "RunHistoryWriter":
        return self

    def __exit__(self, exc_type: Any, exc: Any, tb: Any) -> None:
        self.close()


def make_run_id() -> str:
    stamp = datetime.now(timezone.utc).strftime("%Y%m%d-%H%M%S")
    return f"train-{stamp}-{uuid.uuid4().hex[:8]}"

"""Parser for native ``qwan-train`` output (human lines and JSONL events).

The parser is intentionally tolerant: unknown lines become ``raw`` events and
partial key=value lines are still surfaced to the renderer.  It accepts both
the compact human log format emitted by the reference C++ runner and the JSONL
shape used for machine integration/TUI bridging.
"""

from __future__ import annotations

import json
import re
import time
from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Optional

_ANSI_RE = re.compile(r"\x1b\[[0-?]*[ -/]*[@-~]")
_KV_RE = re.compile(r"""([A-Za-z_][A-Za-z0-9_./-]*)\s*=\s*("[^"]*"|'[^']*'|[^\s,;]+)""")
_BRACKET_PREFIX_RE = re.compile(r"^\s*\[([A-Za-z][A-Za-z0-9_.-]*)\]\s*")
_TRAIN_PREFIX_RE = re.compile(r"^\s*(train|training|step)\b[: ]", re.IGNORECASE)
_EVAL_PREFIX_RE = re.compile(r"^\s*(eval|validation|val)\b[: ]", re.IGNORECASE)
_CKPT_PREFIX_RE = re.compile(r"^\s*(checkpoint|ckpt|saved)\b[: ]", re.IGNORECASE)
_ERROR_PREFIX_RE = re.compile(r"^\s*(error|fatal|panic|exception)\b[: ]?", re.IGNORECASE)
_STATUS_PREFIX_RE = re.compile(r"^\s*(status|info|qwan-train)\b[: ]", re.IGNORECASE)


def strip_ansi(text: str) -> str:
    return _ANSI_RE.sub("", text)


def _float_or_none(value: Any) -> Optional[float]:
    if value is None or isinstance(value, bool):
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if number != number:  # NaN
        return None
    return number


def _int_or_none(value: Any) -> Optional[int]:
    if value is None or isinstance(value, bool):
        return None
    try:
        return int(value)
    except (TypeError, ValueError):
        try:
            number = float(value)
        except (TypeError, ValueError):
            return None
        if number.is_integer():
            return int(number)
    return None


_KEY_ALIASES = {
    "train_loss": "loss",
    "loss": "loss",
    "eval_loss": "eval_loss",
    "val_loss": "eval_loss",
    "validation_loss": "eval_loss",
    "lr": "lr",
    "learning_rate": "lr",
    "step": "step",
    "global_step": "step",
    "epoch": "epoch",
    "epochs": "epochs",
    "grad_norm": "grad_norm",
    "gradnorm": "grad_norm",
    "gnorm": "grad_norm",
    "tokens_per_sec": "tokens_per_sec",
    "tok_per_sec": "tokens_per_sec",
    "tok/s": "tokens_per_sec",
    "tokens/s": "tokens_per_sec",
    "tps": "tokens_per_sec",
    "valid_tokens": "valid_tokens",
    "tokens": "valid_tokens",
    "elapsed": "elapsed",
    "elapsed_s": "elapsed",
    "eta": "eta",
    "eta_s": "eta",
    "path": "checkpoint",
    "checkpoint": "checkpoint",
    "ckpt": "checkpoint",
    "checkpoint_path": "checkpoint",
    "kind": "checkpoint_kind",
    "message": "message",
    "msg": "message",
    "objective": "objective",
    "precision": "precision",
    "device": "device",
    "seed": "seed",
    "micro_batches": "micro_batches",
    "micro_steps": "micro_steps",
    "grad_accum": "grad_accum",
}


@dataclass
class TrainEvent:
    """A normalised event parsed from training output."""

    kind: str
    line: Optional[str] = None
    step: Optional[int] = None
    epoch: Optional[int] = None
    loss: Optional[float] = None
    eval_loss: Optional[float] = None
    lr: Optional[float] = None
    grad_norm: Optional[float] = None
    tokens_per_sec: Optional[float] = None
    valid_tokens: Optional[int] = None
    elapsed: Optional[float] = None
    eta: Optional[float] = None
    checkpoint: Optional[str] = None
    checkpoint_kind: Optional[str] = None
    message: Optional[str] = None
    timestamp: float = field(default_factory=time.time)
    data: Dict[str, Any] = field(default_factory=dict)
    stream: str = "stdout"

    def is_metric(self) -> bool:
        return self.kind in ("train", "eval", "metric") and (
            self.loss is not None or self.eval_loss is not None
        )

    def to_dict(self, *, include_stream: bool = False) -> Dict[str, Any]:
        out: Dict[str, Any] = {"kind": self.kind, "timestamp": self.timestamp}
        for name in (
            "step",
            "epoch",
            "loss",
            "eval_loss",
            "lr",
            "grad_norm",
            "tokens_per_sec",
            "valid_tokens",
            "elapsed",
            "eta",
            "checkpoint",
            "checkpoint_kind",
            "message",
            "line",
        ):
            value = getattr(self, name)
            if value is not None:
                out[name] = value
        if self.data:
            out["data"] = dict(self.data)
        if include_stream:
            out["stream"] = self.stream
        return out

    @classmethod
    def from_dict(cls, payload: Dict[str, Any], *, stream: str = "stdout") -> "TrainEvent":
        kind = str(payload.get("kind") or payload.get("type") or "log").lower()
        if kind.startswith("train."):
            kind = kind.split(".", 1)[1]
        mapping = {
            "step": _int_or_none(payload.get("step")),
            "epoch": _int_or_none(payload.get("epoch")),
            "loss": _float_or_none(
                payload.get("loss", payload.get("train_loss", payload.get("value")))
            ),
            "eval_loss": _float_or_none(payload.get("eval_loss", payload.get("val_loss"))),
            "lr": _float_or_none(payload.get("lr", payload.get("learning_rate"))),
            "grad_norm": _float_or_none(payload.get("grad_norm")),
            "tokens_per_sec": _float_or_none(
                payload.get("tokens_per_sec", payload.get("tok_per_sec", payload.get("tps")))
            ),
            "valid_tokens": _int_or_none(payload.get("valid_tokens", payload.get("tokens"))),
            "elapsed": _float_or_none(payload.get("elapsed")),
            "eta": _float_or_none(payload.get("eta")),
            "checkpoint": payload.get("checkpoint", payload.get("path")),
            "checkpoint_kind": payload.get("checkpoint_kind", payload.get("kind_detail")),
            "message": payload.get("message", payload.get("msg")),
            "line": payload.get("line"),
        }
        known = {
            "kind",
            "type",
            "event",
            "event_type",
            "timestamp",
            "stream",
            "step",
            "epoch",
            "loss",
            "train_loss",
            "value",
            "eval_loss",
            "val_loss",
            "lr",
            "learning_rate",
            "grad_norm",
            "tokens_per_sec",
            "tok_per_sec",
            "tps",
            "valid_tokens",
            "tokens",
            "elapsed",
            "eta",
            "checkpoint",
            "path",
            "checkpoint_kind",
            "kind_detail",
            "message",
            "msg",
            "line",
        }
        extra = {k: v for k, v in payload.items() if k not in known}
        ts = _float_or_none(payload.get("timestamp"))
        event = cls(
            kind=kind,
            timestamp=ts if ts is not None else time.time(),
            data=extra,
            stream=stream,
            **mapping,
        )
        return event


_KIND_MAP = {
    "train": "train",
    "training": "train",
    "step": "train",
    "metric": "train",
    "metrics": "train",
    "loss": "train",
    "train.metric": "train",
    "eval": "eval",
    "validation": "eval",
    "val": "eval",
    "evaluate": "eval",
    "checkpoint": "checkpoint",
    "ckpt": "checkpoint",
    "checkpoint.saved": "checkpoint",
    "save_checkpoint": "checkpoint",
    "status": "status",
    "state": "status",
    "start": "status",
    "started": "status",
    "info": "status",
    "done": "status",
    "complete": "status",
    "completed": "status",
    "finish": "status",
    "finished": "status",
    "error": "error",
    "fatal": "error",
    "exception": "error",
    "log": "log",
    "warn": "log",
    "warning": "log",
    "progress": "progress",
    "raw": "raw",
}


def _normalise_kind(value: str) -> str:
    key = value.strip().lower()
    if key in _KIND_MAP:
        return _KIND_MAP[key]
    if key.startswith("train."):
        tail = key.split(".", 1)[1]
        if tail in _KIND_MAP:
            return _KIND_MAP[tail]
    if key in ("checkpoint", "ckpt"):
        return "checkpoint"
    return "log"


def _parse_json_line(line: str, stream: str) -> Optional[TrainEvent]:
    stripped = line.strip()
    if not stripped.startswith("{"):
        return None
    try:
        obj = json.loads(stripped)
    except (ValueError, TypeError):
        return None
    if not isinstance(obj, dict):
        return None
    payload = obj
    # Handle wrapped bridge events: {"type": "train.metric", "payload": {...}}
    nested = obj.get("payload") if isinstance(obj.get("payload"), dict) else None
    if nested is None and isinstance(obj.get("data"), dict) and (
        "step" not in obj and "loss" not in obj
    ):
        nested = obj["data"]
    if nested is not None:
        merged = dict(nested)
        for key in ("type", "event", "timestamp", "runId", "run_id"):
            if key in obj and key not in merged:
                merged[key] = obj[key]
        payload = merged
    type_value = obj.get("type", obj.get("event", obj.get("event_type", obj.get("kind"))))
    kind_source = type_value if isinstance(type_value, str) else "log"
    # Allow typed wrappers where type is a string kind.
    event = TrainEvent.from_dict(payload, stream=stream)
    event.kind = _normalise_kind(kind_source)
    if event.kind in ("train", "metric") and event.loss is None and event.eval_loss is not None:
        event.kind = "eval"
    if event.kind == "checkpoint" and event.checkpoint is None:
        cp = event.data.get("checkpoint") if isinstance(event.data, dict) else None
        if isinstance(cp, str):
            event.checkpoint = cp
    if event.kind == "error" and event.message is None:
        event.message = event.data.get("error") if isinstance(event.data, dict) else None
    if event.line is None:
        event.line = stripped
    return event


def _unquote(value: str) -> str:
    if len(value) >= 2 and value[0] == value[-1] and value[0] in ("'", '"'):
        return value[1:-1]
    return value


def _parse_plain_line(raw_line: str, stream: str) -> TrainEvent:
    line = strip_ansi(raw_line).rstrip("\r\n")
    if not line.strip():
        return TrainEvent(kind="raw", line=raw_line, stream=stream)

    lowered = line.lower()
    prefix_kind: Optional[str] = None
    match = _BRACKET_PREFIX_RE.match(line)
    body = line
    if match:
        prefix_kind = _normalise_kind(match.group(1))
        body = line[match.end():]
    else:
        for pattern, kind in (
            (_EVAL_PREFIX_RE, "eval"),
            (_CKPT_PREFIX_RE, "checkpoint"),
            (_ERROR_PREFIX_RE, "error"),
            (_STATUS_PREFIX_RE, "status"),
            (_TRAIN_PREFIX_RE, "train"),
        ):
            if pattern.match(line):
                prefix_kind = kind
                break

    kv: Dict[str, str] = {}
    for key, value in _KV_RE.findall(body):
        norm = key.lower().replace("-", "_")
        target = _KEY_ALIASES.get(norm, norm)
        kv[target] = _unquote(value)

    event = TrainEvent(kind=prefix_kind or "raw", line=line, stream=stream)
    if kv:
        event.step = _int_or_none(kv.get("step"))
        event.epoch = _int_or_none(kv.get("epoch"))
        event.loss = _float_or_none(kv.get("loss"))
        event.eval_loss = _float_or_none(kv.get("eval_loss"))
        event.lr = _float_or_none(kv.get("lr"))
        event.grad_norm = _float_or_none(kv.get("grad_norm"))
        event.tokens_per_sec = _float_or_none(kv.get("tokens_per_sec"))
        event.valid_tokens = _int_or_none(kv.get("valid_tokens"))
        event.elapsed = _float_or_none(kv.get("elapsed"))
        event.eta = _float_or_none(kv.get("eta"))
        event.checkpoint = kv.get("checkpoint")
        event.checkpoint_kind = kv.get("checkpoint_kind")
        event.message = kv.get("message")
        known = {
            "step",
            "epoch",
            "loss",
            "eval_loss",
            "lr",
            "grad_norm",
            "tokens_per_sec",
            "valid_tokens",
            "elapsed",
            "eta",
            "checkpoint",
            "checkpoint_kind",
            "message",
        }
        event.data = {k: v for k, v in kv.items() if k not in known}

    if prefix_kind is None:
        if event.eval_loss is not None or lowered.startswith(("eval", "validation", "val ")):
            event.kind = "eval"
        elif event.checkpoint is not None or "checkpoint" in lowered or lowered.startswith(("ckpt", "saved")):
            event.kind = "checkpoint"
        elif event.loss is not None or event.step is not None:
            event.kind = "train"
        elif lowered.startswith(("error", "fatal", "panic")):
            event.kind = "error"
        elif any(token in lowered for token in ("started", "starting", "complete", "finished", "done")):
            event.kind = "status"
        else:
            event.kind = "log"

    if event.kind == "checkpoint" and not event.checkpoint:
        # "checkpoint saved: path/to/ckpt.qbin"
        m = re.search(r"(?:saved|checkpoint|ckpt)\s*[:\s]\s*(\S+\.(?:qbin|ckpt|checkpoint|bin))", line, re.IGNORECASE)
        if m:
            event.checkpoint = m.group(1)
    if event.kind == "error" and not event.message:
        event.message = body.strip() or line.strip()
    if event.kind in ("status", "log", "raw") and not event.message:
        event.message = body.strip() or line.strip()
    if event.kind == "eval" and event.loss is None and event.eval_loss is not None:
        event.loss = event.eval_loss
    # Mark eval loss also on loss field for generic displays only if eval kind.
    return event


class LogParser:
    """Stateful line-oriented parser for a single training process."""

    def __init__(self, *, include_raw: bool = True) -> None:
        self.include_raw = include_raw
        self.last_step: Optional[int] = None
        self.last_epoch: Optional[int] = None
        self.last_event: Optional[TrainEvent] = None
        self.events_parsed: int = 0
        self.errors: int = 0

    def parse_line(self, line: str, stream: str = "stdout") -> TrainEvent:
        event = _parse_json_line(line, stream)
        if event is None:
            event = _parse_plain_line(line, stream)
        if event.step is not None:
            self.last_step = event.step
            if event.kind == "checkpoint" and event.data.get("step") is None:
                event.data.setdefault("step", event.step)
        if event.epoch is not None:
            self.last_epoch = event.epoch
        if event.kind == "checkpoint" and event.step is None and self.last_step is not None:
            # Don't fabricate metadata; keep checkpoint event fields honest.
            event.data.setdefault("last_step", self.last_step)
        if event.kind == "error":
            self.errors += 1
        self.last_event = event
        self.events_parsed += 1
        return event

    def feed(self, chunk: str, stream: str = "stdout") -> List[TrainEvent]:
        """Parse one or more complete lines (without requiring trailing newline)."""

        events: List[TrainEvent] = []
        for line in chunk.splitlines(keepends=True):
            if not line.strip():
                continue
            events.append(self.parse_line(line, stream))
        return events


def parse_stream(lines: Iterable[str], *, stream: str = "stdout") -> List[TrainEvent]:
    parser = LogParser()
    events: List[TrainEvent] = []
    for line in lines:
        event = parser.parse_line(line, stream)
        if parser.include_raw or event.kind != "raw":
            events.append(event)
    return events


def event_from_history_record(record: Dict[str, Any]) -> TrainEvent:
    """Convert a persisted history.jsonl record into a renderer event."""

    if not isinstance(record, dict):
        return TrainEvent(kind="log", message=str(record))
    kind = _normalise_kind(str(record.get("kind") or record.get("type") or "log"))
    payload = dict(record)
    payload["kind"] = kind
    return TrainEvent.from_dict(payload)

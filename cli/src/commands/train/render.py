"""One-shot output renderers: plain text, JSONL, Rich logs, and Rich Live.

The project uses Rich for console output and Textual for the interactive TUI
(owned by A18).  This module only implements the non-interactive renderers;
none of them retain control of the terminal after ``finish()`` returns.
"""

from __future__ import annotations

import json
import math
import sys
import threading
import time
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional, TextIO

from .config import TrainConfig
from .errors import ExitCode, TrainError  # noqa: F401
from .log_parser import TrainEvent

try:  # Rich is part of the CLI stack; tolerate absence for minimal installs.
    from rich.console import Console as _RichConsole
    from rich.console import Group as _RichGroup
    from rich.live import Live as _RichLive
    from rich.panel import Panel as _RichPanel
    from rich.table import Table as _RichTable
    from rich.text import Text as _RichText

    RICH_AVAILABLE = True
except Exception:  # pragma: no cover - exercised only without rich installed
    _RichConsole = None  # type: ignore[assignment]
    _RichGroup = None  # type: ignore[assignment]
    _RichLive = None  # type: ignore[assignment]
    _RichPanel = None  # type: ignore[assignment]
    _RichTable = None  # type: ignore[assignment]
    _RichText = None  # type: ignore[assignment]
    RICH_AVAILABLE = False


def format_duration(seconds: Optional[float]) -> str:
    if seconds is None or not math.isfinite(seconds):
        return "—"
    seconds = max(0.0, float(seconds))
    if seconds < 60:
        return f"{seconds:.1f}s"
    minutes, sec = divmod(int(seconds), 60)
    if minutes < 60:
        return f"{minutes}m{sec:02d}s"
    hours, minutes = divmod(minutes, 60)
    return f"{hours}h{minutes:02d}m{sec:02d}s"


def _fmt_float(value: Optional[float], digits: int = 4) -> str:
    if value is None:
        return "—"
    if not math.isfinite(float(value)):
        return str(value)
    return f"{float(value):.{digits}f}"


def _fmt_sci(value: Optional[float]) -> str:
    if value is None:
        return "—"
    return f"{float(value):.3g}"


def _fmt_int(value: Optional[int]) -> str:
    if value is None:
        return "—"
    return f"{int(value):,}"


@dataclass
class MetricsTracker:
    """Accumulates display/summary metrics from parsed training events."""

    config: Optional[TrainConfig] = None
    step: Optional[int] = None
    epoch: Optional[int] = None
    loss: Optional[float] = None
    eval_loss: Optional[float] = None
    best_loss: Optional[float] = None
    best_eval_loss: Optional[float] = None
    lr: Optional[float] = None
    grad_norm: Optional[float] = None
    tokens_per_sec: Optional[float] = None
    valid_tokens: Optional[int] = None
    total_tokens: int = 0
    elapsed: Optional[float] = None
    eta: Optional[float] = None
    last_checkpoint: Optional[str] = None
    checkpoints: List[str] = field(default_factory=list)
    last_error: Optional[str] = None
    last_message: Optional[str] = None
    events: int = 0
    train_events: int = 0
    eval_events: int = 0

    def update(self, event: TrainEvent) -> None:
        self.events += 1
        if event.step is not None:
            self.step = event.step
        if event.epoch is not None:
            self.epoch = event.epoch
        if event.lr is not None:
            self.lr = event.lr
        if event.grad_norm is not None:
            self.grad_norm = event.grad_norm
        if event.tokens_per_sec is not None:
            self.tokens_per_sec = event.tokens_per_sec
        if event.elapsed is not None:
            self.elapsed = event.elapsed
        if event.eta is not None:
            self.eta = event.eta
        if event.valid_tokens is not None:
            self.valid_tokens = event.valid_tokens
            self.total_tokens += max(0, int(event.valid_tokens))
        if event.kind in ("train", "metric"):
            self.train_events += 1
            if event.loss is not None:
                self.loss = event.loss
                if self.best_loss is None or event.loss < self.best_loss:
                    self.best_loss = event.loss
        elif event.kind == "eval":
            self.eval_events += 1
            value = event.eval_loss if event.eval_loss is not None else event.loss
            if value is not None:
                self.eval_loss = value
                if self.best_eval_loss is None or value < self.best_eval_loss:
                    self.best_eval_loss = value
        elif event.kind == "checkpoint":
            if event.checkpoint:
                self.last_checkpoint = event.checkpoint
                if event.checkpoint not in self.checkpoints:
                    self.checkpoints.append(event.checkpoint)
        elif event.kind == "error":
            self.last_error = event.message or event.line or "training error"
        if event.message:
            self.last_message = event.message

    def snapshot(self) -> Dict[str, Any]:
        return {
            "step": self.step,
            "epoch": self.epoch,
            "loss": self.loss,
            "eval_loss": self.eval_loss,
            "best_loss": self.best_loss,
            "best_eval_loss": self.best_eval_loss,
            "lr": self.lr,
            "grad_norm": self.grad_norm,
            "tokens_per_sec": self.tokens_per_sec,
            "valid_tokens": self.valid_tokens,
            "total_tokens": self.total_tokens,
            "elapsed": self.elapsed,
            "eta": self.eta,
            "last_checkpoint": self.last_checkpoint,
            "checkpoints": list(self.checkpoints),
            "last_error": self.last_error,
            "events": self.events,
        }


def build_summary(
    config: TrainConfig,
    result: Any,
    tracker: MetricsTracker,
    *,
    run_id: Optional[str] = None,
) -> Dict[str, Any]:
    exit_code = getattr(result, "exit_code", ExitCode.FAILURE)
    if not isinstance(exit_code, ExitCode):
        try:
            exit_code = ExitCode(int(exit_code))
        except ValueError:
            exit_code = ExitCode.FAILURE
    ok = bool(getattr(result, "ok", int(exit_code) == 0))
    summary: Dict[str, Any] = {
        "ok": ok,
        "status": "completed" if ok else (
            "interrupted" if getattr(result, "interrupted", False) else "failed"
        ),
        "exit_code": int(exit_code),
        "returncode": int(getattr(result, "returncode", int(exit_code))),
        "run_id": run_id or getattr(result, "run_id", None),
        "duration": float(getattr(result, "duration", 0.0) or 0.0),
        "duration_human": format_duration(getattr(result, "duration", 0.0)),
        "metrics": tracker.snapshot(),
        "config": config.to_dict(),
        "checkpoint_dir": config.checkpoint_dir,
        "command": list(getattr(result, "command", []) or []),
    }
    if getattr(result, "signal_received", None) is not None:
        summary["signal"] = result.signal_received
    if getattr(result, "error_message", None):
        summary["error"] = result.error_message
    if getattr(result, "errors", None):
        summary["warnings"] = list(result.errors)
    return summary


class BaseRenderer:
    """Renderer interface consumed by the train command and TUI bridge."""

    def on_event(self, event: TrainEvent) -> None:
        raise NotImplementedError

    def finish(self, config: TrainConfig, result: Any, tracker: MetricsTracker) -> None:
        pass

    def close(self) -> None:
        pass


class NullRenderer(BaseRenderer):
    def on_event(self, event: TrainEvent) -> None:
        pass


class PlainRenderer(BaseRenderer):
    def __init__(self, stream: Optional[TextIO] = None, *, color: bool = False) -> None:
        self.stream = stream if stream is not None else sys.stdout
        self.color = color

    def _write(self, text: str) -> None:
        try:
            self.stream.write(text + "\n")
            self.stream.flush()
        except (OSError, ValueError):
            pass

    def on_event(self, event: TrainEvent) -> None:
        if event.kind == "train":
            parts = [f"step={event.step}" if event.step is not None else "step=?"]
            if event.epoch is not None:
                parts.append(f"epoch={event.epoch}")
            if event.loss is not None:
                parts.append(f"loss={event.loss:.4f}")
            if event.lr is not None:
                parts.append(f"lr={event.lr:.3g}")
            if event.grad_norm is not None:
                parts.append(f"grad_norm={event.grad_norm:.4f}")
            if event.tokens_per_sec is not None:
                parts.append(f"tok/s={event.tokens_per_sec:.1f}")
            self._write("[train] " + " ".join(parts))
        elif event.kind == "eval":
            value = event.eval_loss if event.eval_loss is not None else event.loss
            parts = []
            if event.step is not None:
                parts.append(f"step={event.step}")
            if event.epoch is not None:
                parts.append(f"epoch={event.epoch}")
            if value is not None:
                parts.append(f"eval_loss={value:.4f}")
            self._write("[eval] " + " ".join(parts))
        elif event.kind == "checkpoint":
            detail = event.checkpoint or event.message or ""
            step = f" step={event.step}" if event.step is not None else ""
            self._write(f"[checkpoint]{step} {detail}".rstrip())
        elif event.kind == "error":
            self._write(f"[error] {event.message or event.line or 'training error'}")
        elif event.kind in ("status", "log"):
            message = event.message or event.line
            if message:
                self._write(f"[{event.kind}] {message}")
        elif event.kind == "raw":
            if event.line:
                self._write(event.line.rstrip("\r\n"))
        else:
            if event.message:
                self._write(event.message)


class JsonRenderer(BaseRenderer):
    """Emit one JSON object per parsed event (JSONL)."""

    def __init__(self, stream: Optional[TextIO] = None) -> None:
        self.stream = stream if stream is not None else sys.stdout
        self._lock = threading.Lock()

    def on_event(self, event: TrainEvent) -> None:
        payload = event.to_dict()
        payload.setdefault("type", payload.get("kind"))
        line = json.dumps(payload, ensure_ascii=False, sort_keys=True)
        with self._lock:
            try:
                self.stream.write(line + "\n")
                self.stream.flush()
            except (OSError, ValueError):
                pass


def _rich_console(stream: Optional[TextIO] = None, *, force_terminal: Optional[bool] = None) -> Any:
    if not RICH_AVAILABLE:
        return None
    kwargs: Dict[str, Any] = {"highlight": False, "markup": False}
    if stream is not None:
        kwargs["file"] = stream
    if force_terminal is not None:
        kwargs["force_terminal"] = force_terminal
    return _RichConsole(**kwargs)


class RichLogRenderer(BaseRenderer):
    def __init__(self, stream: Optional[TextIO] = None, *, color: Optional[bool] = None) -> None:
        self.stream = stream if stream is not None else sys.stdout
        self.console = _rich_console(self.stream, force_terminal=color)

    def _print(self, text: str, style: str = "") -> None:
        if self.console is not None:
            self.console.print(text, style=style or None)
        else:  # pragma: no cover
            try:
                self.stream.write(text + "\n")
                self.stream.flush()
            except (OSError, ValueError):
                pass

    def on_event(self, event: TrainEvent) -> None:
        if event.kind == "train":
            bits = []
            if event.step is not None:
                bits.append(f"step {event.step}")
            if event.epoch is not None:
                bits.append(f"epoch {event.epoch}")
            if event.loss is not None:
                bits.append(f"loss {event.loss:.4f}")
            if event.lr is not None:
                bits.append(f"lr {event.lr:.3g}")
            if event.grad_norm is not None:
                bits.append(f"grad {event.grad_norm:.3f}")
            if event.tokens_per_sec is not None:
                bits.append(f"{event.tokens_per_sec:.0f} tok/s")
            self._print("train  " + "  ".join(bits), "cyan")
        elif event.kind == "eval":
            value = event.eval_loss if event.eval_loss is not None else event.loss
            step = f"step {event.step}  " if event.step is not None else ""
            self._print(f"eval   {step}loss {_fmt_float(value)}", "magenta")
        elif event.kind == "checkpoint":
            step = f"step {event.step}  " if event.step is not None else ""
            self._print(f"ckpt   {step}{event.checkpoint or event.message or ''}", "green")
        elif event.kind == "error":
            self._print(f"error  {event.message or event.line or 'training error'}", "bold red")
        elif event.kind in ("status", "log"):
            message = event.message or event.line
            if message:
                self._print(message, "dim" if event.kind == "status" else "")
        elif event.kind == "raw":
            if event.line:
                self._print(event.line.rstrip("\r\n").rstrip("\n"))
        elif event.message:
            self._print(event.message)


class RichLiveRenderer(BaseRenderer):
    """One-shot Rich Live dashboard (``--live``), stopped on completion."""

    def __init__(
        self,
        config: TrainConfig,
        stream: Optional[TextIO] = None,
        *,
        color: Optional[bool] = None,
        refresh_per_second: float = 8.0,
    ) -> None:
        self.config = config
        self.stream = stream if stream is not None else sys.stdout
        self.console = _rich_console(self.stream, force_terminal=color)
        self.tracker = MetricsTracker(config=config)
        self._log_lines: List[str] = []
        self._live: Any = None
        self._lock = threading.RLock()
        self._last_refresh = 0.0
        self._min_interval = 1.0 / max(1.0, refresh_per_second)
        self._closed = False
        self._started = False

    def _start(self) -> None:
        if self._started or self.console is None or not RICH_AVAILABLE:
            return
        self._started = True
        try:
            self._live = _RichLive(
                self._render(),
                console=self.console,
                refresh_per_second=8,
                transient=False,
                auto_refresh=True,
            )
            self._live.start(refresh=True)
        except Exception:
            self._live = None

    def _append_log(self, text: str) -> None:
        self._log_lines.append(text)
        if len(self._log_lines) > 8:
            self._log_lines = self._log_lines[-8:]

    def _progress_bar(self) -> str:
        epochs = max(1, self.config.epochs)
        epoch = self.tracker.epoch if self.tracker.epoch is not None else 0
        # The runner may use 0-based or 1-based epoch indices; clamp either way.
        fraction = max(0.0, min(1.0, float(epoch) / float(epochs)))
        if epoch >= epochs and epoch > 0:
            fraction = 1.0
        width = 24
        filled = int(round(fraction * width))
        return "[" + "#" * filled + "-" * (width - filled) + f"] {int(round(fraction * 100)):3d}%"

    def _render(self) -> Any:
        if not RICH_AVAILABLE or self.console is None:
            return ""
        snap = self.tracker.snapshot()
        cfg = self.config
        header = _RichText()
        header.append("qwan train", style="bold cyan")
        header.append("  one-shot live", style="dim")
        if cfg.spec:
            header.append(f"  spec={cfg.spec}")
        if cfg.dataset:
            header.append(f"  dataset={cfg.dataset}")
        header.append(
            f"  {cfg.optimizer}/{cfg.schedule}  lr={cfg.lr:.3g}  "
            f"device={cfg.effective_device}  precision={cfg.precision}",
            style="dim",
        )

        metrics = _RichTable.grid(padding=(0, 2))
        metrics.add_column(style="dim", no_wrap=True)
        metrics.add_column(style="bold", no_wrap=True)
        metrics.add_column(style="dim", no_wrap=True)
        metrics.add_column(style="bold", no_wrap=True)
        epochs = max(1, cfg.epochs)
        epoch_display = f"{snap['epoch'] if snap['epoch'] is not None else 0}/{cfg.epochs}"
        metrics.add_row("epoch", epoch_display, "step", _fmt_int(snap["step"]))
        metrics.add_row("loss", _fmt_float(snap["loss"]), "best loss", _fmt_float(snap["best_loss"]))
        metrics.add_row(
            "eval loss", _fmt_float(snap["eval_loss"]), "best eval", _fmt_float(snap["best_eval_loss"])
        )
        metrics.add_row("lr", _fmt_sci(snap["lr"]), "grad norm", _fmt_float(snap["grad_norm"]))
        metrics.add_row(
            "speed",
            f"{snap['tokens_per_sec']:.1f} tok/s" if snap["tokens_per_sec"] is not None else "—",
            "tokens",
            _fmt_int(snap["total_tokens"] or snap["valid_tokens"]),
        )
        metrics.add_row(
            "elapsed",
            format_duration(snap["elapsed"]),
            "eta",
            format_duration(snap["eta"]),
        )

        bar = _RichText(self._progress_bar(), style="green")
        ckpt = _RichText()
        ckpt.append("checkpoint-dir: ", style="dim")
        ckpt.append(str(cfg.checkpoint_dir))
        if snap["last_checkpoint"]:
            ckpt.append("  latest: ", style="dim")
            ckpt.append(str(snap["last_checkpoint"]), style="green")

        log_text = _RichText()
        if self._log_lines:
            for line in self._log_lines[-6:]:
                log_text.append(line[:160] + "\n", style="dim")
        else:
            log_text.append("waiting for training output…", style="dim")
        if snap["last_error"]:
            log_text.append(f"error: {snap['last_error']}\n", style="bold red")

        body = _RichGroup(metrics, bar, ckpt, log_text)
        return _RichPanel(body, title=header, border_style="cyan")

    def _refresh(self, *, force: bool = False) -> None:
        if self._live is None:
            return
        now = time.monotonic()
        if not force and now - self._last_refresh < self._min_interval:
            return
        self._last_refresh = now
        try:
            self._live.update(self._render(), refresh=True)
        except Exception:
            pass

    def on_event(self, event: TrainEvent) -> None:
        with self._lock:
            if self._closed:
                return
            self._start()
            self.tracker.update(event)
            if event.kind == "error":
                self._append_log(f"error: {event.message or event.line or 'training error'}")
            elif event.kind == "checkpoint":
                self._append_log(f"checkpoint: {event.checkpoint or event.message or ''}")
            elif event.kind in ("train", "eval"):
                epoch = event.epoch
                step = event.step
                loss = event.eval_loss if event.kind == "eval" else event.loss
                if loss is None:
                    loss = event.loss
                self._append_log(
                    f"{event.kind} epoch={epoch if epoch is not None else '?'} "
                    f"step={step if step is not None else '?'} loss={_fmt_float(loss)}"
                )
            elif event.kind in ("status", "log") and (event.message or event.line):
                self._append_log(str(event.message or event.line))
            elif event.kind == "raw" and event.line:
                self._append_log(event.line.rstrip())
            self._refresh(force=event.kind in ("checkpoint", "error", "eval"))

    def finish(self, config: TrainConfig, result: Any, tracker: MetricsTracker) -> None:
        with self._lock:
            self._closed = True
            if self._live is not None:
                try:
                    self._live.update(self._render(), refresh=True)
                except Exception:
                    pass
                try:
                    self._live.stop()
                except Exception:
                    pass
                self._live = None
        summary = build_summary(config, result, tracker)
        render_summary_rich(self.console, summary)
        # Echo the final state line after the transient live panel.
        try:
            self.stream.write(
                f"[train] {summary['status']} exit={summary['exit_code']} "
                f"duration={summary['duration_human']} last_step={tracker.step} "
                f"loss={_fmt_float(tracker.loss)} eval_loss={_fmt_float(tracker.eval_loss)}\n"
            )
            self.stream.flush()
        except (OSError, ValueError):
            pass


def render_summary_rich(console: Any, summary: Dict[str, Any]) -> None:
    if console is None or not RICH_AVAILABLE:
        return
    table = _RichTable(title="qwan train summary", show_header=False, box=None)
    table.add_column(style="dim", no_wrap=True)
    table.add_column()
    status_style = "green" if summary.get("ok") else "bold red"
    table.add_row("status", _RichText(str(summary.get("status", "?")), style=status_style))
    table.add_row("exit code", str(summary.get("exit_code", "?")))
    table.add_row("duration", str(summary.get("duration_human", "—")))
    metrics = summary.get("metrics", {}) or {}
    table.add_row("epoch / step", f"{metrics.get('epoch', '—')} / {_fmt_int(metrics.get('step'))}")
    table.add_row("loss / best", f"{_fmt_float(metrics.get('loss'))} / {_fmt_float(metrics.get('best_loss'))}")
    table.add_row(
        "eval / best", f"{_fmt_float(metrics.get('eval_loss'))} / {_fmt_float(metrics.get('best_eval_loss'))}"
    )
    cfg = summary.get("config", {}) or {}
    table.add_row("optimizer", f"{cfg.get('optimizer')} / {cfg.get('schedule')} (lr={cfg.get('lr')})")
    table.add_row("checkpoint dir", str(summary.get("checkpoint_dir", "")))
    if metrics.get("last_checkpoint"):
        table.add_row("last checkpoint", str(metrics["last_checkpoint"]))
    if summary.get("error"):
        table.add_row("error", _RichText(str(summary["error"]), style="bold red"))
    try:
        console.print(table)
    except Exception:
        pass


def create_renderer(
    config: TrainConfig,
    *,
    stdout: Optional[TextIO] = None,
    stderr: Optional[TextIO] = None,
    is_tty: Optional[bool] = None,
) -> BaseRenderer:
    """Choose a renderer from config + terminal capabilities."""

    out = stdout if stdout is not None else sys.stdout
    err = stderr if stderr is not None else sys.stderr
    if is_tty is None:
        try:
            is_tty = bool(out.isatty())
        except Exception:
            is_tty = False

    if config.json:
        # Keep stdout reserved for the final single JSON document.
        if config.log_format in ("json", "jsonl"):
            return JsonRenderer(err)
        return PlainRenderer(err)

    if config.log_format in ("json", "jsonl"):
        return JsonRenderer(out)

    if config.log_format == "plain":
        return PlainRenderer(out)

    # human
    if config.live and RICH_AVAILABLE and is_tty:
        return RichLiveRenderer(config, out, color=True)
    if RICH_AVAILABLE:
        return RichLogRenderer(out, color=True if is_tty else None)
    return PlainRenderer(out)

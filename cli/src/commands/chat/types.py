"""Shared data contracts for the QWAN chat/run REPL.

This module contains only stdlib code.  The backend, session store, renderer
and Textual/plain front-ends all communicate through the small dataclasses
defined here so they can be exercised independently.
"""

from __future__ import annotations

import math
import re
import time
import uuid
from dataclasses import dataclass, field
from typing import Any, Dict, List, Optional


CHAT_MODES = ("chat", "code", "explain", "concise")
DEFAULT_MODEL = "qwan-local"
DEFAULT_SYSTEM = "You are QWAN, a local assistant. Be concise and helpful."
DEFAULT_MAX_CONTEXT = 4096
SESSION_VERSION = 1


def utc_timestamp() -> str:
    """Return an ISO-8601 UTC timestamp with a trailing Z."""
    return time.strftime("%Y-%m-%dT%H:%M:%SZ", time.gmtime())


def estimate_tokens(text: str) -> int:
    """Deterministic, dependency-free token estimate.

    Roughly four characters per token with word-boundary awareness.  It is
    only used for UI telemetry when a backend does not report real counts.
    """
    if not text:
        return 0
    text = str(text)
    words = len(re.findall(r"\S+", text))
    by_chars = int(math.ceil(len(text) / 4.0))
    return max(1, min(max(by_chars, words), len(text)))


@dataclass
class Message:
    role: str
    content: str
    timestamp: str = field(default_factory=utc_timestamp)
    tokens: int = 0
    backend: str = ""
    metadata: Dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.role = str(self.role)
        self.content = str(self.content)
        if not self.tokens:
            self.tokens = estimate_tokens(self.content)

    def to_dict(self) -> Dict[str, Any]:
        return {
            "role": self.role,
            "content": self.content,
            "timestamp": self.timestamp,
            "tokens": self.tokens,
            "backend": self.backend,
            "metadata": dict(self.metadata),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Message":
        if not isinstance(data, dict):
            raise ValueError("message must be an object")
        role = data.get("role", "user")
        content = data.get("content", "")
        return cls(
            role=str(role),
            content=str(content),
            timestamp=str(data.get("timestamp") or utc_timestamp()),
            tokens=int(data.get("tokens") or 0),
            backend=str(data.get("backend") or ""),
            metadata=dict(data.get("metadata") or {}),
        )


@dataclass
class GenerationStats:
    """Token and latency statistics for a single assistant turn."""

    prompt_tokens: int = 0
    completion_tokens: int = 0
    duration_s: float = 0.0
    backend: str = ""
    model: str = ""
    demo: bool = False
    cancelled: bool = False

    @property
    def total_tokens(self) -> int:
        return self.prompt_tokens + self.completion_tokens

    @property
    def tokens_per_second(self) -> float:
        if self.duration_s <= 0:
            return 0.0
        return self.completion_tokens / self.duration_s

    def to_dict(self) -> Dict[str, Any]:
        return {
            "prompt_tokens": self.prompt_tokens,
            "completion_tokens": self.completion_tokens,
            "duration_s": round(self.duration_s, 6),
            "tokens_per_second": round(self.tokens_per_second, 2),
            "backend": self.backend,
            "model": self.model,
            "demo": self.demo,
            "cancelled": self.cancelled,
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "GenerationStats":
        data = data or {}
        return cls(
            prompt_tokens=int(data.get("prompt_tokens") or 0),
            completion_tokens=int(data.get("completion_tokens") or 0),
            duration_s=float(data.get("duration_s") or 0.0),
            backend=str(data.get("backend") or ""),
            model=str(data.get("model") or ""),
            demo=bool(data.get("demo", False)),
            cancelled=bool(data.get("cancelled", False)),
        )


@dataclass
class ToolbarState:
    """Everything shown in the prompt toolbar."""

    model: str = DEFAULT_MODEL
    context_tokens: int = 0
    max_context: int = DEFAULT_MAX_CONTEXT
    mode: str = "chat"
    session_id: str = ""
    session_title: str = ""
    backend_label: str = "echo-demo"
    is_demo: bool = True
    temperature: float = 0.7
    turns: int = 0

    def render_plain(self) -> str:
        title = self.session_title or self.session_id or "new"
        ctx = f"{self.context_tokens}/{self.max_context} tok"
        demo = " [DEMO]" if self.is_demo else ""
        return (
            f"model={self.model} | ctx {ctx} | mode={self.mode} | "
            f"session={title} | backend={self.backend_label}{demo}"
        )

    def to_text(self) -> str:
        return self.render_plain()


@dataclass
class ChatConfig:
    """Resolved runtime configuration for run/chat."""

    model: str = DEFAULT_MODEL
    system: str = DEFAULT_SYSTEM
    temperature: float = 0.7
    mode: str = "chat"
    max_context: int = DEFAULT_MAX_CONTEXT
    backend_kind: str = "auto"  # auto | echo | stdio
    runtime_command: Optional[List[str]] = None
    store_dir: Optional[str] = None
    plain: bool = False
    no_color: bool = False
    use_tui: bool = True
    save_session: bool = False
    session_id: Optional[str] = None
    continue_latest: bool = False
    export_path: Optional[str] = None
    max_tokens: int = 1024
    timeout_s: float = 120.0
    demo_delay_s: float = 0.0
    token_stream: bool = True

    def normalized_model(self) -> str:
        return (self.model or DEFAULT_MODEL).strip() or DEFAULT_MODEL

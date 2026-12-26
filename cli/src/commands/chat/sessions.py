"""Multi-session persistence and transcript export (stdlib only)."""

from __future__ import annotations

import json
import os
import re
import tempfile
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, Iterable, List, Optional

from .types import (
    DEFAULT_MODEL,
    DEFAULT_SYSTEM,
    GenerationStats,
    Message,
    SESSION_VERSION,
    estimate_tokens,
    utc_timestamp,
)

_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,63}$")
_MAX_TITLE = 80


def default_store_dir() -> Path:
    override = os.environ.get("QWAN_CHAT_DIR")
    if override:
        return Path(override).expanduser()
    home = os.environ.get("QWAN_HOME")
    if home:
        return Path(home).expanduser() / "chat"
    return Path.home() / ".qwan" / "chat"


def _atomic_write(path: Path, text: str) -> None:
    path.parent.mkdir(parents=True, exist_ok=True)
    fd, tmp_name = tempfile.mkstemp(prefix=path.name + ".", suffix=".tmp", dir=str(path.parent))
    try:
        with os.fdopen(fd, "w", encoding="utf-8", newline="\n") as handle:
            handle.write(text)
            handle.flush()
            try:
                os.fsync(handle.fileno())
            except OSError:
                pass
        os.replace(tmp_name, path)
    except BaseException:
        try:
            os.unlink(tmp_name)
        except OSError:
            pass
        raise


def make_session_id() -> str:
    stamp = utc_timestamp().replace("-", "").replace(":", "").replace("T", "-").rstrip("Z")
    return f"{stamp}-{uuid.uuid4().hex[:6]}"


def title_from_prompt(prompt: str) -> str:
    clean = " ".join(prompt.split())
    if not clean:
        return "untitled"
    if len(clean) > 48:
        clean = clean[:45].rstrip() + "..."
    return clean


@dataclass
class Session:
    id: str = field(default_factory=make_session_id)
    title: str = "untitled"
    created_at: str = field(default_factory=utc_timestamp)
    updated_at: str = field(default_factory=utc_timestamp)
    model: str = DEFAULT_MODEL
    backend: str = ""
    mode: str = "chat"
    system: str = DEFAULT_SYSTEM
    temperature: float = 0.7
    messages: List[Message] = field(default_factory=list)
    state: Dict[str, Any] = field(default_factory=dict)
    stats: Dict[str, Any] = field(default_factory=dict)
    version: int = SESSION_VERSION

    # ------------------------------------------------------------------ helpers
    def append(self, message: Message) -> None:
        self.messages.append(message)
        self.updated_at = utc_timestamp()
        if message.role == "user" and self.title in ("", "untitled"):
            self.title = title_from_prompt(message.content)
        self.recompute_stats()

    def clear_messages(self) -> None:
        self.messages.clear()
        self.updated_at = utc_timestamp()
        self.recompute_stats()

    def context_tokens(self) -> int:
        total = estimate_tokens(self.system)
        for message in self.messages:
            total += message.tokens or estimate_tokens(message.content)
        return total

    def recompute_stats(self) -> None:
        turns = sum(1 for m in self.messages if m.role == "user")
        prompt_tokens = 0
        completion_tokens = 0
        duration = 0.0
        for message in self.messages:
            meta = message.metadata or {}
            prompt_tokens += int(meta.get("prompt_tokens") or 0)
            completion_tokens += int(meta.get("completion_tokens") or 0)
            duration += float(meta.get("duration_s") or 0.0)
        self.stats = {
            "turns": turns,
            "messages": len(self.messages),
            "prompt_tokens": prompt_tokens,
            "completion_tokens": completion_tokens,
            "total_tokens": prompt_tokens + completion_tokens,
            "duration_s": round(duration, 3),
            "context_tokens": self.context_tokens(),
        }

    def summary(self) -> Dict[str, Any]:
        self.recompute_stats()
        return {
            "id": self.id,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "model": self.model,
            "mode": self.mode,
            "backend": self.backend,
            "turns": self.stats.get("turns", 0),
            "messages": len(self.messages),
            "context_tokens": self.context_tokens(),
        }

    def to_dict(self) -> Dict[str, Any]:
        self.recompute_stats()
        return {
            "version": self.version,
            "id": self.id,
            "title": self.title,
            "created_at": self.created_at,
            "updated_at": self.updated_at,
            "model": self.model,
            "backend": self.backend,
            "mode": self.mode,
            "system": self.system,
            "temperature": self.temperature,
            "messages": [m.to_dict() for m in self.messages],
            "state": dict(self.state),
            "stats": dict(self.stats),
        }

    @classmethod
    def from_dict(cls, data: Dict[str, Any]) -> "Session":
        if not isinstance(data, dict):
            raise ValueError("session must be an object")
        raw_id = str(data.get("id") or make_session_id())
        if not _ID_RE.match(raw_id):
            raise ValueError(f"invalid session id: {raw_id!r}")
        messages = [
            Message.from_dict(item)
            for item in (data.get("messages") or [])
            if isinstance(item, dict)
        ]
        session = cls(
            id=raw_id,
            title=str(data.get("title") or "untitled"),
            created_at=str(data.get("created_at") or utc_timestamp()),
            updated_at=str(data.get("updated_at") or utc_timestamp()),
            model=str(data.get("model") or DEFAULT_MODEL),
            backend=str(data.get("backend") or ""),
            mode=str(data.get("mode") or "chat"),
            system=str(data.get("system") if data.get("system") is not None else DEFAULT_SYSTEM),
            temperature=float(data.get("temperature") if data.get("temperature") is not None else 0.7),
            messages=messages,
            state=dict(data.get("state") or {}),
            stats=dict(data.get("stats") or {}),
            version=int(data.get("version") or SESSION_VERSION),
        )
        session.recompute_stats()
        return session


class SessionStore:
    """JSON-file backed session repository with list/save/load/delete."""

    def __init__(self, root: Optional[os.PathLike | str] = None) -> None:
        self.root = Path(root).expanduser() if root else default_store_dir()
        self.sessions_dir = self.root / "sessions"
        self.current_file = self.root / "current.json"
        self.history_file = self.root / "history.jsonl"

    # ------------------------------------------------------------------- paths
    def validate_id(self, session_id: str) -> str:
        session_id = str(session_id or "").strip()
        if session_id.lower().endswith(".json"):
            session_id = session_id[:-5]
        if not _ID_RE.match(session_id):
            raise ValueError(
                "invalid session id (use letters, digits, '.', '_' or '-', max 64 chars)"
            )
        return session_id

    def session_path(self, session_id: str) -> Path:
        return self.sessions_dir / f"{self.validate_id(session_id)}.json"

    def exists(self, session_id: str) -> bool:
        try:
            return self.session_path(session_id).is_file()
        except ValueError:
            return False

    # --------------------------------------------------------------- operations
    def save(self, session: Session) -> Path:
        session.id = self.validate_id(session.id)
        session.recompute_stats()
        path = self.session_path(session.id)
        _atomic_write(path, json.dumps(session.to_dict(), ensure_ascii=False, indent=2) + "\n")
        return path

    def load(self, session_id: str) -> Session:
        path = self.session_path(session_id)
        if not path.is_file():
            raise FileNotFoundError(f"session not found: {session_id}")
        try:
            with path.open("r", encoding="utf-8") as handle:
                data = json.load(handle)
        except (OSError, json.JSONDecodeError) as exc:
            raise ValueError(f"could not read session {session_id}: {exc}") from exc
        session = Session.from_dict(data)
        session.id = self.validate_id(session.id)
        return session

    def delete(self, session_id: str) -> bool:
        path = self.session_path(session_id)
        if not path.is_file():
            return False
        path.unlink()
        try:
            current = self.get_current_id()
            if current == self.validate_id(session_id):
                self.clear_current()
        except (OSError, ValueError):
            pass
        return True

    def list_sessions(self) -> List[Dict[str, Any]]:
        results: List[Dict[str, Any]] = []
        if not self.sessions_dir.is_dir():
            return results
        for path in sorted(self.sessions_dir.glob("*.json")):
            try:
                with path.open("r", encoding="utf-8") as handle:
                    data = json.load(handle)
                session = Session.from_dict(data)
                results.append(session.summary())
            except (OSError, ValueError, json.JSONDecodeError, TypeError):
                continue
        results.sort(key=lambda item: str(item.get("updated_at") or ""), reverse=True)
        return results

    def resolve(self, ref: str) -> Optional[Dict[str, Any]]:
        """Resolve a session by exact id, id prefix, or title substring."""
        ref = (ref or "").strip()
        if not ref:
            return None
        sessions = self.list_sessions()
        for item in sessions:
            if item["id"] == ref:
                return item
        lowered = ref.lower()
        matches = [item for item in sessions if str(item["id"]).lower().startswith(lowered)]
        if len(matches) == 1:
            return matches[0]
        title_matches = [
            item for item in sessions if lowered in str(item.get("title", "")).lower()
        ]
        if len(title_matches) == 1:
            return title_matches[0]
        if matches:
            matches.sort(key=lambda i: str(i.get("updated_at") or ""), reverse=True)
            return matches[0]
        return None

    def latest(self) -> Optional[Session]:
        sessions = self.list_sessions()
        if not sessions:
            return None
        try:
            return self.load(sessions[0]["id"])
        except (OSError, ValueError):
            return None

    # ------------------------------------------------------------ current state
    def set_current(self, session_id: str) -> None:
        payload = {"session_id": self.validate_id(session_id), "updated_at": utc_timestamp()}
        _atomic_write(self.current_file, json.dumps(payload, indent=2) + "\n")

    def get_current_id(self) -> Optional[str]:
        if not self.current_file.is_file():
            return None
        try:
            data = json.loads(self.current_file.read_text(encoding="utf-8"))
            value = data.get("session_id")
            return self.validate_id(str(value)) if value else None
        except (OSError, ValueError, json.JSONDecodeError):
            return None

    def clear_current(self) -> None:
        try:
            self.current_file.unlink()
        except OSError:
            pass

    # ------------------------------------------------------------------ history
    def load_history(self, limit: int = 500) -> List[str]:
        if not self.history_file.is_file():
            return []
        entries: List[str] = []
        try:
            with self.history_file.open("r", encoding="utf-8") as handle:
                for line in handle:
                    line = line.strip()
                    if not line:
                        continue
                    try:
                        item = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    text = item.get("text") if isinstance(item, dict) else item
                    if isinstance(text, str) and text:
                        entries.append(text)
        except OSError:
            return []
        return entries[-limit:]

    def append_history(self, text: str) -> None:
        text = str(text).strip()
        if not text:
            return
        self.root.mkdir(parents=True, exist_ok=True)
        record = {"text": text, "ts": utc_timestamp()}
        try:
            with self.history_file.open("a", encoding="utf-8") as handle:
                handle.write(json.dumps(record, ensure_ascii=False) + "\n")
        except OSError:
            pass

    def clear_history_file(self) -> None:
        try:
            self.history_file.unlink()
        except OSError:
            pass


# ----------------------------------------------------------------- transcripts
def export_markdown(session: Session) -> str:
    session.recompute_stats()
    lines: List[str] = []
    lines.append(f"# {session.title or 'QWAN chat transcript'}")
    lines.append("")
    lines.append(f"- Session: `{session.id}`")
    lines.append(f"- Created: {session.created_at}")
    lines.append(f"- Updated: {session.updated_at}")
    lines.append(f"- Model: `{session.model}`")
    lines.append(f"- Mode: `{session.mode}`")
    if session.backend:
        lines.append(f"- Backend: `{session.backend}`")
    lines.append(f"- Turns: {session.stats.get('turns', 0)}")
    lines.append(f"- Temperature: {session.temperature}")
    lines.append("")
    if session.system:
        lines.append("## System")
        lines.append("")
        lines.append(session.system)
        lines.append("")
    lines.append("## Transcript")
    lines.append("")
    for index, message in enumerate(session.messages, start=1):
        if message.role == "user":
            heading = "User"
        elif message.role == "assistant":
            heading = "Assistant"
        else:
            heading = message.role.title()
        stamp = f" · {message.timestamp}" if message.timestamp else ""
        lines.append(f"### {index}. {heading}{stamp}")
        lines.append("")
        lines.append(message.content)
        lines.append("")
        meta = message.metadata or {}
        if meta.get("cancelled"):
            lines.append("_Response cancelled by user._")
            lines.append("")
        if meta.get("completion_tokens"):
            tps = meta.get("tokens_per_second")
            extra = f", {tps} tok/s" if tps else ""
            lines.append(
                f"_Tokens: {meta.get('completion_tokens', 0)} completion{extra}_"
            )
            lines.append("")
    lines.append("## Stats")
    lines.append("")
    lines.append("```json")
    lines.append(json.dumps(session.stats, ensure_ascii=False, indent=2, sort_keys=True))
    lines.append("```")
    lines.append("")
    return "\n".join(lines)


def export_json(session: Session, *, pretty: bool = True) -> str:
    payload = session.to_dict()
    payload["exported_at"] = utc_timestamp()
    payload["format"] = "qwan-chat-transcript/1"
    if pretty:
        return json.dumps(payload, ensure_ascii=False, indent=2) + "\n"
    return json.dumps(payload, ensure_ascii=False, separators=(",", ":")) + "\n"


def export_transcript(session: Session, path: os.PathLike | str, fmt: Optional[str] = None) -> Path:
    """Write a Markdown or JSON transcript and return the written path."""
    target = Path(path).expanduser()
    chosen = (fmt or "").lower().lstrip(".")
    if not chosen:
        suffix = target.suffix.lower()
        if suffix in (".md", ".markdown"):
            chosen = "md"
        elif suffix == ".json":
            chosen = "json"
        else:
            chosen = "md"
    if chosen in ("md", "markdown"):
        content = export_markdown(session)
    elif chosen in ("json", "jsonl"):
        content = export_json(session, pretty=(chosen == "json"))
    else:
        raise ValueError(f"unsupported export format: {fmt!r} (use md or json)")
    _atomic_write(target, content)
    return target

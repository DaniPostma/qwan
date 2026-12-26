"""State store for the QWAN Studio project home view.

The model wraps project discovery, the polling file watcher, job status hooks,
quick-action command contracts and safe qwan.json editing behind one
framework-independent object.  Textual widgets, the standalone CLI and host
Studio shells can all drive the same model.
"""

from __future__ import annotations

import os
import time
from dataclasses import dataclass
from pathlib import Path
from typing import Any, Callable, Iterable, Mapping, Optional, Sequence

from .actions import (
    CommandContract,
    CommandExecutionError,
    CommandResult,
    CommandRunner,
    QuickAction,
    action_by_id,
    build_quick_actions,
)
from .config import (
    ConfigEditError,
    QwanJsonDocument,
    apply_config_edit,
)
from .discovery import build_project_snapshot
from .hooks import JobStatusHooks, JobTransition, WatchHooks
from .models import (
    ActivityEntry,
    JobStatus,
    ProjectSnapshot,
    ProjectStatus,
)
from .watcher import PollingFileWatcher, WatchEvent


StatusListener = Callable[[str, str], None]
SnapshotListener = Callable[[ProjectSnapshot], None]
RequestListener = Callable[[str, Mapping[str, Any]], bool]
ActivityListener = Callable[[Sequence[ActivityEntry]], None]


@dataclass(frozen=True)
class FilePreview:
    """Bounded text preview for a filetree selection."""

    rel_path: str
    path: str
    ok: bool = True
    error: str = ""
    size: int = 0
    text: str = ""
    lines: int = 0
    truncated: bool = False
    binary: bool = False

    def to_dict(self) -> dict[str, Any]:
        return {
            "rel_path": self.rel_path,
            "path": self.path,
            "ok": self.ok,
            "error": self.error,
            "size": self.size,
            "text": self.text,
            "lines": self.lines,
            "truncated": self.truncated,
            "binary": self.binary,
        }


@dataclass(frozen=True)
class ActionOutcome:
    """Result of triggering one quick action."""

    action: QuickAction
    ok: bool
    kind: str
    message: str
    job: Optional[JobStatus] = None
    result: Optional[CommandResult] = None
    target: str = ""
    preview: str = ""

    def to_dict(self) -> dict[str, Any]:
        return {
            "action": self.action.to_dict(),
            "ok": self.ok,
            "kind": self.kind,
            "message": self.message,
            "job": self.job.to_dict() if self.job else None,
            "result": self.result.to_dict() if self.result else None,
            "target": self.target,
            "preview": self.preview,
        }


class ProjectViewModel:
    """Observable state model for the project home view."""

    def __init__(
        self,
        root: Optional[str | os.PathLike[str]] = None,
        *,
        start: Optional[str | os.PathLike[str]] = None,
        explicit: Optional[str | os.PathLike[str]] = None,
        env: Optional[Mapping[str, str]] = None,
        config_path: Optional[str | os.PathLike[str]] = None,
        schema: Optional[dict[str, Any]] = None,
        max_tree_depth: int = 4,
        max_tree_entries: int = 800,
        max_models: int = 400,
        max_adapters: int = 200,
        max_traces: int = 100,
        max_jobs: int = 100,
        max_activity: int = 40,
        runner: Optional[CommandRunner] = None,
        watcher: Optional[PollingFileWatcher] = None,
        auto_watch: bool = True,
        poll_interval: float = 2.0,
    ) -> None:
        self._root_arg = root
        self._start = start
        self._explicit = explicit
        self._env = dict(env) if env is not None else None
        self._config_path = config_path
        self._schema = schema
        self._limits = {
            "max_tree_depth": max_tree_depth,
            "max_tree_entries": max_tree_entries,
            "max_models": max_models,
            "max_adapters": max_adapters,
            "max_traces": max_traces,
            "max_jobs": max_jobs,
            "max_activity": max_activity,
        }
        self.auto_watch = auto_watch
        self.poll_interval = max(0.2, float(poll_interval))
        self.job_hooks = JobStatusHooks()
        self.watch_hooks = WatchHooks()
        self._watcher: Optional[PollingFileWatcher] = watcher
        self._watcher_root = ""
        self._runner = runner
        self._snapshot: Optional[ProjectSnapshot] = None
        self._actions: tuple[QuickAction, ...] = ()
        self._status_message = ""
        self._status_tone = "info"
        self._last_error = ""
        self._selected_rel = ""
        self._live_activity: list[ActivityEntry] = []
        self._last_events: tuple[WatchEvent, ...] = ()
        self._refresh_count = 0
        self._snapshot_listeners: list[SnapshotListener] = []
        self._status_listeners: list[StatusListener] = []
        self._request_listeners: list[RequestListener] = []
        self._activity_listeners: list[ActivityListener] = []
        self._closed = False
        self._watcher_registered = False
        self.job_hooks.add_listener(self._on_job_transition)
        self.watch_hooks.add_listener(self._on_watch_events)
        if self._runner is not None:
            self._bind_runner(self._runner)
        self.refresh(reason="initial")

    # -- listener plumbing ------------------------------------------------
    def add_snapshot_listener(self, callback: SnapshotListener) -> Callable[[], None]:
        self._snapshot_listeners.append(callback)
        return lambda: self._remove_listener(self._snapshot_listeners, callback)

    def add_status_listener(self, callback: StatusListener) -> Callable[[], None]:
        self._status_listeners.append(callback)
        return lambda: self._remove_listener(self._status_listeners, callback)

    def add_request_listener(self, callback: RequestListener) -> Callable[[], None]:
        self._request_listeners.append(callback)
        return lambda: self._remove_listener(self._request_listeners, callback)

    def add_activity_listener(self, callback: ActivityListener) -> Callable[[], None]:
        self._activity_listeners.append(callback)
        return lambda: self._remove_listener(self._activity_listeners, callback)

    on_snapshot = add_snapshot_listener
    on_status = add_status_listener
    on_request = add_request_listener
    on_activity = add_activity_listener

    @staticmethod
    def _remove_listener(collection: list[Any], callback: Any) -> None:
        try:
            collection.remove(callback)
        except ValueError:
            pass

    # -- public state -----------------------------------------------------
    @property
    def snapshot(self) -> ProjectSnapshot:
        if self._snapshot is None:
            return self.refresh(reason="lazy")
        return self._snapshot

    @property
    def actions(self) -> tuple[QuickAction, ...]:
        if not self._actions:
            self._actions = build_quick_actions(self.snapshot)
        return self._actions

    @property
    def root(self) -> str:
        return self.snapshot.root

    @property
    def status_message(self) -> str:
        return self._status_message

    @property
    def status_tone(self) -> str:
        return self._status_tone

    @property
    def last_error(self) -> str:
        return self._last_error

    @property
    def selected_rel(self) -> str:
        return self._selected_rel

    @property
    def live_activity(self) -> tuple[ActivityEntry, ...]:
        return tuple(self._live_activity)

    @property
    def last_watch_events(self) -> tuple[WatchEvent, ...]:
        return self._last_events

    @property
    def watcher(self) -> Optional[PollingFileWatcher]:
        return self._watcher

    @property
    def runner(self) -> CommandRunner:
        if self._runner is None:
            runner = CommandRunner(
                self.snapshot.root,
                qwan_bin=None,
                env=self._env,
                hooks=self.job_hooks,
            )
            self._bind_runner(runner)
            self._runner = runner
        return self._runner

    def _bind_runner(self, runner: CommandRunner) -> None:
        runner.hooks = self.job_hooks
        try:
            runner.root = Path(self.snapshot.root)
        except Exception:
            pass

    def set_command_runner(self, runner: CommandRunner) -> None:
        self._runner = runner
        self._bind_runner(runner)

    def action(self, action_id: str) -> Optional[QuickAction]:
        return action_by_id(self.actions, action_id)

    def actions_for(self, category: str) -> tuple[QuickAction, ...]:
        return tuple(item for item in self.actions if item.category == category)

    def set_status(self, message: str, tone: str = "info") -> None:
        self._status_message = str(message)
        self._status_tone = str(tone)
        if tone == "error":
            self._last_error = str(message)
        for listener in list(self._status_listeners):
            try:
                listener(self._status_message, self._status_tone)
            except Exception:
                pass

    # -- refresh / watcher ------------------------------------------------
    def refresh(self, *, reason: str = "refresh") -> ProjectSnapshot:
        snapshot = build_project_snapshot(
            self._root_arg,
            start=self._start,
            explicit=self._explicit,
            env=self._env,
            config_path=self._config_path,
            schema=self._schema,
            **self._limits,
        )
        self._snapshot = snapshot
        self._refresh_count += 1
        self._actions = build_quick_actions(snapshot)
        root_changed = snapshot.root != self._watcher_root
        if self._watcher is not None and (root_changed or self._watcher_root == ""):
            self._watcher_root = snapshot.root
        if self.auto_watch:
            if self._watcher is None or root_changed:
                self._ensure_watcher(snapshot.root)
            elif not self._watcher_registered:
                self._watcher_registered = True
        if self._runner is not None and snapshot.root:
            try:
                self._runner.root = Path(snapshot.root)
            except Exception:
                pass
        self.job_hooks.update(snapshot.jobs)
        if reason != "initial":
            self.set_status(
                f"Refreshed {snapshot.name or snapshot.root} ({snapshot.status})",
                "info",
            )
        for listener in list(self._snapshot_listeners):
            try:
                listener(snapshot)
            except Exception as exc:
                self._last_error = f"snapshot listener failed: {type(exc).__name__}: {exc}"
        return snapshot

    def _ensure_watcher(self, root: str) -> None:
        try:
            watcher = PollingFileWatcher(root)
            watcher.prime()
        except Exception as exc:
            self._last_error = f"watcher unavailable: {exc}"
            self._watcher = None
            return
        self._watcher = watcher
        self._watcher_root = root
        self._watcher_registered = True

    def poll_watcher(self) -> list[WatchEvent]:
        """Poll the filesystem once; refresh snapshot if anything changed."""

        if self._closed:
            return []
        if self._watcher is None:
            if not self.auto_watch:
                return []
            self._ensure_watcher(self.snapshot.root)
            if self._watcher is None:
                return []
        try:
            events = self._watcher.poll()
        except Exception as exc:
            self._last_error = f"watcher poll failed: {exc}"
            return []
        if not events:
            return []
        self._last_events = tuple(events)
        self.watch_hooks.handle(events)
        self.refresh(reason="watch")
        return list(events)

    def _on_watch_events(self, events: Sequence[WatchEvent]) -> None:
        for event in events:
            label = event.rel_path or event.path
            self._record_activity(
                ActivityEntry(
                    timestamp=event.timestamp or time.time(),
                    kind=f"file.{event.kind}",
                    title=f"{event.kind} {label}",
                    detail=label,
                    path=label,
                    status=event.kind,
                )
            )
        self._notify_activity()

    def _on_job_transition(self, transition: JobTransition) -> None:
        job = transition.job
        self._record_activity(
            ActivityEntry(
                timestamp=job.updated_at or job.started_at or time.time(),
                kind=f"job.{transition.new_status}",
                title=f"{job.label or job.id} {transition.new_status}",
                detail=job.message or job.id,
                path=job.log_path or job.record_path,
                status=transition.new_status,
            )
        )
        self._notify_activity()

    def _record_activity(self, entry: ActivityEntry) -> None:
        self._live_activity.insert(0, entry)
        del self._live_activity[80:]

    def _notify_activity(self) -> None:
        merged = self.recent_activity()
        for listener in list(self._activity_listeners):
            try:
                listener(merged)
            except Exception:
                pass

    def recent_activity(self, limit: int = 40) -> tuple[ActivityEntry, ...]:
        seen: set[tuple[str, str, str]] = set()
        combined: list[ActivityEntry] = []
        for entry in list(self._live_activity) + list(self.snapshot.activity):
            key = (entry.kind, entry.title, entry.path)
            if key in seen:
                continue
            seen.add(key)
            combined.append(entry)
        combined.sort(key=lambda item: item.timestamp or 0.0, reverse=True)
        return tuple(combined[: max(1, int(limit))])

    # -- view requests ----------------------------------------------------
    def request_view(self, kind: str, payload: Optional[Mapping[str, Any]] = None) -> bool:
        data = dict(payload or {})
        data.setdefault("kind", kind)
        handled = False
        for listener in list(self._request_listeners):
            try:
                if listener(kind, data):
                    handled = True
            except Exception as exc:
                self._last_error = f"view listener failed: {type(exc).__name__}: {exc}"
        return handled

    # -- quick actions ----------------------------------------------------
    def execute_action(
        self,
        action_id: str,
        value: str = "",
        *,
        sync: bool = False,
        timeout: float = 120.0,
    ) -> ActionOutcome:
        action = self.action(action_id)
        if action is None:
            missing = QuickAction(
                id=action_id,
                label=action_id,
                description="unknown action",
                kind="unknown",
                enabled=False,
            )
            self.set_status(f"Unknown action: {action_id}", "error")
            return ActionOutcome(missing, False, "unknown", f"unknown action {action_id!r}")

        if not action.enabled:
            message = action.reason or "action is currently disabled"
            self.set_status(message, "warning")
            return ActionOutcome(action, False, action.kind, message)

        if action.kind == "internal":
            if action.target == "refresh" or action.id == "refresh":
                self.refresh(reason="action")
                message = "Project refreshed"
                self.set_status(message, "info")
                return ActionOutcome(action, True, "internal", message, target="refresh")
            message = f"internal action {action.target or action.id!r} has no handler"
            self.set_status(message, "warning")
            return ActionOutcome(action, False, "internal", message)

        if action.kind == "navigate":
            target = action.target or action.path
            if target:
                self.selected_rel = self._relative_to_root(target)
            handled = self.request_view(
                "navigate",
                {"target": action.target, "path": target, "action": action.to_dict()},
            )
            message = f"Opened {target}" if target else "Nothing to open"
            self.set_status(message, "info")
            return ActionOutcome(action, True, "navigate", message, target=target)

        if action.kind == "view":
            return self._execute_view_action(action, value)

        if action.kind == "command":
            input_needed = action.requires_input and "{value}" in action.command_display
            if input_needed:
                raw = value.strip()
                if not raw:
                    message = f"{action.label}: {action.prompt or 'input required'}"
                    self.set_status(message, "warning")
                    return ActionOutcome(action, False, "command", message)
                concrete = action.with_input(raw)
            else:
                concrete = action
            contract = concrete.contract
            if contract is None:
                message = f"{action.label}: missing command contract"
                self.set_status(message, "error")
                return ActionOutcome(concrete, False, "command", message)
            if contract.interactive or contract.uses_tui:
                handled = self.request_view(
                    "run_command",
                    {
                        "action": concrete.to_dict(),
                        "contract": contract.to_dict(),
                        "argv": list(self.runner.build_argv(contract)),
                    },
                )
                if handled:
                    message = f"Requested host command: {contract.display}"
                    self.set_status(message, "info")
                    return ActionOutcome(concrete, True, "command", message, target="host")
            if sync:
                try:
                    result = self.runner.run_sync(contract, timeout=timeout)
                except (CommandExecutionError, OSError) as exc:
                    message = f"{concrete.label} failed to launch: {exc}"
                    self.set_status(message, "error")
                    return ActionOutcome(concrete, False, "command", message)
                tone = "info" if result.ok else "error"
                message = (
                    f"{concrete.label} completed (exit {result.exit_code})"
                    if result.ok
                    else f"{concrete.label} failed: {result.error or result.exit_code}"
                )
                self.set_status(message, tone)
                if result.ok:
                    self.refresh(reason="action")
                return ActionOutcome(
                    concrete,
                    result.ok,
                    "command",
                    message,
                    result=result,
                    preview=(result.stdout or "") + (result.stderr or ""),
                )
            try:
                job = self.runner.spawn(
                    contract,
                    label=concrete.label,
                    kind=concrete.id,
                )
            except (CommandExecutionError, OSError) as exc:
                message = f"{concrete.label} failed to launch: {exc}"
                self.set_status(message, "error")
                return ActionOutcome(concrete, False, "command", message)
            ok = job.status not in ("failed",)
            message = (
                f"Started {concrete.label}: {contract.display}"
                if ok
                else f"{concrete.label} failed: {job.message}"
            )
            self.set_status(message, "info" if ok else "error")
            self.job_hooks.notify(job)
            return ActionOutcome(concrete, ok, "command", message, job=job, target=job.id)

        message = f"Unsupported action kind: {action.kind}"
        self.set_status(message, "error")
        return ActionOutcome(action, False, action.kind, message)

    def _execute_view_action(self, action: QuickAction, value: str) -> ActionOutcome:
        target = action.target or action.id
        if target == "config" or action.id == "edit_config":
            raw = value.strip()
            if not raw:
                handled = self.request_view(
                    "config",
                    {"action": action.to_dict(), "path": self.snapshot.config.path},
                )
                message = "Config editor requested" if handled else "Config editor is not available"
                self.set_status(message, "info")
                return ActionOutcome(action, True, "view", message, target="config")
            try:
                _document, summary = self.edit_config(raw)
            except ConfigEditError as exc:
                message = f"Config edit failed: {exc}"
                self.set_status(message, "error")
                return ActionOutcome(action, False, "view", message, target="config")
            message = f"Updated {summary.path or 'qwan.json'}"
            self.set_status(message, "info")
            return ActionOutcome(action, True, "view", message, target="config")
        if target == "logs" or action.id == "open_logs":
            path = action.path or self.latest_log_path()
            text = self.read_log_text(path) if path else ""
            handled = self.request_view(
                "logs",
                {"action": action.to_dict(), "path": path, "text": text},
            )
            message = f"Inspecting logs: {path}" if path else "No log files yet"
            self.set_status(message, "info")
            return ActionOutcome(action, handled or bool(path), "view", message, target="logs", preview=text)
        if target == "terminal" or action.id == "open_terminal":
            handled = self.request_view(
                "terminal",
                {
                    "action": action.to_dict(),
                    "cwd": self.snapshot.root,
                    "jobs": [job.to_dict() for job in self.snapshot.jobs[:8]],
                },
            )
            message = "Terminal drawer requested" if handled else "Terminal host is not available"
            self.set_status(message, "info")
            return ActionOutcome(action, handled, "view", message, target="terminal")
        if target == "settings" or action.id == "open_settings":
            handled = self.request_view(
                "settings",
                {
                    "action": action.to_dict(),
                    "workspace": self.snapshot.root,
                    "target": "settings",
                },
            )
            message = "Settings requested" if handled else "Settings view requested"
            self.set_status(message, "info")
            return ActionOutcome(action, True, "view", message, target="settings")
        handled = self.request_view(target, {"action": action.to_dict()})
        message = "Requested" if handled else f"No handler for view {target!r}"
        self.set_status(message, "info" if handled else "warning")
        return ActionOutcome(action, handled, "view", message, target=target)

    def edit_config(
        self,
        spec: str,
        raw: Optional[str] = None,
        *,
        unset: bool = False,
    ) -> tuple[QwanJsonDocument, Any]:
        """Apply one ``key = value`` edit (or unset) to qwan.json."""

        text = str(spec or "").strip()
        key = ""
        value_raw = raw
        if raw is None:
            if text.startswith("unset "):
                unset = True
                key = text[len("unset ") :].strip()
            elif text.startswith("-") and "=" not in text:
                unset = True
                key = text[1:].strip()
            elif "=" in text:
                key, value_raw = text.split("=", 1)
                key = key.strip()
                value_raw = value_raw.strip()
            else:
                raise ConfigEditError(
                    "expected 'key = value', '-key' to unset, or 'unset key'"
                )
        else:
            key = text
        if not key:
            raise ConfigEditError("config key is empty")
        document, summary = apply_config_edit(
            self.snapshot.root,
            key,
            "" if unset else (value_raw if value_raw is not None else ""),
            unset=unset,
            save=True,
        )
        self.refresh(reason="config")
        return document, summary

    def config_document(self) -> QwanJsonDocument:
        return QwanJsonDocument.for_root(self.snapshot.root)

    def save_config_document(self, document: QwanJsonDocument) -> Any:
        document.save(create=True)
        summary = document.summary()
        self.refresh(reason="config")
        return summary

    # -- previews / logs --------------------------------------------------
    def _root_path(self) -> Path:
        try:
            return Path(self.snapshot.root).expanduser().resolve()
        except OSError:
            return Path(self.snapshot.root).expanduser()

    def _relative_to_root(self, value: str) -> str:
        if not value:
            return ""
        candidate = Path(value).expanduser()
        if not candidate.is_absolute():
            return candidate.as_posix()
        try:
            return candidate.resolve().relative_to(self._root_path()).as_posix()
        except (OSError, ValueError):
            return str(candidate)

    def _safe_project_path(self, value: str) -> Path:
        root = self._root_path()
        candidate = Path(value).expanduser()
        resolved = candidate if candidate.is_absolute() else (root / candidate)
        try:
            resolved = resolved.resolve()
        except OSError:
            resolved = resolved.absolute()
        try:
            resolved.relative_to(root)
        except ValueError as exc:
            raise ValueError(f"path escapes project root: {value}") from exc
        return resolved

    def select_path(self, value: str) -> str:
        self._selected_rel = self._relative_to_root(value)
        return self._selected_rel

    def file_preview(
        self,
        rel_or_path: str,
        *,
        max_bytes: int = 65536,
        max_lines: int = 400,
    ) -> FilePreview:
        rel = self._relative_to_root(rel_or_path)
        try:
            path = self._safe_project_path(rel_or_path)
        except ValueError as exc:
            return FilePreview(rel_path=rel, path=str(rel_or_path), ok=False, error=str(exc))
        if not path.exists():
            return FilePreview(rel_path=rel, path=str(path), ok=False, error="file does not exist")
        if path.is_dir():
            try:
                names = sorted(entry.name for entry in path.iterdir())
            except OSError as exc:
                return FilePreview(rel_path=rel, path=str(path), ok=False, error=str(exc))
            listing = "\n".join(names[: max_lines])
            return FilePreview(
                rel_path=rel,
                path=str(path),
                ok=True,
                size=0,
                text=listing,
                lines=len(names),
                truncated=len(names) > max_lines,
            )
        try:
            size = path.stat().st_size
            with path.open("rb") as handle:
                raw = handle.read(max_bytes + 1)
        except OSError as exc:
            return FilePreview(rel_path=rel, path=str(path), ok=False, error=str(exc), size=0)
        truncated = len(raw) > max_bytes
        chunk = raw[:max_bytes]
        binary = b"\x00" in chunk
        if binary:
            return FilePreview(
                rel_path=rel,
                path=str(path),
                ok=True,
                size=size,
                text="(binary file not previewed)",
                lines=0,
                truncated=truncated,
                binary=True,
            )
        text = chunk.decode("utf-8", errors="replace")
        lines = text.splitlines()
        line_truncated = len(lines) > max_lines
        if line_truncated:
            lines = lines[:max_lines]
        return FilePreview(
            rel_path=rel,
            path=str(path),
            ok=True,
            size=size,
            text="\n".join(lines),
            lines=len(lines),
            truncated=truncated or line_truncated,
            binary=False,
        )

    def latest_log_path(self) -> str:
        root = self._root_path()
        candidates: list[Path] = []
        for directory in (root / ".qwan" / "logs", root / ".qwan", root):
            try:
                if directory.is_dir():
                    for entry in directory.iterdir():
                        if entry.is_file() and entry.suffix.lower() == ".log":
                            candidates.append(entry)
            except OSError:
                continue
        if not candidates:
            return ""
        candidates.sort(key=lambda item: item.stat().st_mtime if item.exists() else 0.0, reverse=True)
        return str(candidates[0])

    def read_log_text(self, path: Optional[str] = None, *, max_lines: int = 240) -> str:
        target = path or self.latest_log_path()
        if not target:
            return ""
        try:
            resolved = self._safe_project_path(target)
        except ValueError:
            return f"Refusing to read outside project: {target}"
        try:
            if not resolved.is_file():
                return ""
            raw = resolved.read_bytes()
        except OSError as exc:
            return f"Cannot read log: {exc}"
        text = raw.decode("utf-8", errors="replace")
        lines = text.splitlines()
        if len(lines) > max_lines:
            lines = lines[-max_lines:]
            return "... (earlier lines omitted)\n" + "\n".join(lines)
        return "\n".join(lines)

    def close(self) -> None:
        self._closed = True


__all__ = [
    "ActionOutcome",
    "ActivityListener",
    "FilePreview",
    "ProjectViewModel",
    "RequestListener",
    "SnapshotListener",
    "StatusListener",
]

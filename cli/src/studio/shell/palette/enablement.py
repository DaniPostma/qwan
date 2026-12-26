"""Derive truthful command enablement from host state snapshots.

The palette never lies about availability: rules attach a concrete
``disabled: <reason>`` string and background state updates refresh entries
without closing the palette or moving selection.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Iterable, Mapping, Optional

from .models import PaletteCommand


@dataclass(frozen=True)
class EnablementContext:
    """Snapshot of host state that gates Studio actions."""

    project_open: bool = True
    model_target: str = ""
    index_ready: bool = False
    query_running: bool = False
    ingest_running: bool = False
    compile_running: bool = False
    training_running: bool = False
    read_only: bool = False
    plugin_commands_loading: bool = False
    extra: Mapping[str, Any] = None  # type: ignore[assignment]

    def __post_init__(self) -> None:
        if self.extra is None:
            object.__setattr__(self, "extra", {})

    @classmethod
    def from_context(cls, context: Any) -> "EnablementContext":
        """Best-effort snapshot from a ShellViewContext-like object."""

        extra = getattr(context, "extra", None)
        extra_map = extra if isinstance(extra, Mapping) else {}
        status = getattr(context, "status", None)
        status_state = str(getattr(status, "state", "") or "").lower()
        value = getattr(status, "state", None)
        if value is not None and not isinstance(value, str):
            status_state = str(getattr(value, "value", value)).lower()
        project_open = bool(extra_map.get("project_open", bool(getattr(context, "project_name", "") or extra_map.get("project_path", ""))))
        if "project_open" in extra_map:
            project_open = bool(extra_map["project_open"])
        index_ready = bool(extra_map.get("index_ready", False))
        return cls(
            project_open=project_open,
            model_target=str(extra_map.get("model_target", getattr(context, "model_target", "") or "")),
            index_ready=index_ready,
            query_running=bool(extra_map.get("query_running", False)),
            ingest_running=bool(extra_map.get("ingest_running", False)),
            compile_running=bool(extra_map.get("compile_running", False)),
            training_running=bool(
                extra_map.get("training_running", status_state == "running" and extra_map.get("active_job") == "train")
            ),
            read_only=bool(extra_map.get("read_only", False)),
            plugin_commands_loading=bool(extra_map.get("plugin_commands_loading", False)),
            extra=dict(extra_map),
        )


Rule = Callable[[PaletteCommand, EnablementContext], Optional[str]]


def _prefixes(command_id: str, prefixes: Iterable[str]) -> bool:
    return any(command_id == p or command_id.startswith(p) for p in prefixes)


def _no_project_reason(command: PaletteCommand, ctx: EnablementContext) -> Optional[str]:
    if ctx.project_open:
        return None
    navigable = _prefixes(
        command.id,
        (
            "go.",
            "help.",
            "view.",
            "plugins.",
            "settings.",
            "onboarding.",
            "project.new",
            "project.open",
            "project.recent",
        ),
    )
    if navigable:
        return None
    return "disabled: no project open"


def _read_only_reason(command: PaletteCommand, ctx: EnablementContext) -> Optional[str]:
    if not ctx.read_only:
        return None
    if command.destructive or _prefixes(
        command.id,
        (
            "retrieval.add-source",
            "ingest.",
            "index.",
            "retrieval.rebuild-index",
            "compile.start",
            "train.start",
            "query.run",
            "chat.new",
            "settings.reset",
            "run.prompt",
        ),
    ):
        if command.id.startswith("ingest.") and command.id in (
            "ingest.pause",
            "ingest.resume",
            "ingest.cancel-item",
            "ingest.clear-completed",
        ):
            return None
        return "disabled: read-only session"
    return None


def _query_reason(command: PaletteCommand, ctx: EnablementContext) -> Optional[str]:
    if not ctx.query_running:
        return None
    if _prefixes(
        command.id,
        (
            "index.",
            "retrieval.rebuild-index",
            "retrieval.remove-source",
            "chunk.edit-chunking",
            "query.run",
            "query.rerun",
            "rag.regenerate",
            "rag.choose-model",
            "score.view-weights",
        ),
    ):
        return "disabled: query running"
    return None


def _ingest_reason(command: PaletteCommand, ctx: EnablementContext) -> Optional[str]:
    if not ctx.ingest_running:
        return None
    if _prefixes(
        command.id,
        (
            "retrieval.add-source",
            "retrieval.remove-source",
            "ingest.start",
            "ingest.resume",
            "chunk.edit-chunking",
            "index.build",
            "index.verify",
            "retrieval.rebuild-index",
        ),
    ):
        return "disabled: ingest running"
    return None


def _compile_reason(command: PaletteCommand, ctx: EnablementContext) -> Optional[str]:
    if not ctx.compile_running:
        return None
    if _prefixes(command.id, ("compile.start", "compile.validate")):
        return "disabled: compile running"
    return None


def _train_reason(command: PaletteCommand, ctx: EnablementContext) -> Optional[str]:
    if not ctx.training_running:
        return None
    if _prefixes(command.id, ("train.start", "train.resume")):
        return "disabled: training running"
    return None


def _index_reason(command: PaletteCommand, ctx: EnablementContext) -> Optional[str]:
    if ctx.index_ready:
        return None
    if _prefixes(
        command.id,
        (
            "query.run",
            "query.rerun",
            "query.cancel",
            "query.clear-history",
            "score.",
            "rag.toggle",
            "rag.regenerate",
            "rag.stop",
            "rag.copy-answer",
            "rag.open-citations",
            "explain.",
            "index.verify",
            "index.delete",
            "index.rename",
            "index.export-metadata",
            "chunk.browse",
            "chunk.preview-span",
            "chunk.filter-outliers",
        ),
    ):
        return "disabled: no index yet"
    return None


def _model_reason(command: PaletteCommand, ctx: EnablementContext) -> Optional[str]:
    if str(ctx.model_target or "").strip():
        return None
    if _prefixes(command.id, ("run.prompt", "run.cancel", "chat.new", "chat.citations", "rag.choose-model")):
        return "disabled: no model configured"
    return None


DEFAULT_RULES: tuple[Rule, ...] = (
    _no_project_reason,
    _read_only_reason,
    _query_reason,
    _ingest_reason,
    _compile_reason,
    _train_reason,
    _index_reason,
    _model_reason,
)


def disabled_reason_for(
    command: PaletteCommand,
    ctx: EnablementContext,
    *,
    rules: Iterable[Rule] = DEFAULT_RULES,
) -> Optional[str]:
    """Return the first matching disabled reason, or ``None`` if runnable."""

    for rule in rules:
        reason = rule(command, ctx)
        if reason:
            return reason
    return None


def apply_enablement(
    controller: Any,
    ctx: EnablementContext | Mapping[str, Any] | None = None,
    *,
    rules: Iterable[Rule] = DEFAULT_RULES,
) -> list[dict[str, Any]]:
    """Apply enablement rules to Studio commands and refresh the palette.

    Plugin commands and commands intentionally disabled at registration are
    left untouched.  Returns the list of changed commands.
    """

    if ctx is None:
        snapshot = EnablementContext()
    elif isinstance(ctx, EnablementContext):
        snapshot = ctx
    elif isinstance(ctx, Mapping):
        snapshot = EnablementContext(**dict(ctx))
    else:
        snapshot = EnablementContext.from_context(ctx)

    registry = getattr(controller, "registry", None)
    if registry is None:
        return []
    changes: list[dict[str, Any]] = []
    for command in list(registry.all(include_disabled=True)):
        if command.source != "studio":
            continue
        reason = disabled_reason_for(command, snapshot, rules=rules)
        wanted_enabled = reason is None
        wanted_reason = reason or ""
        if command.enabled != wanted_enabled or command.disabled_reason != wanted_reason:
            if registry.update_enabled(command.id, wanted_enabled, wanted_reason):
                changes.append(
                    {
                        "id": command.id,
                        "enabled": wanted_enabled,
                        "disabled_reason": wanted_reason,
                    }
                )
    if hasattr(controller, "model") and controller.model.state.open:
        controller.model.refresh_enablement()
    return changes


__all__ = [
    "DEFAULT_RULES",
    "EnablementContext",
    "Rule",
    "apply_enablement",
    "disabled_reason_for",
]

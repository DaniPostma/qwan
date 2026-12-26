"""Shared action records and action-row rendering for state presentation widgets.

This internal module keeps :mod:`empty_state`, :mod:`loading_state` and
:mod:`error_state` consistent: the same normalisation rules, keyboard/mouse
hit geometry, and state-aware button styling apply to all three.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any, Callable, Dict, List, Mapping, Optional, Sequence, Tuple

from .base import Line
from .theme import display_width


@dataclass
class StateAction:
    """One action button shown by an empty/loading/error state widget."""

    label: str
    value: Any = ""
    tone: str = "accent"  # accent | default | danger | success | warning | info
    disabled: bool = False
    on_action: Optional[Callable[..., Any]] = None
    data: Any = None

    @property
    def text(self) -> str:
        return self.label


def normalize_actions(actions: Any) -> List[StateAction]:
    """Coerce supported action forms into :class:`StateAction` records."""
    if actions is None:
        return []
    if isinstance(actions, StateAction):
        return [actions]
    if isinstance(actions, str):
        return [StateAction(label=actions, value=actions, data=actions)]
    if isinstance(actions, Mapping):
        if any(key in actions for key in ("label", "text", "value", "on_action")):
            actions = [actions]
        else:
            result: List[StateAction] = []
            for key, value in actions.items():
                if isinstance(value, StateAction):
                    if value.value in ("", None):
                        value.value = key
                    if not value.label:
                        value.label = str(key)
                    result.append(value)
                elif isinstance(value, Mapping):
                    result.append(
                        StateAction(
                            label=str(value.get("label", value.get("text", key))),
                            value=value.get("value", value.get("id", key)),
                            tone=str(value.get("tone", value.get("style", "accent")) or "accent"),
                            disabled=bool(value.get("disabled", False)),
                            on_action=value.get("on_action", value.get("on_click")),
                            data=value.get("data", value),
                        )
                    )
                else:
                    result.append(StateAction(label=str(key), value=value, data=value))
            return result
    if not isinstance(actions, Sequence):
        try:
            actions = list(actions)
        except Exception:
            return []
    result = []
    for index, item in enumerate(actions):
        if isinstance(item, StateAction):
            result.append(item)
        elif isinstance(item, Mapping):
            label = item.get("label", item.get("text", item.get("name", f"Action {index + 1}")))
            result.append(
                StateAction(
                    label=str(label),
                    value=item.get("value", item.get("id", item.get("action", label))),
                    tone=str(item.get("tone", item.get("style", "accent")) or "accent"),
                    disabled=bool(item.get("disabled", False)),
                    on_action=item.get("on_action", item.get("on_click")),
                    data=item.get("data", item),
                )
            )
        elif isinstance(item, (tuple, list)) and item:
            label = str(item[0])
            value = item[1] if len(item) > 1 else label
            tone = str(item[2]) if len(item) > 2 and item[2] else "accent"
            disabled = bool(item[3]) if len(item) > 3 else False
            result.append(StateAction(label=label, value=value, tone=tone, disabled=disabled, data=item))
        elif isinstance(item, str):
            result.append(StateAction(label=item, value=item, data=item))
        else:
            label = getattr(item, "label", getattr(item, "text", f"Action {index + 1}"))
            result.append(
                StateAction(
                    label=str(label),
                    value=getattr(item, "value", getattr(item, "id", label)),
                    tone=str(getattr(item, "tone", "accent") or "accent"),
                    disabled=bool(getattr(item, "disabled", False)),
                    on_action=getattr(item, "on_action", None),
                    data=getattr(item, "data", item),
                )
            )
    return result


def build_actions(
    actions: Any = None,
    *,
    action_label: str = "",
    on_action: Optional[Callable[..., Any]] = None,
    secondary_label: str = "",
    on_secondary: Optional[Callable[..., Any]] = None,
) -> List[StateAction]:
    """Combine an explicit action list with primary/secondary shortcuts."""
    result = normalize_actions(actions)
    if not result and action_label:
        result.append(
            StateAction(
                label=str(action_label),
                value="primary",
                tone="accent",
                on_action=on_action,
                data=action_label,
            )
        )
    elif result and action_label and all(action.label != action_label for action in result):
        result.append(
            StateAction(
                label=str(action_label),
                value="primary",
                tone="accent",
                on_action=on_action,
                data=action_label,
            )
        )
    if secondary_label and all(action.label != secondary_label for action in result):
        result.append(
            StateAction(
                label=str(secondary_label),
                value="secondary",
                tone="default",
                on_action=on_secondary,
                data=secondary_label,
            )
        )
    return result


def _focus_highlight(widget: Any) -> bool:
    """Whether focus should remain visible over a semantic state widget."""
    state = widget.state
    if state == "focus":
        return True
    return bool(getattr(widget, "focused", False)) and state in {"empty", "error", "loading"}


def action_style(widget: Any, action: StateAction, *, selected: bool, hovered: bool) -> str:
    """Resolve the Rich style for an action button segment."""
    state = widget.state
    if action.disabled or state == "disabled":
        return widget.style("text_subtle", dim=True)
    token_map = {
        "accent": "accent",
        "default": "text",
        "neutral": "text",
        "danger": "error",
        "error": "error",
        "success": "success",
        "warning": "warning",
        "info": "info",
    }
    token = token_map.get((action.tone or "accent").lower(), "accent")
    if selected:
        if state == "focus" or _focus_highlight(widget):
            return widget.style("focus", bg="selection", bold=True)
        if state == "active":
            return widget.style("accent", bg="accent_soft", bold=True, reverse=True)
        if state == "hover":
            return widget.style("accent_hover", bg="accent_soft", bold=True)
        if state == "error":
            return widget.style("error", bg="error_soft", bold=True)
        if state == "loading":
            return widget.style("info", bg="info_soft", bold=True)
        return widget.style("accent", bg="accent_soft", bold=True)
    if hovered or state == "hover":
        return widget.style(token, bg="hover", bold=True)
    if state == "error" and token == "text":
        return widget.style("text")
    return widget.style(token)


def render_action_rows(
    widget: Any,
    actions: Sequence[StateAction],
    *,
    selected: int,
    hovered: Optional[int],
    content_width: int,
    align: str = "center",
) -> List[Tuple[Line, List[Tuple[int, int, int]]]]:
    """Lay actions into wrapped rows.

    Returns ``(line, spans)`` tuples where each span is
    ``(action_index, start_col, end_col)`` relative to the line start.
    """
    content_width = max(1, int(content_width))
    if not actions:
        return []
    entries: List[Tuple[int, str, int]] = []
    for index, action in enumerate(actions):
        marker = widget.resolver.glyph("selected", ">") if index == selected else " "
        label_room = max(1, content_width - 4)
        label = widget.resolver.truncate(action.label or " ", label_room)
        text = f"{marker} [{label}]"
        if display_width(text) > content_width:
            text = widget.resolver.truncate(text, content_width, ellipsis=widget.resolver.glyph("ellipsis", "..."))
        entries.append((index, text, display_width(text)))

    rows: List[List[Tuple[int, str, int]]] = []
    current: List[Tuple[int, str, int]] = []
    current_width = 0
    for entry in entries:
        text_width = entry[2]
        gap = 1 if current else 0
        if current and current_width + gap + text_width > content_width:
            rows.append(current)
            current = []
            current_width = 0
            gap = 0
        current.append(entry)
        current_width += gap + text_width
    if current:
        rows.append(current)

    laid_out: List[Tuple[Line, List[Tuple[int, int, int]]]] = []
    for row_entries in rows:
        row_width = sum(item[2] for item in row_entries) + max(0, len(row_entries) - 1)
        pad_left = max(0, (content_width - row_width) // 2) if align == "center" else 0
        line = Line(" " * pad_left)
        offset = 0
        spans: List[Tuple[int, int, int]] = []
        for position, (index, text, text_width) in enumerate(row_entries):
            if position:
                line.add(" ")
                offset += 1
            start_col = pad_left + offset
            action = actions[index]
            style = action_style(
                widget,
                action,
                selected=index == selected,
                hovered=index == hovered,
            )
            line.add(text, style)
            spans.append((index, start_col, start_col + text_width))
            offset += text_width
        laid_out.append((line, spans))
    return laid_out


def first_enabled(actions: Sequence[StateAction], start: int = 0, step: int = 1) -> int:
    """Return the next enabled action index, wrapping around."""
    if not actions:
        return 0
    count = len(actions)
    if not any(not action.disabled for action in actions):
        return max(0, min(int(start), count - 1))
    index = int(start) % count
    for _ in range(count):
        if not actions[index].disabled:
            return index
        index = (index + step) % count
    return 0


def invoke_callback(callback: Any, *args: Any) -> Any:
    """Call ``callback`` tolerating narrower callback signatures."""
    if callback is None:
        return None
    try:
        return callback(*args)
    except TypeError:
        if len(args) >= 2:
            try:
                return callback(args[0], args[-1])
            except TypeError:
                pass
        if args:
            try:
                return callback(args[0])
            except TypeError:
                pass
        try:
            return callback()
        except TypeError:
            return None


def wrap_state_text(widget: Any, text: Any, width: int, style: str) -> List[Line]:
    """Wrap plain state text to ``width`` and apply a single style."""
    from .theme import wrap_text

    width = max(1, int(width))
    raw = "" if text is None else str(text)
    if not raw:
        return []
    ellipsis = widget.resolver.glyph("ellipsis", "...")
    result: List[Line] = []
    for paragraph in raw.replace("\r\n", "\n").replace("\r", "\n").split("\n"):
        if paragraph == "":
            result.append(Line("", style))
            continue
        for chunk in wrap_text(paragraph, width) or [""]:
            result.append(Line(widget.resolver.truncate(chunk, width, ellipsis=ellipsis), style))
    return result


__all__ = [
    "StateAction",
    "action_style",
    "build_actions",
    "first_enabled",
    "invoke_callback",
    "normalize_actions",
    "render_action_rows",
    "wrap_state_text",
]

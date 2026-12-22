"""Custom Messages between TUI widgets and screens.

Widgets emit intent; screens and the app handle it. No widget reaches into the
client or engine directly.
"""

from __future__ import annotations

from textual.message import Message


class RowActivated(Message):
    """A row in a list/table was activated (Enter/double-click)."""

    def __init__(self, ref: str, label: str, source: str) -> None:
        super().__init__()
        self.ref = ref
        self.label = label
        self.source = source


class NodeFocused(Message):
    """A proof node gained focus; the inspector should update."""

    def __init__(self, proof_id: str, node_id: str, kind: str, label: str) -> None:
        super().__init__()
        self.proof_id = proof_id
        self.node_id = node_id
        self.kind = kind
        self.label = label


class CommandInvoked(Message):
    """A registry command was invoked from a toolbar button, palette or key."""

    def __init__(self, command_id: str, context: dict[str, object] | None = None) -> None:
        super().__init__()
        self.command_id = command_id
        self.context = context or {}


class DraftChanged(Message):
    """A form/ask draft changed; debounced persistence handled by the screen."""

    def __init__(self, kind: str, ref: str, content: str) -> None:
        super().__init__()
        self.kind = kind
        self.ref = ref
        self.content = content


class ResizeClassChanged(Message):
    """The responsive resize class changed (narrow/small/medium/wide/ultra)."""

    def __init__(self, resize_class: str, width: int, height: int) -> None:
        super().__init__()
        self.resize_class = resize_class
        self.width = width
        self.height = height

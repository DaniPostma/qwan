"""Built-in default-mode and Vim-mode keymaps for QWAN.

Default mode is arrow/function-key driven; Vim mode adds modal bindings in
``vim.normal``, ``vim.insert``, ``vim.visual`` and ``vim.command`` scopes.
Every Vim-only action has a non-Vim fallback listed in
:data:`NON_VIM_FALLBACKS` and bound in the default/global scopes.
"""

from __future__ import annotations

from typing import Iterable

from .keymap import Binding, KeyContext, KeymapRegistry, Mode, Scope

__all__ = [
    "NON_VIM_FALLBACKS",
    "GLOBAL_BINDINGS",
    "DEFAULT_BINDINGS",
    "VIM_NORMAL_BINDINGS",
    "VIM_INSERT_BINDINGS",
    "VIM_VISUAL_BINDINGS",
    "VIM_COMMAND_BINDINGS",
    "CONTEXT_BINDINGS",
    "register_global_bindings",
    "register_default_bindings",
    "register_vim_bindings",
    "register_context_bindings",
    "build_default_keymap",
    "build_vim_keymap",
    "fallback_chords_for",
    "active_hint_bindings",
]


# Action -> non-Vim fallback chords.  These are guaranteed to be bound in the
# default/global scopes so a user who leaves Vim mode keeps every capability.
NON_VIM_FALLBACKS: dict[str, tuple[str, ...]] = {
    "nav.up": ("Up",),
    "nav.down": ("Down",),
    "nav.left": ("Left",),
    "nav.right": ("Right",),
    "nav.top": ("Home",),
    "nav.bottom": ("End",),
    "nav.page_up": ("PageUp",),
    "nav.page_down": ("PageDown",),
    "nav.next": ("Ctrl-N",),
    "nav.prev": ("Ctrl-Shift-N",),
    "nav.back": ("Escape", "Alt-Left"),
    "nav.forward": ("Alt-Right",),
    "nav.open": ("Enter",),
    "nav.toggle": ("Space",),
    "search.open": ("Ctrl-F", "/"),
    "search.next_result": ("F3",),
    "search.prev_result": ("Shift-F3",),
    "command.open": (":", "Ctrl-Shift-P"),
    "help.open": ("F1", "?"),
    "focus.next": ("Tab",),
    "focus.prev": ("Shift-Tab",),
    "edit.yank": ("Ctrl-Shift-C",),
    "edit.delete": ("Delete",),
    "edit.delete_forward": ("Delete",),
    "edit.delete_char": ("Delete",),
    "edit.paste": ("Ctrl-V",),
    "edit.paste_after": ("Ctrl-V",),
    "edit.change": ("Ctrl-Shift-W",),
    "edit.undo": ("Ctrl-Z",),
    "edit.redo": ("Ctrl-Y",),
    "edit.delete_word": ("Ctrl-W",),
    "edit.delete_to_start": ("Ctrl-U",),
    "edit.delete_to_end": ("Ctrl-K",),
    "edit.line_start": ("Ctrl-A",),
    "edit.line_end": ("Ctrl-E",),
    "edit.select_all": ("Ctrl-A",),
    "edit.backspace": ("Backspace",),
    "input.submit": ("Enter",),
    "input.complete": ("Tab",),
    "input.newline": ("Alt-Enter",),
    "view.zoom_in": ("+",),
    "view.zoom_out": ("-",),
    "view.zoom_reset": ("0",),
    "view.refresh": ("Ctrl-R",),
    "train.pause_resume": ("Space",),
    "train.restart": ("Ctrl-R",),
    "train.save_checkpoint": ("Ctrl-S",),
}


# Binding tuples: (chord, action, description, group)
_GLOBAL: tuple[tuple[str, str, str, str], ...] = (
    ("Ctrl-Q", "app.quit", "Quit", "Application"),
    ("Ctrl-C", "app.cancel", "Cancel / interrupt", "Application"),
    ("F1", "help.open", "Help", "Help"),
    ("Ctrl-P", "palette.open", "Command palette", "Application"),
    ("Ctrl-Shift-P", "command.open", "Command line", "Application"),
    ("Tab", "focus.next", "Next field", "Focus"),
    ("Shift-Tab", "focus.prev", "Previous field", "Focus"),
    ("Escape", "nav.back", "Back / close", "Navigation"),
    ("Ctrl-Shift-C", "edit.yank", "Copy selection", "Editing"),
    ("Delete", "edit.delete", "Delete selection", "Editing"),
    ("Ctrl-V", "edit.paste", "Paste", "Editing"),
    ("Ctrl-Shift-W", "edit.change", "Change selection", "Editing"),
    ("Ctrl-Z", "edit.undo", "Undo", "Editing"),
    ("Ctrl-Y", "edit.redo", "Redo", "Editing"),
)

_DEFAULT: tuple[tuple[str, str, str, str], ...] = (
    ("Up", "nav.up", "Up", "Navigation"),
    ("Down", "nav.down", "Down", "Navigation"),
    ("Left", "nav.left", "Left", "Navigation"),
    ("Right", "nav.right", "Right", "Navigation"),
    ("Home", "nav.top", "Top", "Navigation"),
    ("End", "nav.bottom", "Bottom", "Navigation"),
    ("PageUp", "nav.page_up", "Page up", "Navigation"),
    ("PageDown", "nav.page_down", "Page down", "Navigation"),
    ("Alt-Left", "nav.back", "Back", "Navigation"),
    ("Alt-Right", "nav.forward", "Forward", "Navigation"),
    ("Enter", "nav.open", "Open / select", "Navigation"),
    ("Space", "nav.toggle", "Toggle", "Navigation"),
    ("Ctrl-F", "search.open", "Find", "Search"),
    ("/", "search.open", "Search", "Search"),
    ("F3", "search.next_result", "Next match", "Search"),
    ("Shift-F3", "search.prev_result", "Previous match", "Search"),
    (":", "command.open", "Command line", "Application"),
    ("?", "help.open", "Help", "Help"),
    ("Ctrl-R", "view.refresh", "Refresh", "View"),
    ("Ctrl-A", "edit.select_all", "Select all", "Editing"),
    ("Ctrl-B", "panel.sidebar.toggle", "Toggle sidebar", "View"),
    ("Ctrl-J", "panel.inspector.toggle", "Toggle inspector", "View"),
    ("Ctrl-N", "nav.next", "Next panel", "Focus"),
    ("Ctrl-Shift-N", "nav.prev", "Previous panel", "Focus"),
)

_VIM_NORMAL: tuple[tuple[str, str, str, str], ...] = (
    ("j", "nav.down", "Down", "Navigation"),
    ("k", "nav.up", "Up", "Navigation"),
    ("h", "nav.left", "Left", "Navigation"),
    ("l", "nav.right", "Right", "Navigation"),
    ("g g", "nav.top", "Top", "Navigation"),
    ("G", "nav.bottom", "Bottom", "Navigation"),
    ("Ctrl-D", "nav.page_down", "Page down", "Navigation"),
    ("Ctrl-U", "nav.page_up", "Page up", "Navigation"),
    ("Ctrl-F", "nav.page_down", "Page down", "Navigation"),
    ("Ctrl-B", "nav.page_up", "Page up", "Navigation"),
    ("w", "nav.next", "Next item", "Navigation"),
    ("b", "nav.prev", "Previous item", "Navigation"),
    ("Space", "nav.toggle", "Toggle", "Navigation"),
    ("/", "search.open", "Search", "Search"),
    ("n", "search.next_result", "Next match", "Search"),
    ("N", "search.prev_result", "Previous match", "Search"),
    (":", "command.open", "Command line", "Application"),
    ("?", "help.open", "Help", "Help"),
    ("i", "vim.insert", "Insert before cursor", "Vim"),
    ("a", "vim.append", "Append after cursor", "Vim"),
    ("v", "vim.visual", "Visual mode", "Vim"),
    ("V", "vim.visual_line", "Visual-line mode", "Vim"),
    ("y", "edit.yank", "Yank selection", "Editing"),
    ("d", "edit.delete", "Delete selection", "Editing"),
    ("x", "edit.delete_char", "Delete character", "Editing"),
    ("p", "edit.paste_after", "Paste after", "Editing"),
    ("u", "edit.undo", "Undo", "Editing"),
    ("Ctrl-R", "edit.redo", "Redo", "Editing"),
)

_VIM_INSERT: tuple[tuple[str, str, str, str], ...] = (
    ("Escape", "vim.normal", "Normal mode", "Vim"),
    ("Backspace", "edit.backspace", "Delete backward", "Editing"),
    ("Delete", "edit.delete_forward", "Delete forward", "Editing"),
    ("Ctrl-H", "edit.backspace", "Delete backward", "Editing"),
    ("Ctrl-W", "edit.delete_word", "Delete word", "Editing"),
    ("Ctrl-U", "edit.delete_to_start", "Delete to line start", "Editing"),
    ("Ctrl-K", "edit.delete_to_end", "Delete to line end", "Editing"),
    ("Ctrl-V", "edit.paste", "Paste", "Editing"),
    ("Enter", "input.submit", "Submit", "Input"),
    ("Tab", "input.complete", "Complete", "Input"),
    ("Alt-Enter", "input.newline", "Insert newline", "Input"),
)

_VIM_VISUAL: tuple[tuple[str, str, str, str], ...] = (
    ("Escape", "vim.normal", "Normal mode", "Vim"),
    ("v", "vim.normal", "Exit visual mode", "Vim"),
    ("V", "vim.visual_line", "Visual-line mode", "Vim"),
    ("j", "nav.down", "Down", "Navigation"),
    ("k", "nav.up", "Up", "Navigation"),
    ("h", "nav.left", "Left", "Navigation"),
    ("l", "nav.right", "Right", "Navigation"),
    ("g g", "nav.top", "Top", "Navigation"),
    ("G", "nav.bottom", "Bottom", "Navigation"),
    ("y", "edit.yank", "Yank selection", "Editing"),
    ("d", "edit.delete", "Delete selection", "Editing"),
    ("x", "edit.delete_char", "Delete character", "Editing"),
    ("c", "edit.change", "Change selection", "Editing"),
    ("p", "edit.paste", "Paste", "Editing"),
    ("u", "edit.undo", "Undo", "Editing"),
    ("Ctrl-R", "edit.redo", "Redo", "Editing"),
    ("/", "search.open", "Search", "Search"),
    (":", "command.open", "Command line", "Application"),
)

_VIM_COMMAND: tuple[tuple[str, str, str, str], ...] = (
    ("Escape", "vim.normal", "Cancel command", "Vim"),
    ("Enter", "command.execute", "Run command", "Command"),
    ("Backspace", "command.backspace", "Delete backward", "Command"),
    ("Ctrl-H", "command.backspace", "Delete backward", "Command"),
    ("Tab", "command.complete", "Complete command", "Command"),
    ("Up", "command.history_prev", "Previous command", "Command"),
    ("Down", "command.history_next", "Next command", "Command"),
    ("Ctrl-U", "command.clear_line", "Clear command line", "Command"),
)

_INPUT_DEFAULT: tuple[tuple[str, str, str, str], ...] = (
    ("Enter", "input.submit", "Submit", "Input"),
    ("Alt-Enter", "input.newline", "Insert newline", "Input"),
    ("Tab", "input.complete", "Complete", "Input"),
    ("Backspace", "edit.backspace", "Delete backward", "Editing"),
    ("Delete", "edit.delete_forward", "Delete forward", "Editing"),
    ("Ctrl-A", "edit.line_start", "Line start", "Editing"),
    ("Ctrl-E", "edit.line_end", "Line end", "Editing"),
    ("Ctrl-U", "edit.delete_to_start", "Delete to line start", "Editing"),
    ("Ctrl-K", "edit.delete_to_end", "Delete to line end", "Editing"),
    ("Ctrl-W", "edit.delete_word", "Delete word", "Editing"),
    ("Ctrl-Left", "edit.word_left", "Previous word", "Editing"),
    ("Ctrl-Right", "edit.word_right", "Next word", "Editing"),
)

_CONTEXTS: tuple[tuple[str, Mode | None, tuple[tuple[str, str, str, str], ...]], ...] = (
    (
        Scope.DIALOG,
        None,
        (
            ("Escape", "dialog.close", "Close dialog", "Dialog"),
            ("Enter", "dialog.confirm", "Confirm", "Dialog"),
        ),
    ),
    (
        Scope.SEARCH,
        None,
        (
            ("Escape", "search.cancel", "Cancel search", "Search"),
            ("Enter", "search.submit", "Search", "Search"),
            ("Up", "search.prev_result", "Previous match", "Search"),
            ("Down", "search.next_result", "Next match", "Search"),
            ("F3", "search.next_result", "Next match", "Search"),
            ("Shift-F3", "search.prev_result", "Previous match", "Search"),
        ),
    ),
    (
        Scope.PALETTE,
        None,
        (
            ("Escape", "palette.close", "Close palette", "Palette"),
            ("Enter", "palette.accept", "Run selected command", "Palette"),
            ("Up", "palette.previous", "Previous command", "Palette"),
            ("Down", "palette.next", "Next command", "Palette"),
            ("Tab", "palette.complete", "Complete command", "Palette"),
        ),
    ),
    (
        Scope.HELP,
        None,
        (
            ("Escape", "help.close", "Close help", "Help"),
            ("q", "help.close", "Close help", "Help"),
            ("Up", "help.scroll_up", "Scroll up", "Help"),
            ("Down", "help.scroll_down", "Scroll down", "Help"),
            ("PageUp", "help.page_up", "Page up", "Help"),
            ("PageDown", "help.page_down", "Page down", "Help"),
            ("Home", "help.top", "Top of help", "Help"),
            ("End", "help.bottom", "End of help", "Help"),
        ),
    ),
    (
        Scope.LIST,
        Mode.DEFAULT,
        (
            ("Enter", "list.open", "Open item", "List"),
            ("Space", "list.toggle", "Toggle item", "List"),
            ("Ctrl-A", "list.select_all", "Select all", "List"),
        ),
    ),
    (
        Scope.TREE,
        Mode.DEFAULT,
        (
            ("Left", "tree.collapse", "Collapse node", "Tree"),
            ("Right", "tree.expand", "Expand node", "Tree"),
            ("Enter", "tree.open", "Open node", "Tree"),
            ("Space", "tree.toggle", "Toggle node", "Tree"),
        ),
    ),
    (
        Scope.TREE,
        Mode.VIM_NORMAL,
        (
            ("Enter", "tree.open", "Open node", "Tree"),
            ("Space", "tree.toggle", "Toggle node", "Tree"),
        ),
    ),
    (
        Scope.TRAIN,
        Mode.DEFAULT,
        (
            ("Space", "train.pause_resume", "Pause / resume training", "Train"),
            ("Ctrl-R", "train.restart", "Restart training", "Train"),
            ("Ctrl-S", "train.save_checkpoint", "Save checkpoint", "Train"),
        ),
    ),
    (
        Scope.TRAIN,
        Mode.VIM_NORMAL,
        (
            ("Space", "train.pause_resume", "Pause / resume training", "Train"),
            ("Ctrl-R", "train.restart", "Restart training", "Train"),
            ("Ctrl-S", "train.save_checkpoint", "Save checkpoint", "Train"),
        ),
    ),
    (
        Scope.GRAPH,
        None,
        (
            ("+", "view.zoom_in", "Zoom in", "Graph"),
            ("=", "view.zoom_in", "Zoom in", "Graph"),
            ("-", "view.zoom_out", "Zoom out", "Graph"),
            ("0", "view.zoom_reset", "Reset zoom", "Graph"),
        ),
    ),
    (
        Scope.CHAT,
        Mode.DEFAULT,
        (
            ("Up", "chat.history_prev", "Previous message", "Chat"),
            ("Down", "chat.history_next", "Next message", "Chat"),
        ),
    ),
)

_CONTEXT_NAMED: tuple[tuple[str, Mode, tuple[tuple[str, str, str, str], ...]], ...] = (
    (Scope.INPUT, Mode.DEFAULT, _INPUT_DEFAULT),
    (
        Scope.INPUT,
        Mode.VIM_INSERT,
        (
            ("Tab", "input.complete", "Complete", "Input"),
            ("Enter", "input.submit", "Submit", "Input"),
            ("Alt-Enter", "input.newline", "Insert newline", "Input"),
            ("Escape", "vim.normal", "Normal mode", "Vim"),
            ("Backspace", "edit.backspace", "Delete backward", "Editing"),
            ("Delete", "edit.delete_forward", "Delete forward", "Editing"),
            ("Ctrl-W", "edit.delete_word", "Delete word", "Editing"),
            ("Ctrl-U", "edit.delete_to_start", "Delete to line start", "Editing"),
        ),
    ),
)


def _freeze(
    scope: str,
    mode: Mode | None,
    rows: Iterable[tuple[str, str, str, str]],
) -> tuple[tuple[str, Mode | None, str, str, str, str], ...]:
    return tuple((scope, mode, chord, action, description, group) for chord, action, description, group in rows)


GLOBAL_BINDINGS = _freeze(Scope.GLOBAL, None, _GLOBAL)
DEFAULT_BINDINGS = _freeze(Scope.DEFAULT, Mode.DEFAULT, _DEFAULT)
VIM_NORMAL_BINDINGS = _freeze(Scope.VIM_NORMAL, Mode.VIM_NORMAL, _VIM_NORMAL)
VIM_INSERT_BINDINGS = _freeze(Scope.VIM_INSERT, Mode.VIM_INSERT, _VIM_INSERT)
VIM_VISUAL_BINDINGS = _freeze(Scope.VIM_VISUAL, Mode.VIM_VISUAL, _VIM_VISUAL)
VIM_COMMAND_BINDINGS = _freeze(Scope.VIM_COMMAND, Mode.VIM_COMMAND, _VIM_COMMAND)

CONTEXT_BINDINGS = tuple(
    item
    for scope, mode, rows in _CONTEXTS
    for item in _freeze(scope, mode, rows)
) + tuple(
    item
    for scope, mode, rows in _CONTEXT_NAMED
    for item in _freeze(scope, mode, rows)
)


def _register_all(
    registry: KeymapRegistry,
    items: Iterable[tuple[str, Mode | None, str, str, str, str]],
    *,
    replace: bool = False,
) -> None:
    for scope, mode, chord, action, description, group in items:
        registry.bind(
            action,
            chord,
            scope=scope,
            mode=mode,
            description=description,
            group=group,
            replace=replace,
        )


def register_global_bindings(registry: KeymapRegistry, *, replace: bool = False) -> None:
    _register_all(registry, GLOBAL_BINDINGS, replace=replace)


def register_default_bindings(registry: KeymapRegistry, *, replace: bool = False) -> None:
    _register_all(registry, DEFAULT_BINDINGS, replace=replace)


def register_vim_bindings(registry: KeymapRegistry, *, replace: bool = False) -> None:
    for items in (
        VIM_NORMAL_BINDINGS,
        VIM_INSERT_BINDINGS,
        VIM_VISUAL_BINDINGS,
        VIM_COMMAND_BINDINGS,
    ):
        _register_all(registry, items, replace=replace)


def register_context_bindings(registry: KeymapRegistry, *, replace: bool = False) -> None:
    _register_all(registry, CONTEXT_BINDINGS, replace=replace)


def build_default_keymap(
    *,
    include_vim: bool = True,
    include_contexts: bool = True,
) -> KeymapRegistry:
    """Build the complete built-in keymap registry.

    Default-mode bindings are always registered; Vim-mode and context bindings
    are included by default.  Whether the application *uses* Vim mode is a
    :class:`~design.input.keymap.Mode` choice, not a registry property.
    """

    registry = KeymapRegistry()
    register_global_bindings(registry)
    register_default_bindings(registry)
    if include_vim:
        register_vim_bindings(registry)
    if include_contexts:
        register_context_bindings(registry)
    return registry


def build_vim_keymap(
    *,
    include_contexts: bool = True,
) -> KeymapRegistry:
    """Build the keymap with Vim bindings (same registry as default build)."""

    return build_default_keymap(include_vim=True, include_contexts=include_contexts)


def fallback_chords_for(action: str) -> tuple[str, ...]:
    """Return non-Vim fallback chord strings for *action*."""

    return NON_VIM_FALLBACKS.get(action, ())


def active_hint_bindings(
    registry: KeymapRegistry,
    context: KeyContext | None = None,
    *,
    include_hidden: bool = False,
) -> tuple[Binding, ...]:
    """Ordered bindings suitable for a key-hint bar in *context*.

    Each chord appears at most once (highest-precedence binding wins).  When
    both a prefix/exact pair exists, both are retained because they are
    different chords.  Results are ordered by precedence (most specific first).
    """

    ctx = context or KeyContext.default()
    seen: set[tuple[str, object]] = set()
    result: list[Binding] = []
    for binding in registry.active_bindings(ctx):
        if binding.hidden and not include_hidden:
            continue
        marker = (binding.scope, binding.chord.signature)
        if marker in seen:
            continue
        seen.add(marker)
        result.append(binding)
    return tuple(result)

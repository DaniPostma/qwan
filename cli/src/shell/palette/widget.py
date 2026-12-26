"""Textual modal command palette with keyboard navigation and preview pane.

Textual is imported defensively: the module remains importable without Textual
installed (a clear error is raised only if the modal is constructed).
"""

from __future__ import annotations

import asyncio
import inspect
from typing import Any, Callable

from .bindings import format_footer, textual_palette_bindings
from .controller import ALL_CATEGORIES_LABEL, PaletteController
from .dispatch import CommandDispatcher
from .models import Command, CommandContext, PaletteOutcome, PreviewContent
from .preview import build_preview_async, command_preview_is_async
from .registry import CommandRegistry
from .render import (
    RICH_AVAILABLE,
    build_preview_renderable,
    build_result_text,
)
from .theme import (
    MotionConfig,
    PaletteTheme,
    resolve_motion,
    resolve_theme,
    supports_unicode,
)

try:  # pragma: no cover - availability depends on installed extras
    from textual.app import ComposeResult  # type: ignore
    from textual.binding import Binding  # type: ignore
    from textual.containers import Horizontal, Vertical  # type: ignore
    from textual.screen import ModalScreen  # type: ignore
    from textual.widgets import Input, Static  # type: ignore

    TEXTUAL_AVAILABLE = True
except Exception:  # pragma: no cover
    ComposeResult = Any  # type: ignore
    Binding = None  # type: ignore
    Horizontal = None  # type: ignore
    Vertical = None  # type: ignore
    ModalScreen = object  # type: ignore
    Input = Any  # type: ignore
    Static = Any  # type: ignore
    TEXTUAL_AVAILABLE = False

try:
    from rich.text import Text as _RichText  # type: ignore
except Exception:  # pragma: no cover
    _RichText = None  # type: ignore

__all__ = [
    "TEXTUAL_AVAILABLE",
    "CommandPaletteModal",
    "palette_app_bindings",
    "build_palette_app",
]

DEFAULT_OPEN_ACTION = "open_command_palette"


def palette_app_bindings(
    action: str = DEFAULT_OPEN_ACTION,
    *,
    include_colon: bool = True,
    show: bool = True,
) -> list[Any]:
    """App-level bindings for Ctrl-K and ``:``.

    Attach to a Textual ``App.BINDINGS`` and implement an action that calls
    :func:`open_command_palette` / pushes :class:`CommandPaletteModal`.
    """
    if not TEXTUAL_AVAILABLE:
        return []
    out: list[Any] = []
    specs: list[tuple[str, str, bool]] = [("ctrl+k", "Commands", show)]
    if include_colon:
        specs.append(("colon", "Commands", False))
        specs.append((":", "Commands", False))
    for key, label, is_shown in specs:
        try:
            out.append(
                Binding(
                    key,
                    action,
                    label,
                    show=is_shown,
                    priority=True,
                )
            )
        except Exception:
            try:
                out.append(Binding(key, action, label, show=is_shown))
            except Exception:
                continue
    return out


def _make_css(theme: PaletteTheme) -> str:
    return theme.textual_css()


if TEXTUAL_AVAILABLE:

    class CommandPaletteModal(ModalScreen):  # type: ignore[misc]
        """Modal command palette screen returning :class:`PaletteOutcome`."""

        DEFAULT_CSS = resolve_theme().textual_css()
        BINDINGS = textual_palette_bindings()
        AUTO_FOCUS = "#palette-input"

        def __init__(
            self,
            registry: CommandRegistry | None = None,
            *,
            controller: PaletteController | None = None,
            dispatcher: CommandDispatcher | None = None,
            context: CommandContext | None = None,
            query: str = "",
            trigger: str = "ctrl-k",
            placeholder: str | None = None,
            theme: PaletteTheme | None = None,
            title: str = "Command Palette",
            reduced_motion: bool | None = None,
            execute_on_select: bool = True,
            on_select: Callable[[PaletteOutcome], Any] | None = None,
            confirm: Callable[[Command, CommandContext], Any] | None = None,
            timeout: float | None = None,
            limit: int = 50,
            preview: bool = True,
            motion: MotionConfig | None = None,
        ) -> None:
            super().__init__()
            if controller is None:
                controller = PaletteController(
                    registry,
                    dispatcher=dispatcher,
                    context=context,
                    limit=limit,
                    preview_visible=preview,
                )
            self.controller = controller
            self.registry = controller.registry
            self.dispatcher = controller.dispatcher
            self.context = controller.context
            self.theme = theme or resolve_theme()
            self.motion = motion or resolve_motion(
                override_reduced=reduced_motion,
                context=self.context,
            )
            self.trigger = str(trigger or "ctrl-k")
            self.placeholder = placeholder or (
                "Type a command…" if self.trigger == "ctrl-k" else "Type a command…"
            )
            self.title_text = title
            self.execute_on_select = bool(execute_on_select)
            self.on_select = on_select
            self.confirm_callback = confirm
            self.timeout = timeout
            self._initial_query = str(query or "")
            self._input: Any = None
            self._results: Any = None
            self._preview: Any = None
            self._header: Any = None
            self._categories: Any = None
            self._confirm: Any = None
            self._status: Any = None
            self._footer: Any = None
            self._dialog: Any = None
            self._debounce_timer: Any = None
            self._open_timer: Any = None
            self._close_timer: Any = None
            self._spinner_timer: Any = None
            self._spinner_frame = 0
            self._preview_task: asyncio.Task[Any] | None = None
            self._preview_token = 0
            self._tasks: set[asyncio.Task[Any]] = set()
            self._outcome: PaletteOutcome | None = None
            self._closing = False
            self._running = False
            self._anim_step = 0
            self._anim_total_steps = 0

        # ------------------------------------------------------------ compose
        def compose(self) -> ComposeResult:
            with Vertical(id="palette-dialog"):
                yield Static("", id="palette-header")
                yield Input(
                    placeholder=self.placeholder,
                    id="palette-input",
                )
                yield Static("", id="palette-categories")
                with Horizontal(id="palette-body"):
                    yield Static("", id="palette-results")
                    yield Static("", id="palette-preview")
                yield Static("", id="palette-confirm")
                yield Static("", id="palette-status")
                yield Static("", id="palette-footer")

        # -------------------------------------------------------------- mount
        def on_mount(self) -> None:
            self._dialog = self.query_one("#palette-dialog")
            self._header = self.query_one("#palette-header")
            self._input = self.query_one("#palette-input")
            self._categories = self.query_one("#palette-categories")
            self._results = self.query_one("#palette-results")
            self._preview = self.query_one("#palette-preview")
            self._confirm = self.query_one("#palette-confirm")
            self._status = self.query_one("#palette-status")
            self._footer = self.query_one("#palette-footer")
            try:
                self._input.placeholder = self.placeholder
            except Exception:
                pass
            if self._initial_query:
                self._input.value = self._initial_query
            self.controller.set_query(self._initial_query)
            self._update_view()
            try:
                self._input.focus()
            except Exception:
                pass
            self._play_open_animation()

        def on_unmount(self) -> None:
            self._closing = True
            for timer_name in ("_debounce_timer", "_open_timer", "_close_timer", "_spinner_timer"):
                timer = getattr(self, timer_name, None)
                if timer is not None:
                    try:
                        timer.stop()
                    except Exception:
                        pass
            if self._preview_task is not None and not self._preview_task.done():
                self._preview_task.cancel()
            for task in list(self._tasks):
                if not task.done():
                    task.cancel()

        # ------------------------------------------------------------- timers
        def on_input_changed(self, event: Any) -> None:
            try:
                if event.input.id != "palette-input":
                    return
            except Exception:
                pass
            if self._closing or self._running:
                return
            self.controller.state.confirm_pending = None
            if self._debounce_timer is not None:
                try:
                    self._debounce_timer.stop()
                except Exception:
                    pass
                self._debounce_timer = None
            delay = 0.0 if self.motion.reduced else 0.025
            if delay <= 0:
                self._apply_input_query()
            else:
                try:
                    self._debounce_timer = self.set_timer(delay, self._apply_input_query)
                except Exception:
                    self._apply_input_query()

        def _apply_input_query(self) -> None:
            if self._input is None:
                return
            try:
                value = self._input.value
            except Exception:
                value = ""
            self.controller.set_query(value)
            self._update_view()

        def on_resize(self, event: Any = None) -> None:
            if self._results is None:
                return
            try:
                height = self._results.size.height or 14
                self.controller.page_size = max(1, int(height) // 2)
            except Exception:
                pass
            if not self._running and not self._closing:
                self._update_view()

        # ------------------------------------------------------------ actions
        def _move(self, delta: int) -> None:
            if self._running:
                return
            self.controller.move_selection(delta)
            self._update_view()

        def action_cursor_up(self) -> None:
            self._move(-1)

        def action_cursor_down(self) -> None:
            self._move(1)

        def action_page_up(self) -> None:
            if self._running:
                return
            self.controller.page(-1)
            self._update_view()

        def action_page_down(self) -> None:
            if self._running:
                return
            self.controller.page(1)
            self._update_view()

        def action_cursor_home(self) -> None:
            if self._running:
                return
            self.controller.home()
            self._update_view()

        def action_cursor_end(self) -> None:
            if self._running:
                return
            self.controller.end()
            self._update_view()

        def action_toggle_preview(self) -> None:
            if self._running:
                return
            self.controller.toggle_preview()
            self._update_view()

        def action_next_category(self) -> None:
            if self._running:
                return
            self.controller.cycle_category(1)
            self._update_view()

        def action_prev_category(self) -> None:
            if self._running:
                return
            self.controller.cycle_category(-1)
            self._update_view()

        def action_accept(self) -> None:
            if self._running or self._closing:
                return
            controller = self.controller
            command = controller.selected_command
            if command is None:
                return
            if command.confirmation_required and controller.state.confirm_pending != command.name:
                controller.state.confirm_pending = command.name
                self._update_view()
                return
            confirmed = controller.state.confirm_pending == command.name
            controller.state.confirm_pending = None
            self._spawn(self._execute_selected(confirmed=confirmed))

        def action_close(self) -> None:
            if self._closing or self._running:
                return
            if self.controller.state.confirm_pending:
                self.controller.state.confirm_pending = None
                self._update_view()
                return
            self._spawn(self._close_modal())

        def action_cancel(self) -> None:
            self.action_close()

        # ---------------------------------------------------------- execution
        def _spawn(self, coro: Any) -> None:
            try:
                task = asyncio.ensure_future(coro)
            except Exception:
                return
            self._tasks.add(task)

            def _done(finished: asyncio.Task[Any]) -> None:
                self._tasks.discard(finished)
                try:
                    exc = finished.exception()
                except (asyncio.CancelledError, Exception):
                    exc = None
                if exc is not None:
                    self.controller.state.running = False
                    self.controller.state.error = f"{type(exc).__name__}: {exc}"
                    try:
                        self._update_view()
                    except Exception:
                        pass

            task.add_done_callback(_done)

        def _start_spinner(self) -> None:
            self._spinner_frame = 0
            if not self.motion.spinner:
                return
            frames = self.theme.glyph("spinner", "|")
            if isinstance(frames, str):
                frames = tuple(frames) or ("|",)
            if not frames:
                return

            def _tick() -> None:
                self._spinner_frame = (self._spinner_frame + 1) % len(frames)
                self._update_status_text()

            try:
                self._spinner_timer = self.set_interval(0.09, _tick)
            except Exception:
                self._spinner_timer = None

        def _stop_spinner(self) -> None:
            if self._spinner_timer is not None:
                try:
                    self._spinner_timer.stop()
                except Exception:
                    pass
                self._spinner_timer = None

        async def _execute_selected(self, *, confirmed: bool) -> None:
            controller = self.controller
            command = controller.selected_command
            if command is None or self._closing:
                return
            if not self.execute_on_select:
                await self._finish(controller.passive_outcome())
                return
            self._running = True
            controller.state.running = True
            controller.state.error = ""
            controller.state.status = ""
            self._start_spinner()
            self._update_view()
            try:
                outcome = await controller.accept(
                    confirmed=confirmed,
                    confirm=self.confirm_callback,
                    timeout=self.timeout,
                )
            except Exception as exc:  # noqa: BLE001
                self._running = False
                controller.state.running = False
                self._stop_spinner()
                controller.state.error = f"{type(exc).__name__}: {exc}"
                self._update_view()
                return
            self._running = False
            controller.state.running = False
            self._stop_spinner()
            result = outcome.result
            if result is not None:
                if result.cancelled:
                    controller.state.error = result.error or "command cancelled"
                    self._update_view()
                    return
                if not result.ok:
                    if result.phase in {"arguments", "resolve", "hooks", "confirm"}:
                        controller.state.error = result.error or "command failed"
                        self._update_view()
                        return
                    # Runtime failure: close and let the caller surface the error.
                    await self._finish(outcome)
                    return
            await self._finish(outcome)

        async def _finish(self, outcome: PaletteOutcome) -> None:
            if self._closing:
                return
            if self.on_select is not None:
                try:
                    maybe = self.on_select(outcome)
                    if inspect.isawaitable(maybe):
                        await maybe
                except Exception as exc:  # noqa: BLE001
                    self.controller.state.error = f"on_select failed: {exc}"
                    self.controller.state.running = False
                    self._update_view()
                    return
            self._outcome = outcome
            await self._close_modal()

        async def _close_modal(self) -> None:
            if self._closing:
                return
            self._closing = True
            self.controller.state.running = False
            self._stop_spinner()
            if self.motion.enabled:
                ok = self._play_close_animation()
                if ok:
                    return
            self.dismiss(self._outcome)

        # ---------------------------------------------------------- animation
        def _play_open_animation(self) -> bool:
            if not self.motion.enabled:
                return False
            try:
                self._dialog.styles.opacity = 0.0
                self._dialog.styles.offset = (0, 2)
            except Exception:
                return False
            steps = max(3, min(8, int(self.motion.duration_ms / 18)))
            self._anim_total_steps = steps
            self._anim_step = 0
            interval = max(0.01, min(0.03, (self.motion.duration_ms / 1000.0) / steps))

            def _tick() -> None:
                self._anim_step += 1
                progress = min(1.0, self._anim_step / max(1, self._anim_total_steps))
                eased = 1.0 - (1.0 - progress) ** 3
                try:
                    self._dialog.styles.opacity = round(0.15 + 0.85 * eased, 3)
                    offset_y = int(round((1.0 - eased) * 2))
                    self._dialog.styles.offset = (0, offset_y)
                except Exception:
                    pass
                if self._anim_step >= self._anim_total_steps:
                    try:
                        self._dialog.styles.opacity = 1.0
                        self._dialog.styles.offset = (0, 0)
                    except Exception:
                        pass
                    if self._open_timer is not None:
                        try:
                            self._open_timer.stop()
                        except Exception:
                            pass
                        self._open_timer = None

            try:
                self._open_timer = self.set_interval(interval, _tick)
                return True
            except Exception:
                try:
                    self._dialog.styles.opacity = 1.0
                    self._dialog.styles.offset = (0, 0)
                except Exception:
                    pass
                return False

        def _play_close_animation(self) -> bool:
            try:
                current_opacity = float(self._dialog.styles.opacity)
            except Exception:
                current_opacity = 1.0
            if current_opacity <= 0.0:
                current_opacity = 1.0
            steps = max(2, min(6, int(self.motion.close_duration_ms / 18)))
            self._anim_total_steps = steps
            self._anim_step = 0
            interval = max(0.01, min(0.025, (self.motion.close_duration_ms / 1000.0) / steps))

            def _tick() -> None:
                self._anim_step += 1
                progress = min(1.0, self._anim_step / max(1, self._anim_total_steps))
                eased = progress * progress
                try:
                    self._dialog.styles.opacity = round(max(0.0, current_opacity * (1.0 - eased)), 3)
                    offset_y = int(round(eased * 2))
                    self._dialog.styles.offset = (0, offset_y)
                except Exception:
                    pass
                if self._anim_step >= self._anim_total_steps:
                    if self._close_timer is not None:
                        try:
                            self._close_timer.stop()
                        except Exception:
                            pass
                        self._close_timer = None
                    try:
                        self.dismiss(self._outcome)
                    except Exception:
                        pass

            try:
                self._close_timer = self.set_interval(interval, _tick)
                return True
            except Exception:
                return False

        # -------------------------------------------------------------- view
        def _visible_result_rows(self) -> int:
            try:
                height = self._results.size.height or 14
                return max(1, int(height) // 2)
            except Exception:
                return 6

        def _update_view(self) -> None:
            if self._header is None:
                return
            state = self.controller.state
            matches = state.search.matches
            selected_index = state.selected_index
            try:
                self._update_header(matches)
                self._update_categories()
                self._update_results(matches, selected_index)
                self._update_preview()
                self._update_confirm()
                self._update_status_text()
                self._update_footer()
            except Exception:
                # Keep the modal usable even if a Rich renderable is unusual.
                try:
                    self._results.update(self._safe_plain_results(matches, selected_index))
                except Exception:
                    pass

        def _header_text(self, count: int) -> Any:
            unicode = supports_unicode()
            sep = self.theme.glyph("separator") if unicode else " | "
            query = self.controller.state.query.strip()
            count_label = f"{count}/{len(self.registry)} commands"
            if self._RICH:
                text = _RichText()
                text.append(self.title_text, style=f"bold {self.theme.accent}")
                text.append(f"  {sep}  {count_label}", style=self.theme.muted)
                if query:
                    text.append(f"  {sep}  {query}", style=self.theme.text)
                if self.controller.state.category:
                    text.append(
                        f"  {sep}  @{self.controller.state.category}",
                        style=f"bold {self.theme.accent}",
                    )
                return text
            parts = [self.title_text, count_label]
            if query:
                parts.append(query)
            if self.controller.state.category:
                parts.append(f"@{self.controller.state.category}")
            return sep.join(parts)

        @property
        def _RICH(self) -> bool:
            return bool(RICH_AVAILABLE and _RichText is not None)

        def _update_header(self, matches: tuple[Any, ...]) -> None:
            self._header.update(self._header_text(len(matches)))

        def _category_line(self) -> Any:
            theme = self.theme
            active = self.controller.state.category
            categories = [(ALL_CATEGORIES_LABEL, len(self.registry))] + list(
                self.registry.categories()
            )
            unicode = supports_unicode()
            sep = theme.glyph("separator") if unicode else " | "
            if self._RICH:
                text = _RichText()
                for idx, (name, count) in enumerate(categories):
                    is_active = (active is None and name == ALL_CATEGORIES_LABEL) or (
                        active is not None and name == active
                    )
                    label = f"{name} {count}"
                    if idx > 0:
                        text.append(sep, style=theme.border)
                    if is_active:
                        text.append(
                            f" {label} ",
                            style=f"bold {theme.accent_text} on {theme.accent}",
                        )
                    else:
                        text.append(label, style=theme.muted)
                if active:
                    text.append(
                        f"  {sep}  filter: {active}",
                        style=f"bold {theme.warning}",
                    )
                return text
            pieces = []
            for name, count in categories:
                is_active = (active is None and name == ALL_CATEGORIES_LABEL) or (
                    active is not None and name == active
                )
                label = f"{name} {count}"
                pieces.append(f"[{label}]" if is_active else label)
            line = sep.join(pieces)
            if active:
                line += f"  {sep}  filter: {active}"
            return line

        def _update_categories(self) -> None:
            self._categories.update(self._category_line())

        def _build_results_renderable(
            self,
            matches: tuple[Any, ...],
            selected_index: int,
        ) -> Any:
            theme = self.theme
            state = self.controller.state
            try:
                width = int(self._results.size.width or 78)
            except Exception:
                width = 78
            width = max(20, width - 4)
            if self._RICH:
                text = _RichText()
                if not matches:
                    text.append("No matching commands.\n", style=f"bold {theme.muted}")
                    if state.search.suggestions:
                        text.append("\nDid you mean:\n", style=f"bold {theme.accent}")
                        for suggestion in state.search.suggestions:
                            cmd = suggestion.command
                            text.append("  " + cmd.name, style=f"bold {theme.text}")
                            if cmd.title and cmd.title != cmd.name:
                                text.append(f"  —  {cmd.title}", style=theme.muted)
                            if suggestion.query_token:
                                text.append(
                                    f"   (typo: {suggestion.query_token} → {suggestion.matched_word})",
                                    style=theme.muted,
                                )
                            text.append("\n")
                    else:
                        text.append(
                            "Try a shorter query, or filter with #tag or @category.\n",
                            style=theme.muted,
                        )
                        if state.search.query.strip():
                            text.append(
                                "Use Up/Down to adjust, Esc to close the palette.",
                                style=theme.muted,
                            )
                    return text
                visible_rows = self._visible_result_rows()
                total = len(matches)
                start = max(0, min(selected_index - visible_rows + 1, total - visible_rows))
                end = min(total, start + visible_rows)
                if start > 0:
                    text.append(f"  ↑ {start} more above\n", style=theme.muted)
                for idx in range(start, end):
                    match = matches[idx]
                    row = build_result_text(
                        match.command,
                        match,
                        width=width,
                        theme=theme,
                        selected=idx == selected_index,
                        unicode=supports_unicode(),
                    )
                    try:
                        text.append(row)
                    except Exception:
                        text.append(
                            f"{'>' if idx == selected_index else ' '} {match.command.name}\n",
                            style=theme.text,
                        )
                    text.append("\n")
                if end < total:
                    text.append(f"  ↓ {total - end} more below", style=theme.muted)
                return text
            return self._safe_plain_results(matches, selected_index)

        def _safe_plain_results(self, matches: tuple[Any, ...], selected_index: int) -> str:
            from .render import format_result_plain

            theme = self.theme
            unicode = supports_unicode()
            try:
                width = max(20, int(self._results.size.width or 78) - 4)
            except Exception:
                width = 74
            if not matches:
                lines = ["No matching commands."]
                for suggestion in self.controller.state.search.suggestions:
                    lines.append(
                        f"Did you mean: {suggestion.command.name} ({suggestion.command.title})"
                    )
                return "\n".join(lines)
            visible_rows = self._visible_result_rows()
            total = len(matches)
            start = max(0, min(selected_index - visible_rows + 1, total - visible_rows))
            end = min(total, start + visible_rows)
            lines: list[str] = []
            if start > 0:
                lines.append(f"  ... {start} more above")
            for idx in range(start, end):
                match = matches[idx]
                lines.append(
                    format_result_plain(
                        match.command,
                        match,
                        width=width,
                        theme=theme,
                        selected=idx == selected_index,
                        unicode=unicode,
                    )
                )
            if end < total:
                lines.append(f"  ... {total - end} more below")
            return "\n".join(lines)

        def _update_results(self, matches: tuple[Any, ...], selected_index: int) -> None:
            self._results.update(self._build_results_renderable(matches, selected_index))

        def _update_preview(self) -> None:
            controller = self.controller
            state = controller.state
            try:
                if state.preview_visible:
                    self._preview.remove_class("preview-hidden")
                else:
                    self._preview.add_class("preview-hidden")
                    return
            except Exception:
                pass
            command = controller.selected_command
            if command is not None and command_preview_is_async(command):
                self._schedule_async_preview(command)
                return
            self._preview_token += 1
            self._render_preview(state.preview)

        def _render_preview(self, preview: PreviewContent) -> None:
            try:
                width = int(self._preview.size.width or 38)
            except Exception:
                width = 38
            width = max(16, width - 4)
            try:
                self._preview.update(
                    build_preview_renderable(
                        preview,
                        width=width,
                        theme=self.theme,
                        unicode=supports_unicode(),
                    )
                )
            except Exception:
                from .preview import format_preview_plain

                try:
                    self._preview.update(
                        format_preview_plain(
                            preview,
                            width=width,
                            unicode=supports_unicode(),
                        )
                    )
                except Exception:
                    pass

        def _schedule_async_preview(self, command: Command) -> None:
            self._preview_token += 1
            token = self._preview_token
            if self._preview_task is not None and not self._preview_task.done():
                self._preview_task.cancel()

            async def _load() -> None:
                try:
                    preview = await build_preview_async(
                        command,
                        context=self.context,
                        query=self.controller.state.query,
                        argument_text=self.controller.state.argument_text,
                        history=self.registry.history,
                    )
                except Exception as exc:  # noqa: BLE001
                    preview = PreviewContent(
                        title=command.title or command.name,
                        subtitle=command.category,
                        body=f"Preview unavailable: {exc}",
                    )
                if token != self._preview_token or self._closing:
                    return
                self.controller.state.preview = preview
                self._render_preview(preview)

            try:
                self._preview_task = asyncio.ensure_future(_load())
            except Exception:
                self._preview_task = None

        def _update_confirm(self) -> None:
            pending = self.controller.state.confirm_pending
            if pending:
                text = f"Confirm: press Enter again to run {pending} · Esc to cancel"
                if self._RICH:
                    _text = _RichText(text, style=f"bold {self.theme.warning}")
                    self._confirm.update(_text)
                else:
                    self._confirm.update(text)
            else:
                self._confirm.update("")

        def _status_line(self) -> Any:
            state = self.controller.state
            theme = self.theme
            if state.running:
                if self.motion.spinner:
                    frames = theme.glyph("spinner", "|")
                    if isinstance(frames, str):
                        frames = tuple(frames) or ("|",)
                    frame = frames[self._spinner_frame % len(frames)]
                    label = f"{frame} Running {self.controller.selected_command.name if self.controller.selected_command else ''}…"
                else:
                    label = "Running…"
                if self._RICH:
                    return _RichText(label, style=theme.accent)
                return label
            if state.error:
                label = f"{theme.glyph('warning', '!')} {state.error}"
                if self._RICH:
                    return _RichText(label, style=f"bold {theme.danger}")
                return label
            if state.status:
                return state.status
            count = len(state.search.matches)
            sep = theme.glyph("separator") if supports_unicode() else " | "
            parts = [f"{count} result{'s' if count != 1 else ''}"]
            if state.search.used_typo:
                parts.append("typo-tolerant matches")
            parts.append("Ctrl+Left/Right category")
            parts.append("Tab preview")
            return sep.join(parts)

        def _update_status_text(self) -> None:
            try:
                self._status.update(self._status_line())
            except Exception:
                pass

        def _update_footer(self) -> None:
            try:
                width = int(self._dialog.size.width or 90)
            except Exception:
                width = 90
            text = format_footer(
                self.theme,
                width=max(30, width - 4),
                compact=width < 84,
            )
            if self.motion.reduced:
                text = f"{text}{' | ' if not supports_unicode() else ' · '}reduced motion"
            if self._RICH:
                self._footer.update(_RichText(text, style=self.theme.muted))
            else:
                self._footer.update(text)

    def build_palette_app(  # type: ignore[no-redef]
        *,
        css: str | None = None,
    ) -> Any:
        """Create a minimal standalone Textual App hosting the palette.

        Useful for smoke testing / demos::

            app = build_palette_app()
            app.registry.register(...)
            app.run()
        """
        try:
            from textual.app import App  # type: ignore
        except Exception as exc:  # pragma: no cover
            raise RuntimeError("Textual is required to build the palette app") from exc

        class PaletteApp(App):  # type: ignore[misc]
            BINDINGS = palette_app_bindings()
            CSS = css or ""

            def __init__(self) -> None:
                super().__init__()
                self.registry = CommandRegistry()
                self.dispatcher = CommandDispatcher(self.registry)
                self.outcome: PaletteOutcome | None = None

            def on_mount(self) -> None:
                self.open_palette()

            def action_open_command_palette(self) -> None:
                self.open_palette()

            def open_palette(self, **kwargs: Any) -> None:
                modal = CommandPaletteModal(
                    self.registry,
                    dispatcher=self.dispatcher,
                    **kwargs,
                )
                self.push_screen(modal, self._on_palette_result)

            def _on_palette_result(self, outcome: PaletteOutcome | None) -> None:
                self.outcome = outcome
                try:
                    self.exit(outcome)
                except Exception:
                    pass

        return PaletteApp()

    def open_command_palette(
        app: Any,
        registry: CommandRegistry | None = None,
        *,
        dispatcher: CommandDispatcher | None = None,
        callback: Callable[[PaletteOutcome | None], Any] | None = None,
        **kwargs: Any,
    ) -> Any:
        """Push a :class:`CommandPaletteModal` on *app* and return it."""
        if registry is None:
            if dispatcher is not None:
                registry = dispatcher.registry
            else:
                registry = getattr(app, "registry", None) or CommandRegistry()
        modal = CommandPaletteModal(
            registry,
            dispatcher=dispatcher,
            **kwargs,
        )
        try:
            app.push_screen(modal, callback)
        except TypeError:
            app.push_screen(modal)
        return modal

else:  # pragma: no cover - Textual missing

    class CommandPaletteModal:  # type: ignore[no-redef]
        """Placeholder that explains the missing Textual dependency."""

        def __init__(self, *args: Any, **kwargs: Any) -> None:
            raise RuntimeError(
                "Textual is required for the interactive command palette. "
                "Install the TUI extra or use PaletteRenderer for the "
                "non-interactive fallback."
            )

    def build_palette_app(*args: Any, **kwargs: Any) -> Any:  # type: ignore[no-redef]
        raise RuntimeError("Textual is required to build the palette app")

    def open_command_palette(*args: Any, **kwargs: Any) -> Any:  # type: ignore[no-redef]
        raise RuntimeError("Textual is required for the interactive command palette")

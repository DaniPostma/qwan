"""Bordered box primitive (Rich renderable + Textual widget)."""

from __future__ import annotations

from typing import Any, Dict, Optional, Tuple, Union

from rich import box as rich_box
from rich.console import Console, ConsoleOptions, RenderableType
from rich.padding import Padding
from rich.panel import Panel as RichPanel
from rich.text import Text

from .base import AnimatedWidget, surface_style
from .theme import (
    box_chars,
    glyph,
    glyph_mode,
    normalize_box_style,
    spinner_spec,
    token,
)

PaddingLike = Union[int, Tuple[int, int], Tuple[int, int, int, int]]

_RICH_BOX_CACHE: Dict[str, rich_box.Box] = {}


def _build_rich_box(style: str) -> rich_box.Box:
    normalized = normalize_box_style(style)
    cached = _RICH_BOX_CACHE.get(normalized)
    if cached is not None:
        return cached
    chars = box_chars(normalized)
    ascii_only = normalized == "ascii" or glyph_mode() == "ascii"
    tl, tr, bl, br = chars["tl"], chars["tr"], chars["bl"], chars["br"]
    h, v = chars["h"], chars["v"]
    lt, rt = chars["lt"], chars["rt"]
    tt, bt, cross = chars["tt"], chars["bt"], chars["cross"]
    definition = "\n".join(
        [
            f"{tl}{h}{tt}{tr}",
            f"{v} {v}{v}",
            f"{lt}{h}{cross}{rt}",
            f"{v} {v}{v}",
            f"{lt}{h}{cross}{rt}",
            f"{lt}{h}{cross}{rt}",
            f"{v} {v}{v}",
            f"{bl}{h}{bt}{br}",
        ]
    )
    rich_box_obj = rich_box.Box(definition, ascii=ascii_only)
    _RICH_BOX_CACHE[normalized] = rich_box_obj
    return rich_box_obj


def _padding_tuple(padding: PaddingLike) -> Tuple[int, int, int, int]:
    """Normalize Rich padding dimensions to ``(top, right, bottom, left)``."""
    if isinstance(padding, int):
        return padding, padding, padding, padding
    try:
        values = tuple(int(v) for v in padding)
    except Exception:
        return 0, 1, 0, 1
    if len(values) == 1:
        p = values[0]
        return p, p, p, p
    if len(values) == 2:
        v, h = values
        return v, h, v, h
    if len(values) >= 4:
        return values[0], values[1], values[2], values[3]
    return 0, 1, 0, 1


def coerce_content(content: Any, *, markup: bool = False, style: str = "") -> RenderableType:
    """Convert content to a Rich renderable safely.

    Strings are treated as plain text unless ``markup`` is explicitly enabled.
    Rich markup errors degrade to the raw string.
    """
    if content is None:
        return Text("", style=style)
    if isinstance(content, str):
        if markup:
            try:
                text = Text.from_markup(content)
            except Exception:
                text = Text(content)
        else:
            text = Text(content)
        if style:
            text = text.copy()
            text.stylize(style)
        return text
    return content


class Box:
    """A bordered box with optional title, subtitle, footer and states.

    This is a pure Rich renderable, usable without Textual (docs, snapshots,
    plain consoles).  ``loading`` / ``empty`` replace the body; ``disabled``
    dims borders and text using design tokens.
    """

    def __init__(
        self,
        content: Any = "",
        *,
        title: Optional[str] = None,
        subtitle: Optional[str] = None,
        footer: Optional[str] = None,
        style: str = "rounded",
        padding: PaddingLike = (0, 1),
        width: Optional[int] = None,
        height: Optional[int] = None,
        border_style: Optional[str] = None,
        title_style: Optional[str] = None,
        body_style: Optional[str] = None,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "Nothing to display",
        loading_frame: Optional[str] = None,
        disabled: bool = False,
        focused: bool = False,
        markup: bool = False,
        expand: bool = True,
    ) -> None:
        self.content = content
        self.title = title
        self.subtitle = subtitle
        self.footer = footer
        self.style = style
        self.padding = padding
        self.width = width
        self.height = height
        self.border_style = border_style
        self.title_style = title_style
        self.body_style = body_style
        self.loading = loading
        self.empty = empty
        self.loading_text = loading_text
        self.empty_text = empty_text
        self.loading_frame = loading_frame
        self.disabled = disabled
        self.focused = focused
        self.markup = markup
        self.expand = expand

    # -- helpers -----------------------------------------------------------
    def _resolved_border_style(self) -> str:
        if self.border_style:
            return self.border_style
        if self.disabled:
            return token("muted")
        if self.loading:
            return token("primary")
        if self.focused:
            return token("focus")
        if self.empty:
            return token("muted")
        return token("border")

    def _body(self) -> RenderableType:
        if self.loading:
            frame = self.loading_frame if self.loading_frame is not None else glyph("running")
            return Text(f"{frame} {self.loading_text}".strip(), style=token("muted"))
        if self.empty:
            return Text(self.empty_text, style=token("muted"))
        body = coerce_content(self.content, markup=self.markup)
        if self.footer:
            return _WithFooter(body, self.footer, disabled=self.disabled)
        return body

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        body = self._body()
        normalized = normalize_box_style(self.style)
        style_none = str(self.style).strip().lower() in ("none", "plain", "borderless")
        if style_none:
            sections = []
            if self.title:
                sections.append(
                    Text(
                        str(self.title),
                        style=self.title_style or f"bold {token('muted') if self.disabled else token('text')}",
                    )
                )
            sections.append(body)
            if self.subtitle:
                sections.append(Text(str(self.subtitle), style=token("muted")))
            combined: RenderableType
            if len(sections) == 1:
                combined = sections[0]
            else:
                from rich.console import Group

                combined = Group(*sections)
            top, right, bottom, left = _padding_tuple(self.padding)
            pad_style = surface_style(self.disabled) if self.body_style is None else self.body_style
            rendered: RenderableType = Padding(combined, (top, right, bottom, left), style=pad_style)
            if self.width is not None or self.height is not None:
                from rich.constrain import Constrain

                rendered = Constrain(rendered, width=self.width) if self.width is not None else rendered
            yield rendered
            return

        title: Optional[Text] = None
        if self.title:
            title = Text(
                str(self.title),
                style=self.title_style
                or f"bold {token('muted') if self.disabled else token('text')}",
            )
        subtitle: Optional[Text] = None
        if self.subtitle:
            subtitle = Text(
                str(self.subtitle),
                style=token("muted") if not self.disabled else token("muted"),
            )
        base_style = self.body_style or surface_style(self.disabled)
        panel = RichPanel(
            body,
            box=_build_rich_box(normalized),
            title=title,
            title_align="left",
            subtitle=subtitle,
            subtitle_align="right",
            border_style=self._resolved_border_style(),
            style=base_style,
            width=self.width,
            height=self.height,
            padding=self.padding,
            expand=self.expand and self.width is None,
            highlight=False,
        )
        yield panel

    def __rich_repr__(self):
        yield "title", self.title, None
        yield "style", self.style, "rounded"
        yield "loading", self.loading, False
        yield "empty", self.empty, False


class _WithFooter:
    """Internal renderable putting a muted footer below body content."""

    def __init__(self, body: RenderableType, footer: str, *, disabled: bool = False) -> None:
        self.body = body
        self.footer = footer
        self.disabled = disabled

    def __rich_console__(self, console: Console, options: ConsoleOptions):
        from rich.console import Group

        footer_style = f"{token('muted')} dim" if self.disabled else token("muted")
        yield Group(self.body, Text(str(self.footer), style=footer_style))


class BoxWidget(AnimatedWidget):
    """Textual widget rendering a :class:`Box` around arbitrary content."""

    DEFAULT_CSS = """
    BoxWidget {
        width: 100%;
        height: auto;
    }
    """

    def __init__(
        self,
        content: Any = "",
        *,
        title: Optional[str] = None,
        subtitle: Optional[str] = None,
        footer: Optional[str] = None,
        style: str = "rounded",
        padding: PaddingLike = (0, 1),
        border_style: Optional[str] = None,
        title_style: Optional[str] = None,
        body_style: Optional[str] = None,
        markup: bool = False,
        loading: bool = False,
        empty: bool = False,
        loading_text: str = "Loading…",
        empty_text: str = "Nothing to display",
        name: Optional[str] = None,
        id: Optional[str] = None,
        classes: Optional[str] = None,
        disabled: bool = False,
    ) -> None:
        super().__init__(
            loading=loading,
            empty=empty,
            loading_text=loading_text,
            empty_text=empty_text,
            name=name,
            id=id,
            classes=classes,
            disabled=disabled,
        )
        self.content = content
        self.title = title
        self.subtitle = subtitle
        self.footer = footer
        self.style = style
        self.padding = padding
        self.border_style = border_style
        self.title_style = title_style
        self.body_style = body_style
        self.markup = markup
        self._spinner_frames = spinner_spec("braille")[0] or (glyph("running"),)
        self._frame_index = 0

    def _should_animate(self) -> bool:
        return bool(self.loading)

    def _animation_tick(self) -> None:
        self._frame_index = (self._frame_index + 1) % max(1, len(self._spinner_frames))

    def _current_frame(self) -> str:
        return self._spinner_frames[self._frame_index % len(self._spinner_frames)]

    # -- public state API --------------------------------------------------
    def set_content(self, content: Any) -> None:
        """Replace the box body and refresh."""
        self.content = content
        self.refresh(layout=True)

    def set_title(self, title: Optional[str], subtitle: Optional[str] = None) -> None:
        """Replace title/subtitle (subtitle omitted leaves it unchanged)."""
        self.title = title
        if subtitle is not None:
            self.subtitle = subtitle
        self.refresh(layout=True)

    def set_footer(self, footer: Optional[str]) -> None:
        self.footer = footer
        self.refresh(layout=True)

    def renderable(self) -> Box:
        return Box(
            self.content,
            title=self.title,
            subtitle=self.subtitle,
            footer=self.footer,
            style=self.style,
            padding=self.padding,
            border_style=self.border_style,
            title_style=self.title_style,
            body_style=self.body_style,
            loading=bool(self.loading),
            empty=bool(self.empty),
            loading_text=self.loading_text,
            empty_text=self.empty_text,
            loading_frame=self._current_frame() if self.loading else None,
            disabled=bool(self.disabled),
            focused=bool(self.has_focus),
            markup=self.markup,
        )

    def watch_has_focus(self, has_focus: bool) -> None:
        super().watch_has_focus(has_focus)
        self.refresh()


__all__ = ["Box", "BoxWidget", "coerce_content", "PaddingLike"]

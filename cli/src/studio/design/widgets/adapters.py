"""Optional Textual adapters for studio Rich/plain widgets.

Widgets in this package are usable without Textual: they render Rich or plain
text through :meth:`Widget.render_rich` / :meth:`Widget.render_plain` and
accept keyboard/mouse events through :meth:`Widget.handle_key` /
:meth:`Widget.handle_mouse`.  :class:`TextualWidgetAdapter` bridges that same
stateful widget into a Textual application when Textual is installed.  When
Textual is unavailable the adapter still exists as a small standalone object
with identical dispatch/render methods so hosts and tests can use one API.

The adapter forwards focus, hover, key and click events to the wrapped widget,
keeps ``can_focus`` in sync, and exposes theme CSS variables derived from the
resolver.  No global Textual App is created here.
"""

from __future__ import annotations

from typing import Any, Dict, List, Optional

from .base import TEXTUAL_AVAILABLE, Widget

try:  # pragma: no cover - exercised only when Textual is present
    from textual.widget import Widget as _TextualWidget  # type: ignore
except Exception:  # pragma: no cover
    _TextualWidget = None  # type: ignore[assignment]


CORE_CSS_TOKENS = {
    "primary": "accent",
    "secondary": "info",
    "accent": "accent",
    "foreground": "text",
    "background": "background",
    "surface": "surface",
    "panel": "surface_raised",
    "boost": "elevated",
    "success": "success",
    "warning": "warning",
    "error": "error",
    "info": "info",
    "muted": "text_muted",
    "text": "text",
    "text-muted": "text_muted",
    "text-disabled": "text_subtle",
    "link": "link",
    "border": "border",
    "border-blurred": "border_subtle",
    "footer-key-foreground": "accent",
    "footer-key-background": "surface_raised",
    "footer-description-foreground": "text_muted",
    "footer-description-background": "surface_raised",
    "accent-soft": "accent_soft",
    "focus": "focus",
    "danger": "error",
}


def css_variables(widget_or_resolver: Any) -> Dict[str, str]:
    """Return Textual CSS variable values for a widget or resolver."""
    resolver = getattr(widget_or_resolver, "resolver", widget_or_resolver)
    variables: Dict[str, str] = {}
    for css_name, token_name in CORE_CSS_TOKENS.items():
        variables[css_name] = resolver.hex(token_name)
    for token_name in (
        "background", "background_alt", "surface", "surface_raised", "elevated",
        "inset", "hover", "active", "overlay", "border_subtle", "border",
        "border_strong", "border_accent", "text", "text_muted", "text_subtle",
        "text_inverse", "text_on_accent", "link", "accent", "accent_hover",
        "accent_pressed", "accent_soft", "accent_border", "focus", "focus_soft",
        "selection", "info", "info_soft", "success", "success_soft", "warning",
        "warning_soft", "error", "error_soft", "code_bg", "code**", "code_header_bg",
        "code_text", "code_muted", "code_keyword", "code_string", "code_number",
        "code_comment", "viz_input", "viz_op", "viz_weights", "viz_attention",
        "viz_activation", "viz_output", "viz_control", "viz_const", "viz_grid",
        "viz_axis", "viz_series2",
    ):
        name = token_name.replace("_", "-")
        if name == "code**":
            continue
        variables[f"qwan-{name}"] = resolver.hex(token_name)
    return variables


def theme_stylesheet(widget_or_resolver: Any) -> str:
    """Render a compact Textual CSS block for the active theme/tier."""
    resolver = getattr(widget_or_resolver, "resolver", widget_or_resolver)
    lines = ["Screen {", f"    background: {resolver.hex('background')};", f"    color: {resolver.hex('text')};", "}"]
    lines.extend(
        [
            "TextualWidgetAdapter {",
            "    width: 100%;",
            "    height: auto;",
            f"    color: {resolver.hex('text')};",
            "}",
            "TextualWidgetAdapter:focus {",
            f"    border-left: thick {resolver.hex('focus')};",
            "}",
            "TextualWidgetAdapter.-disabled {",
            f"    color: {resolver.hex('text_subtle')};",
            "}",
        ]
    )
    return "\n".join(lines)


class _AdapterMixin:
    """Behaviour shared by the real and fallback Textual adapters."""

    widget: Widget

    def _setup_adapter(self, widget: Widget, **kwargs: Any) -> None:
        self.widget = widget
        accessible = kwargs.pop("accessible_label", None)
        if accessible:
            widget.accessible_label = accessible
        self._adapter_kwargs = dict(kwargs)
        try:
            self.can_focus = bool(getattr(widget, "focusable", True))
        except Exception:
            pass

    # -- rendering ---------------------------------------------------------
    def adapter_render(self, width: Optional[int] = None) -> Any:
        if width is None:
            size = getattr(self, "size", None)
            width = int(getattr(size, "width", 0) or 0) or 80
        return self.widget.render_rich(int(width))

    def render(self) -> Any:
        return self.adapter_render()

    def render_plain(self, width: Optional[int] = None) -> str:
        return self.widget.render_plain(int(width or 80))

    # -- events ------------------------------------------------------------
    def dispatch_key(self, key: Any) -> bool:
        handled = self.widget.handle_key(key)
        if handled:
            self.refresh_view()
        return handled

    def dispatch_click(self, row: int = 0, col: int = 0, button: str = "left") -> bool:
        handled = self.widget.handle_mouse(int(row), int(col), button, "click")
        if handled:
            self.refresh_view()
        return handled

    def dispatch_hover(self, row: int = 0, col: int = 0, hovered: bool = True) -> bool:
        handled = self.widget.handle_mouse(int(row), int(col), "left", "hover" if hovered else "leave")
        if handled:
            self.refresh_view()
        return handled

    def refresh_view(self) -> None:
        try:
            self.refresh(layout=True)
        except Exception:
            try:
                self.refresh()
            except Exception:
                pass

    def on_key(self, event: Any) -> None:
        key = getattr(event, "key", event)
        if self.widget.handle_key(key):
            stop = getattr(event, "stop", None)
            if callable(stop):
                stop()
            self.refresh_view()

    def on_click(self, event: Any) -> None:
        row = getattr(event, "y", getattr(event, "row", 0))
        col = getattr(event, "x", getattr(event, "col", 0))
        button = getattr(event, "button", "left")
        if self.widget.handle_mouse(int(row or 0), int(col or 0), str(button), "click"):
            stop = getattr(event, "stop", None)
            if callable(stop):
                stop()
            self.refresh_view()

    def on_mouse_move(self, event: Any) -> None:
        row = getattr(event, "y", getattr(event, "row", 0))
        col = getattr(event, "x", getattr(event, "col", 0))
        if self.widget.handle_mouse(int(row or 0), int(col or 0), "left", "hover"):
            self.refresh_view()

    def on_enter(self, event: Any = None) -> None:
        self.widget.handle_mouse(0, 0, "left", "hover")
        self.refresh_view()

    def on_leave(self, event: Any = None) -> None:
        self.widget.handle_mouse(0, 0, "left", "leave")
        self.refresh_view()

    def on_focus(self, event: Any = None) -> None:
        self.widget.focus()
        self.refresh_view()

    def on_blur(self, event: Any = None) -> None:
        self.widget.blur()
        self.refresh_view()

    def close(self) -> None:
        try:
            self.widget._textual_adapters.remove(self)
        except Exception:
            pass

    @property
    def css_variables(self) -> Dict[str, str]:
        return css_variables(self.widget)


if _TextualWidget is not None:

    class TextualWidgetAdapter(_AdapterMixin, _TextualWidget):  # type: ignore[misc]
        """Textual widget delegating to a studio widget instance."""

        DEFAULT_CSS = """
        TextualWidgetAdapter {
            width: 100%;
            height: auto;
        }
        """

        def __init__(self, widget: Widget, **kwargs: Any) -> None:
            name = kwargs.pop("name", None) or getattr(widget, "name", None)
            widget_id = kwargs.pop("id", None)
            classes = kwargs.pop("classes", None)
            textual_kwargs: Dict[str, Any] = {}
            if name:
                textual_kwargs["name"] = name
            if widget_id:
                textual_kwargs["id"] = widget_id
            if classes:
                textual_kwargs["classes"] = classes
            try:
                _TextualWidget.__init__(self, **textual_kwargs)
            except TypeError:
                _TextualWidget.__init__(self)
            self._setup_adapter(widget, **kwargs)

else:

    class TextualWidgetAdapter(_AdapterMixin):  # type: ignore[no-redef]
        """Standalone adapter used when Textual is not installed."""

        def __init__(self, widget: Widget, **kwargs: Any) -> None:
            self._setup_adapter(widget, **kwargs)
            self.classes = kwargs.get("classes", "")
            self.id = kwargs.get("id", "")

        def refresh(self, layout: bool = False) -> None:  # pragma: no cover - no-op host hook
            return None


def adapt(widget: Widget, **kwargs: Any) -> TextualWidgetAdapter:
    """Create a Textual adapter for ``widget`` and register it for refresh."""
    adapter = TextualWidgetAdapter(widget, **kwargs)
    widget._textual_adapters.append(adapter)
    return adapter


def make_textual_adapter(widget: Widget, **kwargs: Any) -> TextualWidgetAdapter:
    return adapt(widget, **kwargs)


__all__ = [
    "CORE_CSS_TOKENS",
    "TextualWidgetAdapter",
    "TEXTUAL_AVAILABLE",
    "adapt",
    "css_variables",
    "make_textual_adapter",
    "theme_stylesheet",
]

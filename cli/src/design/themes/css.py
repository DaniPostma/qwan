"""CSS / Textual / Rich style generation from semantic themes."""

from __future__ import annotations

import json
import re
from dataclasses import dataclass
from typing import Any, Iterable, Mapping

from .color import Color, ColorMode, color_to_ansi16, color_to_ansi256, quantize_color
from .theme import Theme


def _slug(token: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", token.lower()).strip("-")


def css_variable_name(token: str, prefix: str = "qw") -> str:
    """Return the CSS custom-property name for a semantic token."""
    slug = _slug(token)
    return f"--{prefix}-{slug}" if prefix else f"--{slug}"


def _css_value(
    color: Color,
    mode: ColorMode,
    background: Color,
    *,
    flatten: bool,
) -> str:
    if mode is ColorMode.TRUE_COLOR:
        if flatten and color.a < 1.0:
            return color.flatten(background).to_hex()
        return color.to_css(alpha=True)
    return quantize_color(color, mode, background).to_hex()


def css_variables(
    theme: Theme,
    *,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    prefix: str = "qw",
    flatten: bool = False,
    include_meta: bool = False,
) -> dict[str, str]:
    """Generate a mapping of CSS custom properties for ``theme``.

    Truecolor output preserves alpha as ``rgba(...)`` unless ``flatten`` is
    true.  ANSI-256/16 modes always output opaque hex from the fallback
    palette.
    """
    resolved = ColorMode.parse(mode)
    background = theme.tokens.get("bg.canvas", Color(0, 0, 0, 1.0))
    values: dict[str, str] = {}
    for token, color in theme.tokens.items():
        values[css_variable_name(token, prefix)] = _css_value(
            color, resolved, background, flatten=flatten
        )
    if include_meta:
        values[css_variable_name("theme-name", prefix)] = json.dumps(theme.name)
        values[css_variable_name("theme-mode", prefix)] = json.dumps(theme.mode)
        values[css_variable_name("color-mode", prefix)] = json.dumps(resolved.value)
    return values


def render_css_variables(
    theme: Theme,
    *,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    prefix: str = "qw",
    selector: str | None = None,
    flatten: bool = False,
    include_meta: bool = True,
) -> str:
    """Render a complete CSS rule block for one theme."""
    resolved = ColorMode.parse(mode)
    if selector is None:
        selector = f':root[data-theme="{theme.name}"]'
    variables = css_variables(
        theme, mode=resolved, prefix=prefix, flatten=flatten, include_meta=include_meta
    )
    lines = [f"{selector} {{", f"  color-scheme: {theme.mode};"]
    for name, value in variables.items():
        lines.append(f"  {name}: {value};")
    lines.append("}")
    return "\n".join(lines)


generate_css_variables = render_css_variables


def render_theme_stylesheet(
    themes: Iterable[Theme],
    *,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    prefix: str = "qw",
    flatten: bool = False,
    default_selector: str = ":root",
) -> str:
    """Render CSS blocks for multiple themes.

    The first theme is also applied to ``:root`` so the stylesheet has a
    usable default before a ``data-theme`` attribute is set.
    """
    resolved = ColorMode.parse(mode)
    blocks: list[str] = []
    for index, theme in enumerate(themes):
        selector = f':root[data-theme="{theme.name}"]'
        blocks.append(
            render_css_variables(
                theme, mode=resolved, prefix=prefix, selector=selector, flatten=flatten
            )
        )
        if index == 0 and default_selector:
            blocks.append(
                render_css_variables(
                    theme,
                    mode=resolved,
                    prefix=prefix,
                    selector=default_selector,
                    flatten=flatten,
                    include_meta=True,
                )
            )
    return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# Textual CSS (TCSS)
# ---------------------------------------------------------------------------

# Mapping of Textual's built-in design tokens to QWAN semantic tokens.
TEXTUAL_TOKEN_MAP: dict[str, str] = {
    "$primary": "accent.default",
    "$secondary": "info.default",
    "$accent": "accent.default",
    "$background": "bg.canvas",
    "$surface": "bg.surface",
    "$panel": "bg.surface-raised",
    "$boost": "bg.elevated",
    "$foreground": "text.primary",
    "$text": "text.primary",
    "$text-muted": "text.muted",
    "$text-disabled": "text.disabled",
    "$text-primary": "text.primary",
    "$text-secondary": "text.muted",
    "$text-accent": "accent.default",
    "$text-success": "success.default",
    "$text-warning": "warning.default",
    "$text-error": "danger.default",
    "$success": "success.default",
    "$warning": "warning.default",
    "$error": "danger.default",
    "$border": "border.default",
    "$border-blurred": "border.subtle",
    "$focus": "focus.ring",
    "$link-color": "text.link",
    "$link-color-hover": "accent.hover",
    "$link-background": "bg.canvas",
    "$link-background-hover": "bg.hover",
    "$footer-key-foreground": "accent.default",
    "$footer-key-background": "bg.surface",
    "$footer-description-foreground": "text.muted",
    "$footer-description-background": "bg.surface",
    "$footer-foreground": "text.primary",
    "$footer-background": "bg.surface",
    "$scrollbar": "scrollbar.thumb",
    "$scrollbar-hover": "scrollbar.thumb-hover",
    "$scrollbar-active": "accent.default",
    "$scrollbar-background": "bg.canvas",
    "$scrollbar-corner-color": "bg.surface",
    "$scrollbar-background-hover": "bg.canvas",
    "$scrollbar-background-active": "bg.canvas",
    "$input-cursor-foreground": "bg.canvas",
    "$input-cursor-background": "accent.default",
    "$input-selection-background": "accent.soft",
    "$input-selection-foreground": "text.primary",
    "$block-cursor-background": "accent.default",
    "$block-cursor-foreground": "accent.contrast",
    "$block-cursor-blurred-background": "border.strong",
    "$block-cursor-blurred-foreground": "text.primary",
    "$block-hover-background": "bg.hover",
    "$table-header-background": "bg.surface-raised",
    "$table-header-foreground": "accent.default",
    "$table-cursor-background": "bg.active",
    "$table-cursor-foreground": "text.primary",
    "$toast-background": "bg.surface-raised",
    "$toast-foreground": "text.primary",
    "$toast-border": "border.default",
    "$toast-title-background": "bg.surface",
    "$toast-title-foreground": "accent.default",
}


def _textual_value(
    color: Color,
    mode: ColorMode,
    background: Color,
    *,
    flatten: bool,
) -> str:
    if mode is ColorMode.TRUE_COLOR:
        if color.a < 1.0 and flatten:
            return color.flatten(background).to_hex()
        if color.a < 1.0:
            return color.to_rgba_string()
        return color.to_hex()
    return quantize_color(color, mode, background).to_hex()


def textual_css_variables(
    theme: Theme,
    *,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    flatten: bool = True,
    include_qw_tokens: bool = True,
    prefix: str = "qw",
) -> dict[str, str]:
    """Return Textual ``$variable`` definitions for a theme.

    Includes Textual's built-in tokens (``$primary``, ``$surface``, ...) plus
    optional ``$qw-*`` variables for every semantic token.
    """
    resolved = ColorMode.parse(mode)
    background = theme.tokens.get("bg.canvas", Color(0, 0, 0, 1.0))
    variables: dict[str, str] = {}
    for css_name, token in TEXTUAL_TOKEN_MAP.items():
        color = theme.tokens.get(token)
        if color is None:
            continue
        variables[css_name] = _textual_value(
            color, resolved, background, flatten=flatten
        )
    if include_qw_tokens:
        for token, color in theme.tokens.items():
            variables[f"${prefix}-{_slug(token)}"] = _textual_value(
                color, resolved, background, flatten=flatten
            )
    return variables


textual_variables = textual_css_variables


def render_textual_css(
    theme: Theme,
    *,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    flatten: bool = True,
    include_base_rules: bool = True,
    scope: str = "Screen",
    include_qw_tokens: bool = True,
    extra_rules: Mapping[str, str] | None = None,
) -> str:
    """Generate Textual CSS (TCSS) variable definitions and base rules."""
    variables = textual_css_variables(
        theme,
        mode=mode,
        flatten=flatten,
        include_qw_tokens=include_qw_tokens,
    )
    lines = [
        f"/* QWAN theme: {theme.name} ({theme.mode}) */",
    ]
    for name in sorted(variables):
        lines.append(f"{name}: {variables[name]};")
    if include_base_rules:
        lines.extend(
            [
                "",
                f"{scope} {{",
                "    background: $background;",
                "    color: $foreground;",
                "}",
            ]
        )
    if extra_rules:
        for selector, body in extra_rules.items():
            lines.extend(["", f"{selector} {{", body.rstrip(), "}"])
    return "\n".join(lines) + "\n"


# ---------------------------------------------------------------------------
# Rich styles
# ---------------------------------------------------------------------------


@dataclass(frozen=True)
class RichStyleSpec:
    name: str
    foreground: str | None = None
    background: str | None = None
    attributes: tuple[str, ...] = ()


RICH_STYLE_SPECS: tuple[RichStyleSpec, ...] = (
    RichStyleSpec("qw.title", "text.primary", attributes=("bold",)),
    RichStyleSpec("qw.subtitle", "text.muted"),
    RichStyleSpec("qw.heading", "accent.default", attributes=("bold",)),
    RichStyleSpec("qw.header", "text.primary", "bg.surface", ("bold",)),
    RichStyleSpec("qw.footer", "text.muted", "bg.surface"),
    RichStyleSpec("qw.key", "accent.default", attributes=("bold",)),
    RichStyleSpec("qw.value", "text.primary"),
    RichStyleSpec("qw.accent", "accent.default", attributes=("bold",)),
    RichStyleSpec("qw.muted", "text.muted"),
    RichStyleSpec("qw.subtle", "text.subtle"),
    RichStyleSpec("qw.success", "success.default", attributes=("bold",)),
    RichStyleSpec("qw.warning", "warning.default", attributes=("bold",)),
    RichStyleSpec("qw.error", "danger.default", attributes=("bold",)),
    RichStyleSpec("qw.danger", "danger.default", attributes=("bold",)),
    RichStyleSpec("qw.info", "info.default"),
    RichStyleSpec("qw.code", "code.text", "code.bg"),
    RichStyleSpec("qw.code.header", "code.text", "code.bg-header", ("bold",)),
    RichStyleSpec("qw.code.keyword", "code.keyword", "code.bg"),
    RichStyleSpec("qw.code.string", "code.string", "code.bg"),
    RichStyleSpec("qw.code.number", "code.number", "code.bg"),
    RichStyleSpec("qw.code.comment", "code.comment", "code.bg", ("italic",)),
    RichStyleSpec("qw.code.function", "code.function", "code.bg"),
    RichStyleSpec("qw.code.type", "code.type", "code.bg"),
    RichStyleSpec("qw.code.operator", "code.operator", "code.bg"),
    RichStyleSpec("qw.code.variable", "code.variable", "code.bg"),
    RichStyleSpec("qw.link", "text.link", attributes=("underline",)),
    RichStyleSpec("qw.selected", "text.primary", "bg.active"),
    RichStyleSpec("qw.focus", "focus.ring", attributes=("bold",)),
    RichStyleSpec("qw.border", "border.default"),
    RichStyleSpec("qw.border.accent", "border.accent"),
    RichStyleSpec("qw.prompt", "accent.default", attributes=("bold",)),
    RichStyleSpec("qw.disabled", "text.disabled", attributes=("dim",)),
    RichStyleSpec("qw.table.header", "accent.default", "bg.surface-raised", ("bold",)),
    RichStyleSpec("qw.diff.added", "success.default"),
    RichStyleSpec("qw.diff.removed", "danger.default"),
    RichStyleSpec("qw.status.ok", "success.default", attributes=("bold",)),
    RichStyleSpec("qw.status.warn", "warning.default", attributes=("bold",)),
    RichStyleSpec("qw.status.err", "danger.default", attributes=("bold",)),
    RichStyleSpec("qw.node.input", "graph.node-input", attributes=("bold",)),
    RichStyleSpec("qw.node.op", "graph.node-op", attributes=("bold",)),
    RichStyleSpec("qw.node.weights", "graph.node-weights", attributes=("bold",)),
    RichStyleSpec("qw.node.attention", "graph.node-attention", attributes=("bold",)),
    RichStyleSpec("qw.node.activation", "graph.node-activation", attributes=("bold",)),
    RichStyleSpec("qw.node.output", "graph.node-output", attributes=("bold",)),
    RichStyleSpec("qw.node.control", "graph.node-control", attributes=("bold",)),
    RichStyleSpec("qw.node.const", "graph.node-const", attributes=("bold",)),
)


def format_rich_color(
    color: Color | str,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    *,
    background: Color | str | None = None,
) -> str:
    """Format a colour for a Rich style string.

    Truecolor emits ``#rrggbb``; fallbacks emit ``color(N)`` palette indices.
    """
    resolved = ColorMode.parse(mode)
    value = Color.parse(color)
    if value.a < 1.0:
        value = value.flatten(background if background is not None else Color(0, 0, 0, 1.0))
    if resolved is ColorMode.TRUE_COLOR:
        return value.to_hex()
    if resolved is ColorMode.ANSI256:
        return f"color({color_to_ansi256(value)})"
    return f"color({color_to_ansi16(value)})"


def rich_styles(
    theme: Theme,
    *,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    flatten: bool = True,
) -> dict[str, str]:
    """Generate Rich style strings for all semantic UI styles."""
    resolved = ColorMode.parse(mode)
    canvas = theme.tokens.get("bg.canvas", Color(0, 0, 0, 1.0))
    styles: dict[str, str] = {}
    for spec in RICH_STYLE_SPECS:
        fg_color = theme.tokens.get(spec.foreground) if spec.foreground else None
        bg_color = theme.tokens.get(spec.background) if spec.background else None
        parts: list[str] = []
        for attribute in spec.attributes:
            if attribute:
                parts.append(attribute)
        base_bg = bg_color if bg_color is not None else canvas
        if fg_color is not None:
            if resolved is ColorMode.TRUE_COLOR and flatten and fg_color.a < 1.0:
                fg_value = fg_color.flatten(base_bg)
            else:
                fg_value = fg_color
            parts.append(format_rich_color(fg_value, resolved, background=base_bg))
        if bg_color is not None:
            if resolved is ColorMode.TRUE_COLOR and flatten and bg_color.a < 1.0:
                bg_value = bg_color.flatten(canvas)
            else:
                bg_value = bg_color
            parts.append("on " + format_rich_color(bg_value, resolved, background=canvas))
        styles[spec.name] = " ".join(parts)
    return styles


def rich_theme(
    theme: Theme,
    *,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    inherit: bool = True,
) -> Any:
    """Build a :class:`rich.theme.Theme` from a semantic theme.

    Imports ``rich`` lazily so the rest of the package works without Rich.
    """
    try:
        from rich.theme import Theme as RichTheme
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise ImportError(
            "Rich is required to build a rich.theme.Theme; install textual/rich"
        ) from exc
    return RichTheme(styles=rich_styles(theme, mode=mode), inherit=inherit)


def rich_style_objects(
    theme: Theme,
    *,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
) -> dict[str, Any]:
    """Build :class:`rich.style.Style` objects from generated style strings."""
    try:
        from rich.style import Style
    except ImportError as exc:  # pragma: no cover - depends on environment
        raise ImportError("Rich is required to build rich.style.Style objects") from exc
    return {
        name: Style.parse(value) for name, value in rich_styles(theme, mode=mode).items()
    }


def apply_rich_theme(
    console: Any,
    theme: Theme,
    *,
    mode: ColorMode | str = ColorMode.TRUE_COLOR,
    inherit: bool = True,
) -> Any:
    """Push a generated Rich theme onto a ``rich.console.Console``."""
    rich_theme_obj = rich_theme(theme, mode=mode, inherit=inherit)
    push = getattr(console, "push_theme", None)
    if push is None:
        raise TypeError("console does not support push_theme")
    push(rich_theme_obj)
    return rich_theme_obj


__all__ = [
    "TEXTUAL_TOKEN_MAP",
    "RichStyleSpec",
    "RICH_STYLE_SPECS",
    "css_variable_name",
    "css_variables",
    "render_css_variables",
    "generate_css_variables",
    "render_theme_stylesheet",
    "textual_css_variables",
    "textual_variables",
    "render_textual_css",
    "format_rich_color",
    "rich_styles",
    "rich_theme",
    "rich_style_objects",
    "apply_rich_theme",
]

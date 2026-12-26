"""CSS, Textual (TCSS) and Rich exporters for QWAN Studio themes.

All exporters are pure standard-library transformations of a
:class:`~.theme.Theme`.  Optional Rich / Textual imports happen only inside
the functions that genuinely need those packages, and every integration
helper degrades safely to exportable dictionaries when they are unavailable
or a partial theme omits individual tokens.
"""

from __future__ import annotations

import re
from collections.abc import Iterable, Mapping
from dataclasses import dataclass
from typing import Any

from .color import Color, nearest_ansi16, nearest_ansi256
from .quantization import ColorTier, quantize_color
from .theme import Theme

__all__ = [
    "STUDIO_CSS_ALIASES",
    "TEXTUAL_TOKEN_MAP",
    "RichStyleSpec",
    "RICH_STYLE_SPECS",
    "css_variable_name",
    "css_variables",
    "render_css",
    "render_css_variables",
    "render_theme_stylesheet",
    "generate_css_variables",
    "textual_variables",
    "textual_css_variables",
    "render_textual_css",
    "format_rich_color",
    "rich_styles",
    "rich_theme",
    "rich_style_objects",
    "apply_rich_theme",
    "apply_textual_theme",
    "apply_to_target",
    "active_css_variables",
]


def _slug(token: str) -> str:
    return re.sub(r"[^a-z0-9]+", "-", str(token).lower()).strip("-")


def css_variable_name(token: str, prefix: str = "qw") -> str:
    """Return the CSS custom-property name for a semantic token."""
    slug = _slug(token)
    return f"--{prefix}-{slug}" if prefix else f"--{slug}"


# Studio web token spellings (studio/src/design/tokens.css) that differ from
# the canonical semantic token slug.  Both spellings are exported so web and
# terminal surfaces can consume the same theme.
STUDIO_CSS_ALIASES: dict[str, tuple[str, ...]] = {
    "bg.canvas-alt": ("bg-canvas-2",),
    "bg.topbar": ("topbar-bg",),
    "bg.scrim": ("scrim",),
    "bg.glass": ("glass",),
    "border.default": ("border",),
    "text.primary": ("text",),
    "accent.default": ("accent",),
    "info.default": ("info",),
    "success.default": ("success",),
    "warning.default": ("warning",),
    "danger.default": ("danger",),
    "neutral.default": ("neutral",),
}


def _effective_tier(theme: Theme, tier: ColorTier | str) -> ColorTier:
    resolved = ColorTier.parse(tier)
    if getattr(theme, "monochrome", False):
        return ColorTier.MONO
    return resolved


def _token_color(
    theme: Theme,
    token: str,
    tier: ColorTier,
    *,
    flatten: bool = False,
) -> Color | None:
    color = theme.tokens.get(token)
    if not isinstance(color, Color):
        return None
    background = theme.tokens.get("bg.canvas", Color(0, 0, 0, 1.0))
    if tier is ColorTier.TRUECOLOR:
        if flatten and color.a < 1.0:
            return color.flatten(background)
        return color
    x256 = theme.x256.get(token)
    ansi16 = theme.ansi16.get(token)
    return quantize_color(
        color,
        tier,
        background=background,
        flatten=True,
        x256=x256 if x256 is not None and 0 <= x256 <= 255 else None,
        ansi16=ansi16 if ansi16 is not None and 0 <= ansi16 <= 15 else None,
        monochrome=tier is ColorTier.MONO or bool(theme.monochrome),
    )


def _css_value(
    theme: Theme,
    token: str,
    tier: ColorTier,
    *,
    flatten: bool,
) -> str | None:
    color = _token_color(theme, token, tier, flatten=flatten)
    if color is None:
        return None
    if tier is ColorTier.TRUECOLOR:
        return color.to_css(alpha=True)
    return color.to_hex()


def css_variables(
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
    prefix: str = "qw",
    flatten: bool = False,
    include_meta: bool = False,
    include_aliases: bool = True,
) -> dict[str, str]:
    """Generate CSS custom properties for ``theme`` at ``tier``.

    ``mode`` is accepted as an alias for ``tier``.  Truecolor preserves alpha
    as ``rgba(...)`` unless ``flatten`` is true; 256/16/mono tiers emit opaque
    fallback values.  ``STUDIO_CSS_ALIASES`` adds studio-web variable names.
    """
    resolved = _effective_tier(theme, tier if mode is None else mode)
    values: dict[str, str] = {}
    for token in theme.tokens:
        value = _css_value(theme, token, resolved, flatten=flatten)
        if value is None:
            continue
        values[css_variable_name(token, prefix)] = value
    if include_aliases:
        for token, aliases in STUDIO_CSS_ALIASES.items():
            canonical_name = css_variable_name(token, prefix)
            if canonical_name not in values:
                continue
            for alias in aliases:
                alias_name = css_variable_name(alias, prefix)
                values.setdefault(alias_name, values[canonical_name])
    if include_meta:
        values[css_variable_name("theme-name", prefix)] = f'"{theme.name}"'
        values[css_variable_name("theme-mode", prefix)] = f'"{theme.mode}"'
        values[css_variable_name("color-tier", prefix)] = f'"{resolved.value}"'
        values[css_variable_name("monochrome", prefix)] = (
            "1" if theme.monochrome else "0"
        )
    return values


def render_css(
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
    prefix: str = "qw",
    selector: str | None = None,
    flatten: bool = False,
    include_meta: bool = True,
    include_aliases: bool = True,
) -> str:
    """Render a complete CSS rule block for one theme."""
    resolved = _effective_tier(theme, tier if mode is None else mode)
    if selector is None:
        selector = f':root[data-theme="{theme.name}"]'
    variables = css_variables(
        theme,
        tier=resolved,
        prefix=prefix,
        flatten=flatten,
        include_meta=include_meta,
        include_aliases=include_aliases,
    )
    lines = [f"{selector} {{", f"  color-scheme: {theme.mode};"]
    for name, value in variables.items():
        if name.endswith("-theme-name"):
            lines.append(f"  {name}: {value};")
        else:
            lines.append(f"  {name}: {value};")
    lines.append("}")
    return "\n".join(lines)


render_css_variables = render_css
generate_css_variables = render_css


def render_theme_stylesheet(
    themes: Iterable[Theme],
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
    prefix: str = "qw",
    flatten: bool = False,
    default_selector: str = ":root",
    include_aliases: bool = True,
) -> str:
    """Render CSS blocks for multiple themes; first theme also applies to root."""
    resolved = tier if mode is None else mode
    blocks: list[str] = []
    for index, theme in enumerate(themes):
        selector = f':root[data-theme="{theme.name}"]'
        blocks.append(
            render_css(
                theme,
                tier=resolved,
                prefix=prefix,
                selector=selector,
                flatten=flatten,
                include_aliases=include_aliases,
            )
        )
        if index == 0 and default_selector:
            blocks.append(
                render_css(
                    theme,
                    tier=resolved,
                    prefix=prefix,
                    selector=default_selector,
                    flatten=flatten,
                    include_aliases=include_aliases,
                )
            )
    return "\n\n".join(blocks)


# ---------------------------------------------------------------------------
# Textual CSS (TCSS)
# ---------------------------------------------------------------------------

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
    theme: Theme,
    token: str,
    tier: ColorTier,
    *,
    flatten: bool,
) -> str | None:
    color = _token_color(theme, token, tier, flatten=flatten or tier is not ColorTier.TRUECOLOR)
    if color is None:
        return None
    if tier is ColorTier.TRUECOLOR:
        if color.a < 1.0:
            return color.to_css(alpha=True)
        return color.to_hex()
    return color.to_hex()


def textual_variables(
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
    prefix: str = "qw",
    flatten: bool = False,
    include_qw_tokens: bool = True,
) -> dict[str, str]:
    """Return Textual ``$variable`` definitions for a theme."""
    resolved = _effective_tier(theme, tier if mode is None else mode)
    variables: dict[str, str] = {}
    for variable, token in TEXTUAL_TOKEN_MAP.items():
        value = _textual_value(theme, token, resolved, flatten=flatten)
        if value is not None:
            variables[variable] = value
    if include_qw_tokens:
        for token in theme.tokens:
            value = _textual_value(theme, token, resolved, flatten=flatten)
            if value is not None:
                variables[f"${prefix}-{_slug(token)}"] = value
    return variables


textual_css_variables = textual_variables


def render_textual_css(
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
    flatten: bool = False,
    include_base_rules: bool = True,
    scope: str = "Screen",
    prefix: str = "qw",
    include_qw_tokens: bool = True,
    extra_rules: Mapping[str, str] | None = None,
) -> str:
    """Generate Textual CSS (TCSS) variable definitions and base rules."""
    variables = textual_variables(
        theme,
        tier=tier,
        mode=mode,
        prefix=prefix,
        flatten=flatten,
        include_qw_tokens=include_qw_tokens,
    )
    lines = [f"/* QWAN theme: {theme.name} ({theme.mode}) */"]
    if not variables:
        lines.append("/* no tokens available; emit app defaults */")
        return "\n".join(lines) + "\n"
    for name in sorted(variables):
        lines.append(f"{name}: {variables[name]};")
    if include_base_rules:
        if "$background" in variables and "$foreground" in variables:
            lines.extend(
                [
                    "",
                    f"{scope} {{",
                    "    background: $background;",
                    "    color: $foreground;",
                    "}",
                ]
            )
        else:
            lines.extend(
                [
                    "",
                    "/* base rules omitted: background/foreground tokens unavailable */",
                ]
            )
    if extra_rules:
        for selector, body in extra_rules.items():
            lines.extend(["", f"{selector} {{", str(body).rstrip(), "}"])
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
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    *,
    mode: ColorTier | str | None = None,
    background: Color | str | None = None,
    x256: int | None = None,
    ansi16: int | None = None,
    monochrome: bool = False,
) -> str:
    """Format a colour for a Rich style string (``#hex`` or ``color(N)``)."""
    resolved = ColorTier.parse(tier if mode is None else mode)
    if monochrome or resolved is ColorTier.MONO:
        return ""
    value = Color.parse(color)
    bg = Color.parse(background) if background is not None else Color(0, 0, 0, 1.0)
    if value.a < 1.0:
        value = value.flatten(bg)
    if resolved is ColorTier.TRUECOLOR:
        return value.to_hex()
    if resolved is ColorTier.ANSI256:
        if x256 is not None and 0 <= int(x256) <= 255:
            return f"color({int(x256)})"
        return f"color({nearest_ansi256(value)})"
    if ansi16 is not None and 0 <= int(ansi16) <= 15:
        return f"color({int(ansi16)})"
    return f"color({nearest_ansi16(value)})"


def _mono_attributes(spec: RichStyleSpec) -> list[str]:
    attrs: list[str] = []
    for attribute in spec.attributes:
        if attribute == "dim":
            attribute = "bold"
        if attribute and attribute not in attrs:
            attrs.append(attribute)
    if spec.background is not None and "reverse" not in attrs:
        attrs.append("reverse")
    if not attrs:
        attrs.append("bold")
    return attrs


def rich_styles(
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
    prefix: str = "qw",
    flatten: bool = True,
    ascii_only: bool = False,
) -> dict[str, str]:
    """Generate Rich style strings for all semantic UI styles."""
    resolved = _effective_tier(theme, tier if mode is None else mode)
    canvas = theme.tokens.get("bg.canvas", Color(0, 0, 0, 1.0))
    styles: dict[str, str] = {}
    for spec in RICH_STYLE_SPECS:
        if resolved is ColorTier.MONO:
            attrs = _mono_attributes(spec)
            styles[spec.name] = " ".join(attrs)
            continue
        parts: list[str] = []
        for attribute in spec.attributes:
            if attribute:
                parts.append(attribute)
        if spec.foreground and spec.foreground in theme.tokens:
            base_bg = (
                theme.tokens.get(spec.background)
                if spec.background and spec.background in theme.tokens
                else canvas
            )
            fg_value = _token_color(
                theme,
                spec.foreground,
                resolved,
                flatten=flatten or resolved is not ColorTier.TRUECOLOR,
            )
            if fg_value is not None:
                formatted = format_rich_color(
                    fg_value,
                    resolved,
                    background=base_bg if base_bg is not None else canvas,
                    x256=theme.x256.get(spec.foreground),
                    ansi16=theme.ansi16.get(spec.foreground),
                )
                if formatted:
                    parts.append(formatted)
        if spec.background and spec.background in theme.tokens:
            bg_value = _token_color(
                theme,
                spec.background,
                resolved,
                flatten=flatten or resolved is not ColorTier.TRUECOLOR,
            )
            if bg_value is not None:
                formatted = format_rich_color(
                    bg_value,
                    resolved,
                    background=canvas,
                    x256=theme.x256.get(spec.background),
                    ansi16=theme.ansi16.get(spec.background),
                )
                if formatted:
                    parts.append("on " + formatted)
        styles[spec.name] = " ".join(parts) if parts else "default"
    return styles


def rich_theme(
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
    inherit: bool = True,
    prefix: str = "qw",
    ascii_only: bool = False,
    strict: bool = True,
) -> Any:
    """Build a :class:`rich.theme.Theme`; Rich is imported lazily."""
    try:
        from rich.theme import Theme as RichTheme
    except Exception as exc:
        if not strict:
            return None
        raise ImportError(
            "Rich is required to build rich.theme.Theme; install textual/rich"
        ) from exc
    styles = rich_styles(
        theme,
        tier=tier,
        mode=mode,
        prefix=prefix,
        ascii_only=ascii_only,
    )
    try:
        return RichTheme(styles=styles, inherit=inherit)
    except Exception as exc:
        if not strict:
            return None
        raise ImportError(f"could not build Rich theme: {exc}") from exc


def rich_style_objects(
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
) -> dict[str, Any]:
    """Build :class:`rich.style.Style` objects from generated style strings."""
    try:
        from rich.style import Style
    except Exception as exc:
        raise ImportError("Rich is required to build rich.style.Style objects") from exc
    return {
        name: Style.parse(value)
        for name, value in rich_styles(theme, tier=tier, mode=mode).items()
    }


def apply_rich_theme(
    console: Any,
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
    inherit: bool = True,
    ascii_only: bool = False,
) -> Any:
    """Push a generated Rich theme onto ``console`` with a safe fallback.

    When Rich is not installed, returns the generated style mapping so the
    caller can still consume it.  When the console lacks ``push_theme`` the
    style mapping is also returned rather than raising.
    """
    styles = rich_styles(
        theme, tier=tier, mode=mode, ascii_only=ascii_only
    )
    push = getattr(console, "push_theme", None)
    if push is None:
        return styles
    rich_theme_obj = rich_theme(
        theme,
        tier=tier,
        mode=mode,
        inherit=inherit,
        ascii_only=ascii_only,
        strict=False,
    )
    if rich_theme_obj is None:
        return styles
    try:
        push(rich_theme_obj)
    except Exception:
        return styles
    return rich_theme_obj


def _refresh_target(target: Any) -> bool:
    for name in ("refresh_css", "refresh"):
        callback = getattr(target, name, None)
        if callable(callback):
            try:
                callback()
                return True
            except Exception:
                continue
    return False


def apply_textual_theme(
    target: Any,
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
    ascii_only: bool = False,
    reduced_motion: bool = False,
    refresh: bool = True,
    register: bool = True,
) -> dict[str, Any]:
    """Apply ``theme`` to a Textual app/widget when Textual is available.

    The Textual import is lazy and optional.  If Textual is absent or the
    target does not support theme registration, the function returns a
    descriptor containing the fully computed ``variables`` mapping so a host
    can inject the CSS/TCSS itself.  It never raises for an unavailable
    optional dependency.
    """
    resolved = _effective_tier(theme, tier if mode is None else mode)
    variables = textual_variables(theme, tier=resolved)
    result: dict[str, Any] = {
        "applied": False,
        "engine": "fallback",
        "theme": theme.name,
        "tier": resolved.value,
        "ascii_only": bool(ascii_only),
        "reduced_motion": bool(reduced_motion),
        "variables": variables,
        "error": None,
    }
    if target is None:
        return result
    textual_theme = None
    try:
        from textual.theme import Theme as TextualTheme
    except Exception as exc:
        result["error"] = f"textual unavailable: {exc}"
        return result
    try:
        try:
            textual_theme = TextualTheme(
                name=theme.name,
                variables=variables,
                dark=theme.mode != "light",
            )
        except TypeError:
            textual_theme = TextualTheme(
                name=theme.name,
                dark=theme.mode != "light",
            )
    except Exception as exc:
        result["error"] = f"could not build Textual theme: {exc}"
        return result
    applied = False
    if register and callable(getattr(target, "register_theme", None)):
        try:
            target.register_theme(textual_theme)
            applied = True
        except Exception as exc:
            result["error"] = f"register_theme failed: {exc}"
    if applied and callable(getattr(target, "set_theme", None)):
        try:
            target.set_theme(theme.name)
        except Exception as exc:
            result["error"] = f"set_theme failed: {exc}"
    elif not applied and hasattr(target, "theme"):
        try:
            setattr(target, "theme", theme.name)
            applied = True
        except Exception as exc:
            result["error"] = f"set theme attribute failed: {exc}"
    if applied:
        result["applied"] = True
        result["engine"] = "textual"
        if refresh:
            result["refreshed"] = _refresh_target(target)
    try:
        setattr(target, "qwan_theme_variables", variables)
    except Exception:
        pass
    return result


def apply_to_target(
    target: Any,
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    mode: ColorTier | str | None = None,
    ascii_only: bool = False,
    reduced_motion: bool = False,
    refresh: bool = True,
) -> Any:
    """Dispatch theme application to a Rich console or Textual target."""
    if target is None:
        return {"applied": False, "engine": "none", "theme": theme.name}
    has_push_theme = callable(getattr(target, "push_theme", None))
    has_textual = any(
        callable(getattr(target, name, None))
        for name in ("register_theme", "set_theme", "refresh_css")
    )
    module_name = type(target).__module__.lower()
    if has_push_theme or "rich" in module_name:
        return apply_rich_theme(
            target,
            theme,
            tier=tier,
            mode=mode,
            ascii_only=ascii_only,
        )
    if has_textual or "textual" in module_name:
        return apply_textual_theme(
            target,
            theme,
            tier=tier,
            mode=mode,
            ascii_only=ascii_only,
            reduced_motion=reduced_motion,
            refresh=refresh,
        )
    return apply_textual_theme(
        target,
        theme,
        tier=tier,
        mode=mode,
        ascii_only=ascii_only,
        reduced_motion=reduced_motion,
        refresh=refresh,
    )


def active_css_variables(
    *,
    tier: ColorTier | str | None = None,
    prefix: str = "qw",
    flatten: bool = False,
    include_meta: bool = False,
) -> dict[str, str]:
    """CSS variables for the process-wide active theme (lazy import)."""
    from .manager import get_theme_manager

    manager = get_theme_manager()
    return manager.css_variables(
        tier=tier,
        prefix=prefix,
        flatten=flatten,
        include_meta=include_meta,
    )

"""Typography scale for Studio web surfaces and terminal text hierarchy.

Two complementary systems live here:

* :data:`TYPE_SCALE` — the browser Studio type ramp (rem/px sizes, weights,
  line heights, tracking), mirroring ``studio/src/design/tokens.css``.
* :data:`TERMINAL_ROLES` — the terminal hierarchy from
  ``docs/spec/cli-theme.md`` §4.1, where "size" does not exist and hierarchy
  comes from weight, tone, spacing and structure.

Neither downloads fonts nor depends on Rich/Textual; export helpers turn these
specs into CSS strings or :class:`~studio.design.tokens.export.TerminalStyle`
values.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass
from enum import Enum
from types import MappingProxyType
from typing import Any, Optional, Union

__all__ = [
    "FONTS",
    "FONT_SIZES",
    "FONT_SIZES_PX",
    "FONT_SIZES_REM",
    "FONT_STACKS",
    "FONT_WEIGHTS",
    "LETTER_SPACINGS",
    "LINE_HEIGHTS",
    "TERMINAL_ROLES",
    "TYPE_SCALE",
    "TerminalTextRole",
    "TextRole",
    "TypographyToken",
    "code_css",
    "terminal_role",
    "type_css",
    "type_token",
    "type_rich_style",
    "typography_role",
]


FONT_STACKS: Mapping[str, tuple[str, ...]] = MappingProxyType(
    {
        "sans": (
            "Inter",
            "SF Pro Text",
            "ui-sans-serif",
            "system-ui",
            "-apple-system",
            "BlinkMacSystemFont",
            "Segoe UI",
            "Roboto",
            "Helvetica Neue",
            "Arial",
            "sans-serif",
        ),
        "mono": (
            "JetBrains Mono",
            "SF Mono",
            "ui-monospace",
            "SFMono-Regular",
            "Menlo",
            "Monaco",
            "Consolas",
            "Liberation Mono",
            "monospace",
        ),
    }
)


def _stack(family: str, generic: str) -> str:
    parts = []
    for name in FONT_STACKS[family]:
        if name in {"ui-sans-serif", "system-ui", "ui-monospace"} or name == generic:
            parts.append(name)
        else:
            parts.append(f'"{name}"')
    return ", ".join(parts)


FONTS: Mapping[str, str] = MappingProxyType(
    {
        "sans": _stack("sans", "sans-serif"),
        "mono": _stack("mono", "monospace"),
    }
)
FONT_MONO = FONTS["mono"]
FONT_SANS = FONTS["sans"]

#: CSS font sizes (rem / clamp), keyed by scale step.
FONT_SIZES: Mapping[str, str] = MappingProxyType(
    {
        "2xs": "0.6875rem",
        "xs": "0.75rem",
        "sm": "0.8125rem",
        "base": "0.875rem",
        "md": "0.9375rem",
        "lg": "1.0625rem",
        "xl": "1.25rem",
        "2xl": "1.5rem",
        "3xl": "2rem",
        "4xl": "clamp(2.25rem, 4vw, 3.25rem)",
    }
)

FONT_SIZES_REM: Mapping[str, str] = MappingProxyType(
    {key: value for key, value in FONT_SIZES.items() if key != "4xl"}
)
FONT_SIZES_PX: Mapping[str, int] = MappingProxyType(
    {
        "2xs": 11,
        "xs": 12,
        "sm": 13,
        "base": 14,
        "md": 15,
        "lg": 17,
        "xl": 20,
        "2xl": 24,
        "3xl": 32,
        "4xl": 36,  # lower bound of clamp(2.25rem, 4vw, 3.25rem)
    }
)

FONT_WEIGHTS: Mapping[str, int] = MappingProxyType(
    {"regular": 400, "medium": 500, "semibold": 600, "bold": 700}
)
LINE_HEIGHTS: Mapping[str, float] = MappingProxyType(
    {"tight": 1.2, "snug": 1.4, "normal": 1.6}
)
LETTER_SPACINGS: Mapping[str, float] = MappingProxyType(
    {"tight": -0.02, "normal": 0.0, "wide": 0.08, "wider": 0.14}
)


class TextRole(str, Enum):
    """Browser/Studio semantic type roles."""

    DISPLAY = "display"
    TITLE = "title"
    HEADING = "heading"
    SUBHEADING = "subheading"
    BODY = "body"
    BODY_SM = "body_sm"
    LABEL = "label"
    EYEBROW = "eyebrow"
    CAPTION = "caption"
    CODE = "code"
    CODE_INLINE = "code_inline"
    TABLE_HEADER = "table_header"
    METRIC = "metric"
    KEYCAP = "keycap"
    BRAND = "brand"

    @classmethod
    def parse(cls, value: Any) -> "TextRole":
        if isinstance(value, cls):
            return value
        text = str(value or "").strip().lower().replace("-", "_").replace(" ", "_")
        aliases = {
            "h1": cls.TITLE,
            "h2": cls.HEADING,
            "h3": cls.SUBHEADING,
            "subtitle": cls.SUBHEADING,
            "text": cls.BODY,
            "small": cls.CAPTION,
            "caption_sm": cls.CAPTION,
            "label_uppercase": cls.EYEBROW,
            "overline": cls.EYEBROW,
            "code_block": cls.CODE,
            "inline_code": cls.CODE_INLINE,
            "mono": cls.CODE,
            "metric_lg": cls.METRIC,
            "kbd": cls.KEYCAP,
            "key": cls.KEYCAP,
        }
        text = aliases.get(text, text)
        try:
            return cls(text)
        except ValueError as exc:
            raise KeyError(f"Unknown text role {value!r}; expected one of {', '.join(r.value for r in cls)}") from exc


@dataclass(frozen=True, slots=True)
class TypographyToken:
    """One browser type-scale role."""

    role: TextRole
    size: str
    size_css: str
    size_px: int
    font: str
    weight: int
    line_height: float
    tracking_em: float
    transform: str
    tone: str
    terminal_attrs: tuple[str, ...]
    description: str

    def css(self) -> str:
        """CSS declarations for this role (without selector)."""
        decls = [
            f"font-family: var(--qw-font-{self.font})",
            f"font-size: {self.size_css}",
            f"font-weight: {self.weight}",
            f"line-height: {self.line_height:g}",
        ]
        if self.tracking_em:
            decls.append(f"letter-spacing: {self.tracking_em:g}em")
        if self.transform and self.transform != "none":
            decls.append(f"text-transform: {self.transform}")
        return "; ".join(decls) + ";"

    def css_variables(self) -> dict[str, str]:
        """Role-scoped custom properties (``--qw-type-<role>-*``)."""
        prefix = f"--qw-type-{self.role.value.replace('_', '-')}"
        variables = {
            f"{prefix}-family": f"var(--qw-font-{self.font})",
            f"{prefix}-size": self.size_css,
            f"{prefix}-weight": str(self.weight),
            f"{prefix}-leading": f"{self.line_height:g}",
            f"{prefix}-tracking": f"{self.tracking_em:g}em",
        }
        if self.transform and self.transform != "none":
            variables[f"{prefix}-transform"] = self.transform
        return variables


def _type(
    role: TextRole,
    size: str,
    font: str,
    weight: int,
    leading: str,
    tracking: str,
    transform: str,
    tone: str,
    terminal_attrs: tuple[str, ...],
    description: str,
) -> TypographyToken:
    return TypographyToken(
        role=role,
        size=size,
        size_css=FONT_SIZES[size],
        size_px=FONT_SIZES_PX[size],
        font=font,
        weight=weight,
        line_height=LINE_HEIGHTS[leading],
        tracking_em=LETTER_SPACINGS[tracking],
        transform=transform,
        tone=tone,
        terminal_attrs=terminal_attrs,
        description=description,
    )


TYPE_SCALE: Mapping[TextRole, TypographyToken] = MappingProxyType(
    {
        TextRole.DISPLAY: _type(
            TextRole.DISPLAY, "4xl", "sans", FONT_WEIGHTS["bold"], "tight", "tight",
            "none", "accent", ("bold",), "Hero/empty-state display headline.",
        ),
        TextRole.TITLE: _type(
            TextRole.TITLE, "2xl", "sans", FONT_WEIGHTS["bold"], "tight", "tight",
            "none", "text", ("bold",), "Screen or page title.",
        ),
        TextRole.HEADING: _type(
            TextRole.HEADING, "xl", "sans", FONT_WEIGHTS["semibold"], "tight", "normal",
            "none", "text", ("bold",), "Section heading.",
        ),
        TextRole.SUBHEADING: _type(
            TextRole.SUBHEADING, "lg", "sans", FONT_WEIGHTS["semibold"], "snug", "normal",
            "none", "text", ("bold",), "Card or panel subheading.",
        ),
        TextRole.BODY: _type(
            TextRole.BODY, "base", "sans", FONT_WEIGHTS["regular"], "normal", "normal",
            "none", "text", (), "Default body and control text.",
        ),
        TextRole.BODY_SM: _type(
            TextRole.BODY_SM, "sm", "sans", FONT_WEIGHTS["regular"], "normal", "normal",
            "none", "text", (), "Compact body text.",
        ),
        TextRole.LABEL: _type(
            TextRole.LABEL, "sm", "sans", FONT_WEIGHTS["medium"], "snug", "normal",
            "none", "text", ("bold",), "Field, button and tab labels.",
        ),
        TextRole.EYEBROW: _type(
            TextRole.EYEBROW, "xs", "sans", FONT_WEIGHTS["semibold"], "tight", "wide",
            "uppercase", "text_muted", ("bold",), "Tiny uppercase group eyebrow.",
        ),
        TextRole.CAPTION: _type(
            TextRole.CAPTION, "xs", "sans", FONT_WEIGHTS["regular"], "snug", "normal",
            "none", "text_subtle", (), "Non-essential captions and counts.",
        ),
        TextRole.CODE: _type(
            TextRole.CODE, "sm", "mono", FONT_WEIGHTS["regular"], "normal", "normal",
            "none", "code_text", (), "Code blocks, hashes, paths and data.",
        ),
        TextRole.CODE_INLINE: _type(
            TextRole.CODE_INLINE, "base", "mono", FONT_WEIGHTS["regular"], "normal", "normal",
            "none", "code_text", (), "Inline code tokens and identifiers.",
        ),
        TextRole.TABLE_HEADER: _type(
            TextRole.TABLE_HEADER, "xs", "sans", FONT_WEIGHTS["semibold"], "tight", "wide",
            "uppercase", "text_muted", ("bold",), "Table column headers.",
        ),
        TextRole.METRIC: _type(
            TextRole.METRIC, "2xl", "mono", FONT_WEIGHTS["semibold"], "tight", "tight",
            "none", "text", ("bold",), "Large tabular metric value.",
        ),
        TextRole.KEYCAP: _type(
            TextRole.KEYCAP, "xs", "mono", FONT_WEIGHTS["semibold"], "tight", "normal",
            "none", "text", ("bold", "reverse"), "Keyboard key chip.",
        ),
        TextRole.BRAND: _type(
            TextRole.BRAND, "lg", "sans", FONT_WEIGHTS["bold"], "tight", "wide",
            "none", "accent", ("bold",), "Product brand / signal mark.",
        ),
    }
)


@dataclass(frozen=True, slots=True)
class TerminalTextRole:
    """Text hierarchy role for terminal/TUI screens (no pixel sizes)."""

    name: str
    tone: str
    attrs: tuple[str, ...]
    description: str
    sample: str

    def css(self) -> str:
        return "; ".join((self.tone, *self.attrs))


TERMINAL_ROLES: Mapping[str, TerminalTextRole] = MappingProxyType(
    {
        "brand": TerminalTextRole(
            "brand", "accent", ("bold",),
            "Brand mark, preceded by the signal glyph.", "◆ QWAN",
        ),
        "screen_title": TerminalTextRole(
            "screen_title", "text", ("bold",),
            "Screen title in sentence case.", "Training run",
        ),
        "section_heading": TerminalTextRole(
            "section_heading", "text", ("bold",),
            "Section heading with one blank row above.", "Checks",
        ),
        "eyebrow": TerminalTextRole(
            "eyebrow", "text_muted", ("bold",),
            "Tiny uppercase label; no body letter spacing.", "WORKSPACE",
        ),
        "body": TerminalTextRole(
            "body", "text", (),
            "Default body text and messages.", "Description",
        ),
        "secondary": TerminalTextRole(
            "secondary", "text_muted", (),
            "Metadata, timestamps and hints.", "2m ago",
        ),
        "caption": TerminalTextRole(
            "caption", "text_subtle", (),
            "Non-essential caption or disabled hint only.", "12 items",
        ),
        "code": TerminalTextRole(
            "code", "code_text", (),
            "Hashes, paths, IDs and data aligned in columns.", "a91f3c",
        ),
        "code_muted": TerminalTextRole(
            "code_muted", "code_muted", (),
            "Secondary code metadata/comments.", "// note",
        ),
        "table_header": TerminalTextRole(
            "table_header", "text_muted", ("bold",),
            "Table headers, uppercase optional.", "NAME  KIND",
        ),
        "numeric": TerminalTextRole(
            "numeric", "text", ("bold",),
            "Right-aligned metric value; unit uses secondary.", "1.24 MiB",
        ),
        "keycap": TerminalTextRole(
            "keycap", "text", ("bold", "reverse"),
            "Key cap with one-cell padding or [brackets] in ASCII.", " Ctrl-K ",
        ),
        "link": TerminalTextRole(
            "link", "link", ("underline",),
            "Inline action/link text.", "Open run",
        ),
        "error_lead": TerminalTextRole(
            "error_lead", "error", ("bold",),
            "Error prefix only; error body stays text.primary.", "✕ error[E42]",
        ),
        "success_lead": TerminalTextRole(
            "success_lead", "success", ("bold",),
            "Success prefix/glyph in status cells.", "✓ ok",
        ),
        "warning_lead": TerminalTextRole(
            "warning_lead", "warning", ("bold",),
            "Warning prefix/glyph in status cells.", "! warn",
        ),
    }
)


def type_token(role: Union[TextRole, str] = TextRole.BODY) -> TypographyToken:
    """Return the :class:`TypographyToken` for a browser/studio role."""
    return TYPE_SCALE[TextRole.parse(role)]


def typography_role(role: Union[TextRole, str] = TextRole.BODY) -> TypographyToken:
    """Alias for :func:`type_token`."""
    return type_token(role)


def type_css(role: Union[TextRole, str] = TextRole.BODY) -> str:
    """CSS declarations for ``role`` (e.g. ``font-size: 0.875rem; ...``)."""
    return type_token(role).css()


def code_css(role: Union[TextRole, str] = TextRole.CODE, *, inline: bool = False) -> str:
    """Monospace CSS declarations; ``inline=True`` uses the inline code role."""
    return type_token(TextRole.CODE_INLINE if inline else role).css()


def terminal_role(name: str) -> TerminalTextRole:
    """Return a terminal text role by name."""
    key = str(name or "body").strip().lower().replace("-", "_").replace(" ", "_")
    aliases = {
        "title": "screen_title",
        "heading": "section_heading",
        "subheading": "section_heading",
        "label": "eyebrow",
        "muted": "secondary",
        "mono": "code",
        "metric": "numeric",
        "key": "keycap",
        "error": "error_lead",
        "success": "success_lead",
        "warning": "warning_lead",
        "warn": "warning_lead",
    }
    key = aliases.get(key, key)
    if key not in TERMINAL_ROLES:
        raise KeyError(f"Unknown terminal text role {name!r}; expected one of {', '.join(TERMINAL_ROLES)}")
    return TERMINAL_ROLES[key]


def type_rich_style(
    role: Union[TextRole, str] = TextRole.BODY,
    theme: Optional[str] = None,
    tier: Any = "truecolor",
    *,
    on: Optional[Any] = None,
) -> str:
    """Rich style string for a browser type role (lazy import of export)."""
    from .export import terminal_style

    token = type_token(role)
    return terminal_style(token.tone, theme, tier, on=on, attrs=token.terminal_attrs).rich_style()

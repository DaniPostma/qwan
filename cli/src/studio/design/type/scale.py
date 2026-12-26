"""Type scale and text-role definitions for Studio and terminal surfaces.

The browser scales mirror ``studio/src/design/tokens.ts`` / ``tokens.css``;
terminal roles encode the CLI design spec (§4.1): terminal cells only, no
font downloads, no emoji, hierarchy from weight/tone/spacing/structure.

All values are plain data so views can consume them without importing a
renderer or triggering any I/O.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

# ---------------------------------------------------------------------------
# Browser/Studio numeric scale (rem, 1rem = 16px by default)
# ---------------------------------------------------------------------------
ROOT_FONT_PX = 16.0

TYPE_SIZES_REM: Dict[str, float] = {
    "2xs": 0.6875,
    "xs": 0.75,
    "sm": 0.8125,
    "base": 0.875,
    "md": 0.9375,
    "lg": 1.0625,
    "xl": 1.25,
    "2xl": 1.5,
    "3xl": 2.0,
}

# Responsive display size is a clamp() token rather than a single rem value.
TYPE_4XL_CLAMP: Tuple[str, str, str] = ("2.25rem", "4vw", "3.25rem")

TYPE_WEIGHTS: Dict[str, int] = {
    "regular": 400,
    "medium": 500,
    "semibold": 600,
    "bold": 700,
}

TYPE_LEADING: Dict[str, float] = {
    "tight": 1.2,
    "snug": 1.4,
    "normal": 1.6,
}

SPACING_REM: Dict[int, float] = {
    0: 0.0,
    1: 0.25,
    2: 0.5,
    3: 0.75,
    4: 1.0,
    5: 1.25,
    6: 1.5,
    7: 1.75,
    8: 2.0,
    10: 2.5,
    12: 3.0,
    16: 4.0,
    20: 5.0,
}

TYPE_SIZE_ORDER: Tuple[str, ...] = tuple(TYPE_SIZES_REM.keys()) + ("4xl",)

# Font family stacks used by browser surfaces; terminal uses the system mono.
FONT_SANS_FALLBACK: Tuple[str, ...] = (
    "Inter",
    "SF Pro Text",
    "ui-sans-serif",
    "system-ui",
    "-apple-system",
    "BlinkMacSystemFont",
    "Segoe UI",
    "Roboto",
    "sans-serif",
)

FONT_MONO_FALLBACK: Tuple[str, ...] = (
    "JetBrains Mono",
    "SF Mono",
    "ui-monospace",
    "SFMono-Regular",
    "Menlo",
    "Consolas",
    "Liberation Mono",
    "DejaVu Sans Mono",
    "monospace",
)


def size_rem(name: str) -> float:
    """Return the rem value for a named scale step (raises KeyError)."""
    if name == "4xl":
        return 3.25
    return TYPE_SIZES_REM[name]


def size_px(name: str, root_px: float = ROOT_FONT_PX) -> float:
    """Return the pixel value for a named scale step."""
    return round(size_rem(name) * float(root_px), 4)


def size_css(name: str) -> str:
    """Return a CSS length (or clamp expression) for a scale step."""
    if name == "4xl":
        return f"clamp({TYPE_4XL_CLAMP[0]}, {TYPE_4XL_CLAMP[1]}, {TYPE_4XL_CLAMP[2]})"
    return f"{size_rem(name):g}rem"


def spacing_px(step: int, root_px: float = ROOT_FONT_PX) -> float:
    if step not in SPACING_REM:
        raise KeyError(f"unknown spacing step: {step!r}")
    return round(SPACING_REM[step] * float(root_px), 4)


def line_height_px(size_name: str, leading: str = "normal", root_px: float = ROOT_FONT_PX) -> float:
    return round(size_px(size_name, root_px) * TYPE_LEADING[leading], 4)


def type_scale_css_vars(prefix: str = "--type-") -> Dict[str, str]:
    """Emit CSS custom properties for the scale."""
    out: Dict[str, str] = {}
    for name in TYPE_SIZE_ORDER:
        out[f"{prefix}size-{name}"] = size_css(name)
    for name, value in TYPE_WEIGHTS.items():
        out[f"{prefix}weight-{name}"] = str(value)
    for name, value in TYPE_LEADING.items():
        out[f"{prefix}leading-{name}"] = str(value)
    return out


# ---------------------------------------------------------------------------
# Terminal text roles (CLI design spec §4.1)
# ---------------------------------------------------------------------------
@dataclass(frozen=True)
class TypeRole:
    """Semantic text role for terminal rendering.

    ``tone`` is a semantic token name (``accent``, ``text.primary``, etc.),
    consumed by the theme layer.  ``emphasis`` lists terminal attributes from
    ``bold``, ``dim``, ``italic``, ``underline``, ``reverse``; never rely on
    one cue alone for status.  ``gap_before``/``gap_after`` are blank rows.
    """

    name: str
    tone: str
    emphasis: Tuple[str, ...] = ()
    transform: str = "none"  # none | uppercase | sentence
    gap_before: int = 0
    gap_after: int = 0
    prefix_glyph: Optional[str] = None
    max_width: Optional[int] = None
    wrap: bool = True
    description: str = ""

    def style_attrs(self) -> Tuple[str, ...]:
        return self.emphasis


TYPE_ROLES: Dict[str, TypeRole] = {
    "brand": TypeRole(
        "brand",
        "accent",
        ("bold",),
        gap_after=0,
        prefix_glyph="brand_diamond",
        wrap=False,
        description="Top-bar brand mark (◆ QWAN / * QWAN).",
    ),
    "screen_title": TypeRole(
        "screen_title",
        "text.primary",
        ("bold",),
        transform="sentence",
        gap_after=1,
        max_width=100,
        description="Screen title, sentence case.",
    ),
    "section_heading": TypeRole(
        "section_heading",
        "text.primary",
        ("bold",),
        gap_before=1,
        gap_after=0,
        max_width=100,
        description="Section heading with one blank row above.",
    ),
    "subsection_heading": TypeRole(
        "subsection_heading",
        "text.primary",
        ("bold",),
        gap_before=0,
        gap_after=0,
        max_width=100,
        description="Sub-heading within a section; lighter weight than section.",
    ),
    "eyebrow": TypeRole(
        "eyebrow",
        "text.muted",
        (),
        transform="uppercase",
        gap_after=0,
        max_width=100,
        wrap=False,
        description="Tiny uppercase label (WORKSPACE, RUNNING).",
    ),
    "label": TypeRole(
        "label",
        "text.primary",
        ("bold",),
        max_width=100,
        description="Form/control label.",
    ),
    "body": TypeRole(
        "body",
        "text.primary",
        (),
        max_width=100,
        description="Primary prose; line length <= 100 cells.",
    ),
    "secondary": TypeRole(
        "secondary",
        "text.muted",
        (),
        max_width=100,
        description="Metadata, timestamps, hints.",
    ),
    "caption": TypeRole(
        "caption",
        "text.subtle",
        (),
        max_width=100,
        description="Non-essential counts/disabled hints only.",
    ),
    "mono": TypeRole(
        "mono",
        "code.text",
        (),
        max_width=100,
        wrap=False,
        description="Code/data/identifiers on code background; no wrapping by default.",
    ),
    "code_header": TypeRole(
        "code_header",
        "code.muted",
        ("bold",),
        gap_after=0,
        wrap=False,
        description="Code block header row (title + copy hint).",
    ),
    "table_header": TypeRole(
        "table_header",
        "text.muted",
        ("bold",),
        transform="uppercase",
        gap_after=0,
        wrap=False,
        description="Table header labels (uppercase optional).",
    ),
    "numeric": TypeRole(
        "numeric",
        "text.primary",
        (),
        gap_after=0,
        wrap=False,
        description="Right-aligned numeric cell; unit in text.muted.",
    ),
    "key_cap": TypeRole(
        "key_cap",
        "text.primary",
        ("reverse", "bold"),
        wrap=False,
        description="Key chip: 1-cell padding, reverse/raised background.",
    ),
    "status": TypeRole(
        "status",
        "text.primary",
        (),
        wrap=False,
        description="Status line: glyph + word, never glyph or color alone.",
    ),
    "hint": TypeRole(
        "hint",
        "text.muted",
        (),
        max_width=100,
        description="Key-hint row / inline hint text.",
    ),
}

ROLE_ORDER: Tuple[str, ...] = tuple(TYPE_ROLES.keys())


def get_role(name: str) -> TypeRole:
    try:
        return TYPE_ROLES[name]
    except KeyError:
        raise KeyError(f"unknown type role: {name!r}") from None


def role_names() -> Tuple[str, ...]:
    return ROLE_ORDER


def roles_with_emphasis(attr: str) -> Tuple[str, ...]:
    return tuple(r.name for r in TYPE_ROLES.values() if attr in r.emphasis)


def apply_transform(text: str, transform: str) -> str:
    """Apply a role text transform without touching inline markup content."""
    raw = str(text)
    if transform == "uppercase":
        return raw.upper()
    if transform == "sentence":
        if not raw:
            return raw
        # Capitalise the first alphabetic character; preserve the rest.
        for idx, ch in enumerate(raw):
            if ch.isalpha():
                return raw[:idx] + ch.upper() + raw[idx + 1 :]
        return raw
    return raw


__all__ = [
    "FONT_MONO_FALLBACK",
    "FONT_SANS_FALLBACK",
    "ROLE_ORDER",
    "ROOT_FONT_PX",
    "SPACING_REM",
    "TYPE_4XL_CLAMP",
    "TYPE_LEADING",
    "TYPE_ROLES",
    "TYPE_SIZE_ORDER",
    "TYPE_SIZES_REM",
    "TYPE_WEIGHTS",
    "TypeRole",
    "apply_transform",
    "get_role",
    "line_height_px",
    "role_names",
    "roles_with_emphasis",
    "size_css",
    "size_px",
    "size_rem",
    "spacing_px",
    "type_scale_css_vars",
]

"""Unified theme object and helper accessors for Studio design tokens.

:class:`Theme` bundles one palette variant with a density mode and optional
colour tier so screens can pass a single value around::

    from studio.design.tokens import get_theme, ColorTier

    theme = get_theme("dark", density="comfortable", tier=ColorTier.ANSI256)
    theme.color("accent")              # Color (quantised for ANSI-256)
    theme.state("running").fg          # state colour pair
    theme.retrieval("graph")           # category colour
    theme.shadow_css("md")             # CSS shadow for this theme
    theme.css_variables()              # --qw-* custom properties
    theme.textual_variables()          # $qwan-* Textual variables (without $)

:func:`token_value` resolves dotted token names (``color.accent``,
``space.md``, ``radius.lg``, ``shadow.sm``, ``duration.fast``,
``easing.out``, ``text.body``) for tooling, docs and validation.
"""

from __future__ import annotations

import os
from collections.abc import Mapping
from dataclasses import dataclass, field, replace
from enum import Enum
from types import MappingProxyType
from typing import Any, Optional, Union

from .color import Color, ColorTier, parse_color
from .motion import (
    COMPONENT_MOTION,
    DURATION_MS,
    EASINGS,
    ComponentMotion,
    EasingName,
    duration_ms,
    ease,
    easing,
)
from .palette import (
    ALIASES,
    GRADIENTS,
    RETRIEVAL_CATEGORIES,
    SEMANTIC_GROUPS,
    SEMANTIC_TOKENS,
    STATE_ORDER,
    THEME_SPECS,
    Gradient,
    RetrievalCategory,
    SemanticToken,
    StateColor,
    ThemeName,
    ThemeSpec,
    all_theme_gradients,
    color_for,
    gradient_for,
    normalize_token,
    resolve_color,
    retrieval_colors,
    sample_gradient,
    semantic_colors,
    state_color,
    state_colors,
    status_bar_colors,
    theme_palette,
    theme_spec,
)
from .scales import (
    BREAKPOINTS,
    DENSITY_METRICS,
    ELEVATION,
    LAYOUT,
    RADII_PX,
    SHADOWS,
    SPACING_PX,
    Density,
    DensityMetrics,
    LayoutMetrics,
    density_metrics,
    radius,
    radius_css,
    shadow,
    shadow_css,
    spacing_cells,
    spacing_css,
    spacing_px,
    spacing_rem,
)
from .typography import TYPE_SCALE, TERMINAL_ROLES, TextRole, TypographyToken, type_token

__all__ = [
    "TOKEN_CATEGORIES",
    "THEME_NAMES",
    "Theme",
    "ThemeManager",
    "TokenDescriptor",
    "detect_density",
    "detect_theme",
    "detect_tier",
    "get_theme",
    "list_themes",
    "token_catalog",
    "token_catalog_map",
    "token_value",
    "theme_from_env",
]

THEME_NAMES: tuple[ThemeName, ...] = (
    ThemeName.DARK,
    ThemeName.LIGHT,
    ThemeName.HIGH_CONTRAST,
    ThemeName.MONO,
)

TOKEN_CATEGORIES: tuple[str, ...] = (
    "color",
    "theme",
    "space",
    "radius",
    "shadow",
    "duration",
    "easing",
    "text",
    "glyph",
    "density",
)


@dataclass(frozen=True, slots=True)
class TokenDescriptor:
    """Documentation metadata for one named token."""

    name: str
    category: str
    value: Any
    description: str = ""
    themes: tuple[str, ...] = ()


def detect_theme(env: Optional[Mapping[str, str]] = None) -> ThemeName:
    """Resolve the initial theme from ``QWAN_THEME`` / ``QWAN_STUDIO_THEME``."""
    source = os.environ if env is None else env
    raw = source.get("QWAN_STUDIO_THEME") or source.get("QWAN_THEME") or ""
    if not raw:
        return ThemeName.DARK
    try:
        return ThemeName.parse(raw)
    except ValueError:
        return ThemeName.DARK


def detect_density(env: Optional[Mapping[str, str]] = None) -> Density:
    """Resolve the initial density from ``QWAN_DENSITY`` / ``QWAN_STUDIO_DENSITY``."""
    source = os.environ if env is None else env
    raw = source.get("QWAN_STUDIO_DENSITY") or source.get("QWAN_DENSITY") or ""
    if not raw:
        return Density.COMFORTABLE
    try:
        return Density.parse(raw)
    except ValueError:
        return Density.COMFORTABLE


def detect_tier(env: Optional[Mapping[str, str]] = None) -> Optional[ColorTier]:
    """Resolve an optional forced colour tier from ``QWAN_COLOR``."""
    source = os.environ if env is None else env
    raw = source.get("QWAN_STUDIO_TIER") or source.get("QWAN_COLOR") or ""
    if not raw:
        return None
    try:
        return ColorTier.parse(raw)
    except ValueError:
        return None


@dataclass(frozen=True, slots=True)
class Theme:
    """A resolved Studio theme: palette variant + density + optional tier."""

    name: ThemeName = ThemeName.DARK
    density: Density = Density.COMFORTABLE
    tier: Optional[ColorTier] = None
    _palette: Mapping[str, Color] = field(init=False, repr=False, compare=False)
    _spec: ThemeSpec = field(init=False, repr=False, compare=False)

    def __post_init__(self) -> None:
        resolved_name = ThemeName.parse(self.name)
        resolved_density = Density.parse(self.density)
        resolved_tier = ColorTier.parse(self.tier) if self.tier is not None else None
        object.__setattr__(self, "name", resolved_name)
        object.__setattr__(self, "density", resolved_density)
        object.__setattr__(self, "tier", resolved_tier)
        palette = theme_palette(resolved_name)
        object.__setattr__(self, "_palette", palette.colors)
        object.__setattr__(self, "_spec", theme_spec(resolved_name))

    # -- metadata ---------------------------------------------------------
    @property
    def spec(self) -> ThemeSpec:
        return self._spec

    @property
    def label(self) -> str:
        return self._spec.label

    @property
    def is_dark(self) -> bool:
        return self._spec.is_dark

    @property
    def is_high_contrast(self) -> bool:
        return self._spec.high_contrast

    @property
    def is_monochrome(self) -> bool:
        return self._spec.monochrome or self.tier is ColorTier.MONOCHROME

    @property
    def effective_tier(self) -> ColorTier:
        return self.tier if self.tier is not None else self._spec.default_tier

    @property
    def metrics(self) -> DensityMetrics:
        return DENSITY_METRICS[self.density]

    @property
    def layout(self) -> LayoutMetrics:
        return LAYOUT

    @property
    def palette(self) -> Mapping[str, Color]:
        return self._palette

    # -- variants ---------------------------------------------------------
    def with_theme(self, name: Union[ThemeName, str]) -> "Theme":
        return Theme(ThemeName.parse(name), self.density, self.tier)

    def with_density(self, density: Union[Density, str]) -> "Theme":
        return Theme(self.name, Density.parse(density), self.tier)

    def with_tier(self, tier: Optional[Union[ColorTier, str]]) -> "Theme":
        return Theme(self.name, self.density, ColorTier.parse(tier) if tier is not None else None)

    # -- colours ----------------------------------------------------------
    def raw_color(self, token: Union[SemanticToken, str]) -> Color:
        """Uncomposited palette value (may carry alpha)."""
        return theme_palette(self.name).get(token)

    def color(
        self,
        token: Union[SemanticToken, str],
        *,
        tier: Optional[Union[ColorTier, str]] = None,
        on: Optional[Union[Color, str]] = None,
    ) -> Color:
        """Resolved colour for a semantic token at this theme's tier."""
        effective = ColorTier.parse(tier) if tier is not None else self.effective_tier
        return color_for(token, self.name, effective, on=on)

    def hex(
        self,
        token: Union[SemanticToken, str],
        *,
        tier: Optional[Union[ColorTier, str]] = None,
        on: Optional[Union[Color, str]] = None,
    ) -> str:
        color = self.color(token, tier=tier, on=on)
        return color.css

    def state(self, state: str) -> StateColor:
        return state_color(state, self.name)

    def states(self) -> dict[str, StateColor]:
        return state_colors(self.name)

    def interaction_state(self, name: str = "default"):
        """Resolved interaction state token (``default``/``focus``/``error`` …)."""
        from .states import interaction_state

        return interaction_state(name)

    def interaction_colors(self, name: str = "default") -> dict[str, Color]:
        from .states import interaction_state_colors

        return interaction_state_colors(name, self.name)

    def status_bar(self) -> dict[str, Color]:
        return status_bar_colors(self.name)

    def retrieval(self, category: str) -> Color:
        key = str(category or "").strip().lower()
        if key not in RETRIEVAL_CATEGORIES:
            raise KeyError(f"Unknown retrieval category {category!r}; expected one of {', '.join(RETRIEVAL_CATEGORIES)}")
        info = RETRIEVAL_CATEGORIES[key]
        return resolve_color(info.color_token, self.name)

    def retrieval_soft(self, category: str) -> Color:
        key = str(category or "").strip().lower()
        if key not in RETRIEVAL_CATEGORIES:
            raise KeyError(f"Unknown retrieval category {category!r}; expected one of {', '.join(RETRIEVAL_CATEGORIES)}")
        return resolve_color(RETRIEVAL_CATEGORIES[key].soft_token, self.name)

    def retrieval_all(self) -> dict[str, Color]:
        return retrieval_colors(self.name)

    def gradient(self, name: str = "signal") -> Gradient:
        return gradient_for(name, self.name)

    def gradients(self) -> dict[str, Gradient]:
        return all_theme_gradients(self.name)

    def sample_gradient(self, name: str = "signal", t: float = 0.5) -> Color:
        return sample_gradient(name, t, self.name)

    # -- scales -----------------------------------------------------------
    def space_px(self, token: Union[int, str]) -> int:
        return spacing_px(token)

    def space_css(self, token: Union[int, str]) -> str:
        return spacing_css(token)

    def space_cells(self, token: Union[int, str]) -> int:
        return spacing_cells(token, self.density)

    def radius(self, name: str = "md") -> int:
        return radius(name)

    def radius_css(self, name: str = "md") -> str:
        return radius_css(name)

    def shadow(self, name: str = "sm") -> Any:
        return shadow(name)

    def shadow_css(self, name: str = "sm") -> str:
        return shadow_css(name, self.name)

    def duration_ms(self, name: Union[str, int] = "base", *, reduced_motion: bool = False) -> int:
        return duration_ms(name, reduced_motion=reduced_motion)

    def easing(self, name: Union[EasingName, str] = EasingName.STANDARD) -> Any:
        return easing(name)

    def ease(self, name: Union[EasingName, str], t: float) -> float:
        return ease(name, t)

    def motion(self, name: str, *, terminal: bool = True) -> ComponentMotion:
        from .motion import component_motion

        return component_motion(name, terminal=terminal)

    def type(self, role: Union[TextRole, str] = TextRole.BODY) -> TypographyToken:
        return type_token(role)

    # -- exports (lazy to avoid import cycles) ---------------------------
    def css_variables(self, *, tier: Optional[Union[ColorTier, str]] = None, reduced_motion: bool = False) -> dict[str, str]:
        from .export import css_variables

        return css_variables(self.name, tier if tier is not None else self.tier, self.density, reduced_motion=reduced_motion)

    def textual_variables(self, *, tier: Optional[Union[ColorTier, str]] = None) -> dict[str, str]:
        from .export import textual_variables

        return textual_variables(self.name, tier if tier is not None else self.tier, self.density)

    def rich_style(self, token: Union[SemanticToken, str], *, on: Optional[Union[Color, str]] = None, attrs: tuple[str, ...] = ()) -> str:
        from .export import terminal_style

        return terminal_style(token, self.name, self.effective_tier, on=on, attrs=attrs).rich_style()

    def as_dict(self) -> dict[str, Any]:
        return {
            "name": self.name.value,
            "label": self.label,
            "density": self.density.value,
            "tier": self.effective_tier.value,
            "is_dark": self.is_dark,
            "high_contrast": self.is_high_contrast,
            "monochrome": self.is_monochrome,
        }


def get_theme(
    name: Union[ThemeName, str, None] = None,
    density: Union[Density, str] = Density.COMFORTABLE,
    tier: Optional[Union[ColorTier, str]] = None,
) -> Theme:
    """Construct a :class:`Theme` (defaults to dark / comfortable / auto tier)."""
    return Theme(
        ThemeName.parse(name or ThemeName.DARK),
        Density.parse(density),
        ColorTier.parse(tier) if tier is not None else None,
    )


def theme_from_env(env: Optional[Mapping[str, str]] = None) -> Theme:
    """Build a theme from ``QWAN_THEME``, ``QWAN_DENSITY`` and ``QWAN_COLOR``."""
    return Theme(detect_theme(env), detect_density(env), detect_tier(env))


def list_themes() -> tuple[ThemeName, ...]:
    return THEME_NAMES


@dataclass
class ThemeManager:
    """Mutable theme selector for shells/components (observer-friendly)."""

    theme: Theme = field(default_factory=Theme)
    _listeners: list[Any] = field(default_factory=list, repr=False, compare=False)

    def __post_init__(self) -> None:
        if not isinstance(self.theme, Theme):
            self.theme = get_theme(self.theme)

    @classmethod
    def from_env(cls, env: Optional[Mapping[str, str]] = None) -> "ThemeManager":
        return cls(theme_from_env(env))

    @property
    def name(self) -> ThemeName:
        return self.theme.name

    @property
    def density(self) -> Density:
        return self.theme.density

    @property
    def tier(self) -> ColorTier:
        return self.theme.effective_tier

    def subscribe(self, callback: Any) -> None:
        if callback not in self._listeners:
            self._listeners.append(callback)

    def _notify(self, previous: Theme) -> None:
        for callback in list(self._listeners):
            try:
                callback(self.theme, previous)
            except TypeError:
                callback(self.theme)

    def set_theme(self, name: Union[ThemeName, str]) -> Theme:
        previous = self.theme
        self.theme = previous.with_theme(name)
        self._notify(previous)
        return self.theme

    def set_density(self, density: Union[Density, str]) -> Theme:
        previous = self.theme
        self.theme = previous.with_density(density)
        self._notify(previous)
        return self.theme

    def set_tier(self, tier: Optional[Union[ColorTier, str]]) -> Theme:
        previous = self.theme
        self.theme = previous.with_tier(tier)
        self._notify(previous)
        return self.theme

    def toggle_density(self) -> Density:
        target = Density.COMPACT if self.theme.density is Density.COMFORTABLE else Density.COMFORTABLE
        self.set_density(target)
        return target

    def cycle_theme(self, step: int = 1) -> ThemeName:
        names = list(THEME_NAMES)
        index = names.index(self.theme.name)
        target = names[(index + step) % len(names)]
        self.set_theme(target)
        return target

    def color(self, token: Union[SemanticToken, str], *, on: Optional[Union[Color, str]] = None) -> Color:
        return self.theme.color(token, on=on)

    def resolve(self, token: str) -> Any:
        return token_value(token, theme=self.theme)

    def css_variables(self, *, reduced_motion: bool = False) -> dict[str, str]:
        return self.theme.css_variables(reduced_motion=reduced_motion)

    def textual_variables(self) -> dict[str, str]:
        return self.theme.textual_variables()

    def snapshot(self) -> dict[str, Any]:
        return self.theme.as_dict()


# ---------------------------------------------------------------------------
# Dotted token access + catalog
# ---------------------------------------------------------------------------


def token_value(
    name: str,
    *,
    theme: Union[Theme, ThemeName, str, None] = None,
    tier: Optional[Union[ColorTier, str]] = None,
    density: Union[Density, str] = Density.COMFORTABLE,
) -> Any:
    """Resolve a dotted token name such as ``color.accent`` or ``space.md``.

    Bare semantic colour names are accepted as shorthand for ``color.<name>``.
    ``theme`` may be a :class:`Theme` or a theme name; when omitted the dark
    comfortable theme is used.
    """
    if isinstance(theme, Theme):
        active = theme
    else:
        active = get_theme(theme, density, tier)
    if tier is not None:
        active = active.with_tier(tier)
    text = str(name or "").strip()
    if not text:
        raise KeyError("Empty token name")
    prefix = ""
    rest = text
    if "." in text:
        prefix, rest = text.split(".", 1)
        prefix = prefix.strip().lower()
    if prefix in ("", "color", "colour", "semantic"):
        key = normalize_token(rest)
        if key in active.palette:
            return active.color(key)
        if key in ALIASES:
            return active.color(ALIASES[key])
    if prefix in ("space", "spacing"):
        return spacing_px(rest)
    if prefix in ("radius", "radii"):
        return radius(rest)
    if prefix == "shadow" or prefix == "elevation":
        return shadow(rest).css(active.name)
    if prefix in ("duration", "timing"):
        return duration_ms(rest)
    if prefix in ("easing", "ease"):
        return easing(rest).css
    if prefix in ("text", "type", "typography"):
        return type_token(rest)
    if prefix == "gradient":
        return gradient_for(rest, active.name)
    if prefix == "density":
        parts = rest.split(".")
        if len(parts) == 2:
            mode = Density.parse(parts[0])
            attr = parts[1]
            metrics = DENSITY_METRICS[mode]
            if hasattr(metrics, attr):
                return getattr(metrics, attr)
        return density_metrics(rest)
    if prefix == "retrieval":
        return active.retrieval(rest)
    if prefix == "state":
        return active.state(rest)
    raise KeyError(f"Unknown token {name!r}")


def token_catalog(theme: Union[Theme, ThemeName, str, None] = None) -> tuple[TokenDescriptor, ...]:
    """Flat documentation catalog of semantic colours and scales."""
    active = theme if isinstance(theme, Theme) else get_theme(theme)
    entries: list[TokenDescriptor] = []
    for group, names in SEMANTIC_GROUPS.items():
        for token_name in names:
            raw = active.raw_color(token_name)
            entries.append(
                TokenDescriptor(
                    name=f"color.{token_name}",
                    category=f"color.{group}",
                    value=raw.css,
                    description=ALIASES.get(token_name, ""),
                    themes=tuple(t.value for t in THEME_NAMES),
                )
            )
    for key, px in SPACING_PX.items():
        entries.append(TokenDescriptor(f"space.{key}", "space", px, f"{px}px step"))
    for key, px in RADII_PX.items():
        entries.append(TokenDescriptor(f"radius.{key}", "radius", px, f"{px}px radius"))
    for key, token in SHADOWS.items():
        entries.append(TokenDescriptor(f"shadow.{key}", "shadow", token.css(active.name), token.description))
    for key, ms in DURATION_MS.items():
        entries.append(TokenDescriptor(f"duration.{key}", "duration", ms, f"{ms}ms"))
    for key, token in EASINGS.items():
        entries.append(TokenDescriptor(f"easing.{key.value}", "easing", token.css, token.description))
    for role, token in TYPE_SCALE.items():
        entries.append(TokenDescriptor(f"text.{role.value}", "typography", token.size_css, token.description))
    for name, role in TERMINAL_ROLES.items():
        entries.append(TokenDescriptor(f"glyph.text.{name}", "typography", role.css(), role.description))
    for key, category in RETRIEVAL_CATEGORIES.items():
        entries.append(
            TokenDescriptor(
                f"retrieval.{key}", "color.retrieval",
                active.retrieval(key).css, category.description,
            )
        )
    return tuple(entries)


def token_catalog_map(theme: Union[Theme, ThemeName, str, None] = None) -> dict[str, TokenDescriptor]:
    return {entry.name: entry for entry in token_catalog(theme)}

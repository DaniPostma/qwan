"""Theme value object shared by the loader, manager and generators."""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Iterable, Mapping

from .color import Color, ColorMode, quantize_color
from .tokens import (
    CANONICAL_TOKENS,
    canonical_token_name,
    map_semantic_tokens,
)


@dataclass
class Theme:
    """A complete semantic theme.

    ``tokens`` maps canonical dotted token names to :class:`Color` values.
    The constructor accepts raw CSS-ish colour strings or aliases and
    normalises them, so themes can also be assembled directly in Python.
    """

    name: str
    mode: str = "dark"
    tokens: dict[str, Color] = field(default_factory=dict)
    label: str = ""
    description: str = ""
    aliases: tuple[str, ...] = ()
    source: str | None = None
    extends: str | None = None
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.name = str(self.name).strip()
        if not self.name:
            raise ValueError("theme name must not be empty")
        mode = str(self.mode).strip().lower()
        if mode in ("dark", "dim", "night"):
            mode = "dark"
        elif mode in ("light", "bright", "day"):
            mode = "light"
        if mode not in ("dark", "light"):
            raise ValueError(f"theme mode must be 'dark' or 'light', got {self.mode!r}")
        self.mode = mode
        if not self.label:
            self.label = self.name.replace("-", " ").replace("_", " ").title()
        if isinstance(self.aliases, str):
            self.aliases = (self.aliases,)
        else:
            self.aliases = tuple(str(alias) for alias in (self.aliases or ()) if str(alias))
        if not isinstance(self.tokens, dict):
            # Allow constructing from nested / A02-style token sources.
            self.tokens = map_semantic_tokens(self.tokens)
        else:
            normalised: dict[str, Color] = {}
            for raw_name, raw_value in self.tokens.items():
                canonical = canonical_token_name(raw_name)
                normalised[canonical] = Color.parse(raw_value)
            self.tokens = normalised
        # Keep canonical tokens in documented order, extras sorted after.
        ordered: dict[str, Color] = {}
        for token in CANONICAL_TOKENS:
            if token in self.tokens:
                ordered[token] = self.tokens[token]
        for token in sorted(key for key in self.tokens if key not in ordered):
            ordered[token] = self.tokens[token]
        self.tokens = ordered
        if not isinstance(self.extra, dict):
            self.extra = dict(self.extra)

    # ------------------------------------------------------------------
    # Mapping-like access
    # ------------------------------------------------------------------
    def __contains__(self, token: object) -> bool:
        try:
            key = canonical_token_name(token)
        except (ValueError, TypeError):
            return False
        return key in self.tokens

    def __getitem__(self, token: str) -> Color:
        key = canonical_token_name(token)
        return self.tokens[key]

    def __iter__(self):
        return iter(self.tokens)

    def __len__(self) -> int:
        return len(self.tokens)

    def __repr__(self) -> str:
        return (
            f"Theme(name={self.name!r}, mode={self.mode!r}, "
            f"tokens={len(self.tokens)}, label={self.label!r})"
        )

    def color(self, token: str, default: Color | str | None = None) -> Color:
        """Return a token colour, raising ``KeyError`` when absent."""
        key = canonical_token_name(token)
        if key in self.tokens:
            return self.tokens[key]
        if default is not None:
            return Color.parse(default)
        raise KeyError(f"theme {self.name!r} has no token {token!r}")

    def get(self, token: str, default: Color | str | None = None) -> Color | None:
        try:
            return self.color(token, default)
        except KeyError:
            return None

    def color_hex(self, token: str, include_alpha: bool = False) -> str:
        return self.color(token).to_hex(include_alpha=include_alpha)

    def has_token(self, token: str) -> bool:
        return token in self

    def tokens_of_group(self, group: str, token_groups: Mapping[str, tuple[str, ...]] | None = None) -> dict[str, Color]:
        if token_groups is None:
            from .tokens import TOKEN_GROUPS

            token_groups = TOKEN_GROUPS
        names = token_groups.get(group, ())
        return {name: self.tokens[name] for name in names if name in self.tokens}

    @property
    def is_dark(self) -> bool:
        return self.mode == "dark"

    @property
    def is_light(self) -> bool:
        return self.mode == "light"

    # ------------------------------------------------------------------
    # Derived themes / colour operations
    # ------------------------------------------------------------------
    def copy(self) -> "Theme":
        return Theme(
            name=self.name,
            mode=self.mode,
            tokens=dict(self.tokens),
            label=self.label,
            description=self.description,
            aliases=tuple(self.aliases),
            source=self.source,
            extends=self.extends,
            extra=dict(self.extra),
        )

    def with_tokens(
        self,
        overrides: Mapping[str, Any] | Any,
        *,
        name: str | None = None,
        mode: str | None = None,
    ) -> "Theme":
        """Return a new theme with canonical-mapped overrides applied."""
        mapped = (
            overrides
            if isinstance(overrides, dict)
            and overrides
            and all(isinstance(v, Color) for v in overrides.values())
            else map_semantic_tokens(overrides)
        )
        merged = dict(self.tokens)
        for key, value in mapped.items():
            merged[canonical_token_name(key)] = Color.parse(value)
        return Theme(
            name=name or self.name,
            mode=mode or self.mode,
            tokens=merged,
            label=self.label,
            description=self.description,
            aliases=tuple(self.aliases),
            source=self.source,
            extends=self.extends,
            extra=dict(self.extra),
        )

    def flattened_tokens(self, background_token: str = "bg.canvas") -> dict[str, Color]:
        """Composite every translucent token over the base background."""
        background = self.tokens.get(
            canonical_token_name(background_token),
            self.tokens.get("bg.canvas", Color(0, 0, 0, 1.0)),
        )
        result: dict[str, Color] = {}
        for name, color in self.tokens.items():
            if color.a < 1.0:
                result[name] = color.flatten(background)
            else:
                result[name] = Color(color.r, color.g, color.b, 1.0)
        return result

    def quantized_tokens(
        self,
        mode: ColorMode | str = ColorMode.TRUE_COLOR,
        *,
        flatten: bool = True,
        background_token: str = "bg.canvas",
    ) -> dict[str, Color]:
        """Return token colours quantised for ``mode``.

        Translucent colours are flattened over ``background_token`` before
        quantisation (and in truecolor mode when ``flatten`` is true).
        """
        resolved_mode = ColorMode.parse(mode)
        background = self.tokens.get(
            canonical_token_name(background_token),
            self.tokens.get("bg.canvas", Color(0, 0, 0, 1.0)),
        )
        should_flatten = flatten or resolved_mode is not ColorMode.TRUE_COLOR
        result: dict[str, Color] = {}
        for name, color in self.tokens.items():
            if should_flatten and color.a < 1.0:
                result[name] = quantize_color(color, resolved_mode, background)
            else:
                result[name] = quantize_color(color, resolved_mode)
        return result

    def quantized_color(
        self,
        token: str,
        mode: ColorMode | str = ColorMode.TRUE_COLOR,
        *,
        flatten: bool = True,
        background_token: str = "bg.canvas",
    ) -> Color:
        resolved_mode = ColorMode.parse(mode)
        color = self.color(token)
        background = self.color(background_token, default="#000000")
        if (flatten or resolved_mode is not ColorMode.TRUE_COLOR) and color.a < 1.0:
            return quantize_color(color, resolved_mode, background)
        return quantize_color(color, resolved_mode)

    def contrast(
        self,
        foreground_token: str,
        background_token: str = "bg.canvas",
        *,
        flatten: bool = True,
    ) -> float:
        """WCAG contrast ratio between two tokens (flattening alpha)."""
        canvas = self.color("bg.canvas", default="#000000")
        fg = self.color(foreground_token)
        bg = self.color(background_token)
        if flatten:
            if fg.a < 1.0:
                fg = fg.flatten(bg)
            if bg.a < 1.0:
                bg = bg.flatten(canvas)
        return fg.contrast_ratio(bg)

    def luminance(self, token: str, *, flatten: bool = True) -> float:
        color = self.color(token)
        if flatten and color.a < 1.0:
            color = color.flatten(self.color("bg.canvas", default="#000000"))
        return color.relative_luminance()

    # ------------------------------------------------------------------
    # Validation / generation helpers (lazy imports avoid cycles)
    # ------------------------------------------------------------------
    def validate(self, **kwargs: Any):
        from .validation import validate_theme

        return validate_theme(self, **kwargs)

    def css_variables(self, mode: ColorMode | str = ColorMode.TRUE_COLOR, **kwargs: Any) -> dict[str, str]:
        from .css import css_variables

        return css_variables(self, mode=mode, **kwargs)

    def render_css(self, mode: ColorMode | str = ColorMode.TRUE_COLOR, **kwargs: Any) -> str:
        from .css import render_css_variables

        return render_css_variables(self, mode=mode, **kwargs)

    def textual_css(self, mode: ColorMode | str = ColorMode.TRUE_COLOR, **kwargs: Any) -> str:
        from .css import render_textual_css

        return render_textual_css(self, mode=mode, **kwargs)

    def rich_styles(self, mode: ColorMode | str = ColorMode.TRUE_COLOR, **kwargs: Any) -> dict[str, str]:
        from .css import rich_styles

        return rich_styles(self, mode=mode, **kwargs)

    def to_dict(self, include_metadata: bool = True) -> dict[str, Any]:
        """Serialise to the theme file schema (raw token strings)."""
        tokens = {
            name: (color.to_css(alpha=True) if color.a < 1.0 else color.to_hex())
            for name, color in self.tokens.items()
        }
        if not include_metadata:
            return tokens
        payload: dict[str, Any] = {
            "name": self.name,
            "label": self.label,
            "mode": self.mode,
            "description": self.description,
        }
        if self.aliases:
            payload["aliases"] = list(self.aliases)
        if self.extends:
            payload["extends"] = self.extends
        payload["tokens"] = tokens
        for key, value in self.extra.items():
            if key not in payload:
                payload[key] = value
        return payload


def theme_from_mapping(
    name: str,
    tokens: Mapping[str, Any] | Any,
    *,
    mode: str = "dark",
    label: str = "",
    description: str = "",
    aliases: Iterable[str] = (),
    source: str | None = None,
    extends: str | None = None,
    extra: Mapping[str, Any] | None = None,
) -> Theme:
    """Build a :class:`Theme` from an A02-style semantic token mapping."""
    mapped = map_semantic_tokens(tokens)
    return Theme(
        name=name,
        mode=mode,
        tokens=mapped,
        label=label,
        description=description,
        aliases=tuple(aliases),
        source=source,
        extends=extends,
        extra=dict(extra or {}),
    )


__all__ = ["Theme", "theme_from_mapping"]

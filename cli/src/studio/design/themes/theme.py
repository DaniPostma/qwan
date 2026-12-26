"""Theme value objects for the Studio theme system.

A :class:`Theme` is a complete semantic palette plus optional curated terminal
fallbacks, glyph sets, motion durations and gradients.  Themes are immutable
by convention: helpers such as :meth:`Theme.with_tokens` return modified
copies so a live theme switch can swap whole objects atomically.
"""

from __future__ import annotations

from collections.abc import Mapping, Sequence
from dataclasses import dataclass, field
from typing import Any

from .color import (
    ANSI16_NAMES,
    Color,
    nearest_ansi16,
    nearest_ansi256,
)
from .tokens import (
    CANONICAL_TOKENS,
    DEFAULT_ASCII_GLYPHS,
    DEFAULT_DURATIONS_MS,
    DEFAULT_UNICODE_GLYPHS,
    NON_ANIMATED_DURATIONS,
    TOKEN_GROUPS,
    canonical_token_name,
    map_token_mapping,
    normalize_token_name,
)

__all__ = [
    "GlyphSet",
    "Gradient",
    "Theme",
    "ThemeError",
    "theme_from_mapping",
]


class ThemeError(ValueError):
    """Base error for malformed theme values."""


@dataclass
class GlyphSet:
    """Unicode and ASCII glyph maps keyed by semantic glyph role."""

    unicode: dict[str, str] = field(default_factory=dict)
    ascii: dict[str, str] = field(default_factory=dict)

    def __post_init__(self) -> None:
        merged_unicode = dict(DEFAULT_UNICODE_GLYPHS)
        merged_ascii = dict(DEFAULT_ASCII_GLYPHS)
        if self.unicode:
            merged_unicode.update({str(k): str(v) for k, v in dict(self.unicode).items()})
        if self.ascii:
            merged_ascii.update({str(k): str(v) for k, v in dict(self.ascii).items()})
        self.unicode = merged_unicode
        self.ascii = merged_ascii

    def get(self, key: str, *, ascii_only: bool = False, default: str | None = None) -> str:
        table = self.ascii if ascii_only else self.unicode
        if key in table:
            return table[key]
        if default is not None:
            return default
        return key

    def merged(
        self,
        *,
        unicode: Mapping[str, str] | None = None,
        ascii: Mapping[str, str] | None = None,
    ) -> "GlyphSet":
        return GlyphSet(
            unicode={**self.unicode, **dict(unicode or {})},
            ascii={**self.ascii, **dict(ascii or {})},
        )

    def to_dict(self) -> dict[str, dict[str, str]]:
        return {"unicode": dict(self.unicode), "ascii": dict(self.ascii)}

    @classmethod
    def from_mapping(cls, data: Any) -> "GlyphSet":
        if data is None:
            return cls()
        if isinstance(data, GlyphSet):
            return GlyphSet(unicode=dict(data.unicode), ascii=dict(data.ascii))
        if not isinstance(data, Mapping):
            raise ThemeError("glyphs must be a mapping")
        unicode_overrides: dict[str, str] = {}
        ascii_overrides: dict[str, str] = {}
        for raw_key, raw_value in data.items():
            key = str(raw_key)
            if key in ("unicode", "ascii") and isinstance(raw_value, Mapping):
                target = unicode_overrides if key == "unicode" else ascii_overrides
                target.update({str(k): str(v) for k, v in raw_value.items()})
            elif isinstance(raw_value, Mapping):
                # Per-glyph {"unicode": ..., "ascii": ...} entry.
                if "unicode" in raw_value:
                    unicode_overrides[key] = str(raw_value["unicode"])
                if "ascii" in raw_value:
                    ascii_overrides[key] = str(raw_value["ascii"])
            else:
                unicode_overrides[key] = str(raw_value)
                ascii_overrides.setdefault(key, str(raw_value))
        return cls(unicode=unicode_overrides, ascii=ascii_overrides)


@dataclass(frozen=True)
class Gradient:
    """A named multi-stop linear gradient."""

    name: str
    stops: tuple[Color, ...]
    direction: str = "horizontal"

    def __post_init__(self) -> None:
        if not self.name:
            raise ThemeError("gradient name must not be empty")
        stops = tuple(Color.parse(stop) for stop in self.stops)
        object.__setattr__(self, "stops", stops)
        direction = str(self.direction or "horizontal").strip().lower()
        if direction in ("h", "left-to-right", "left_right", "row"):
            direction = "horizontal"
        elif direction in ("v", "top-to-bottom", "top_bottom", "column"):
            direction = "vertical"
        if direction not in ("horizontal", "vertical"):
            raise ThemeError(f"unsupported gradient direction: {self.direction!r}")
        object.__setattr__(self, "direction", direction)

    def sample(self, position: float) -> Color:
        """Interpolate the gradient at ``position`` in ``[0, 1]``."""
        if not self.stops:
            raise ThemeError(f"gradient {self.name!r} has no stops")
        if len(self.stops) == 1:
            return self.stops[0]
        t = max(0.0, min(1.0, float(position)))
        scaled = t * (len(self.stops) - 1)
        index = min(len(self.stops) - 2, int(scaled))
        local = scaled - index
        start = self.stops[index]
        end = self.stops[index + 1]
        return Color(
            int(round(start.r + (end.r - start.r) * local)),
            int(round(start.g + (end.g - start.g) * local)),
            int(round(start.b + (end.b - start.b) * local)),
            start.a + (end.a - start.a) * local,
        )

    def sample_hex(self, position: float) -> str:
        return self.sample(position).to_hex()

    def sample_steps(self, count: int) -> tuple[Color, ...]:
        if count <= 1:
            return (self.sample(0.0),)
        return tuple(self.sample(i / (count - 1)) for i in range(count))

    def to_dict(self) -> dict[str, Any]:
        return {
            "stops": [stop.to_css(alpha=True) for stop in self.stops],
            "direction": self.direction,
        }


def _fallback_index(value: Any, kind: str, background: Color | None = None) -> int:
    if isinstance(value, bool):
        raise ThemeError(f"invalid {kind} fallback: {value!r}")
    if isinstance(value, int):
        index = value
    elif isinstance(value, str):
        text = value.strip()
        if text.lower() in ("default", "none", "transparent", "-1"):
            index = -1
        elif text.lstrip("+-").isdigit():
            index = int(text)
        elif kind == "ansi16" and text.lower() in {
            name.lower() for name in ANSI16_NAMES
        }:
            index = [name.lower() for name in ANSI16_NAMES].index(text.lower())
        elif kind == "ansi16" and text.lower() == "grey":
            index = 8
        elif kind == "ansi16" and text.lower() == "gray":
            index = 8
        else:
            parsed = Color.parse(text)
            index = (
                nearest_ansi16(parsed, background=background)
                if kind == "ansi16"
                else nearest_ansi256(parsed, background=background)
            )
    else:
        raise ThemeError(f"invalid {kind} fallback: {value!r}")
    if kind == "ansi16":
        if index < -1 or index > 15:
            raise ThemeError(f"ANSI-16 fallback out of range: {index}")
    else:
        if index < -1 or index > 255:
            raise ThemeError(f"ANSI-256 fallback out of range: {index}")
    return index


@dataclass
class Theme:
    """A complete semantic theme with metadata and rendering aids."""

    name: str
    mode: str = "dark"
    tokens: dict[str, Color] = field(default_factory=dict)
    label: str = ""
    description: str = ""
    aliases: tuple[str, ...] = ()
    base: str | None = None
    source: str | None = None
    x256: dict[str, int] = field(default_factory=dict)
    ansi16: dict[str, int] = field(default_factory=dict)
    glyphs: GlyphSet = field(default_factory=GlyphSet)
    durations_ms: dict[str, int] = field(default_factory=dict)
    gradients: dict[str, Gradient] = field(default_factory=dict)
    monochrome: bool = False
    extra: dict[str, Any] = field(default_factory=dict)

    def __post_init__(self) -> None:
        self.name = str(self.name).strip()
        if not self.name:
            raise ThemeError("theme name must not be empty")
        raw_mode = str(self.mode or "dark").strip().lower()
        if raw_mode in ("dark", "dim", "night", "black"):
            self.mode = "dark"
        elif raw_mode in ("light", "bright", "day", "paper"):
            self.mode = "light"
        elif raw_mode in ("mono", "monochrome", "no-color", "none"):
            self.mode = "dark"
            self.monochrome = True
        else:
            raise ThemeError(f"theme mode must be 'dark', 'light' or 'mono', got {self.mode!r}")
        if not self.label:
            self.label = self.name.replace("-", " ").replace("_", " ").title()
        if isinstance(self.aliases, str):
            self.aliases = (self.aliases,)
        else:
            self.aliases = tuple(
                str(alias).strip() for alias in (self.aliases or ()) if str(alias).strip()
            )
        if isinstance(self.extra, Mapping):
            self.extra = dict(self.extra)
        elif self.extra is None:
            self.extra = {}
        else:
            raise ThemeError("theme extra metadata must be a mapping")

        # Normalise tokens, accepting palette-entry dicts with fallbacks.
        raw_tokens = self.tokens
        if not isinstance(raw_tokens, Mapping):
            raw_tokens = map_token_mapping(raw_tokens)
        normalised_tokens: dict[str, Color] = {}
        extracted_x256: dict[str, int] = {}
        extracted_ansi16: dict[str, int] = {}
        for raw_name, raw_value in raw_tokens.items():
            key = canonical_token_name(raw_name)
            if isinstance(raw_value, Mapping):
                color_value = raw_value.get("hex", raw_value.get("color", raw_value.get("value")))
                if color_value is None:
                    raise ThemeError(f"token {key!r} is missing a colour value")
                if "x256" in raw_value:
                    extracted_x256[key] = _fallback_index(raw_value["x256"], "x256")
                if "ansi16" in raw_value:
                    extracted_ansi16[key] = _fallback_index(raw_value["ansi16"], "ansi16")
            else:
                color_value = raw_value
            try:
                normalised_tokens[key] = Color.parse(color_value)
            except (TypeError, ValueError) as exc:
                raise ThemeError(
                    f"token {key!r} has invalid colour {color_value!r}: {exc}"
                ) from exc
        ordered: dict[str, Color] = {}
        for token in CANONICAL_TOKENS:
            if token in normalised_tokens:
                ordered[token] = normalised_tokens[token]
        for token in sorted(key for key in normalised_tokens if key not in ordered):
            ordered[token] = normalised_tokens[token]
        self.tokens = ordered

        canvas = self.tokens.get("bg.canvas")
        merged_x256: dict[str, int] = dict(extracted_x256)
        if isinstance(self.x256, Mapping):
            for raw_name, raw_value in self.x256.items():
                merged_x256[canonical_token_name(raw_name)] = _fallback_index(
                    raw_value, "x256", background=canvas
                )
        merged_ansi16: dict[str, int] = dict(extracted_ansi16)
        if isinstance(self.ansi16, Mapping):
            for raw_name, raw_value in self.ansi16.items():
                merged_ansi16[canonical_token_name(raw_name)] = _fallback_index(
                    raw_value, "ansi16", background=canvas
                )
        self.x256 = merged_x256
        self.ansi16 = merged_ansi16

        if isinstance(self.glyphs, GlyphSet):
            pass
        elif isinstance(self.glyphs, Mapping):
            self.glyphs = GlyphSet.from_mapping(self.glyphs)
        elif self.glyphs is None:
            self.glyphs = GlyphSet()
        else:
            raise ThemeError("glyphs must be a GlyphSet or mapping")

        durations = dict(DEFAULT_DURATIONS_MS)
        if isinstance(self.durations_ms, Mapping):
            for raw_key, raw_value in self.durations_ms.items():
                if isinstance(raw_value, bool) or not isinstance(raw_value, (int, float)):
                    raise ThemeError(f"duration {raw_key!r} must be numeric")
                if raw_value < 0:
                    raise ThemeError(f"duration {raw_key!r} must be non-negative")
                durations[str(raw_key)] = int(raw_value)
        elif self.durations_ms is not None:
            raise ThemeError("durations_ms must be a mapping")
        self.durations_ms = durations

        gradients: dict[str, Gradient] = {}
        if isinstance(self.gradients, Mapping):
            for raw_name, raw_gradient in self.gradients.items():
                name = str(raw_name)
                if isinstance(raw_gradient, Gradient):
                    gradients[name] = raw_gradient
                elif isinstance(raw_gradient, Mapping):
                    stops = raw_gradient.get("stops", raw_gradient.get("colors"))
                    if stops is None:
                        raise ThemeError(f"gradient {name!r} is missing stops")
                    gradients[name] = Gradient(
                        name=name,
                        stops=tuple(Color.parse(stop) for stop in stops),
                        direction=str(raw_gradient.get("direction", "horizontal")),
                    )
                elif isinstance(raw_gradient, Sequence) and not isinstance(
                    raw_gradient, (str, bytes, bytearray)
                ):
                    gradients[name] = Gradient(
                        name=name,
                        stops=tuple(Color.parse(stop) for stop in raw_gradient),
                    )
                else:
                    raise ThemeError(f"invalid gradient definition for {name!r}")
        elif self.gradients is not None:
            raise ThemeError("gradients must be a mapping")
        self.gradients = gradients

    # ------------------------------------------------------------------
    # Mapping-like access
    # ------------------------------------------------------------------
    def __contains__(self, token: object) -> bool:
        try:
            key = canonical_token_name(token)
        except (TypeError, ValueError):
            return False
        return key in self.tokens

    def __getitem__(self, token: str) -> Color:
        return self.tokens[canonical_token_name(token)]

    def __iter__(self):
        return iter(self.tokens)

    def __len__(self) -> int:
        return len(self.tokens)

    def __repr__(self) -> str:
        return (
            f"Theme(name={self.name!r}, mode={self.mode!r}, "
            f"tokens={len(self.tokens)}, monochrome={self.monochrome!r})"
        )

    def color(self, token: str, default: Color | str | None = None) -> Color:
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
        try:
            return canonical_token_name(token) in self.tokens
        except (TypeError, ValueError):
            return False

    def tokens_of_group(self, group: str) -> dict[str, Color]:
        names = TOKEN_GROUPS.get(group, ())
        return {name: self.tokens[name] for name in names if name in self.tokens}

    @property
    def is_dark(self) -> bool:
        return self.mode == "dark"

    @property
    def is_light(self) -> bool:
        return self.mode == "light"

    @property
    def extends(self) -> str | None:
        return self.base

    def unknown_tokens(self) -> tuple[str, ...]:
        from .tokens import CANONICAL_TOKEN_SET

        return tuple(token for token in self.tokens if token not in CANONICAL_TOKEN_SET)

    # ------------------------------------------------------------------
    # Derived themes
    # ------------------------------------------------------------------
    def copy(self) -> "Theme":
        return Theme(
            name=self.name,
            mode=self.mode,
            tokens=dict(self.tokens),
            label=self.label,
            description=self.description,
            aliases=tuple(self.aliases),
            base=self.base,
            source=self.source,
            x256=dict(self.x256),
            ansi16=dict(self.ansi16),
            glyphs=self.glyphs.merged(),
            durations_ms=dict(self.durations_ms),
            gradients=dict(self.gradients),
            monochrome=self.monochrome,
            extra=dict(self.extra),
        )

    def with_tokens(
        self,
        overrides: Mapping[str, Any],
        *,
        name: str | None = None,
        mode: str | None = None,
    ) -> "Theme":
        mapped = map_token_mapping(overrides)
        merged = dict(self.tokens)
        for key, value in mapped.items():
            merged[key] = Color.parse(value)
        return Theme(
            name=name or self.name,
            mode=mode or self.mode,
            tokens=merged,
            label=self.label,
            description=self.description,
            aliases=tuple(self.aliases),
            base=self.base,
            source=self.source,
            x256=dict(self.x256),
            ansi16=dict(self.ansi16),
            glyphs=self.glyphs.merged(),
            durations_ms=dict(self.durations_ms),
            gradients=dict(self.gradients),
            monochrome=self.monochrome,
            extra=dict(self.extra),
        )

    # ------------------------------------------------------------------
    # Contrast / fallback helpers
    # ------------------------------------------------------------------
    def contrast(
        self,
        foreground_token: str,
        background_token: str = "bg.canvas",
        *,
        flatten: bool = True,
    ) -> float:
        canvas = self.tokens.get("bg.canvas", Color(0, 0, 0, 1.0))
        fg = self.color(foreground_token)
        bg = self.color(background_token)
        if flatten:
            if bg.a < 1.0:
                bg = bg.flatten(canvas)
            if fg.a < 1.0:
                fg = fg.flatten(bg)
        return fg.contrast_ratio(bg)

    def luminance(self, token: str, *, flatten: bool = True) -> float:
        color = self.color(token)
        if flatten and color.a < 1.0:
            color = color.flatten(self.tokens.get("bg.canvas", Color(0, 0, 0, 1.0)))
        return color.relative_luminance()

    def fallback_index(self, token: str, kind: str) -> int | None:
        key = canonical_token_name(token)
        normalized = str(kind).strip().lower().replace("-", "").replace("_", "")
        if normalized in ("256", "x256", "ansi256"):
            return self.x256.get(key)
        if normalized in ("16", "ansi16"):
            return self.ansi16.get(key)
        return None

    def resolve_tokens(self, tier: Any = "truecolor", *, flatten: bool = True) -> dict[str, Color]:
        from .quantization import quantize_tokens

        return quantize_tokens(
            self.tokens,
            tier,
            background=self.tokens.get("bg.canvas"),
            x256=self.x256,
            ansi16=self.ansi16,
            flatten=flatten,
            monochrome=self.monochrome,
        )

    def quantized(self, tier: Any = "truecolor", *, flatten: bool = True) -> "Theme":
        from .quantization import quantize_theme

        return quantize_theme(self, tier, flatten=flatten)

    # ------------------------------------------------------------------
    # Glyph / motion / gradient helpers
    # ------------------------------------------------------------------
    def glyph(self, key: str, *, ascii_only: bool = False, default: str | None = None) -> str:
        return self.glyphs.get(key, ascii_only=ascii_only, default=default)

    def duration(self, key: str, *, reduced_motion: bool = False) -> int:
        value = self.durations_ms.get(key, 0)
        if reduced_motion and key not in NON_ANIMATED_DURATIONS:
            return 0
        return max(0, int(value))

    def gradient(self, name: str) -> Gradient | None:
        return self.gradients.get(str(name))

    # ------------------------------------------------------------------
    # Validation / export / preview delegation (lazy imports)
    # ------------------------------------------------------------------
    def validate(self, **kwargs: Any):
        from .validation import validate_theme

        return validate_theme(self, **kwargs)

    def css_variables(self, tier: Any = "truecolor", **kwargs: Any) -> dict[str, str]:
        from .export import css_variables

        return css_variables(self, tier=tier, **kwargs)

    def render_css(self, tier: Any = "truecolor", **kwargs: Any) -> str:
        from .export import render_css

        return render_css(self, tier=tier, **kwargs)

    def textual_variables(self, tier: Any = "truecolor", **kwargs: Any) -> dict[str, str]:
        from .export import textual_variables

        return textual_variables(self, tier=tier, **kwargs)

    def render_textual_css(self, tier: Any = "truecolor", **kwargs: Any) -> str:
        from .export import render_textual_css

        return render_textual_css(self, tier=tier, **kwargs)

    def rich_styles(self, tier: Any = "truecolor", **kwargs: Any) -> dict[str, str]:
        from .export import rich_styles

        return rich_styles(self, tier=tier, **kwargs)

    def rich_theme(self, tier: Any = "truecolor", **kwargs: Any) -> Any:
        from .export import rich_theme

        return rich_theme(self, tier=tier, **kwargs)

    def preview_snapshot(self, tier: Any = "truecolor", **kwargs: Any) -> Any:
        from .preview import preview_snapshot

        return preview_snapshot(self, tier=tier, **kwargs)

    def render_preview(self, tier: Any = "truecolor", **kwargs: Any) -> str:
        from .preview import render_preview_text

        return render_preview_text(self, tier=tier, **kwargs)

    # ------------------------------------------------------------------
    # Serialisation
    # ------------------------------------------------------------------
    def to_dict(self, *, include_metadata: bool = True) -> dict[str, Any]:
        tokens: dict[str, Any] = {}
        for name, color in self.tokens.items():
            tokens[name] = color.to_css(alpha=color.a < 1.0)
        fallbacks: dict[str, dict[str, Any]] = {}
        if self.x256:
            fallbacks["x256"] = dict(self.x256)
        if self.ansi16:
            fallbacks["ansi16"] = dict(self.ansi16)
        if not include_metadata:
            payload: dict[str, Any] = {"tokens": tokens}
            if fallbacks:
                payload["fallbacks"] = fallbacks
            return payload
        payload = {
            "name": self.name,
            "label": self.label,
            "mode": self.mode,
            "description": self.description,
            "tokens": tokens,
        }
        if self.aliases:
            payload["aliases"] = list(self.aliases)
        if self.base:
            payload["base"] = self.base
        if self.monochrome:
            payload["monochrome"] = True
        if fallbacks:
            payload["fallbacks"] = fallbacks
        payload["glyphs"] = self.glyphs.to_dict()
        payload["durations_ms"] = dict(self.durations_ms)
        if self.gradients:
            payload["gradients"] = {
                name: gradient.to_dict() for name, gradient in self.gradients.items()
            }
        for key, value in self.extra.items():
            if key.startswith("_"):
                continue
            if key not in payload:
                payload[key] = value
        return payload

    def to_json(self, *, indent: int = 2) -> str:
        import json

        return json.dumps(self.to_dict(), indent=indent, sort_keys=False)

    @classmethod
    def from_dict(cls, data: Mapping[str, Any], *, source: str | None = None) -> "Theme":
        from .loader import parse_theme_data

        return parse_theme_data(data, source=source)


def theme_from_mapping(
    name: str,
    tokens: Mapping[str, Any],
    *,
    mode: str = "dark",
    label: str = "",
    description: str = "",
    aliases: Sequence[str] = (),
    base: str | None = None,
    source: str | None = None,
    **kwargs: Any,
) -> Theme:
    """Build a :class:`Theme` from a semantic token mapping."""
    return Theme(
        name=name,
        mode=mode,
        tokens=map_token_mapping(tokens),
        label=label,
        description=description,
        aliases=tuple(aliases),
        base=base,
        source=source,
        **kwargs,
    )

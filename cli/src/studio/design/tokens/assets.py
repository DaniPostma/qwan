"""JSON token mirrors: loading, snapshots and consistency checks.

The Python modules in this package are the runtime source of truth for every
token.  The ``*.json`` files beside this module mirror the same tables for
tooling, documentation generators and browser parity checks.  This module
loads those mirrors without third-party dependencies and can rebuild the
canonical JSON payload from the live tables so drift is detectable::

    from studio.design.tokens import load_token_json, snapshot_tokens

    spacing = load_token_json("spacing")
    payload = snapshot_tokens()["colors.json"]
    load_token_json("colors") == payload   # True for a clean checkout

All loader functions are read-only; callers must not mutate the returned
mappings in place.
"""

from __future__ import annotations

import json
from functools import lru_cache
from pathlib import Path
from typing import Any, Mapping, Union

from .color import Color
from .motion import (
    COMPONENT_MOTION,
    DURATION_MS,
    EASINGS,
    MOTION,
    TERMINAL_COMPONENT_MS,
    TOAST_DWELL_MS,
    TRANSITIONS,
    EasingToken,
    TransitionPrimitive,
)
from .palette import (
    RETRIEVAL_CATEGORIES,
    SEMANTIC_GROUPS,
    SEMANTIC_TOKENS,
    STATE_ORDER,
    THEME_SPECS,
    ThemeName,
    _STATUS_KEYS,
    _STATE_TOKENS,
    raw_palette,
    theme_palette,
)
from .scales import (
    BREAKPOINTS,
    CELL_SPACING,
    DENSITY_METRICS,
    DENSITY_ORDER,
    LAYOUT,
    RADII_PX,
    SHADOWS,
    SPACING_NAMED,
    SPACING_PX,
    Z_LAYERS,
    ELEVATION_TERMINAL,
    _SHADOW_ALPHA,
    _SHADOW_RGB,
    ShadowToken,
)
from .states import (
    INTERACTION_STATE_ORDER,
    INTERACTION_STATES,
    _ALIASES as INTERACTION_ALIASES,
)
from .typography import (
    FONT_SIZES,
    FONT_SIZES_PX,
    FONT_STACKS,
    FONT_WEIGHTS,
    FONTS,
    LETTER_SPACINGS,
    LINE_HEIGHTS,
    TERMINAL_ROLES,
    TYPE_SCALE,
)

__all__ = [
    "TOKEN_JSON_FILES",
    "TOKEN_JSON_SCHEMAS",
    "color_to_json",
    "load_all_tokens",
    "load_token_json",
    "snapshot_tokens",
    "token_json_path",
    "validate_json_assets",
]

TOKEN_JSON_FILES: tuple[str, ...] = (
    "colors.json",
    "type-scale.json",
    "spacing.json",
    "radius.json",
    "elevation.json",
    "motion.json",
    "density.json",
    "states.json",
)

TOKEN_JSON_SCHEMAS: Mapping[str, str] = {
    "colors.json": "qwan.studio.tokens.colors/1",
    "type-scale.json": "qwan.studio.tokens.type-scale/1",
    "spacing.json": "qwan.studio.tokens.spacing/1",
    "radius.json": "qwan.studio.tokens.radius/1",
    "elevation.json": "qwan.studio.tokens.elevation/1",
    "motion.json": "qwan.studio.tokens.motion/1",
    "density.json": "qwan.studio.tokens.density/1",
    "states.json": "qwan.studio.tokens.states/1",
}

_TOKEN_DIR = Path(__file__).resolve().parent


def _normalise_filename(name: str) -> str:
    text = str(name or "").strip().lower()
    if not text:
        raise KeyError("Empty token asset name")
    if "/" in text or "\\" in text or text.startswith("."):
        raise KeyError(f"Token asset name must be a bare filename: {name!r}")
    if not text.endswith(".json"):
        text += ".json"
    if text not in TOKEN_JSON_FILES:
        expected = ", ".join(TOKEN_JSON_FILES)
        raise KeyError(f"Unknown token asset {name!r}; expected one of {expected}")
    return text


def token_json_path(name: str) -> Path:
    """Absolute path of a bundled token JSON mirror."""
    return _TOKEN_DIR / _normalise_filename(name)


@lru_cache(maxsize=len(TOKEN_JSON_FILES))
def _load_cached(filename: str) -> dict[str, Any]:
    with token_json_path(filename).open("r", encoding="utf-8") as handle:
        data = json.load(handle)
    if not isinstance(data, dict):
        raise ValueError(f"Token asset {filename!r} must contain a JSON object")
    return data


def load_token_json(name: str) -> dict[str, Any]:
    """Load one JSON mirror by stem or filename (read-only by convention)."""
    filename = _normalise_filename(name)
    return _load_cached(filename)


def load_all_tokens() -> dict[str, dict[str, Any]]:
    """Load every bundled token JSON mirror keyed by filename."""
    return {filename: load_token_json(filename) for filename in TOKEN_JSON_FILES}


def color_to_json(color: Union[Color, str]) -> str:
    """Canonical JSON colour string: ``#rrggbb`` or ``rgba(r, g, b, a)``."""
    if isinstance(color, Color):
        value = color
    else:
        from .color import parse_color

        value = parse_color(color)
    if value.a >= 1.0:
        return value.hex_rgb.lower()
    return f"rgba({value.r}, {value.g}, {value.b}, {value.a:g})"


def _shadow_to_json(token: ShadowToken) -> dict[str, Any]:
    return {
        "level": token.level,
        "offset_x": token.offset_x,
        "offset_y": token.offset_y,
        "blur": token.blur,
        "spread": token.spread,
        "alpha": token.alpha,
        "glow": token.glow,
        "terminal_border": token.terminal_border,
        "terminal_bg": token.terminal_bg,
        "terminal_scrim": token.terminal_scrim,
        "description": token.description,
    }


def _easing_to_json(token: EasingToken) -> dict[str, Any]:
    return {
        "css": token.css,
        "points": list(token.points),
        "description": token.description,
        "terminal_recommended": token.terminal_recommended,
    }


def _transition_to_json(token: TransitionPrimitive) -> dict[str, Any]:
    return {
        "css_property": token.css_property,
        "from": token.from_value,
        "to": token.to_value,
        "duration": token.duration,
        "easing": token.easing.value,
        "reduced_value": token.reduced_value,
        "browser_only": token.browser_only,
        "description": token.description,
    }


def _colors_snapshot() -> dict[str, Any]:
    return {
        "schema": TOKEN_JSON_SCHEMAS["colors.json"],
        "description": "Mirror of palette.py: raw ramps and complete semantic colour tables per built-in theme.",
        "theme_order": [name.value for name in ThemeName],
        "theme_specs": {
            name.value: {
                "label": spec.label,
                "color_scheme": spec.color_scheme,
                "description": spec.description,
            }
            for name, spec in THEME_SPECS.items()
        },
        "raw_ramps": {
            family: {step: color_to_json(color) for step, color in raw_palette(family).items()}
            for family in ("ink", "paper", "mint", "sky", "violet", "amber", "rose", "coral", "orange", "emerald", "slate")
        },
        "semantic_groups": {group: list(tokens) for group, tokens in SEMANTIC_GROUPS.items()},
        "semantic_tokens": list(SEMANTIC_TOKENS),
        "themes": {
            name.value: {
                "semantic": {
                    token: color_to_json(theme_palette(name).get(token))
                    for token in SEMANTIC_TOKENS
                }
            }
            for name in ThemeName
        },
    }


def _type_scale_snapshot() -> dict[str, Any]:
    return {
        "schema": TOKEN_JSON_SCHEMAS["type-scale.json"],
        "fonts": dict(FONTS),
        "font_stacks": {family: list(stack) for family, stack in FONT_STACKS.items()},
        "font_sizes": dict(FONT_SIZES),
        "font_sizes_px": dict(FONT_SIZES_PX),
        "font_weights": dict(FONT_WEIGHTS),
        "line_heights": dict(LINE_HEIGHTS),
        "letter_spacings": dict(LETTER_SPACINGS),
        "roles": {
            role.value: {
                "size": token.size,
                "size_css": token.size_css,
                "size_px": token.size_px,
                "font": token.font,
                "weight": token.weight,
                "line_height": token.line_height,
                "tracking_em": token.tracking_em,
                "transform": token.transform,
                "tone": token.tone,
                "terminal_attrs": list(token.terminal_attrs),
                "description": token.description,
            }
            for role, token in TYPE_SCALE.items()
        },
        "terminal_roles": {
            name: {
                "tone": role.tone,
                "attrs": list(role.attrs),
                "description": role.description,
                "sample": role.sample,
            }
            for name, role in TERMINAL_ROLES.items()
        },
    }


def _spacing_snapshot() -> dict[str, Any]:
    return {
        "schema": TOKEN_JSON_SCHEMAS["spacing.json"],
        "unit_px": 4,
        "grid": dict(SPACING_PX),
        "named": dict(SPACING_NAMED),
        "required_core": ["xs", "sm", "md", "lg", "xl"],
        "cells": dict(CELL_SPACING),
        "breakpoints": dict(BREAKPOINTS),
        "z_layers": dict(Z_LAYERS),
        "layout": LAYOUT.as_dict(),
    }


def _radius_snapshot() -> dict[str, Any]:
    return {
        "schema": TOKEN_JSON_SCHEMAS["radius.json"],
        "px": dict(RADII_PX),
        "aliases": {"2xs": "xs", "3xs": "xs", "round": "full", "circle": "full", "4xl": "pill"},
    }


def _elevation_snapshot() -> dict[str, Any]:
    return {
        "schema": TOKEN_JSON_SCHEMAS["elevation.json"],
        "shadows": {name: _shadow_to_json(token) for name, token in SHADOWS.items()},
        "shadow_rgb": {
            name.value: list(_SHADOW_RGB[name]) for name in ThemeName
        },
        "shadow_alpha": {
            name.value: dict(_SHADOW_ALPHA[name]) for name in ThemeName
        },
        "terminal_hints": {
            name: {
                "level": hint.level,
                "border_token": hint.border_token,
                "background_token": hint.background_token,
                "scrim": hint.scrim,
            }
            for name, hint in ELEVATION_TERMINAL.items()
        },
    }


def _motion_snapshot() -> dict[str, Any]:
    return {
        "schema": TOKEN_JSON_SCHEMAS["motion.json"],
        "durations_ms": dict(DURATION_MS),
        "easings": {name.value: _easing_to_json(token) for name, token in EASINGS.items()},
        "component_motion": {
            name: {
                "duration": recipe.duration,
                "easing": recipe.easing.value,
                "description": recipe.description,
                "terminal_note": recipe.terminal_note,
            }
            for name, recipe in COMPONENT_MOTION.items()
        },
        "terminal_component_ms": dict(TERMINAL_COMPONENT_MS),
        "toast_dwell_ms": dict(TOAST_DWELL_MS),
        "transition_primitives": {
            name: _transition_to_json(token) for name, token in TRANSITIONS.items()
        },
        "cadence_ms": {
            "stagger": MOTION.stagger_ms,
            "signal_loop": MOTION.signal_loop_ms,
            "spinner_interval": MOTION.spinner_interval_ms,
            "cursor_blink": MOTION.cursor_blink_ms,
            "streaming_coalesce": TERMINAL_COMPONENT_MS["streaming_coalesce"],
            "progress_refresh": TERMINAL_COMPONENT_MS["progress_refresh"],
        },
    }


def _density_snapshot() -> dict[str, Any]:
    modes: dict[str, Any] = {}
    for density in DENSITY_ORDER:
        metrics = DENSITY_METRICS[density]
        modes[density.value] = {
            "density": density.value,
            "label": metrics.label,
            "description": metrics.description,
            "space_unit_px": metrics.space_unit_px,
            "control_height_sm": metrics.control_height_sm,
            "control_height_md": metrics.control_height_md,
            "control_height_lg": metrics.control_height_lg,
            "row_height_px": metrics.row_height_px,
            "table_header_px": metrics.table_header_px,
            "padding_x_px": metrics.padding_x_px,
            "padding_y_px": metrics.padding_y_px,
            "gap_px": metrics.gap_px,
            "card_padding_px": metrics.card_padding_px,
            "panel_padding_px": metrics.panel_padding_px,
            "section_gap_px": metrics.section_gap_px,
            "font_scale": metrics.font_scale,
            "padding_x": metrics.padding_x,
            "padding_y": metrics.padding_y,
            "gap": metrics.gap,
            "section_gap": metrics.section_gap,
            "card_padding": metrics.card_padding,
            "panel_padding": metrics.panel_padding,
            "control_height": metrics.control_height,
            "input_height": metrics.input_height,
            "button_height": metrics.button_height,
            "row_height": metrics.row_height,
            "table_header_height": metrics.table_header_height,
            "header_padding_x": metrics.header_padding_x,
            "header_padding_y": metrics.header_padding_y,
            "footer_padding_x": metrics.footer_padding_x,
            "footer_padding_y": metrics.footer_padding_y,
            "toast_padding_x": metrics.toast_padding_x,
            "toast_padding_y": metrics.toast_padding_y,
            "modal_padding": metrics.modal_padding,
            "modal_padding_x": metrics.modal_padding_x,
            "modal_padding_y": metrics.modal_padding_y,
        }
    return {
        "schema": TOKEN_JSON_SCHEMAS["density.json"],
        "order": [density.value for density in DENSITY_ORDER],
        "modes": modes,
    }


def _states_snapshot() -> dict[str, Any]:
    return {
        "schema": TOKEN_JSON_SCHEMAS["states.json"],
        "state_order": list(STATE_ORDER),
        "states": {
            state: {
                "fg_token": _STATE_TOKENS[state][0],
                "bg_token": _STATE_TOKENS[state][1],
                "label": _STATE_TOKENS[state][2],
            }
            for state in STATE_ORDER
        },
        "status_bar_keys": list(_STATUS_KEYS),
        "retrieval_categories": {
            key: {
                "label": category.label,
                "color_token": category.color_token,
                "soft_token": category.soft_token,
                "glyph": category.glyph,
                "ascii_glyph": category.ascii_glyph,
                "description": category.description,
            }
            for key, category in RETRIEVAL_CATEGORIES.items()
        },
        "interaction_state_order": list(INTERACTION_STATE_ORDER),
        "interaction_states": {
            name: {
                "label": state.label,
                "fg_token": state.fg_token,
                "bg_token": state.bg_token,
                "border_token": state.border_token,
                "glyph": state.glyph,
                "ascii_marker": state.ascii_marker,
                "focus_visible": state.focus_visible,
                "interactive": state.interactive,
                "description": state.description,
            }
            for name, state in INTERACTION_STATES.items()
        },
        "interaction_aliases": dict(INTERACTION_ALIASES),
    }


def snapshot_tokens() -> dict[str, dict[str, Any]]:
    """Rebuild every JSON mirror payload from the live Python tables."""
    return {
        "colors.json": _colors_snapshot(),
        "type-scale.json": _type_scale_snapshot(),
        "spacing.json": _spacing_snapshot(),
        "radius.json": _radius_snapshot(),
        "elevation.json": _elevation_snapshot(),
        "motion.json": _motion_snapshot(),
        "density.json": _density_snapshot(),
        "states.json": _states_snapshot(),
    }


def _diff_paths(expected: Any, actual: Any, prefix: str = "") -> list[str]:
    if type(expected) is not type(actual) and not (
        isinstance(expected, (int, float))
        and isinstance(actual, (int, float))
        and not isinstance(expected, bool)
        and not isinstance(actual, bool)
    ):
        return [f"{prefix or '<root>'}: type {type(expected).__name__} != {type(actual).__name__}"]
    if isinstance(expected, dict):
        issues: list[str] = []
        for key in sorted(set(expected) | set(actual), key=str):
            path = f"{prefix}.{key}" if prefix else str(key)
            if key not in expected:
                issues.append(f"{path}: unexpected key in JSON")
            elif key not in actual:
                issues.append(f"{path}: missing key in JSON")
            else:
                issues.extend(_diff_paths(expected[key], actual[key], path))
        return issues
    if isinstance(expected, list):
        if len(expected) != len(actual):
            return [f"{prefix}: list length {len(expected)} != {len(actual)}"]
        issues = []
        for index, (left, right) in enumerate(zip(expected, actual)):
            issues.extend(_diff_paths(left, right, f"{prefix}[{index}]"))
        return issues
    if expected != actual:
        return [f"{prefix}: expected {expected!r}, found {actual!r}"]
    return []


def validate_json_assets() -> list[str]:
    """Compare every bundled JSON mirror with the live Python tables.

    Returns human-readable drift messages (empty when the mirrors are clean).
    Also reports missing/unparseable files and schema mismatches.
    """
    issues: list[str] = []
    expected = snapshot_tokens()
    for filename in TOKEN_JSON_FILES:
        try:
            loaded = load_token_json(filename)
        except (OSError, ValueError, KeyError) as exc:
            issues.append(f"{filename}: cannot load ({exc})")
            continue
        schema = loaded.get("schema")
        if schema != TOKEN_JSON_SCHEMAS[filename]:
            issues.append(
                f"{filename}: schema {schema!r} != {TOKEN_JSON_SCHEMAS[filename]!r}"
            )
        issues.extend(
            f"{filename}: {message}" for message in _diff_paths(expected[filename], loaded)
        )
    return issues

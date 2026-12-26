"""Validation helpers for the QWAN design token system.

The swarm does not execute tests, so this module is the executable contract
for token integrity: palette ramp order, theme completeness, WCAG contrast
floors, scale monotonicity, density ordering, easing endpoints, layer order,
border glyph shapes, gradient stops, CSS variable coverage and tier fallbacks.

Call :func:`validate_all` to collect a :class:`ValidationReport`, or
:func:`assert_valid` to raise ``ValueError`` on errors.  Warnings are
non-fatal observations; errors make ``report.ok`` false.
"""

from __future__ import annotations

from collections.abc import Callable
from dataclasses import dataclass
from enum import Enum
from typing import Iterable, Optional

from .metrics import (
    BORDERS,
    BREAKPOINTS,
    DENSITY_METRICS,
    DURATION_MS,
    EASINGS,
    FONTS,
    LAYERS,
    LAYER_STACK,
    LAYOUT,
    RADII,
    SHADOWS,
    SPACING_CELLS,
    SPACING_PX,
    TYPE_SCALE,
    Density,
    EasingName,
    Layer,
    TextRole,
    border_glyphs,
    breakpoint_for_width,
    density_metrics,
    duration_ms,
    ease,
    layer,
    radius,
    scaled_spacing_cells,
    shadow_css,
    spacing_cells,
    theme_border,
    transition_css,
    type_css,
)
from .palette import (
    RAW_PALETTES,
    SEMANTIC_GROUPS,
    THEME_SEMANTIC,
    TerminalStyle,
    all_theme_gradients,
    ansi16_index_for,
    semantic_terminal_styles,
    state_colors,
    terminal_style,
    theme_gradient,
    theme_semantic,
    tier_hex,
)
from .theme_css import (
    CORE_VARIABLES,
    all_theme_stylesheets,
    css_var_name,
    metric_css_variables,
    mono_css_text_styles,
    render_theme_css,
    semantic_css_variables,
    textual_variables,
)
from .tokens import (
    ANSI16_NAMES,
    ANSI16_RGB,
    BORDER_ALIASES,
    GRADIENTS,
    GRADIENT_NAMES,
    Color,
    ColorTier,
    Gradient,
    GradientDirection,
    SemanticToken,
    ThemeName,
    detect_color_tier,
    get_gradient,
    is_hex_color,
    parse_color,
    theme_name,
)

__all__ = [
    "Severity",
    "ValidationIssue",
    "ValidationReport",
    "assert_valid",
    "check_palette",
    "check_semantic",
    "check_contrast",
    "check_metrics",
    "check_motion",
    "check_borders",
    "check_gradients",
    "check_theme_css",
    "check_tiers",
    "validate_all",
    "validate_tokens",
]


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    severity: Severity
    code: str
    message: str

    def format(self) -> str:
        return f"[{self.severity.value.upper()}] {self.code}: {self.message}"


@dataclass(frozen=True, slots=True)
class ValidationReport:
    issues: tuple[ValidationIssue, ...] = ()

    @property
    def errors(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.ERROR)

    @property
    def warnings(self) -> tuple[ValidationIssue, ...]:
        return tuple(i for i in self.issues if i.severity is Severity.WARNING)

    @property
    def ok(self) -> bool:
        return not self.errors

    def extend(self, other: "ValidationReport") -> "ValidationReport":
        return ValidationReport(self.issues + other.issues)

    def format(self) -> str:
        if not self.issues:
            return "QWAN design tokens: OK (0 issues)"
        lines = [issue.format() for issue in self.issues]
        lines.append(
            f"QWAN design tokens: {len(self.errors)} error(s), {len(self.warnings)} warning(s)"
        )
        return "\n".join(lines)

    def raise_if_invalid(self) -> None:
        if not self.ok:
            raise ValueError(self.format())


# ---------------------------------------------------------------------------
# Issue collection
# ---------------------------------------------------------------------------


def _run(checks: Iterable[Callable[[list[ValidationIssue]], None]]) -> ValidationReport:
    issues: list[ValidationIssue] = []
    for check in checks:
        check(issues)
    return ValidationReport(tuple(issues))


def _err(issues: list[ValidationIssue], code: str, message: str) -> None:
    issues.append(ValidationIssue(Severity.ERROR, code, message))


def _warn(issues: list[ValidationIssue], code: str, message: str) -> None:
    issues.append(ValidationIssue(Severity.WARNING, code, message))


# ---------------------------------------------------------------------------
# Palettes
# ---------------------------------------------------------------------------


def _check_palette(issues: list[ValidationIssue]) -> None:
    required = {"ink", "paper", "mint", "sky", "violet", "amber", "rose", "coral", "orange", "emerald", "slate"}
    missing = sorted(required - set(RAW_PALETTES))
    if missing:
        _err(issues, "palette.missing", f"Missing raw palette families: {', '.join(missing)}")
    for family, ramp in RAW_PALETTES.items():
        if len(ramp) < 3:
            _err(issues, "palette.too_short", f"Palette {family!r} has fewer than 3 steps")
        for step, color in ramp.items():
            if not isinstance(color, Color):
                _err(issues, "palette.type", f"Palette {family}[{step}] is not a Color")
        try:
            ordered = sorted(ramp.items(), key=lambda item: int(item[0]))
        except ValueError:
            _err(issues, "palette.step_key", f"Palette {family!r} has non-numeric step keys")
            continue
        for (step_a, color_a), (step_b, color_b) in zip(ordered, ordered[1:]):
            if color_a.luminance() + 1e-6 < color_b.luminance():
                _warn(
                    issues,
                    "palette.luminance_order",
                    f"Palette {family}: step {step_a} is darker than step {step_b}",
                )


def check_palette() -> ValidationReport:
    return _run([_check_palette])


# ---------------------------------------------------------------------------
# Semantic themes + contrast
# ---------------------------------------------------------------------------


def _check_semantic(issues: list[ValidationIssue]) -> None:
    for theme in ThemeName:
        if theme not in THEME_SEMANTIC:
            _err(issues, "semantic.missing_theme", f"Missing semantic colours for theme {theme.value}")
            continue
        sem = THEME_SEMANTIC[theme]
        values = sem.as_dict()
        for token in SemanticToken:
            value = values.get(token.value)
            if not isinstance(value, Color):
                _err(issues, "semantic.missing_token", f"{theme.value}: missing token {token.value}")
        for group, names in SEMANTIC_GROUPS.items():
            for name in names:
                if name not in values:
                    _err(issues, "semantic.group", f"{theme.value}: group {group} references unknown role {name}")
        try:
            theme_semantic(theme)
            state_colors(theme)
        except Exception as exc:  # pragma: no cover - defensive
            _err(issues, "semantic.lookup", f"{theme.value}: lookup failed: {exc}")


def _check_contrast(issues: list[ValidationIssue]) -> None:
    for theme in ThemeName:
        sem = THEME_SEMANTIC.get(theme)
        if sem is None:
            continue
        prefix = theme.value
        checks: list[tuple[str, Color, Color, float, bool]] = [
            ("text/background", sem.text, sem.background, 7.0, True),
            ("text/surface", sem.text, sem.surface, 7.0, True),
            ("text_muted/surface", sem.text_muted, sem.surface, 4.5, True),
            ("text_subtle/surface", sem.text_subtle, sem.surface, 3.0, True),
            ("accent/background", sem.accent, sem.background, 3.0, True),
            ("focus/background", sem.focus, sem.background, 3.0, True),
            ("info/surface", sem.info, sem.surface, 3.0, True),
            ("success/surface", sem.success, sem.surface, 3.0, True),
            ("warning/surface", sem.warning, sem.surface, 3.0, True),
            ("error/surface", sem.error, sem.surface, 3.0, True),
            ("text_on_accent/accent", sem.text_on_accent, sem.accent, 4.5, False),
            ("accent_contrast/accent", sem.accent_contrast, sem.accent, 4.5, False),
        ]
        for label, fg, bg, threshold, fatal in checks:
            ratio = fg.contrast_ratio(bg)
            if ratio + 1e-6 < threshold:
                message = f"{prefix}: {label} contrast {ratio:.2f} < {threshold:g}"
                if fatal:
                    _err(issues, "contrast.floor", message)
                else:
                    _warn(issues, "contrast.soft", message)


def check_semantic() -> ValidationReport:
    return _run([_check_semantic])


def check_contrast() -> ValidationReport:
    return _run([_check_contrast])


# ---------------------------------------------------------------------------
# Scales, metrics, density
# ---------------------------------------------------------------------------


def _check_metrics(issues: list[ValidationIssue]) -> None:
    # Typography
    for role in TextRole:
        if role not in TYPE_SCALE:
            _err(issues, "type.missing", f"Missing typography role {role.value}")
            continue
        token = TYPE_SCALE[role]
        if token.role is not role:
            _err(issues, "type.role", f"TYPE_SCALE[{role.value}] has wrong role {token.role.value}")
        if token.size_px <= 0:
            _err(issues, "type.size", f"{role.value}: non-positive size {token.size_px}")
        if token.font_family not in FONTS:
            _err(issues, "type.font", f"{role.value}: unknown font family {token.font_family!r}")
        if token.line_height <= 0:
            _err(issues, "type.line_height", f"{role.value}: non-positive line height")
        if not token.text_style and role in {TextRole.DISPLAY, TextRole.TITLE}:
            _warn(issues, "type.style", f"{role.value}: expected a text-style emphasis")
        if not type_css(role).endswith(";"):
            _err(issues, "type.css", f"{role.value}: css() did not end with semicolon")

    # Spacing
    numeric = sorted(SPACING_PX.items(), key=lambda item: int(item[0]))
    for (key_a, px_a), (key_b, px_b) in zip(numeric, numeric[1:]):
        if px_a > px_b:
            _err(issues, "spacing.order", f"spacing {key_a}={px_a} > {key_b}={px_b}")
        if SPACING_CELLS[key_a] > SPACING_CELLS[key_b]:
            _err(issues, "spacing.cells_order", f"spacing cells {key_a} > {key_b}")
    for key in SPACING_PX:
        low = scaled_spacing_cells(SPACING_CELLS[key], Density.COMPACT)
        mid = spacing_cells(key, Density.COMFORTABLE)
        high = scaled_spacing_cells(SPACING_CELLS[key], Density.SPACIOUS)
        if not (low <= mid <= high):
            _err(issues, "spacing.density", f"spacing {key}: density order {low}, {mid}, {high} broken")

    # Density metrics
    for density in Density:
        if density not in DENSITY_METRICS:
            _err(issues, "density.missing", f"Missing density metrics for {density.value}")
            continue
        density_metrics(density)
    ordered = [DENSITY_METRICS[d] for d in (Density.COMPACT, Density.COMFORTABLE, Density.SPACIOUS) if d in DENSITY_METRICS]
    if len(ordered) == 3:
        for field in ordered[0].as_dict():
            a, b, c = (getattr(item, field) for item in ordered)
            if not (a <= b <= c):
                _err(issues, "density.order", f"density metric {field} must satisfy compact<=comfortable<=spacious ({a},{b},{c})")

    # Radii
    for name, value in RADII.items():
        if value < 0:
            _err(issues, "radius.negative", f"radius {name} is negative")
        if radius(name) != value:
            _err(issues, "radius.lookup", f"radius({name!r}) != {value}")
    if RADII.get("xs", 0) > RADII.get("md", 0):
        _err(issues, "radius.order", "radius xs > md")

    # Shadows
    for name, token in SHADOWS.items():
        if token.alpha <= 0 or token.alpha > 1:
            _err(issues, "shadow.alpha", f"shadow {name}: alpha {token.alpha} out of range")
        if not shadow_css(name).strip():
            _err(issues, "shadow.css", f"shadow {name}: empty CSS")
    for theme in ThemeName:
        if not shadow_css("glow", theme).strip():
            _err(issues, "shadow.theme", f"shadow: failed for theme {theme.value}")

    # Layout
    for field in ("topbar_height", "statusbar_height", "footer_height", "sidebar_width", "context_panel_width", "min_width", "min_height"):
        if getattr(LAYOUT, field) <= 0:
            _err(issues, "layout.positive", f"layout.{field} must be positive")
    if not (LAYOUT.sidebar_collapsed_width <= LAYOUT.sidebar_width <= LAYOUT.max_content_width):
        _err(issues, "layout.sidebar", "layout sidebar widths are inconsistent")
    if set(BREAKPOINTS) != {"narrow", "medium", "wide"}:
        _err(issues, "layout.breakpoints", "breakpoints must be narrow/medium/wide")
    if breakpoint_for_width(60) != "narrow" or breakpoint_for_width(90) != "medium" or breakpoint_for_width(160) != "wide":
        _err(issues, "layout.breakpoint_impl", "breakpoint_for_width misclassified widths")


def check_metrics() -> ValidationReport:
    return _run([_check_metrics])


# ---------------------------------------------------------------------------
# Motion
# ---------------------------------------------------------------------------


def _check_motion(issues: list[ValidationIssue]) -> None:
    ordered = sorted(DURATION_MS.items(), key=lambda item: item[1])
    for (name_a, ms_a), (name_b, ms_b) in zip(ordered, ordered[1:]):
        if ms_a >= ms_b:
            _err(issues, "motion.duration_order", f"duration {name_a}={ms_a} not less than {name_b}={ms_b}")
    for name, ms in DURATION_MS.items():
        if ms <= 0:
            _err(issues, "motion.duration_positive", f"duration {name} must be positive")
        if duration_ms(name, reduced_motion=True) != 0:
            _err(issues, "motion.reduced", f"duration {name} did not collapse to 0 under reduced motion")
        if not duration_ms(0) == 0:
            _err(issues, "motion.zero", "duration_ms(0) must be 0")
    for name in EasingName:
        if name not in EASINGS:
            _err(issues, "motion.missing_easing", f"Missing easing {name.value}")
            continue
        token = EASINGS[name]
        if token.name is not name:
            _err(issues, "motion.easing_name", f"EASINGS[{name.value}] has wrong name")
        if abs(ease(name, 0.0)) > 1e-6 or abs(ease(name, 1.0) - 1.0) > 1e-6:
            _err(issues, "motion.easing_endpoints", f"easing {name.value}: endpoints must be 0 and 1")
        mid = ease(name, 0.5)
        if name is EasingName.LINEAR and abs(mid - 0.5) > 1e-3:
            _err(issues, "motion.linear", f"linear easing midpoint is {mid}")
        if not token.css.strip():
            _err(issues, "motion.easing_css", f"easing {name.value}: empty CSS")
    for value in (
        transition_css("opacity", "fast", "out"),
        transition_css("border", "base", "standard", delay_ms=10),
        transition_css("all", "slow", "spring", reduced_motion=True),
    ):
        if not value.strip():
            _err(issues, "motion.transition_css", "transition_css returned empty string")
    if not transition_css("all", "slow", "spring", reduced_motion=True).endswith("0ms linear"):
        _err(issues, "motion.transition_reduced", "reduced-motion transition should be 0ms linear")

    # Layers
    previous = -1
    for name in LAYER_STACK:
        if name not in LAYERS:
            _err(issues, "layer.missing", f"LAYER_STACK references unknown layer {name!r}")
            continue
        value = LAYERS[name]
        if value <= previous:
            _err(issues, "layer.order", f"layer {name}={value} is not above previous {previous}")
        previous = value
        if layer(name) != value:
            _err(issues, "layer.lookup", f"layer({name!r}) != {value}")
    for member in Layer:
        if member.name.lower() not in LAYERS:
            _err(issues, "layer.enum_coverage", f"Layer.{member.name} missing from LAYERS")
    for value in (0, 250, 900):
        try:
            Layer.parse(value)
        except Exception as exc:
            _err(issues, "layer.parse", f"Layer.parse({value}) failed: {exc}")


def check_motion() -> ValidationReport:
    return _run([_check_motion])


# ---------------------------------------------------------------------------
# Borders
# ---------------------------------------------------------------------------


def _check_borders(issues: list[ValidationIssue]) -> None:
    for style in _all_border_styles():
        if style not in BORDERS:
            _err(issues, "border.missing", f"Missing border spec for {style.value}")
    for style, spec in BORDERS.items():
        glyphs = spec.glyphs
        if spec.style is not style:
            _err(issues, "border.style", f"BORDERS[{style.value}] has wrong style")
        for field_name in (
            "top_left", "top_right", "bottom_left", "bottom_right",
            "horizontal", "vertical", "cross", "tee_down", "tee_up", "tee_right", "tee_left",
        ):
            glyph = getattr(glyphs, field_name)
            if not isinstance(glyph, str) or len(glyph) != 1:
                _err(issues, "border.glyph", f"border {style.value}.{field_name} must be one character, got {glyph!r}")
        if not spec.rich_box.strip() or not spec.textual.strip():
            _err(issues, "border.ids", f"border {style.value}: missing Rich/Textual identifier")
        for width in (2, 10, 24):
            if len(glyphs.top(width)) != width or len(glyphs.bottom(width)) != width or len(glyphs.middle(width)) != width:
                _err(issues, "border.width", f"border {style.value}: rendered width mismatch at {width}")
    for alias, style in BORDER_ALIASES.items():
        if style not in BORDERS:
            _err(issues, "border.alias", f"border alias {alias!r} maps to missing style {style.value}")
    for theme in ThemeName:
        if theme_border(theme) not in BORDERS:
            _err(issues, "border.theme", f"theme_border({theme.value}) missing")
    try:
        if border_glyphs("round").top_left != "╭":
            _err(issues, "border.rounded", "rounded border glyph mismatch")
    except Exception as exc:
        _err(issues, "border.lookup", f"border_glyphs failed: {exc}")


def _all_border_styles():
    from .tokens import BorderStyle

    return tuple(BorderStyle)


def check_borders() -> ValidationReport:
    return _run([_check_borders])


# ---------------------------------------------------------------------------
# Gradients
# ---------------------------------------------------------------------------


def _check_gradients(issues: list[ValidationIssue]) -> None:
    if not GRADIENT_NAMES:
        _err(issues, "gradient.empty", "No gradients defined")
    for name in GRADIENT_NAMES:
        if name not in GRADIENTS:
            _err(issues, "gradient.missing", f"GRADIENT_NAMES lists {name!r} but GRADIENTS lacks it")
            continue
        gradient = GRADIENTS[name]
        if not isinstance(gradient, Gradient):
            _err(issues, "gradient.type", f"GRADIENTS[{name!r}] is not a Gradient")
            continue
        if gradient.name != name:
            _err(issues, "gradient.name", f"Gradient key {name!r} != gradient.name {gradient.name!r}")
        if len(gradient.stops) < 2:
            _err(issues, "gradient.stops", f"Gradient {name!r} needs at least 2 stops")
            continue
        positions = [stop.position for stop in gradient.stops]
        if positions != sorted(positions):
            _err(issues, "gradient.order", f"Gradient {name!r} stops are not sorted")
        if abs(positions[0]) > 1e-9 or abs(positions[-1] - 1.0) > 1e-9:
            _warn(issues, "gradient.endpoints", f"Gradient {name!r} does not span 0..1")
        if gradient.sample(0.0) != gradient.start or gradient.sample(1.0) != gradient.end:
            _err(issues, "gradient.sample", f"Gradient {name!r} sample endpoints mismatch")
        mid = gradient.sample(0.5)
        if not isinstance(mid, Color):
            _err(issues, "gradient.sample_type", f"Gradient {name!r} sample is not a Color")
        if not gradient.css().startswith(("linear-gradient(", "radial-gradient(")):
            _err(issues, "gradient.css", f"Gradient {name!r} css() malformed")
        if len(gradient.hex_stops()) != len(gradient.stops):
            _err(issues, "gradient.hex", f"Gradient {name!r} hex stops mismatch")
    try:
        if get_gradient("aurora").name != "aurora":
            _err(issues, "gradient.lookup", "get_gradient('aurora') returned wrong gradient")
        sample_gradient = get_gradient("aurora").sample(0.5)
        if not isinstance(sample_gradient, Color):
            _err(issues, "gradient.sample_api", "sample_gradient failed")
    except Exception as exc:
        _err(issues, "gradient.lookup_error", f"gradient lookup failed: {exc}")
    for theme in ThemeName:
        try:
            themed = all_theme_gradients(theme)
            for name in GRADIENT_NAMES:
                g = theme_gradient(theme, name)
                if g.name != name or len(g.stops) < 2:
                    _err(issues, "gradient.theme", f"{theme.value}:{name} theme gradient malformed")
            if set(themed) != set(GRADIENT_NAMES):
                _err(issues, "gradient.theme_set", f"{theme.value}: theme gradient set mismatch")
        except Exception as exc:
            _err(issues, "gradient.theme_error", f"{theme.value}: theme gradients failed: {exc}")


def check_gradients() -> ValidationReport:
    return _run([_check_gradients])


# ---------------------------------------------------------------------------
# Textual CSS
# ---------------------------------------------------------------------------

_REQUIRED_CORE = {
    "primary", "secondary", "accent", "foreground", "background", "surface",
    "panel", "boost", "success", "warning", "error", "info", "muted", "text",
    "text-muted", "text-disabled",
}
_REQUIRED_METRIC_VARS = {
    "qwan-font-mono", "qwan-font-sans", "qwan-space-0", "qwan-space-4",
    "qwan-radius-md", "qwan-shadow-sm", "qwan-duration-base", "qwan-ease-standard",
    "qwan-z-modal", "qwan-pad-x", "qwan-control-height", "qwan-topbar-height",
    "qwan-border-style", "qwan-theme", "qwan-density", "qwan-tier",
}


def _check_theme_css(issues: list[ValidationIssue]) -> None:
    for key, role in CORE_VARIABLES.items():
        try:
            SemanticToken.parse(role)
        except Exception as exc:
            _err(issues, "css.core_role", f"CORE_VARIABLES[{key!r}] -> unknown role {role!r}: {exc}")
    try:
        mono_styles = mono_css_text_styles(ThemeName.DARK)
        if not mono_styles:
            _warn(issues, "css.mono_styles", "No monochrome text-style mappings defined")
    except Exception as exc:
        _err(issues, "css.mono_styles_error", f"mono_css_text_styles failed: {exc}")

    for theme in ThemeName:
        for tier in ColorTier:
            for density in Density:
                label = f"{theme.value}/{tier.value}/{density.value}"
                try:
                    variables = textual_variables(theme, tier, density)
                except Exception as exc:
                    _err(issues, "css.variables_error", f"{label}: textual_variables failed: {exc}")
                    continue
                missing_core = sorted(_REQUIRED_CORE - set(variables))
                if missing_core:
                    _err(issues, "css.missing_core", f"{label}: missing core vars {missing_core}")
                missing_metric = sorted(_REQUIRED_METRIC_VARS - set(variables))
                if missing_metric:
                    _err(issues, "css.missing_metric", f"{label}: missing metric vars {missing_metric}")
                for token in SemanticToken:
                    var = css_var_name(token.value)
                    if var not in variables:
                        _err(issues, "css.missing_semantic", f"{label}: missing ${var}")
                for name, value in variables.items():
                    if not name or any(ch.isspace() for ch in name):
                        _err(issues, "css.bad_name", f"{label}: invalid variable name {name!r}")
                    if value is None or str(value).strip() == "":
                        _err(issues, "css.empty_value", f"{label}: empty value for ${name}")
                    if name in {css_var_name(t.value) for t in SemanticToken}:
                        text = str(value)
                        if text != "transparent" and not is_hex_color(text):
                            _err(issues, "css.color", f"{label}: ${name}={text!r} is not a hex colour")
                try:
                    semantic_vars = semantic_css_variables(theme, tier)
                    metric_vars = metric_css_variables(density, theme)
                    if len(semantic_vars) != len(tuple(SemanticToken)):
                        _err(issues, "css.semantic_count", f"{label}: semantic variable count mismatch")
                    if not metric_vars:
                        _err(issues, "css.metric_empty", f"{label}: metric_css_variables empty")
                except Exception as exc:
                    _err(issues, "css.part_error", f"{label}: component variable generation failed: {exc}")

        # Render once per theme to keep the check fast and verify syntax shape.
        try:
            css = render_theme_css(theme, ColorTier.TRUECOLOR, Density.COMFORTABLE)
            if "$primary:" not in css or "$qwan-background:" not in css or "Screen {" not in css:
                _err(issues, "css.render", f"{theme.value}: rendered CSS lacks expected declarations")
            if render_theme_css(theme, include_base_styles=False).find("Screen {") != -1:
                _err(issues, "css.render_base", f"{theme.value}: base styles rendered despite include_base_styles=False")
        except Exception as exc:
            _err(issues, "css.render_error", f"{theme.value}: render_theme_css failed: {exc}")

    try:
        sheets = all_theme_stylesheets(ColorTier.TRUECOLOR)
        if set(sheets) != set(ThemeName):
            _err(issues, "css.all_themes", "all_theme_stylesheets keys do not match ThemeName")
    except Exception as exc:
        _err(issues, "css.all_themes_error", f"all_theme_stylesheets failed: {exc}")


def check_theme_css() -> ValidationReport:
    return _run([_check_theme_css])


# ---------------------------------------------------------------------------
# Tiers
# ---------------------------------------------------------------------------


def _check_tiers(issues: list[ValidationIssue]) -> None:
    if len(ANSI16_NAMES) != 16 or len(ANSI16_RGB) != 16:
        _err(issues, "tier.ansi16_table", "ANSI-16 tables must have 16 entries")
    for index, rgb in enumerate(ANSI16_RGB):
        if len(rgb) != 3 or any(not 0 <= channel <= 255 for channel in rgb):
            _err(issues, "tier.ansi16_rgb", f"ANSI-16 RGB entry {index} invalid")
        if Color.from_ansi16(index).hex_rgb != Color(*rgb).hex_rgb:
            _err(issues, "tier.ansi16_roundtrip", f"ANSI-16 entry {index} roundtrip failed")
    for index in range(0, 256, 17):
        color = Color.from_ansi256(index)
        if not isinstance(color, Color):
            _err(issues, "tier.ansi256_table", f"ANSI-256 entry {index} invalid")
    for sample in ("#080c12", "#e8eef6", "#57e3c2", "#ff6f7f", "#f6be5c"):
        color = parse_color(sample)
        idx256 = color.to_ansi256()
        if not 0 <= idx256 <= 255:
            _err(issues, "tier.quantize256", f"to_ansi256({sample}) out of range: {idx256}")
        idx16 = color.to_ansi16()
        if not 0 <= idx16 <= 15:
            _err(issues, "tier.quantize16", f"to_ansi16({sample}) out of range: {idx16}")

    try:
        env_cases = [
            ({"NO_COLOR": "1", "TERM": "xterm-256color", "COLORTERM": "truecolor"}, ColorTier.MONOCHROME),
            ({"TERM": "dumb"}, ColorTier.MONOCHROME),
            ({"TERM": "xterm"}, ColorTier.ANSI16),
            ({"TERM": "xterm-256color"}, ColorTier.ANSI256),
            ({"TERM": "xterm-256color", "COLORTERM": "truecolor"}, ColorTier.TRUECOLOR),
            ({"TERM": "xterm", "FORCE_COLOR": "1"}, ColorTier.ANSI16),
        ]
        for env, expected in env_cases:
            actual = detect_color_tier(env, is_tty=True)
            if actual is not expected:
                _err(issues, "tier.detect", f"detect_color_tier({env}) -> {actual.value}, expected {expected.value}")
        if detect_color_tier({"TERM": "xterm-256color"}, is_tty=False) is not ColorTier.MONOCHROME:
            _err(issues, "tier.non_tty", "non-TTY should default to monochrome without FORCE_COLOR")
        if detect_color_tier({"TERM": "xterm-256color"}, is_tty=False, force=ColorTier.TRUECOLOR) is not ColorTier.TRUECOLOR:
            _err(issues, "tier.force", "force should override detection")
    except Exception as exc:
        _err(issues, "tier.detect_error", f"detect_color_tier failed: {exc}")

    for theme in ThemeName:
        for tier in ColorTier:
            try:
                styles = semantic_terminal_styles(theme, tier)
            except Exception as exc:
                _err(issues, "tier.styles_error", f"{theme.value}/{tier.value}: terminal styles failed: {exc}")
                continue
            if set(styles) != {token.value for token in SemanticToken}:
                _err(issues, "tier.styles_coverage", f"{theme.value}/{tier.value}: style coverage mismatch")
            for name, style in styles.items():
                if not isinstance(style, TerminalStyle):
                    _err(issues, "tier.style_type", f"{theme.value}/{tier.value}:{name} is not TerminalStyle")
                    continue
                if tier is ColorTier.MONOCHROME and (style.fg is not None or style.bg is not None):
                    _err(issues, "tier.mono_color", f"{theme.value}: mono style {name} must not carry colour")
                value = style.rich_style()
                if not isinstance(value, str):
                    _err(issues, "tier.rich_style", f"{theme.value}/{tier.value}:{name} rich_style invalid")
            for token in SemanticToken:
                text = tier_hex(token, theme, tier)
                if text == "":
                    _err(issues, "tier.hex_empty", f"{theme.value}/{tier.value}:{token.value} empty tier hex")
                if text != "transparent" and not is_hex_color(text):
                    _err(issues, "tier.hex_color", f"{theme.value}/{tier.value}:{token.value}={text!r} invalid hex")
                idx16 = ansi16_index_for(token, theme)
                if not 0 <= idx16 <= 15:
                    _err(issues, "tier.ansi16_index", f"{theme.value}:{token.value} ANSI-16 index {idx16} out of range")
                style = terminal_style(token, theme, tier)
                if not isinstance(style, TerminalStyle):
                    _err(issues, "tier.style_api", f"terminal_style({token.value}) invalid")


def check_tiers() -> ValidationReport:
    return _run([_check_tiers])


# ---------------------------------------------------------------------------
# Aggregation
# ---------------------------------------------------------------------------


def validate_all() -> ValidationReport:
    """Run every token validation check and return a report."""
    return _run(
        [
            _check_palette,
            _check_semantic,
            _check_contrast,
            _check_metrics,
            _check_motion,
            _check_borders,
            _check_gradients,
            _check_theme_css,
            _check_tiers,
        ]
    )


validate_tokens = validate_all


def assert_valid() -> None:
    """Raise ``ValueError`` if any token validation error exists."""
    validate_all().raise_if_invalid()

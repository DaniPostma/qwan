"""Token validation: completeness, contrast, scale and export invariants.

Checks are pure Python and side-effect free; call :func:`validate_all` (returns
a report) or :func:`assert_valid` (raises ``ValueError`` on errors).  Warnings
flag values that are valid but fall below recommended Studio targets.
"""

from __future__ import annotations

from collections.abc import Callable, Iterable, Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Optional, Union

from .assets import validate_json_assets
from .color import ANSI16_RGB, Color, ColorTier, contrast_ratio, quantize
from .export import (
    CORE_VARIABLES,
    css_variables,
    gradient_cells,
    gradient_css,
    gradient_rule,
    render_css,
    render_textual_css,
    rich_styles,
    semantic_css_value,
    state_style,
    terminal_role_style,
    terminal_style,
    textual_variables,
)
from .glyphs import (
    BORDERS,
    COMPONENT_GLYPHS,
    SPINNER_ASCII,
    SPINNER_UNICODE,
    STATE_GLYPHS,
    STATE_GLYPH_ORDER,
    box_glyphs,
    glyph,
    progress_bar,
    spinner_frame,
    state_glyph,
)
from .motion import (
    COMPONENT_MOTION,
    DURATION_MS,
    EASINGS,
    TERMINAL_COMPONENT_MS,
    TOAST_DWELL_MS,
    TRANSITIONS,
    EasingName,
    cubic_bezier_ease,
    duration_ms,
    ease,
    easing,
    motion_css_variables,
    transition_css,
)
from .palette import (
    GRADIENTS,
    RAW_PALETTES,
    RETRIEVAL_CATEGORIES,
    SEMANTIC_GROUPS,
    SEMANTIC_TOKENS,
    STATE_ORDER,
    THEME_SPECS,
    ThemeName,
    all_theme_gradients,
    color_for,
    gradient_for,
    raw_color,
    resolve_color,
    state_colors,
    status_bar_colors,
    theme_palette,
    theme_surface,
)
from .scales import (
    DENSITY_METRICS,
    ELEVATION_TERMINAL,
    LAYOUT,
    RADII_PX,
    SHADOWS,
    SPACING_NAMED,
    SPACING_PX,
    Z_LAYERS,
    Density,
    density_metrics,
    radius,
    shadow,
    spacing_cells,
    spacing_px,
)
from .themes import THEME_NAMES, Theme, get_theme, token_value
from .typography import (
    FONT_SIZES,
    FONT_SIZES_PX,
    FONT_WEIGHTS,
    FONTS,
    LINE_HEIGHTS,
    TERMINAL_ROLES,
    TYPE_SCALE,
    TextRole,
    terminal_role,
    type_token,
)

__all__ = [
    "Severity",
    "ValidationIssue",
    "ValidationReport",
    "assert_valid",
    "check_assets",
    "check_contrast",
    "check_exports",
    "check_glyphs",
    "check_gradients",
    "check_motion",
    "check_palette",
    "check_scales",
    "check_themes",
    "check_tiers",
    "check_typography",
    "validate_all",
    "validate_theme",
]


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"


@dataclass(frozen=True, slots=True)
class ValidationIssue:
    code: str
    message: str
    severity: Severity = Severity.ERROR
    token: str = ""
    theme: str = ""

    def format(self) -> str:
        location = "/".join(part for part in (self.theme, self.token) if part)
        prefix = f"[{self.severity.value}] {self.code}"
        if location:
            prefix += f" ({location})"
        return f"{prefix}: {self.message}"

    def as_dict(self) -> dict[str, str]:
        return {
            "code": self.code,
            "message": self.message,
            "severity": self.severity.value,
            "token": self.token,
            "theme": self.theme,
        }


@dataclass
class ValidationReport:
    issues: list[ValidationIssue] = field(default_factory=list)

    @property
    def errors(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity is Severity.WARNING]

    @property
    def ok(self) -> bool:
        return not self.errors

    @property
    def valid(self) -> bool:
        return self.ok

    def __bool__(self) -> bool:
        return self.ok

    def add(self, issue: ValidationIssue) -> None:
        self.issues.append(issue)

    def extend(self, other: "ValidationReport") -> None:
        self.issues.extend(other.issues)

    def for_theme(self, theme: Union[ThemeName, str]) -> "ValidationReport":
        name = ThemeName.parse(theme).value
        return ValidationReport([issue for issue in self.issues if not issue.theme or issue.theme == name])

    def format(self) -> str:
        if not self.issues:
            return "tokens: OK (no issues)"
        return "\n".join(issue.format() for issue in self.issues)

    def raise_for_errors(self) -> None:
        if self.errors:
            raise ValueError(self.format())

    def as_dict(self) -> dict[str, Any]:
        return {
            "ok": self.ok,
            "error_count": len(self.errors),
            "warning_count": len(self.warnings),
            "issues": [issue.as_dict() for issue in self.issues],
        }


def _err(report: ValidationReport, code: str, message: str, *, token: str = "", theme: str = "") -> None:
    report.add(ValidationIssue(code, message, Severity.ERROR, token, theme))


def _warn(report: ValidationReport, code: str, message: str, *, token: str = "", theme: str = "") -> None:
    report.add(ValidationIssue(code, message, Severity.WARNING, token, theme))


# ---------------------------------------------------------------------------
# Individual checks
# ---------------------------------------------------------------------------


def check_palette() -> ValidationReport:
    report = ValidationReport()
    if len(RAW_PALETTES) < 10:
        _err(report, "palette.families", f"Expected at least 10 raw ramp families, found {len(RAW_PALETTES)}")
    required_families = ("ink", "paper", "mint", "sky", "violet", "amber", "rose", "coral", "orange", "emerald", "slate")
    for family in required_families:
        if family not in RAW_PALETTES:
            _err(report, "palette.missing_family", f"Missing raw ramp family {family!r}", token=family)
    for family, ramp in RAW_PALETTES.items():
        if len(ramp) < 4:
            _err(report, "palette.ramp_size", f"Ramp {family!r} has fewer than 4 steps", token=family)
        numeric = sorted((int(step), color) for step, color in ramp.items() if step.isdigit())
        for step, color in ramp.items():
            if not isinstance(color, Color):
                _err(report, "palette.value_type", f"Ramp {family!r}[{step}] is not a Color", token=f"{family}.{step}")
        if numeric:
            # Steps should be ordered light -> dark by decreasing luminance.
            luminances = [color.relative_luminance for _, color in numeric]
            for (prev_step, _), (next_step, _), l1, l2 in zip(numeric, numeric[1:], luminances, luminances[1:]):
                if l2 > l1 + 0.02:
                    _warn(
                        report,
                        "palette.ramp_order",
                        f"Ramp {family!r} step {next_step} is lighter than {prev_step}",
                        token=f"{family}.{next_step}",
                    )
    if raw_color("mint", 400).hex_rgb != "#57e3c2":
        _err(report, "palette.anchor", "mint.400 must equal the brand accent #57e3c2", token="mint.400")
    return report


def _check_one_theme(report: ValidationReport, theme: ThemeName) -> None:
    palette = theme_palette(theme)
    missing = [token for token in SEMANTIC_TOKENS if token not in palette.colors]
    extra = [token for token in palette.colors if token not in SEMANTIC_TOKENS]
    for token in missing:
        _err(report, "theme.missing_token", "Semantic token is missing from theme", token=token, theme=theme.value)
    for token in extra:
        _warn(report, "theme.extra_token", "Theme defines an undocumented token", token=token, theme=theme.value)
    for group, tokens in SEMANTIC_GROUPS.items():
        for token in tokens:
            if token not in palette.colors:
                _err(report, "theme.group_incomplete", f"Group {group!r} incomplete", token=token, theme=theme.value)

    if theme is not ThemeName.MONO:
        surface = palette.get("surface")
        checks: list[tuple[str, str, float, float, bool]] = [
            ("text", "background", 7.0, 12.0, True),
            ("text", "surface", 7.0, 12.0, True),
            ("text_muted", "surface", 4.5, 6.0, True),
            ("text_subtle", "surface", 3.0, 3.5, False),
            ("text_on_accent", "accent", 4.0, 4.5, True),
            ("link", "surface", 4.5, 6.0, True),
            ("focus_ring", "surface", 3.0, 4.5, False),
            ("error", "surface", 3.0, 4.5, False),
            ("warning", "surface", 3.0, 4.5, False),
            ("success", "surface", 3.0, 4.5, False),
            ("info", "surface", 3.0, 4.5, False),
            ("status_fg", "status_bg", 4.5, 6.0, True),
            ("status_ok", "status_bg", 3.0, 4.5, False),
            ("status_warn", "status_bg", 3.0, 4.5, False),
            ("status_error", "status_bg", 3.0, 4.5, False),
        ]
        for fg_token, bg_token, floor, target, warn_only_floor in checks:
            fg = resolve_color(fg_token, theme)
            bg = resolve_color(bg_token, theme)
            ratio = contrast_ratio(fg, bg)
            if ratio < floor - 1e-6:
                _err(
                    report, "contrast.fail",
                    f"{fg_token} on {bg_token} is {ratio:.2f}:1, below floor {floor:g}:1",
                    token=fg_token, theme=theme.value,
                )
            elif ratio < target - 1e-6:
                _warn(
                    report, "contrast.below_target",
                    f"{fg_token} on {bg_token} is {ratio:.2f}:1, below Studio target {target:g}:1",
                    token=fg_token, theme=theme.value,
                )
    # Retrieval categories must be distinguishable and non-transparent.
    category_tokens = [info.color_token for info in RETRIEVAL_CATEGORIES.values()]
    seen: set[str] = set()
    for token in category_tokens:
        if token in seen:
            _warn(report, "retrieval.duplicate", "Two retrieval categories share a token", token=token, theme=theme.value)
        seen.add(token)
        color = palette.get(token)
        if color.is_transparent:
            _err(report, "retrieval.transparent", "Retrieval category colour must be opaque", token=token, theme=theme.value)
    for token in ("scrollbar_track",):
        raw = palette.get(token)
        if raw.a > 0.5:
            _warn(report, "scrollbar.track_alpha", "Scrollbar track is expected to be transparent/near-transparent", token=token, theme=theme.value)


def check_themes() -> ValidationReport:
    report = ValidationReport()
    for name in ThemeName:
        if name not in THEME_SPECS:
            _err(report, "theme.missing_spec", "Theme has no ThemeSpec metadata", theme=name.value)
            continue
        spec = THEME_SPECS[name]
        if spec.name is not name:
            _err(report, "theme.spec_name", "ThemeSpec.name does not match its key", theme=name.value)
        if spec.color_scheme not in ("dark", "light"):
            _err(report, "theme.spec_scheme", f"Invalid color_scheme {spec.color_scheme!r}", theme=name.value)
        _check_one_theme(report, name)
    return report


def check_contrast() -> ValidationReport:
    # Contrast checks are embedded in check_themes; expose a focused report.
    report = ValidationReport()
    for name in ThemeName:
        _check_one_theme(report, name)
    return ValidationReport([issue for issue in report.issues if issue.code.startswith("contrast.")])


def check_typography() -> ValidationReport:
    report = ValidationReport()
    for role in TextRole:
        if role not in TYPE_SCALE:
            _err(report, "typography.missing_role", "Text role missing from TYPE_SCALE", token=role.value)
            continue
        token = TYPE_SCALE[role]
        if token.role is not role:
            _err(report, "typography.role_mismatch", "TypographyToken.role mismatch", token=role.value)
        if token.size not in FONT_SIZES:
            _err(report, "typography.size_key", f"Unknown size key {token.size!r}", token=role.value)
        if token.size_css != FONT_SIZES.get(token.size):
            _err(report, "typography.size_css", "size_css does not match FONT_SIZES", token=role.value)
        if token.size_px != FONT_SIZES_PX.get(token.size):
            _err(report, "typography.size_px", "size_px does not match FONT_SIZES_PX", token=role.value)
        if token.font not in FONTS:
            _err(report, "typography.font", f"Unknown font family {token.font!r}", token=role.value)
        if token.weight not in FONT_WEIGHTS.values():
            _err(report, "typography.weight", f"Unexpected weight {token.weight}", token=role.value)
        if token.line_height not in LINE_HEIGHTS.values():
            _err(report, "typography.leading", f"Unexpected line height {token.line_height}", token=role.value)
        if not token.css():
            _err(report, "typography.css", "Typography css() returned empty", token=role.value)
        variables = token.css_variables()
        if not variables.get(f"--qw-type-{role.value.replace('_', '-')}-size"):
            _err(report, "typography.css_vars", "Role CSS variables missing size", token=role.value)
    ordered_sizes = ["2xs", "xs", "sm", "base", "md", "lg", "xl", "2xl", "3xl", "4xl"]
    pxs = [FONT_SIZES_PX[key] for key in ordered_sizes]
    if pxs != sorted(pxs) or len(set(pxs)) != len(pxs):
        _err(report, "typography.scale_order", "Font size scale must be strictly increasing")
    rems = [float(FONT_SIZES[key].removesuffix("rem")) for key in ordered_sizes[:-1]]
    if rems != sorted(rems):
        _err(report, "typography.rem_order", "Rem font sizes must be increasing")
    for key in ("sans", "mono"):
        if key not in FONTS or not FONTS[key]:
            _err(report, "typography.font_stack", f"Missing font stack {key!r}", token=key)
    if "monospace" not in FONTS["mono"] or "sans-serif" not in FONTS["sans"]:
        _err(report, "typography.generic_family", "Font stacks must end with generic families")
    required_terminal = ("brand", "screen_title", "section_heading", "eyebrow", "body", "secondary", "caption", "code", "table_header", "numeric", "keycap")
    for name in required_terminal:
        if name not in TERMINAL_ROLES:
            _err(report, "typography.terminal_role", "Terminal text role missing", token=name)
        else:
            role = terminal_role(name)
            if not role.tone:
                _err(report, "typography.terminal_tone", "Terminal role needs a tone", token=name)
            for theme in THEME_NAMES:
                if role.tone not in theme_palette(theme).colors:
                    _err(report, "typography.terminal_tone", f"Terminal role tone {role.tone!r} missing from theme", token=name, theme=theme.value)
    return report


def check_scales() -> ValidationReport:
    report = ValidationReport()
    required_named = {"xs": 4, "sm": 8, "md": 16, "lg": 24, "xl": 32}
    for name, value in required_named.items():
        if SPACING_NAMED.get(name) != value:
            _err(report, "spacing.required", f"Spacing alias {name!r} must be {value}px, found {SPACING_NAMED.get(name)}", token=name)
    for key, px in SPACING_PX.items():
        if px < 0 or px % 4 != 0:
            _err(report, "spacing.grid", f"Spacing step {key!r}={px} is not a non-negative multiple of 4", token=key)
    numeric = [px for _, px in sorted(SPACING_PX.items(), key=lambda item: int(item[0]))]
    if numeric != sorted(numeric):
        _err(report, "spacing.order", "Spacing steps must be increasing")
    for token in ("0", "xs", "sm", "md", "lg", "xl", "8"):
        if spacing_px(token) < 0:
            _err(report, "spacing.value", f"Bad spacing value for {token!r}", token=token)
    if spacing_cells("md", "compact") > spacing_cells("md", "comfortable"):
        _err(report, "spacing.compact_density", "Compact spacing must not exceed comfortable spacing", token="md")

    previous = -1
    for name in ("none", "xs", "sm", "md", "lg", "xl", "2xl", "full"):
        value = radius(name)
        if value < 0:
            _err(report, "radius.negative", f"Radius {name!r} is negative", token=name)
        if name not in ("full",):
            if value < previous:
                _err(report, "radius.order", "Radius scale must be non-decreasing", token=name)
            previous = value
    if radius("full") < 100:
        _err(report, "radius.full", "Pill/full radius should be >= 100px", token="full")

    for name in ("xs", "sm", "md", "lg", "glow"):
        if name not in SHADOWS:
            _err(report, "shadow.missing", "Shadow token missing", token=name)
            continue
        token = shadow(name)
        if token.level < 0:
            _err(report, "shadow.level", "Shadow level negative", token=name)
        for theme in THEME_NAMES:
            if not token.css(theme):
                _err(report, "shadow.css", "Empty shadow CSS", token=name, theme=theme.value)
        if name not in ELEVATION_TERMINAL:
            _err(report, "shadow.terminal_hint", "Missing terminal elevation hint", token=name)
        else:
            hint = ELEVATION_TERMINAL[name]
            for token_name in (hint.border_token, hint.background_token):
                if token_name not in SEMANTIC_TOKENS:
                    _err(report, "shadow.hint_token", f"Elevation hint references unknown token {token_name!r}", token=name)
    levels = {name: SHADOWS[name].level for name in SHADOWS}
    if levels.get("xs", 0) >= levels.get("lg", 0):
        _err(report, "shadow.lg_level", "lg elevation must exceed xs")

    for density in DENSITY_METRICS:
        metrics = DENSITY_METRICS[density]
        if metrics.density is not density:
            _err(report, "density.key", "DensityMetrics.density mismatch", token=density.value)
        for field_name in ("padding_x", "padding_y", "gap", "section_gap", "row_height", "control_height", "modal_padding"):
            value = getattr(metrics, field_name)
            if not isinstance(value, int) or value < 0:
                _err(report, "density.metric", f"{field_name} must be a non-negative int", token=density.value)
        if metrics.control_height_md < metrics.control_height_sm or metrics.control_height_lg < metrics.control_height_md:
            _err(report, "density.control_order", "Control heights must grow sm <= md <= lg", token=density.value)
    compact = density_metrics(Density.COMPACT)
    comfy = density_metrics(Density.COMFORTABLE)
    for field_name in ("padding_x", "padding_y", "gap", "section_gap", "row_height_px", "control_height_md"):
        if getattr(compact, field_name) > getattr(comfy, field_name):
            _err(report, "density.compact_order", f"Compact {field_name} exceeds comfortable", token=field_name)
    if compact.space_unit_px != 4 or comfy.space_unit_px != 4:
        _err(report, "density.grid", "Both densities must use a 4px base unit")

    if sorted(Z_LAYERS.values()) != list(Z_LAYERS.values()):
        _err(report, "z.order", "Z layers must be monotonically increasing")
    if LAYOUT.statusbar_rows != 1:
        _err(report, "layout.statusbar", "Status bar must be one row")
    if LAYOUT.sidebar_width(48) != 0:
        _err(report, "layout.narrow_sidebar", "Sidebar must hide below 60 columns")
    if LAYOUT.modal_width(80) != 72:
        _err(report, "layout.modal_width", "Modal width at 80 cols should be 72")
    return report


def check_motion() -> ValidationReport:
    report = ValidationReport()
    ordered = ["instant", "fast", "base", "slow", "slower"]
    values = [DURATION_MS[name] for name in ordered]
    if values != sorted(values) or len(set(values)) != len(values):
        _err(report, "motion.duration_order", "Durations must be strictly increasing")
    for name, value in DURATION_MS.items():
        if value < 0:
            _err(report, "motion.negative", f"Duration {name!r} is negative", token=name)
    if duration_ms("base", reduced_motion=True) != 0:
        _err(report, "motion.reduced", "Reduced motion must collapse durations to 0")
    for name in DURATION_MS:
        if not isinstance(duration_ms(name), int):
            _err(report, "motion.int", f"Duration {name!r} is not integer ms", token=name)

    for name, token in EASINGS.items():
        if token.name is not name:
            _err(report, "motion.easing_name", "EasingToken.name mismatch", token=name.value)
        start = token.evaluate(0.0)
        end = token.evaluate(1.0)
        if abs(start) > 1e-6 or abs(end - 1.0) > 1e-6:
            _err(report, "motion.easing_endpoints", f"Easing {name.value} must map 0->0 and 1->1", token=name.value)
        if name is EasingName.SPRING and token.terminal_recommended:
            _err(report, "motion.spring_terminal", "Spring easing must not be recommended for terminals", token=name.value)
    for required in ("standard", "out", "in", "linear"):
        if EasingName.parse(required) not in EASINGS:
            _err(report, "motion.missing_easing", f"Missing easing {required!r}", token=required)
    # Monotonic progress for non-spring curves.
    for name in ("standard", "out", "in", "linear"):
        samples = [ease(name, i / 10.0) for i in range(11)]
        if any(b < a - 1e-6 for a, b in zip(samples, samples[1:])):
            _warn(report, "motion.easing_monotonic", f"Easing {name!r} is not monotonic", token=name)
    if ease("spring", 0.5) <= ease("spring", 0.4) and ease("spring", 0.6) < 0.5:
        _warn(report, "motion.spring_shape", "Spring easing does not overshoot")

    for key, recipe in COMPONENT_MOTION.items():
        if key not in TERMINAL_COMPONENT_MS:
            _err(report, "motion.terminal_component", f"Component {key!r} missing terminal timing", token=key)
        if recipe.easing is not EasingName.NONE and not recipe.easing.value:
            _err(report, "motion.component_easing", f"Bad easing for {key!r}", token=key)
        css = recipe.transition_css(reduced_motion=True)
        if "0ms" not in css:
            _err(report, "motion.component_reduced", f"Reduced transition for {key!r} does not collapse", token=key)
    if TOAST_DWELL_MS.get("error") is not None:
        _err(report, "motion.toast_error_dwell", "Error toasts must not auto-dismiss", token="error")
    if not transition_css("opacity", "fast", "out"):
        _err(report, "motion.transition", "transition_css returned empty")
    for required_primitive in ("fade", "slide", "pop", "expand"):
        primitive = TRANSITIONS.get(required_primitive)
        if primitive is None:
            _err(report, "motion.missing_primitive", f"Missing transition primitive {required_primitive!r}", token=required_primitive)
            continue
        if primitive.name != required_primitive:
            _err(report, "motion.primitive_name", "TransitionPrimitive.name mismatch", token=required_primitive)
        if not primitive.css():
            _err(report, "motion.primitive_css", f"Transition primitive {required_primitive!r} css() empty", token=required_primitive)
        reduced_css = primitive.css(reduced_motion=True)
        if "transition:" in reduced_css or primitive.duration_ms(reduced_motion=True) != 0:
            _err(report, "motion.primitive_reduced", f"Transition primitive {required_primitive!r} must collapse under reduced motion", token=required_primitive)
        if primitive.browser_only and "transition:" in primitive.css(terminal=True):
            _err(report, "motion.primitive_terminal", f"Browser-only primitive {required_primitive!r} must collapse in terminal", token=required_primitive)
    variables = motion_css_variables()
    for expected in ("qw-dur-instant", "qw-dur-fast", "qw-dur-base", "qw-dur-slow", "qw-dur-slower", "qw-ease-standard", "qw-ease-out", "qw-ease-in", "qw-ease-spring"):
        if expected not in variables:
            _err(report, "motion.css_var", f"Missing motion CSS variable {expected!r}", token=expected)
    reduced_vars = motion_css_variables(reduced_motion=True)
    if any(not reduced_vars[key].endswith("0ms") for key in reduced_vars if key.startswith("qw-dur-")):
        _err(report, "motion.reduced_css", "Reduced motion variables must all be 0ms")
    return report


def check_gradients() -> ValidationReport:
    report = ValidationReport()
    for name, gradient in GRADIENTS.items():
        if len(gradient.stops) < 2:
            _err(report, "gradient.stops", f"Gradient {name!r} needs at least two stops", token=name)
            continue
        if abs(gradient.stops[0].position - 0.0) > 1e-9 or abs(gradient.stops[-1].position - 1.0) > 1e-9:
            _err(report, "gradient.bounds", f"Gradient {name!r} must start at 0 and end at 1", token=name)
        positions = [stop.position for stop in gradient.stops]
        if positions != sorted(positions) or len(set(positions)) != len(positions):
            _err(report, "gradient.order", f"Gradient {name!r} stops must strictly increase", token=name)
        for stop in gradient.stops:
            if not isinstance(stop.color, Color):
                _err(report, "gradient.color", f"Gradient {name!r} stop is not a Color", token=name)
        if not gradient.usage:
            _warn(report, "gradient.usage", f"Gradient {name!r} has no documented usage", token=name)
        if not gradient.css():
            _err(report, "gradient.css", f"Gradient {name!r} CSS empty", token=name)
    for theme in THEME_NAMES:
        for name in GRADIENTS:
            gradient = gradient_for(name, theme)
            if len(gradient.stops) != len(GRADIENTS[name].stops):
                _err(report, "gradient.theme_stops", "Theme gradient stop count mismatch", token=name, theme=theme.value)
            mid = gradient.sample(0.5)
            if not isinstance(mid, Color):
                _err(report, "gradient.sample", "sample() did not return a Color", token=name, theme=theme.value)
            if not gradient_css(name, theme):
                _err(report, "gradient.theme_css", "Theme gradient CSS empty", token=name, theme=theme.value)
            for tier in ColorTier:
                cells = gradient_cells(name, 8, theme, tier)
                if len(cells) != 8:
                    _err(report, "gradient.cells", "gradient_cells width mismatch", token=name, theme=theme.value)
                if any(not isinstance(cell, Color) for cell in cells):
                    _err(report, "gradient.cell_type", "gradient_cells must return Colors", token=name, theme=theme.value)
            if not gradient_rule(name, 12, theme, ColorTier.TRUECOLOR):
                _err(report, "gradient.rule", "gradient_rule returned empty", token=name, theme=theme.value)
    # Only the three documented uses may carry gradients.
    allowed = {"signal", "progress", "retrieval"}
    for name in GRADIENTS:
        if name not in allowed:
            _warn(report, "gradient.extra", f"Gradient {name!r} is outside the documented uses", token=name)
    return report


def check_glyphs() -> ValidationReport:
    report = ValidationReport()
    for state in STATE_GLYPH_ORDER:
        if state not in STATE_GLYPHS:
            _err(report, "glyph.missing_state", "State glyph missing", token=state)
            continue
        token = STATE_GLYPHS[state]
        if not token.glyph or not token.ascii_glyph:
            _err(report, "glyph.empty", "State glyph/ascii must be non-empty", token=state)
        if not token.label:
            _err(report, "glyph.label", "State glyph needs a textual label", token=state)
        for theme in THEME_NAMES:
            if token.tone not in theme_palette(theme).colors:
                _err(report, "glyph.tone", f"State tone {token.tone!r} missing from theme", token=state, theme=theme.value)
        resolved = state_glyph(state)
        if resolved.state != token.state:
            _err(report, "glyph.state_mismatch", "state_glyph returned wrong state", token=state)
        if token.glyph not in token.text(False):
            _err(report, "glyph.text", "State text does not include glyph", token=state)
        if token.ascii_glyph not in token.text(True):
            _err(report, "glyph.text_ascii", "ASCII state text does not include glyph", token=state)
    for name, spec in COMPONENT_GLYPHS.items():
        if not spec.unicode or not spec.ascii:
            _err(report, "glyph.component", f"Component glyph {name!r} needs unicode and ascii forms", token=name)
        if glyph(name) != spec.unicode or glyph(name, ascii_mode=True) != spec.ascii:
            _err(report, "glyph.lookup", f"glyph({name!r}) lookup mismatch", token=name)
    for name in ("rounded", "ascii"):
        box = box_glyphs(name)
        if len(box.corners()) != 4 or not all(box.corners()):
            _err(report, "glyph.border", f"Border set {name!r} has incomplete corners", token=name)
    if any(ch in box_glyphs("rounded").horizontal for ch in "+-"):
        _err(report, "glyph.unicode_box", "Rounded box should use box-drawing glyphs, not ASCII")
    if box_glyphs("rounded", ascii_mode=True).horizontal != "-":
        _err(report, "glyph.ascii_forced", "ascii_mode must force the ASCII box")
    for frames, label in ((SPINNER_UNICODE, "unicode"), (SPINNER_ASCII, "ascii")):
        if len(frames) < 4:
            _err(report, "glyph.spinner_frames", f"Spinner {label} needs at least 4 frames")
        if len(set(frames)) != len(frames):
            _err(report, "glyph.spinner_dup", f"Spinner {label} has duplicate frames")
    if spinner_frame(1, ascii_mode=True) not in SPINNER_ASCII:
        _err(report, "glyph.spinner_lookup", "spinner_frame ascii lookup failed")
    if spinner_frame(3, reduced_motion=True) != "…":
        _err(report, "glyph.spinner_reduced", "Reduced motion spinner must be static ellipsis")
    for category in RETRIEVAL_CATEGORIES:
        if not RETRIEVAL_CATEGORIES[category].glyph or not RETRIEVAL_CATEGORIES[category].ascii_glyph:
            _err(report, "glyph.retrieval", "Retrieval category missing glyph", token=category)
    sample = progress_bar(42, 10, ascii_mode=True)
    if "[####------]" not in sample or "42%" not in sample:
        _err(report, "glyph.progress_ascii", f"Unexpected ASCII progress bar output: {sample!r}")
    unicode_bar = progress_bar(50, 10)
    if "━" not in unicode_bar or "─" not in unicode_bar:
        _err(report, "glyph.progress_unicode", f"Unexpected Unicode progress bar output: {unicode_bar!r}")
    for pct in (-5, 0, 50, 100, 140):
        bar = progress_bar(pct, 8)
        if "]" not in bar or "%" not in bar:
            _err(report, "glyph.progress_bounds", f"Progress bar malformed at {pct}")
        if pct <= 0 and "━" in bar:
            _err(report, "glyph.progress_low", "Progress bar below 0 should have no fill")
        if pct >= 100 and "─" in bar:
            _err(report, "glyph.progress_high", "Progress bar at/above 100 should be full")
    return report


def check_tiers() -> ValidationReport:
    report = ValidationReport()
    sample = Color.from_hex("#57e3c2")
    if quantize(sample, ColorTier.TRUECOLOR) != sample:
        _err(report, "tier.truecolor", "Truecolor quantise must be identity")
    q256 = quantize(sample, ColorTier.ANSI256)
    if q256.to_ansi256() != sample.to_ansi256():
        _err(report, "tier.ansi256", "ANSI-256 quantise mismatch")
    for index in (16, 17, 88, 231, 232, 255):
        color = Color.from_ansi256(index)
        if color.to_ansi256() != index:
            _err(report, "tier.ansi256_roundtrip", f"ANSI-256 index {index} does not round-trip")
    q16 = quantize(sample, ColorTier.ANSI16)
    expected_idx = sample.to_ansi16()
    if q16.rgb != ANSI16_RGB[expected_idx]:
        _err(report, "tier.ansi16", "ANSI-16 quantise mismatch")
    for index in range(16):
        color = Color.from_ansi16(index)
        if color.to_ansi16() != index:
            _err(report, "tier.ansi16_roundtrip", f"ANSI-16 index {index} does not round-trip")
    mono = quantize(sample, ColorTier.MONOCHROME)
    if not (mono.r == mono.g == mono.b):
        _err(report, "tier.mono", "Monochrome quantise must be grayscale")
    # Transparent roles stay transparent across tiers.
    for theme in THEME_NAMES:
        for tier in ColorTier:
            color = color_for("scrollbar_track", theme, tier)
            if not color.is_transparent:
                _err(report, "tier.transparent", "Transparent role must stay transparent", token="scrollbar_track", theme=theme.value)
    # Mono terminal styles must not emit colour.
    mono_style = terminal_style("accent", "dark", ColorTier.MONOCHROME)
    if mono_style.fg is not None or mono_style.bg is not None:
        _err(report, "tier.mono_style", "Monochrome terminal style must have no fg/bg")
    if "bold" not in mono_style.attributes:
        _err(report, "tier.mono_attrs", "Monochrome accent style should carry bold")
    rich = rich_styles("dark", ColorTier.TRUECOLOR)
    for required in ("text", "accent", "error", "warning", "success", "info", "text.brand", "state.error", "retrieval.graph"):
        if required not in rich or not rich[required]:
            _err(report, "tier.rich", f"Missing Rich style {required!r}", token=required)
    return report


def check_exports() -> ValidationReport:
    report = ValidationReport()
    for theme in THEME_NAMES:
        variables = css_variables(theme, None, Density.COMFORTABLE)
        required = {
            "qw-bg-canvas", "qw-bg-surface", "qw-bg-elevated", "qw-text", "qw-text-muted",
            "qw-accent", "qw-accent-soft", "qw-info", "qw-success", "qw-warning",
            "qw-danger", "qw-border", "qw-focus-ring", "qw-selection-bg",
            "qw-retrieval-neural", "qw-retrieval-trace", "qw-retrieval-graph", "qw-retrieval-index",
            "qw-status-bg", "qw-status-ok", "qw-status-warn", "qw-status-error",
            "qw-space-1", "qw-space-2", "qw-space-4", "qw-space-6", "qw-space-8",
            "qw-radius-md", "qw-shadow-md", "qw-shadow-rgb",
            "qw-dur-instant", "qw-dur-fast", "qw-dur-base", "qw-dur-slow", "qw-dur-slower",
            "qw-ease-standard", "qw-ease-out", "qw-ease-in", "qw-ease-spring",
            "qw-font-sans", "qw-font-mono", "qw-text-base", "qw-text-2xl", "qw-leading-normal",
            "qw-z-modal", "qw-sidebar-w", "qw-context-w", "qw-control-h-md", "qw-pad-x",
        }
        for key in required:
            if key not in variables or not str(variables[key]):
                _err(report, "export.css_var", f"Missing CSS variable --{key}", token=key, theme=theme.value)
        # Canonical semantic variables must be present too.
        for token in SEMANTIC_TOKENS:
            key = f"qw-{token.replace('_', '-')}"
            if key not in variables:
                _err(report, "export.semantic_var", "Missing canonical semantic variable", token=token, theme=theme.value)
        # Every semantic value must be non-empty and safely formatted.
        for key, value in variables.items():
            if not isinstance(value, str) or not value.strip():
                _err(report, "export.css_value", f"Empty CSS value for --{key}", token=key, theme=theme.value)
            if value.count("(") != value.count(")"):
                _err(report, "export.css_parens", f"Unbalanced parentheses in --{key}", token=key, theme=theme.value)

        # Token references in aliases must resolve.
        for alias, token in CORE_VARIABLES.items():
            if token not in SEMANTIC_TOKENS:
                _err(report, "export.core_alias", f"Core alias {alias!r} references unknown token {token!r}", token=alias, theme=theme.value)
        t_vars = textual_variables(theme, None, Density.COMFORTABLE)
        for alias in CORE_VARIABLES:
            if alias not in t_vars or not t_vars[alias]:
                _err(report, "export.textual_alias", f"Missing Textual variable ${alias}", token=alias, theme=theme.value)
        for key in ("qwan-background", "qwan-accent", "qwan-focus-ring", "qwan-retrieval-graph", "qwan-space-4", "qwan-radius-md", "qwan-duration-fast", "qwan-ease-out", "qwan-pad-x", "qwan-control-height"):
            if key not in t_vars or not t_vars[key]:
                _err(report, "export.textual_var", f"Missing Textual variable ${key}", token=key, theme=theme.value)

        css = render_css(theme, None, Density.COMFORTABLE, include_base=False)
        if "--qw-accent:" not in css or "color-scheme:" not in css:
            _err(report, "export.render_css", "Rendered CSS missing accent or color-scheme", theme=theme.value)
        tcss = render_textual_css(theme, None, Density.COMFORTABLE, include_base=False)
        if "$qwan-accent:" not in tcss or "$primary:" not in tcss:
            _err(report, "export.render_textual", "Rendered Textual CSS missing variables", theme=theme.value)
        # States and role styles.
        for state in STATE_ORDER:
            style = state_style(state, theme, ColorTier.TRUECOLOR)
            if style.fg is None:
                _err(report, "export.state_style", "State style missing fg in truecolor", token=state, theme=theme.value)
        for role in ("brand", "body", "eyebrow", "keycap"):
            style = terminal_role_style(role, theme, ColorTier.TRUECOLOR)
            if style.fg is None:
                _err(report, "export.role_style", "Text role style missing fg", token=role, theme=theme.value)
        # Density changes metrics.
        compact = textual_variables(theme, None, Density.COMPACT)
        comfy = textual_variables(theme, None, Density.COMFORTABLE)
        if compact.get("qwan-pad-x") == comfy.get("qwan-pad-x"):
            _err(report, "export.density_vars", "Compact and comfortable padding variables should differ", theme=theme.value)
        # Theme/colour helpers.
        active = get_theme(theme)
        if active.color("accent") is None or active.color("accent").is_transparent:
            _err(report, "export.theme_color", "Theme.color returned transparent accent", theme=theme.value)
        if len(active.states()) != len(STATE_ORDER):
            _err(report, "export.theme_states", "Theme.states incomplete", theme=theme.value)
        if set(active.status_bar()) != {"bg", "fg", "muted", "ok", "warn", "error", "info", "idle"}:
            _err(report, "export.status_bar", "status_bar_colors keys mismatch", theme=theme.value)
        for category in RETRIEVAL_CATEGORIES:
            if active.retrieval(category) is None or active.retrieval_soft(category) is None:
                _err(report, "export.retrieval", "Retrieval colour helper failed", token=category, theme=theme.value)
        for dotted in ("color.accent", "space.md", "radius.lg", "shadow.md", "duration.fast", "easing.out", "text.body", "retrieval.graph", "state.error"):
            try:
                value = token_value(dotted, theme=active)
            except KeyError:
                _err(report, "export.token_value", f"token_value({dotted!r}) raised KeyError", token=dotted, theme=theme.value)
                continue
            if value is None:
                _err(report, "export.token_value_none", f"token_value({dotted!r}) returned None", token=dotted, theme=theme.value)
        # Gradient helper for all tiers.
        for tier in ColorTier:
            if not gradient_rule("signal", 16, theme, tier):
                _err(report, "export.gradient_rule", f"gradient_rule empty for tier {tier.value}", theme=theme.value)
    # Every theme/family/tier renders semantic CSS.
    for theme in THEME_NAMES:
        for tier in ColorTier:
            for token in ("accent", "text", "error", "scrollbar_track"):
                value = semantic_css_value(token, theme, tier)
                if not value:
                    _err(report, "export.semantic_css", "Empty semantic CSS value", token=token, theme=theme.value)
    return report


# ---------------------------------------------------------------------------
# Entry points
# ---------------------------------------------------------------------------


def check_assets() -> ValidationReport:
    """Verify every bundled JSON token mirror matches the live Python tables."""
    report = ValidationReport()
    for message in validate_json_assets():
        filename = message.split(":", 1)[0].strip()
        _err(report, "assets.drift", message, token=filename)
    return report


_CHECKS: tuple[tuple[str, Callable[[], ValidationReport]], ...] = (
    ("palette", check_palette),
    ("themes", check_themes),
    ("typography", check_typography),
    ("scales", check_scales),
    ("motion", check_motion),
    ("gradients", check_gradients),
    ("glyphs", check_glyphs),
    ("tiers", check_tiers),
    ("exports", check_exports),
    ("assets", check_assets),
)


def validate_all() -> ValidationReport:
    """Run every check over all built-in themes; returns a report."""
    report = ValidationReport()
    for _name, check in _CHECKS:
        try:
            report.extend(check())
        except Exception as exc:  # noqa: BLE001 - report failures instead of crashing validation
            _err(report, "validation.exception", f"Check {_name!r} raised {type(exc).__name__}: {exc}")
    return report


def validate_theme(theme: Union[ThemeName, str, Theme]) -> ValidationReport:
    """Validate completeness/contrast for one theme plus shared scales."""
    active = theme if isinstance(theme, Theme) else get_theme(theme)
    report = ValidationReport()
    focused = ValidationReport()
    _check_one_theme(focused, active.name)
    report.extend(focused)
    # Scale/typography/motion/glyph checks carry no theme; include them once.
    for check in (check_typography, check_scales, check_motion, check_gradients, check_glyphs, check_tiers, check_assets):
        try:
            report.extend(check())
        except Exception as exc:  # noqa: BLE001
            _err(report, "validation.exception", f"{check.__name__} raised {type(exc).__name__}: {exc}", theme=active.name.value)
    # Only include export issues relevant to this theme.
    report.extend(check_exports().for_theme(active.name))
    return report


def assert_valid() -> None:
    """Raise ``ValueError`` with all errors if any token invariant fails."""
    report = validate_all()
    report.raise_for_errors()

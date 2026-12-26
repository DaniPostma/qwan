"""Theme validation: schema completeness, colour syntax and WCAG contrast."""

from __future__ import annotations

from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Mapping, Sequence

from .color import Color, ColorMode
from .theme import Theme
from .tokens import (
    REQUIRED_TOKENS,
    TOKEN_SPECS_BY_NAME,
    canonical_token_name,
    extract_token_mapping,
)


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class ValidationIssue:
    severity: Severity
    code: str
    message: str
    token: str | None = None
    context: dict[str, Any] | None = None

    def to_dict(self) -> dict[str, Any]:
        payload: dict[str, Any] = {
            "severity": self.severity.value,
            "code": self.code,
            "message": self.message,
        }
        if self.token is not None:
            payload["token"] = self.token
        if self.context:
            payload["context"] = dict(self.context)
        return payload


@dataclass
class ValidationReport:
    theme_name: str = ""
    issues: list[ValidationIssue] = field(default_factory=list)

    def add(
        self,
        severity: Severity,
        code: str,
        message: str,
        token: str | None = None,
        **context: Any,
    ) -> None:
        self.issues.append(
            ValidationIssue(
                severity=severity,
                code=code,
                message=message,
                token=token,
                context=context or None,
            )
        )

    @property
    def errors(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity is Severity.ERROR]

    @property
    def warnings(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity is Severity.WARNING]

    @property
    def infos(self) -> list[ValidationIssue]:
        return [issue for issue in self.issues if issue.severity is Severity.INFO]

    @property
    def ok(self) -> bool:
        return not self.errors

    def __bool__(self) -> bool:
        return self.ok

    def raise_for_errors(self) -> "ValidationReport":
        if self.errors:
            raise ThemeValidationError(self)
        return self

    def to_dict(self) -> dict[str, Any]:
        return {
            "theme": self.theme_name,
            "ok": self.ok,
            "errors": [issue.to_dict() for issue in self.errors],
            "warnings": [issue.to_dict() for issue in self.warnings],
            "infos": [issue.to_dict() for issue in self.infos],
        }

    def format(self) -> str:
        lines: list[str] = []
        for issue in self.issues:
            where = f" [{issue.token}]" if issue.token else ""
            lines.append(f"{issue.severity.value}: {issue.code}{where}: {issue.message}")
        if not lines:
            return f"{self.theme_name or 'theme'}: valid"
        return "\n".join(lines)


class ThemeValidationError(ValueError):
    """Raised when a theme has one or more validation errors."""

    def __init__(self, report: ValidationReport):
        self.report = report
        super().__init__(report.format())


@dataclass(frozen=True)
class ContrastRule:
    fg: str
    bg: str
    level: str  # "normal" (4.5:1) or "large" (3:1)
    severity: Severity
    rationale: str = ""


def contrast_rules() -> tuple[ContrastRule, ...]:
    """Canonical contrast requirements used by :func:`validate_theme`."""
    return (
        ContrastRule("text.primary", "bg.canvas", "normal", Severity.ERROR, "body text on canvas"),
        ContrastRule("text.primary", "bg.surface", "normal", Severity.ERROR, "body text on panels"),
        ContrastRule("text.primary", "bg.surface-raised", "normal", Severity.ERROR, "body text on raised panels"),
        ContrastRule("text.primary", "bg.elevated", "normal", Severity.ERROR, "body text on elevated surfaces"),
        ContrastRule("text.muted", "bg.surface", "normal", Severity.ERROR, "muted text on panels"),
        ContrastRule("text.muted", "bg.canvas", "normal", Severity.WARNING, "muted text on canvas"),
        ContrastRule("text.subtle", "bg.surface", "large", Severity.WARNING, "subtle text on panels"),
        ContrastRule("text.link", "bg.surface", "normal", Severity.WARNING, "links on panels"),
        ContrastRule("text.on-accent", "accent.default", "normal", Severity.ERROR, "label on accent fill"),
        ContrastRule("accent.contrast", "accent.default", "normal", Severity.ERROR, "accent foreground"),
        ContrastRule("code.text", "code.bg", "normal", Severity.ERROR, "code text"),
        ContrastRule("focus.ring", "bg.surface", "large", Severity.ERROR, "focus ring visibility"),
        ContrastRule("accent.default", "bg.canvas", "large", Severity.WARNING, "accent on canvas"),
        ContrastRule("info.default", "bg.surface", "large", Severity.WARNING, "info signal"),
        ContrastRule("success.default", "bg.surface", "large", Severity.WARNING, "success signal"),
        ContrastRule("warning.default", "bg.surface", "large", Severity.WARNING, "warning signal"),
        ContrastRule("danger.default", "bg.surface", "large", Severity.WARNING, "danger signal"),
    )


def contrast_ratio(
    foreground: Color | str,
    background: Color | str,
    canvas: Color | str | None = None,
) -> float:
    """Contrast ratio with alpha colours flattened over ``canvas``."""
    fg = Color.parse(foreground)
    bg = Color.parse(background)
    base = Color.parse(canvas) if canvas is not None else Color(0, 0, 0, 1.0)
    if bg.a < 1.0:
        bg = bg.flatten(base)
    if fg.a < 1.0:
        fg = fg.flatten(bg)
    return fg.contrast_ratio(bg)


def wcag_level(ratio: float, *, large: bool = False) -> str:
    """Return a short WCAG conformance label for a contrast ratio."""
    if ratio >= 7.0:
        return "AAA"
    if ratio >= 4.5:
        return "AA"
    if ratio >= 3.0 and large:
        return "AA-Large"
    return "Fail"


def _issue_key(code: str, token: str | None = None) -> tuple[str, str | None]:
    return (code, token)


def validate_theme(
    theme: Theme,
    *,
    min_contrast: float = 4.5,
    large_contrast: float = 3.0,
    check_quantized: bool = True,
    unknown_tokens: str = "warning",
) -> ValidationReport:
    """Validate a theme's metadata, completeness, palette and contrast.

    Parameters
    ----------
    min_contrast:
        Minimum ratio for normal text rules (WCAG AA = 4.5).
    large_contrast:
        Minimum ratio for large / non-text rules (WCAG AA large = 3.0).
    check_quantized:
        Also check 256-colour and 16-colour fallbacks for contrast loss.
    unknown_tokens:
        ``"warning"``, ``"error"`` or ``"ignore"`` for non-canonical tokens.
    """
    report = ValidationReport(theme_name=getattr(theme, "name", ""))
    if not isinstance(theme, Theme):
        raise TypeError("validate_theme expects a Theme instance")

    if not theme.name.strip():
        report.add(Severity.ERROR, "missing-name", "theme name must not be empty")
    if theme.mode not in ("dark", "light"):
        report.add(Severity.ERROR, "invalid-mode", f"invalid mode {theme.mode!r}")
    if not theme.tokens:
        report.add(Severity.ERROR, "empty-theme", "theme defines no colour tokens")

    for token in REQUIRED_TOKENS:
        if token not in theme.tokens:
            report.add(
                Severity.ERROR,
                "missing-token",
                f"required token {token!r} is missing",
                token=token,
            )

    for token, value in theme.tokens.items():
        if not isinstance(value, Color):
            report.add(
                Severity.ERROR,
                "invalid-color",
                f"token {token!r} is not a Color instance",
                token=token,
            )
            continue
        if token not in TOKEN_SPECS_BY_NAME:
            if unknown_tokens == "error":
                severity = Severity.ERROR
            elif unknown_tokens == "ignore":
                continue
            else:
                severity = Severity.WARNING
            report.add(
                severity,
                "unknown-token",
                f"token {token!r} is not part of the canonical vocabulary",
                token=token,
            )
        if value.a < 0.0 or value.a > 1.0:
            report.add(
                Severity.ERROR,
                "invalid-alpha",
                f"token {token!r} has alpha outside [0, 1]",
                token=token,
            )

    canvas = theme.tokens.get("bg.canvas")

    # Contrast checks on the truecolor palette.
    seen_rules: set[tuple[str, str]] = set()
    for rule in contrast_rules():
        pair = (rule.fg, rule.bg)
        if pair in seen_rules:
            continue
        seen_rules.add(pair)
        if rule.fg not in theme.tokens or rule.bg not in theme.tokens:
            continue
        if not isinstance(theme.tokens[rule.fg], Color) or not isinstance(
            theme.tokens[rule.bg], Color
        ):
            continue
        fg = theme.tokens[rule.fg]
        bg = theme.tokens[rule.bg]
        # Use canonical flattening through the theme helper.
        try:
            ratio = theme.contrast(rule.fg, rule.bg)
        except Exception:
            ratio = contrast_ratio(fg, bg, canvas)
        threshold = min_contrast if rule.level == "normal" else large_contrast
        if ratio + 1e-9 < threshold:
            report.add(
                rule.severity,
                "contrast",
                (
                    f"{rule.fg} on {rule.bg} has contrast {ratio:.2f}:1, "
                    f"below {threshold:.1f}:1 ({rule.rationale or rule.level})"
                ),
                token=rule.fg,
                background=rule.bg,
                ratio=round(ratio, 3),
                threshold=threshold,
                wcag=wcag_level(ratio, large=rule.level == "large"),
            )

    # Detect indistinguishable foreground/background pairs.
    for rule in contrast_rules():
        if rule.fg in theme.tokens and rule.bg in theme.tokens:
            if (
                isinstance(theme.tokens[rule.fg], Color)
                and isinstance(theme.tokens[rule.bg], Color)
                and theme.tokens[rule.fg].to_rgba() == theme.tokens[rule.bg].to_rgba()
            ):
                report.add(
                    Severity.ERROR,
                    "identical-colors",
                    f"{rule.fg} and {rule.bg} resolve to the same colour",
                    token=rule.fg,
                )

    # Fallback quantisation checks (256 / 16 colour terminals).
    if check_quantized:
        for mode in (ColorMode.ANSI256, ColorMode.ANSI16):
            quantised = theme.quantized_tokens(mode, flatten=True)
            for rule in contrast_rules():
                if rule.fg not in quantised or rule.bg not in quantised:
                    continue
                fg = quantised[rule.fg]
                bg = quantised[rule.bg]
                threshold = min_contrast if rule.level == "normal" else large_contrast
                if fg == bg:
                    if rule.severity is Severity.ERROR:
                        report.add(
                            Severity.ERROR,
                            "fallback-collapse",
                            (
                                f"{rule.fg} and {rule.bg} collapse to the same "
                                f"{mode.value}-colour palette entry {fg.to_hex()}"
                            ),
                            token=rule.fg,
                            mode=mode.value,
                            background=rule.bg,
                        )
                    continue
                fallback_ratio = fg.contrast_ratio(bg)
                if fallback_ratio + 1e-9 < threshold:
                    original_ratio = theme.contrast(rule.fg, rule.bg)
                    # Only warn when truecolor satisfies the rule; otherwise the
                    # base contrast issue above already covers it.
                    if original_ratio + 1e-9 >= threshold:
                        report.add(
                            Severity.WARNING,
                            "fallback-contrast",
                            (
                                f"{rule.fg} on {rule.bg} falls to {fallback_ratio:.2f}:1 "
                                f"in {mode.value}-colour mode (needs {threshold:.1f}:1)"
                            ),
                            token=rule.fg,
                            mode=mode.value,
                            background=rule.bg,
                            ratio=round(fallback_ratio, 3),
                            threshold=threshold,
                        )

    return report


def validate_theme_data(
    data: Mapping[str, Any],
    *,
    min_contrast: float = 4.5,
    large_contrast: float = 3.0,
) -> ValidationReport:
    """Validate raw theme-file data without requiring inheritance resolution."""
    if isinstance(data, Theme):
        return validate_theme(
            data, min_contrast=min_contrast, large_contrast=large_contrast
        )
    if not isinstance(data, Mapping):
        report = ValidationReport()
        report.add(
            Severity.ERROR,
            "invalid-schema",
            f"theme data must be a mapping, got {type(data).__name__}",
        )
        return report

    metadata_keys = {
        "name",
        "label",
        "title",
        "mode",
        "appearance",
        "description",
        "aliases",
        "alias",
        "extends",
        "base",
        "source",
        "version",
        "$schema",
        "schema",
    }
    if isinstance(data.get("theme"), Mapping):
        nested = dict(data["theme"])
        for key, value in data.items():
            if key != "theme":
                nested[key] = value
        data = nested
    raw_tokens = data.get("tokens")
    if raw_tokens is None:
        raw_tokens = data.get("colors")
    if raw_tokens is None:
        raw_tokens = data.get("palette")
    if raw_tokens is None:
        raw_tokens = {
            key: value for key, value in data.items() if key not in metadata_keys
        }

    name = str(data.get("name", data.get("id", "")) or "").strip()
    report = ValidationReport(theme_name=name)
    if not name:
        report.add(Severity.ERROR, "missing-name", "theme must define a 'name'")
    mode = str(data.get("mode", data.get("appearance", "dark"))).strip().lower()
    if mode not in ("dark", "light", "dim", "night", "bright", "day"):
        report.add(Severity.ERROR, "invalid-mode", f"invalid mode {mode!r}")

    if not isinstance(raw_tokens, Mapping):
        report.add(
            Severity.ERROR,
            "invalid-tokens",
            "theme 'tokens'/'colors' must be a mapping",
        )
        return report
    try:
        entries = extract_token_mapping(raw_tokens)
    except (TypeError, ValueError) as exc:
        report.add(Severity.ERROR, "invalid-tokens", str(exc))
        return report

    mapped: dict[str, Color] = {}
    for raw_name, raw_value in entries:
        key = canonical_token_name(raw_name)
        if key in mapped:
            report.add(
                Severity.WARNING,
                "duplicate-token",
                f"token {raw_name!r} maps to {key!r} more than once",
                token=key,
            )
        try:
            mapped[key] = Color.parse(raw_value)
        except (TypeError, ValueError) as exc:
            report.add(
                Severity.ERROR,
                "invalid-color",
                f"token {key!r} has invalid colour {raw_value!r}: {exc}",
                token=key,
            )

    for token in REQUIRED_TOKENS:
        if token not in mapped:
            report.add(
                Severity.ERROR,
                "missing-token",
                f"required token {token!r} is missing",
                token=token,
            )
    for token in mapped:
        if token not in TOKEN_SPECS_BY_NAME:
            report.add(
                Severity.WARNING,
                "unknown-token",
                f"token {token!r} is not part of the canonical vocabulary",
                token=token,
            )

    # If all required tokens are present we can also run contrast checks.
    if all(token in mapped for token in REQUIRED_TOKENS):
        try:
            theme = Theme(name=name or "unnamed", mode=mode, tokens=mapped)
            contrast_report = validate_theme(
                theme,
                min_contrast=min_contrast,
                large_contrast=large_contrast,
                check_quantized=False,
            )
            seen = {(issue.code, issue.token, issue.context and issue.context.get("background")) for issue in report.issues}
            for issue in contrast_report.issues:
                key = (issue.code, issue.token, issue.context and issue.context.get("background"))
                if key not in seen:
                    report.issues.append(issue)
        except ValueError as exc:
            report.add(Severity.ERROR, "invalid-theme", str(exc))
    return report


def assert_valid_theme(theme: Theme, **kwargs: Any) -> ValidationReport:
    report = validate_theme(theme, **kwargs)
    report.raise_for_errors()
    return report


__all__ = [
    "Severity",
    "ValidationIssue",
    "ValidationReport",
    "ThemeValidationError",
    "ContrastRule",
    "contrast_rules",
    "contrast_ratio",
    "wcag_level",
    "validate_theme",
    "validate_theme_data",
    "assert_valid_theme",
]

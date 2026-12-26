"""Theme validation: schema completeness, palette integrity and contrast.

Validation never mutates a theme.  :func:`validate_theme` returns a
:class:`ValidationReport`; :func:`assert_valid_theme` raises
:class:`ThemeValidationError` when any error-level issue is present.

Error-level rules enforce structural correctness and WCAG AA floors; warning-
level rules report misses against the QWAN design targets (12:1 primary,
6:1 muted, 3.5:1 subtle) and quantised fallback degradation.
"""

from __future__ import annotations

from collections.abc import Mapping
from dataclasses import dataclass, field
from enum import Enum
from typing import Any

from .color import Color, contrast_ratio, wcag_level
from .quantization import ColorTier, quantize_tokens
from .theme import Theme
from .tokens import (
    CANONICAL_TOKEN_SET,
    DEFAULT_DURATIONS_MS,
    REQUIRED_TOKENS,
    TOKEN_SPECS_BY_NAME,
    canonical_token_name,
)

__all__ = [
    "Severity",
    "ContrastRule",
    "ValidationIssue",
    "ValidationReport",
    "ThemeValidationError",
    "contrast_rules",
    "contrast_ratio",
    "wcag_level",
    "validate_theme",
    "validate_theme_data",
    "assert_valid_theme",
]


class Severity(str, Enum):
    ERROR = "error"
    WARNING = "warning"
    INFO = "info"


@dataclass(frozen=True)
class ContrastRule:
    """One foreground/background contrast requirement."""

    fg: str
    bg: str
    minimum: float
    severity: Severity
    rationale: str = ""
    target: float | None = None


def contrast_rules() -> tuple[ContrastRule, ...]:
    """Canonical contrast rules used by :func:`validate_theme`."""
    return (
        ContrastRule("text.primary", "bg.canvas", 4.5, Severity.ERROR, "body text on canvas", 12.0),
        ContrastRule(
            "text.primary", "bg.surface", 4.5, Severity.ERROR, "body text on panels", 12.0
        ),
        ContrastRule(
            "text.primary",
            "bg.surface-raised",
            4.5,
            Severity.ERROR,
            "body text on raised panels",
            12.0,
        ),
        ContrastRule(
            "text.primary",
            "bg.elevated",
            4.5,
            Severity.ERROR,
            "body text on elevated surfaces",
            12.0,
        ),
        ContrastRule("text.muted", "bg.surface", 4.5, Severity.ERROR, "muted text on panels", 6.0),
        ContrastRule("text.muted", "bg.canvas", 4.5, Severity.WARNING, "muted text on canvas", 6.0),
        ContrastRule(
            "text.subtle", "bg.surface", 3.0, Severity.WARNING, "subtle captions on panels", 3.5
        ),
        ContrastRule("text.link", "bg.surface", 3.0, Severity.WARNING, "links on panels", 4.5),
        ContrastRule(
            "text.on-accent",
            "accent.default",
            3.0,
            Severity.ERROR,
            "label on accent fill",
            4.5,
        ),
        ContrastRule(
            "accent.contrast",
            "accent.default",
            3.0,
            Severity.ERROR,
            "accent foreground",
            4.5,
        ),
        ContrastRule("code.text", "code.bg", 4.5, Severity.ERROR, "code text", 7.0),
        ContrastRule(
            "focus.ring", "bg.surface", 3.0, Severity.ERROR, "focus ring visibility", 3.0
        ),
        ContrastRule(
            "accent.default", "bg.canvas", 3.0, Severity.ERROR, "accent on canvas", 3.0
        ),
        ContrastRule("info.default", "bg.surface", 3.0, Severity.WARNING, "info signal", 4.5),
        ContrastRule(
            "success.default", "bg.surface", 3.0, Severity.WARNING, "success signal", 4.5
        ),
        ContrastRule(
            "warning.default", "bg.surface", 3.0, Severity.WARNING, "warning signal", 4.5
        ),
        ContrastRule(
            "danger.default", "bg.surface", 3.0, Severity.WARNING, "danger signal", 4.5
        ),
        ContrastRule("border.strong", "bg.surface", 2.0, Severity.WARNING, "strong borders", 3.0),
    )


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

    raise_for_status = raise_for_errors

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

    def __str__(self) -> str:
        return self.format()


class ThemeValidationError(ValueError):
    """Raised when a theme has one or more validation errors."""

    def __init__(self, report: ValidationReport):
        self.report = report
        super().__init__(report.format())


def _check_tokens(
    theme: Theme,
    report: ValidationReport,
    *,
    unknown_tokens: str,
) -> None:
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
        if token not in CANONICAL_TOKEN_SET:
            if unknown_tokens == "ignore":
                continue
            severity = Severity.ERROR if unknown_tokens == "error" else Severity.WARNING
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
    for token in theme.x256:
        if token not in CANONICAL_TOKEN_SET:
            report.add(
                Severity.WARNING,
                "unknown-fallback-token",
                f"x256 fallback for unknown token {token!r}",
                token=token,
            )
        index = theme.x256[token]
        if isinstance(index, bool) or not isinstance(index, int) or not (-1 <= index <= 255):
            report.add(
                Severity.ERROR,
                "invalid-x256-fallback",
                f"x256 fallback {index!r} out of range 0..255",
                token=token,
            )
    for token in theme.ansi16:
        if token not in CANONICAL_TOKEN_SET:
            report.add(
                Severity.WARNING,
                "unknown-fallback-token",
                f"ansi16 fallback for unknown token {token!r}",
                token=token,
            )
        index = theme.ansi16[token]
        if isinstance(index, bool) or not isinstance(index, int) or not (-1 <= index <= 15):
            report.add(
                Severity.ERROR,
                "invalid-ansi16-fallback",
                f"ansi16 fallback {index!r} out of range -1..15",
                token=token,
            )


def _check_contrast(theme: Theme, report: ValidationReport) -> None:
    seen: set[tuple[str, str]] = set()
    for rule in contrast_rules():
        pair = (rule.fg, rule.bg)
        if pair in seen:
            continue
        seen.add(pair)
        if rule.fg not in theme.tokens or rule.bg not in theme.tokens:
            continue
        if not isinstance(theme.tokens[rule.fg], Color) or not isinstance(
            theme.tokens[rule.bg], Color
        ):
            continue
        try:
            ratio = theme.contrast(rule.fg, rule.bg)
        except Exception:
            ratio = contrast_ratio(theme.tokens[rule.fg], theme.tokens[rule.bg])
        ratio = round(ratio, 3)
        if ratio + 1e-9 < rule.minimum:
            report.add(
                rule.severity,
                "contrast",
                f"{rule.fg} on {rule.bg} is {ratio:.2f}:1 "
                f"(minimum {rule.minimum:.1f}:1; {rule.rationale})",
                token=rule.fg,
                foreground=rule.fg,
                background=rule.bg,
                ratio=ratio,
                minimum=rule.minimum,
            )
        elif rule.target is not None and ratio + 1e-9 < rule.target:
            report.add(
                Severity.WARNING,
                "contrast-target",
                f"{rule.fg} on {rule.bg} is {ratio:.2f}:1 "
                f"(design target {rule.target:.1f}:1; {rule.rationale})",
                token=rule.fg,
                foreground=rule.fg,
                background=rule.bg,
                ratio=ratio,
                target=rule.target,
            )


def _check_fallbacks(theme: Theme, report: ValidationReport) -> None:
    """Check that quantised text/background pairs retain legibility."""
    if theme.monochrome:
        return
    for tier in (ColorTier.ANSI256, ColorTier.ANSI16):
        try:
            quantised = quantize_tokens(
                theme.tokens,
                tier,
                background=theme.tokens.get("bg.canvas"),
                x256=theme.x256,
                ansi16=theme.ansi16,
            )
        except Exception as exc:  # pragma: no cover - defensive
            report.add(Severity.WARNING, "fallback-quantize", f"could not quantise for {tier.value}: {exc}")
            continue
        for fg, bg, minimum in (
            ("text.primary", "bg.surface", 3.0),
            ("text.muted", "bg.surface", 2.0),
            ("text.on-accent", "accent.default", 2.0),
        ):
            if fg not in quantised or bg not in quantised:
                continue
            ratio = round(quantised[fg].contrast_ratio(quantised[bg]), 3)
            if ratio + 1e-9 < minimum:
                report.add(
                    Severity.WARNING,
                    "fallback-contrast",
                    f"{tier.value}-colour fallback: {fg} on {bg} is {ratio:.2f}:1 "
                    f"(minimum {minimum:.1f}:1)",
                    token=fg,
                    tier=tier.value,
                    ratio=ratio,
                    minimum=minimum,
                )


def _check_glyphs_motion_gradients(theme: Theme, report: ValidationReport) -> None:
    for key, value in theme.glyphs.unicode.items():
        if not isinstance(value, str) or not value:
            report.add(
                Severity.WARNING,
                "empty-glyph",
                f"unicode glyph {key!r} is empty",
                token=None,
            )
    for key, value in theme.glyphs.ascii.items():
        if not isinstance(value, str) or not value:
            report.add(
                Severity.WARNING,
                "empty-glyph",
                f"ASCII glyph {key!r} is empty",
                token=None,
            )
    for key in ("instant", "fast", "base", "slow", "slower"):
        if key not in theme.durations_ms:
            report.add(
                Severity.WARNING,
                "missing-duration",
                f"motion duration {key!r} is missing",
            )
    for key, value in theme.durations_ms.items():
        if isinstance(value, bool) or not isinstance(value, (int, float)) or value < 0:
            report.add(
                Severity.ERROR,
                "invalid-duration",
                f"duration {key!r} must be a non-negative number, got {value!r}",
            )
    for name, gradient in theme.gradients.items():
        if len(gradient.stops) < 2:
            report.add(
                Severity.WARNING,
                "short-gradient",
                f"gradient {name!r} has fewer than two stops",
            )
        if theme.monochrome:
            report.add(
                Severity.WARNING,
                "mono-gradient",
                f"monochrome theme should not define gradient {name!r}",
            )
    if theme.gradients and theme.mode == "light":
        report.add(
            Severity.INFO,
            "light-gradient",
            "light themes render gradients as solid accent by convention",
        )
    if theme.monochrome and theme.mode == "light":
        report.add(
            Severity.WARNING,
            "mono-mode",
            "monochrome themes report mode 'dark' for colour-scheme purposes",
        )


def validate_theme(
    theme: Theme,
    *,
    min_contrast: float | None = None,
    large_contrast: float | None = None,
    check_quantized: bool = True,
    unknown_tokens: str = "warning",
    detailed: bool = False,
) -> ValidationReport:
    """Validate a complete theme.

    ``min_contrast`` and ``large_contrast`` are accepted for API familiarity
    with the shared design-token validators; contrast thresholds are defined
    per rule in :func:`contrast_rules`.  Pass ``min_contrast`` to override the
    error floor for body-text rules.
    """
    if not isinstance(theme, Theme):
        raise TypeError("validate_theme expects a Theme instance")
    if unknown_tokens not in ("warning", "error", "ignore"):
        raise ValueError(f"invalid unknown_tokens policy: {unknown_tokens!r}")
    report = ValidationReport(theme_name=theme.name)
    if not isinstance(theme.name, str) or not theme.name.strip():
        report.add(Severity.ERROR, "missing-name", "theme name must not be empty")
    if theme.mode not in ("dark", "light"):
        report.add(Severity.ERROR, "invalid-mode", f"invalid mode {theme.mode!r}")
    if not isinstance(theme.label, str) or not theme.label.strip():
        report.add(Severity.WARNING, "missing-label", "theme label is empty")
    if theme.source is not None and not isinstance(theme.source, str):
        report.add(Severity.WARNING, "invalid-source", "theme source must be a string or None")
    for alias in theme.aliases:
        if not str(alias).strip():
            report.add(Severity.WARNING, "empty-alias", "theme has an empty alias")
    _check_tokens(theme, report, unknown_tokens=unknown_tokens)
    _check_contrast(theme, report)
    if check_quantized:
        _check_fallbacks(theme, report)
    _check_glyphs_motion_gradients(theme, report)
    # Optional caller-supplied floor override (useful for stricter QA).
    if min_contrast is not None:
        for rule in contrast_rules():
            if rule.severity is not Severity.ERROR:
                continue
            if rule.fg not in theme.tokens or rule.bg not in theme.tokens:
                continue
            ratio = round(theme.contrast(rule.fg, rule.bg), 3)
            floor = float(min_contrast) if rule.minimum < 4.0 else max(float(min_contrast), rule.minimum)
            if ratio + 1e-9 < floor:
                report.add(
                    Severity.ERROR if rule.minimum >= 4.5 else Severity.WARNING,
                    "contrast-override",
                    f"{rule.fg} on {rule.bg} is {ratio:.2f}:1 (floor {floor:.1f}:1)",
                    token=rule.fg,
                    ratio=ratio,
                    minimum=floor,
                )
    if not detailed:
        # Reports are always complete; the flag is accepted for callers that
        # request extra context without changing the issue set.
        pass
    return report


def validate_theme_data(data: Any, **kwargs: Any) -> ValidationReport:
    """Validate raw theme data by parsing it first."""
    if isinstance(data, Theme):
        return validate_theme(data, **kwargs)
    from .loader import parse_theme_data

    return validate_theme(parse_theme_data(data), **kwargs)


def assert_valid_theme(theme: Theme, **kwargs: Any) -> Theme:
    """Validate and return ``theme``; raise on error-level issues."""
    validate_theme(theme, **kwargs).raise_for_errors()
    return theme

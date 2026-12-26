"""Theme preview snapshots and human-readable terminal previews."""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any

from .color import Color, contrast_ratio
from .quantization import ColorTier, paint, quantize_color, quantize_tokens
from .theme import Gradient, Theme
from .tokens import TOKEN_GROUPS, TOKEN_SPECS_BY_NAME, canonical_token_name

__all__ = [
    "PreviewSnapshot",
    "preview_snapshot",
    "render_preview_text",
    "render_preview_rich",
]

_PREVIEW_SAMPLES: tuple[dict[str, Any], ...] = (
    {
        "key": "primary",
        "label": "Primary text on panel",
        "text": "The quick brown fox jumps over the lazy dog",
        "fg_token": "text.primary",
        "bg_token": "bg.surface",
        "attrs": (),
    },
    {
        "key": "muted",
        "label": "Muted secondary text",
        "text": "Supporting metadata and helper copy",
        "fg_token": "text.muted",
        "bg_token": "bg.surface",
        "attrs": (),
    },
    {
        "key": "accent",
        "label": "Primary action / on-accent",
        "text": "Run retrieval",
        "fg_token": "text.on-accent",
        "bg_token": "accent.default",
        "attrs": ("bold",),
    },
    {
        "key": "link",
        "label": "Link text",
        "text": "docs/qwan-themes",
        "fg_token": "text.link",
        "bg_token": "bg.canvas",
        "attrs": ("underline",),
    },
    {
        "key": "success",
        "label": "Success signal",
        "text": "Index synced",
        "fg_token": "success.default",
        "bg_token": "bg.surface",
        "attrs": (),
    },
    {
        "key": "warning",
        "label": "Warning signal",
        "text": "Low disk space",
        "fg_token": "warning.default",
        "bg_token": "bg.surface",
        "attrs": (),
    },
    {
        "key": "danger",
        "label": "Danger signal",
        "text": "Connection failed",
        "fg_token": "danger.default",
        "bg_token": "bg.surface",
        "attrs": (),
    },
    {
        "key": "code",
        "label": "Code block sample",
        "text": "def search(query: str) -> list[Result]: ...",
        "fg_token": "code.text",
        "bg_token": "code.bg",
        "attrs": (),
    },
)


@dataclass
class PreviewSnapshot:
    """JSON-friendly snapshot of how a theme renders at a colour tier."""

    theme_name: str
    label: str = ""
    mode: str = "dark"
    tier: str = ColorTier.TRUECOLOR.value
    monochrome: bool = False
    ascii_only: bool = False
    reduced_motion: bool = False
    width: int = 72
    swatches: list[dict[str, Any]] = field(default_factory=list)
    contrast_checks: list[dict[str, Any]] = field(default_factory=list)
    samples: list[dict[str, Any]] = field(default_factory=list)
    glyphs: dict[str, str] = field(default_factory=dict)
    durations: dict[str, int] = field(default_factory=dict)
    gradients: dict[str, Any] = field(default_factory=dict)
    validation: dict[str, Any] = field(default_factory=dict)

    @property
    def name(self) -> str:
        return self.theme_name

    @property
    def ok(self) -> bool:
        return bool(self.validation.get("ok", True))

    @property
    def contrast(self) -> list[dict[str, Any]]:
        return self.contrast_checks

    @property
    def lines(self) -> list[str]:
        text = render_preview_text_from_snapshot(self)
        return text.splitlines()

    def to_dict(self) -> dict[str, Any]:
        return {
            "theme": self.theme_name,
            "label": self.label,
            "mode": self.mode,
            "tier": self.tier,
            "monochrome": self.monochrome,
            "ascii_only": self.ascii_only,
            "reduced_motion": self.reduced_motion,
            "width": self.width,
            "ok": self.ok,
            "validation": self.validation,
            "swatches": [dict(item) for item in self.swatches],
            "contrast_checks": [dict(item) for item in self.contrast_checks],
            "samples": [dict(item) for item in self.samples],
            "glyphs": dict(self.glyphs),
            "durations": dict(self.durations),
            "gradients": dict(self.gradients),
        }

    def to_json(self, *, indent: int = 2) -> str:
        return json.dumps(self.to_dict(), indent=indent, sort_keys=False)

    def render(self, *, ansi: bool = False) -> str:
        return render_preview_text_from_snapshot(self, ansi=ansi)


def _effective_tier(theme: Theme, tier: ColorTier | str) -> ColorTier:
    resolved = ColorTier.parse(tier)
    if theme.monochrome:
        return ColorTier.MONO
    return resolved


def _sample_gradient(
    gradient: Gradient,
    tier: ColorTier,
    background: Color | None,
    *,
    steps: int = 7,
) -> list[str]:
    output: list[str] = []
    for index in range(steps):
        position = index / (steps - 1) if steps > 1 else 0.0
        color = gradient.sample(position)
        if tier is not ColorTier.TRUECOLOR:
            color = quantize_color(
                color,
                tier,
                background=background,
                flatten=True,
                monochrome=tier is ColorTier.MONO,
            )
        output.append(color.to_hex())
    return output


def preview_snapshot(
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    ascii_only: bool = False,
    reduced_motion: bool = False,
    width: int = 72,
    ansi: bool = False,
) -> PreviewSnapshot:
    """Build a :class:`PreviewSnapshot` for ``theme`` at ``tier``."""
    if not isinstance(theme, Theme):
        raise TypeError("preview_snapshot expects a Theme instance")
    resolved = _effective_tier(theme, tier)
    background = theme.tokens.get("bg.canvas")
    quantized = quantize_tokens(
        theme.tokens,
        resolved,
        background=background,
        flatten=resolved is not ColorTier.TRUECOLOR,
        x256=theme.x256,
        ansi16=theme.ansi16,
        monochrome=resolved is ColorTier.MONO,
    )

    swatches: list[dict[str, Any]] = []
    for token, color in theme.tokens.items():
        spec = TOKEN_SPECS_BY_NAME.get(token)
        group = spec.group if spec is not None else "custom"
        qcolor = quantized.get(token, color)
        ratio = 0.0
        if background is not None:
            fg = color.flatten(background) if color.a < 1.0 else color
            bg = (
                background.flatten(Color(0, 0, 0, 1.0))
                if background.a < 1.0
                else background
            )
            ratio = round(fg.contrast_ratio(bg), 2)
        entry: dict[str, Any] = {
            "token": token,
            "group": group,
            "hex": color.to_hex(),
            "css": color.to_css(alpha=True),
            "quantized": qcolor.to_hex(),
            "contrast_on_canvas": ratio,
        }
        if token in theme.x256:
            entry["x256"] = theme.x256[token]
        if token in theme.ansi16:
            entry["ansi16"] = theme.ansi16[token]
        swatches.append(entry)

    contrast_checks: list[dict[str, Any]] = []
    try:
        from .validation import contrast_rules
    except Exception:
        contrast_rules = None  # type: ignore[assignment]
    if contrast_rules is not None:
        for rule in contrast_rules():
            if rule.fg not in quantized or rule.bg not in quantized:
                continue
            fg_color = quantized[rule.fg]
            bg_color = quantized[rule.bg]
            if bg_color.a < 1.0:
                bg_color = bg_color.flatten(background or Color(0, 0, 0, 1.0))
            if fg_color.a < 1.0:
                fg_color = fg_color.flatten(bg_color)
            ratio = round(fg_color.contrast_ratio(bg_color), 2)
            contrast_checks.append(
                {
                    "foreground": rule.fg,
                    "background": rule.bg,
                    "ratio": ratio,
                    "minimum": rule.minimum,
                    "target": rule.target,
                    "severity": rule.severity.value,
                    "passed": ratio + 1e-9 >= rule.minimum,
                    "meets_target": (
                        True if rule.target is None else ratio + 1e-9 >= rule.target
                    ),
                    "rationale": rule.rationale,
                }
            )

    samples: list[dict[str, Any]] = []
    for spec in _PREVIEW_SAMPLES:
        fg_token = spec["fg_token"]
        bg_token = spec["bg_token"]
        if fg_token not in quantized or bg_token not in quantized:
            continue
        fg_raw = quantized[fg_token]
        bg_raw = quantized[bg_token]
        samples.append(
            {
                "key": spec["key"],
                "label": spec["label"],
                "text": spec["text"],
                "foreground_token": fg_token,
                "background_token": bg_token,
                "foreground": fg_raw.to_hex(),
                "background": bg_raw.to_hex(),
                "attrs": list(spec["attrs"]),
            }
        )

    glyphs: dict[str, str] = {}
    source = theme.glyphs.ascii if ascii_only else theme.glyphs.unicode
    fallback = theme.glyphs.unicode
    for key in sorted(set(theme.glyphs.unicode) | set(theme.glyphs.ascii)):
        value = source.get(key)
        if not value:
            value = fallback.get(key, "")
        glyphs[str(key)] = value

    durations: dict[str, int] = {}
    for key, value in theme.durations_ms.items():
        durations[str(key)] = theme.duration(str(key), reduced_motion=reduced_motion)

    gradients: dict[str, Any] = {}
    for name, gradient in theme.gradients.items():
        gradients[name] = {
            "direction": gradient.direction,
            "stops": [stop.to_hex() for stop in gradient.stops],
            "samples": _sample_gradient(gradient, resolved, background),
        }

    validation_payload: dict[str, Any] = {}
    try:
        from .validation import validate_theme

        report = validate_theme(theme, check_quantized=False)
        validation_payload = {
            "ok": report.ok,
            "errors": [issue.to_dict() for issue in report.errors],
            "warnings": [issue.to_dict() for issue in report.warnings],
        }
    except Exception as exc:  # pragma: no cover - defensive only
        validation_payload = {"ok": False, "errors": [{"message": str(exc)}], "warnings": []}

    return PreviewSnapshot(
        theme_name=theme.name,
        label=theme.label,
        mode=theme.mode,
        tier=resolved.value,
        monochrome=bool(theme.monochrome),
        ascii_only=bool(ascii_only),
        reduced_motion=bool(reduced_motion),
        width=max(20, int(width)),
        swatches=swatches,
        contrast_checks=contrast_checks,
        samples=samples,
        glyphs=glyphs,
        durations=durations,
        gradients=gradients,
        validation=validation_payload,
    )


def _truncate(text: str, width: int) -> str:
    if width <= 0 or len(text) <= width:
        return text
    if width <= 3:
        return text[:width]
    return text[: width - 3] + "..."


def _snapshot_to_lines(
    snapshot: PreviewSnapshot, *, ansi: bool = False
) -> list[str]:
    width = max(20, int(snapshot.width or 72))
    tier = ColorTier.parse(snapshot.tier)
    lines: list[str] = []
    lines.append(f"Theme: {snapshot.theme_name} ({snapshot.label})")
    lines.append(
        f"Mode: {snapshot.mode} | Tier: {snapshot.tier} | "
        f"Monochrome: {snapshot.monochrome} | ASCII: {snapshot.ascii_only} | "
        f"Reduced motion: {snapshot.reduced_motion}"
    )
    lines.append("-" * min(width, 72))
    lines.append("Swatches")
    for swatch in snapshot.swatches:
        token = str(swatch.get("token", ""))
        group = str(swatch.get("group", ""))
        css = str(swatch.get("css", swatch.get("hex", "")))
        quantized = str(swatch.get("quantized", ""))
        extra = f" -> {quantized}" if quantized and quantized != swatch.get("hex") else ""
        lines.append(f"  {token:<28} {group:<10} {css}{extra}")
    if snapshot.contrast_checks:
        lines.append("Contrast checks")
        for check in snapshot.contrast_checks:
            status = "PASS" if check.get("passed") else "FAIL"
            lines.append(
                f"  [{status}] {check.get('foreground')} on {check.get('background')}: "
                f"{check.get('ratio')}:1 (min {check.get('minimum')}:1)"
            )
    if snapshot.samples:
        lines.append("Samples")
        for sample in snapshot.samples:
            label = str(sample.get("label", sample.get("key", "")))
            text = _truncate(str(sample.get("text", "")), max(10, width - 24))
            payload = f"  {label:<26} {text}"
            if ansi:
                fg = Color.parse(str(sample.get("foreground", "#000000")))
                bg = Color.parse(str(sample.get("background", "#000000")))
                payload = "  " + paint(
                    f"{label:<26} {text}",
                    fg=fg,
                    bg=bg,
                    tier=tier,
                    attrs=sample.get("attrs") or (),
                )
            lines.append(payload)
    if snapshot.gradients:
        lines.append("Gradients")
        for name, data in snapshot.gradients.items():
            samples = data.get("samples", []) if isinstance(data, dict) else []
            lines.append(f"  {name}: {data.get('direction', 'horizontal')} {' '.join(samples)}")
    if snapshot.glyphs:
        lines.append("Glyphs")
        glyph_pairs = [
            f"{key}={value}" for key, value in list(snapshot.glyphs.items())[:12]
        ]
        lines.append("  " + " ".join(glyph_pairs))
    if snapshot.durations:
        lines.append("Motion (ms)")
        motion_pairs = [
            f"{key}={value}" for key, value in list(snapshot.durations.items())[:12]
        ]
        lines.append("  " + " ".join(motion_pairs))
    lines.append("-" * min(width, 72))
    return lines


def render_preview_text_from_snapshot(
    snapshot: PreviewSnapshot, *, ansi: bool = False
) -> str:
    return "\n".join(_snapshot_to_lines(snapshot, ansi=ansi))


def render_preview_text(
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    ascii_only: bool = False,
    reduced_motion: bool = False,
    width: int = 72,
    ansi: bool = False,
) -> str:
    """Render a plain (or ANSI-coloured) theme preview as text."""
    snapshot = preview_snapshot(
        theme,
        tier=tier,
        ascii_only=ascii_only,
        reduced_motion=reduced_motion,
        width=width,
        ansi=ansi,
    )
    return render_preview_text_from_snapshot(snapshot, ansi=ansi)


def render_preview_rich(
    theme: Theme,
    *,
    tier: ColorTier | str = ColorTier.TRUECOLOR,
    ascii_only: bool = False,
    reduced_motion: bool = False,
    width: int = 72,
) -> Any:
    """Return a Rich renderable preview, or plain text when Rich is unavailable."""
    plain = render_preview_text(
        theme,
        tier=tier,
        ascii_only=ascii_only,
        reduced_motion=reduced_motion,
        width=width,
    )
    try:
        from rich.text import Text
    except Exception:
        return plain
    try:
        return Text(plain)
    except Exception:
        return plain

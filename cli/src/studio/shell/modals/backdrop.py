"""Best-effort modal backdrop treatment across colour tiers.

Terminal cells cannot alpha-composite a live canvas.  Studio therefore treats
the backdrop as a semantic contract:

* Truecolor / 256-color: draw a scrim using ``surface.overlay`` (74% in the
  truecolor palette; curated 256 fallback) and keep the modal frame on
  ``surface.elevated`` with ``border.strong``.
* 16-color: do not rely on translucency; keep the background visible and
  emphasize the centered modal frame with bold border styling.
* Monochrome / plain: no colour at all; the frame itself and a blank-cell mask
  (optional, on request) carry the separation.  Body text inside the modal is
  never dimmed.

The module only names semantic tokens; it never embeds hex colours.
"""

from __future__ import annotations

from dataclasses import dataclass
from enum import Enum
from typing import Any, Iterable, Optional, Sequence

from .models import BackdropMode


class RenderTier(str, Enum):
    """Output capability used by fallback renderers."""

    TRUECOLOR = "truecolor"
    ANSI256 = "ansi256"
    ANSI16 = "ansi16"
    MONO = "mono"
    PLAIN = "plain"

    @classmethod
    def parse(cls, value: Any) -> "RenderTier":
        if isinstance(value, cls):
            return value
        text = str(value or "").strip().lower()
        aliases = {
            "truecolor": cls.TRUECOLOR,
            "true": cls.TRUECOLOR,
            "24bit": cls.TRUECOLOR,
            "256": cls.ANSI256,
            "ansi256": cls.ANSI256,
            "16": cls.ANSI16,
            "ansi16": cls.ANSI16,
            "color": cls.ANSI16,
            "mono": cls.MONO,
            "monochrome": cls.MONO,
            "none": cls.MONO,
            "no_color": cls.MONO,
            "no-color": cls.MONO,
            "plain": cls.PLAIN,
            "ascii": cls.PLAIN,
        }
        return aliases.get(text, cls.PLAIN)

    @property
    def uses_color(self) -> bool:
        return self in {RenderTier.TRUECOLOR, RenderTier.ANSI256, RenderTier.ANSI16}

    @property
    def uses_alpha(self) -> bool:
        return self in {RenderTier.TRUECOLOR, RenderTier.ANSI256}


@dataclass(frozen=True)
class BackdropSpec:
    """Declarative backdrop request for one overlay."""

    mode: BackdropMode = BackdropMode.SCRIM
    token: str = "surface.overlay"
    fallback_token: str = "border.strong"
    alpha: float = 0.74
    block_input: bool = True
    label: str = "Dialog open"
    mask_outside: bool = False

    def __post_init__(self) -> None:
        if isinstance(self.mode, str) and not isinstance(self.mode, BackdropMode):
            object.__setattr__(self, "mode", BackdropMode(self.mode))
        object.__setattr__(self, "token", str(self.token or "surface.overlay"))
        object.__setattr__(self, "fallback_token", str(self.fallback_token or "border.strong"))
        alpha = float(self.alpha)
        object.__setattr__(self, "alpha", max(0.0, min(1.0, alpha)))
        object.__setattr__(self, "label", str(self.label or "Dialog open"))

    @property
    def is_modal(self) -> bool:
        return self.mode in {BackdropMode.SCRIM, BackdropMode.DIM}


@dataclass(frozen=True)
class BackdropTreatment:
    """Resolved, tier-aware backdrop plan consumed by renderers."""

    tier: RenderTier
    mode: BackdropMode
    token: str
    use_scrim: bool
    use_border_emphasis: bool
    blank_outside: bool
    input_blocked: bool
    attributes: tuple[str, ...] = ()
    scrim_alpha: float = 0.0
    label: str = "Dialog open"
    note: str = ""

    @property
    def border_token(self) -> str:
        return "border.danger" if self.mode is BackdropMode.BLOCK else "border.strong"

    @property
    def body_token(self) -> str:
        return "surface.elevated"

    def as_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier.value,
            "mode": self.mode.value,
            "token": self.token,
            "use_scrim": self.use_scrim,
            "use_border_emphasis": self.use_border_emphasis,
            "blank_outside": self.blank_outside,
            "input_blocked": self.input_blocked,
            "attributes": list(self.attributes),
            "scrim_alpha": self.scrim_alpha,
            "label": self.label,
            "note": self.note,
        }


def resolve_backdrop(
    spec: Optional[BackdropSpec] = None,
    *,
    tier: Any = RenderTier.ANSI16,
    ascii_mode: bool = False,
    reduced_motion: bool = False,
    focus_trapped: bool = True,
) -> BackdropTreatment:
    """Resolve a backdrop request for the active renderer tier."""

    request = spec or BackdropSpec()
    resolved_tier = RenderTier.parse(tier)
    blocked = bool(request.block_input or focus_trapped)
    if request.mode is BackdropMode.NONE:
        return BackdropTreatment(
            tier=resolved_tier,
            mode=request.mode,
            token="none",
            use_scrim=False,
            use_border_emphasis=False,
            blank_outside=False,
            input_blocked=False,
            attributes=(),
            label=request.label,
            note="No backdrop; background remains interactive.",
        )
    if resolved_tier is RenderTier.TRUECOLOR:
        attrs: tuple[str, ...] = (
            f"bg={request.token}",
            f"alpha={request.alpha:.2f}",
            "focus=trapped" if focus_trapped else "focus=free",
        )
        if reduced_motion:
            attrs += ("motion=none",)
        return BackdropTreatment(
            tier=resolved_tier,
            mode=request.mode,
            token=request.token,
            use_scrim=True,
            use_border_emphasis=True,
            blank_outside=request.mask_outside,
            input_blocked=blocked,
            attributes=attrs,
            scrim_alpha=request.alpha,
            label=request.label,
            note="Truecolor scrim at 74% with elevated modal frame.",
        )
    if resolved_tier is RenderTier.ANSI256:
        attrs = (f"bg={request.token}", "x256=232", "focus=trapped" if focus_trapped else "focus=free")
        if reduced_motion:
            attrs += ("motion=none",)
        return BackdropTreatment(
            tier=resolved_tier,
            mode=request.mode,
            token=request.token,
            use_scrim=True,
            use_border_emphasis=True,
            blank_outside=request.mask_outside,
            input_blocked=blocked,
            attributes=attrs,
            scrim_alpha=request.alpha,
            label=request.label,
            note="256-color scrim via the curated overlay index.",
        )
    if resolved_tier is RenderTier.ANSI16:
        attrs = ("bold", "fg=border.strong", "bg=default")
        if ascii_mode:
            attrs += ("glyph=ascii",)
        return BackdropTreatment(
            tier=resolved_tier,
            mode=request.mode,
            token=request.fallback_token,
            use_scrim=False,
            use_border_emphasis=True,
            blank_outside=request.mask_outside,
            input_blocked=blocked,
            attributes=attrs,
            scrim_alpha=0.0,
            label=request.label,
            note="16-color fallback: background stays visible; centered modal border is bold.",
        )
    # Mono and plain tiers
    attrs = ("bold", "reverse") if resolved_tier is RenderTier.MONO else ()
    if ascii_mode:
        attrs += ("glyph=ascii",)
    return BackdropTreatment(
        tier=resolved_tier,
        mode=request.mode,
        token=request.fallback_token,
        use_scrim=False,
        use_border_emphasis=True,
        blank_outside=request.mask_outside,
        input_blocked=blocked,
        attributes=attrs,
        scrim_alpha=0.0,
        label=request.label,
        note="Plain fallback: no color codes; modal frame and optional blank mask separate the surface.",
    )


def scrim_cells(width: int, height: int, content_rect: Any) -> Iterable[tuple[int, int]]:
    """Yield ``(x, y)`` cells outside *content_rect* (row-major)."""

    cols = max(0, int(width))
    rows = max(0, int(height))
    x0 = max(0, int(getattr(content_rect, "x", 0)))
    y0 = max(0, int(getattr(content_rect, "y", 0)))
    right = min(cols, x0 + max(0, int(getattr(content_rect, "width", 0))))
    bottom = min(rows, y0 + max(0, int(getattr(content_rect, "height", 0))))
    for y in range(rows):
        if y0 <= y < bottom:
            for x in range(0, min(x0, cols)):
                yield (x, y)
            for x in range(max(0, right), cols):
                yield (x, y)
        else:
            for x in range(cols):
                yield (x, y)


def scrim_spans(width: int, height: int, content_rect: Any) -> tuple[tuple[int, tuple[tuple[int, int], ...]], ...]:
    """Return per-row ``(y, ((x, length), ...))`` spans outside *content_rect*."""

    cols = max(0, int(width))
    rows = max(0, int(height))
    x0 = max(0, min(cols, int(getattr(content_rect, "x", 0))))
    y0 = max(0, min(rows, int(getattr(content_rect, "y", 0))))
    right = max(x0, min(cols, x0 + max(0, int(getattr(content_rect, "width", 0)))))
    bottom = max(y0, min(rows, y0 + max(0, int(getattr(content_rect, "height", 0)))))
    result: list[tuple[int, tuple[tuple[int, int], ...]]] = []
    for y in range(rows):
        spans: list[tuple[int, int]] = []
        if y0 <= y < bottom:
            if x0 > 0:
                spans.append((0, x0))
            if right < cols:
                spans.append((right, cols - right))
        elif cols > 0:
            spans.append((0, cols))
        result.append((y, tuple(spans)))
    return tuple(result)


def _cell_width(text: str) -> int:
    return len(text)


def apply_backdrop_rows(
    rows: Sequence[str],
    content_rect: Any,
    treatment: BackdropTreatment,
    *,
    width: Optional[int] = None,
    mask_fill: str = " ",
) -> list[str]:
    """Best-effort row transform for plain/ASCII backdrops.

    Color-capable renderers style the scrim cells separately (see
    :func:`scrim_spans`) and keep these rows intact.  When ``blank_outside`` is
    requested (plain/ASCII capture), cells outside the content rectangle are
    replaced with ``mask_fill`` while preserving exact display widths.
    """

    result = list(rows)
    if not treatment.blank_outside:
        return result
    cols = int(width) if width is not None else max((_cell_width(row) for row in result), default=0)
    x0 = max(0, int(getattr(content_rect, "x", 0)))
    y0 = max(0, int(getattr(content_rect, "y", 0)))
    right = max(x0, min(cols, x0 + max(0, int(getattr(content_rect, "width", 0)))))
    bottom = max(y0, min(len(result), y0 + max(0, int(getattr(content_rect, "height", 0)))))
    fill = mask_fill[0] if mask_fill else " "
    for y in range(len(result)):
        row = result[y]
        padded = row + fill * max(0, cols - _cell_width(row))
        if y0 <= y < bottom:
            masked = fill * min(x0, cols) + padded[x0:right] + fill * max(0, cols - right)
        else:
            masked = fill * cols
        result[y] = masked
    return result


__all__ = [
    "BackdropSpec",
    "BackdropTreatment",
    "RenderTier",
    "apply_backdrop_rows",
    "resolve_backdrop",
    "scrim_cells",
    "scrim_spans",
]

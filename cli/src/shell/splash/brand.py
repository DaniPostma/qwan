"""QWAN brand banner: gradient wordmark, tagline, version chip, build info.

Provides both:

* Rich ``Text`` builders used by the Textual screen and Rich renderer.
* Raw ANSI string builders for callers that do not want Rich objects.

All colour modes (truecolor, 256-colour, 16-colour, monochrome) and ASCII
fallbacks are supported here.
"""

from __future__ import annotations

from typing import Iterable

from .config import BuildInfo, ColorDepth, SplashConfig
from .motion import MotionSettings
from .palette import (
    ANSI16_NAMES,
    RGB,
    SplashPalette,
    ansi_fg,
    ansi_reset,
    gradient_rgb_at,
    gradient_rgb_sequence,
    parse_color,
    rgb_to_ansi16_name,
    rgb_to_ansi256,
    rgb_to_hex,
)

try:  # Rich is a required dependency of the CLI; keep imports guarded so the
    # pure-data helpers (compact_wordmark, build_chip_text) remain importable.
    from rich.text import Text
except Exception:  # pragma: no cover - only when Rich is unavailable
    Text = None  # type: ignore[assignment,misc]


UNICODE_WORDMARK: tuple[str, ...] = (
    " ██████╗ ██╗    ██╗ █████╗ ███╗   ██╗",
    "██╔═══██╗██║    ██║██╔══██╗████╗  ██║",
    "██║   ██║██║ █╗ ██║███████║██╔██╗ ██║",
    "██║▄▄ ██║██║███╗██║██╔══██║██║╚██╗██║",
    "╚██████╔╝╚███╔███╔╝██║  ██║██║ ╚████║",
    " ╚══▀▀═╝  ╚══╝╚══╝ ╚═╝  ╚═╝╚═╝  ╚═══╝",
)

ASCII_WORDMARK: tuple[str, ...] = (
    "  ___  __      __ _    _   _ ",
    " / _ \\ \\ \\    / // \\  | \\ | |",
    "| | | | \\ \\  / // _ \\ |  \\| |",
    "| |_| |  \\ \\/ // ___ \\| |\\  |",
    " \\__\\_\\   \\__//_/   \\_\\_| \\_|",
)

WORDMARK_WIDTH = max(len(line) for line in UNICODE_WORDMARK)

DIAMOND = "◆"
DIAMOND_ASCII = "*"


def wordmark_lines(config: SplashConfig | None = None, width: int = 80, *, ascii_only: bool = False) -> tuple[str, ...]:
    """Return the wordmark art that fits the given content width.

    Falls back to a compact one-line wordmark when the terminal is narrow.
    """
    name = (config.wordmark if config is not None else "QWAN").strip() or "QWAN"
    if name.upper() != "QWAN":
        # Custom wordmarks are rendered as a single styled line.
        return (name,)
    use_ascii = ascii_only or bool(config is not None and config.ascii_only)
    art = ASCII_WORDMARK if use_ascii else UNICODE_WORDMARK
    art_width = max(len(line) for line in art)
    if width is not None and width > 0 and width < art_width + 2:
        marker = DIAMOND_ASCII if use_ascii else DIAMOND
        compact = f"{marker} {name}"
        if config is not None and config.tagline:
            # Keep compact logo to one line; tagline is rendered separately.
            pass
        return (compact,)
    return art


# ----------------------------------------------------------------- var stops
def gradient_stops(config: SplashConfig | None, palette: SplashPalette) -> tuple[RGB, ...]:
    if config is not None:
        stops: list[RGB] = []
        for value in (config.gradient_start, config.gradient_mid, config.gradient_end):
            if value and str(value).strip():
                stops.append(parse_color(str(value)))
        if stops:
            return tuple(stops)
    return palette.gradient_rgb


# ------------------------------------------------------------------ ANSI text
def ansi_gradient_line(
    line: str,
    stops: tuple[RGB, ...],
    depth: ColorDepth,
    *,
    total_width: int | None = None,
    bold: bool = True,
) -> str:
    """Render one line with a horizontal gradient as raw ANSI escapes."""
    if depth == ColorDepth.MONO or not line:
        return line
    width = max(total_width or len(line), 1)
    bold_code = "\x1b[1m" if bold else ""
    out: list[str] = [bold_code]
    last_code: str | None = None
    for column, char in enumerate(line):
        if char == " ":
            out.append(char)
            continue
        t = column / max(width - 1, 1)
        rgb = gradient_rgb_at(stops, t)
        code = ansi_fg(rgb, depth)
        if code != last_code:
            out.append(code)
            last_code = code
        out.append(char)
    out.append(ansi_reset())
    return "".join(out)


def render_wordmark_ansi(
    config: SplashConfig | None,
    palette: SplashPalette,
    depth: ColorDepth = ColorDepth.TRUECOLOR,
    *,
    width: int = 80,
    ascii_only: bool = False,
) -> str:
    """Return the multi-line gradient wordmark as raw ANSI text."""
    lines = wordmark_lines(config, width, ascii_only=ascii_only or depth == ColorDepth.MONO)
    if len(lines) == 1:
        stops = gradient_stops(config, palette)
        return ansi_gradient_line(lines[0], stops, depth, total_width=len(lines[0]), bold=True)
    stops = gradient_stops(config, palette)
    total = max(len(line) for line in lines)
    return "\n".join(
        ansi_gradient_line(line, stops, depth, total_width=total, bold=True)
        for line in lines
    )


def version_chip_text(build: BuildInfo) -> str:
    return build.chip_text


def render_version_chip_ansi(
    build: BuildInfo,
    palette: SplashPalette,
    depth: ColorDepth,
) -> str:
    text = f" {build.version_label} "
    if depth == ColorDepth.MONO:
        return f"[{build.version_label}]"
    fg = ansi_fg(parse_color(palette.chip_fg), depth)
    bg = "\x1b[48;2;{};{};{}m".format(*parse_color(palette.chip_bg)) if depth == ColorDepth.TRUECOLOR else (
        f"\x1b[48;5;{rgb_to_ansi256(parse_color(palette.chip_bg))}m"
        if depth == ColorDepth.ANSI256
        else f"\x1b[{40 + _ansi16_index(parse_color(palette.chip_bg))}m"
        if _ansi16_index(parse_color(palette.chip_bg)) < 8
        else f"\x1b[{100 + _ansi16_index(parse_color(palette.chip_bg)) - 8}m"
    )
    rest = ""
    if build.short_commit:
        rest += f" {build.short_commit}"
    if build.branch:
        rest += f" ({build.branch})"
    tail = f"\x1b[2m{rest}{ansi_reset()}" if rest else ""
    return f"{bg}{fg}\x1b[1m{text}{ansi_reset()}{tail}"


def _ansi16_index(rgb: RGB) -> int:
    from .palette import rgb_to_ansi16_index

    return rgb_to_ansi16_index(rgb)


def render_banner_ansi(
    config: SplashConfig,
    palette: SplashPalette,
    depth: ColorDepth,
    *,
    width: int = 80,
    build: BuildInfo | None = None,
    motion: MotionSettings | None = None,
) -> str:
    """Complete standalone banner as ANSI text (no Rich dependency)."""
    ascii_only = bool(config.ascii_only or (motion and motion.ascii_only))
    lines: list[str] = []
    if config.show_banner:
        lines.append(render_wordmark_ansi(config, palette, depth, width=width, ascii_only=ascii_only))
    if config.show_tagline and config.tagline:
        if depth == ColorDepth.MONO:
            lines.append(config.tagline)
        else:
            muted = ansi_fg(parse_color(palette.muted), depth)
            lines.append(f"{muted}{config.tagline}{ansi_reset()}")
    info = build or config.build
    if info is not None and config.show_version_chip:
        chip = render_version_chip_ansi(info, palette, depth)
        if config.show_build_info and info.build_line and depth != ColorDepth.MONO:
            muted = ansi_fg(parse_color(palette.dim), depth)
            chip += f"{muted}  {info.build_line}{ansi_reset()}"
        elif config.show_build_info and info.build_line:
            chip += f"  {info.build_line}"
        lines.append(chip)
    return "\n".join(lines)


# ------------------------------------------------------------------ Rich text
def _rich_color_style(rgb: RGB, depth: ColorDepth) -> str:
    if depth == ColorDepth.MONO:
        return ""
    if depth == ColorDepth.TRUECOLOR:
        return rgb_to_hex(rgb)
    if depth == ColorDepth.ANSI256:
        return f"color({rgb_to_ansi256(rgb)})"
    return rgb_to_ansi16_name(rgb)


def rich_gradient_text(
    text: str,
    stops: tuple[RGB, ...],
    depth: ColorDepth = ColorDepth.TRUECOLOR,
    *,
    bold: bool = True,
    total_width: int | None = None,
):
    """Return a Rich ``Text`` with a per-character gradient."""
    if Text is None:
        return text
    result = Text()
    if not text:
        return result
    width = max(total_width or len(text), 1)
    if depth == ColorDepth.MONO:
        result.append(text, style="bold" if bold else "")
        return result
    for column, char in enumerate(text):
        if char == " ":
            result.append(char)
            continue
        t = column / max(width - 1, 1)
        rgb = gradient_rgb_at(stops, t)
        style = _rich_color_style(rgb, depth)
        result.append(char, style=f"bold {style}".strip() if bold else style)
    return result


def rich_wordmark(
    config: SplashConfig | None,
    palette: SplashPalette,
    depth: ColorDepth = ColorDepth.TRUECOLOR,
    *,
    width: int = 80,
    ascii_only: bool = False,
    motion: MotionSettings | None = None,
):
    """Return a Rich ``Text`` block for the QWAN wordmark."""
    if Text is None:
        return "\n".join(wordmark_lines(config, width, ascii_only=ascii_only))
    use_ascii = ascii_only or bool(config is not None and config.ascii_only) or bool(
        motion is not None and motion.ascii_only
    )
    lines = wordmark_lines(config, width, ascii_only=use_ascii)
    stops = gradient_stops(config, palette if config is not None else SplashPalette())
    if len(lines) == 1:
        return rich_gradient_text(lines[0], stops, depth, bold=True, total_width=len(lines[0]))
    total = max(len(line) for line in lines)
    block = Text()
    for index, line in enumerate(lines):
        if index:
            block.append("\n")
        block.append_text(rich_gradient_text(line, stops, depth, bold=True, total_width=total))
    return block


def rich_tagline(
    config: SplashConfig,
    palette: SplashPalette,
    depth: ColorDepth,
):
    if Text is None:
        return config.tagline
    style = palette.rich_style("muted", depth)
    if depth != ColorDepth.MONO and config.tagline:
        return Text(f"  {config.tagline}", style=style)
    return Text(f"  {config.tagline}")


def rich_version_chip(
    build: BuildInfo,
    palette: SplashPalette,
    depth: ColorDepth,
    *,
    show_build_info: bool = True,
):
    """Return a Rich ``Text`` version chip: ``v2.0.0`` + commit/branch."""
    if Text is None:
        return build.chip_text
    chip = Text()
    if depth == ColorDepth.MONO:
        chip.append(f"[{build.version_label}]", style="bold")
        if show_build_info and build.build_line:
            chip.append(f"  {build.build_line}")
        return chip
    fg = palette.rich_style("chip_fg", depth)
    bg = palette.rich_style("chip_bg", depth)
    purple = palette.rich_style("accent2", depth)
    muted = palette.rich_style("dim", depth)
    chip.append(f" {build.version_label} ", style=f"bold {fg} on {bg}")
    if build.short_commit:
        dirty = " (modified)" if build.dirty else ""
        chip.append(f"  {build.short_commit}{dirty}", style=f"bold {purple}")
    if build.branch:
        chip.append(f"  {build.branch}", style=muted)
    if build.channel:
        chip.append(f"  {build.channel}", style=muted)
    if show_build_info and build.build_line:
        chip.append("  ·  ", style=muted)
        chip.append(build.build_line, style=muted)
    return chip


def rich_key_hint(
    key: str,
    label: str,
    palette: SplashPalette,
    depth: ColorDepth,
):
    """Render a keycap-style inline hint."""
    if Text is None:
        return f"[{key}] {label}"
    text = Text()
    if depth == ColorDepth.MONO:
        text.append(f"[{key}]", style="bold")
        text.append(f" {label}")
        return text
    key_fg = palette.rich_style("key_fg", depth)
    key_bg = palette.rich_style("key_bg", depth)
    muted = palette.rich_style("muted", depth)
    text.append(f" {key} ", style=f"bold {key_fg} on {key_bg}")
    text.append(f" {label}", style=muted)
    return text


# ------------------------------------------------------------------- plain
def render_banner_plain(
    config: SplashConfig,
    *,
    width: int = 80,
    build: BuildInfo | None = None,
) -> str:
    """Uncoloured banner (ASCII/Unicode art + tagline + chip)."""
    lines: list[str] = []
    if config.show_banner:
        lines.extend(wordmark_lines(config, width, ascii_only=config.ascii_only))
    if config.show_tagline and config.tagline:
        lines.append(config.tagline)
    info = build or config.build
    if info is not None and (config.show_version_chip or config.show_build_info):
        parts = []
        if config.show_version_chip:
            parts.append(info.version_label)
        if config.show_build_info and info.build_line:
            parts.append(info.build_line)
        if parts:
            lines.append(" · ".join(parts))
    return "\n".join(lines)


__all__ = [
    "UNICODE_WORDMARK",
    "ASCII_WORDMARK",
    "WORDMARK_WIDTH",
    "wordmark_lines",
    "gradient_stops",
    "ansi_gradient_line",
    "render_wordmark_ansi",
    "render_banner_ansi",
    "render_banner_plain",
    "rich_gradient_text",
    "rich_wordmark",
    "rich_tagline",
    "rich_version_chip",
    "rich_key_hint",
]

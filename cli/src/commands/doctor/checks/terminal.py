"""Terminal capability checks.

Covers color, unicode, truecolor, nerd-font glyphs, and mouse support.  A
combined ``terminal.capabilities`` summary check is kept alongside the
individual capability checks so both coarse and granular diagnostics are
available from the shared doctor engine.
"""

from __future__ import annotations

import locale
import os
from pathlib import Path
import shutil
import sys
from typing import Any, Optional

from ..models import CheckContext, CheckResult, Severity
from ..render import detect_glyph_mode
from .common import make_result, manual_fix

_TRUE = {"1", "true", "yes", "on"}
_MOUSE_TERMS = {
    "xterm",
    "xterm-256color",
    "xterm-kitty",
    "kitty",
    "wezterm",
    "foot",
    "foot-extra",
    "alacritty",
    "ghostty",
    "tmux",
    "screen",
    "screen-256color",
    "rxvt",
    "rxvt-unicode",
    "vte",
    "gnome",
    "konsole",
    "iterm",
    "apple_terminal",
    "mintty",
}
_MOUSE_PROGRAMS = {
    "iterm.app",
    "apple_terminal",
    "wezterm",
    "kitty",
    "ghostty",
    "vscode",
    "hyper",
    "alacritty",
    "tmux",
    "warpterminal",
}


def _env_bool(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in _TRUE


def _env_flag(env: dict[str, str] | Any, name: str) -> Optional[str]:
    value = env.get(name) if env is not None else None
    if value is None:
        return None
    return str(value).strip()


def _truthy(value: Optional[str]) -> bool:
    return bool(value) and value.strip().lower() in _TRUE


def _unicode_supported(env: dict[str, str] | Any) -> tuple[bool, str]:
    encoding = locale.getpreferredencoding(False) or sys.getdefaultencoding()
    candidates = [encoding, getattr(sys.stdout, "encoding", "") or ""]
    for candidate in candidates:
        normalized = (candidate or "").lower().replace("-", "").replace("_", "")
        if normalized in {"utf8", "utf8mb4", "cp65001"}:
            return True, encoding
    # Explicit UTF-8 locale overrides are trustworthy even if the interpreter
    # reports a legacy preferred encoding.
    lang = " ".join(
        str(env.get(name, "") or "")
        for name in ("LC_ALL", "LC_CTYPE", "LANG")
    ).lower()
    if "utf-8" in lang or "utf8" in lang:
        return True, encoding
    return False, encoding


def _color_enabled(env: dict[str, str] | Any, *, is_tty: bool, term: str) -> bool:
    no_color = env.get("NO_COLOR")
    force_color = env.get("FORCE_COLOR")
    enabled = is_tty and term.lower() not in {"", "dumb"} and no_color is None
    if force_color is not None and str(force_color) != "0":
        enabled = True
    return enabled


def _truecolor(env: dict[str, str] | Any, term: str, colorterm: str) -> bool:
    if _truthy(env.get("QWAN_NO_TRUECOLOR")):
        return False
    tokens = (colorterm.lower(), term.lower())
    return any(
        marker in token
        for token in tokens
        for marker in ("truecolor", "24bit", "24-bit", "256color")
    )


def _nerd_font_enabled(env: dict[str, str] | Any) -> bool:
    if _truthy(env.get("QWAN_ASCII")) or _truthy(env.get("QWAN_NO_NERD_FONT")):
        return False
    markers = (
        str(env.get("QWAN_GLYPHS", "") or "").strip().lower(),
        str(env.get("QWAN_NERD_FONT", "") or "").strip().lower(),
        str(env.get("NERD_FONT", "") or "").strip().lower(),
    )
    return any(marker in {"1", "true", "yes", "on", "nerd", "nerd-font", "nerdfont"} for marker in markers)


def _detect_nerd_font_files(env: dict[str, str] | Any) -> list[str]:
    home = Path(str(env.get("HOME", "") or Path.home()))
    candidates = [
        home / ".local" / "share" / "fonts",
        home / ".fonts",
        home / "Library" / "Fonts",
        Path("/usr/local/share/fonts"),
        Path("/usr/share/fonts"),
        Path("/Library/Fonts"),
        Path("/System/Library/Fonts"),
    ]
    found: list[str] = []
    seen_dirs = 0
    scanned = 0
    for root in candidates:
        if not root.is_dir():
            continue
        for directory, dirnames, filenames in os.walk(root, followlinks=False):
            seen_dirs += 1
            if seen_dirs > 256:
                break
            for filename in filenames:
                scanned += 1
                if scanned > 4096:
                    break
                lowered = filename.lower()
                if "nerd" in lowered or "nf-" in lowered or "powerline" in lowered:
                    found.append(str(Path(directory) / filename))
                    if len(found) >= 5:
                        return found
            if scanned > 4096:
                break
    return found


def _mouse_support(env: dict[str, str] | Any, *, is_tty: bool, term: str) -> bool:
    if not is_tty or term.lower() in {"", "dumb"}:
        return False
    if _truthy(env.get("QWAN_NO_MOUSE")) or _truthy(env.get("QWAN_DISABLE_MOUSE")):
        return False
    if _truthy(env.get("QWAN_MOUSE")):
        return True
    lowered = term.lower()
    if any(marker in lowered for marker in _MOUSE_TERMS):
        return True
    program = str(env.get("TERM_PROGRAM", "") or "").strip().lower()
    if program in _MOUSE_PROGRAMS:
        return True
    if str(env.get("WT_SESSION", "") or "").strip():
        return True
    if str(env.get("KITTY_WINDOW_ID", "") or "").strip():
        return True
    if str(env.get("WEZTERM_EXECUTABLE", "") or "").strip():
        return True
    return False


def _snapshot(ctx: CheckContext) -> dict[str, Any]:
    env = ctx.env
    term = str(env.get("TERM", "") or "")
    colorterm = str(env.get("COLORTERM", "") or "")
    no_color_raw = env.get("NO_COLOR")
    force_color_raw = env.get("FORCE_COLOR")
    encoding = locale.getpreferredencoding(False) or sys.getdefaultencoding()
    unicode_supported, encoding_used = _unicode_supported(env)
    size = shutil.get_terminal_size(fallback=(80, 24))
    is_tty = bool(ctx.is_tty)
    color_enabled = _color_enabled(env, is_tty=is_tty, term=term)
    truecolor = _truecolor(env, term, colorterm)
    glyph_mode = detect_glyph_mode(env=dict(env), is_tty=is_tty)
    nerd_font_opt_in = _nerd_font_enabled(env)
    nerd_font_files = _detect_nerd_font_files(env) if is_tty else []
    nerd_font = bool(nerd_font_opt_in or nerd_font_files)
    mouse_enabled = _mouse_support(env, is_tty=is_tty, term=term)
    mouse_disabled = bool(
        _truthy(env.get("QWAN_NO_MOUSE")) or _truthy(env.get("QWAN_DISABLE_MOUSE"))
    )
    return {
        "is_tty": is_tty,
        "term": term,
        "colorterm": colorterm,
        "no_color": no_color_raw is not None,
        "force_color": force_color_raw is not None,
        "color_enabled": color_enabled,
        "truecolor": truecolor,
        "unicode": unicode_supported,
        "encoding": encoding,
        "encoding_used": encoding_used,
        "columns": size.columns,
        "lines": size.lines,
        "glyph_mode": glyph_mode,
        "nerd_font": nerd_font,
        "nerd_font_opt_in": nerd_font_opt_in,
        "nerd_font_files": nerd_font_files,
        "mouse": mouse_enabled,
        "mouse_disabled": mouse_disabled,
        "stdout_isatty": bool(getattr(sys.stdout, "isatty", lambda: False)()),
        "stderr_isatty": bool(getattr(sys.stderr, "isatty", lambda: False)()),
    }


def _details(snap: dict[str, Any]) -> list[str]:
    return [
        f"stdout is a TTY: {snap['is_tty']}",
        f"TERM={snap['term']!r}",
        f"COLORTERM={snap['colorterm']!r}",
        f"NO_COLOR={snap['no_color']} FORCE_COLOR={snap['force_color']}",
        f"encoding={snap['encoding']} unicode_ok={snap['unicode']}",
        f"color={snap['color_enabled']} truecolor/256={snap['truecolor']}",
        f"terminal size: {snap['columns']}x{snap['lines']}",
        f"glyph mode: {snap['glyph_mode']} nerd_font={snap['nerd_font']}",
        f"mouse={snap['mouse']} mouse_disabled={snap['mouse_disabled']}",
    ]


def _skipped_result(snap: dict[str, Any], summary: str) -> CheckResult:
    return make_result(
        Severity.SKIP,
        summary,
        details=_details(snap),
        data=snap,
        skipped_reason="stdout is not a TTY",
    )


def check_terminal_color(ctx: CheckContext) -> CheckResult:
    """Check whether color output is enabled for this terminal."""

    snap = _snapshot(ctx)
    if not snap["is_tty"]:
        return _skipped_result(snap, "Non-interactive stdout: color check skipped")
    if snap["color_enabled"]:
        return make_result(
            Severity.PASS,
            f"Color output enabled (TERM={snap['term']!r})",
            details=_details(snap),
            data=snap,
        )
    hints = ["set TERM to a color-capable value (for example xterm-256color) or FORCE_COLOR=1"]
    if snap["no_color"]:
        hints = ["NO_COLOR is set; unset NO_COLOR to enable color output"]
    return make_result(
        Severity.WARN,
        "color output appears disabled",
        details=_details(snap),
        data=snap,
        fixes=[
            manual_fix(
                "terminal.color",
                "Enable terminal colors",
                "; ".join(hints),
                command="export TERM=xterm-256color FORCE_COLOR=1",
            )
        ],
    )


def check_terminal_unicode(ctx: CheckContext) -> CheckResult:
    """Check UTF-8/unicode glyph support for the terminal and locale."""

    snap = _snapshot(ctx)
    if not snap["is_tty"]:
        return _skipped_result(snap, "Non-interactive stdout: unicode check skipped")
    if snap["unicode"]:
        return make_result(
            Severity.PASS,
            "Unicode output supported (UTF-8 locale/encoding)",
            details=_details(snap),
            data=snap,
        )
    fix = manual_fix(
        "terminal.unicode",
        "Enable a UTF-8 locale",
        f"current encoding {snap['encoding']!r} is not UTF-8; unicode glyphs fall back to ASCII",
        command="export LANG=C.UTF-8 LC_ALL=C.UTF-8",
    )
    return make_result(
        Severity.WARN,
        f"locale encoding {snap['encoding']!r} is not UTF-8; unicode glyphs fall back to ASCII",
        details=_details(snap),
        data=snap,
        fixes=[fix],
    )


def check_terminal_truecolor(ctx: CheckContext) -> CheckResult:
    """Check truecolor/256-color advertisement (COLORTERM/TERM)."""

    snap = _snapshot(ctx)
    if not snap["is_tty"]:
        return _skipped_result(snap, "Non-interactive stdout: truecolor check skipped")
    if snap["truecolor"]:
        return make_result(
            Severity.PASS,
            "Truecolor or 256-color advertised by terminal",
            details=_details(snap),
            data=snap,
        )
    return make_result(
        Severity.WARN,
        "truecolor/256-color not advertised (COLORTERM/TERM); basic colors only",
        details=_details(snap),
        data=snap,
        fixes=[
            manual_fix(
                "terminal.truecolor",
                "Advertise truecolor support",
                "Set COLORTERM=truecolor for terminals that support 24-bit color",
                command="export COLORTERM=truecolor",
            )
        ],
    )


def check_terminal_nerd_font(ctx: CheckContext) -> CheckResult:
    """Check nerd-font/icon glyph availability for rich studio rendering."""

    snap = _snapshot(ctx)
    if not snap["is_tty"]:
        return _skipped_result(snap, "Non-interactive stdout: nerd-font check skipped")
    if snap["nerd_font"]:
        source = "explicit opt-in" if snap["nerd_font_opt_in"] else "installed font detected"
        return make_result(
            Severity.PASS,
            f"Nerd-font glyph mode available ({source})",
            details=_details(snap) + [f"nerd-font candidates: {snap['nerd_font_files'] or 'env opt-in'}"],
            data=snap,
        )
    return make_result(
        Severity.WARN,
        "nerd-font glyphs not detected; icon glyphs may render as boxes",
        details=_details(snap),
        data=snap,
        fixes=[
            manual_fix(
                "terminal.nerd_font",
                "Enable nerd-font glyphs or fall back to ASCII",
                "Install a Nerd Font and set QWAN_GLYPHS=nerd, or use QWAN_ASCII=1 for plain glyphs",
                command="export QWAN_GLYPHS=nerd",
            )
        ],
    )


def check_terminal_mouse(ctx: CheckContext) -> CheckResult:
    """Check terminal mouse event support for TUI click/scroll interactions."""

    snap = _snapshot(ctx)
    if not snap["is_tty"]:
        return _skipped_result(snap, "Non-interactive stdout: mouse capability check skipped")
    if snap["mouse"]:
        return make_result(
            Severity.PASS,
            "Mouse-capable terminal detected",
            details=_details(snap),
            data=snap,
        )
    if snap["mouse_disabled"]:
        return make_result(
            Severity.WARN,
            "mouse support disabled by QWAN_NO_MOUSE/QWAN_DISABLE_MOUSE",
            details=_details(snap),
            data=snap,
            fixes=[
                manual_fix(
                    "terminal.mouse",
                    "Re-enable mouse support",
                    "Unset QWAN_NO_MOUSE and QWAN_DISABLE_MOUSE to use mouse interactions in Studio",
                    command="unset QWAN_NO_MOUSE QWAN_DISABLE_MOUSE",
                )
            ],
        )
    return make_result(
        Severity.WARN,
        "mouse-capable terminal not detected; keyboard navigation remains available",
        details=_details(snap),
        data=snap,
        fixes=[
            manual_fix(
                "terminal.mouse",
                "Use a mouse-capable terminal or enable QWAN_MOUSE",
                "Run in xterm/kitty/wezterm/foot/alacritty or set QWAN_MOUSE=1 if the terminal supports mouse reporting",
                command="export QWAN_MOUSE=1",
            )
        ],
    )


def check_terminal_capabilities(ctx: CheckContext) -> CheckResult:
    """Aggregate terminal capability summary (color, unicode, nerd-font, mouse, truecolor)."""

    snap = _snapshot(ctx)
    if not snap["is_tty"]:
        # Non-interactive runs cannot exercise terminal features; report the
        # detected environment as informational rather than a failure.
        return make_result(
            Severity.SKIP,
            "Non-interactive stdout: terminal capability probes skipped",
            details=_details(snap),
            data=snap,
            skipped_reason="stdout is not a TTY",
        )

    problems: list[str] = []
    warnings: list[str] = []
    if snap["term"].lower() in {"", "dumb"}:
        warnings.append("TERM is unset or 'dumb'; colors and cursor control are disabled")
    if snap["term"].lower() == "dumb" and snap["color_enabled"]:
        warnings.append("TERM=dumb but FORCE_COLOR is set; output may contain escape codes")
    if snap["no_color"] and snap["force_color"]:
        warnings.append("NO_COLOR and FORCE_COLOR are both set; NO_COLOR takes precedence")
    if not snap["unicode"]:
        warnings.append(
            f"locale encoding {snap['encoding']!r} is not UTF-8; unicode glyphs will fall back to ASCII"
        )
    if not snap["color_enabled"] and not snap["no_color"] and snap["term"].lower() not in {"", "dumb"}:
        warnings.append("colors appear disabled")
    if snap["columns"] < 40:
        warnings.append(f"terminal width {snap['columns']} is narrow; output may wrap")
    if not snap["truecolor"]:
        warnings.append("truecolor/256-color not advertised (COLORTERM/TERM); basic colors only")
    if not snap["nerd_font"]:
        warnings.append("nerd-font glyphs not detected; set QWAN_GLYPHS=nerd after installing a Nerd Font")
    if not snap["mouse"]:
        warnings.append("mouse-capable terminal not detected; keyboard navigation only")
    if problems:
        return make_result(Severity.FAIL, "; ".join(problems), details=_details(snap), data=snap)
    if warnings:
        return make_result(Severity.WARN, warnings[0], details=_details(snap), data=snap)
    return make_result(
        Severity.PASS,
        "Terminal supports color, unicode, nerd-font, mouse, and truecolor",
        details=_details(snap),
        data=snap,
    )


__all__ = [
    "check_terminal_capabilities",
    "check_terminal_color",
    "check_terminal_mouse",
    "check_terminal_nerd_font",
    "check_terminal_truecolor",
    "check_terminal_unicode",
]

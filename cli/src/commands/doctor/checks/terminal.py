"""Terminal capability checks (color, unicode, truecolor, TERM)."""

from __future__ import annotations

import codecs
import locale
import os
import shutil
import sys

from ..config import parse_bool
from ..models import CheckContext, CheckResult, Severity
from ..render import detect_glyph_mode
from .common import make_result


def _env_bool(name: str) -> bool:
    return os.environ.get(name, "").strip().lower() in {"1", "true", "yes", "on"}


def check_terminal_capabilities(ctx: CheckContext) -> CheckResult:
    env = ctx.env
    term = env.get("TERM", "")
    colorterm = env.get("COLORTERM", "")
    no_color_raw = env.get("NO_COLOR")
    force_color_raw = env.get("FORCE_COLOR")
    encoding = locale.getpreferredencoding(False) or sys.getdefaultencoding()
    unicode_supported = False
    for candidate in (encoding, "utf-8"):
        try:
            codecs.lookup(candidate)
            unicode_supported = candidate.lower().replace("-", "") == "utf8"
            break
        except LookupError:
            continue
    if not unicode_supported:
        # Encoding name may be ANSI_X3.4-1968 etc.; check stdout encoding too.
        stdout_enc = getattr(sys.stdout, "encoding", "") or ""
        unicode_supported = stdout_enc.lower().replace("-", "").startswith("utf8")

    size = shutil.get_terminal_size(fallback=(80, 24))
    is_tty = bool(ctx.is_tty)
    color_enabled = is_tty and term.lower() not in {"", "dumb"} and no_color_raw is None
    if force_color_raw is not None and force_color_raw != "0":
        color_enabled = True
    truecolor = any(token in colorterm.lower() for token in ("truecolor", "24bit")) or "256color" in term
    glyph_mode = detect_glyph_mode(env=env, is_tty=is_tty)

    details = [
        f"stdout is a TTY: {is_tty}",
        f"TERM={term!r}",
        f"COLORTERM={colorterm!r}",
        f"NO_COLOR={no_color_raw!r} FORCE_COLOR={force_color_raw!r}",
        f"encoding={encoding} unicode_ok={unicode_supported}",
        f"color={color_enabled} truecolor/256={truecolor}",
        f"terminal size: {size.columns}x{size.lines}",
        f"glyph mode: {glyph_mode}",
    ]
    data = {
        "is_tty": is_tty,
        "term": term,
        "colorterm": colorterm,
        "no_color": no_color_raw is not None,
        "force_color": force_color_raw is not None,
        "color_enabled": color_enabled,
        "truecolor": truecolor,
        "unicode": unicode_supported,
        "encoding": encoding,
        "columns": size.columns,
        "lines": size.lines,
        "glyph_mode": glyph_mode,
        "stdout_isatty": bool(getattr(sys.stdout, "isatty", lambda: False)()),
        "stderr_isatty": bool(getattr(sys.stderr, "isatty", lambda: False)()),
    }

    if not is_tty:
        # Non-interactive runs cannot exercise terminal features; report the
        # detected environment as informational rather than a failure.
        return make_result(
            Severity.SKIP,
            "Non-interactive stdout: terminal capability probes skipped",
            details=details,
            data=data,
            skipped_reason="stdout is not a TTY",
        )

    problems: list[str] = []
    warnings: list[str] = []
    if term.lower() in {"", "dumb"}:
        warnings.append("TERM is unset or 'dumb'; colors and cursor control are disabled")
    if term.lower() == "dumb" and color_enabled:
        warnings.append("TERM=dumb but FORCE_COLOR is set; output may contain escape codes")
    if no_color_raw is not None and force_color_raw is not None:
        warnings.append("NO_COLOR and FORCE_COLOR are both set; NO_COLOR takes precedence")
    if not unicode_supported:
        warnings.append(
            f"locale encoding {encoding!r} is not UTF-8; unicode glyphs will fall back to ASCII"
        )
    if not color_enabled and no_color_raw is None and term.lower() not in {"", "dumb"}:
        warnings.append("colors appear disabled")
    if size.columns < 40:
        warnings.append(f"terminal width {size.columns} is narrow; output may wrap")
    if not truecolor:
        warnings.append("truecolor/256-color not advertised (COLORTERM/TERM); basic colors only")

    if problems:
        return make_result(Severity.FAIL, "; ".join(problems), details=details, data=data)
    if warnings:
        return make_result(Severity.WARN, warnings[0], details=details, data=data)
    return make_result(
        Severity.PASS,
        "Terminal supports color, unicode, and truecolor",
        details=details,
        data=data,
    )

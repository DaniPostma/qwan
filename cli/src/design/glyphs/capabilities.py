"""Terminal capability detection and glyph mode selection.

Precedence for mode selection:
1. Explicit ``mode`` argument / ``TerminalCapabilities.glyph_mode``.
2. ``QWAN_GLYPH_MODE`` (or legacy ``QWAN_GLYPHS``) environment variable.
3. Nerd font opt-in via ``QWAN_NERD_FONT=1`` or font env hints.
4. ``unicode`` when the locale encoding is UTF-8 and TERM is not dumb.
5. ``ascii`` fallback otherwise.

Nerd fonts are always opt-in; they are never auto-enabled merely because a
patched font happens to be present.
"""

from __future__ import annotations

import codecs
import locale
import os
import shutil
import sys
from dataclasses import dataclass
from typing import Mapping, Optional

VALID_MODES = ("ascii", "unicode", "nerd")


def _env(environ: Mapping[str, str], key: str, default: str = "") -> str:
    value = environ.get(key)
    return default if value is None else value


def _supports_utf8(environ: Mapping[str, str]) -> bool:
    enc = _env(environ, "LC_ALL") or _env(environ, "LC_CTYPE") or _env(environ, "LANG")
    if enc:
        lowered = enc.lower()
        if "utf-8" in lowered or "utf8" in lowered:
            return True
        if lowered in ("c", "posix"):
            return False
    try:
        preferred = locale.getpreferredencoding(False) or ""
        if "utf" in preferred.lower():
            return True
    except Exception:
        pass
    try:
        stdin_enc = (getattr(sys.stdin, "encoding", None) or "")
        stdout_enc = (getattr(sys.stdout, "encoding", None) or "")
        if "utf" in stdin_enc.lower() or "utf" in stdout_enc.lower():
            return True
    except Exception:
        pass
    try:
        codecs.lookup("utf-8")
        return False
    except LookupError:
        return False


def _env_flag(environ: Mapping[str, str], key: str) -> bool:
    return _env(environ, key).strip().lower() in ("1", "true", "yes", "on", "y")


def _is_tty(stream) -> bool:
    try:
        return bool(stream is not None and stream.isatty())
    except Exception:
        return False


@dataclass(frozen=True)
class TerminalCapabilities:
    """Detected (or explicitly supplied) terminal capabilities."""

    glyph_mode: str = "unicode"
    unicode: bool = True
    nerd_font: bool = False
    truecolor: bool = False
    colors_256: bool = True
    color: bool = True
    is_tty: bool = True
    encoding: str = "utf-8"
    term: str = ""
    ambiguous_width: int = 1

    @property
    def mode(self) -> str:
        return self.glyph_mode

    def supports(self, char: str) -> bool:
        """Return whether ``char`` can be shown under these capabilities."""
        if not char:
            return True
        cp = ord(char[0])
        if cp < 0x80:
            return True
        if cp < 0x20 or cp == 0x7F:
            return False
        if not self.unicode:
            return False
        if 0xE000 <= cp <= 0xF8FF and not self.nerd_font:
            return False
        return True

    def to_dict(self) -> dict:
        return {
            "glyph_mode": self.glyph_mode,
            "unicode": self.unicode,
            "nerd_font": self.nerd_font,
            "truecolor": self.truecolor,
            "colors_256": self.colors_256,
            "color": self.color,
            "is_tty": self.is_tty,
            "encoding": self.encoding,
            "term": self.term,
            "ambiguous_width": self.ambiguous_width,
        }


def normalize_mode(mode: Optional[str]) -> Optional[str]:
    """Normalize a user supplied mode string; ``auto`` returns None."""
    if mode is None:
        return None
    value = mode.strip().lower()
    if value in ("", "auto", "default"):
        return None
    if value in ("utf8", "utf-8", "uni"):
        return "unicode"
    if value in ("plain", "text", "ascii"):
        return "ascii"
    if value in ("nerd", "nerdfont", "nerd-font", "nerd_font", "icons"):
        return "nerd"
    raise ValueError(f"unknown glyph mode: {mode!r} (expected ascii, unicode, nerd, auto)")


def detect_capabilities(
    environ: Optional[Mapping[str, str]] = None,
    mode: Optional[str] = None,
    stream=None,
    is_tty: Optional[bool] = None,
) -> TerminalCapabilities:
    """Detect terminal capabilities from environment and streams."""
    env = os.environ if environ is None else environ
    term = _env(env, "TERM", "xterm-256color").strip()
    colorterm = _env(env, "COLORTERM").strip().lower()
    encoding = (
        _env(env, "PYTHONIOENCODING").split(":")[0]
        or getattr(sys.stdout, "encoding", None)
        or "utf-8"
    )

    no_color = "NO_COLOR" in env and _env(env, "NO_COLOR") != ""
    force_color = _env(env, "FORCE_COLOR").strip().lower() not in ("", "0", "false", "no")
    tty = _is_tty(stream if stream is not None else sys.stdout) if is_tty is None else bool(is_tty)
    color = (tty or force_color) and not no_color and term.lower() != "dumb"
    truecolor = color and (
        "truecolor" in colorterm or "24bit" in colorterm or _env(env, "COLORTERM").strip().lower() == "yes"
    )
    colors_256 = color and (truecolor or "256color" in term.lower() or "kitty" in term.lower())
    utf8_env = _supports_utf8(env)
    unicode_ok = utf8_env and term.lower() != "dumb" and encoding.lower().replace("_", "-").startswith("utf")

    nerd_font = _env_flag(env, "QWAN_NERD_FONT") or _env_flag(env, "QWAN_NERD_FONTS")
    if not nerd_font:
        font_hint = (_env(env, "QWAN_TERMINAL_FONT") + " " + _env(env, "TERM_PROGRAM")).lower()
        nerd_font = "nerd" in font_hint

    explicit = normalize_mode(mode)
    if explicit is None:
        explicit = normalize_mode(_env(env, "QWAN_GLYPH_MODE") or _env(env, "QWAN_GLYPHS") or "")

    if explicit is not None:
        chosen = explicit
    elif not unicode_ok:
        chosen = "ascii"
    elif nerd_font:
        chosen = "nerd"
    else:
        chosen = "unicode"

    if chosen == "unicode" and not unicode_ok:
        chosen = "ascii"
    if chosen == "nerd" and not unicode_ok:
        chosen = "ascii"
    if chosen == "nerd" and not nerd_font:
        # Explicit nerd mode implies opting into nerd fonts, but its resolution
        # still falls back to unicode for icons without a nerd mapping.
        nerd_font = True

    ambiguous = 1
    amb_env = _env(env, "QWAN_AMBIGUOUS_WIDTH").strip()
    if amb_env in ("1", "2"):
        ambiguous = int(amb_env)
    else:
        ea = _env(env, "EAST_ASIAN_WIDTH").strip().lower()
        if "ambiguous" in ea:
            ambiguous = 2

    return TerminalCapabilities(
        glyph_mode=chosen,
        unicode=chosen != "ascii",
        nerd_font=nerd_font and chosen != "ascii",
        truecolor=truecolor,
        colors_256=colors_256,
        color=color,
        is_tty=tty,
        encoding=encoding,
        term=term,
        ambiguous_width=ambiguous,
    )


def color_mode(caps: Optional[TerminalCapabilities] = None) -> str:
    """Return the best gradient/color mode: ``truecolor``, ``256``, ``16``, ``none``."""
    if caps is None:
        caps = detect_capabilities()
    if not caps.color:
        return "none"
    if caps.truecolor:
        return "truecolor"
    if caps.colors_256:
        return "256"
    return "16"


def terminal_size(default: tuple = (80, 24)) -> tuple:
    """Return ``(columns, rows)`` for the current terminal or a safe default."""
    try:
        size = shutil.get_terminal_size(fallback=default)
        return (max(20, int(size.columns)), max(5, int(size.lines)))
    except Exception:
        return default


__all__ = [
    "VALID_MODES",
    "TerminalCapabilities",
    "color_mode",
    "detect_capabilities",
    "normalize_mode",
    "terminal_size",
]

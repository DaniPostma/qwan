"""Terminal capability detection for glyph mode, width and color.

Mode precedence:

1. explicit ``mode`` argument (``ascii``, ``unicode``, ``nerd``, ``auto``);
2. ``QWAN_GLYPH_MODE`` / legacy ``QWAN_GLYPHS`` environment variable;
3. ASCII when the locale/stream cannot encode UTF-8 or ``TERM=dumb``;
4. ``nerd`` only when opted in via ``QWAN_NERD_FONT=1`` (or a ``nerd`` hint in
   ``QWAN_TERMINAL_FONT`` / ``TERM_PROGRAM``);
5. ``unicode`` otherwise.

Nerd fonts are never auto-enabled merely because a patched font may exist.
All environment reads are injectable via ``environ`` so callers (and tests)
never depend on process globals.
"""

from __future__ import annotations

import locale
import os
import shutil
import sys
from dataclasses import dataclass
from typing import Mapping, Optional, Tuple

VALID_MODES: Tuple[str, ...] = ("ascii", "unicode", "nerd")
_MODE_ALIASES = {
    "": None,
    "auto": None,
    "default": None,
    "ascii": "ascii",
    "plain": "ascii",
    "text": "ascii",
    "unicode": "unicode",
    "utf8": "unicode",
    "utf-8": "unicode",
    "uni": "unicode",
    "nerd": "nerd",
    "nerdfont": "nerd",
    "nerd-font": "nerd",
    "nerd_font": "nerd",
    "icons": "nerd",
}
_TRUE = ("1", "true", "yes", "on", "y")
_FALSE = ("0", "false", "no", "off", "n")


def _get(env: Mapping[str, str], key: str, default: str = "") -> str:
    value = env.get(key)
    return default if value is None else str(value)


def _flag(env: Mapping[str, str], key: str) -> bool:
    return _get(env, key).strip().lower() in _TRUE


def _encoding_hint(env: Mapping[str, str], stream=None) -> str:
    raw = _get(env, "PYTHONIOENCODING").split(":")[0]
    if raw:
        return raw
    candidate = stream if stream is not None else sys.stdout
    try:
        enc = getattr(candidate, "encoding", None)
        if enc:
            return str(enc)
    except Exception:
        pass
    return "utf-8"


def _locale_utf8(env: Mapping[str, str], stream=None) -> bool:
    for key in ("LC_ALL", "LC_CTYPE", "LANG"):
        value = _get(env, key).strip().lower()
        if value:
            if "utf-8" in value or "utf8" in value:
                return True
            if value in ("c", "posix", "c.utf-8"):
                return value == "c.utf-8"
    try:
        preferred = (locale.getpreferredencoding(False) or "").lower()
        if "utf" in preferred:
            return True
    except Exception:
        pass
    enc = _encoding_hint(env, stream).lower().replace("_", "-")
    if enc.startswith("utf"):
        return True
    return False


def _is_tty(stream) -> bool:
    try:
        return bool(stream is not None and stream.isatty())
    except Exception:
        return False


@dataclass(frozen=True)
class TerminalCapabilities:
    """Detected terminal capabilities used to pick glyphs and widths."""

    glyph_mode: str = "unicode"
    unicode: bool = True
    nerd_font: bool = False
    emoji: bool = True
    truecolor: bool = False
    colors_256: bool = True
    color: bool = True
    is_tty: bool = True
    encoding: str = "utf-8"
    term: str = ""
    ambiguous_width: int = 1
    reduced_motion: bool = False

    @property
    def mode(self) -> str:
        return self.glyph_mode

    @property
    def ascii_only(self) -> bool:
        return self.glyph_mode == "ascii" or not self.unicode

    def supports(self, char: str) -> bool:
        """True when *char* can be rendered under these capabilities."""
        if not char:
            return True
        cp = ord(char[0])
        if cp < 0x20 or cp == 0x7F:
            return False
        if cp < 0x80:
            return True
        if not self.unicode or self.glyph_mode == "ascii":
            return False
        if 0xE000 <= cp <= 0xF8FF or 0xF0000 <= cp <= 0x10FFFD:
            return self.nerd_font and self.glyph_mode == "nerd"
        return True

    def to_dict(self) -> dict:
        return {
            "glyph_mode": self.glyph_mode,
            "unicode": self.unicode,
            "nerd_font": self.nerd_font,
            "emoji": self.emoji,
            "truecolor": self.truecolor,
            "colors_256": self.colors_256,
            "color": self.color,
            "is_tty": self.is_tty,
            "encoding": self.encoding,
            "term": self.term,
            "ambiguous_width": self.ambiguous_width,
            "reduced_motion": self.reduced_motion,
        }


def normalize_mode(mode: Optional[str]) -> Optional[str]:
    """Normalise a mode string; ``None``/``auto`` return ``None``."""
    if mode is None:
        return None
    key = str(mode).strip().lower()
    if key not in _MODE_ALIASES:
        raise ValueError(f"unknown glyph mode: {mode!r} (expected ascii, unicode, nerd or auto)")
    return _MODE_ALIASES[key]


def detect_capabilities(
    environ: Optional[Mapping[str, str]] = None,
    mode: Optional[str] = None,
    stream=None,
    is_tty: Optional[bool] = None,
) -> TerminalCapabilities:
    """Detect terminal capabilities from environment and streams."""
    env = os.environ if environ is None else environ
    term = _get(env, "TERM", "xterm-256color").strip()
    term_lower = term.lower()
    colorterm = _get(env, "COLORTERM").strip().lower()
    encoding = _encoding_hint(env, stream)

    no_color = "NO_COLOR" in env and _get(env, "NO_COLOR") != ""
    force_color = _flag(env, "FORCE_COLOR") or _get(env, "FORCE_COLOR").strip() == "1"
    tty = _is_tty(stream if stream is not None else sys.stdout) if is_tty is None else bool(is_tty)
    color = (tty or force_color) and not no_color and term_lower != "dumb"
    truecolor = color and (
        "truecolor" in colorterm
        or "24bit" in colorterm
        or colorterm == "yes"
        or term_lower in ("xterm-direct", "alacritty-direct")
    )
    colors_256 = color and (
        truecolor
        or "256color" in term_lower
        or "kitty" in term_lower
        or "rxvt-unicode" in term_lower
    )

    utf8_ok = _locale_utf8(env, stream) and term_lower != "dumb"
    if not utf8_ok and encoding.lower().replace("_", "-").startswith("utf"):
        utf8_ok = True

    nerd_opt_in = _flag(env, "QWAN_NERD_FONT") or _flag(env, "QWAN_NERD_FONTS")
    if not nerd_opt_in:
        hint = (_get(env, "QWAN_TERMINAL_FONT") + " " + _get(env, "TERM_PROGRAM")).lower()
        nerd_opt_in = "nerd" in hint

    explicit = normalize_mode(mode)
    if explicit is None:
        env_mode = _get(env, "QWAN_GLYPH_MODE") or _get(env, "QWAN_GLYPHS")
        explicit = normalize_mode(env_mode)

    if explicit is not None:
        chosen = explicit
    elif not utf8_ok:
        chosen = "ascii"
    elif nerd_opt_in:
        chosen = "nerd"
    else:
        chosen = "unicode"

    if chosen == "nerd" and not utf8_ok:
        chosen = "ascii"
    if chosen == "unicode" and not utf8_ok:
        chosen = "ascii"
    if chosen == "nerd":
        # Explicit nerd mode is itself an opt-in; missing nerd mappings still
        # fall back to Unicode per glyph.
        nerd_opt_in = True

    unicode_ok = chosen != "ascii" and utf8_ok

    emoji_env = _get(env, "QWAN_EMOJI").strip().lower()
    if emoji_env in _FALSE:
        emoji_ok = False
    elif emoji_env in _TRUE:
        emoji_ok = unicode_ok
    else:
        emoji_ok = unicode_ok and term_lower not in ("linux", "dumb")

    ambiguous = 1
    amb_env = _get(env, "QWAN_AMBIGUOUS_WIDTH").strip()
    if amb_env in ("1", "2"):
        ambiguous = int(amb_env)
    else:
        east_asian = _get(env, "EAST_ASIAN_WIDTH").strip().lower()
        if "ambiguous" in east_asian or "wide" in east_asian:
            ambiguous = 2

    reduced_motion = (
        _flag(env, "QWAN_NO_MOTION")
        or _get(env, "QWAN_MOTION").strip().lower() in _FALSE
        or term_lower == "dumb"
        or bool(_get(env, "CI").strip())
    )

    return TerminalCapabilities(
        glyph_mode=chosen,
        unicode=unicode_ok,
        nerd_font=nerd_opt_in and chosen != "ascii",
        emoji=emoji_ok,
        truecolor=truecolor,
        colors_256=colors_256,
        color=color,
        is_tty=tty,
        encoding=encoding,
        term=term,
        ambiguous_width=ambiguous,
        reduced_motion=reduced_motion,
    )


def color_mode(caps: Optional[TerminalCapabilities] = None) -> str:
    """Return the best available color depth: ``truecolor``/``256``/``16``/``none``."""
    if caps is None:
        caps = detect_capabilities()
    if not caps.color:
        return "none"
    if caps.truecolor:
        return "truecolor"
    if caps.colors_256:
        return "256"
    return "16"


def terminal_size(default: Tuple[int, int] = (80, 24)) -> Tuple[int, int]:
    """Return ``(columns, rows)`` or a safe fallback for non-tty runs."""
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

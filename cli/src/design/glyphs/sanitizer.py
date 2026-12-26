"""Sanitize text and glyphs for terminal capabilities.

The sanitizer can:

* downgrade known Unicode glyphs to their ASCII fallback,
* strip private-use nerd-font glyphs when nerd fonts are unavailable,
* replace or remove unknown non-ASCII characters in ASCII-only terminals,
* strip ANSI color sequences when color is disabled while preserving them
  otherwise (including when truncating/filtering text).
"""

from __future__ import annotations

from typing import Iterable, Optional, Union

from .capabilities import TerminalCapabilities, detect_capabilities, normalize_mode
from .catalog import char_to_ascii_map, char_to_nerd_map, get_glyph
from .unicode_width import is_private_use

Fallback = str  # "replace", "remove", "keep"


def _resolve_caps(
    capabilities: Optional[TerminalCapabilities],
    mode: Optional[str],
) -> TerminalCapabilities:
    if capabilities is not None:
        if mode is not None:
            explicit = normalize_mode(mode)
            if explicit is not None and explicit != capabilities.glyph_mode:
                return TerminalCapabilities(
                    glyph_mode=explicit,
                    unicode=capabilities.unicode and explicit != "ascii",
                    nerd_font=(explicit == "nerd") or capabilities.nerd_font,
                    truecolor=capabilities.truecolor,
                    colors_256=capabilities.colors_256,
                    color=capabilities.color,
                    is_tty=capabilities.is_tty,
                    encoding=capabilities.encoding,
                    term=capabilities.term,
                    ambiguous_width=capabilities.ambiguous_width,
                )
        return capabilities
    return detect_capabilities(mode=mode)


def _unknown_fallback(ch: str, fallback: str) -> str:
    if fallback == "remove":
        return ""
    if fallback == "keep":
        return ch
    if fallback == "space":
        return " "
    return "?"


def sanitize_text(
    text: str,
    capabilities: Optional[TerminalCapabilities] = None,
    mode: Optional[str] = None,
    fallback: str = "replace",
    preserve_ansi: bool = True,
    upgrade_nerd: bool = False,
) -> str:
    """Return ``text`` safe for the given terminal capabilities.

    Parameters
    ----------
    text:
        Input string, possibly containing ANSI SGR sequences and Unicode
        glyphs.
    capabilities:
        Detected capabilities. When omitted, ``mode`` or environment detection
        is used.
    mode:
        Optional override: ``ascii``, ``unicode``, ``nerd`` or ``auto``.
    fallback:
        ``replace`` (``?``), ``remove`` (drop), ``space`` or ``keep`` for
        unsupported glyphs that are not in the catalog.
    preserve_ansi:
        Keep ANSI escape sequences when color is enabled; when color is
        disabled they are always removed.
    upgrade_nerd:
        When nerd fonts are available, replace known catalog glyphs with their
        nerd-font equivalents.
    """
    caps = _resolve_caps(capabilities, mode)
    explicit = normalize_mode(mode)
    mode_name = explicit if explicit is not None else caps.glyph_mode
    unicode_ok = caps.unicode and mode_name != "ascii"
    nerd_ok = caps.nerd_font and mode_name != "ascii"
    ascii_map = char_to_ascii_map()
    nerd_map = char_to_nerd_map() if (upgrade_nerd and nerd_ok) else {}

    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\x1b":
            # Parse CSI sequence: ESC [ params... final
            if i + 1 < n and text[i + 1] == "[":
                j = i + 2
                while j < n and not ("@" <= text[j] <= "~"):
                    j += 1
                if j < n and text[j] == "m":
                    if preserve_ansi and caps.color:
                        out.append(text[i : j + 1])
                    i = j + 1
                    continue
                # Non-SGR CSI (cursor movement, erase, etc.) is stripped.
                i = min(n, j + 1)
                continue
            # OSC / other escape sequences
            if i + 1 < n and text[i + 1] == "]":
                j = i + 2
                while j < n and text[j] != "\x07":
                    if text[j] == "\x1b" and j + 1 < n and text[j + 1] == "\\":
                        j += 1
                        break
                    j += 1
                i = min(n, j + 1)
                continue
            i += 1
            continue
        i += 1
        cp = ord(ch)
        if cp < 0x80:
            if ch in ("\n", "\r", "\t"):
                out.append(ch)
            elif cp < 0x20 or cp == 0x7F:
                # Drop other control characters.
                continue
            else:
                out.append(ch)
            continue
        # Zero-width joiners / variation selectors are only useful with unicode.
        if cp in (0x200B, 0x200C, 0x200D, 0xFE0E, 0xFE0F, 0xFEFF):
            if unicode_ok:
                out.append(ch)
            continue
        if not unicode_ok:
            if ch in ascii_map:
                out.append(ascii_map[ch])
            else:
                out.append(_unknown_fallback(ch, fallback))
            continue
        if is_private_use(ch) and not nerd_ok:
            if ch in ascii_map:
                out.append(ascii_map[ch])
            else:
                out.append(_unknown_fallback(ch, fallback))
            continue
        if ch in nerd_map:
            out.append(nerd_map[ch])
        else:
            out.append(ch)
    return "".join(out)


def sanitize(
    text: str,
    target: Optional[Union[TerminalCapabilities, str]] = None,
    fallback: str = "replace",
    **kwargs,
) -> str:
    """Convenience entry point accepting a GlyphSet, capabilities, or mode string."""
    caps = kwargs.pop("capabilities", None)
    mode = kwargs.pop("mode", None)
    if target is not None:
        if isinstance(target, TerminalCapabilities):
            caps = target
        elif hasattr(target, "capabilities") and hasattr(target, "mode"):
            caps = target.capabilities
            mode = mode or target.mode
        elif isinstance(target, str):
            mode = target
        else:
            raise TypeError("sanitize target must be capabilities, glyphset or mode string")
    return sanitize_text(text, capabilities=caps, mode=mode, fallback=fallback, **kwargs)


def strip_unavailable(
    text: str,
    capabilities: Optional[TerminalCapabilities] = None,
    mode: Optional[str] = None,
    preserve_ansi: bool = True,
) -> str:
    """Remove glyphs the terminal cannot display (no ``?`` replacement)."""
    return sanitize_text(
        text,
        capabilities=capabilities,
        mode=mode,
        fallback="remove",
        preserve_ansi=preserve_ansi,
    )


def to_ascii(text: str, fallback: str = "replace") -> str:
    """Force text into pure printable ASCII using the catalog fallback map."""
    return sanitize_text(text, capabilities=TerminalCapabilities(glyph_mode="ascii", unicode=False, color=False), fallback=fallback, preserve_ansi=False)


def strip_ansi(text: str) -> str:
    """Remove ANSI escape sequences from ``text``."""
    out = []
    i = 0
    n = len(text)
    while i < n:
        ch = text[i]
        if ch == "\x1b":
            if i + 1 < n and text[i + 1] == "[":
                j = i + 2
                while j < n and not ("@" <= text[j] <= "~"):
                    j += 1
                i = min(n, j + 1)
                continue
            if i + 1 < n and text[i + 1] == "]":
                j = i + 2
                while j < n and text[j] != "\x07":
                    j += 1
                i = min(n, j + 1)
                continue
            i += 2
            continue
        out.append(ch)
        i += 1
    return "".join(out)


def sanitize_glyph(name: str, mode: str = "unicode", capabilities: Optional[TerminalCapabilities] = None) -> str:
    """Return a single glyph safe for ``mode``/capabilities."""
    try:
        glyph = get_glyph(name)
    except KeyError:
        return sanitize_text(name, capabilities=capabilities, mode=mode, preserve_ansi=False)
    caps = _resolve_caps(capabilities, mode)
    if caps.glyph_mode == "ascii" or not caps.unicode:
        return glyph.ascii
    if caps.glyph_mode == "nerd" and caps.nerd_font:
        return glyph.for_mode("nerd")
    return glyph.unicode


def sanitize_lines(
    lines: Iterable[str],
    capabilities: Optional[TerminalCapabilities] = None,
    mode: Optional[str] = None,
    **kwargs,
) -> list:
    return [sanitize_text(line, capabilities=capabilities, mode=mode, **kwargs) for line in lines]


__all__ = [
    "sanitize",
    "sanitize_glyph",
    "sanitize_lines",
    "sanitize_text",
    "strip_ansi",
    "strip_unavailable",
    "to_ascii",
]

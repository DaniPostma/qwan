"""Unicode width tables and wcwidth-like helpers for terminal glyphs.

The table is intentionally self-contained: no external ``wcwidth`` package is
required.  Widths follow UAX #11 East Asian Width with combining marks and
control characters yielding zero columns.  Ambiguous characters default to a
width of one column and can be configured to two columns for CJK terminals.
"""

from __future__ import annotations

from typing import Iterable, List, Optional, Sequence, Tuple

Range = Tuple[int, int]

# East Asian Wide (W) and Fullwidth (F).
WIDE_RANGES: Tuple[Range, ...] = (
    (0x1100, 0x115F),
    (0x231A, 0x231B),
    (0x2329, 0x232A),
    (0x23E9, 0x23EC),
    (0x23F0, 0x23F0),
    (0x23F3, 0x23F3),
    (0x25FD, 0x25FE),
    (0x2614, 0x2615),
    (0x2648, 0x2653),
    (0x267F, 0x267F),
    (0x2693, 0x2693),
    (0x26A1, 0x26A1),
    (0x26AA, 0x26AB),
    (0x26BD, 0x26BE),
    (0x26C4, 0x26C5),
    (0x26CE, 0x26CE),
    (0x26D4, 0x26D4),
    (0x26EA, 0x26EA),
    (0x26F2, 0x26F3),
    (0x26F5, 0x26F5),
    (0x26FA, 0x26FA),
    (0x26FD, 0x26FD),
    (0x2705, 0x2705),
    (0x270A, 0x270B),
    (0x2728, 0x2728),
    (0x274C, 0x274C),
    (0x274E, 0x274E),
    (0x2753, 0x2755),
    (0x2757, 0x2757),
    (0x2795, 0x2797),
    (0x27B0, 0x27B0),
    (0x27BF, 0x27BF),
    (0x2B1B, 0x2B1C),
    (0x2B50, 0x2B50),
    (0x2B55, 0x2B55),
    (0x2E80, 0x303E),
    (0x3041, 0x33FF),
    (0x3400, 0x4DBF),
    (0x4E00, 0x9FFF),
    (0xA000, 0xA4CF),
    (0xA960, 0xA97F),
    (0xAC00, 0xD7A3),
    (0xF900, 0xFAFF),
    (0xFE10, 0xFE19),
    (0xFE30, 0xFE6F),
    (0xFF00, 0xFF60),
    (0xFFE0, 0xFFE6),
    (0x16FE0, 0x16FE4),
    (0x17000, 0x18CD5),
    (0x1B000, 0x1B2FB),
    (0x1F004, 0x1F004),
    (0x1F0CF, 0x1F0CF),
    (0x1F18E, 0x1F18E),
    (0x1F191, 0x1F19A),
    (0x1F200, 0x1F202),
    (0x1F210, 0x1F23B),
    (0x1F240, 0x1F248),
    (0x1F250, 0x1F251),
    (0x1F300, 0x1F64F),
    (0x1F680, 0x1F6FF),
    (0x1F7E0, 0x1F7EB),
    (0x1F900, 0x1F9FF),
    (0x1FA70, 0x1FAFF),
    (0x20000, 0x3FFFD),
)

# East Asian Ambiguous (A) characters used by the glyph set (box drawing,
# block elements, arrows, geometric shapes, common symbols, Greek/Cyrillic).
AMBIGUOUS_RANGES: Tuple[Range, ...] = (
    (0x00A1, 0x00A1),
    (0x00A4, 0x00A4),
    (0x00A7, 0x00A8),
    (0x00AA, 0x00AA),
    (0x00AD, 0x00AE),
    (0x00B0, 0x00B4),
    (0x00B6, 0x00BA),
    (0x00BC, 0x00BF),
    (0x00D7, 0x00D7),
    (0x00F7, 0x00F7),
    (0x0391, 0x03A9),
    (0x03B1, 0x03C9),
    (0x0401, 0x0401),
    (0x0410, 0x044F),
    (0x0451, 0x0451),
    (0x2010, 0x2010),
    (0x2013, 0x2016),
    (0x2018, 0x2019),
    (0x201C, 0x201D),
    (0x2020, 0x2022),
    (0x2024, 0x2027),
    (0x2030, 0x2030),
    (0x2032, 0x2033),
    (0x2035, 0x2035),
    (0x203B, 0x203B),
    (0x203E, 0x203E),
    (0x2074, 0x2074),
    (0x207F, 0x207F),
    (0x2081, 0x2084),
    (0x20AC, 0x20AC),
    (0x2103, 0x2103),
    (0x2105, 0x2105),
    (0x2109, 0x2109),
    (0x2113, 0x2113),
    (0x2116, 0x2116),
    (0x2121, 0x2122),
    (0x2126, 0x2126),
    (0x212B, 0x212B),
    (0x2139, 0x2139),
    (0x2153, 0x2154),
    (0x215B, 0x215E),
    (0x2160, 0x216B),
    (0x2170, 0x2179),
    (0x2189, 0x2189),
    (0x2190, 0x2199),
    (0x21B8, 0x21B9),
    (0x21D2, 0x21D2),
    (0x21D4, 0x21D4),
    (0x21E7, 0x21E7),
    (0x2200, 0x2200),
    (0x2202, 0x2203),
    (0x2207, 0x2208),
    (0x220B, 0x220B),
    (0x220F, 0x220F),
    (0x2211, 0x2211),
    (0x2215, 0x2215),
    (0x221A, 0x221A),
    (0x221D, 0x2220),
    (0x2223, 0x2223),
    (0x2225, 0x2225),
    (0x2227, 0x222C),
    (0x222E, 0x222E),
    (0x2234, 0x2237),
    (0x223C, 0x223D),
    (0x2248, 0x2248),
    (0x224C, 0x224C),
    (0x2252, 0x2252),
    (0x2260, 0x2261),
    (0x2264, 0x2267),
    (0x226A, 0x226B),
    (0x226E, 0x226F),
    (0x2282, 0x2283),
    (0x2286, 0x2287),
    (0x2295, 0x2295),
    (0x2299, 0x2299),
    (0x22A5, 0x22A5),
    (0x22BF, 0x22BF),
    (0x22DA, 0x22DB),
    (0x2312, 0x2312),
    (0x2460, 0x24E9),
    (0x24EB, 0x24FF),
    (0x2500, 0x254B),
    (0x2550, 0x2573),
    (0x2580, 0x2595),
    (0x25A0, 0x25B9),
    (0x25BC, 0x25C8),
    (0x25CB, 0x25CB),
    (0x25CE, 0x25D1),
    (0x25E2, 0x25E5),
    (0x25EF, 0x25EF),
    (0x2600, 0x2606),
    (0x2609, 0x2609),
    (0x260E, 0x260F),
    (0x261C, 0x261C),
    (0x261E, 0x261E),
    (0x2640, 0x2640),
    (0x2642, 0x2642),
    (0x2660, 0x2661),
    (0x2663, 0x2665),
    (0x2667, 0x266A),
    (0x266C, 0x266D),
    (0x266F, 0x266F),
    (0x2699, 0x2699),
    (0x269E, 0x269F),
    (0x26A0, 0x26A0),
    (0x26BF, 0x26BF),
    (0x26C6, 0x26CD),
    (0x26CF, 0x26D3),
    (0x26D5, 0x26E1),
    (0x26E3, 0x26E3),
    (0x26E8, 0x26E9),
    (0x26EB, 0x26F1),
    (0x26F4, 0x26F4),
    (0x26F6, 0x26F9),
    (0x26FB, 0x26FC),
    (0x26FE, 0x26FF),
    (0x2700, 0x2704),
    (0x2706, 0x2709),
    (0x270C, 0x2727),
    (0x2729, 0x274B),
    (0x274D, 0x274D),
    (0x274F, 0x2752),
    (0x2756, 0x2756),
    (0x2758, 0x275E),
    (0x2761, 0x2767),
    (0x2776, 0x2794),
    (0x2798, 0x27AF),
    (0x27B1, 0x27BE),
    (0x27C0, 0x27FF),
    (0x2B56, 0x2B59),
    (0x3248, 0x324F),
    (0xE000, 0xF8FF),
    (0xFE00, 0xFE0F),
    (0xFFFD, 0xFFFD),
    (0x1F100, 0x1F10A),
    (0x1F110, 0x1F12D),
    (0x1F130, 0x1F169),
    (0x1F170, 0x1F19A),
)

# Combining marks, format characters and variation selectors: zero width.
ZERO_WIDTH_RANGES: Tuple[Range, ...] = (
    (0x0000, 0x001F),
    (0x007F, 0x009F),
    (0x00AD, 0x00AD),
    (0x0300, 0x036F),
    (0x0483, 0x0489),
    (0x0591, 0x05BD),
    (0x05BF, 0x05BF),
    (0x05C1, 0x05C2),
    (0x05C4, 0x05C5),
    (0x05C7, 0x05C7),
    (0x0610, 0x061A),
    (0x064B, 0x065F),
    (0x0670, 0x0670),
    (0x06D6, 0x06DC),
    (0x06DF, 0x06E4),
    (0x06E7, 0x06E8),
    (0x06EA, 0x06ED),
    (0x0E31, 0x0E31),
    (0x0E34, 0x0E3A),
    (0x0E47, 0x0E4E),
    (0x1AB0, 0x1AFF),
    (0x1DC0, 0x1DFF),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x2064),
    (0x2066, 0x206F),
    (0x20D0, 0x20F0),
    (0xFE00, 0xFE0F),
    (0xFE20, 0xFE2F),
    (0xFEFF, 0xFEFF),
    (0xE0100, 0xE01EF),
)


def _in_ranges(cp: int, ranges: Sequence[Range]) -> bool:
    lo = 0
    hi = len(ranges) - 1
    while lo <= hi:
        mid = (lo + hi) // 2
        start, end = ranges[mid]
        if cp < start:
            hi = mid - 1
        elif cp > end:
            lo = mid + 1
        else:
            return True
    return False


def is_combining(ch: str) -> bool:
    """Return True for combining marks and zero-width format characters."""
    if not ch:
        return False
    cp = ord(ch[0])
    if cp in (0x09, 0x0A, 0x0D):
        return False
    return _in_ranges(cp, ZERO_WIDTH_RANGES)


def is_wide(ch: str) -> bool:
    """Return True for East Asian Wide/Fullwidth characters (emoji included)."""
    if not ch:
        return False
    return _in_ranges(ord(ch[0]), WIDE_RANGES)


def is_ambiguous(ch: str) -> bool:
    """Return True for East Asian Ambiguous characters."""
    if not ch:
        return False
    return _in_ranges(ord(ch[0]), AMBIGUOUS_RANGES)


def is_private_use(ch: str) -> bool:
    """Return True for BMP private-use characters (nerd-font icon area)."""
    if not ch:
        return False
    cp = ord(ch[0])
    return 0xE000 <= cp <= 0xF8FF or 0xF0000 <= cp <= 0xFFFFD or 0x100000 <= cp <= 0x10FFFD


def char_width(ch: str, ambiguous_width: int = 1) -> int:
    """Return terminal cell width for a single character.

    ``ambiguous_width`` is normally 1; set to 2 on terminals configured with
    East Asian Ambiguous width.
    """
    if not ch:
        return 0
    cp = ord(ch[0])
    if cp == 0:
        return 0
    if cp in (0x09,):
        return 0
    if cp in (0x0A, 0x0D):
        return 0
    if _in_ranges(cp, ZERO_WIDTH_RANGES):
        return 0
    if _in_ranges(cp, WIDE_RANGES):
        return 2
    if ambiguous_width == 2 and _in_ranges(cp, AMBIGUOUS_RANGES):
        return 2
    return 1


def text_width(text: str, ambiguous_width: int = 1) -> int:
    """Return display width of ``text`` in terminal cells."""
    return sum(char_width(ch, ambiguous_width) for ch in text)


def iter_cells(text: str, ambiguous_width: int = 1) -> Iterable[int]:
    """Yield the width of each character in ``text``."""
    for ch in text:
        yield char_width(ch, ambiguous_width)


def truncate_text(text: str, width: int, ellipsis: str = "", ambiguous_width: int = 1) -> str:
    """Truncate ``text`` to at most ``width`` cells, optionally appending ellipsis."""
    if width <= 0:
        return ""
    if text_width(text, ambiguous_width) <= width:
        return text
    ell_w = text_width(ellipsis, ambiguous_width)
    limit = max(0, width - ell_w) if ellipsis else width
    out: List[str] = []
    used = 0
    for ch in text:
        w = char_width(ch, ambiguous_width)
        if used + w > limit:
            break
        out.append(ch)
        used += w
    return "".join(out) + (ellipsis if ell_w <= width else "")


def truncate_ansi(text: str, width: int, ellipsis: str = "", ambiguous_width: int = 1) -> str:
    """Truncate text preserving ANSI SGR sequences (used after gradient styling)."""
    if width <= 0:
        return ""
    ell_w = text_width(ellipsis, ambiguous_width)
    limit = max(0, width - ell_w) if ellipsis else width
    out: List[str] = []
    used = 0
    i = 0
    n = len(text)
    visible = 0
    while i < n:
        ch = text[i]
        if ch == "\x1b" and i + 1 < n and text[i + 1] == "[":
            j = i + 2
            while j < n and not ("@" <= text[j] <= "~"):
                j += 1
            if j < n:
                out.append(text[i : j + 1])
                i = j + 1
                continue
        if used + char_width(ch, ambiguous_width) > limit:
            break
        out.append(ch)
        used += char_width(ch, ambiguous_width)
        visible += 1
        i += 1
    if ell_w <= width:
        out.append(ellipsis)
    if any(c == "\x1b" for c in out):
        out.append("\x1b[0m")
    return "".join(out)


def pad_text(
    text: str,
    width: int,
    align: str = "left",
    fill: str = " ",
    ambiguous_width: int = 1,
) -> str:
    """Pad ``text`` to ``width`` cells. ``align`` is left/right/center."""
    w = text_width(text, ambiguous_width)
    if w >= width:
        return text
    gap = width - w
    fill_ch = fill[:1] or " "
    if align == "right":
        return fill_ch * gap + text
    if align == "center":
        left = gap // 2
        return fill_ch * left + text + fill_ch * (gap - left)
    return text + fill_ch * gap


def display_slice(text: str, start: int, width: int, ambiguous_width: int = 1) -> str:
    """Return the visible slice ``[start, start+width)`` measured in cells."""
    out: List[str] = []
    pos = 0
    end = start + width
    for ch in text:
        w = char_width(ch, ambiguous_width)
        nxt = pos + w
        if w and nxt > start and nxt <= end:
            out.append(ch)
        pos = nxt
        if pos >= end:
            break
    return "".join(out)


def width_table(chars: Iterable[str]) -> dict:
    """Return ``{char: {"width", "ambiguous", "wide"}}`` for ``chars``."""
    table = {}
    for ch in chars:
        table[ch] = {
            "width": char_width(ch),
            "ambiguous": is_ambiguous(ch),
            "wide": is_wide(ch),
        }
    return table


__all__ = [
    "AMBIGUOUS_RANGES",
    "WIDE_RANGES",
    "ZERO_WIDTH_RANGES",
    "char_width",
    "display_slice",
    "is_ambiguous",
    "is_combining",
    "is_private_use",
    "is_wide",
    "iter_cells",
    "pad_text",
    "text_width",
    "truncate_ansi",
    "truncate_text",
    "width_table",
]

"""Self-contained Unicode display-width tables and cell helpers.

The module is stdlib-only and follows UAX #11 East Asian Width plus terminal
conventions for combining marks, variation selectors, emoji modifiers, ZWJ
emoji sequences and regional-indicator flags:

* combining / format / control characters are zero cells;
* East Asian Wide (W) and Fullwidth (F) are two cells;
* East Asian Ambiguous (A) defaults to one cell and can be set to two for
  CJK/ambiguous-wide terminals;
* emoji bases and emoji presentation sequences are two cells;
* a ZWJ sequence is one grapheme cluster of width two.

All helpers accept ``ambiguous_width`` so layout code can honour the
``QWAN_AMBIGUOUS_WIDTH`` capability setting without global state.
"""

from __future__ import annotations

from typing import Dict, Iterable, Iterator, List, Optional, Sequence, Tuple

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

# Emoji base ranges used for width-2 clustering even when codepoints are not
# in the East Asian Wide table (presentation selectors, pictographs, extras).
EMOJI_RANGES: Tuple[Range, ...] = (
    (0x1F000, 0x1F0FF),
    (0x1F100, 0x1F1FF),
    (0x1F200, 0x1F2FF),
    (0x1F300, 0x1F5FF),
    (0x1F600, 0x1F64F),
    (0x1F680, 0x1F6FF),
    (0x1F700, 0x1FAFF),
    (0x2600, 0x26FF),
    (0x2700, 0x27BF),
    (0x231A, 0x231B),
    (0x23E9, 0x23EC),
    (0x23F0, 0x23F0),
    (0x23F3, 0x23F3),
    (0x25FD, 0x25FE),
    (0x2B50, 0x2B50),
    (0x2B55, 0x2B55),
    (0xFE0F, 0xFE0F),
)

# East Asian Ambiguous ranges (box drawing, block elements, arrows, geometric
# shapes, Greek/Cyrillic, punctuation used by the glyph set).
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
    (0x2500, 0x2573),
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

# Combining marks, format characters, variation selectors and controls.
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
    (0x0711, 0x0711),
    (0x0730, 0x074A),
    (0x07A6, 0x07B0),
    (0x07EB, 0x07F3),
    (0x0816, 0x0819),
    (0x081B, 0x0823),
    (0x0825, 0x0827),
    (0x0829, 0x082D),
    (0x0859, 0x085B),
    (0x08D3, 0x08E1),
    (0x08E3, 0x0902),
    (0x093A, 0x093A),
    (0x093C, 0x093C),
    (0x0941, 0x0948),
    (0x094D, 0x094D),
    (0x0951, 0x0957),
    (0x0962, 0x0963),
    (0x0981, 0x0981),
    (0x09BC, 0x09BC),
    (0x09C1, 0x09C4),
    (0x09CD, 0x09CD),
    (0x09E2, 0x09E3),
    (0x0A01, 0x0A02),
    (0x0A3C, 0x0A3C),
    (0x0A41, 0x0A42),
    (0x0A47, 0x0A48),
    (0x0A4B, 0x0A4D),
    (0x0A51, 0x0A51),
    (0x0A70, 0x0A71),
    (0x0A75, 0x0A75),
    (0x0A81, 0x0A82),
    (0x0ABC, 0x0ABC),
    (0x0AC1, 0x0AC5),
    (0x0AC7, 0x0AC8),
    (0x0ACD, 0x0ACD),
    (0x0AE2, 0x0AE3),
    (0x0B01, 0x0B01),
    (0x0B3C, 0x0B3C),
    (0x0B3F, 0x0B3F),
    (0x0B41, 0x0B44),
    (0x0B4D, 0x0B4D),
    (0x0B56, 0x0B56),
    (0x0B62, 0x0B63),
    (0x0B82, 0x0B82),
    (0x0BC0, 0x0BC0),
    (0x0BCD, 0x0BCD),
    (0x0C00, 0x0C00),
    (0x0C3E, 0x0C40),
    (0x0C46, 0x0C48),
    (0x0C4A, 0x0C4D),
    (0x0C55, 0x0C56),
    (0x0C62, 0x0C63),
    (0x0C81, 0x0C81),
    (0x0CBC, 0x0CBC),
    (0x0CBF, 0x0CBF),
    (0x0CC6, 0x0CC6),
    (0x0CCC, 0x0CCD),
    (0x0CE2, 0x0CE3),
    (0x0D00, 0x0D01),
    (0x0D3B, 0x0D3C),
    (0x0D41, 0x0D44),
    (0x0D4D, 0x0D4D),
    (0x0D62, 0x0D63),
    (0x0DCA, 0x0DCA),
    (0x0DD2, 0x0DD4),
    (0x0DD6, 0x0DD6),
    (0x0E31, 0x0E31),
    (0x0E34, 0x0E3A),
    (0x0E47, 0x0E4E),
    (0x0EB1, 0x0EB1),
    (0x0EB4, 0x0EBC),
    (0x0EC8, 0x0ECD),
    (0x0F18, 0x0F19),
    (0x0F35, 0x0F35),
    (0x0F37, 0x0F37),
    (0x0F39, 0x0F39),
    (0x0F71, 0x0F7E),
    (0x0F80, 0x0F84),
    (0x0F86, 0x0F87),
    (0x0F8D, 0x0F97),
    (0x0F99, 0x0FBC),
    (0x0FC6, 0x0FC6),
    (0x102D, 0x1030),
    (0x1032, 0x1037),
    (0x1039, 0x103A),
    (0x103D, 0x103E),
    (0x1058, 0x1059),
    (0x105E, 0x1060),
    (0x1071, 0x1074),
    (0x1082, 0x1082),
    (0x1085, 0x1086),
    (0x108D, 0x108D),
    (0x109D, 0x109D),
    (0x135D, 0x135F),
    (0x1712, 0x1714),
    (0x1732, 0x1734),
    (0x1752, 0x1753),
    (0x1772, 0x1773),
    (0x17B4, 0x17B5),
    (0x17B7, 0x17BD),
    (0x17C6, 0x17C6),
    (0x17C9, 0x17D3),
    (0x17DD, 0x17DD),
    (0x180B, 0x180E),
    (0x1885, 0x1886),
    (0x18A9, 0x18A9),
    (0x1920, 0x1922),
    (0x1927, 0x1928),
    (0x1932, 0x1932),
    (0x1939, 0x193B),
    (0x1A17, 0x1A18),
    (0x1A1B, 0x1A1B),
    (0x1A56, 0x1A56),
    (0x1A58, 0x1A5E),
    (0x1A60, 0x1A60),
    (0x1A62, 0x1A62),
    (0x1A65, 0x1A6C),
    (0x1A73, 0x1A7C),
    (0x1A7F, 0x1A7F),
    (0x1AB0, 0x1AFF),
    (0x1B00, 0x1B03),
    (0x1B34, 0x1B34),
    (0x1B36, 0x1B3A),
    (0x1B3C, 0x1B3C),
    (0x1B42, 0x1B42),
    (0x1B6B, 0x1B73),
    (0x1B80, 0x1B81),
    (0x1BA2, 0x1BA5),
    (0x1BA8, 0x1BA9),
    (0x1BAB, 0x1BAD),
    (0x1BE6, 0x1BE6),
    (0x1BE8, 0x1BE9),
    (0x1BED, 0x1BED),
    (0x1BEF, 0x1BF1),
    (0x1C2C, 0x1C33),
    (0x1C36, 0x1C37),
    (0x1CD0, 0x1CD2),
    (0x1CD4, 0x1CE0),
    (0x1CE2, 0x1CE8),
    (0x1CED, 0x1CED),
    (0x1CF4, 0x1CF4),
    (0x1CF8, 0x1CF9),
    (0x1DC0, 0x1DFF),
    (0x200B, 0x200F),
    (0x202A, 0x202E),
    (0x2060, 0x2064),
    (0x2066, 0x206F),
    (0x20D0, 0x20F0),
    (0x2CEF, 0x2CF1),
    (0x2D7F, 0x2D7F),
    (0x2DE0, 0x2DFF),
    (0x302A, 0x302D),
    (0x3099, 0x309A),
    (0xA66F, 0xA672),
    (0xA674, 0xA67D),
    (0xA69E, 0xA69F),
    (0xA6F0, 0xA6F1),
    (0xA802, 0xA802),
    (0xA806, 0xA806),
    (0xA80B, 0xA80B),
    (0xA825, 0xA826),
    (0xA8C4, 0xA8C5),
    (0xA8E0, 0xA8F1),
    (0xA926, 0xA92D),
    (0xA947, 0xA951),
    (0xA980, 0xA982),
    (0xA9B3, 0xA9B3),
    (0xA9B6, 0xA9B9),
    (0xA9BC, 0xA9BC),
    (0xA9E5, 0xA9E5),
    (0xAA29, 0xAA2E),
    (0xAA31, 0xAA32),
    (0xAA35, 0xAA36),
    (0xAA43, 0xAA43),
    (0xAA4C, 0xAA4C),
    (0xAA7C, 0xAA7C),
    (0xAAB0, 0xAAB0),
    (0xAAB2, 0xAAB4),
    (0xAAB7, 0xAAB8),
    (0xAABE, 0xAABF),
    (0xAAC1, 0xAAC1),
    (0xAAEC, 0xAAED),
    (0xAAF6, 0xAAF6),
    (0xABE5, 0xABE5),
    (0xABE8, 0xABE8),
    (0xABED, 0xABED),
    (0xFB1E, 0xFB1E),
    (0xFE00, 0xFE0F),
    (0xFE20, 0xFE2F),
    (0xFEFF, 0xFEFF),
    (0xFFF9, 0xFFFB),
    (0x101FD, 0x101FD),
    (0x102E0, 0x102E0),
    (0x10376, 0x1037A),
    (0x10A01, 0x10A03),
    (0x10A05, 0x10A06),
    (0x10A0C, 0x10A0F),
    (0x10A38, 0x10A3A),
    (0x10A3F, 0x10A3F),
    (0x10AE5, 0x10AE6),
    (0x10D24, 0x10D27),
    (0x11001, 0x11001),
    (0x11038, 0x11046),
    (0x1107F, 0x11081),
    (0x110B3, 0x110B6),
    (0x110B9, 0x110BA),
    (0x11100, 0x11102),
    (0x11127, 0x1112B),
    (0x1112D, 0x11134),
    (0x11173, 0x11173),
    (0x11180, 0x11181),
    (0x111B6, 0x111BE),
    (0x111CA, 0x111CC),
    (0x1122F, 0x11231),
    (0x11234, 0x11234),
    (0x11236, 0x11237),
    (0x1123E, 0x1123E),
    (0x112DF, 0x112DF),
    (0x112E3, 0x112EA),
    (0x11300, 0x11301),
    (0x1133B, 0x1133C),
    (0x11340, 0x11340),
    (0x11366, 0x1136C),
    (0x11370, 0x11374),
    (0x11438, 0x1143F),
    (0x11442, 0x11444),
    (0x11446, 0x11446),
    (0x1145E, 0x1145E),
    (0x114B3, 0x114B8),
    (0x114BA, 0x114BA),
    (0x114BF, 0x114C0),
    (0x114C2, 0x114C3),
    (0x115B2, 0x115B5),
    (0x115BC, 0x115BD),
    (0x115BF, 0x115C0),
    (0x115DC, 0x115DD),
    (0x11633, 0x1163A),
    (0x1163D, 0x1163D),
    (0x1163F, 0x11640),
    (0x116AB, 0x116AB),
    (0x116AD, 0x116AD),
    (0x116B0, 0x116B5),
    (0x116B7, 0x116B7),
    (0x1171D, 0x1171F),
    (0x11722, 0x11725),
    (0x11727, 0x1172B),
    (0x1182F, 0x11837),
    (0x11839, 0x1183A),
    (0x119D4, 0x119D7),
    (0x119DA, 0x119DB),
    (0x119E0, 0x119E0),
    (0x11A01, 0x11A0A),
    (0x11A33, 0x11A38),
    (0x11A3B, 0x11A3E),
    (0x11A47, 0x11A47),
    (0x11A51, 0x11A56),
    (0x11A59, 0x11A5B),
    (0x11A8A, 0x11A96),
    (0x11A98, 0x11A99),
    (0x11C30, 0x11C36),
    (0x11C38, 0x11C3D),
    (0x11C3F, 0x11C3F),
    (0x11C92, 0x11CA7),
    (0x11CAA, 0x11CB0),
    (0x11CB2, 0x11CB3),
    (0x11CB5, 0x11CB6),
    (0x11D31, 0x11D36),
    (0x11D3A, 0x11D3A),
    (0x11D3C, 0x11D3D),
    (0x11D3F, 0x11D45),
    (0x11D47, 0x11D47),
    (0x11D90, 0x11D91),
    (0x11D95, 0x11D95),
    (0x11D97, 0x11D97),
    (0x11EF3, 0x11EF4),
    (0x16AF0, 0x16AF4),
    (0x16B30, 0x16B36),
    (0x16F4F, 0x16F4F),
    (0x16F8F, 0x16F92),
    (0x1BC9D, 0x1BC9E),
    (0x1BCA0, 0x1BCA3),
    (0x1D167, 0x1D169),
    (0x1D173, 0x1D182),
    (0x1D185, 0x1D18B),
    (0x1D1AA, 0x1D1AD),
    (0x1D242, 0x1D244),
    (0x1DA00, 0x1DA36),
    (0x1DA3B, 0x1DA6C),
    (0x1DA75, 0x1DA75),
    (0x1DA84, 0x1DA84),
    (0x1DA9B, 0x1DA9F),
    (0x1DAA1, 0x1DAAF),
    (0x1E000, 0x1E006),
    (0x1E008, 0x1E018),
    (0x1E01B, 0x1E021),
    (0x1E023, 0x1E024),
    (0x1E026, 0x1E02A),
    (0x1E130, 0x1E136),
    (0x1E2EC, 0x1E2EF),
    (0x1E8D0, 0x1E8D6),
    (0x1E944, 0x1E94A),
    (0xE0100, 0xE01EF),
)

EMOJI_MODIFIER_RANGE: Range = (0x1F3FB, 0x1F3FF)
REGIONAL_INDICATOR_RANGE: Range = (0x1F1E6, 0x1F1FF)
ZWJ = 0x200D
VS15 = 0xFE0E
VS16 = 0xFE0F
KEYCAP = 0x20E3


def _in_ranges(cp: int, ranges: Sequence[Range]) -> bool:
    lo, hi = 0, len(ranges) - 1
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


def _sorted_ranges(ranges: Iterable[Range]) -> Tuple[Range, ...]:
    ordered = sorted(ranges)
    merged: List[Range] = []
    for start, end in ordered:
        if merged and start <= merged[-1][1] + 1:
            merged[-1] = (merged[-1][0], max(merged[-1][1], end))
        else:
            merged.append((start, end))
    return tuple(merged)


_WIDE = _sorted_ranges(WIDE_RANGES)
_AMBIGUOUS = _sorted_ranges(AMBIGUOUS_RANGES)
_ZERO = _sorted_ranges(ZERO_WIDTH_RANGES)
_EMOJI = _sorted_ranges(EMOJI_RANGES)


def is_combining(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch[0])
    if _in_ranges(cp, _ZERO):
        return True
    return False


def is_variation_selector(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch[0])
    return cp in (VS15, VS16) or 0xFE00 <= cp <= 0xFE0F or 0xE0100 <= cp <= 0xE01EF


def is_emoji(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch[0])
    if 0x1F1E6 <= cp <= 0x1F1FF:
        return True
    return _in_ranges(cp, _EMOJI)


def is_emoji_modifier(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch[0])
    return EMOJI_MODIFIER_RANGE[0] <= cp <= EMOJI_MODIFIER_RANGE[1]


def is_regional_indicator(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch[0])
    return REGIONAL_INDICATOR_RANGE[0] <= cp <= REGIONAL_INDICATOR_RANGE[1]


def is_wide(ch: str) -> bool:
    if not ch:
        return False
    return _in_ranges(ord(ch[0]), _WIDE)


def is_ambiguous(ch: str) -> bool:
    if not ch:
        return False
    return _in_ranges(ord(ch[0]), _AMBIGUOUS)


def is_private_use(ch: str) -> bool:
    if not ch:
        return False
    cp = ord(ch[0])
    return 0xE000 <= cp <= 0xF8FF or 0xF0000 <= cp <= 0xFFFFD or 0x100000 <= cp <= 0x10FFFD


def char_width(ch: str, ambiguous_width: int = 1) -> int:
    """Terminal cell width of a single character (0, 1, or 2)."""
    if not ch:
        return 0
    cp = ord(ch[0])
    if cp == ZWJ:
        return 0
    if cp == VS16:
        return 0
    if cp == VS15:
        return 0
    if cp == KEYCAP:
        return 0
    if is_emoji_modifier(ch):
        return 0
    if cp < 0x20 or 0x7F <= cp <= 0x9F:
        return 0
    if cp < 0x7F:
        return 1
    if _in_ranges(cp, _ZERO):
        return 0
    if is_regional_indicator(ch):
        return 1  # pairs are combined to width 2 by split_clusters
    if _in_ranges(cp, _EMOJI) and not (0x2600 <= cp <= 0x27BF and cp not in (0x231A, 0x231B, 0x23E9, 0x23EA, 0x23EB, 0x23EC, 0x23F0, 0x23F3, 0x25FD, 0x25FE, 0x2B50, 0x2B55)):
        return 2
    if _in_ranges(cp, _WIDE):
        return 2
    if _in_ranges(cp, _AMBIGUOUS):
        return 2 if ambiguous_width == 2 else 1
    return 1


def split_clusters(text: str) -> List[str]:
    """Split *text* into terminal grapheme-ish clusters.

    Combining marks, variation selectors and emoji modifiers attach to their
    base; ZWJ joins the following base into the same cluster; regional
    indicator pairs form a flag cluster.
    """
    if not text:
        return []
    clusters: List[str] = []
    current = ""
    pending_ri = False
    i = 0
    length = len(text)
    while i < length:
        ch = text[i]
        cp = ord(ch)
        if not current:
            current = ch
            pending_ri = is_regional_indicator(ch)
            i += 1
            continue
        attach = False
        if cp == ZWJ:
            attach = True
        elif cp in (VS15, VS16, KEYCAP) or is_variation_selector(ch) or is_emoji_modifier(ch):
            attach = True
        elif _in_ranges(cp, _ZERO):
            attach = True
        elif current.endswith("\u200d"):
            attach = True
        elif pending_ri and is_regional_indicator(ch) and len(current) == 1:
            attach = True
            pending_ri = False
        if attach:
            current += ch
            i += 1
        else:
            clusters.append(current)
            current = ch
            pending_ri = is_regional_indicator(ch)
            i += 1
    if current:
        clusters.append(current)
    return clusters


def cluster_width(cluster: str, ambiguous_width: int = 1) -> int:
    """Display width of one cluster produced by :func:`split_clusters`."""
    if not cluster:
        return 0
    if ZWJ in cluster or VS16 in cluster:
        # Emoji presentation / ZWJ sequence: one double-width grapheme unless
        # it is plain ASCII text with a stray selector.
        if any(is_emoji(c) or ord(c) >= 0x2000 for c in cluster if c != "\u200d"):
            return 2
    if len(cluster) >= 2 and is_regional_indicator(cluster[0]) and is_regional_indicator(cluster[1]):
        return 2
    if KEYCAP in cluster:
        return 2
    total = 0
    base_seen = False
    for ch in cluster:
        cp = ord(ch)
        if cp == ZWJ or is_variation_selector(ch) or cp == KEYCAP or is_emoji_modifier(ch):
            continue
        if _in_ranges(cp, _ZERO):
            continue
        if cp < 0x20 or 0x7F <= cp <= 0x9F:
            continue
        base_seen = True
        if _in_ranges(cp, _EMOJI) and not (0x2600 <= cp <= 0x27BF and cp not in (0x231A, 0x231B, 0x23E9, 0x23EA, 0x23EB, 0x23EC, 0x23F0, 0x23F3, 0x25FD, 0x25FE, 0x2B50, 0x2B55)):
            return 2
        if _in_ranges(cp, _WIDE):
            return 2
        if _in_ranges(cp, _AMBIGUOUS):
            total += 2 if ambiguous_width == 2 else 1
        else:
            total += 1
    if not base_seen:
        return 0
    return max(1, total)


def text_width(text: str, ambiguous_width: int = 1) -> int:
    """Display width of *text* in terminal cells."""
    if not text:
        return 0
    return sum(cluster_width(c, ambiguous_width) for c in split_clusters(str(text)))


def iter_cells(text: str, ambiguous_width: int = 1) -> Iterator[Tuple[str, int]]:
    """Yield ``(cluster, width)`` pairs for *text*."""
    for cluster in split_clusters(str(text)):
        yield cluster, cluster_width(cluster, ambiguous_width)


def display_slice(text: str, start: int, width: int, ambiguous_width: int = 1, pad: bool = False, fill: str = " ") -> str:
    """Return the portion of *text* occupying cells ``[start, start+width)``."""
    if width <= 0:
        return ""
    out: List[str] = []
    pos = 0
    end = start + width
    used = 0
    for cluster in split_clusters(str(text)):
        w = cluster_width(cluster, ambiguous_width)
        if w == 0:
            if out and pos >= start:
                out.append(cluster)
            continue
        if pos + w <= start:
            pos += w
            continue
        if pos >= end:
            break
        if pos < start or pos + w > end:
            # A wide cluster straddles the cut: represent the clipped part by
            # a space so layout columns stay aligned.
            if pos < start:
                pos += w
                continue
            used += 1
            out.append(fill)
            pos += w
            continue
        out.append(cluster)
        used += w
        pos += w
    result = "".join(out)
    if pad:
        remaining = width - text_width(result, ambiguous_width)
        if remaining > 0:
            result += fill * remaining
    return result


def truncate_text(
    text: str,
    width: int,
    ellipsis: str = "…",
    ambiguous_width: int = 1,
    ascii_ellipsis: bool = False,
) -> str:
    """Truncate *text* on the right to at most *width* cells."""
    if width <= 0:
        return ""
    raw = str(text)
    if text_width(raw, ambiguous_width) <= width:
        return raw
    ell = "..." if ascii_ellipsis else ellipsis
    if text_width(ell, ambiguous_width) > width:
        ell = ""
    limit = width - text_width(ell, ambiguous_width)
    out: List[str] = []
    used = 0
    for cluster in split_clusters(raw):
        w = cluster_width(cluster, ambiguous_width)
        if w == 0:
            if out:
                out.append(cluster)
            continue
        if used + w > limit:
            break
        out.append(cluster)
        used += w
    return "".join(out).rstrip() + ell


def pad_text(text: str, width: int, align: str = "left", fill: str = " ", ambiguous_width: int = 1) -> str:
    """Pad or truncate *text* to exactly *width* cells."""
    if width <= 0:
        return ""
    if len(fill) != 1 or cluster_width(fill, ambiguous_width) != 1:
        fill = " "
    clipped = truncate_text(str(text), width, "", ambiguous_width)
    remaining = max(0, width - text_width(clipped, ambiguous_width))
    if align == "right":
        return fill * remaining + clipped
    if align == "center":
        left = remaining // 2
        return fill * left + clipped + fill * (remaining - left)
    return clipped + fill * remaining


def width_table() -> Dict[str, object]:
    """Return the raw width range tables for inspection or tooling."""
    return {
        "wide": list(_WIDE),
        "ambiguous": list(_AMBIGUOUS),
        "zero": list(_ZERO),
        "emoji": list(_EMOJI),
        "emoji_modifiers": [EMOJI_MODIFIER_RANGE],
        "regional_indicators": [REGIONAL_INDICATOR_RANGE],
    }


__all__ = [
    "AMBIGUOUS_RANGES",
    "EMOJI_RANGES",
    "WIDE_RANGES",
    "ZERO_WIDTH_RANGES",
    "char_width",
    "cluster_width",
    "display_slice",
    "is_ambiguous",
    "is_combining",
    "is_emoji",
    "is_emoji_modifier",
    "is_private_use",
    "is_regional_indicator",
    "is_variation_selector",
    "is_wide",
    "iter_cells",
    "pad_text",
    "split_clusters",
    "text_width",
    "truncate_text",
    "width_table",
]

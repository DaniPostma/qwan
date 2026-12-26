"""Canonical QWAN Studio glyph/icon catalog.

Every glyph entry carries three renderings:

* ``unicode`` – narrow-width Unicode default (Nerd Font code points are never
  in this column; emoji are avoided in the default set);
* ``ascii`` – pure printable-ASCII fallback (one or more characters);
* ``nerd`` – optional Nerd Font private-use glyph, used only in explicit
  ``nerd`` mode.

Categories: ``box``, ``arrows``, ``status``, ``brand``, ``charts``,
``retrieval``, ``ui``.  ``validate_catalog`` checks ASCII fallbacks are
printable ASCII and that names are unique.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple


CATEGORIES: Tuple[str, ...] = (
    "box",
    "arrows",
    "status",
    "brand",
    "charts",
    "retrieval",
    "ui",
)


@dataclass(frozen=True)
class Glyph:
    """One named glyph with Unicode, ASCII and opt-in Nerd Font variants."""

    name: str
    category: str
    unicode: str
    ascii: str
    nerd: str = ""
    description: str = ""
    ambiguous: bool = False

    def for_mode(self, mode: str) -> str:
        if mode == "ascii":
            return self.ascii
        if mode == "nerd":
            return self.nerd or self.unicode
        return self.unicode


_ENTRIES: List[Glyph] = []
_NAMES: set = set()


def _g(
    name: str,
    category: str,
    unicode: str,
    ascii_fallback: str,
    nerd: str = "",
    description: str = "",
    ambiguous: bool = False,
) -> None:
    if name in _NAMES:
        raise ValueError(f"duplicate glyph name: {name}")
    if category not in CATEGORIES:
        raise ValueError(f"unknown glyph category: {category}")
    if not ascii_fallback or any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in ascii_fallback):
        raise ValueError(f"ASCII fallback for {name!r} must be printable ASCII: {ascii_fallback!r}")
    _NAMES.add(name)
    _ENTRIES.append(
        Glyph(
            name=name,
            category=category,
            unicode=unicode,
            ascii=ascii_fallback,
            nerd=nerd,
            description=description,
            ambiguous=ambiguous,
        )
    )


# ---------------------------------------------------------------------------
# Box drawing — light
# ---------------------------------------------------------------------------
_g("box_h", "box", "─", "-", "", "light horizontal", True)
_g("box_v", "box", "│", "|", "", "light vertical", True)
_g("box_tl", "box", "┌", "+", "", "light top-left corner", True)
_g("box_tr", "box", "┐", "+", "", "light top-right corner", True)
_g("box_bl", "box", "└", "+", "", "light bottom-left corner", True)
_g("box_br", "box", "┘", "+", "", "light bottom-right corner", True)
_g("box_lt", "box", "├", "+", "", "light left tee", True)
_g("box_rt", "box", "┤", "+", "", "light right tee", True)
_g("box_tt", "box", "┬", "+", "", "light top tee", True)
_g("box_bt", "box", "┴", "+", "", "light bottom tee", True)
_g("box_cross", "box", "┼", "+", "", "light cross", True)

# Box drawing — rounded (QWAN default for panels/modals)
_g("box_rounded_tl", "box", "╭", "+", "", "rounded top-left", True)
_g("box_rounded_tr", "box", "╮", "+", "", "rounded top-right", True)
_g("box_rounded_bl", "box", "╰", "+", "", "rounded bottom-left", True)
_g("box_rounded_br", "box", "╯", "+", "", "rounded bottom-right", True)

# Box drawing — heavy
_g("box_heavy_h", "box", "━", "=", "", "heavy horizontal", True)
_g("box_heavy_v", "box", "┃", "|", "", "heavy vertical", True)
_g("box_heavy_tl", "box", "┏", "+", "", "heavy top-left", True)
_g("box_heavy_tr", "box", "┓", "+", "", "heavy top-right", True)
_g("box_heavy_bl", "box", "┗", "+", "", "heavy bottom-left", True)
_g("box_heavy_br", "box", "┛", "+", "", "heavy bottom-right", True)
_g("box_heavy_lt", "box", "┣", "+", "", "heavy left tee", True)
_g("box_heavy_rt", "box", "┫", "+", "", "heavy right tee", True)
_g("box_heavy_tt", "box", "┳", "+", "", "heavy top tee", True)
_g("box_heavy_bt", "box", "┻", "+", "", "heavy bottom tee", True)
_g("box_heavy_cross", "box", "╋", "+", "", "heavy cross", True)

# Box drawing — double
_g("box_double_h", "box", "═", "=", "", "double horizontal", True)
_g("box_double_v", "box", "║", "|", "", "double vertical", True)
_g("box_double_tl", "box", "╔", "+", "", "double top-left", True)
_g("box_double_tr", "box", "╗", "+", "", "double top-right", True)
_g("box_double_bl", "box", "╚", "+", "", "double bottom-left", True)
_g("box_double_br", "box", "╝", "+", "", "double bottom-right", True)
_g("box_double_lt", "box", "╠", "+", "", "double left tee", True)
_g("box_double_rt", "box", "╣", "+", "", "double right tee", True)
_g("box_double_tt", "box", "╦", "+", "", "double top tee", True)
_g("box_double_bt", "box", "╩", "+", "", "double bottom tee", True)
_g("box_double_cross", "box", "╬", "+", "", "double cross", True)

# Box drawing — mixed and dashed
_g("box_mixed_tl", "box", "╒", "+", "", "mixed top-left", True)
_g("box_mixed_tr", "box", "╕", "+", "", "mixed top-right", True)
_g("box_mixed_bl", "box", "╘", "+", "", "mixed bottom-left", True)
_g("box_mixed_br", "box", "╛", "+", "", "mixed bottom-right", True)
_g("box_mixed_lt", "box", "╞", "+", "", "mixed left tee", True)
_g("box_mixed_rt", "box", "╡", "+", "", "mixed right tee", True)
_g("box_mixed_tt", "box", "╤", "+", "", "mixed top tee", True)
_g("box_mixed_bt", "box", "╧", "+", "", "mixed bottom tee", True)
_g("box_mixed_cross", "box", "╪", "+", "", "mixed cross", True)
_g("box_dash_h", "box", "┄", "-", "", "dashed horizontal", True)
_g("box_dash_v", "box", "┊", ":", "", "dashed vertical", True)
_g("box_dash_tl", "box", "┌", "+", "", "dashed top-left", True)
_g("box_dash_tr", "box", "┐", "+", "", "dashed top-right", True)
_g("box_dash_bl", "box", "└", "+", "", "dashed bottom-left", True)
_g("box_dash_br", "box", "┘", "+", "", "dashed bottom-right", True)

# ---------------------------------------------------------------------------
# Arrows and pointers
# ---------------------------------------------------------------------------
_g("arrow_right", "arrows", "→", "->", "", "right arrow", True)
_g("arrow_left", "arrows", "←", "<-", "", "left arrow", True)
_g("arrow_up", "arrows", "↑", "^", "", "up arrow", True)
_g("arrow_down", "arrows", "↓", "v", "", "down arrow", True)
_g("arrow_up_right", "arrows", "↗", "/>", "", "north-east arrow", True)
_g("arrow_down_right", "arrows", "↘", "\\>", "", "south-east arrow", True)
_g("arrow_up_left", "arrows", "↖", "</", "", "north-west arrow", True)
_g("arrow_down_left", "arrows", "↙", "<\\", "", "south-west arrow", True)
_g("arrow_double_right", "arrows", "⇒", "=>", "", "double right arrow", True)
_g("arrow_double_left", "arrows", "⇐", "<=", "", "double left arrow", True)
_g("arrow_double_up", "arrows", "⇑", "^^", "", "double up arrow", True)
_g("arrow_double_down", "arrows", "⇓", "vv", "", "double down arrow", True)
_g("arrow_exchange", "arrows", "⇄", "<->", "", "exchange arrows", True)
_g("arrow_cycle", "arrows", "⟳", "@", "", "cycle / refresh arrow", True)
_g("arrow_return", "arrows", "↩", "<-", "", "return arrow", True)
_g("arrow_enter", "arrows", "⏎", "Enter", "", "enter key", True)
_g("arrow_fat_right", "arrows", "➜", "=>", "", "heavy right arrow", True)
_g("chevron_right", "arrows", "›", ">", "", "right chevron", True)
_g("chevron_left", "arrows", "‹", "<", "", "left chevron", True)
_g("chevron_up", "arrows", "⌃", "^", "", "up chevron", True)
_g("chevron_down", "arrows", "⌄", "v", "", "down chevron", True)
_g("triangle_right", "arrows", "▸", ">", "", "collapsed triangle", True)
_g("triangle_down", "arrows", "▾", "v", "", "expanded triangle", True)
_g("triangle_left", "arrows", "◂", "<", "", "left triangle", True)
_g("triangle_up", "arrows", "▴", "^", "", "up triangle", True)
_g("caret_right", "arrows", "❯", ">", "", "prompt caret", True)
_g("arrow_tab", "arrows", "⇥", "->|", "", "tab / indent", True)
_g("arrow_shift_tab", "arrows", "⇤", "|<-", "", "back-tab / outdent", True)

# ---------------------------------------------------------------------------
# Status and semantic signals (always paired with a word in status cells)
# ---------------------------------------------------------------------------
_g("success", "status", "✓", "+", "\uf00c", "success / passed")
_g("check", "status", "✓", "+", "\uf00c", "check mark")
_g("check_circle", "status", "✔", "(+)", "\uf058", "heavy check")
_g("error", "status", "✕", "x", "\uf00d", "error / failed")
_g("cross", "status", "✗", "x", "\uf00d", "cross mark")
_g("error_circle", "status", "✖", "(x)", "\uf057", "heavy cross")
_g("warning", "status", "!", "!", "\uf071", "warning (dense tables)")
_g("warning_triangle", "status", "▲", "!", "\uf071", "warning triangle", True)
_g("info", "status", "i", "i", "\uf05a", "information")
_g("info_circle", "status", "ⓘ", "(i)", "\uf05a", "circled information")
_g("question", "status", "?", "?", "\uf059", "question / help")
_g("running", "status", "●", "*", "\uf111", "running / active")
_g("queued", "status", "○", "o", "\uf10c", "queued / pending")
_g("idle", "status", "•", ".", "", "idle")
_g("skipped", "status", "–", "-", "", "cancelled / skipped", True)
_g("blocked", "status", "⊘", "x", "\uf05e", "blocked / restricted")
_g("success_dot", "status", "●", "+", "\uf058", "success dot")
_g("error_dot", "status", "●", "x", "\uf057", "error dot")
_g("warning_dot", "status", "◐", "~", "\uf06a", "warning half circle")
_g("spinner_static", "status", "…", "...", "", "static reduced-motion spinner")
_g("dot", "status", "·", ".", "", "middle dot")
_g("bullet", "status", "•", "-", "", "list bullet")
_g("ellipsis", "status", "…", "...", "", "ellipsis")
_g("star", "status", "★", "*", "\uf005", "filled star")
_g("star_outline", "status", "☆", "*", "\uf006", "outline star", True)
_g("clock", "status", "◷", "o", "\uf017", "clock / time", True)
_g("lock", "status", "▣", "[L]", "\uf023", "locked / read-only", True)
_g("unlock", "status", "□", "[U]", "\uf09c", "unlocked", True)
_g("flag", "status", "⚑", "P", "\uf024", "flag / marked", True)
_g("plus", "status", "+", "+", "", "plus")
_g("minus", "status", "−", "-", "", "minus", True)
_g("close", "status", "×", "x", "", "close", True)

# ---------------------------------------------------------------------------
# Brand marks (see docs/assets/brand/qwan-glyphs.txt)
# ---------------------------------------------------------------------------
_g("brand_diamond", "brand", "◆", "*", "\uf0b2", "brand / signal diamond", True)
_g("brand_diamond_outline", "brand", "◇", "<>", "\uf0b2", "brand outline diamond", True)
_g("brand_signal", "brand", "◈", "<*>", "\uf0b2", "active-job signal mark", True)
_g("brand_dot", "brand", "●", "*", "\uf111", "brand signal dot")
_g("brand_wordmark", "brand", "◆ QWAN", "* QWAN", "", "compact brand wordmark")
_g("brand_mark", "brand", "▞", "Q", "", "compact QWAN monogram mark", True)
_g("brand_emblem_row1", "brand", "▄▀▄", " .-. ", "", "emblem row 1")
_g("brand_emblem_row2", "brand", "█   █", "|   |", "", "emblem row 2")
_g("brand_emblem_row3", "brand", "█   █", "|   |", "", "emblem row 3")
_g("brand_emblem_row4", "brand", "▀▀▀█", "'---|", "", "emblem row 4")

# ---------------------------------------------------------------------------
# Chart glyphs and data-visualisation primitives
# ---------------------------------------------------------------------------
_g("chart_block_full", "charts", "█", "#", "", "full block")
_g("chart_block_7", "charts", "▉", "#", "", "seven-eighths block", True)
_g("chart_block_6", "charts", "▊", "#", "", "three-quarters block", True)
_g("chart_block_5", "charts", "▋", "#", "", "five-eighths block", True)
_g("chart_block_4", "charts", "▌", "|", "", "half block", True)
_g("chart_block_3", "charts", "▍", "#", "", "three-eighths block", True)
_g("chart_block_2", "charts", "▎", "#", "", "quarter block", True)
_g("chart_block_1", "charts", "▏", "#", "", "eighth block", True)
_g("chart_spark_1", "charts", "▁", "_", "", "sparkline level 1", True)
_g("chart_spark_2", "charts", "▂", "_", "", "sparkline level 2", True)
_g("chart_spark_3", "charts", "▃", ".", "", "sparkline level 3", True)
_g("chart_spark_4", "charts", "▄", ".", "", "sparkline level 4", True)
_g("chart_spark_5", "charts", "▅", "-", "", "sparkline level 5", True)
_g("chart_spark_6", "charts", "▆", "-", "", "sparkline level 6", True)
_g("chart_spark_7", "charts", "▇", "+", "", "sparkline level 7", True)
_g("chart_spark_8", "charts", "█", "#", "", "sparkline level 8/8", True)
_g("chart_shade_light", "charts", "░", ".", "", "light shade", True)
_g("chart_shade_medium", "charts", "▒", ":", "", "medium shade", True)
_g("chart_shade_dark", "charts", "▓", "#", "", "dark shade", True)
_g("chart_dot", "charts", "●", "o", "", "series marker: dot")
_g("chart_diamond", "charts", "◆", "*", "", "series marker: diamond", True)
_g("chart_triangle", "charts", "▲", "^", "", "series marker: triangle", True)
_g("chart_square", "charts", "■", "#", "", "series marker: square", True)
_g("chart_cross", "charts", "×", "x", "", "series marker: cross", True)
_g("chart_plus", "charts", "+", "+", "", "series marker: plus")
_g("chart_axis_h", "charts", "─", "-", "", "horizontal axis", True)
_g("chart_axis_v", "charts", "│", "|", "", "vertical axis", True)
_g("chart_tick", "charts", "┼", "+", "", "axis tick", True)
_g("chart_line_up", "charts", "╱", "/", "", "rising line segment", True)
_g("chart_line_down", "charts", "╲", "\\", "", "falling line segment", True)
_g("chart_braille_base", "charts", "⣿", "#", "", "braille canvas full cell", True)
_g("chart_candle_up", "charts", "┃", "|", "", "candlestick body", True)
_g("chart_candle_wick", "charts", "│", "|", "", "candlestick wick", True)
_g("chart_trend_up", "charts", "↗", "/", "", "upward trend", True)
_g("chart_trend_down", "charts", "↘", "\\", "", "downward trend", True)
_g("chart_trend_flat", "charts", "→", "->", "", "flat trend", True)
_g("chart_gauge_empty", "charts", "░", ".", "", "gauge empty", True)
_g("chart_gauge_fill", "charts", "█", "#", "", "gauge fill")
_g("chart_histogram_bar", "charts", "▇", "#", "", "histogram bar", True)

# ---------------------------------------------------------------------------
# Retrieval / neural motifs (QWAN retrieval, graph, tensor, compile views)
# ---------------------------------------------------------------------------
_g("retrieval_search", "retrieval", "⌕", "?", "\uf002", "semantic search / retrieve", True)
_g("retrieval_query", "retrieval", "⌕", "?", "\uf002", "query", True)
_g("retrieval_index", "retrieval", "▤", "[=]", "\uf1c0", "retrieval index")
_g("retrieval_document", "retrieval", "▤", "[d]", "\uf15b", "document / corpus entry")
_g("retrieval_chunk", "retrieval", "▥", "[#]", "\uf0c5", "text chunk", True)
_g("retrieval_vector", "retrieval", "⟦⟧", "[::]", "", "embedding vector", True)
_g("retrieval_embedding", "retrieval", "⊞", "[##]", "\uf1c0", "embedding matrix", True)
_g("retrieval_dimension", "retrieval", "⇅", "|", "", "embedding dimension", True)
_g("retrieval_cosine", "retrieval", "∠", "cos", "", "cosine similarity", True)
_g("retrieval_similarity", "retrieval", "≈", "~", "", "similarity score", True)
_g("retrieval_topk", "retrieval", "▽", "topk", "", "top-k selection", True)
_g("retrieval_rank", "retrieval", "#", "#", "", "rank / order")
_g("retrieval_rerank", "retrieval", "⇅", "^^", "\uf0dc", "rerank", True)
_g("retrieval_recall", "retrieval", "↺", "<-", "", "recall / retrieval loop", True)
_g("retrieval_threshold", "retrieval", "⊢", "|>", "", "score threshold", True)
_g("retrieval_hybrid", "retrieval", "⋈", "&", "", "hybrid fusion", True)
_g("retrieval_evidence", "retrieval", "▣", "[E]", "\uf0c1", "evidence / citation", True)
_g("retrieval_context", "retrieval", "▭", "[C]", "", "context window", True)
_g("retrieval_memory", "retrieval", "▦", "[M]", "\uf1c0", "memory / fast weights", True)
_g("retrieval_kv_cache", "retrieval", "▤", "[KV]", "\uf1c0", "KV cache")
_g("retrieval_token", "retrieval", "▪", ".", "", "token", True)
_g("retrieval_token_seq", "retrieval", "▪▪▪", "...", "", "token sequence")
_g("neural_node", "retrieval", "○", "o", "\uf1c0", "graph / neural node", True)
_g("neural_node_active", "retrieval", "●", "*", "\uf111", "active node")
_g("neural_layer", "retrieval", "▤", "==", "", "network layer")
_g("neural_weights", "retrieval", "▦", "[w]", "", "weight matrix", True)
_g("neural_tensor", "retrieval", "▦", "[T]", "", "tensor", True)
_g("neural_attention", "retrieval", "✳", "*", "", "attention head", True)
_g("neural_attention_head", "retrieval", "◉", "(*)", "", "attention head active", True)
_g("neural_edge", "retrieval", "─", "-", "", "undirected edge", True)
_g("neural_edge_directed", "retrieval", "→", "->", "", "directed edge", True)
_g("neural_edge_dashed", "retrieval", "┄", "~", "", "soft / pruned edge", True)
_g("neural_graph", "retrieval", "◇", "<>", "\uf1c0", "graph / neural IR", True)
_g("neural_router", "retrieval", "⑂", "Y", "", "router / split", True)
_g("neural_merge", "retrieval", "⑃", "M", "", "merge", True)
_g("neural_signal", "retrieval", "≋", "~", "\uf012", "signal / activation wave", True)
_g("neural_threshold", "retrieval", "⊣", "|>", "", "gate / cutoff", True)
_g("neural_quantized", "retrieval", "◧", "[q]", "", "quantized block", True)
_g("neural_projection", "retrieval", "⇥", "->", "", "projection", True)
_g("neural_activation", "retrieval", "∿", "~", "", "activation function", True)
_g("neural_embedding_space", "retrieval", "⊹", ".:", "", "embedding space", True)

# ---------------------------------------------------------------------------
# Generic UI / file / system icons
# ---------------------------------------------------------------------------
_g("ui_home", "ui", "⌂", "H", "\uf015", "home", True)
_g("ui_file", "ui", "▤", "[f]", "\uf15b", "file")
_g("ui_folder", "ui", "▰", "[d]", "\uf07b", "folder")
_g("ui_settings", "ui", "⚙", "*", "\uf013", "settings", True)
_g("ui_terminal", "ui", "❯_", ">_", "\uf120", "terminal", True)
_g("ui_copy", "ui", "⧉", "[c]", "\uf0c5", "copy", True)
_g("ui_edit", "ui", "✎", "[e]", "\uf044", "edit", True)
_g("ui_save", "ui", "▣", "[s]", "\uf0c7", "save", True)
_g("ui_trash", "ui", "▨", "[x]", "\uf1f8", "trash", True)
_g("ui_link", "ui", "↗", "[open]", "\uf0c1", "external link", True)
_g("ui_download", "ui", "↓", "[v]", "\uf019", "download", True)
_g("ui_upload", "ui", "↑", "[^]", "\uf093", "upload", True)
_g("ui_play", "ui", "▶", ">", "\uf04b", "run / play", True)
_g("ui_stop", "ui", "■", "[]", "\uf04d", "stop", True)
_g("ui_pause", "ui", "❚❚", "||", "\uf04c", "pause", True)
_g("ui_refresh", "ui", "⟳", "@", "\uf021", "refresh", True)
_g("ui_eye", "ui", "◉", "o", "\uf06e", "visible")
_g("ui_eye_off", "ui", "◌", "-", "\uf070", "hidden")
_g("ui_lock", "ui", "▣", "[L]", "\uf023", "locked")
_g("ui_key", "ui", "⚿", "[K]", "\uf084", "key cap", True)
_g("ui_menu", "ui", "≡", "=", "\uf0c9", "menu", True)
_g("ui_more", "ui", "⋯", "...", "", "more actions")
_g("ui_connect", "ui", "⇄", "<->", "", "connect / link", True)
_g("ui_dot_active", "ui", "●", "*", "", "active marker")
_g("ui_dot_inactive", "ui", "○", "o", "", "inactive marker")
_g("ui_lock_badge", "ui", "▪", ".", "", "small marker")


GLYPHS: Dict[str, Glyph] = {entry.name: entry for entry in _ENTRIES}

ALIASES: Dict[str, str] = {
    "ok": "success",
    "pass": "success",
    "passed": "success",
    "fail": "error",
    "failed": "error",
    "err": "error",
    "warn": "warning",
    "running_dot": "running",
    "active": "running",
    "pending": "queued",
    "brand": "brand_diamond",
    "qwan": "brand_wordmark",
    "logo": "brand_wordmark",
    "retrieve": "retrieval_search",
    "search": "retrieval_search",
    "embedding": "retrieval_embedding",
    "vector": "retrieval_vector",
    "attention": "neural_attention",
    "node": "neural_node",
    "edge": "neural_edge",
    "graph": "neural_graph",
    "tensor": "neural_tensor",
    "token": "retrieval_token",
    "chunk": "retrieval_chunk",
    "doc": "retrieval_document",
    "document": "retrieval_document",
    "home": "ui_home",
    "file": "ui_file",
    "folder": "ui_folder",
    "settings": "ui_settings",
    "terminal": "ui_terminal",
    "play": "ui_play",
    "stop": "ui_stop",
    "refresh": "ui_refresh",
    "check_mark": "check",
    "cross_mark": "cross",
    "warning_mark": "warning",
    "info_mark": "info",
    "error_mark": "error",
    "success_mark": "success",
}


def resolve_name(name: str) -> str:
    """Resolve an alias or glyph name to a canonical catalog key."""
    key = str(name).strip().lower().replace("-", "_").replace(" ", "_")
    key = ALIASES.get(key, key)
    if key not in GLYPHS:
        raise KeyError(f"unknown glyph: {name!r}")
    return key


def get_glyph(name: str) -> Glyph:
    return GLYPHS[resolve_name(name)]


def glyph_names(category: Optional[str] = None) -> Tuple[str, ...]:
    if category is None:
        return tuple(GLYPHS.keys())
    if category not in CATEGORIES:
        raise KeyError(f"unknown glyph category: {category!r}")
    return tuple(name for name, g in GLYPHS.items() if g.category == category)


def glyphs_in_category(category: str) -> Dict[str, Glyph]:
    return {name: GLYPHS[name] for name in glyph_names(category)}


def unicode_map() -> Dict[str, str]:
    return {name: g.unicode for name, g in GLYPHS.items()}


def ascii_fallback_map() -> Dict[str, str]:
    return {name: g.ascii for name, g in GLYPHS.items()}


def nerd_font_map() -> Dict[str, str]:
    return {name: g.nerd or g.unicode for name, g in GLYPHS.items()}


def char_to_ascii_map() -> Dict[str, str]:
    """Map each Unicode glyph character to its ASCII fallback."""
    mapping: Dict[str, str] = {}
    for g in GLYPHS.values():
        for ch in g.unicode:
            if ch not in mapping:
                mapping[ch] = g.ascii
    return mapping


def char_to_nerd_map() -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for g in GLYPHS.values():
        if g.nerd:
            for ch in g.unicode:
                if ch not in mapping:
                    mapping[ch] = g.nerd
    return mapping


def validate_catalog() -> List[str]:
    """Return a list of validation problems (empty when the catalog is sound)."""
    problems: List[str] = []
    seen_unicode: Dict[str, str] = {}
    for name, g in GLYPHS.items():
        if g.name != name:
            problems.append(f"name mismatch: {name}")
        if g.category not in CATEGORIES:
            problems.append(f"bad category: {name}")
        if not g.unicode:
            problems.append(f"empty unicode: {name}")
        if not g.ascii or any(ord(ch) < 0x20 or ord(ch) > 0x7E for ch in g.ascii):
            problems.append(f"non-ascii fallback: {name}")
        if g.nerd and not (0xE000 <= ord(g.nerd[0]) <= 0xF8FF or 0xF0000 <= ord(g.nerd[0]) <= 0x10FFFD):
            problems.append(f"nerd glyph outside private-use: {name}")
        if g.unicode in seen_unicode and g.category != "box":
            # Shared glyphs are allowed for aliases/markers, tracked here for
            # visibility only; not an error.
            pass
        seen_unicode.setdefault(g.unicode, name)
    for alias, target in ALIASES.items():
        if target not in GLYPHS:
            problems.append(f"alias {alias!r} -> unknown {target!r}")
        if alias in GLYPHS:
            problems.append(f"alias collides with glyph name: {alias!r}")
    return problems


__all__ = [
    "ALIASES",
    "CATEGORIES",
    "GLYPHS",
    "Glyph",
    "ascii_fallback_map",
    "char_to_ascii_map",
    "char_to_nerd_map",
    "get_glyph",
    "glyph_names",
    "glyphs_in_category",
    "nerd_font_map",
    "resolve_name",
    "unicode_map",
    "validate_catalog",
]

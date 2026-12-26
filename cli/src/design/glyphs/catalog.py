"""Canonical glyph/icon catalog with Unicode, ASCII and nerd-font variants.

Every entry has:
* ``unicode`` – the default Unicode glyph,
* ``ascii`` – a pure-ASCII fallback made of printable ASCII only,
* ``nerd`` – optional nerd-font private-use glyph (opt-in only).

The nerd glyph falls back to ``unicode`` when an entry has no nerd variant.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Dict, Iterable, List, Optional, Tuple


@dataclass(frozen=True)
class Glyph:
    name: str
    category: str
    unicode: str
    ascii: str
    nerd: str = ""
    description: str = ""
    ambiguous: bool = False
    wide: bool = False

    def for_mode(self, mode: str) -> str:
        if mode == "ascii":
            return self.ascii
        if mode == "nerd":
            return self.nerd or self.unicode
        return self.unicode


# ---------------------------------------------------------------------------
# Catalog definition
# ---------------------------------------------------------------------------

_ENTRIES: List[Tuple[str, str, str, str, str, str]] = []


def _g(name: str, category: str, unicode: str, ascii_fallback: str, nerd: str = "", description: str = "") -> None:
    _ENTRIES.append((name, category, unicode, ascii_fallback, nerd, description))


# --- Box drawing: light -----------------------------------------------------
_g("box_h", "box", "─", "-", "", "light horizontal")
_g("box_v", "box", "│", "|", "", "light vertical")
_g("box_tl", "box", "┌", "+", "", "light top-left corner")
_g("box_tr", "box", "┐", "+", "", "light top-right corner")
_g("box_bl", "box", "└", "+", "", "light bottom-left corner")
_g("box_br", "box", "┘", "+", "", "light bottom-right corner")
_g("box_lt", "box", "├", "+", "", "light left tee")
_g("box_rt", "box", "┤", "+", "", "light right tee")
_g("box_tt", "box", "┬", "+", "", "light top tee")
_g("box_bt", "box", "┴", "+", "", "light bottom tee")
_g("box_cross", "box", "┼", "+", "", "light cross")
_g("box_hline", "box", "─", "-", "", "alias of box_h")
_g("box_vline", "box", "│", "|", "", "alias of box_v")

# --- Box drawing: rounded ---------------------------------------------------
_g("box_rounded_tl", "box", "╭", "+", "", "rounded top-left")
_g("box_rounded_tr", "box", "╮", "+", "", "rounded top-right")
_g("box_rounded_bl", "box", "╰", "+", "", "rounded bottom-left")
_g("box_rounded_br", "box", "╯", "+", "", "rounded bottom-right")

# --- Box drawing: heavy -----------------------------------------------------
_g("box_heavy_h", "box", "━", "=", "", "heavy horizontal")
_g("box_heavy_v", "box", "┃", "|", "", "heavy vertical")
_g("box_heavy_tl", "box", "┏", "+", "", "heavy top-left")
_g("box_heavy_tr", "box", "┓", "+", "", "heavy top-right")
_g("box_heavy_bl", "box", "┗", "+", "", "heavy bottom-left")
_g("box_heavy_br", "box", "┛", "+", "", "heavy bottom-right")
_g("box_heavy_lt", "box", "┣", "+", "", "heavy left tee")
_g("box_heavy_rt", "box", "┫", "+", "", "heavy right tee")
_g("box_heavy_tt", "box", "┳", "+", "", "heavy top tee")
_g("box_heavy_bt", "box", "┻", "+", "", "heavy bottom tee")
_g("box_heavy_cross", "box", "╋", "+", "", "heavy cross")

# --- Box drawing: double ----------------------------------------------------
_g("box_double_h", "box", "═", "=", "", "double horizontal")
_g("box_double_v", "box", "║", "|", "", "double vertical")
_g("box_double_tl", "box", "╔", "+", "", "double top-left")
_g("box_double_tr", "box", "╗", "+", "", "double top-right")
_g("box_double_bl", "box", "╚", "+", "", "double bottom-left")
_g("box_double_br", "box", "╝", "+", "", "double bottom-right")
_g("box_double_lt", "box", "╠", "+", "", "double left tee")
_g("box_double_rt", "box", "╣", "+", "", "double right tee")
_g("box_double_tt", "box", "╦", "+", "", "double top tee")
_g("box_double_bt", "box", "╩", "+", "", "double bottom tee")
_g("box_double_cross", "box", "╬", "+", "", "double cross")

# --- Box drawing: mixed light/heavy ----------------------------------------
_g("box_mixed_tl", "box", "╒", "+", "", "heavy down, light right")
_g("box_mixed_tr", "box", "╕", "+", "", "heavy down, light left")
_g("box_mixed_bl", "box", "╘", "+", "", "heavy up, light right")
_g("box_mixed_br", "box", "╛", "+", "", "heavy up, light left")
_g("box_mixed_lt", "box", "╞", "+", "", "light vertical, heavy right")
_g("box_mixed_rt", "box", "╡", "+", "", "light vertical, heavy left")
_g("box_mixed_tt", "box", "╤", "+", "", "heavy down, light horizontal")
_g("box_mixed_bt", "box", "╧", "+", "", "heavy up, light horizontal")
_g("box_mixed_cross", "box", "╪", "+", "", "light vertical, heavy horizontal")

# --- Arrows -----------------------------------------------------------------
_g("arrow_right", "arrows", "→", "->", "", "right arrow")
_g("arrow_left", "arrows", "←", "<-", "", "left arrow")
_g("arrow_up", "arrows", "↑", "^", "", "up arrow")
_g("arrow_down", "arrows", "↓", "v", "", "down arrow")
_g("arrow_up_right", "arrows", "↗", "/>", "", "north-east arrow")
_g("arrow_down_right", "arrows", "↘", "\\>", "", "south-east arrow")
_g("arrow_up_left", "arrows", "↖", "</", "", "north-west arrow")
_g("arrow_down_left", "arrows", "↙", "<\\", "", "south-west arrow")
_g("arrow_fat_right", "arrows", "➜", "=>", "", "heavy round-tipped right arrow")
_g("arrow_double_right", "arrows", "⇒", "=>", "", "double right arrow")
_g("arrow_return", "arrows", "↩", "<-", "", "return arrow")
_g("arrow_cycle", "arrows", "⟳", "@", "", "cycle / refresh arrow")
_g("arrow_exchange", "arrows", "⇄", "<->", "", "exchange arrows")
_g("chevron_right", "arrows", "›", ">", "", "right chevron")
_g("chevron_left", "arrows", "‹", "<", "", "left chevron")
_g("chevron_up", "arrows", "⌃", "^", "", "up chevron")
_g("chevron_down", "arrows", "⌄", "v", "", "down chevron")
_g("triangle_right", "arrows", "▸", ">", "", "small right triangle")
_g("triangle_left", "arrows", "◂", "<", "", "small left triangle")
_g("triangle_up", "arrows", "▴", "^", "", "small up triangle")
_g("triangle_down", "arrows", "▾", "v", "", "small down triangle")
_g("caret_right", "arrows", "❯", ">", "", "prompt caret right")

# --- Status / informational ------------------------------------------------
_g("check", "status", "✓", "v", "\uf00c", "check mark")
_g("check_bold", "status", "✔", "[v]", "\uf00c", "heavy check mark")
_g("cross", "status", "✗", "x", "\uf00d", "cross mark")
_g("cross_bold", "status", "✘", "[x]", "\uf00d", "heavy cross mark")
_g("check_circle", "status", "✔", "(v)", "\uf058", "circled check")
_g("cross_circle", "status", "✖", "(x)", "\uf057", "circled cross")
_g("warn", "status", "⚠", "!", "\uf071", "warning triangle")
_g("warn_circle", "status", "!", "(!)", "\uf06a", "warning circle")
_g("info", "status", "ℹ", "i", "\uf05a", "information")
_g("info_circle", "status", "ⓘ", "(i)", "\uf05a", "circled information")
_g("question", "status", "?", "?", "\uf059", "question / help")
_g("success", "status", "●", "o", "\uf058", "success dot")
_g("error", "status", "●", "x", "\uf057", "error dot")
_g("pending", "status", "○", "o", "\uf10c", "pending ring")
_g("running", "status", "◐", "~", "\uf110", "running half circle")
_g("blocked", "status", "⊘", "x", "\uf05e", "blocked")
_g("dot", "status", "·", ".", "", "middle dot")
_g("dot_filled", "status", "•", "*", "", "filled bullet dot")
_g("dot_open", "status", "◦", "o", "", "open bullet dot")
_g("circle", "status", "○", "o", "", "open circle")
_g("circle_filled", "status", "●", "*", "", "filled circle")
_g("circle_check", "status", "◉", "(v)", "", "fisheye check")
_g("star", "status", "★", "*", "\uf005", "filled star")
_g("star_outline", "status", "☆", "*", "\uf006", "outline star")
_g("heart", "status", "♥", "<3", "\uf004", "heart")
_g("fire", "status", "🔥", "*", "\uf06d", "fire")
_g("lightning", "status", "⚡", "!", "\uf0e7", "lightning bolt")
_g("clock", "status", "◷", "o", "\uf017", "clock")
_g("lock", "status", "🔒", "[L]", "\uf023", "locked")
_g("unlock", "status", "🔓", "[U]", "\uf09c", "unlocked")
_g("shield", "status", "🛡", "[S]", "\uf132", "shield")
_g("key", "status", "🔑", "k", "\uf084", "key")
_g("bell", "status", "🔔", "!", "\uf0f3", "bell")
_g("eye", "status", "◉", "o", "\uf06e", "visible")
_g("eye_off", "status", "◌", "-", "\uf070", "hidden")
_g("wifi", "status", "≋", "~", "\uf1eb", "signal / wifi")
_g("signal", "status", "▁▃▅▇", "....", "\uf012", "signal bars")
_g("battery", "status", "▭", "[=]", "\uf240", "battery")
_g("bug", "status", "🐛", "*", "\uf188", "bug")
_g("flag", "status", "⚑", "P", "\uf024", "flag")
_g("plus", "status", "+", "+", "", "plus")
_g("minus", "status", "−", "-", "", "minus")
_g("close", "status", "×", "x", "\uf00d", "close")
_g("ellipsis", "status", "…", "...", "", "ellipsis")

# --- Files / folders -------------------------------------------------------
_g("file", "files", "📄", "[f]", "\uf15b", "generic file")
_g("file_text", "files", "📝", "[f]", "\uf15c", "text file")
_g("file_code", "files", "📜", "[f]", "\uf1c9", "code file")
_g("file_config", "files", "⚙", "[f]", "\uf013", "config file")
_g("file_image", "files", "🖼", "[f]", "\uf1c5", "image file")
_g("file_archive", "files", "📦", "[f]", "\uf1c6", "archive file")
_g("folder", "files", "📁", "[d]", "\uf07b", "folder")
_g("folder_open", "files", "📂", "[D]", "\uf07c", "open folder")
_g("symlink", "files", "🔗", "@", "\uf0c1", "symlink")
_g("trash", "files", "🗑", "[x]", "\uf1f8", "trash")
_g("save", "files", "💾", "[s]", "\uf0c7", "save")
_g("copy", "files", "⧉", "[c]", "\uf0c5", "copy")
_g("edit", "files", "✎", "[e]", "\uf044", "edit")
_g("download", "files", "⬇", "[v]", "\uf019", "download")
_g("upload", "files", "⬆", "[^]", "\uf093", "upload")
_g("link", "files", "🔗", "@", "\uf0c1", "link")
_g("attachment", "files", "📎", "@", "\uf0c6", "attachment")

# --- Git -------------------------------------------------------------------
_g("git", "git", "⎇", "git", "\ue0a0", "git")
_g("git_branch", "git", "⎇", "Y", "\ue0a0", "git branch")
_g("git_merge", "git", "⑂", "M", "\uf419", "git merge")
_g("git_commit", "git", "◉", "o", "\uf417", "git commit")
_g("git_pull", "git", "⇣", "v", "\uf409", "git pull")
_g("git_push", "git", "⇡", "^", "\uf407", "git push")
_g("git_pr", "git", "⇄", "<->", "\uf416", "pull request")
_g("git_diff", "git", "±", "+-", "\uf440", "diff")
_g("git_tag", "git", "⚑", "T", "\uf412", "git tag")
_g("git_stash", "git", "▣", "[]", "\uf410", "git stash")
_g("git_compare", "git", "⇆", "<->", "\uf402", "compare branches")
_g("git_conflict", "git", "✖", "x", "\uf421", "merge conflict")

# --- Hardware / compute ----------------------------------------------------
_g("chip", "hardware", "▣", "[#]", "\uf2db", "chip")
_g("cpu", "hardware", "🧠", "[C]", "\uf2db", "processor")
_g("gpu", "hardware", "▦", "[G]", "\uf2db", "graphics processor")
_g("memory", "hardware", "⇅", "[M]", "\uf035", "memory")
_g("disk", "hardware", "◫", "[=]", "\uf0a0", "disk / drive")
_g("database", "hardware", "🛢", "DB", "\uf1c0", "database")
_g("server", "hardware", "▤", "[S]", "\uf233", "server")
_g("cloud", "hardware", "☁", "~~", "\uf0c2", "cloud")
_g("terminal", "hardware", "❯_", ">_", "\uf120", "terminal")
_g("keyboard", "hardware", "⌨", "[K]", "\uf11c", "keyboard")
_g("monitor", "hardware", "▭", "[M]", "\uf108", "monitor")
_g("network", "hardware", "🌐", "@", "\uf0ac", "network")
_g("plug", "hardware", "🔌", "[P]", "\uf1e6", "plug")
_g("temperature", "hardware", "🌡", "T", "\uf2c9", "temperature")
_g("fan", "hardware", "✻", "*", "\uf2c7", "fan")

# --- Graph / ML ------------------------------------------------------------
_g("node", "graph", "○", "o", "\uf1c0", "graph node")
_g("node_filled", "graph", "●", "*", "\uf111", "filled graph node")
_g("edge", "graph", "─", "-", "", "graph edge")
_g("edge_arrow", "graph", "→", "->", "", "directed edge")
_g("edge_dashed", "graph", "┄", "~", "", "dashed edge")
_g("graph", "graph", "◇", "<>", "\uf1c0", "graph")
_g("graph_flow", "graph", "▷", ">", "", "graph flow")
_g("tensor", "graph", "▦", "##", "", "tensor")
_g("matrix", "graph", "[::]", "[::]", "", "matrix")
_g("vector", "graph", "[..]", "[..]", "", "vector")
_g("layer", "graph", "▤", "==", "", "neural network layer")
_g("branch", "graph", "⑂", "Y", "", "branch")
_g("merge", "graph", "⑃", "M", "", "merge")
_g("input", "graph", "⇥", "->", "", "input")
_g("output", "graph", "⇤", "<-", "", "output")
_g("weight", "graph", "▩", "[]", "", "weight matrix")
_g("gradient_op", "graph", "∇", "G", "", "gradient operator")
_g("loss", "graph", "↓", "L", "", "loss")
_g("optimizer", "graph", "⟳", "O", "", "optimizer")
_g("checkpoint", "graph", "⚑", "CP", "\uf0c7", "checkpoint")

# --- Media / control -------------------------------------------------------
_g("play", "control", "▶", ">", "\uf04b", "play")
_g("stop", "control", "■", "#", "\uf04d", "stop")
_g("pause", "control", "⏸", "||", "\uf04c", "pause")
_g("record", "control", "⏺", "(*)", "\uf111", "record")
_g("skip_forward", "control", "⏭", ">>|", "\uf051", "skip forward")
_g("skip_back", "control", "⏮", "|<<", "\uf048", "skip back")
_g("fast_forward", "control", "⏩", ">>", "\uf04e", "fast forward")
_g("rewind", "control", "⏪", "<<", "\uf04a", "rewind")
_g("volume", "control", "🔊", "[v]", "\uf028", "volume")
_g("volume_mute", "control", "🔇", "[x]", "\uf026", "muted")
_g("refresh", "control", "↻", "@", "\uf021", "refresh")
_g("sync", "control", "🔄", "@", "\uf021", "sync")

# --- UI / general ----------------------------------------------------------
_g("search", "ui", "🔍", "[?]", "\uf002", "search")
_g("palette", "ui", "🎨", "[P]", "\uf53f", "palette")
_g("settings", "ui", "⚙", "*", "\uf013", "settings")
_g("gear", "ui", "⚙", "*", "\uf013", "gear")
_g("menu", "ui", "☰", "=", "\uf0c9", "menu")
_g("home", "ui", "⌂", "~", "\uf015", "home")
_g("user", "ui", "👤", "u", "\uf007", "user")
_g("users", "ui", "👥", "uu", "\uf0c0", "users")
_g("external", "ui", "↗", "^>", "\uf08e", "external link")
_g("filter", "ui", "⏷", "f", "\uf0b0", "filter")
_g("sort", "ui", "↕", "^v", "\uf0dc", "sort")
_g("list", "ui", "☰", "=", "\uf03a", "list")
_g("grid", "ui", "▦", "##", "\uf009", "grid")
_g("table", "ui", "▤", "##", "\uf0ce", "table")
_g("bookmark", "ui", "🔖", "B", "\uf02e", "bookmark")
_g("tag", "ui", "🏷", "#", "\uf02b", "tag")
_g("calendar", "ui", "📅", "[D]", "\uf073", "calendar")
_g("mail", "ui", "✉", "@", "\uf0e0", "mail")
_g("message", "ui", "💬", "...", "\uf075", "message")
_g("chat", "ui", "💬", "...", "\uf086", "chat")
_g("help", "ui", "?", "?", "\uf128", "help")
_g("history", "ui", "↺", "@", "\uf1da", "history")
_g("command", "ui", "⌘", "cmd", "\uf120", "command")
_g("shortcut_key", "ui", "⌨", "k", "\uf11c", "shortcut key")
_g("logo_mark", "ui", "◆", "*", "", "QWAN mark")
_g("axis_x", "ui", "─", "-", "", "axis x")
_g("axis_y", "ui", "│", "|", "", "axis y")

# --- Bullets ---------------------------------------------------------------
_g("bullet", "bullet", "•", "*", "", "standard bullet")
_g("bullet_filled", "bullet", "●", "*", "", "filled bullet")
_g("bullet_open", "bullet", "○", "o", "", "open bullet")
_g("bullet_square", "bullet", "▪", "-", "", "small square bullet")
_g("bullet_square_filled", "bullet", "■", "#", "", "filled square bullet")
_g("bullet_triangle", "bullet", "▸", ">", "", "triangle bullet")
_g("bullet_tri", "bullet", "▹", ">", "", "outline triangle bullet")
_g("bullet_arrow", "bullet", "➤", "->", "", "arrow bullet")
_g("bullet_diamond", "bullet", "◆", "<>", "", "diamond bullet")
_g("bullet_check", "bullet", "✓", "v", "", "check bullet")
_g("bullet_cross", "bullet", "✗", "x", "", "cross bullet")
_g("bullet_dash", "bullet", "–", "-", "", "en-dash bullet")
_g("bullet_star", "bullet", "✦", "*", "", "star bullet")
_g("bullet_ring", "bullet", "◉", "o", "", "ring bullet")
_g("bullet_circle", "bullet", "◌", "o", "", "dotted circle bullet")

# --- Separators ------------------------------------------------------------
_g("sep_vline", "separator", "│", "|", "", "vertical separator")
_g("sep_hline", "separator", "─", "-", "", "horizontal separator")
_g("sep_heavy", "separator", "━", "=", "", "heavy horizontal separator")
_g("sep_double", "separator", "═", "=", "", "double horizontal separator")
_g("sep_dashed", "separator", "┄", "-", "", "dashed horizontal separator")
_g("sep_dotted", "separator", "┈", ".", "", "dotted horizontal separator")
_g("sep_wave", "separator", "〰", "~", "", "wavy separator")
_g("sep_arrow", "separator", "»", ">>", "", "arrow separator")
_g("sep_bullet", "separator", "•", "*", "", "bullet separator")
_g("sep_slash", "separator", "/", "/", "", "slash separator")
_g("sep_diamond", "separator", "◆", "<>", "", "diamond separator")
_g("sep_vertical_dashed", "separator", "┊", ":", "", "dashed vertical separator")
_g("sep_vertical_dotted", "separator", "┆", ":", "", "dotted vertical separator")

# --- Progress / blocks / sparkline ----------------------------------------
_g("block_full", "blocks", "█", "#", "", "full block")
_g("block_seven_eighths", "blocks", "▉", "#", "", "seven eighths block")
_g("block_three_quarters", "blocks", "▊", "#", "", "three quarters block")
_g("block_five_eighths", "blocks", "▋", "#", "", "five eighths block")
_g("block_half", "blocks", "▌", "#", "", "half block")
_g("block_three_eighths", "blocks", "▍", "#", "", "three eighths block")
_g("block_quarter", "blocks", "▎", "#", "", "quarter block")
_g("block_eighth", "blocks", "▏", "#", "", "eighth block")
_g("block_shade_light", "blocks", "░", ".", "", "light shade")
_g("block_shade_medium", "blocks", "▒", ":", "", "medium shade")
_g("block_shade_dark", "blocks", "▓", "+", "", "dark shade")
_g("block_upper_half", "blocks", "▀", '"', "", "upper half block")
_g("block_lower_half", "blocks", "▄", "_", "", "lower half block")
_g("block_left_half", "blocks", "▌", "[", "", "left half block")
_g("block_right_half", "blocks", "▐", "]", "", "right half block")
_g("block_quadrant_ul", "blocks", "▘", "'", "", "upper-left quadrant")
_g("block_quadrant_ur", "blocks", "▝", "'", "", "upper-right quadrant")
_g("block_quadrant_ll", "blocks", "▖", ".", "", "lower-left quadrant")
_g("block_quadrant_lr", "blocks", "▗", ".", "", "lower-right quadrant")
_g("block_quadrant_ul_lr", "blocks", "▚", "%", "", "upper-left + lower-right quadrants")
_g("block_quadrant_ur_ll", "blocks", "▞", "%", "", "upper-right + lower-left quadrants")
_g("spark_1", "blocks", "▁", "_", "", "sparkline level 1")
_g("spark_2", "blocks", "▂", "_", "", "sparkline level 2")
_g("spark_3", "blocks", "▃", ".", "", "sparkline level 3")
_g("spark_4", "blocks", "▄", ".", "", "sparkline level 4")
_g("spark_5", "blocks", "▅", "-", "", "sparkline level 5")
_g("spark_6", "blocks", "▆", "-", "", "sparkline level 6")
_g("spark_7", "blocks", "▇", "+", "", "sparkline level 7")
_g("spark_8", "blocks", "█", "#", "", "sparkline level 8")
_g("progress_full", "blocks", "█", "#", "", "progress full")
_g("progress_empty", "blocks", "░", "-", "", "progress empty")

# --- Spinner frame glyphs --------------------------------------------------
_g("spinner_braille", "spinner", "⠋", "|", "", "braille spinner")
_g("spinner_line", "spinner", "|", "|", "", "ASCII line spinner")
_g("spinner_arc", "spinner", "◜", "(", "", "arc spinner")
_g("spinner_dots", "spinner", "⣾", "*", "", "braille dots spinner")
_g("spinner_circle", "spinner", "◐", "o", "", "circle spinner")
_g("spinner_toggle", "spinner", "▐", "|", "", "toggle spinner")
_g("spinner_box", "spinner", "▖", "+", "", "box spinner")
_g("spinner_clock", "spinner", "🕐", "|", "", "clock spinner")


GLYPHS: Dict[str, Glyph] = {}
for _name, _category, _uni, _ascii, _nerd, _desc in _ENTRIES:
    if _name in GLYPHS:
        raise ValueError(f"duplicate glyph name: {_name}")
    # Populate width flags lazily to avoid importing width tables at module load.
    GLYPHS[_name] = Glyph(
        name=_name,
        category=_category,
        unicode=_uni,
        ascii=_ascii,
        nerd=_nerd,
        description=_desc,
    )

# Explicit aliases (resolved by lookup, not stored as duplicate records).
ALIASES: Dict[str, str] = {
    "box_light_h": "box_h",
    "box_light_v": "box_v",
    "box_light_tl": "box_tl",
    "box_light_tr": "box_tr",
    "box_light_bl": "box_bl",
    "box_light_br": "box_br",
    "box_light_lt": "box_lt",
    "box_light_rt": "box_rt",
    "box_light_tt": "box_tt",
    "box_light_bt": "box_bt",
    "box_light_cross": "box_cross",
    "box_rounded_h": "box_h",
    "box_rounded_v": "box_v",
    "arrow": "arrow_right",
    "ok": "check",
    "fail": "cross",
    "warning": "warn",
    "error_icon": "cross_circle",
    "success_icon": "check_circle",
    "folder_closed": "folder",
    "file_generic": "file",
    "branch": "git_branch",
    "cpu_chip": "chip",
    "gear": "gear",
    "separator": "sep_hline",
    "vline": "sep_vline",
    "hline": "sep_hline",
    "play_icon": "play",
    "stop_icon": "stop",
    "pause_icon": "pause",
}
for _alias, _target in list(ALIASES.items()):
    if _target not in GLYPHS:
        raise ValueError(f"glyph alias {_alias!r} targets unknown glyph {_target!r}")

CATEGORIES: Tuple[str, ...] = tuple(sorted({g.category for g in GLYPHS.values()}))


def resolve_name(name: str) -> str:
    """Resolve aliases to canonical glyph names, raising KeyError if unknown."""
    key = name.strip().lower()
    key = ALIASES.get(key, key)
    if key not in GLYPHS:
        raise KeyError(f"unknown glyph: {name!r}")
    return key


def get_glyph(name: str) -> Glyph:
    """Return the catalog entry for ``name`` (aliases accepted)."""
    return GLYPHS[resolve_name(name)]


def glyph_names(category: Optional[str] = None) -> Tuple[str, ...]:
    """Return canonical glyph names, optionally filtered by category."""
    if category is None:
        return tuple(GLYPHS.keys())
    return tuple(name for name, glyph in GLYPHS.items() if glyph.category == category)


def glyphs_in_category(category: str) -> Tuple[Glyph, ...]:
    return tuple(g for g in GLYPHS.values() if g.category == category)


def ascii_fallback_map() -> Dict[str, str]:
    """Return ``{glyph_name: ascii}`` for every glyph."""
    return {name: glyph.ascii for name, glyph in GLYPHS.items()}


def unicode_map() -> Dict[str, str]:
    return {name: glyph.unicode for name, glyph in GLYPHS.items()}


def nerd_font_map() -> Dict[str, str]:
    """Return ``{glyph_name: nerd}`` for glyphs with an explicit nerd glyph."""
    return {name: glyph.nerd for name, glyph in GLYPHS.items() if glyph.nerd}


def char_to_ascii_map() -> Dict[str, str]:
    """Map each Unicode glyph character to its ASCII fallback.

    Characters shared by several glyphs resolve deterministically to the first
    ASCII fallback (all box/tee characters map to ``+``; blocks map to ``#``).
    """
    mapping: Dict[str, str] = {}
    for glyph in GLYPHS.values():
        for ch in glyph.unicode:
            if ord(ch) >= 0x80 and ch not in mapping:
                mapping[ch] = glyph.ascii
    return mapping


def char_to_nerd_map() -> Dict[str, str]:
    mapping: Dict[str, str] = {}
    for glyph in GLYPHS.values():
        if glyph.nerd and ord(glyph.unicode[0]) >= 0x80 and glyph.unicode not in mapping:
            mapping[glyph.unicode] = glyph.nerd
    return mapping


def validate_catalog() -> List[str]:
    """Return a list of catalog integrity issues (empty means valid)."""
    issues: List[str] = []
    for name, glyph in GLYPHS.items():
        if not glyph.unicode:
            issues.append(f"{name}: empty unicode glyph")
        if not glyph.ascii:
            issues.append(f"{name}: empty ASCII fallback")
        if any(ord(ch) >= 0x80 or ord(ch) < 0x20 for ch in glyph.ascii):
            issues.append(f"{name}: ASCII fallback is not printable ASCII: {glyph.ascii!r}")
        if glyph.nerd and (len(glyph.nerd) != 1 or not (0xE000 <= ord(glyph.nerd) <= 0xF8FF)):
            issues.append(f"{name}: nerd glyph should be one BMP private-use char")
    for alias, target in ALIASES.items():
        if target not in GLYPHS:
            issues.append(f"alias {alias}: unknown target {target}")
    return issues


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

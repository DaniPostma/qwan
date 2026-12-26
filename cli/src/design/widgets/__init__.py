"""QWAN Run 2 widget library.

This package provides pure-Rich renderables for snapshots, documentation and
plain consoles alongside Textual widgets for live applications.  Import the
public API directly from :mod:`design.widgets`::

    from design.widgets import PanelWidget, TableWidget, ToastHost

Design tokens and glyphs are resolved through :mod:`design.widgets.theme` with
guarded fallbacks, so widgets also render when sibling design systems are not
available.
"""

from __future__ import annotations

from .base import (
    DEFAULT_EMPTY_TEXT,
    DEFAULT_LOADING_TEXT,
    AnimatedWidget,
    RichWidget,
    dim_if_disabled,
    state_lines,
    state_text,
    surface_style,
)
from .box import Box, BoxWidget, PaddingLike, coerce_content
from .charts import (
    BarChart,
    BarChartWidget,
    Gauge,
    GaugeWidget,
    Sparkline,
    SparklineWidget,
)
from .code import (
    CodeBlock,
    CodeBlockWidget,
    Token,
    normalize_language,
    style_for_kind,
    tokenize_lines,
)
from .diff import (
    Diff,
    DiffHunk,
    DiffLine,
    DiffWidget,
    annotate_intraline,
    build_diff,
    intraline_ranges,
    make_unified_diff,
    parse_unified_diff,
)
from .input import (
    FieldValidation,
    FieldValidator,
    InputView,
    InputWidget,
    custom,
    email,
    integer,
    length_between,
    max_length,
    min_length,
    number,
    one_of,
    pattern,
    required,
    validate_value,
)
from .keyvalue import (
    KeyValue,
    KeyValueItem,
    KeyValueWidget,
    coerce_key_value_item,
    normalize_kv_items,
)
from .list import (
    ListItem,
    ListModel,
    ListRenderable,
    ListWidget,
    coerce_list_item,
    normalize_list_items,
    render_list_lines,
)
from .modal import Modal, ModalButton, ModalScreen, ModalWidget, normalize_buttons
from .panel import Panel, PanelWidget
from .progress import (
    EASINGS,
    EasingFunction,
    Progress,
    ProgressWidget,
    ease_in_out_cubic,
    ease_in_out_quad,
    ease_in_quad,
    ease_linear,
    ease_out_cubic,
    ease_out_quad,
    ease_out_quint,
    resolve_easing,
    smoothstep,
)
from .select import (
    MultiSelectView,
    MultiSelectWidget,
    SelectOption,
    SelectView,
    SelectWidget,
    normalize_options,
)
from .spinner import (
    DEFAULT_SPINNER_PRESET,
    Spinner,
    SpinnerWidget,
    default_frames,
    normalize_frames,
    spinner_interval,
    spinner_names_available,
)
from .splitpane import (
    SplitPane,
    SplitPaneWidget,
    normalize_orientation,
)
from .table import (
    Column,
    Table,
    TableLayout,
    TableModel,
    TableWidget,
    column_at_x,
    compute_table_layout,
    normalize_columns,
    render_table_lines,
)
from .tabs import TabItem, TabsView, TabsWidget, normalize_tabs
from .theme import (
    BOX_STYLES,
    FALLBACK_TOKENS,
    SPINNER_NAMES,
    bar_levels,
    blend,
    box_chars,
    color,
    fit,
    glyph,
    glyph_mode,
    glyphs,
    has_token_provider,
    hex_to_rgb,
    normalize_box_style,
    pad,
    progress_chars,
    reset_caches,
    severity_color,
    severity_icon,
    spark_levels,
    spinner_names,
    spinner_spec,
    style,
    text_width,
    tint,
    token,
    truncate,
)
from .toast import (
    Toast,
    ToastAction,
    ToastDismissed,
    ToastHost,
    ToastItem,
    ToastStack,
    ToastWidget,
)
from .tree import (
    Tree,
    TreeItem,
    TreeModel,
    TreeRow,
    TreeWidget,
    coerce_tree_item,
    normalize_roots,
    render_tree_lines,
)

# Convenience alias matching the component name while keeping the explicit
# Rich renderable name available for callers that need both.
List = ListRenderable

__all__ = [
    # base / states
    "DEFAULT_LOADING_TEXT",
    "DEFAULT_EMPTY_TEXT",
    "state_lines",
    "state_text",
    "dim_if_disabled",
    "surface_style",
    "RichWidget",
    "AnimatedWidget",
    # box / panel
    "Box",
    "BoxWidget",
    "coerce_content",
    "PaddingLike",
    "Panel",
    "PanelWidget",
    # table
    "Column",
    "TableModel",
    "TableLayout",
    "Table",
    "TableWidget",
    "compute_table_layout",
    "column_at_x",
    "render_table_lines",
    "normalize_columns",
    # tree
    "TreeItem",
    "TreeRow",
    "TreeModel",
    "Tree",
    "TreeWidget",
    "coerce_tree_item",
    "normalize_roots",
    "render_tree_lines",
    # list
    "ListItem",
    "ListModel",
    "ListRenderable",
    "List",
    "ListWidget",
    "coerce_list_item",
    "normalize_list_items",
    "render_list_lines",
    # input / validation
    "FieldValidation",
    "FieldValidator",
    "required",
    "min_length",
    "max_length",
    "length_between",
    "pattern",
    "email",
    "integer",
    "number",
    "one_of",
    "custom",
    "validate_value",
    "InputView",
    "InputWidget",
    # select
    "SelectOption",
    "normalize_options",
    "SelectView",
    "MultiSelectView",
    "SelectWidget",
    "MultiSelectWidget",
    # progress / spinner
    "EasingFunction",
    "ease_linear",
    "ease_in_quad",
    "ease_out_quad",
    "ease_in_out_quad",
    "ease_out_cubic",
    "ease_out_quint",
    "ease_in_out_cubic",
    "smoothstep",
    "EASINGS",
    "resolve_easing",
    "Progress",
    "ProgressWidget",
    "DEFAULT_SPINNER_PRESET",
    "default_frames",
    "spinner_interval",
    "normalize_frames",
    "Spinner",
    "SpinnerWidget",
    "spinner_names_available",
    # charts
    "Sparkline",
    "SparklineWidget",
    "BarChart",
    "BarChartWidget",
    "Gauge",
    "GaugeWidget",
    # key-value
    "KeyValueItem",
    "coerce_key_value_item",
    "normalize_kv_items",
    "KeyValue",
    "KeyValueWidget",
    # code
    "Token",
    "style_for_kind",
    "normalize_language",
    "tokenize_lines",
    "CodeBlock",
    "CodeBlockWidget",
    # diff
    "DiffLine",
    "DiffHunk",
    "intraline_ranges",
    "annotate_intraline",
    "parse_unified_diff",
    "make_unified_diff",
    "build_diff",
    "Diff",
    "DiffWidget",
    # toast
    "ToastItem",
    "ToastAction",
    "ToastDismissed",
    "Toast",
    "ToastStack",
    "ToastWidget",
    "ToastHost",
    # modal
    "ModalButton",
    "normalize_buttons",
    "Modal",
    "ModalWidget",
    "ModalScreen",
    # tabs
    "TabItem",
    "normalize_tabs",
    "TabsView",
    "TabsWidget",
    # split pane
    "normalize_orientation",
    "SplitPane",
    "SplitPaneWidget",
    # theme / token & glyph bridge
    "FALLBACK_TOKENS",
    "BOX_STYLES",
    "SPINNER_NAMES",
    "token",
    "color",
    "style",
    "has_token_provider",
    "glyph",
    "glyphs",
    "glyph_mode",
    "spinner_names",
    "spinner_spec",
    "progress_chars",
    "spark_levels",
    "bar_levels",
    "box_chars",
    "normalize_box_style",
    "text_width",
    "truncate",
    "pad",
    "fit",
    "blend",
    "tint",
    "hex_to_rgb",
    "severity_color",
    "severity_icon",
    "reset_caches",
]

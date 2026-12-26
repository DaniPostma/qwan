"""Studio widget library (Run 4, A08).

A complete, theme-aware terminal widget kit for the QWAN studio: widgets render
to Rich when available, degrade to plain text without Rich, resolve tokens from
the studio design tokens with safe fallbacks, and expose optional Textual
adapters.  See :mod:`studio.design.widgets.theme`, :mod:`studio.design.widgets.base`
and the individual widget modules for details.
"""

from __future__ import annotations

from ._state_support import (
    StateAction,
    action_style,
    build_actions,
    first_enabled,
    invoke_callback,
    normalize_actions,
    render_action_rows,
    wrap_state_text,
)
from .adapters import (
    CORE_CSS_TOKENS,
    TEXTUAL_AVAILABLE,
    TextualWidgetAdapter,
    adapt,
    css_variables,
    make_textual_adapter,
    theme_stylesheet,
)
from .bar_chart import BarChart, BarChartWidget, BarItem, normalize_bars
from .base import (
    DEFAULT_EMPTY_TEXT,
    DEFAULT_ERROR_TEXT,
    DEFAULT_LOADING_TEXT,
    RICH_AVAILABLE,
    STATES,
    KeyEvent,
    Line,
    MouseEvent,
    Widget,
    combine_styles,
    join_lines,
    lines_from_text,
    normalize_key,
)
from .binding import BindingHub, BindingRecord, DataBinding, Subscriber, subscribe
from .box import Box, BoxWidget
from .card import Card, CardWidget
from .code_block import (
    CodeBlock,
    CodeBlockWidget,
    Token,
    highlight_code_line,
    resolve_language,
    tokenize_code_line,
)
from .diff import (
    Diff,
    DiffLine,
    DiffWidget,
    build_unified_diff,
    make_diff,
    parse_unified_diff,
)
from .empty_state import EmptyState, EmptyStateWidget
from .error_state import ErrorState, ErrorStateWidget
from .gauge import Gauge, GaugeThreshold, GaugeWidget, normalize_thresholds
from .input import (
    FieldValidation,
    Input,
    InputWidget,
    ValidatorResult,
    max_length,
    min_length,
    one_of,
    pattern,
    required,
)
from .key_value import (
    KeyValue,
    KeyValueEntry,
    KeyValueItem,
    KeyValueWidget,
    normalize_entries,
)
from .list import List, ListItem, ListWidget, coerce_list_item
from .loading_state import LoadingState, LoadingStateWidget
from .modal import (
    Modal,
    ModalButton,
    ModalScreen,
    ModalWidget,
    normalize_modal_buttons,
)
from .multiselect import MultiSelect, MultiSelectOption, MultiSelectWidget
from .panel import Panel, PanelWidget
from .progress import Progress, ProgressWidget
from .select import Select, SelectOption, SelectWidget, normalize_options
from .sparkline import Sparkline, SparklineWidget, normalize_spark_values
from .split_pane import Pane, SplitPane, SplitPaneWidget, normalize_panes
from .spinner import Spinner, SpinnerWidget
from .table import Column, Table, TableWidget, normalize_columns
from .tabs import TabItem, Tabs, TabsWidget, normalize_tabs
from .theme import (
    ThemeResolver,
    display_width,
    env_ascii_glyphs,
    env_reduced_motion,
    normalize_theme,
    normalize_tier,
    pad_text,
    parse_hex,
    resolve_theme,
    rgb_to_ansi16,
    rgb_to_ansi256,
    rgb_to_hex,
    truncate_middle,
    truncate_text,
    wrap_text,
)
from .toast import Toast, ToastHost, ToastStack, ToastStackWidget, ToastWidget
from .tree import Tree, TreeNode, TreeWidget, coerce_tree_node, flatten_tree

__version__ = "4.0.0"

__all__ = [
    "CORE_CSS_TOKENS",
    "DEFAULT_EMPTY_TEXT",
    "DEFAULT_ERROR_TEXT",
    "DEFAULT_LOADING_TEXT",
    "RICH_AVAILABLE",
    "STATES",
    "TEXTUAL_AVAILABLE",
    "BarChart",
    "BarChartWidget",
    "BarItem",
    "BindingHub",
    "BindingRecord",
    "Box",
    "BoxWidget",
    "Card",
    "CardWidget",
    "CodeBlock",
    "CodeBlockWidget",
    "Column",
    "DataBinding",
    "Diff",
    "DiffLine",
    "DiffWidget",
    "EmptyState",
    "EmptyStateWidget",
    "ErrorState",
    "ErrorStateWidget",
    "FieldValidation",
    "Gauge",
    "GaugeThreshold",
    "GaugeWidget",
    "Input",
    "InputWidget",
    "KeyEvent",
    "KeyValue",
    "KeyValueEntry",
    "KeyValueItem",
    "KeyValueWidget",
    "Line",
    "List",
    "ListItem",
    "ListWidget",
    "LoadingState",
    "LoadingStateWidget",
    "Modal",
    "ModalButton",
    "ModalScreen",
    "ModalWidget",
    "MouseEvent",
    "MultiSelect",
    "MultiSelectOption",
    "MultiSelectWidget",
    "Pane",
    "Panel",
    "PanelWidget",
    "Progress",
    "ProgressWidget",
    "Select",
    "SelectOption",
    "SelectWidget",
    "Sparkline",
    "SparklineWidget",
    "SplitPane",
    "SplitPaneWidget",
    "Spinner",
    "SpinnerWidget",
    "StateAction",
    "Subscriber",
    "TabItem",
    "Table",
    "TableWidget",
    "Tabs",
    "TabsWidget",
    "TextualWidgetAdapter",
    "ThemeResolver",
    "Toast",
    "ToastHost",
    "ToastStack",
    "ToastStackWidget",
    "ToastWidget",
    "Token",
    "Tree",
    "TreeNode",
    "TreeWidget",
    "ValidatorResult",
    "Widget",
    "action_style",
    "adapt",
    "build_actions",
    "build_unified_diff",
    "coerce_list_item",
    "coerce_tree_node",
    "combine_styles",
    "css_variables",
    "display_width",
    "env_ascii_glyphs",
    "env_reduced_motion",
    "first_enabled",
    "flatten_tree",
    "highlight_code_line",
    "invoke_callback",
    "join_lines",
    "lines_from_text",
    "make_diff",
    "make_textual_adapter",
    "max_length",
    "min_length",
    "normalize_actions",
    "normalize_bars",
    "normalize_columns",
    "normalize_entries",
    "normalize_key",
    "normalize_modal_buttons",
    "normalize_options",
    "normalize_panes",
    "normalize_spark_values",
    "normalize_tabs",
    "normalize_theme",
    "normalize_thresholds",
    "normalize_tier",
    "one_of",
    "pad_text",
    "parse_hex",
    "parse_unified_diff",
    "pattern",
    "render_action_rows",
    "required",
    "resolve_language",
    "resolve_theme",
    "rgb_to_ansi16",
    "rgb_to_ansi256",
    "rgb_to_hex",
    "subscribe",
    "theme_stylesheet",
    "tokenize_code_line",
    "truncate_middle",
    "truncate_text",
    "wrap_state_text",
    "wrap_text",
]

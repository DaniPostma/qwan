"""QWAN Studio graph viewer package.

Public API (import from ``studio.graph`` with ``cli/src`` on ``sys.path``):

Model / parsing
    ``GraphDocument``, ``ModelNode``, ``ModelEdge``, ``PortSpec``, ``OpDef``,
    ``OP_LIST``, ``OP_DEFS``, ``get_op_def``, ``default_attrs``,
    ``create_demo_document``, ``create_empty_document``.

    ``parse_spec(text) -> ParseSpecResult``, ``print_spec(doc) -> str``,
    ``load_document(source) -> GraphDocument`` (accepts document, dict, JSON,
    spec text or a path).

Validation
    ``validate_graph(doc) -> list[ValidationIssue]``,
    ``validate_document(doc) -> GraphValidationResult``.

Layout
    ``layout_graph(doc, options=None, rankdir=None) -> LayoutResult`` (pure
    deterministic layered DAG layout in character cells; LR/TB/RL/BT),
    ``layout_document(doc, ...) -> GraphDocument``.

Rendering / export
    ``render_ascii(doc, ...) -> str`` (ASCII or Unicode box drawing; optional
    ANSI color), ``render_rich(doc, ...)``, ``render_canvas(doc, ...)``,
    ``export_layers``, ``export_topology``, ``export_mermaid``,
    ``export_json``, ``export_all``, ``export_spec``.

Interactive state / Textual UI
    ``GraphViewerState`` (navigation, pan/zoom, search/filter, inspector,
    wiring preview, validation, exports), ``GraphScreen`` (Textual Screen),
    ``GraphViewerApp``, ``run_graph_viewer``.
"""

from .layout import (
    LayoutOptions,
    LayoutResult,
    Point,
    RANK_DIRS,
    layout_document,
    layout_graph,
    rank_summary,
)
from .model import (
    CATEGORY_COLORS,
    CATEGORY_LABELS,
    GRAPH_SPEC_VERSION,
    OP_CATEGORIES,
    OP_DEFS,
    OP_LIST,
    AttrDef,
    GraphDocument,
    GraphValidationResult,
    ModelEdge,
    ModelNode,
    NodePorts,
    OpDef,
    PortSpec,
    ValidationIssue,
    create_demo_document,
    create_empty_document,
    default_attrs,
    describe_edge,
    format_number,
    get_node_ports,
    get_op_category,
    get_op_def,
    get_op_label,
    is_known_op,
    node_box_size,
    node_content_lines,
    node_title,
    ops_by_category,
    port_types_compatible,
    summarize_document,
)
from .parser import (
    ParseSpecResult,
    SpecError,
    SpecValueError,
    format_spec_value,
    load_document,
    parse_graph,
    parse_spec,
    parse_spec_value,
    print_spec,
)
from .render import (
    Canvas,
    export_all,
    export_json,
    export_layers,
    export_mermaid,
    export_topology,
    render_ascii,
    render_canvas,
    render_lines,
    render_minimap,
    render_rich,
    render_text,
    render_unicode,
)
from .screen import (
    TEXTUAL_AVAILABLE,
    GraphCanvasWidget,
    GraphScreen,
    GraphViewerApp,
    run_graph_viewer,
)
from .state import EXPORT_FORMATS, MODES, GraphViewerState
from .validation import (
    format_issue,
    summarize_validation,
    validate_attr_value,
    validate_document,
    validate_graph,
)

# Friendly alias for the export helper.
export_spec = print_spec

__version__ = "1.0.0"

__all__ = [
    "__version__",
    "GRAPH_SPEC_VERSION",
    "OP_CATEGORIES",
    "CATEGORY_LABELS",
    "CATEGORY_COLORS",
    "RANK_DIRS",
    "MODES",
    "EXPORT_FORMATS",
    "TEXTUAL_AVAILABLE",
    # model
    "PortSpec",
    "NodePorts",
    "AttrDef",
    "OpDef",
    "ModelNode",
    "ModelEdge",
    "GraphDocument",
    "ValidationIssue",
    "GraphValidationResult",
    "OP_LIST",
    "OP_DEFS",
    "is_known_op",
    "get_op_def",
    "get_op_label",
    "get_op_category",
    "ops_by_category",
    "default_attrs",
    "get_node_ports",
    "port_types_compatible",
    "format_number",
    "node_title",
    "node_content_lines",
    "node_box_size",
    "describe_edge",
    "create_empty_document",
    "create_demo_document",
    "summarize_document",
    # parser
    "SpecError",
    "SpecValueError",
    "ParseSpecResult",
    "parse_spec_value",
    "format_spec_value",
    "parse_spec",
    "print_spec",
    "export_spec",
    "load_document",
    "parse_graph",
    # validation
    "validate_attr_value",
    "validate_graph",
    "summarize_validation",
    "validate_document",
    "format_issue",
    # layout
    "LayoutOptions",
    "LayoutResult",
    "Point",
    "layout_graph",
    "layout_document",
    "rank_summary",
    # render
    "Canvas",
    "render_canvas",
    "render_lines",
    "render_ascii",
    "render_unicode",
    "render_text",
    "render_rich",
    "render_minimap",
    "export_layers",
    "export_topology",
    "export_mermaid",
    "export_json",
    "export_all",
    # state / UI
    "GraphViewerState",
    "GraphCanvasWidget",
    "GraphScreen",
    "GraphViewerApp",
    "run_graph_viewer",
]

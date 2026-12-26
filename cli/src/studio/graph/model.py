"""Core graph model for the QWAN Studio graph viewer.

The types mirror the Run 1 Studio graph view (``studio/src/views/graph``) but
are pure Python and dependency free.  Nothing in this module imports Textual or
Rich so model/validation/layout code can be reused by non-TUI commands.
"""

from __future__ import annotations

from dataclasses import dataclass, field
from typing import Any, Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

GRAPH_SPEC_VERSION = 1

OP_CATEGORIES: Tuple[str, ...] = (
    "data",
    "dense",
    "norm",
    "activation",
    "attention",
    "loss",
    "shape",
)

CATEGORY_LABELS: Dict[str, str] = {
    "data": "Data",
    "dense": "Dense",
    "norm": "Normalization",
    "activation": "Activation",
    "attention": "Attention",
    "loss": "Loss",
    "shape": "Shape",
}

# Category colors use the Studio graph palette as hex fallbacks.  Anything that
# wants theme-aware colors can map these keys through its own tokens.
CATEGORY_COLORS: Dict[str, str] = {
    "data": "#5eb8ff",
    "dense": "#b49cff",
    "norm": "#f7c15c",
    "activation": "#57e3c2",
    "attention": "#ff8fab",
    "loss": "#ff9e64",
    "shape": "#4dd4c6",
}
DEFAULT_COLOR = "#c9d1d9"
EDGE_COLOR = "#6e7681"
REVERSED_EDGE_COLOR = "#ff8fab"
ERROR_COLOR = "#ff6b6b"
WARNING_COLOR = "#f7c15c"
FOCUS_COLOR = "#ffffff"
SEARCH_COLOR = "#f7c15c"
DIM_COLOR = "#6e7681"

TENSOR_TYPES: Tuple[str, ...] = (
    "tensor",
    "tokens",
    "logits",
    "probs",
    "scalar",
    "shape",
    "any",
)

AttrValue = Any


@dataclass(frozen=True)
class PortSpec:
    name: str
    type: str = "any"
    optional: bool = False
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {"name": self.name, "type": self.type}
        if self.optional:
            out["optional"] = True
        if self.description:
            out["description"] = self.description
        return out


@dataclass(frozen=True)
class NodePorts:
    inputs: Tuple[PortSpec, ...] = ()
    outputs: Tuple[PortSpec, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "inputs": [p.to_dict() for p in self.inputs],
            "outputs": [p.to_dict() for p in self.outputs],
        }


@dataclass(frozen=True)
class AttrDef:
    name: str
    kind: str
    default: Any = None
    options: Tuple[str, ...] = ()
    min: Optional[float] = None
    max: Optional[float] = None
    description: str = ""

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "name": self.name,
            "kind": self.kind,
            "default": self.default,
        }
        if self.options:
            out["options"] = list(self.options)
        if self.min is not None:
            out["min"] = self.min
        if self.max is not None:
            out["max"] = self.max
        if self.description:
            out["description"] = self.description
        return out


@dataclass(frozen=True)
class OpDef:
    op: str
    label: str
    category: str
    description: str
    inputs: Tuple[PortSpec, ...] = ()
    outputs: Tuple[PortSpec, ...] = ()
    attrs: Tuple[AttrDef, ...] = ()

    def to_dict(self) -> Dict[str, Any]:
        return {
            "op": self.op,
            "label": self.label,
            "category": self.category,
            "description": self.description,
            "inputs": [p.to_dict() for p in self.inputs],
            "outputs": [p.to_dict() for p in self.outputs],
            "attrs": [a.to_dict() for a in self.attrs],
        }


@dataclass
class ModelNode:
    id: str
    name: str
    op: str
    attrs: Dict[str, Any] = field(default_factory=dict)
    x: float = 0.0
    y: float = 0.0
    ports: Optional[NodePorts] = None

    def clone(self) -> "ModelNode":
        return ModelNode(
            id=self.id,
            name=self.name,
            op=self.op,
            attrs=clone_attr_value(self.attrs),
            x=self.x,
            y=self.y,
            ports=clone_ports(self.ports),
        )

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "id": self.id,
            "name": self.name,
            "op": self.op,
            "attrs": clone_attr_value(self.attrs),
            "x": self.x,
            "y": self.y,
        }
        if self.ports is not None:
            out["ports"] = self.ports.to_dict()
        return out


@dataclass
class ModelEdge:
    id: str
    from_node: str
    from_port: str
    to_node: str
    to_port: str

    @property
    def source(self) -> Tuple[str, str]:
        return (self.from_node, self.from_port)

    @property
    def target(self) -> Tuple[str, str]:
        return (self.to_node, self.to_port)

    def clone(self) -> "ModelEdge":
        return ModelEdge(
            id=self.id,
            from_node=self.from_node,
            from_port=self.from_port,
            to_node=self.to_node,
            to_port=self.to_port,
        )

    def to_dict(self) -> Dict[str, Any]:
        return {
            "id": self.id,
            "from": {"node": self.from_node, "port": self.from_port},
            "to": {"node": self.to_node, "port": self.to_port},
        }


@dataclass
class GraphDocument:
    version: int = GRAPH_SPEC_VERSION
    name: str = "untitled"
    nodes: List[ModelNode] = field(default_factory=list)
    edges: List[ModelEdge] = field(default_factory=list)
    meta: Dict[str, str] = field(default_factory=dict)
    source_lines: Optional[Dict[str, Dict[str, int]]] = None

    def node_map(self) -> Dict[str, ModelNode]:
        out: Dict[str, ModelNode] = {}
        for node in self.nodes:
            out.setdefault(node.id, node)
        return out

    def edge_map(self) -> Dict[str, ModelEdge]:
        out: Dict[str, ModelEdge] = {}
        for edge in self.edges:
            out.setdefault(edge.id, edge)
        return out

    def node(self, node_id: str) -> Optional[ModelNode]:
        for node in self.nodes:
            if node.id == node_id:
                return node
        return None

    def edge(self, edge_id: str) -> Optional[ModelEdge]:
        for edge in self.edges:
            if edge.id == edge_id:
                return edge
        return None

    def edges_for_node(self, node_id: str) -> List[ModelEdge]:
        return [e for e in self.edges if e.from_node == node_id or e.to_node == node_id]

    def to_dict(self, include_source_lines: bool = False) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "version": self.version,
            "name": self.name,
            "nodes": [n.to_dict() for n in self.nodes],
            "edges": [e.to_dict() for e in self.edges],
        }
        if self.meta:
            out["meta"] = dict(self.meta)
        if include_source_lines and self.source_lines:
            out["sourceLines"] = self.source_lines
        return out

    @classmethod
    def from_dict(cls, data: Mapping[str, Any]) -> "GraphDocument":
        return graph_document_from_dict(data)


@dataclass(frozen=True)
class ValidationIssue:
    severity: str  # "error" | "warning"
    code: str
    message: str
    node_id: Optional[str] = None
    edge_id: Optional[str] = None
    line: Optional[int] = None

    def to_dict(self) -> Dict[str, Any]:
        out: Dict[str, Any] = {
            "severity": self.severity,
            "code": self.code,
            "message": self.message,
        }
        if self.node_id is not None:
            out["nodeId"] = self.node_id
        if self.edge_id is not None:
            out["edgeId"] = self.edge_id
        if self.line is not None:
            out["line"] = self.line
        return out


@dataclass(frozen=True)
class GraphValidationResult:
    issues: Tuple[ValidationIssue, ...]
    error_count: int
    warning_count: int
    valid: bool

    def to_dict(self) -> Dict[str, Any]:
        return {
            "issues": [i.to_dict() for i in self.issues],
            "errorCount": self.error_count,
            "warningCount": self.warning_count,
            "valid": self.valid,
        }


# ---------------------------------------------------------------------------
# Op registry
# ---------------------------------------------------------------------------


def _an(name: str = "x", optional: bool = False) -> PortSpec:
    return PortSpec(name=name, type="any", optional=optional)


def _t(name: str, type_: str, optional: bool = False) -> PortSpec:
    return PortSpec(name=name, type=type_, optional=optional)


def _a(
    name: str,
    kind: str,
    default: Any,
    options: Sequence[str] = (),
    min: Optional[float] = None,
    max: Optional[float] = None,
    description: str = "",
) -> AttrDef:
    return AttrDef(
        name=name,
        kind=kind,
        default=default,
        options=tuple(options),
        min=min,
        max=max,
        description=description,
    )


def _op(
    name: str,
    label: str,
    category: str,
    description: str,
    inputs: Sequence[PortSpec],
    outputs: Sequence[PortSpec],
    attrs: Sequence[AttrDef] = (),
) -> OpDef:
    return OpDef(
        op=name,
        label=label,
        category=category,
        description=description,
        inputs=tuple(inputs),
        outputs=tuple(outputs),
        attrs=tuple(attrs),
    )


OP_LIST: Tuple[OpDef, ...] = (
    # data ---------------------------------------------------------------
    _op(
        "input", "Input", "data", "Graph input tensor with a declared shape.",
        [], [_t("out", "tensor")],
        [
            _a("shape", "int[]", [2, 128], description="Static input dimensions."),
            _a("dtype", "enum", "float32", ["float32", "float16", "bfloat16", "int32", "int64"]),
        ],
    ),
    _op(
        "tokens", "Tokens", "data", "Token id stream produced by the tokenizer.",
        [], [_t("ids", "tokens")],
        [
            _a("vocab_size", "int", 32000, min=1),
            _a("max_seq", "int", 512, min=1),
            _a("pad_id", "int", 0, min=0),
        ],
    ),
    _op(
        "label", "Label", "data", "Supervised target tensor.",
        [], [_t("target", "tensor")],
        [
            _a("num_classes", "int", 10, min=1),
            _a("dtype", "enum", "int64", ["int64", "float32"]),
        ],
    ),
    _op(
        "constant", "Constant", "data", "Constant tensor filled with a scalar value.",
        [], [_t("out", "tensor")],
        [
            _a("value", "float", 0.0),
            _a("shape", "int[]", [1]),
        ],
    ),
    # dense --------------------------------------------------------------
    _op(
        "embedding", "Embedding", "dense", "Lookup table mapping token ids to dense vectors.",
        [_t("ids", "tokens")], [_t("out", "tensor")],
        [
            _a("vocab_size", "int", 32000, min=1),
            _a("dim", "int", 128, min=1),
            _a("scale", "bool", False, description="Scale embeddings by sqrt(dim)."),
        ],
    ),
    _op(
        "linear", "Linear", "dense", "Affine projection y = xW^T + b.",
        [_an("x")], [_an("y")],
        [
            _a("in_features", "int", 128, min=1),
            _a("out_features", "int", 128, min=1),
            _a("bias", "bool", True),
        ],
    ),
    _op(
        "matmul", "MatMul", "dense", "Batched matrix multiply.",
        [_an("a"), _an("b")], [_an("out")],
        [
            _a("transpose_a", "bool", False),
            _a("transpose_b", "bool", False),
        ],
    ),
    _op(
        "add", "Add", "dense", "Elementwise sum, optionally scaled.",
        [_an("a"), _an("b")], [_an("out")],
        [_a("alpha", "float", 1.0)],
    ),
    _op("mul", "Multiply", "dense", "Elementwise product.", [_an("a"), _an("b")], [_an("out")]),
    _op(
        "scale", "Scale", "dense", "Multiply a tensor by a scalar factor.",
        [_an("x")], [_an("y")], [_a("factor", "float", 1.0)],
    ),
    _op(
        "bias_add", "Bias Add", "dense", "Add a learned bias vector.",
        [_an("x")], [_an("y")], [_a("features", "int", 128, min=1)],
    ),
    _op(
        "lm_head", "LM Head", "dense", "Project hidden states to vocabulary logits.",
        [_an("x")], [_t("logits", "logits")],
        [
            _a("vocab_size", "int", 32000, min=1),
            _a("dim", "int", 128, min=1),
            _a("tied", "bool", True),
        ],
    ),
    # norm ---------------------------------------------------------------
    _op(
        "layernorm", "LayerNorm", "norm", "Layer normalization over trailing dimensions.",
        [_an("x")], [_an("y")],
        [
            _a("normalized_shape", "int[]", [128]),
            _a("eps", "float", 1e-5, min=0),
            _a("elementwise_affine", "bool", True),
        ],
    ),
    _op(
        "rmsnorm", "RMSNorm", "norm", "Root-mean-square normalization.",
        [_an("x")], [_an("y")],
        [
            _a("dim", "int", 128, min=1),
            _a("eps", "float", 1e-6, min=0),
        ],
    ),
    _op(
        "batchnorm", "BatchNorm", "norm", "Batch normalization.",
        [_an("x")], [_an("y")],
        [
            _a("num_features", "int", 128, min=1),
            _a("eps", "float", 1e-5, min=0),
            _a("momentum", "float", 0.1, min=0, max=1),
        ],
    ),
    _op(
        "softmax", "Softmax", "norm", "Normalize logits into probabilities.",
        [_an("x")], [_t("y", "probs")],
        [
            _a("axis", "int", -1),
            _a("temperature", "float", 1.0, min=0),
        ],
    ),
    _op(
        "dropout", "Dropout", "norm", "Inverted dropout regularization.",
        [_an("x")], [_an("y")],
        [
            _a("p", "float", 0.1, min=0, max=1),
            _a("training", "bool", False),
        ],
    ),
    # activation ---------------------------------------------------------
    _op("relu", "ReLU", "activation", "Rectified linear unit.", [_an("x")], [_an("y")]),
    _op(
        "gelu", "GELU", "activation", "Gaussian error linear unit.",
        [_an("x")], [_an("y")],
        [_a("approximate", "enum", "none", ["none", "tanh"])],
    ),
    _op("silu", "SiLU", "activation", "Sigmoid linear unit (swish).", [_an("x")], [_an("y")]),
    _op("sigmoid", "Sigmoid", "activation", "Logistic squashing function.", [_an("x")], [_an("y")]),
    _op("tanh", "Tanh", "activation", "Hyperbolic tangent.", [_an("x")], [_an("y")]),
    _op(
        "leaky_relu", "LeakyReLU", "activation", "ReLU with a negative slope.",
        [_an("x")], [_an("y")], [_a("negative_slope", "float", 0.01, min=0)],
    ),
    # attention ----------------------------------------------------------
    _op(
        "attention", "Attention", "attention", "Scaled dot-product attention over q, k, v.",
        [_an("q"), _an("k"), _an("v")], [_an("out")],
        [
            _a("num_heads", "int", 8, min=1),
            _a("head_dim", "int", 64, min=1),
            _a("causal", "bool", True),
            _a("dropout", "float", 0.0, min=0, max=1),
            _a("scale", "float", 1.0, min=0),
        ],
    ),
    _op(
        "mha", "MultiHeadAttention", "attention", "Fused multi-head self-attention block.",
        [_an("x")], [_an("out")],
        [
            _a("num_heads", "int", 8, min=1),
            _a("embed_dim", "int", 128, min=1),
            _a("causal", "bool", True),
            _a("bias", "bool", True),
            _a("dropout", "float", 0.0, min=0, max=1),
        ],
    ),
    _op(
        "rope", "RoPE", "attention", "Rotary position encoding applied to queries/keys.",
        [_an("x")], [_an("out")],
        [
            _a("head_dim", "int", 64, min=1),
            _a("base", "float", 10000.0, min=1),
            _a("max_seq", "int", 2048, min=1),
        ],
    ),
    _op(
        "kv_cache", "KV Cache", "attention", "Append keys/values into the decode cache.",
        [_an("k"), _an("v")], [_t("k_out", "tensor"), _t("v_out", "tensor")],
        [
            _a("max_seq", "int", 2048, min=1),
            _a("num_heads", "int", 8, min=1),
            _a("head_dim", "int", 64, min=1),
        ],
    ),
    _op(
        "flash_attention", "FlashAttention", "attention", "Tiled attention with bounded memory.",
        [_an("q"), _an("k"), _an("v")], [_an("out")],
        [
            _a("num_heads", "int", 8, min=1),
            _a("head_dim", "int", 64, min=1),
            _a("causal", "bool", True),
            _a("block_size", "int", 128, min=1),
        ],
    ),
    # loss ---------------------------------------------------------------
    _op(
        "cross_entropy", "CrossEntropy", "loss", "Softmax cross-entropy loss.",
        [_t("logits", "logits"), _an("target")], [_t("loss", "scalar")],
        [
            _a("ignore_index", "int", -100),
            _a("label_smoothing", "float", 0.0, min=0, max=1),
            _a("reduction", "enum", "mean", ["mean", "sum", "none"]),
        ],
    ),
    _op(
        "mse", "MSE", "loss", "Mean squared error loss.",
        [_an("pred"), _an("target")], [_t("loss", "scalar")],
        [_a("reduction", "enum", "mean", ["mean", "sum", "none"])],
    ),
    _op(
        "kl_div", "KL Divergence", "loss", "Kullback-Leibler divergence between distributions.",
        [_t("log_p", "probs"), _t("q", "probs")], [_t("loss", "scalar")],
        [_a("reduction", "enum", "mean", ["mean", "sum", "none"])],
    ),
    # shape --------------------------------------------------------------
    _op(
        "reshape", "Reshape", "shape", "Reinterpret tensor dimensions.",
        [_an("x")], [_an("y")], [_a("shape", "int[]", [-1, 128])],
    ),
    _op(
        "transpose", "Transpose", "shape", "Swap two dimensions.",
        [_an("x")], [_an("y")],
        [
            _a("dim0", "int", 0),
            _a("dim1", "int", 1),
        ],
    ),
    _op(
        "concat", "Concat", "shape", "Concatenate two tensors along an axis.",
        [_an("a"), _an("b")], [_an("out")], [_a("axis", "int", -1)],
    ),
    _op(
        "split", "Split", "shape", "Split a tensor into equal parts.",
        [_an("x")], [_an("a"), _an("b")],
        [
            _a("axis", "int", -1),
            _a("num_splits", "int", 2, min=2, max=8),
        ],
    ),
    _op(
        "flatten", "Flatten", "shape", "Flatten a contiguous range of dimensions.",
        [_an("x")], [_an("y")],
        [
            _a("start_dim", "int", 1),
            _a("end_dim", "int", -1),
        ],
    ),
    _op(
        "squeeze", "Squeeze", "shape", "Remove a size-1 dimension.",
        [_an("x")], [_an("y")], [_a("dim", "int", 0)],
    ),
    _op(
        "unsqueeze", "Unsqueeze", "shape", "Insert a size-1 dimension.",
        [_an("x")], [_an("y")], [_a("dim", "int", 0)],
    ),
    _op(
        "slice", "Slice", "shape", "Slice a tensor along one dimension.",
        [_an("x")], [_an("y")],
        [
            _a("dim", "int", 0),
            _a("start", "int", 0),
            _a("end", "int", -1),
            _a("step", "int", 1, min=1),
        ],
    ),
)

OP_DEFS: Dict[str, OpDef] = {d.op: d for d in OP_LIST}

UNKNOWN_OP_DEF = OpDef(
    op="unknown",
    label="Unknown",
    category="shape",
    description="Unregistered operator.",
    inputs=(_an("x"),),
    outputs=(_an("y"),),
    attrs=(),
)


def is_known_op(op_name: str) -> bool:
    return op_name in OP_DEFS


def get_op_def(op_name: str) -> OpDef:
    return OP_DEFS.get(op_name, UNKNOWN_OP_DEF)


def get_op_label(op_name: str) -> str:
    d = OP_DEFS.get(op_name)
    return d.label if d else op_name


def get_op_category(op_name: str) -> str:
    d = OP_DEFS.get(op_name)
    return d.category if d else "shape"


def get_category_color(op_name: str) -> str:
    return CATEGORY_COLORS.get(get_op_category(op_name), DEFAULT_COLOR)


def ops_by_category() -> List[Tuple[str, str, List[OpDef]]]:
    return [
        (cat, CATEGORY_LABELS[cat], [d for d in OP_LIST if d.category == cat])
        for cat in OP_CATEGORIES
    ]


def clone_attr_value(value: Any) -> Any:
    if isinstance(value, list):
        return [clone_attr_value(v) for v in value]
    if isinstance(value, tuple):
        return [clone_attr_value(v) for v in value]
    if isinstance(value, dict):
        return {str(k): clone_attr_value(v) for k, v in value.items()}
    return value


def default_attrs(op_name: str) -> Dict[str, Any]:
    d = OP_DEFS.get(op_name)
    if d is None:
        return {}
    return {a.name: clone_attr_value(a.default) for a in d.attrs}


def clone_ports(ports: Optional[NodePorts]) -> Optional[NodePorts]:
    if ports is None:
        return None
    return NodePorts(inputs=tuple(ports.inputs), outputs=tuple(ports.outputs))


def get_node_ports(node: ModelNode) -> NodePorts:
    if node.ports is not None:
        return node.ports
    d = get_op_def(node.op)
    return NodePorts(inputs=d.inputs, outputs=d.outputs)


def find_port(ports: Sequence[PortSpec], name: str) -> Optional[PortSpec]:
    for p in ports:
        if p.name == name:
            return p
    return None


def port_types_compatible(from_type: str, to_type: str) -> bool:
    if not from_type or not to_type:
        return True
    if from_type == "any" or to_type == "any":
        return True
    if from_type == to_type:
        return True
    if to_type == "tensor" and from_type in ("probs", "logits_layout"):
        return True
    return False


def format_number(value: float) -> str:
    """Compact deterministic number formatting used by spec output."""
    if isinstance(value, bool):
        return "true" if value else "false"
    if isinstance(value, int):
        return str(value)
    if isinstance(value, float):
        if value == int(value) and abs(value) < 1e15:
            return str(int(value))
        return format(value, ".12g")
    return str(value)


def _attr_value_text(value: Any, limit: int = 24) -> str:
    if isinstance(value, str):
        text = value
    elif isinstance(value, bool):
        text = "true" if value else "false"
    elif value is None:
        text = "null"
    elif isinstance(value, (int, float)):
        text = format_number(value)
    elif isinstance(value, (list, tuple)):
        text = "[" + ",".join(_attr_value_text(v, limit) for v in value) + "]"
    elif isinstance(value, dict):
        text = "{" + ",".join(f"{k}:{_attr_value_text(v, limit)}" for k, v in sorted(value.items())) + "}"
    else:
        text = str(value)
    text = text.replace("\n", " ")
    if len(text) > limit:
        text = text[: max(0, limit - 1)] + "…"
    return text


def node_attr_lines(node: ModelNode, max_lines: int = 2) -> List[str]:
    if max_lines <= 0 or not node.attrs:
        return []
    # Prefer operator-defined attrs first in definition order, then extras.
    d = OP_DEFS.get(node.op)
    keys: List[str] = []
    if d is not None:
        for a in d.attrs:
            if a.name in node.attrs:
                keys.append(a.name)
    for k in sorted(node.attrs):
        if k not in keys:
            keys.append(k)
    lines: List[str] = []
    for k in keys[:max_lines]:
        lines.append(f"{k}={_attr_value_text(node.attrs[k])}")
    extra = len(keys) - len(lines)
    if extra > 0:
        if len(lines) >= max_lines and lines:
            lines[-1] = lines[-1][:-1] + "…" if lines[-1].endswith("…") else lines[-1] + " …"
        else:
            lines.append(f"+{extra} attrs")
    return lines


def node_content_lines(node: ModelNode, *, show_attrs: bool = True) -> List[str]:
    """Deterministic content lines shown inside a rendered node box."""
    head = f"{node.id} · {node.op}" if node.id != node.op else node.op
    lines = [head]
    if show_attrs:
        lines.extend(node_attr_lines(node, 2))
    return lines


def node_title(node: ModelNode) -> str:
    return node.name if node.name else node.id


def node_box_size(node: ModelNode, *, show_attrs: bool = True, min_width: int = 14, max_width: int = 30) -> Tuple[int, int]:
    """Character-cell width/height of a rendered node box (including border)."""
    content = node_content_lines(node, show_attrs=show_attrs)
    title = node_title(node)
    inner = max([len(title) + 2] + [len(line) for line in content] + [8])
    width = max(min_width, min(max_width, inner + 4))
    height = 2 + len(content)
    return width, height


def node_display_height(node: ModelNode, *, show_attrs: bool = True) -> int:
    return node_box_size(node, show_attrs=show_attrs)[1]


# ---------------------------------------------------------------------------
# Construction / normalization helpers
# ---------------------------------------------------------------------------


def create_empty_document(name: str = "untitled") -> GraphDocument:
    return GraphDocument(version=GRAPH_SPEC_VERSION, name=name, nodes=[], edges=[])


def _parse_port_ref(value: Any) -> Tuple[str, str]:
    if isinstance(value, Mapping):
        return str(value.get("node", "")), str(value.get("port", ""))
    if isinstance(value, str):
        node, _, port = value.partition(".")
        return node, port or "out"
    if isinstance(value, (list, tuple)) and len(value) == 2:
        return str(value[0]), str(value[1])
    return str(value), ""


def _normalize_ports(raw: Any) -> Optional[NodePorts]:
    if raw is None:
        return None
    if isinstance(raw, NodePorts):
        return NodePorts(tuple(raw.inputs), tuple(raw.outputs))

    def conv(items: Any) -> Tuple[PortSpec, ...]:
        out: List[PortSpec] = []
        for item in items or []:
            if isinstance(item, PortSpec):
                out.append(item)
            elif isinstance(item, Mapping):
                out.append(
                    PortSpec(
                        name=str(item.get("name", "")),
                        type=str(item.get("type", "any") or "any"),
                        optional=bool(item.get("optional", False)),
                        description=str(item.get("description", "")),
                    )
                )
            elif isinstance(item, str):
                out.append(PortSpec(name=item, type="any"))
        return tuple(out)

    if isinstance(raw, Mapping):
        return NodePorts(inputs=conv(raw.get("inputs", [])), outputs=conv(raw.get("outputs", [])))
    return None


def graph_document_from_dict(data: Mapping[str, Any]) -> GraphDocument:
    """Build a document from loose JSON-like mappings.

    Accepts the Studio JSON shape, flat edge shapes (``from_node``/``to_node``
    or ``source``/``target``) and optional ``document``/``graph`` wrappers.
    """
    if isinstance(data, Mapping):
        for wrapper in ("document", "graph", "model"):
            inner = data.get(wrapper)
            if isinstance(inner, Mapping) and ("nodes" in inner or "edges" in inner):
                data = inner
                break

    raw_nodes = data.get("nodes", []) or []
    raw_edges = data.get("edges", []) or []

    # Mapping-of-nodes form: {"nodes": {"a": {...}}}
    if isinstance(raw_nodes, Mapping):
        converted: List[Any] = []
        for nid, node in raw_nodes.items():
            if isinstance(node, Mapping):
                item = dict(node)
                item.setdefault("id", nid)
            else:
                item = {"id": str(nid), "op": str(node)}
            converted.append(item)
        raw_nodes = converted

    nodes: List[ModelNode] = []
    for i, raw in enumerate(raw_nodes):
        if isinstance(raw, ModelNode):
            nodes.append(raw.clone())
            continue
        if not isinstance(raw, Mapping):
            continue
        nid = str(raw.get("id", f"node_{i + 1}"))
        op = str(raw.get("op") or raw.get("type") or raw.get("kind") or "identity")
        name = str(raw.get("name", nid))
        attrs_raw = raw.get("attrs")
        if attrs_raw is None:
            attrs_raw = raw.get("attributes", {})
        attrs = clone_attr_value(dict(attrs_raw)) if isinstance(attrs_raw, Mapping) else {}
        try:
            x = float(raw.get("x", 0.0))
        except (TypeError, ValueError):
            x = 0.0
        try:
            y = float(raw.get("y", 0.0))
        except (TypeError, ValueError):
            y = 0.0
        ports = _normalize_ports(raw.get("ports"))
        nodes.append(ModelNode(id=nid, name=name, op=op, attrs=attrs, x=x, y=y, ports=ports))

    edges: List[ModelEdge] = []
    for i, raw in enumerate(raw_edges):
        if isinstance(raw, ModelEdge):
            edges.append(raw.clone())
            continue
        if not isinstance(raw, Mapping):
            continue
        eid = str(raw.get("id", f"edge_{i + 1}"))
        if "from" in raw or "to" in raw:
            fn, fp = _parse_port_ref(raw.get("from"))
            tn, tp = _parse_port_ref(raw.get("to"))
        elif "source" in raw or "target" in raw:
            fn, fp = _parse_port_ref(raw.get("source"))
            tn, tp = _parse_port_ref(raw.get("target"))
        else:
            fn = str(raw.get("from_node") or raw.get("src") or "")
            fp = str(raw.get("from_port") or raw.get("src_port") or "out")
            tn = str(raw.get("to_node") or raw.get("dst") or "")
            tp = str(raw.get("to_port") or raw.get("dst_port") or "x")
            if not fp and fn:
                fn, fp = _parse_port_ref(fn)
            if not tp and tn:
                tn, tp = _parse_port_ref(tn)
        edges.append(ModelEdge(id=eid, from_node=fn, from_port=fp, to_node=tn, to_port=tp))

    version_raw = data.get("version", GRAPH_SPEC_VERSION)
    try:
        version = int(version_raw)
    except (TypeError, ValueError):
        version = GRAPH_SPEC_VERSION
    meta_raw = data.get("meta") or {}
    meta = {str(k): str(v) for k, v in meta_raw.items()} if isinstance(meta_raw, Mapping) else {}
    source_lines_raw = data.get("sourceLines") or data.get("source_lines")
    source_lines: Optional[Dict[str, Dict[str, int]]] = None
    if isinstance(source_lines_raw, Mapping):
        source_lines = {}
        for key in ("nodes", "edges"):
            sub = source_lines_raw.get(key, {})
            if isinstance(sub, Mapping):
                source_lines[key] = {str(k): int(v) for k, v in sub.items() if isinstance(v, (int, float))}
    return GraphDocument(
        version=version,
        name=str(data.get("name", "untitled") or "untitled"),
        nodes=nodes,
        edges=edges,
        meta=meta,
        source_lines=source_lines,
    )


def edge_identity(edge: ModelEdge) -> str:
    return f"{edge.from_node}.{edge.from_port} -> {edge.to_node}.{edge.to_port}"


def describe_edge(edge: ModelEdge) -> str:
    return f"{edge.from_node}.{edge.from_port} → {edge.to_node}.{edge.to_port}"


# ---------------------------------------------------------------------------
# Demo document (tiny attention LM)
# ---------------------------------------------------------------------------


def create_demo_document() -> GraphDocument:
    """Small deterministic demo: tokens → embed → norm → attention → head → loss."""
    nodes: List[ModelNode] = []
    edges: List[ModelEdge] = []
    by_id: Dict[str, ModelNode] = {}

    def add(node_id: str, op_name: str, name: str, attrs: Optional[Dict[str, Any]] = None, x: float = 0, y: float = 0) -> ModelNode:
        merged = default_attrs(op_name)
        if attrs:
            merged.update(attrs)
        node = ModelNode(id=node_id, name=name, op=op_name, attrs=merged, x=x, y=y)
        nodes.append(node)
        by_id[node_id] = node
        return node

    add("tokens", "tokens", "tokens", {"vocab_size": 32000, "max_seq": 256, "pad_id": 0}, 80, 200)
    add("token_embed", "embedding", "token_embed", {"vocab_size": 32000, "dim": 256}, 340, 200)
    add("pre_norm", "rmsnorm", "pre_norm", {"dim": 256}, 600, 200)
    add("self_attention", "mha", "self_attention", {"num_heads": 8, "embed_dim": 256, "causal": True}, 860, 200)
    add("output_head", "lm_head", "output_head", {"vocab_size": 32000, "dim": 256}, 1120, 120)
    add("targets", "label", "targets", {"num_classes": 32000, "dtype": "int64"}, 1120, 320)
    add("ce_loss", "cross_entropy", "ce_loss", {"ignore_index": -100, "label_smoothing": 0, "reduction": "mean"}, 1380, 220)

    counter = 0

    def link(from_node: str, from_port: str, to_node: str, to_port: str) -> None:
        nonlocal counter
        counter += 1
        edges.append(ModelEdge(f"edge_{counter}", from_node, from_port, to_node, to_port))

    link("tokens", "ids", "token_embed", "ids")
    link("token_embed", "out", "pre_norm", "x")
    link("pre_norm", "y", "self_attention", "x")
    link("self_attention", "out", "output_head", "x")
    link("output_head", "logits", "ce_loss", "logits")
    link("targets", "target", "ce_loss", "target")

    return GraphDocument(
        version=GRAPH_SPEC_VERSION,
        name="tiny-attention-lm",
        nodes=nodes,
        edges=edges,
    )


def summarize_document(doc: GraphDocument) -> str:
    return f"{doc.name}: {len(doc.nodes)} nodes, {len(doc.edges)} edges"


__all__ = [
    "GRAPH_SPEC_VERSION",
    "OP_CATEGORIES",
    "CATEGORY_LABELS",
    "CATEGORY_COLORS",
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
    "get_category_color",
    "ops_by_category",
    "default_attrs",
    "clone_attr_value",
    "clone_ports",
    "get_node_ports",
    "find_port",
    "port_types_compatible",
    "format_number",
    "node_attr_lines",
    "node_content_lines",
    "node_title",
    "node_box_size",
    "create_empty_document",
    "graph_document_from_dict",
    "create_demo_document",
    "summarize_document",
]

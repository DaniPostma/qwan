"""Model-spec parser / printer plus flexible document loader.

Grammar (line-oriented, indentation-sensitive only for node blocks):

    # comment
    model "name"
    meta key = value

    node <id>: <op>
      name = "display name"
      pos = <x>, <y>
      ports = custom
      in <port> : <type> [optional]
      out <port> : <type> [optional]
      attr <key> = <value>

    edge <from-node>.<from-port> -> <to-node>.<to-port>
    edge <edge-id>: <from-node>.<from-port> -> <to-node>.<to-port>

Values are ints, floats, booleans, strings (double or single quotes with
escapes), JSON-style arrays / objects and bare enum words.  Output is
deterministic: the same document prints byte-identical text.
"""

from __future__ import annotations

import json
import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple, Union

from .model import (
    GRAPH_SPEC_VERSION,
    AttrValue,
    GraphDocument,
    ModelEdge,
    ModelNode,
    NodePorts,
    PortSpec,
    default_attrs,
    format_number,
    graph_document_from_dict,
    is_known_op,
)

ID_RE = r"[A-Za-z_][A-Za-z0-9_-]*"
NODE_HEADER_RE = re.compile(rf"^node\s+({ID_RE})\s*:\s*({ID_RE})\s*$")
EDGE_RE = re.compile(rf"^edge\s+({ID_RE})\.({ID_RE})\s*->\s*({ID_RE})\.({ID_RE})\s*$")
EDGE_WITH_ID_RE = re.compile(
    rf"^edge\s+({ID_RE})\s*:\s*({ID_RE})\.({ID_RE})\s*->\s*({ID_RE})\.({ID_RE})\s*$"
)
ATTR_RE = re.compile(rf"^attr\s+({ID_RE})\s*=\s*(.+)$")
PORT_RE = re.compile(rf"^(in|out)\s+({ID_RE})\s*:\s*({ID_RE})(\s+optional)?\s*$")
KV_RE = re.compile(rf"^({ID_RE})\s*=\s*(.+)$")
MODEL_RE = re.compile(r"^model\s+(.+)$")
META_RE = re.compile(rf"^meta\s+({ID_RE})\s*=\s*(.+)$")


class SpecValueError(ValueError):
    pass


@dataclass(frozen=True)
class SpecError:
    line: int
    message: str
    code: str = "syntax"

    def to_dict(self) -> Dict[str, Any]:
        return {"line": self.line, "message": self.message, "code": self.code}


@dataclass
class ParseSpecResult:
    ok: bool
    document: Optional[GraphDocument]
    errors: List[SpecError] = field(default_factory=list)
    line_count: int = 0

    def raise_for_errors(self) -> GraphDocument:
        if not self.ok or self.document is None:
            detail = "; ".join(f"line {e.line}: {e.message}" for e in self.errors)
            raise ValueError(f"Invalid model spec: {detail}")
        return self.document


# ---------------------------------------------------------------------------
# Value parser / printer
# ---------------------------------------------------------------------------


def _skip_ws(text: str, i: int) -> int:
    while i < len(text) and text[i] in " \t\r\n":
        i += 1
    return i


def parse_value_at(text: str, start: int) -> Tuple[Any, int]:
    i = _skip_ws(text, start)
    if i >= len(text):
        raise SpecValueError("Expected a value.")
    ch = text[i]

    if ch in ('"', "'"):
        quote = ch
        i += 1
        out: List[str] = []
        while i < len(text):
            c = text[i]
            if c == "\\":
                i += 1
                if i >= len(text):
                    raise SpecValueError("Unterminated escape sequence.")
                esc = text[i]
                if esc == "n":
                    out.append("\n")
                elif esc == "t":
                    out.append("\t")
                elif esc == "r":
                    out.append("\r")
                elif esc == "b":
                    out.append("\b")
                elif esc == "f":
                    out.append("\f")
                elif esc == "u":
                    hx = text[i + 1 : i + 5]
                    if len(hx) != 4 or not re.fullmatch(r"[0-9a-fA-F]{4}", hx):
                        raise SpecValueError("Invalid unicode escape.")
                    out.append(chr(int(hx, 16)))
                    i += 4
                else:
                    out.append(esc)
                i += 1
                continue
            if c == quote:
                return "".join(out), i + 1
            out.append(c)
            i += 1
        raise SpecValueError("Unterminated string literal.")

    if ch == "[":
        i += 1
        items: List[Any] = []
        i = _skip_ws(text, i)
        if i < len(text) and text[i] == "]":
            return items, i + 1
        while i < len(text):
            val, i = parse_value_at(text, i)
            items.append(val)
            i = _skip_ws(text, i)
            if i < len(text) and text[i] == ",":
                i += 1
                i = _skip_ws(text, i)
                if i < len(text) and text[i] == "]":
                    return items, i + 1
                continue
            if i < len(text) and text[i] == "]":
                return items, i + 1
            raise SpecValueError('Expected "," or "]" in array.')
        raise SpecValueError("Unterminated array literal.")

    if ch == "{":
        i += 1
        obj: Dict[str, Any] = {}
        i = _skip_ws(text, i)
        if i < len(text) and text[i] == "}":
            return obj, i + 1
        while i < len(text):
            i = _skip_ws(text, i)
            if i < len(text) and text[i] in ('"', "'"):
                key, i = parse_value_at(text, i)
                key = str(key)
            else:
                m = re.match(r"[A-Za-z_][A-Za-z0-9_\-]*", text[i:])
                if not m:
                    raise SpecValueError("Expected object key.")
                key = m.group(0)
                i += len(key)
            i = _skip_ws(text, i)
            if i >= len(text) or text[i] != ":":
                raise SpecValueError('Expected ":" after object key.')
            i += 1
            val, i = parse_value_at(text, i)
            obj[key] = val
            i = _skip_ws(text, i)
            if i < len(text) and text[i] == ",":
                i += 1
                i = _skip_ws(text, i)
                if i < len(text) and text[i] == "}":
                    return obj, i + 1
                continue
            if i < len(text) and text[i] == "}":
                return obj, i + 1
            raise SpecValueError('Expected "," or "}" in object.')
        raise SpecValueError("Unterminated object literal.")

    # Bare token: number / bool / null / enum word.
    m = re.match(r"[^\s,\]}]+", text[i:])
    if not m:
        raise SpecValueError("Expected a value.")
    token = m.group(0)
    end = i + len(token)
    low = token.lower()
    if low == "true":
        return True, end
    if low == "false":
        return False, end
    if low in ("null", "none"):
        return None, end
    if re.fullmatch(r"[+-]?\d+", token):
        return int(token), end
    if re.fullmatch(r"[+-]?(?:\d+\.\d*|\.\d+|\d+[eE][+-]?\d+|\d+\.\d*[eE][+-]?\d+)", token):
        return float(token), end
    return token, end


def parse_spec_value(text: str) -> Any:
    value, end = parse_value_at(text, 0)
    rest = text[end:].strip()
    if rest:
        raise SpecValueError(f"Unexpected trailing input: {rest!r}")
    return value


def format_spec_value(value: Any) -> str:
    if isinstance(value, bool):
        return "true" if value else "false"
    if value is None:
        return "null"
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return format_number(value)
    if isinstance(value, str):
        return json.dumps(value, ensure_ascii=False)
    if isinstance(value, (list, tuple)):
        return "[" + ", ".join(format_spec_value(v) for v in value) + "]"
    if isinstance(value, dict):
        parts = [f"{json.dumps(str(k), ensure_ascii=False)}: {format_spec_value(value[k])}" for k in sorted(value, key=str)]
        return "{" + ", ".join(parts) + "}"
    return json.dumps(str(value), ensure_ascii=False)


# ---------------------------------------------------------------------------
# Parser
# ---------------------------------------------------------------------------


class _OpenNode:
    __slots__ = ("node", "line", "seen_ports", "seen_attrs")

    def __init__(self, node: ModelNode, line: int) -> None:
        self.node = node
        self.line = line
        self.seen_ports = False
        self.seen_attrs: set[str] = set()


def _strip_comment(raw: str) -> str:
    in_str: Optional[str] = None
    i = 0
    while i < len(raw):
        ch = raw[i]
        if in_str:
            if ch == "\\":
                i += 2
                continue
            if ch == in_str:
                in_str = None
        elif ch in ('"', "'"):
            in_str = ch
        elif ch == "#":
            return raw[:i]
        i += 1
    return raw


def parse_spec(text: str) -> ParseSpecResult:
    normalized = text.replace("\r\n", "\n").replace("\r", "\n")
    raw_lines = normalized.split("\n")
    errors: List[SpecError] = []
    nodes: List[ModelNode] = []
    edges: List[ModelEdge] = []
    source_lines: Dict[str, Dict[str, int]] = {"nodes": {}, "edges": {}}
    node_ids: set[str] = set()
    used_edge_ids: set[str] = set()
    name = "untitled"
    saw_model = False
    meta: Dict[str, str] = {}
    current: Optional[_OpenNode] = None
    edge_counter = 0

    def fail(line_no: int, message: str, code: str = "syntax") -> None:
        errors.append(SpecError(line=line_no, message=message, code=code))

    for idx, raw in enumerate(raw_lines):
        line_no = idx + 1
        stripped = _strip_comment(raw)
        trimmed = stripped.strip()
        if not trimmed:
            continue
        indented = stripped[:1] in (" ", "\t")

        if indented:
            if current is None:
                fail(line_no, "Indented line outside of a node block.", "unexpected-indent")
                continue
            node = current.node

            m = ATTR_RE.match(trimmed)
            if m:
                key, raw_val = m.group(1), m.group(2)
                if key in current.seen_attrs:
                    fail(line_no, f'Duplicate attr "{key}" on node "{node.id}".', "duplicate-attr")
                current.seen_attrs.add(key)
                try:
                    node.attrs[key] = parse_spec_value(raw_val)
                except SpecValueError as exc:
                    fail(line_no, f'Invalid value for attr "{key}": {exc}', "bad-value")
                continue

            m = PORT_RE.match(trimmed)
            if m:
                direction, port_name, port_type, optional = m.group(1), m.group(2), m.group(3), bool(m.group(4))
                if not current.seen_ports:
                    node.ports = NodePorts(inputs=(), outputs=())
                    current.seen_ports = True
                assert node.ports is not None
                existing = node.ports.inputs if direction == "in" else node.ports.outputs
                if any(p.name == port_name for p in existing):
                    fail(line_no, f'Duplicate {direction} port "{port_name}" on node "{node.id}".', "duplicate-port")
                spec = PortSpec(name=port_name, type=port_type or "any", optional=optional)
                if direction == "in":
                    node.ports = NodePorts(inputs=node.ports.inputs + (spec,), outputs=node.ports.outputs)
                else:
                    node.ports = NodePorts(inputs=node.ports.inputs, outputs=node.ports.outputs + (spec,))
                continue

            m = KV_RE.match(trimmed)
            if m:
                key, raw_val = m.group(1), m.group(2)
                if key == "name":
                    try:
                        v = parse_spec_value(raw_val)
                    except SpecValueError as exc:
                        fail(line_no, f"Invalid name: {exc}", "bad-value")
                        continue
                    if not isinstance(v, str):
                        fail(line_no, "Node name must be a string.", "bad-value")
                    else:
                        node.name = v
                    continue
                if key == "pos":
                    nums = [s.strip() for s in raw_val.split(",")]
                    if len(nums) != 2:
                        fail(line_no, 'pos expects "x, y".', "bad-value")
                        continue
                    try:
                        x, y = float(nums[0]), float(nums[1])
                    except ValueError:
                        fail(line_no, "pos coordinates must be finite numbers.", "bad-value")
                        continue
                    if x != x or y != y or x in (float("inf"), float("-inf")) or y in (float("inf"), float("-inf")):
                        fail(line_no, "pos coordinates must be finite numbers.", "bad-value")
                        continue
                    node.x, node.y = x, y
                    continue
                if key == "ports" and raw_val.strip() == "custom":
                    node.ports = NodePorts(inputs=(), outputs=())
                    current.seen_ports = True
                    continue
                fail(line_no, f'Unknown node property "{key}".', "unknown-property")
                continue

            fail(line_no, f'Cannot parse line inside node block: "{trimmed}".', "syntax")
            continue

        # Top-level statement closes any open node block.
        current = None

        m = NODE_HEADER_RE.match(trimmed)
        if m:
            node_id, op_name = m.group(1), m.group(2)
            if node_id in node_ids:
                fail(line_no, f'Duplicate node id "{node_id}".', "duplicate-node")
            node_ids.add(node_id)
            attrs = default_attrs(op_name) if is_known_op(op_name) else {}
            node = ModelNode(id=node_id, name=node_id, op=op_name, attrs=attrs, x=0.0, y=0.0)
            nodes.append(node)
            source_lines["nodes"][node_id] = line_no
            current = _OpenNode(node, line_no)
            continue

        m = EDGE_WITH_ID_RE.match(trimmed)
        if m:
            edge_id, fn, fp, tn, tp = m.group(1), m.group(2), m.group(3), m.group(4), m.group(5)
            if edge_id in used_edge_ids:
                fail(line_no, f'Duplicate edge id "{edge_id}".', "duplicate-edge")
            used_edge_ids.add(edge_id)
            edges.append(ModelEdge(edge_id, fn, fp, tn, tp))
            source_lines["edges"][edge_id] = line_no
            continue

        m = EDGE_RE.match(trimmed)
        if m:
            fn, fp, tn, tp = m.group(1), m.group(2), m.group(3), m.group(4)
            while True:
                edge_counter += 1
                edge_id = f"edge_{edge_counter}"
                if edge_id not in used_edge_ids:
                    break
            used_edge_ids.add(edge_id)
            edges.append(ModelEdge(edge_id, fn, fp, tn, tp))
            source_lines["edges"][edge_id] = line_no
            continue

        m = MODEL_RE.match(trimmed)
        if m:
            if saw_model:
                fail(line_no, "Only one model declaration is allowed.", "duplicate-model")
            saw_model = True
            try:
                v = parse_spec_value(m.group(1))
            except SpecValueError as exc:
                fail(line_no, f"Invalid model name: {exc}", "bad-value")
                continue
            if not isinstance(v, str):
                fail(line_no, "Model name must be a string.", "bad-value")
            else:
                name = v
            continue

        m = META_RE.match(trimmed)
        if m:
            key, raw_val = m.group(1), m.group(2)
            try:
                v = parse_spec_value(raw_val)
            except SpecValueError as exc:
                fail(line_no, f"Invalid meta value: {exc}", "bad-value")
                continue
            meta[key] = v if isinstance(v, str) else format_spec_value(v)
            continue

        fail(line_no, f'Unknown statement: "{trimmed}".', "unknown-statement")

    line_count = len(raw_lines)
    if errors:
        return ParseSpecResult(ok=False, document=None, errors=errors, line_count=line_count)

    doc = GraphDocument(
        version=GRAPH_SPEC_VERSION,
        name=name,
        nodes=nodes,
        edges=edges,
        meta=meta,
        source_lines=source_lines,
    )
    return ParseSpecResult(ok=True, document=doc, errors=[], line_count=line_count)


# ---------------------------------------------------------------------------
# Printer
# ---------------------------------------------------------------------------


def _attr_print_order(node: ModelNode) -> List[str]:
    from .model import OP_DEFS

    d = OP_DEFS.get(node.op)
    order: List[str] = []
    if d is not None:
        for a in d.attrs:
            if a.name in node.attrs:
                order.append(a.name)
    for key in sorted(node.attrs):
        if key not in order:
            order.append(key)
    return order


def _print_port(direction: str, port: PortSpec) -> str:
    suffix = " optional" if port.optional else ""
    return f"  {direction} {port.name} : {port.type or 'any'}{suffix}"


def print_spec(doc: GraphDocument) -> str:
    lines: List[str] = []
    lines.append("# qwan model spec v1")
    lines.append(f"model {json.dumps(doc.name or 'untitled', ensure_ascii=False)}")
    for key in sorted(doc.meta):
        lines.append(f"meta {key} = {json.dumps(str(doc.meta[key]), ensure_ascii=False)}")

    for node in doc.nodes:
        lines.append("")
        lines.append(f"node {node.id}: {node.op}")
        lines.append(f"  name = {json.dumps(node.name, ensure_ascii=False)}")
        lines.append(f"  pos = {format_number(node.x)}, {format_number(node.y)}")
        if node.ports is not None:
            if not node.ports.inputs and not node.ports.outputs:
                lines.append("  ports = custom")
            else:
                for p in node.ports.inputs:
                    lines.append(_print_port("in", p))
                for p in node.ports.outputs:
                    lines.append(_print_port("out", p))
        for key in _attr_print_order(node):
            lines.append(f"  attr {key} = {format_spec_value(node.attrs[key])}")

    if doc.edges:
        lines.append("")
        for edge in doc.edges:
            lines.append(
                f"edge {edge.from_node}.{edge.from_port} -> {edge.to_node}.{edge.to_port}"
            )
    lines.append("")
    return "\n".join(lines)


# ---------------------------------------------------------------------------
# Flexible loader
# ---------------------------------------------------------------------------

SourceLike = Union[GraphDocument, Dict[str, Any], str, bytes, Path]


def load_document(source: SourceLike, *, format: Optional[str] = None) -> GraphDocument:
    """Load a graph document from a document, dict, JSON, spec text or path.

    ``format`` may be ``"spec"``, ``"json"`` or ``None`` for auto-detection.
    A string is treated as a path only when it does not look like inline
    content (no newline / braces) and the path exists.
    """
    if isinstance(source, GraphDocument):
        return source
    if isinstance(source, dict):
        return graph_document_from_dict(source)
    if isinstance(source, (bytes, bytearray)):
        source = bytes(source).decode("utf-8")
    if isinstance(source, Path):
        text = source.read_text(encoding="utf-8")
        fmt = format
    else:
        text = str(source)
        fmt = format
        stripped = text.strip()
        if fmt is None and "\n" not in text and not stripped.startswith(("{", "[")) and len(text) < 4096:
            candidate = Path(text)
            try:
                if candidate.exists() and candidate.is_file():
                    text = candidate.read_text(encoding="utf-8")
                    if candidate.suffix.lower() == ".json":
                        fmt = "json"
                    elif candidate.suffix.lower() in (".qms", ".spec", ".txt", ".graph"):
                        fmt = "spec"
            except OSError:
                pass

    stripped = text.lstrip()
    if fmt is None:
        if stripped.startswith(("{", "[")):
            fmt = "json"
        else:
            fmt = "spec"

    if fmt == "json":
        data = json.loads(text)
        if isinstance(data, list):
            data = {"nodes": data, "edges": []}
        if not isinstance(data, dict):
            raise ValueError("Graph JSON must be an object or node list.")
        return graph_document_from_dict(data)

    result = parse_spec(text)
    return result.raise_for_errors()


# Convenience alias used by integrations.
parse_graph = load_document


__all__ = [
    "SpecError",
    "SpecValueError",
    "ParseSpecResult",
    "parse_value_at",
    "parse_spec_value",
    "format_spec_value",
    "parse_spec",
    "print_spec",
    "load_document",
    "parse_graph",
]

"""Semantic validation for QWAN graph documents."""

from __future__ import annotations

import math
from typing import Any, Dict, List, Optional, Tuple

from .model import (
    AttrDef,
    GraphDocument,
    GraphValidationResult,
    ModelEdge,
    ModelNode,
    OP_DEFS,
    ValidationIssue,
    find_port,
    get_node_ports,
    is_known_op,
    port_types_compatible,
)


def is_attr_value_of_kind(value: Any, kind: str) -> bool:
    if kind == "int":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and float(value).is_integer()
    if kind == "float":
        return isinstance(value, (int, float)) and not isinstance(value, bool) and math.isfinite(float(value))
    if kind == "string":
        return isinstance(value, str)
    if kind == "bool":
        return isinstance(value, bool)
    if kind == "enum":
        return isinstance(value, str)
    if kind == "int[]":
        return isinstance(value, list) and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and float(v).is_integer() for v in value
        )
    if kind == "float[]":
        return isinstance(value, list) and all(
            isinstance(v, (int, float)) and not isinstance(v, bool) and math.isfinite(float(v)) for v in value
        )
    if kind == "json":
        return True
    return True


def validate_attr_value(defn: AttrDef, value: Any) -> Optional[str]:
    if not is_attr_value_of_kind(value, defn.kind):
        what = "an array of numbers" if defn.kind in ("int[]", "float[]") else defn.kind
        return f"{defn.name} expects {what}."
    if defn.kind == "enum" and defn.options and isinstance(value, str) and value not in defn.options:
        return f"{defn.name} must be one of {', '.join(defn.options)}."
    if defn.kind in ("int", "float") and isinstance(value, (int, float)) and not isinstance(value, bool):
        if defn.min is not None and float(value) < defn.min:
            return f"{defn.name} must be >= {defn.min}."
        if defn.max is not None and float(value) > defn.max:
            return f"{defn.name} must be <= {defn.max}."
    if defn.kind in ("int[]", "float[]") and isinstance(value, list):
        for item in value:
            if not isinstance(item, (int, float)) or isinstance(item, bool):
                return f"{defn.name} must contain numbers."
            if defn.min is not None and float(item) < defn.min:
                return f"{defn.name} entries must be >= {defn.min}."
            if defn.max is not None and float(item) > defn.max:
                return f"{defn.name} entries must be <= {defn.max}."
    return None


def _describe_port(edge: ModelEdge) -> str:
    return f"{edge.from_node}.{edge.from_port} → {edge.to_node}.{edge.to_port}"


def validate_graph(doc: GraphDocument) -> List[ValidationIssue]:
    """Return every semantic issue in deterministic order."""
    issues: List[ValidationIssue] = []
    lines = doc.source_lines or {}
    node_lines = lines.get("nodes", {}) if isinstance(lines, dict) else {}
    edge_lines = lines.get("edges", {}) if isinstance(lines, dict) else {}

    node_by_id: Dict[str, ModelNode] = {}

    # ---- nodes ----------------------------------------------------------
    for node in doc.nodes:
        line = node_lines.get(node.id)
        if node.id in node_by_id:
            issues.append(
                ValidationIssue(
                    "error", "duplicate-node", f'Duplicate node id "{node.id}".', node_id=node.id, line=line
                )
            )
        else:
            node_by_id[node.id] = node

        if not (node.name or "").strip():
            issues.append(
                ValidationIssue(
                    "error", "empty-name", f'Node "{node.id}" has an empty name.', node_id=node.id, line=line
                )
            )
        if not node.op:
            issues.append(
                ValidationIssue(
                    "error",
                    "unknown-op",
                    f'Node "{node.name or node.id}" has no operator.',
                    node_id=node.id,
                    line=line,
                )
            )
        elif not is_known_op(node.op):
            issues.append(
                ValidationIssue(
                    "error",
                    "unknown-op",
                    f'Node "{node.name or node.id}" uses unknown operator "{node.op}".',
                    node_id=node.id,
                    line=line,
                )
            )
        else:
            defn = OP_DEFS[node.op]
            attr_defs = {a.name: a for a in defn.attrs}
            for attr_def in defn.attrs:
                if attr_def.name not in node.attrs:
                    issues.append(
                        ValidationIssue(
                            "warning",
                            "missing-attr",
                            f'Node "{node.name or node.id}" ({node.op}) is missing attr "{attr_def.name}"; '
                            f"default {attr_def.default!r} is assumed.",
                            node_id=node.id,
                            line=line,
                        )
                    )
            for key in sorted(node.attrs):
                attr_def = attr_defs.get(key)
                if attr_def is None:
                    issues.append(
                        ValidationIssue(
                            "warning",
                            "unknown-attr",
                            f'Node "{node.name or node.id}" ({node.op}) has unknown attr "{key}".',
                            node_id=node.id,
                            line=line,
                        )
                    )
                    continue
                err = validate_attr_value(attr_def, node.attrs[key])
                if err:
                    issues.append(
                        ValidationIssue(
                            "error",
                            "attr-type",
                            f'Node "{node.name or node.id}": {err}',
                            node_id=node.id,
                            line=line,
                        )
                    )

        if node.ports is not None:
            seen: set[str] = set()
            for p in node.ports.inputs:
                if not p.name.strip():
                    issues.append(
                        ValidationIssue(
                            "error", "empty-port", f'Node "{node.name or node.id}" has an unnamed input port.', node_id=node.id, line=line
                        )
                    )
                if f"in:{p.name}" in seen:
                    issues.append(
                        ValidationIssue(
                            "error", "duplicate-port", f'Node "{node.name or node.id}" has duplicate input port "{p.name}".', node_id=node.id, line=line
                        )
                    )
                seen.add(f"in:{p.name}")
            for p in node.ports.outputs:
                if not p.name.strip():
                    issues.append(
                        ValidationIssue(
                            "error", "empty-port", f'Node "{node.name or node.id}" has an unnamed output port.', node_id=node.id, line=line
                        )
                    )
                if f"out:{p.name}" in seen:
                    issues.append(
                        ValidationIssue(
                            "error", "duplicate-port", f'Node "{node.name or node.id}" has duplicate output port "{p.name}".', node_id=node.id, line=line
                        )
                    )
                seen.add(f"out:{p.name}")

    # ---- edges ----------------------------------------------------------
    seen_pairs: set[str] = set()
    input_feed: Dict[str, ModelEdge] = {}
    for edge in doc.edges:
        line = edge_lines.get(edge.id)
        from_node = node_by_id.get(edge.from_node)
        to_node = node_by_id.get(edge.to_node)
        if from_node is None or to_node is None:
            missing = edge.from_node if from_node is None else edge.to_node
            issues.append(
                ValidationIssue(
                    "error",
                    "dangling-edge",
                    f'Edge {_describe_port(edge)} references missing node "{missing}".',
                    node_id=(to_node.id if from_node is not None and to_node is not None else None),
                    edge_id=edge.id,
                    line=line,
                )
            )
            continue

        from_port = find_port(get_node_ports(from_node).outputs, edge.from_port)
        to_port = find_port(get_node_ports(to_node).inputs, edge.to_port)
        if from_port is None:
            issues.append(
                ValidationIssue(
                    "error",
                    "unknown-port",
                    f'Edge {_describe_port(edge)}: "{from_node.name}" has no output "{edge.from_port}".',
                    node_id=from_node.id,
                    edge_id=edge.id,
                    line=line,
                )
            )
        if to_port is None:
            issues.append(
                ValidationIssue(
                    "error",
                    "unknown-port",
                    f'Edge {_describe_port(edge)}: "{to_node.name}" has no input "{edge.to_port}".',
                    node_id=to_node.id,
                    edge_id=edge.id,
                    line=line,
                )
            )
        if from_port is not None and to_port is not None and not port_types_compatible(from_port.type, to_port.type):
            issues.append(
                ValidationIssue(
                    "error",
                    "type-mismatch",
                    f"Edge {_describe_port(edge)}: type mismatch {from_port.type} → {to_port.type}.",
                    node_id=to_node.id,
                    edge_id=edge.id,
                    line=line,
                )
            )
        if from_port is None or to_port is None:
            continue

        pair_key = f"{edge.from_node}:{edge.from_port}->{edge.to_node}:{edge.to_port}"
        if pair_key in seen_pairs:
            issues.append(
                ValidationIssue(
                    "warning",
                    "duplicate-edge",
                    f"Duplicate edge {_describe_port(edge)}.",
                    edge_id=edge.id,
                    line=line,
                )
            )
        seen_pairs.add(pair_key)

        input_key = f"{edge.to_node}:{edge.to_port}"
        existing_feed = input_feed.get(input_key)
        if existing_feed is not None:
            issues.append(
                ValidationIssue(
                    "error",
                    "multiple-input",
                    f'Input "{to_node.name}.{edge.to_port}" is driven by more than one edge.',
                    node_id=to_node.id,
                    edge_id=edge.id,
                    line=line,
                )
            )
        else:
            input_feed[input_key] = edge

    # ---- required inputs not connected ---------------------------------
    for node in doc.nodes:
        if not is_known_op(node.op):
            continue
        for port in get_node_ports(node).inputs:
            if port.optional:
                continue
            if f"{node.id}:{port.name}" not in input_feed:
                issues.append(
                    ValidationIssue(
                        "warning",
                        "unconnected-input",
                        f'Input "{node.name or node.id}.{port.name}" is not connected.',
                        node_id=node.id,
                        line=node_lines.get(node.id),
                    )
                )

    # ---- cycles (directed DFS, deterministic ids) ----------------------
    adjacency: Dict[str, List[str]] = {node.id: [] for node in doc.nodes}
    for edge in doc.edges:
        if edge.from_node not in node_by_id or edge.to_node not in node_by_id:
            continue
        if edge.to_node not in adjacency[edge.from_node]:
            adjacency[edge.from_node].append(edge.to_node)
    for lst in adjacency.values():
        lst.sort()

    color: Dict[str, int] = {}
    stack: List[str] = []
    reported: set[str] = set()

    def visit(node_id: str) -> None:
        color[node_id] = 1
        stack.append(node_id)
        for next_id in adjacency.get(node_id, []):
            c = color.get(next_id, 0)
            if c == 1:
                start = stack.index(next_id)
                cycle = stack[start:]
                key = "|".join(sorted(cycle))
                if key not in reported:
                    reported.add(key)
                    names = " → ".join((node_by_id[nid].name or nid) for nid in cycle + [cycle[0]])
                    issues.append(
                        ValidationIssue(
                            "error",
                            "cycle",
                            f"Cycle detected: {names}.",
                            node_id=cycle[0],
                            line=node_lines.get(cycle[0]),
                        )
                    )
            elif c == 0:
                visit(next_id)
        stack.pop()
        color[node_id] = 2

    for node_id in sorted(node_by_id):
        if color.get(node_id, 0) == 0:
            visit(node_id)

    return issues


def summarize_validation(issues: List[ValidationIssue]) -> GraphValidationResult:
    errors = sum(1 for i in issues if i.severity == "error")
    warnings = sum(1 for i in issues if i.severity == "warning")
    return GraphValidationResult(
        issues=tuple(issues),
        error_count=errors,
        warning_count=warnings,
        valid=errors == 0,
    )


def validate_document(doc: GraphDocument) -> GraphValidationResult:
    return summarize_validation(validate_graph(doc))


def format_issue(issue: ValidationIssue, index: Optional[int] = None) -> str:
    prefix = f"{index + 1:>2}. " if index is not None else ""
    sev = "ERROR" if issue.severity == "error" else "WARN "
    loc = f" L{issue.line}" if issue.line is not None else ""
    target = ""
    if issue.node_id:
        target = f" [{issue.node_id}]"
    elif issue.edge_id:
        target = f" [{issue.edge_id}]"
    return f"{prefix}{sev} {issue.code}{loc}{target} {issue.message}"


__all__ = [
    "is_attr_value_of_kind",
    "validate_attr_value",
    "validate_graph",
    "summarize_validation",
    "validate_document",
    "format_issue",
]

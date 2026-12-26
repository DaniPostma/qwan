/**
 * QWAN Studio — Graph / Model view: declarative model-spec text format.
 *
 * Grammar (line-oriented, indentation-insensitive inside a node block):
 *
 *   # comment
 *   model "name"
 *
 *   node <id>: <op>
 *     name = "display name"
 *     pos = <x>, <y>
 *     attr <key> = <int|float|bool|"string"|[...]|{...}>
 *     in <port> : <type> [optional]
 *     out <port> : <type> [optional]
 *
 *   edge <from-node>.<from-port> -> <to-node>.<to-port>
 *
 * A node with `in`/`out` lines uses those as explicit port overrides; a node
 * without them inherits the ports of its operator. Printing is deterministic:
 * same document -> byte-identical text -> same document.
 */

import {
  GRAPH_SPEC_VERSION,
  type AttrMap,
  type AttrValue,
  type GraphDocument,
  type ModelEdge,
  type ModelNode,
  type PortSpec,
  type SourceLines,
  defaultAttrs,
  getOpDef,
  isKnownOp,
  NODE_WIDTH,
  NODE_HEADER_H,
  NODE_PORT_H,
  NODE_PAD_BOTTOM,
} from '../model/graph_types.js';

export interface SpecError {
  line: number;
  message: string;
  code?: string;
}

export interface ParseSpecResult {
  ok: boolean;
  document: GraphDocument | null;
  errors: SpecError[];
  /** Number of lines in the source (for editor gutters). */
  lineCount: number;
}

const ID_RE = '[A-Za-z_][A-Za-z0-9_-]*';
const NODE_HEADER_RE = new RegExp(`^node\\s+(${ID_RE})\\s*:\\s*(${ID_RE})\\s*$`);
const EDGE_RE = new RegExp(
  `^edge\\s+(${ID_RE})\\.(${ID_RE})\\s*->\\s*(${ID_RE})\\.(${ID_RE})\\s*$`,
);
const EDGE_WITH_ID_RE = new RegExp(
  `^edge\\s+(${ID_RE})\\s*:\\s*(${ID_RE})\\.(${ID_RE})\\s*->\\s*(${ID_RE})\\.(${ID_RE})\\s*$`,
);
const ATTR_RE = /^attr\s+([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$/;
const PORT_RE = new RegExp(`^(in|out)\\s+(${ID_RE})\\s*:\\s*([A-Za-z_][A-Za-z0-9_]*)(\\s+optional)?\\s*$`);
const KV_RE = /^([A-Za-z_][A-Za-z0-9_]*)\s*=\s*(.+)$/;

/* -------------------------------------------------------------------------- */
/* Value parser / printer                                                     */
/* -------------------------------------------------------------------------- */

export class SpecValueError extends Error {}

/** Parse one literal value from `input`; returns the value and chars consumed. */
function parseValueAt(input: string, start: number): { value: AttrValue; end: number } {
  let i = start;
  const len = input.length;
  const skipWs = (): void => {
    while (i < len && (input[i] === ' ' || input[i] === '\t' || input[i] === '\n' || input[i] === '\r')) i++;
  };
  skipWs();
  if (i >= len) throw new SpecValueError('Expected a value.');
  const ch = input[i];

  if (ch === '"' || ch === "'") {
    const quote = ch;
    i++;
    let out = '';
    while (i < len) {
      const c = input[i];
      if (c === '\\') {
        i++;
        if (i >= len) throw new SpecValueError('Unterminated escape sequence.');
        const esc = input[i];
        switch (esc) {
          case 'n':
            out += '\n';
            break;
          case 't':
            out += '\t';
            break;
          case 'r':
            out += '\r';
            break;
          case 'b':
            out += '\b';
            break;
          case 'f':
            out += '\f';
            break;
          case 'u': {
            const hex = input.slice(i + 1, i + 5);
            if (!/^[0-9a-fA-F]{4}$/.test(hex)) throw new SpecValueError('Invalid unicode escape.');
            out += String.fromCharCode(parseInt(hex, 16));
            i += 4;
            break;
          }
          default:
            out += esc;
            break;
        }
        i++;
        continue;
      }
      if (c === quote) {
        i++;
        return { value: out, end: i };
      }
      out += c;
      i++;
    }
    throw new SpecValueError('Unterminated string literal.');
  }

  if (ch === '[') {
    i++;
    const items: AttrValue[] = [];
    skipWs();
    if (input[i] === ']') return { value: items, end: i + 1 };
    while (i < len) {
      const item = parseValueAt(input, i);
      items.push(item.value);
      i = item.end;
      skipWs();
      if (input[i] === ',') {
        i++;
        skipWs();
        if (input[i] === ']') return { value: items, end: i + 1 };
        continue;
      }
      if (input[i] === ']') return { value: items, end: i + 1 };
      throw new SpecValueError('Expected "," or "]" in array.');
    }
    throw new SpecValueError('Unterminated array literal.');
  }

  if (ch === '{') {
    i++;
    const obj: { [key: string]: AttrValue } = {};
    skipWs();
    if (input[i] === '}') return { value: obj, end: i + 1 };
    while (i < len) {
      skipWs();
      let key: string;
      if (input[i] === '"' || input[i] === "'") {
        const k = parseValueAt(input, i);
        key = String(k.value);
        i = k.end;
      } else {
        const m = /^[A-Za-z_][A-Za-z0-9_]*/.exec(input.slice(i));
        if (!m) throw new SpecValueError('Expected object key.');
        key = m[0];
        i += m[0].length;
      }
      skipWs();
      if (input[i] !== ':') throw new SpecValueError('Expected ":" after object key.');
      i++;
      const val = parseValueAt(input, i);
      obj[key] = val.value;
      i = val.end;
      skipWs();
      if (input[i] === ',') {
        i++;
        skipWs();
        if (input[i] === '}') return { value: obj, end: i + 1 };
        continue;
      }
      if (input[i] === '}') return { value: obj, end: i + 1 };
      throw new SpecValueError('Expected "," or "}" in object.');
    }
    throw new SpecValueError('Unterminated object literal.');
  }

  const rest = input.slice(i);
  if (rest.startsWith('true') && !/[A-Za-z0-9_]/.test(rest[4] ?? '')) return { value: true, end: i + 4 };
  if (rest.startsWith('false') && !/[A-Za-z0-9_]/.test(rest[5] ?? '')) return { value: false, end: i + 5 };
  if (rest.startsWith('null') && !/[A-Za-z0-9_]/.test(rest[4] ?? '')) return { value: null, end: i + 4 };

  const num = /^[+-]?(?:(?:\d+\.?\d*)|(?:\.\d+))(?:[eE][+-]?\d+)?/.exec(rest);
  if (num) {
    const raw = num[0];
    const nextCh = rest[raw.length] ?? '';
    if (!/[A-Za-z0-9_.]/.test(nextCh)) {
      const value = Number(raw);
      if (!Number.isFinite(value)) throw new SpecValueError(`Invalid number "${raw}".`);
      return { value, end: i + raw.length };
    }
  }

  // Bare word -> string (enum values, unquoted identifiers).
  const word = /^[A-Za-z_][A-Za-z0-9_./-]*/.exec(rest);
  if (word) return { value: word[0], end: i + word[0].length };

  throw new SpecValueError(`Unexpected character "${ch}".`);
}

export function parseSpecValue(input: string): AttrValue {
  const { value, end } = parseValueAt(input, 0);
  let i = end;
  while (i < input.length && /\s/.test(input[i])) i++;
  if (i < input.length) throw new SpecValueError(`Unexpected trailing text "${input.slice(i)}".`);
  return value;
}

function formatNumber(value: number): string {
  if (!Number.isFinite(value)) return '0';
  if (Object.is(value, -0)) return '0';
  if (Number.isInteger(value)) return String(value);
  // Compact but round-trippable.
  return String(value);
}

function formatKey(key: string): string {
  return /^[A-Za-z_][A-Za-z0-9_]*$/.test(key) ? key : JSON.stringify(key);
}

export function formatSpecValue(value: AttrValue): string {
  if (value === null) return 'null';
  if (typeof value === 'boolean') return value ? 'true' : 'false';
  if (typeof value === 'number') return formatNumber(value);
  if (typeof value === 'string') return JSON.stringify(value);
  if (Array.isArray(value)) return `[${value.map((v) => formatSpecValue(v)).join(', ')}]`;
  const keys = Object.keys(value).sort();
  return `{${keys.map((k) => `${formatKey(k)}: ${formatSpecValue(value[k])}`).join(', ')}}`;
}

/* -------------------------------------------------------------------------- */
/* Printer                                                                    */
/* -------------------------------------------------------------------------- */

function attrPrintOrder(node: ModelNode): string[] {
  const keys = Object.keys(node.attrs);
  const known = isKnownOp(node.op) ? getOpDef(node.op).attrs.map((a) => a.name) : [];
  const ordered: string[] = [];
  for (const k of known) if (k in node.attrs) ordered.push(k);
  for (const k of keys.sort()) if (!ordered.includes(k)) ordered.push(k);
  return ordered;
}

function printPort(prefix: 'in' | 'out', port: PortSpec): string {
  return `  ${prefix} ${port.name} : ${port.type || 'any'}${port.optional ? ' optional' : ''}`;
}

/** Deterministic printer from a document to model-spec text. */
export function printSpec(doc: GraphDocument): string {
  const lines: string[] = [];
  lines.push('# qwan model spec v1');
  lines.push(`model ${JSON.stringify(doc.name || 'untitled')}`);
  for (const [key, value] of Object.entries(doc.meta ?? {}).sort(([a], [b]) => (a < b ? -1 : a > b ? 1 : 0))) {
    lines.push(`meta ${key} = ${JSON.stringify(value)}`);
  }

  for (const node of doc.nodes) {
    lines.push('');
    lines.push(`node ${node.id}: ${node.op}`);
    lines.push(`  name = ${JSON.stringify(node.name)}`);
    lines.push(`  pos = ${formatNumber(node.x)}, ${formatNumber(node.y)}`);
    if (node.ports) {
      if (node.ports.inputs.length === 0 && node.ports.outputs.length === 0) {
        lines.push('  ports = custom');
      } else {
        for (const p of node.ports.inputs) lines.push(printPort('in', p));
        for (const p of node.ports.outputs) lines.push(printPort('out', p));
      }
    }
    for (const key of attrPrintOrder(node)) {
      lines.push(`  attr ${key} = ${formatSpecValue(node.attrs[key])}`);
    }
  }

  if (doc.edges.length > 0) {
    lines.push('');
    for (const edge of doc.edges) {
      lines.push(`edge ${edge.from.node}.${edge.from.port} -> ${edge.to.node}.${edge.to.port}`);
    }
  }
  lines.push('');
  return lines.join('\n');
}

/* -------------------------------------------------------------------------- */
/* Parser                                                                     */
/* -------------------------------------------------------------------------- */

interface OpenNode {
  node: ModelNode;
  line: number;
  seenPorts: boolean;
  seenAttrs: Set<string>;
}

function parseType(raw: string): string {
  return raw.trim() || 'any';
}

/** Parse model-spec text. Syntax errors are collected with 1-based line numbers. */
export function parseSpec(text: string): ParseSpecResult {
  const normalized = text.replace(/\r\n?/g, '\n');
  const rawLines = normalized.split('\n');
  const errors: SpecError[] = [];
  const nodes: ModelNode[] = [];
  const edges: ModelEdge[] = [];
  const sourceLines: SourceLines = { nodes: {}, edges: {} };
  const nodeIds = new Set<string>();
  const usedEdgeIds = new Set<string>();
  let name = 'untitled';
  let sawModel = false;
  const meta: Record<string, string> = {};
  let current: OpenNode | null = null;
  let edgeCounter = 0;

  const fail = (line: number, message: string, code = 'syntax'): void => {
    errors.push({ line, message, code });
  };

  const closeNode = (): void => {
    current = null;
  };

  for (let idx = 0; idx < rawLines.length; idx++) {
    const lineNo = idx + 1;
    let raw = rawLines[idx];
    // Strip comments outside of quotes (simple scanner).
    let inStr: string | null = null;
    for (let c = 0; c < raw.length; c++) {
      const ch = raw[c];
      if (inStr) {
        if (ch === '\\') {
          c++;
          continue;
        }
        if (ch === inStr) inStr = null;
      } else if (ch === '"' || ch === "'") {
        inStr = ch;
      } else if (ch === '#') {
        raw = raw.slice(0, c);
        break;
      }
    }
    const trimmed = raw.trim();
    if (!trimmed) continue;

    // Indented lines belong to the open node block.
    const indented = /^[ \t]/.test(raw);
    if (indented) {
      if (!current) {
        fail(lineNo, 'Indented line outside of a node block.', 'unexpected-indent');
        continue;
      }
      const open: OpenNode = current;
      const node = open.node;
      let m: RegExpExecArray | null;

      if ((m = ATTR_RE.exec(trimmed))) {
        const key = m[1];
        if (open.seenAttrs.has(key)) {
          fail(lineNo, `Duplicate attr "${key}" on node "${node.id}".`, 'duplicate-attr');
        }
        open.seenAttrs.add(key);
        try {
          node.attrs[key] = parseSpecValue(m[2]);
        } catch (err) {
          fail(lineNo, `Invalid value for attr "${key}": ${(err as Error).message}`, 'bad-value');
        }
        continue;
      }

      if ((m = PORT_RE.exec(trimmed))) {
        const dir = m[1] as 'in' | 'out';
        const portName = m[2];
        const portType = parseType(m[3]);
        const optional = Boolean(m[4]);
        if (!open.seenPorts) {
          node.ports = { inputs: [], outputs: [] };
          open.seenPorts = true;
        }
        const list = dir === 'in' ? node.ports!.inputs : node.ports!.outputs;
        if (list.some((p) => p.name === portName)) {
          fail(lineNo, `Duplicate ${dir} port "${portName}" on node "${node.id}".`, 'duplicate-port');
        }
        list.push(optional ? { name: portName, type: portType, optional: true } : { name: portName, type: portType });
        continue;
      }

      if ((m = KV_RE.exec(trimmed))) {
        const key = m[1];
        const rawVal = m[2];
        if (key === 'name') {
          try {
            const v = parseSpecValue(rawVal);
            if (typeof v !== 'string') {
              fail(lineNo, 'Node name must be a string.', 'bad-value');
            } else {
              node.name = v;
            }
          } catch (err) {
            fail(lineNo, `Invalid name: ${(err as Error).message}`, 'bad-value');
          }
          continue;
        }
        if (key === 'pos') {
          const nums = rawVal.split(',').map((s) => s.trim());
          if (nums.length !== 2) {
            fail(lineNo, 'pos expects "x, y".', 'bad-value');
            continue;
          }
          const x = Number(nums[0]);
          const y = Number(nums[1]);
          if (!Number.isFinite(x) || !Number.isFinite(y)) {
            fail(lineNo, 'pos coordinates must be finite numbers.', 'bad-value');
            continue;
          }
          node.x = x;
          node.y = y;
          continue;
        }
        if (key === 'ports' && rawVal.trim() === 'custom') {
          node.ports = { inputs: [], outputs: [] };
          open.seenPorts = true;
          continue;
        }
        fail(lineNo, `Unknown node property "${key}".`, 'unknown-property');
        continue;
      }

      fail(lineNo, `Cannot parse line inside node block: "${trimmed}".`, 'syntax');
      continue;
    }

    // Top-level statement starts a new block.
    closeNode();

    let m: RegExpExecArray | null;
    if ((m = NODE_HEADER_RE.exec(trimmed))) {
      const id = m[1];
      const opName = m[2];
      if (nodeIds.has(id)) {
        fail(lineNo, `Duplicate node id "${id}".`, 'duplicate-node');
      }
      nodeIds.add(id);
      let attrs: AttrMap;
      if (isKnownOp(opName)) {
        attrs = defaultAttrs(opName);
      } else {
        attrs = {};
      }
      // Track which attrs were explicitly supplied so we can omit defaults
      // from the "missing/unknown attr" view; defaults are merged silently.
      const node: ModelNode = { id, name: id, op: opName, attrs, x: 0, y: 0 };
      nodes.push(node);
      sourceLines.nodes[id] = lineNo;
      current = { node, line: lineNo, seenPorts: false, seenAttrs: new Set<string>() };
      continue;
    }

    if ((m = EDGE_WITH_ID_RE.exec(trimmed))) {
      const edgeId = m[1];
      const [fromNode, fromPort, toNode, toPort] = [m[2], m[3], m[4], m[5]];
      if (usedEdgeIds.has(edgeId)) {
        fail(lineNo, `Duplicate edge id "${edgeId}".`, 'duplicate-edge');
      }
      usedEdgeIds.add(edgeId);
      edges.push({
        id: edgeId,
        from: { node: fromNode, port: fromPort },
        to: { node: toNode, port: toPort },
      });
      sourceLines.edges[edgeId] = lineNo;
      continue;
    }

    if ((m = EDGE_RE.exec(trimmed))) {
      const [fromNode, fromPort, toNode, toPort] = [m[1], m[2], m[3], m[4]];
      let edgeId = '';
      do {
        edgeCounter++;
        edgeId = `edge_${edgeCounter}`;
      } while (usedEdgeIds.has(edgeId));
      usedEdgeIds.add(edgeId);
      edges.push({
        id: edgeId,
        from: { node: fromNode, port: fromPort },
        to: { node: toNode, port: toPort },
      });
      sourceLines.edges[edgeId] = lineNo;
      continue;
    }

    if ((m = /^model\s+(.+)$/.exec(trimmed))) {
      if (sawModel) {
        fail(lineNo, 'Only one model declaration is allowed.', 'duplicate-model');
      }
      sawModel = true;
      try {
        const v = parseSpecValue(m[1]);
        if (typeof v !== 'string') {
          fail(lineNo, 'Model name must be a string.', 'bad-value');
        } else {
          name = v;
        }
      } catch (err) {
        fail(lineNo, `Invalid model name: ${(err as Error).message}`, 'bad-value');
      }
      continue;
    }

    if ((m = /^meta\s+([A-Za-z_][A-Za-z0-9_-]*)\s*=\s*(.+)$/.exec(trimmed))) {
      try {
        const v = parseSpecValue(m[2]);
        meta[m[1]] = typeof v === 'string' ? v : formatSpecValue(v);
      } catch (err) {
        fail(lineNo, `Invalid meta value: ${(err as Error).message}`, 'bad-value');
      }
      continue;
    }

    fail(lineNo, `Unknown statement: "${trimmed}".`, 'unknown-statement');
  }

  const lineCount = rawLines.length;
  if (errors.length > 0) {
    return { ok: false, document: null, errors, lineCount };
  }

  const document: GraphDocument = {
    version: GRAPH_SPEC_VERSION,
    name,
    nodes,
    edges,
    sourceLines,
  };
  if (Object.keys(meta).length > 0) document.meta = meta;
  return { ok: true, document, errors: [], lineCount };
}

/* -------------------------------------------------------------------------- */
/* Misc helpers                                                               */
/* -------------------------------------------------------------------------- */

/** Map a field/port/attr name back to an approximate spec line for a node. */
export function findNodeLine(doc: GraphDocument, nodeId: string): number | undefined {
  return doc.sourceLines?.nodes[nodeId];
}

export function findEdgeLine(doc: GraphDocument, edgeId: string): number | undefined {
  return doc.sourceLines?.edges[edgeId];
}

/** Nominal node size, re-exported for editor gutter math without DOM imports. */
export function nominalNodeHeight(portRows: number): number {
  return NODE_HEADER_H + Math.max(1, portRows) * NODE_PORT_H + NODE_PAD_BOTTOM;
}

export const NOMINAL_NODE_WIDTH = NODE_WIDTH;

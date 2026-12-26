/**
 * QWAN Studio — Graph / Model view: core types, op registry, pure CRUD and
 * graph validation.
 *
 * This module is DOM-free and deterministic. All graph mutations are pure
 * functions returning fresh documents so the store can keep snapshots for
 * undo/redo without defensive cloning.
 */

export const GRAPH_SPEC_VERSION = 1;

export const NODE_WIDTH = 204;
export const NODE_HEADER_H = 30;
export const NODE_PORT_H = 22;
export const NODE_PAD_BOTTOM = 10;
export const PORT_RADIUS = 5;
export const PORT_HIT_RADIUS = 12;
export const GRID_SIZE = 20;

export type OpCategory = 'data' | 'dense' | 'norm' | 'activation' | 'attention' | 'loss' | 'shape';

export const OP_CATEGORIES: readonly OpCategory[] = [
  'data',
  'dense',
  'norm',
  'activation',
  'attention',
  'loss',
  'shape',
] as const;

export const CATEGORY_LABELS: Record<OpCategory, string> = {
  data: 'Data',
  dense: 'Dense',
  norm: 'Normalization',
  activation: 'Activation',
  attention: 'Attention',
  loss: 'Loss',
  shape: 'Shape',
};

export const TENSOR_TYPES = ['tensor', 'tokens', 'logits', 'probs', 'scalar', 'shape', 'any'] as const;
export type TensorType = (typeof TENSOR_TYPES)[number] | string;

export type AttrScalar = string | number | boolean | null;
export type AttrValue = AttrScalar | AttrValue[] | { [key: string]: AttrValue };
export type AttrMap = Record<string, AttrValue>;

export type AttrKind = 'int' | 'float' | 'string' | 'bool' | 'enum' | 'int[]' | 'float[]' | 'json';

export interface AttrDef {
  name: string;
  kind: AttrKind;
  default: AttrValue;
  options?: string[];
  min?: number;
  max?: number;
  description?: string;
}

export interface PortSpec {
  name: string;
  type: TensorType;
  optional?: boolean;
  description?: string;
}

export interface NodePorts {
  inputs: PortSpec[];
  outputs: PortSpec[];
}

export interface OpDef {
  op: string;
  label: string;
  category: OpCategory;
  description: string;
  inputs: PortSpec[];
  outputs: PortSpec[];
  attrs: AttrDef[];
}

export interface PortRef {
  node: string;
  port: string;
}

export interface ModelNode {
  id: string;
  name: string;
  op: string;
  attrs: AttrMap;
  x: number;
  y: number;
  /** Optional explicit port override. When omitted, ports come from the op. */
  ports?: NodePorts;
}

export interface ModelEdge {
  id: string;
  from: PortRef;
  to: PortRef;
}

export interface SourceLines {
  nodes: Record<string, number>;
  edges: Record<string, number>;
}

export interface GraphDocument {
  version: number;
  name: string;
  nodes: ModelNode[];
  edges: ModelEdge[];
  meta?: Record<string, string>;
  /** Filled by the spec parser for validation messages. Never printed. */
  sourceLines?: SourceLines;
}

export interface Selection {
  nodeIds: string[];
  edgeIds: string[];
}

export interface GraphSnapshot {
  document: GraphDocument;
  selection: Selection;
  label?: string;
}

export type IssueSeverity = 'error' | 'warning';

export interface ValidationIssue {
  severity: IssueSeverity;
  code: string;
  message: string;
  nodeId?: string;
  edgeId?: string;
  line?: number;
}

export interface GraphValidationResult {
  issues: ValidationIssue[];
  errorCount: number;
  warningCount: number;
  valid: boolean;
}

export interface Point {
  x: number;
  y: number;
}

export interface Size {
  width: number;
  height: number;
}

export interface Rect extends Point, Size {}

/* -------------------------------------------------------------------------- */
/* Op registry                                                                */
/* -------------------------------------------------------------------------- */

const an = (name = 'x', optional = false): PortSpec => ({ name, type: 'any', optional });
const t = (name: string, type: TensorType, optional = false): PortSpec => ({ name, type, optional });

function op(
  name: string,
  label: string,
  category: OpCategory,
  description: string,
  inputs: PortSpec[],
  outputs: PortSpec[],
  attrs: AttrDef[] = [],
): OpDef {
  return { op: name, label, category, description, inputs, outputs, attrs };
}

const arr = (n: number, v: number): number[] => Array.from({ length: n }, () => v);

/** Full built-in op vocabulary for the graph view. */
export const OP_LIST: readonly OpDef[] = [
  // data
  op('input', 'Input', 'data', 'Graph input tensor with a declared shape.', [], [t('out', 'tensor')], [
    { name: 'shape', kind: 'int[]', default: [2, 128], description: 'Static input dimensions.' },
    { name: 'dtype', kind: 'enum', default: 'float32', options: ['float32', 'float16', 'bfloat16', 'int32', 'int64'] },
  ]),
  op('tokens', 'Tokens', 'data', 'Token id stream produced by the tokenizer.', [], [t('ids', 'tokens')], [
    { name: 'vocab_size', kind: 'int', default: 32000, min: 1 },
    { name: 'max_seq', kind: 'int', default: 512, min: 1 },
    { name: 'pad_id', kind: 'int', default: 0, min: 0 },
  ]),
  op('label', 'Label', 'data', 'Supervised target tensor.', [], [t('target', 'tensor')], [
    { name: 'num_classes', kind: 'int', default: 10, min: 1 },
    { name: 'dtype', kind: 'enum', default: 'int64', options: ['int64', 'float32'] },
  ]),
  op('constant', 'Constant', 'data', 'Constant tensor filled with a scalar value.', [], [t('out', 'tensor')], [
    { name: 'value', kind: 'float', default: 0 },
    { name: 'shape', kind: 'int[]', default: [1] },
  ]),

  // dense
  op('embedding', 'Embedding', 'dense', 'Lookup table mapping token ids to dense vectors.', [t('ids', 'tokens')], [t('out', 'tensor')], [
    { name: 'vocab_size', kind: 'int', default: 32000, min: 1 },
    { name: 'dim', kind: 'int', default: 128, min: 1 },
    { name: 'scale', kind: 'bool', default: false, description: 'Scale embeddings by sqrt(dim).' },
  ]),
  op('linear', 'Linear', 'dense', 'Affine projection y = xW^T + b.', [an('x')], [an('y')], [
    { name: 'in_features', kind: 'int', default: 128, min: 1 },
    { name: 'out_features', kind: 'int', default: 128, min: 1 },
    { name: 'bias', kind: 'bool', default: true },
  ]),
  op('matmul', 'MatMul', 'dense', 'Batched matrix multiply.', [an('a'), an('b')], [an('out')], [
    { name: 'transpose_a', kind: 'bool', default: false },
    { name: 'transpose_b', kind: 'bool', default: false },
  ]),
  op('add', 'Add', 'dense', 'Elementwise sum, optionally scaled.', [an('a'), an('b')], [an('out')], [
    { name: 'alpha', kind: 'float', default: 1 },
  ]),
  op('mul', 'Multiply', 'dense', 'Elementwise product.', [an('a'), an('b')], [an('out')]),
  op('scale', 'Scale', 'dense', 'Multiply a tensor by a scalar factor.', [an('x')], [an('y')], [
    { name: 'factor', kind: 'float', default: 1 },
  ]),
  op('bias_add', 'Bias Add', 'dense', 'Add a learned bias vector.', [an('x')], [an('y')], [
    { name: 'features', kind: 'int', default: 128, min: 1 },
  ]),
  op('lm_head', 'LM Head', 'dense', 'Project hidden states to vocabulary logits.', [an('x')], [t('logits', 'logits')], [
    { name: 'vocab_size', kind: 'int', default: 32000, min: 1 },
    { name: 'dim', kind: 'int', default: 128, min: 1 },
    { name: 'tied', kind: 'bool', default: true },
  ]),

  // norm
  op('layernorm', 'LayerNorm', 'norm', 'Layer normalization over trailing dimensions.', [an('x')], [an('y')], [
    { name: 'normalized_shape', kind: 'int[]', default: [128] },
    { name: 'eps', kind: 'float', default: 1e-5, min: 0 },
    { name: 'elementwise_affine', kind: 'bool', default: true },
  ]),
  op('rmsnorm', 'RMSNorm', 'norm', 'Root-mean-square normalization.', [an('x')], [an('y')], [
    { name: 'dim', kind: 'int', default: 128, min: 1 },
    { name: 'eps', kind: 'float', default: 1e-6, min: 0 },
  ]),
  op('batchnorm', 'BatchNorm', 'norm', 'Batch normalization.', [an('x')], [an('y')], [
    { name: 'num_features', kind: 'int', default: 128, min: 1 },
    { name: 'eps', kind: 'float', default: 1e-5, min: 0 },
    { name: 'momentum', kind: 'float', default: 0.1, min: 0, max: 1 },
  ]),
  op('softmax', 'Softmax', 'norm', 'Normalize logits into probabilities.', [an('x')], [t('y', 'probs')], [
    { name: 'axis', kind: 'int', default: -1 },
    { name: 'temperature', kind: 'float', default: 1, min: 0 },
  ]),
  op('dropout', 'Dropout', 'norm', 'Inverted dropout regularization.', [an('x')], [an('y')], [
    { name: 'p', kind: 'float', default: 0.1, min: 0, max: 1 },
    { name: 'training', kind: 'bool', default: false },
  ]),

  // activation
  op('relu', 'ReLU', 'activation', 'Rectified linear unit.', [an('x')], [an('y')]),
  op('gelu', 'GELU', 'activation', 'Gaussian error linear unit.', [an('x')], [an('y')], [
    { name: 'approximate', kind: 'enum', default: 'none', options: ['none', 'tanh'] },
  ]),
  op('silu', 'SiLU', 'activation', 'Sigmoid linear unit (swish).', [an('x')], [an('y')]),
  op('sigmoid', 'Sigmoid', 'activation', 'Logistic squashing function.', [an('x')], [an('y')]),
  op('tanh', 'Tanh', 'activation', 'Hyperbolic tangent.', [an('x')], [an('y')]),
  op('leaky_relu', 'LeakyReLU', 'activation', 'ReLU with a negative slope.', [an('x')], [an('y')], [
    { name: 'negative_slope', kind: 'float', default: 0.01, min: 0 },
  ]),

  // attention
  op('attention', 'Attention', 'attention', 'Scaled dot-product attention over q, k, v.', [an('q'), an('k'), an('v')], [an('out')], [
    { name: 'num_heads', kind: 'int', default: 8, min: 1 },
    { name: 'head_dim', kind: 'int', default: 64, min: 1 },
    { name: 'causal', kind: 'bool', default: true },
    { name: 'dropout', kind: 'float', default: 0, min: 0, max: 1 },
    { name: 'scale', kind: 'float', default: 1, min: 0 },
  ]),
  op('mha', 'MultiHeadAttention', 'attention', 'Fused multi-head self-attention block.', [an('x')], [an('out')], [
    { name: 'num_heads', kind: 'int', default: 8, min: 1 },
    { name: 'embed_dim', kind: 'int', default: 128, min: 1 },
    { name: 'causal', kind: 'bool', default: true },
    { name: 'bias', kind: 'bool', default: true },
    { name: 'dropout', kind: 'float', default: 0, min: 0, max: 1 },
  ]),
  op('rope', 'RoPE', 'attention', 'Rotary position encoding applied to queries/keys.', [an('x')], [an('out')], [
    { name: 'head_dim', kind: 'int', default: 64, min: 1 },
    { name: 'base', kind: 'float', default: 10000, min: 1 },
    { name: 'max_seq', kind: 'int', default: 2048, min: 1 },
  ]),
  op('kv_cache', 'KV Cache', 'attention', 'Append keys/values into the decode cache.', [an('k'), an('v')], [t('k_out', 'tensor'), t('v_out', 'tensor')], [
    { name: 'max_seq', kind: 'int', default: 2048, min: 1 },
    { name: 'num_heads', kind: 'int', default: 8, min: 1 },
    { name: 'head_dim', kind: 'int', default: 64, min: 1 },
  ]),
  op('flash_attention', 'FlashAttention', 'attention', 'Tiled attention with bounded memory.', [an('q'), an('k'), an('v')], [an('out')], [
    { name: 'num_heads', kind: 'int', default: 8, min: 1 },
    { name: 'head_dim', kind: 'int', default: 64, min: 1 },
    { name: 'causal', kind: 'bool', default: true },
    { name: 'block_size', kind: 'int', default: 128, min: 1 },
  ]),

  // loss
  op('cross_entropy', 'CrossEntropy', 'loss', 'Softmax cross-entropy loss.', [t('logits', 'logits'), an('target')], [t('loss', 'scalar')], [
    { name: 'ignore_index', kind: 'int', default: -100 },
    { name: 'label_smoothing', kind: 'float', default: 0, min: 0, max: 1 },
    { name: 'reduction', kind: 'enum', default: 'mean', options: ['mean', 'sum', 'none'] },
  ]),
  op('mse', 'MSE', 'loss', 'Mean squared error loss.', [an('pred'), an('target')], [t('loss', 'scalar')], [
    { name: 'reduction', kind: 'enum', default: 'mean', options: ['mean', 'sum', 'none'] },
  ]),
  op('kl_div', 'KL Divergence', 'loss', 'Kullback-Leibler divergence between distributions.', [t('log_p', 'probs'), t('q', 'probs')], [t('loss', 'scalar')], [
    { name: 'reduction', kind: 'enum', default: 'mean', options: ['mean', 'sum', 'none'] },
  ]),

  // shape
  op('reshape', 'Reshape', 'shape', 'Reinterpret tensor dimensions.', [an('x')], [an('y')], [
    { name: 'shape', kind: 'int[]', default: [-1, 128] },
  ]),
  op('transpose', 'Transpose', 'shape', 'Swap two dimensions.', [an('x')], [an('y')], [
    { name: 'dim0', kind: 'int', default: 0 },
    { name: 'dim1', kind: 'int', default: 1 },
  ]),
  op('concat', 'Concat', 'shape', 'Concatenate two tensors along an axis.', [an('a'), an('b')], [an('out')], [
    { name: 'axis', kind: 'int', default: -1 },
  ]),
  op('split', 'Split', 'shape', 'Split a tensor into equal parts.', [an('x')], [an('a'), an('b')], [
    { name: 'axis', kind: 'int', default: -1 },
    { name: 'num_splits', kind: 'int', default: 2, min: 2, max: 8 },
  ]),
  op('flatten', 'Flatten', 'shape', 'Flatten a contiguous range of dimensions.', [an('x')], [an('y')], [
    { name: 'start_dim', kind: 'int', default: 1 },
    { name: 'end_dim', kind: 'int', default: -1 },
  ]),
  op('squeeze', 'Squeeze', 'shape', 'Remove a size-1 dimension.', [an('x')], [an('y')], [
    { name: 'dim', kind: 'int', default: 0 },
  ]),
  op('unsqueeze', 'Unsqueeze', 'shape', 'Insert a size-1 dimension.', [an('x')], [an('y')], [
    { name: 'dim', kind: 'int', default: 0 },
  ]),
  op('slice', 'Slice', 'shape', 'Slice a tensor along one dimension.', [an('x')], [an('y')], [
    { name: 'dim', kind: 'int', default: 0 },
    { name: 'start', kind: 'int', default: 0 },
    { name: 'end', kind: 'int', default: -1 },
    { name: 'step', kind: 'int', default: 1, min: 1 },
  ]),
];

export const OP_DEFS: Readonly<Record<string, OpDef>> = Object.freeze(
  OP_LIST.reduce<Record<string, OpDef>>((acc, def) => {
    acc[def.op] = def;
    return acc;
  }, {}),
);

const UNKNOWN_OP_DEF: OpDef = Object.freeze({
  op: 'unknown',
  label: 'Unknown',
  category: 'shape',
  description: 'Unregistered operator.',
  inputs: [an('x')],
  outputs: [an('y')],
  attrs: [],
});

export function isKnownOp(opName: string): boolean {
  return Object.prototype.hasOwnProperty.call(OP_DEFS, opName);
}

export function getOpDef(opName: string): OpDef {
  return OP_DEFS[opName] ?? UNKNOWN_OP_DEF;
}

export function getOpLabel(opName: string): string {
  return OP_DEFS[opName]?.label ?? opName;
}

export function getOpCategory(opName: string): OpCategory {
  return OP_DEFS[opName]?.category ?? 'shape';
}

/** CSS custom property for a category (defined in design/tokens.css). */
export const CATEGORY_COLOR_VARS: Record<OpCategory, string> = {
  data: '--qw-graph-node-input',
  dense: '--qw-graph-node-op',
  norm: '--qw-graph-node-weights',
  activation: '--qw-graph-node-activation',
  attention: '--qw-graph-node-attention',
  loss: '--qw-graph-node-output',
  shape: '--qw-graph-node-const',
};

/** Hex fallbacks for canvas drawing when CSS variables are unavailable. */
export const CATEGORY_FALLBACK_COLORS: Record<OpCategory, string> = {
  data: '#5eb8ff',
  dense: '#b49cff',
  norm: '#f7c15c',
  activation: '#57e3c2',
  attention: '#ff8fab',
  loss: '#ff9e64',
  shape: '#4dd4c6',
};

export function categoryColorVar(category: OpCategory): string {
  return CATEGORY_COLOR_VARS[category];
}

export function opsByCategory(): { category: OpCategory; label: string; ops: OpDef[] }[] {
  return OP_CATEGORIES.map((category) => ({
    category,
    label: CATEGORY_LABELS[category],
    ops: OP_LIST.filter((def) => def.category === category),
  }));
}

export function defaultAttrs(opName: string): AttrMap {
  const def = getOpDef(opName);
  const attrs: AttrMap = {};
  for (const a of def.attrs) {
    attrs[a.name] = cloneAttrValue(a.default);
  }
  return attrs;
}

export function cloneAttrValue(value: AttrValue): AttrValue {
  if (Array.isArray(value)) return value.map((v) => cloneAttrValue(v));
  if (value !== null && typeof value === 'object') {
    const out: { [key: string]: AttrValue } = {};
    for (const key of Object.keys(value)) out[key] = cloneAttrValue(value[key]);
    return out;
  }
  return value;
}

export function cloneAttrs(attrs: AttrMap): AttrMap {
  const out: AttrMap = {};
  for (const key of Object.keys(attrs)) out[key] = cloneAttrValue(attrs[key]);
  return out;
}

export function cloneNode(node: ModelNode): ModelNode {
  const copy: ModelNode = {
    id: node.id,
    name: node.name,
    op: node.op,
    attrs: cloneAttrs(node.attrs),
    x: node.x,
    y: node.y,
  };
  if (node.ports) copy.ports = clonePorts(node.ports);
  return copy;
}

export function clonePorts(ports: NodePorts): NodePorts {
  return {
    inputs: ports.inputs.map((p) => ({ ...p })),
    outputs: ports.outputs.map((p) => ({ ...p })),
  };
}

export function cloneDocument(doc: GraphDocument): GraphDocument {
  const copy: GraphDocument = {
    version: doc.version,
    name: doc.name,
    nodes: doc.nodes.map(cloneNode),
    edges: doc.edges.map((e) => ({
      id: e.id,
      from: { node: e.from.node, port: e.from.port },
      to: { node: e.to.node, port: e.to.port },
    })),
  };
  if (doc.meta) copy.meta = { ...doc.meta };
  if (doc.sourceLines) {
    copy.sourceLines = {
      nodes: { ...doc.sourceLines.nodes },
      edges: { ...doc.sourceLines.edges },
    };
  }
  return copy;
}

/* -------------------------------------------------------------------------- */
/* Ports, geometry helpers                                                    */
/* -------------------------------------------------------------------------- */

export function getNodePorts(node: ModelNode): NodePorts {
  if (node.ports) return node.ports;
  const def = getOpDef(node.op);
  return { inputs: def.inputs, outputs: def.outputs };
}

/** Defensive variant that always returns arrays (for partially built nodes). */
export function getNodePortsSafe(node: ModelNode): NodePorts {
  const ports = getNodePorts(node);
  return {
    inputs: Array.isArray(ports.inputs) ? ports.inputs : [],
    outputs: Array.isArray(ports.outputs) ? ports.outputs : [],
  };
}

export function findPort(ports: PortSpec[], name: string): PortSpec | undefined {
  return ports.find((p) => p.name === name);
}

export function nodeRowCount(node: ModelNode): number {
  const ports = getNodePorts(node);
  return Math.max(ports.inputs.length, ports.outputs.length, 1);
}

export function nodeHeight(node: ModelNode): number {
  return NODE_HEADER_H + nodeRowCount(node) * NODE_PORT_H + NODE_PAD_BOTTOM;
}

export function getNodeSize(node: ModelNode): Size {
  return { width: NODE_WIDTH, height: nodeHeight(node) };
}

export function getNodeRect(node: ModelNode): Rect {
  return { x: node.x, y: node.y, width: NODE_WIDTH, height: nodeHeight(node) };
}

/** World-space anchor of a port (the wire attachment point). */
export function getPortPosition(node: ModelNode, side: 'in' | 'out', index: number): Point {
  const y = node.y + NODE_HEADER_H + NODE_PORT_H * (index + 0.5);
  return { x: side === 'in' ? node.x : node.x + NODE_WIDTH, y };
}

export function getNodePortPoint(node: ModelNode, ref: PortRef, side: 'in' | 'out'): Point | null {
  const ports = getNodePorts(node);
  const list = side === 'in' ? ports.inputs : ports.outputs;
  const index = list.findIndex((p) => p.name === ref.port);
  if (index < 0) return null;
  return getPortPosition(node, side, index);
}

/** Resolve an edge endpoint to a world position, or null if it dangles. */
export function getEdgeEndpointPoint(
  doc: GraphDocument,
  ref: PortRef,
  side: 'in' | 'out',
): Point | null {
  const node = doc.nodes.find((n) => n.id === ref.node);
  if (!node) return null;
  return getNodePortPoint(node, ref, side);
}

export function edgesForNode(doc: GraphDocument, nodeId: string): ModelEdge[] {
  return doc.edges.filter((e) => e.from.node === nodeId || e.to.node === nodeId);
}

export function edgeTouchesPort(doc: GraphDocument, ref: PortRef, side: 'in' | 'out'): ModelEdge | undefined {
  if (side === 'in') {
    return doc.edges.find((e) => e.to.node === ref.node && e.to.port === ref.port);
  }
  return doc.edges.find((e) => e.from.node === ref.node && e.from.port === ref.port);
}

export function boundsOfNodes(nodes: ModelNode[]): Rect | null {
  if (nodes.length === 0) return null;
  let minX = Infinity;
  let minY = Infinity;
  let maxX = -Infinity;
  let maxY = -Infinity;
  for (const node of nodes) {
    const r = getNodeRect(node);
    if (r.x < minX) minX = r.x;
    if (r.y < minY) minY = r.y;
    if (r.x + r.width > maxX) maxX = r.x + r.width;
    if (r.y + r.height > maxY) maxY = r.y + r.height;
  }
  return { x: minX, y: minY, width: maxX - minX, height: maxY - minY };
}

export function rectsIntersect(a: Rect, b: Rect): boolean {
  return a.x < b.x + b.width && a.x + a.width > b.x && a.y < b.y + b.height && a.y + a.height > b.y;
}

export function rectContains(outer: Rect, inner: Rect): boolean {
  return (
    inner.x >= outer.x &&
    inner.y >= outer.y &&
    inner.x + inner.width <= outer.x + outer.width &&
    inner.y + inner.height <= outer.y + outer.height
  );
}

export function snapToGrid(value: number, grid = GRID_SIZE): number {
  return Math.round(value / grid) * grid;
}

/** Deterministic type compatibility for ports. `any` matches everything. */
export function portTypesCompatible(fromType: TensorType, toType: TensorType): boolean {
  if (!fromType || !toType) return true;
  if (fromType === 'any' || toType === 'any') return true;
  if (fromType === toType) return true;
  // scalar losses and probs are numerical tensors; allow loss outputs to feed
  // generic reduction nodes, data label tensors feed loss targets, etc.
  if (toType === 'tensor' && (fromType === 'probs' || fromType === 'logits_layout')) return true;
  return false;
}

/* -------------------------------------------------------------------------- */
/* Document construction                                                      */
/* -------------------------------------------------------------------------- */

export function createEmptyDocument(name = 'untitled'): GraphDocument {
  return { version: GRAPH_SPEC_VERSION, name, nodes: [], edges: [] };
}

export function createSelection(nodeIds: string[] = [], edgeIds: string[] = []): Selection {
  return { nodeIds: [...nodeIds], edgeIds: [...edgeIds] };
}

export function emptySelection(): Selection {
  return { nodeIds: [], edgeIds: [] };
}

export function selectionIsEmpty(sel: Selection): boolean {
  return sel.nodeIds.length === 0 && sel.edgeIds.length === 0;
}

export function selectionsEqual(a: Selection, b: Selection): boolean {
  return (
    a.nodeIds.length === b.nodeIds.length &&
    a.edgeIds.length === b.edgeIds.length &&
    a.nodeIds.every((id, i) => id === b.nodeIds[i]) &&
    a.edgeIds.every((id, i) => id === b.edgeIds[i])
  );
}

export function sanitizeAttrKey(key: string): string {
  return key.replace(/[^A-Za-z0-9_]/g, '_');
}

export function makeNodeId(doc: GraphDocument, opName: string): string {
  const base = sanitizeAttrKey(opName) || 'node';
  const used = new Set(doc.nodes.map((n) => n.id));
  let i = 1;
  while (used.has(`${base}_${i}`)) i++;
  return `${base}_${i}`;
}

export function makeEdgeId(doc: GraphDocument): string {
  const used = new Set(doc.edges.map((e) => e.id));
  let i = 1;
  while (used.has(`edge_${i}`)) i++;
  return `edge_${i}`;
}

export function makeNodeName(doc: GraphDocument, opName: string): string {
  const base = getOpLabel(opName).toLowerCase().replace(/[^a-z0-9]+/g, '_').replace(/^_+|_+$/g, '') || 'node';
  const used = new Set(doc.nodes.map((n) => n.name));
  let i = 1;
  while (used.has(`${base}_${i}`)) i++;
  return `${base}_${i}`;
}

export interface AddNodeOptions {
  id?: string;
  name?: string;
  attrs?: AttrMap;
  ports?: NodePorts;
}

export interface AddNodeResult {
  doc: GraphDocument;
  node: ModelNode;
}

/** Pure add-node op. Always succeeds and assigns a deterministic unique id. */
export function addNode(
  doc: GraphDocument,
  opName: string,
  x: number,
  y: number,
  options: AddNodeOptions = {},
): AddNodeResult {
  const node: ModelNode = {
    id: options.id ?? makeNodeId(doc, opName),
    name: options.name ?? makeNodeName(doc, opName),
    op: opName,
    attrs: options.attrs ? cloneAttrs(options.attrs) : defaultAttrs(opName),
    x,
    y,
  };
  if (options.ports) node.ports = clonePorts(options.ports);
  return {
    doc: { ...doc, nodes: [...doc.nodes, node], sourceLines: undefined },
    node,
  };
}

/** Pure remove-node op. Removes attached edges too. Returns the same doc if nothing matched. */
export function removeNodes(
  doc: GraphDocument,
  ids: readonly string[],
): { doc: GraphDocument; removed: boolean } {
  const idSet = new Set(ids);
  if (!doc.nodes.some((n) => idSet.has(n.id)) && !doc.edges.some((e) => idSet.has(e.from.node) || idSet.has(e.to.node))) {
    return { doc, removed: false };
  }
  return {
    doc: {
      ...doc,
      nodes: doc.nodes.filter((n) => !idSet.has(n.id)),
      edges: doc.edges.filter((e) => !idSet.has(e.from.node) && !idSet.has(e.to.node)),
      sourceLines: undefined,
    },
    removed: true,
  };
}

export function updateNode(
  doc: GraphDocument,
  id: string,
  patch: Partial<Omit<ModelNode, 'id'>>,
): GraphDocument {
  let changed = false;
  const nodes = doc.nodes.map((n) => {
    if (n.id !== id) return n;
    changed = true;
    const next: ModelNode = {
      ...n,
      ...patch,
      attrs: patch.attrs ? cloneAttrs(patch.attrs) : n.attrs,
      ports: patch.ports ? clonePorts(patch.ports) : patch.ports === undefined && 'ports' in patch ? undefined : n.ports,
    };
    if ('ports' in patch && patch.ports === undefined) delete next.ports;
    return next;
  });
  if (!changed) return doc;
  return { ...doc, nodes, sourceLines: undefined };
}

export function setNodeAttr(doc: GraphDocument, id: string, key: string, value: AttrValue): GraphDocument {
  const node = doc.nodes.find((n) => n.id === id);
  if (!node) return doc;
  if (value === undefined) return doc;
  const attrs: AttrMap = { ...node.attrs, [key]: cloneAttrValue(value) };
  return updateNode(doc, id, { attrs });
}

export function removeNodeAttr(doc: GraphDocument, id: string, key: string): GraphDocument {
  const node = doc.nodes.find((n) => n.id === id);
  if (!node || !(key in node.attrs)) return doc;
  const attrs: AttrMap = { ...node.attrs };
  delete attrs[key];
  return updateNode(doc, id, { attrs });
}

/** Change a node's op, resetting attrs to the new op defaults while keeping ports override. */
export function changeNodeOp(doc: GraphDocument, id: string, opName: string): GraphDocument {
  const node = doc.nodes.find((n) => n.id === id);
  if (!node || node.op === opName) return doc;
  return updateNode(doc, id, { op: opName, attrs: defaultAttrs(opName), ports: undefined });
}

/** Move nodes; entries with unknown ids are ignored. */
export function moveNodes(
  doc: GraphDocument,
  positions: ReadonlyMap<string, Point> | Record<string, Point>,
): GraphDocument {
  const get = (id: string): Point | undefined =>
    positions instanceof Map ? positions.get(id) : (positions as Record<string, Point>)[id];
  let changed = false;
  const nodes = doc.nodes.map((n) => {
    const pos = get(n.id);
    if (!pos) return n;
    if (pos.x === n.x && pos.y === n.y) return n;
    changed = true;
    return { ...n, x: pos.x, y: pos.y };
  });
  if (!changed) return doc;
  // Moving does not invalidate source lines for nodes, but line refs are stale
  // enough after edits; keep them so validation can still point at the source.
  return { ...doc, nodes };
}

/* -------------------------------------------------------------------------- */
/* Edge CRUD                                                                  */
/* -------------------------------------------------------------------------- */

export interface ConnectResult {
  doc: GraphDocument;
  edge: ModelEdge | null;
  error?: string;
}

export interface ConnectOptions {
  /** Replace an existing edge feeding the same input port. Default true. */
  replace?: boolean;
  id?: string;
}

/**
 * Pure connect op. Pure structural checks only (existence, direction, port
 * names, self loops); type mismatches are reported by validation so the graph
 * can still hold drafts, but `canConnect` blocks obviously wrong wirings in
 * the canvas.
 */
export function connect(doc: GraphDocument, from: PortRef, to: PortRef, options: ConnectOptions = {}): ConnectResult {
  const fromNode = doc.nodes.find((n) => n.id === from.node);
  const toNode = doc.nodes.find((n) => n.id === to.node);
  if (!fromNode || !toNode) return { doc, edge: null, error: 'Endpoint node does not exist.' };
  if (from.node === to.node) return { doc, edge: null, error: 'Self connections are not allowed.' };
  const fromPort = findPort(getNodePorts(fromNode).outputs, from.port);
  const toPort = findPort(getNodePorts(toNode).inputs, to.port);
  if (!fromPort) return { doc, edge: null, error: `"${fromNode.name}" has no output "${from.port}".` };
  if (!toPort) return { doc, edge: null, error: `"${toNode.name}" has no input "${to.port}".` };
  if (from.node === to.node) return { doc, edge: null, error: 'Self connections are not allowed.' };

  const duplicate = doc.edges.find(
    (e) => e.from.node === from.node && e.from.port === from.port && e.to.node === to.node && e.to.port === to.port,
  );
  if (duplicate) return { doc, edge: duplicate };

  const replace = options.replace !== false;
  let edges = doc.edges;
  if (replace) {
    const existing = doc.edges.find((e) => e.to.node === to.node && e.to.port === to.port);
    if (existing) edges = edges.filter((e) => e.id !== existing.id);
  } else if (doc.edges.some((e) => e.to.node === to.node && e.to.port === to.port)) {
    return { doc, edge: null, error: `Input "${to.port}" on "${toNode.name}" is already connected.` };
  }

  const edge: ModelEdge = {
    id: options.id ?? makeEdgeId(doc),
    from: { node: from.node, port: from.port },
    to: { node: to.node, port: to.port },
  };
  return {
    doc: { ...doc, edges: [...edges, edge], sourceLines: undefined },
    edge,
  };
}

/** Canvas-facing check: structural validity + port type compatibility. */
export function canConnect(doc: GraphDocument, from: PortRef, to: PortRef): { ok: boolean; error?: string } {
  const fromNode = doc.nodes.find((n) => n.id === from.node);
  const toNode = doc.nodes.find((n) => n.id === to.node);
  if (!fromNode || !toNode) return { ok: false, error: 'Endpoint node does not exist.' };
  if (from.node === to.node) return { ok: false, error: 'Self connections are not allowed.' };
  const fromPort = findPort(getNodePorts(fromNode).outputs, from.port);
  const toPort = findPort(getNodePorts(toNode).inputs, to.port);
  if (!fromPort) return { ok: false, error: `No output port "${from.port}".` };
  if (!toPort) return { ok: false, error: `No input port "${to.port}".` };
  if (!portTypesCompatible(fromPort.type, toPort.type)) {
    return { ok: false, error: `Type mismatch: ${fromPort.type} → ${toPort.type}.` };
  }
  return { ok: true };
}

export function removeEdges(doc: GraphDocument, ids: readonly string[]): { doc: GraphDocument; removed: boolean } {
  const idSet = new Set(ids);
  const edges = doc.edges.filter((e) => !idSet.has(e.id));
  if (edges.length === doc.edges.length) return { doc, removed: false };
  return { doc: { ...doc, edges, sourceLines: undefined }, removed: true };
}

export function removeEdge(doc: GraphDocument, id: string): { doc: GraphDocument; removed: boolean } {
  return removeEdges(doc, [id]);
}

/* -------------------------------------------------------------------------- */
/* Duplicate / clipboard ops                                                  */
/* -------------------------------------------------------------------------- */

export interface DuplicateResult {
  doc: GraphDocument;
  nodeIds: string[];
  edges: ModelEdge[];
}

/** Duplicate a set of nodes and the edges between them, offsetting positions. */
export function duplicateNodes(
  doc: GraphDocument,
  ids: readonly string[],
  offset: Point = { x: 32, y: 32 },
): DuplicateResult {
  const idSet = new Set(ids);
  const originals = doc.nodes.filter((n) => idSet.has(n.id));
  if (originals.length === 0) return { doc, nodeIds: [], edges: [] };

  let next = doc;
  const idMap = new Map<string, string>();
  const newIds: string[] = [];
  for (const orig of originals) {
    const newId = makeNodeId(next, orig.op);
    const name = makeNodeName(next, orig.op);
    const copy: ModelNode = {
      ...cloneNode(orig),
      id: newId,
      name,
      x: orig.x + offset.x,
      y: orig.y + offset.y,
    };
    next = { ...next, nodes: [...next.nodes, copy], sourceLines: undefined };
    idMap.set(orig.id, newId);
    newIds.push(newId);
  }

  const newEdges: ModelEdge[] = [];
  for (const edge of doc.edges) {
    if (!idSet.has(edge.from.node) || !idSet.has(edge.to.node)) continue;
    const fromId = idMap.get(edge.from.node);
    const toId = idMap.get(edge.to.node);
    if (!fromId || !toId) continue;
    const res = connect(next, { node: fromId, port: edge.from.port }, { node: toId, port: edge.to.port });
    if (res.edge) {
      next = res.doc;
      newEdges.push(res.edge);
    }
  }
  return { doc: next, nodeIds: newIds, edges: newEdges };
}

export interface ClipboardPayload {
  kind: 'qwan.graph.clipboard';
  version: number;
  nodes: ModelNode[];
  edges: ModelEdge[];
}

/** Serialize selected nodes + internal edges for copy/paste. */
export function extractClipboard(doc: GraphDocument, ids: readonly string[]): ClipboardPayload | null {
  const idSet = new Set(ids);
  const nodes = doc.nodes.filter((n) => idSet.has(n.id)).map(cloneNode);
  if (nodes.length === 0) return null;
  const edges = doc.edges
    .filter((e) => idSet.has(e.from.node) && idSet.has(e.to.node))
    .map((e) => ({ id: e.id, from: { ...e.from }, to: { ...e.to } }));
  return { kind: 'qwan.graph.clipboard', version: GRAPH_SPEC_VERSION, nodes, edges };
}

/** Paste a clipboard payload with fresh ids at an offset. */
export function pasteClipboard(
  doc: GraphDocument,
  payload: ClipboardPayload,
  offset: Point = { x: 40, y: 40 },
): DuplicateResult {
  let next = doc;
  const idMap = new Map<string, string>();
  const newIds: string[] = [];
  for (const node of payload.nodes) {
    const newId = makeNodeId(next, node.op);
    const name = makeNodeName(next, node.op);
    const copy: ModelNode = {
      ...cloneNode(node),
      id: newId,
      name,
      x: node.x + offset.x,
      y: node.y + offset.y,
    };
    next = { ...next, nodes: [...next.nodes, copy], sourceLines: undefined };
    idMap.set(node.id, newId);
    newIds.push(newId);
  }
  const newEdges: ModelEdge[] = [];
  for (const edge of payload.edges) {
    const fromId = idMap.get(edge.from.node);
    const toId = idMap.get(edge.to.node);
    if (!fromId || !toId) continue;
    const res = connect(next, { node: fromId, port: edge.from.port }, { node: toId, port: edge.to.port });
    if (res.edge) {
      next = res.doc;
      newEdges.push(res.edge);
    }
  }
  return { doc: next, nodeIds: newIds, edges: newEdges };
}

/* -------------------------------------------------------------------------- */
/* Validation                                                                 */
/* -------------------------------------------------------------------------- */

function isAttrValueOfKind(value: AttrValue, kind: AttrKind): boolean {
  switch (kind) {
    case 'int':
      return typeof value === 'number' && Number.isFinite(value) && Number.isInteger(value);
    case 'float':
      return typeof value === 'number' && Number.isFinite(value);
    case 'string':
      return typeof value === 'string';
    case 'bool':
      return typeof value === 'boolean';
    case 'enum':
      return typeof value === 'string';
    case 'int[]':
      return Array.isArray(value) && value.every((v) => typeof v === 'number' && Number.isInteger(v));
    case 'float[]':
      return Array.isArray(value) && value.every((v) => typeof v === 'number' && Number.isFinite(v));
    case 'json':
      return true;
    default:
      return true;
  }
}

export function validateAttrValue(def: AttrDef, value: AttrValue): string | null {
  if (!isAttrValueOfKind(value, def.kind)) {
    return `${def.name} expects ${def.kind === 'int[]' || def.kind === 'float[]' ? 'an array of numbers' : def.kind}.`;
  }
  if (def.kind === 'enum' && def.options && typeof value === 'string' && !def.options.includes(value)) {
    return `${def.name} must be one of ${def.options.join(', ')}.`;
  }
  if ((def.kind === 'int' || def.kind === 'float') && typeof value === 'number') {
    if (def.min !== undefined && value < def.min) return `${def.name} must be >= ${def.min}.`;
    if (def.max !== undefined && value > def.max) return `${def.name} must be <= ${def.max}.`;
  }
  if ((def.kind === 'int[]' || def.kind === 'float[]') && Array.isArray(value)) {
    for (const item of value) {
      if (typeof item !== 'number') return `${def.name} must contain numbers.`;
      if (def.min !== undefined && item < def.min) return `${def.name} entries must be >= ${def.min}.`;
      if (def.max !== undefined && item > def.max) return `${def.name} entries must be <= ${def.max}.`;
    }
  }
  return null;
}

function describePort(edge: ModelEdge): string {
  return `${edge.from.node}.${edge.from.port} → ${edge.to.node}.${edge.to.port}`;
}

/**
 * Full semantic validation: unknown ops/attrs, bad attribute types, dangling
 * edges, unknown/incompatible ports, duplicate feeds and cycles.
 */
export function validateGraph(doc: GraphDocument): ValidationIssue[] {
  const issues: ValidationIssue[] = [];
  const lines = doc.sourceLines;
  const nodeById = new Map<string, ModelNode>();

  /* ---- nodes ---- */
  for (const node of doc.nodes) {
    const line = lines?.nodes[node.id];
    if (nodeById.has(node.id)) {
      issues.push({
        severity: 'error',
        code: 'duplicate-node',
        message: `Duplicate node id "${node.id}".`,
        nodeId: node.id,
        line,
      });
    }
    nodeById.set(node.id, node);

    if (!node.name.trim()) {
      issues.push({
        severity: 'error',
        code: 'empty-name',
        message: `Node "${node.id}" has an empty name.`,
        nodeId: node.id,
        line,
      });
    }
    if (!node.op) {
      issues.push({
        severity: 'error',
        code: 'unknown-op',
        message: `Node "${node.name}" has no operator.`,
        nodeId: node.id,
        line,
      });
    } else if (!isKnownOp(node.op)) {
      issues.push({
        severity: 'error',
        code: 'unknown-op',
        message: `Node "${node.name}" uses unknown operator "${node.op}".`,
        nodeId: node.id,
        line,
      });
    } else {
      const def = OP_DEFS[node.op];
      const defs = new Map(def.attrs.map((a) => [a.name, a]));
      for (const defAttr of def.attrs) {
        if (!(defAttr.name in node.attrs)) {
          issues.push({
            severity: 'warning',
            code: 'missing-attr',
            message: `Node "${node.name}" (${node.op}) is missing attr "${defAttr.name}"; default ${JSON.stringify(defAttr.default)} is assumed.`,
            nodeId: node.id,
            line,
          });
        }
      }
      for (const key of Object.keys(node.attrs)) {
        const attrDef = defs.get(key);
        if (!attrDef) {
          issues.push({
            severity: 'warning',
            code: 'unknown-attr',
            message: `Node "${node.name}" (${node.op}) has unknown attr "${key}".`,
            nodeId: node.id,
            line,
          });
          continue;
        }
        const err = validateAttrValue(attrDef, node.attrs[key]);
        if (err) {
          issues.push({
            severity: 'error',
            code: 'attr-type',
            message: `Node "${node.name}": ${err}`,
            nodeId: node.id,
            line,
          });
        }
      }
    }

    if (node.ports) {
      const seen = new Set<string>();
      for (const p of node.ports.inputs) {
        if (!p.name.trim()) {
          issues.push({ severity: 'error', code: 'empty-port', message: `Node "${node.name}" has an unnamed input port.`, nodeId: node.id, line });
        }
        if (seen.has(`in:${p.name}`)) {
          issues.push({ severity: 'error', code: 'duplicate-port', message: `Node "${node.name}" has duplicate input port "${p.name}".`, nodeId: node.id, line });
        }
        seen.add(`in:${p.name}`);
      }
      for (const p of node.ports.outputs) {
        if (!p.name.trim()) {
          issues.push({ severity: 'error', code: 'empty-port', message: `Node "${node.name}" has an unnamed output port.`, nodeId: node.id, line });
        }
        if (seen.has(`out:${p.name}`)) {
          issues.push({ severity: 'error', code: 'duplicate-port', message: `Node "${node.name}" has duplicate output port "${p.name}".`, nodeId: node.id, line });
        }
        seen.add(`out:${p.name}`);
      }
    }
  }

  /* ---- edges ---- */
  const seenPairs = new Set<string>();
  const inputFeed = new Map<string, ModelEdge>();
  for (const edge of doc.edges) {
    const line = lines?.edges[edge.id];
    const fromNode = nodeById.get(edge.from.node);
    const toNode = nodeById.get(edge.to.node);
    if (!fromNode || !toNode) {
      const missing = !fromNode ? edge.from.node : edge.to.node;
      issues.push({
        severity: 'error',
        code: 'dangling-edge',
        message: `Edge ${describePort(edge)} references missing node "${missing}".`,
        edgeId: edge.id,
        nodeId: fromNode ? toNode?.id : undefined,
        line,
      });
      continue;
    }
    const fromPort = findPort(getNodePorts(fromNode).outputs, edge.from.port);
    const toPort = findPort(getNodePorts(toNode).inputs, edge.to.port);
    if (!fromPort) {
      issues.push({
        severity: 'error',
        code: 'unknown-port',
        message: `Edge ${describePort(edge)}: "${fromNode.name}" has no output "${edge.from.port}".`,
        edgeId: edge.id,
        nodeId: fromNode.id,
        line,
      });
    }
    if (!toPort) {
      issues.push({
        severity: 'error',
        code: 'unknown-port',
        message: `Edge ${describePort(edge)}: "${toNode.name}" has no input "${edge.to.port}".`,
        edgeId: edge.id,
        nodeId: toNode.id,
        line,
      });
    }
    if (fromPort && toPort && !portTypesCompatible(fromPort.type, toPort.type)) {
      issues.push({
        severity: 'error',
        code: 'type-mismatch',
        message: `Edge ${describePort(edge)}: type mismatch ${fromPort.type} → ${toPort.type}.`,
        edgeId: edge.id,
        nodeId: toNode.id,
        line,
      });
    }
    if (!fromPort || !toPort) continue;

    const pairKey = `${edge.from.node}:${edge.from.port}->${edge.to.node}:${edge.to.port}`;
    if (seenPairs.has(pairKey)) {
      issues.push({
        severity: 'warning',
        code: 'duplicate-edge',
        message: `Duplicate edge ${describePort(edge)}.`,
        edgeId: edge.id,
        line,
      });
    }
    seenPairs.add(pairKey);

    const inputKey = `${edge.to.node}:${edge.to.port}`;
    const existingFeed = inputFeed.get(inputKey);
    if (existingFeed) {
      issues.push({
        severity: 'error',
        code: 'multiple-input',
        message: `Input "${toNode.name}.${edge.to.port}" is driven by more than one edge.`,
        edgeId: edge.id,
        nodeId: toNode.id,
        line,
      });
    } else {
      inputFeed.set(inputKey, edge);
    }
  }

  /* ---- required inputs not connected (warnings) ---- */
  for (const node of doc.nodes) {
    if (!isKnownOp(node.op)) continue;
    const ports = getNodePorts(node);
    for (const port of ports.inputs) {
      if (port.optional) continue;
      if (!inputFeed.has(`${node.id}:${port.name}`)) {
        issues.push({
          severity: 'warning',
          code: 'unconnected-input',
          message: `Input "${node.name}.${port.name}" is not connected.`,
          nodeId: node.id,
          line: lines?.nodes[node.id],
        });
      }
    }
  }

  /* ---- cycles (directed, via DFS) ---- */
  const adjacency = new Map<string, string[]>();
  for (const node of doc.nodes) adjacency.set(node.id, []);
  for (const edge of doc.edges) {
    if (!nodeById.has(edge.from.node) || !nodeById.has(edge.to.node)) continue;
    const list = adjacency.get(edge.from.node);
    if (list && !list.includes(edge.to.node)) list.push(edge.to.node);
  }
  for (const list of adjacency.values()) list.sort();
  const color = new Map<string, 0 | 1 | 2>();
  const stack: string[] = [];
  const reported = new Set<string>();
  const visit = (id: string): void => {
    color.set(id, 1);
    stack.push(id);
    for (const nextId of adjacency.get(id) ?? []) {
      const c = color.get(nextId) ?? 0;
      if (c === 1) {
        const start = stack.indexOf(nextId);
        const cycle = stack.slice(start);
        const key = [...cycle].sort().join('|');
        if (!reported.has(key)) {
          reported.add(key);
          const names = [...cycle, cycle[0]].map((nid) => nodeById.get(nid)?.name ?? nid).join(' → ');
          issues.push({
            severity: 'error',
            code: 'cycle',
            message: `Cycle detected: ${names}.`,
            nodeId: cycle[0],
            line: lines?.nodes[cycle[0]],
          });
        }
      } else if (c === 0) {
        visit(nextId);
      }
    }
    stack.pop();
    color.set(id, 2);
  };
  for (const node of [...doc.nodes].sort((a, b) => (a.id < b.id ? -1 : a.id > b.id ? 1 : 0))) {
    if ((color.get(node.id) ?? 0) === 0) visit(node.id);
  }

  return issues;
}

export function summarizeValidation(issues: ValidationIssue[]): GraphValidationResult {
  let errorCount = 0;
  let warningCount = 0;
  for (const issue of issues) {
    if (issue.severity === 'error') errorCount++;
    else warningCount++;
  }
  return { issues, errorCount, warningCount, valid: errorCount === 0 };
}

/* -------------------------------------------------------------------------- */
/* Demo document                                                              */
/* -------------------------------------------------------------------------- */

/** Small, deterministic demo model for first launch: tokens → embed → norm → attention → lm_head → loss. */
export function createDemoDocument(): GraphDocument {
  const doc = createEmptyDocument('tiny-attention-lm');
  let d = doc;
  const add = (opName: string, x: number, y: number, name: string, attrs?: AttrMap): ModelNode => {
    const res = addNode(d, opName, x, y, { name, attrs: attrs ? { ...defaultAttrs(opName), ...attrs } : undefined });
    d = res.doc;
    return res.node;
  };
  const tokens = add('tokens', 80, 200, 'tokens', { vocab_size: 32000, max_seq: 256, pad_id: 0 });
  const embed = add('embedding', 340, 200, 'token_embed', { vocab_size: 32000, dim: 256 });
  const norm = add('rmsnorm', 600, 200, 'pre_norm', { dim: 256 });
  const attn = add('mha', 860, 200, 'self_attention', { num_heads: 8, embed_dim: 256, causal: true });
  const head = add('lm_head', 1120, 120, 'output_head', { vocab_size: 32000, dim: 256 });
  const labels = add('label', 1120, 320, 'targets', { num_classes: 32000, dtype: 'int64' });
  const loss = add('cross_entropy', 1380, 220, 'ce_loss', { ignore_index: -100, label_smoothing: 0, reduction: 'mean' });

  const link = (from: ModelNode, fromPort: string, to: ModelNode, toPort: string): void => {
    const res = connect(d, { node: from.id, port: fromPort }, { node: to.id, port: toPort });
    d = res.doc;
  };
  link(tokens, 'ids', embed, 'ids');
  link(embed, 'out', norm, 'x');
  link(norm, 'y', attn, 'x');
  link(attn, 'out', head, 'x');
  link(head, 'logits', loss, 'logits');
  link(labels, 'target', loss, 'target');
  return d;
}

/** Canonical id ordering used when sorting deterministic lists. */
export function compareIds(a: string, b: string): number {
  return a < b ? -1 : a > b ? 1 : 0;
}

/** Convenience for callers that want unused default values (kept for tests). */
export function zeros(size: number, value = 0): number[] {
  return arr(size, value);
}

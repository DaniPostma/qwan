/**
 * QWAN Studio — Graph / Model view: observable store.
 *
 * Owns the graph document, selection, undo/redo history and validation
 * results. Mutations are expressed through the pure ops in graph_types and
 * recorded as snapshots (structural sharing keeps this cheap).
 */

import {
  type AddNodeOptions,
  type AttrMap,
  type AttrValue,
  type ClipboardPayload,
  type ConnectOptions,
  type ConnectResult,
  type GraphDocument,
  type GraphSnapshot,
  type GraphValidationResult,
  type ModelEdge,
  type ModelNode,
  type NodePorts,
  type Point,
  type PortRef,
  type PortSpec,
  type Selection,
  type ValidationIssue,
  GRAPH_SPEC_VERSION,
  addNode as addNodeOp,
  canConnect,
  changeNodeOp,
  cloneDocument,
  connect as connectOp,
  createDemoDocument,
  createEmptyDocument,
  createSelection,
  duplicateNodes as duplicateNodesOp,
  emptySelection,
  extractClipboard,
  getNodePorts,
  moveNodes as moveNodesOp,
  pasteClipboard as pasteClipboardOp,
  removeEdges as removeEdgesOp,
  removeNodeAttr as removeNodeAttrOp,
  removeNodes as removeNodesOp,
  sanitizeAttrKey,
  selectionsEqual,
  setNodeAttr as setNodeAttrOp,
  summarizeValidation,
  updateNode as updateNodeOp,
  validateGraph,
} from '../model/graph_types.js';
import type { LayoutOptions, LayoutResult } from '../layout/dagre_layout.js';
import { layoutGraph } from '../layout/dagre_layout.js';
import { parseSpec, printSpec, type SpecError } from './spec_format.js';

export const HISTORY_LIMIT = 200;

export interface GraphStoreState {
  document: GraphDocument;
  selection: Selection;
  issues: ValidationIssue[];
  validation: GraphValidationResult;
  canUndo: boolean;
  canRedo: boolean;
  undoLabel: string | null;
  redoLabel: string | null;
  revision: number;
  lastAction: string;
  clipboardAvailable: boolean;
}

export type GraphStoreListener = (state: GraphStoreState) => void;

export interface LoadSpecResult {
  ok: boolean;
  errors: SpecError[];
  issues: ValidationIssue[];
}

export interface MoveOptions {
  /** When true, mutate without recording history (drag preview). */
  transient?: boolean;
}

export interface LoadDocumentOptions {
  label?: string;
  resetHistory?: boolean;
  selection?: Selection;
}

export class GraphStore {
  private doc: GraphDocument;
  private selection: Selection = emptySelection();
  private past: GraphSnapshot[] = [];
  private future: GraphSnapshot[] = [];
  private listeners = new Set<GraphStoreListener>();
  private revision = 0;
  private lastAction = '';
  private clipboard: ClipboardPayload | null = null;
  private transaction: { snapshot: GraphSnapshot; depth: number } | null = null;
  private state: GraphStoreState;

  constructor(initial?: GraphDocument) {
    this.doc = initial ? cloneDocument(initial) : createDemoDocument();
    this.state = this.buildState();
  }

  /* ---------------------------------------------------------------------- */
  /* Subscription / read API                                                */
  /* ---------------------------------------------------------------------- */

  getState(): GraphStoreState {
    return this.state;
  }

  getDocument(): GraphDocument {
    return this.doc;
  }

  getSelection(): Selection {
    return this.selection;
  }

  getIssues(): ValidationIssue[] {
    return this.state.issues;
  }

  subscribe(listener: GraphStoreListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  get canUndo(): boolean {
    return this.past.length > 0;
  }

  get canRedo(): boolean {
    return this.future.length > 0;
  }

  /* ---------------------------------------------------------------------- */
  /* Internals                                                              */
  /* ---------------------------------------------------------------------- */

  private buildState(): GraphStoreState {
    const issues = validateGraph(this.doc);
    const validation = summarizeValidation(issues);
    return {
      document: this.doc,
      selection: this.selection,
      issues,
      validation,
      canUndo: this.past.length > 0,
      canRedo: this.future.length > 0,
      undoLabel: this.past.length > 0 ? (this.past[this.past.length - 1].label ?? null) : null,
      redoLabel: this.future.length > 0 ? (this.future[this.future.length - 1].label ?? null) : null,
      revision: this.revision,
      lastAction: this.lastAction,
      clipboardAvailable: this.clipboard !== null,
    };
  }

  private emit(label: string): void {
    this.revision++;
    this.lastAction = label;
    this.state = this.buildState();
    for (const listener of [...this.listeners]) {
      try {
        listener(this.state);
      } catch (err) {
        // A broken listener must not break the store.
        if (typeof console !== 'undefined') console.error('[graph-store] listener error', err);
      }
    }
  }

  private sanitizeSelection(sel: Selection, doc: GraphDocument): Selection {
    const nodeIds = doc.nodes.filter((n) => sel.nodeIds.includes(n.id)).map((n) => n.id);
    const edgeIds = doc.edges.filter((e) => sel.edgeIds.includes(e.id)).map((e) => e.id);
    return { nodeIds, edgeIds };
  }

  private snapshot(label: string): GraphSnapshot {
    return { document: this.doc, selection: this.selection, label };
  }

  private pushPast(snapshot: GraphSnapshot): void {
    this.past.push(snapshot);
    if (this.past.length > HISTORY_LIMIT) this.past.shift();
    this.future = [];
  }

  /**
   * Apply a new document with history. Returns false when nothing changed.
   * The selection is pruned to surviving ids unless a new selection is given.
   */
  private apply(nextDoc: GraphDocument, label: string, nextSelection?: Selection): boolean {
    if (nextDoc === this.doc) {
      if (nextSelection) {
        const sel = this.sanitizeSelection(nextSelection, nextDoc);
        if (!selectionsEqual(sel, this.selection)) {
          this.selection = sel;
          this.emit(label);
        }
      }
      return false;
    }
    const before = this.snapshot(label);
    this.pushPast(before);
    this.doc = nextDoc;
    const desired = nextSelection ?? this.selection;
    this.selection = this.sanitizeSelection(desired, nextDoc);
    this.emit(label);
    return true;
  }

  /** Run a mutation outside of history (must be inside a transaction). */
  private applyTransient(nextDoc: GraphDocument): boolean {
    if (nextDoc === this.doc) return false;
    this.doc = nextDoc;
    this.selection = this.sanitizeSelection(this.selection, nextDoc);
    this.emit('Edit');
    return true;
  }

  /* ---------------------------------------------------------------------- */
  /* Transactions (for drag gestures)                                       */
  /* ---------------------------------------------------------------------- */

  beginTransaction(label = 'Edit'): void {
    if (this.transaction) {
      this.transaction.depth++;
      return;
    }
    this.transaction = { snapshot: this.snapshot(label), depth: 1 };
  }

  get inTransaction(): boolean {
    return this.transaction !== null;
  }

  commitTransaction(): boolean {
    if (!this.transaction) return false;
    this.transaction.depth--;
    if (this.transaction.depth > 0) return false;
    const tx = this.transaction;
    this.transaction = null;
    if (tx.snapshot.document !== this.doc) {
      this.past.push(tx.snapshot);
      if (this.past.length > HISTORY_LIMIT) this.past.shift();
      this.future = [];
      this.emit(tx.snapshot.label ?? 'Edit');
      return true;
    }
    // Selection may have changed during the transaction.
    if (!selectionsEqual(tx.snapshot.selection, this.selection)) {
      this.emit(tx.snapshot.label ?? 'Select');
    }
    return false;
  }

  cancelTransaction(): void {
    if (!this.transaction) return;
    const tx = this.transaction;
    this.transaction = null;
    if (tx.snapshot.document !== this.doc) {
      this.doc = tx.snapshot.document;
      this.selection = this.sanitizeSelection(tx.snapshot.selection, this.doc);
      this.emit('Cancel');
    }
  }

  /* ---------------------------------------------------------------------- */
  /* Node mutations                                                         */
  /* ---------------------------------------------------------------------- */

  addNode(opName: string, x: number, y: number, options?: AddNodeOptions): ModelNode {
    const res = addNodeOp(this.doc, opName, x, y, options);
    this.apply(res.doc, `Add ${opName}`, createSelection([res.node.id]));
    return res.node;
  }

  removeNodes(ids: readonly string[]): number {
    const res = removeNodesOp(this.doc, ids);
    if (!res.removed) return 0;
    this.apply(res.doc, ids.length > 1 ? `Delete ${ids.length} nodes` : 'Delete node');
    return ids.length;
  }

  removeEdges(ids: readonly string[]): number {
    const res = removeEdgesOp(this.doc, ids);
    if (!res.removed) return 0;
    this.apply(res.doc, ids.length > 1 ? `Disconnect ${ids.length} edges` : 'Disconnect edge');
    return ids.length;
  }

  removeSelected(): number {
    let count = 0;
    let doc = this.doc;
    if (this.selection.edgeIds.length > 0) {
      const r = removeEdgesOp(doc, this.selection.edgeIds);
      if (r.removed) {
        doc = r.doc;
        count += this.selection.edgeIds.length;
      }
    }
    if (this.selection.nodeIds.length > 0) {
      const r = removeNodesOp(doc, this.selection.nodeIds);
      if (r.removed) {
        doc = r.doc;
        count += this.selection.nodeIds.length;
      }
    }
    if (count === 0) return 0;
    this.apply(doc, 'Delete selection', emptySelection());
    return count;
  }

  moveNodes(positions: ReadonlyMap<string, Point> | Record<string, Point>, options: MoveOptions = {}): void {
    const next = moveNodesOp(this.doc, positions);
    if (next === this.doc) return;
    if (options.transient || this.transaction) {
      this.applyTransient(next);
    } else {
      this.apply(next, 'Move nodes');
    }
  }

  setNodePosition(id: string, x: number, y: number, options: MoveOptions = {}): void {
    this.moveNodes({ [id]: { x, y } }, options);
  }

  setNodeName(id: string, name: string): void {
    const node = this.doc.nodes.find((n) => n.id === id);
    if (!node || node.name === name) return;
    this.apply(updateNodeOp(this.doc, id, { name }), 'Rename node');
  }

  setNodeOp(id: string, opName: string): void {
    const next = changeNodeOp(this.doc, id, opName);
    if (next === this.doc) return;
    this.apply(next, 'Change operator');
  }

  setNodeAttr(id: string, key: string, value: AttrValue): void {
    const safeKey = sanitizeAttrKey(key);
    if (!safeKey) return;
    const node = this.doc.nodes.find((n) => n.id === id);
    if (!node) return;
    const next = setNodeAttrOp(this.doc, id, safeKey, value);
    if (next === this.doc) return;
    this.apply(next, `Set ${safeKey}`);
  }

  removeNodeAttr(id: string, key: string): void {
    const next = removeNodeAttrOp(this.doc, id, key);
    if (next === this.doc) return;
    this.apply(next, `Remove ${key}`);
  }

  renameNodeAttr(id: string, oldKey: string, newKey: string): void {
    const safeKey = sanitizeAttrKey(newKey);
    const node = this.doc.nodes.find((n) => n.id === id);
    if (!node || !safeKey || safeKey === oldKey || !(oldKey in node.attrs)) return;
    const attrs: AttrMap = { ...node.attrs };
    attrs[safeKey] = attrs[oldKey];
    delete attrs[oldKey];
    this.apply(updateNodeOp(this.doc, id, { attrs }), 'Rename attribute');
  }

  /** Add a custom attribute not present in the op schema (defaults to string). */
  addNodeAttr(id: string, key: string, value: AttrValue = ''): void {
    const safeKey = sanitizeAttrKey(key);
    const node = this.doc.nodes.find((n) => n.id === id);
    if (!node || !safeKey || safeKey in node.attrs) return;
    this.setNodeAttr(id, safeKey, value);
  }

  /** Replace a node's explicit port override (undefined restores op defaults). */
  setNodePorts(id: string, ports: NodePorts | undefined): void {
    const node = this.doc.nodes.find((n) => n.id === id);
    if (!node) return;
    const nextPorts = ports ? normalizePorts(ports) : undefined;
    const next = updateNodeOp(this.doc, id, { ports: nextPorts });
    if (next === this.doc) return;
    const pruned = pruneInvalidEdges(next);
    this.apply(pruned, 'Edit ports');
  }

  addNodePort(id: string, dir: 'in' | 'out', spec: PortSpec): void {
    const node = this.doc.nodes.find((n) => n.id === id);
    if (!node || !spec.name.trim()) return;
    const ports = cloneNodePorts(getNodePorts(node));
    const list = dir === 'in' ? ports.inputs : ports.outputs;
    if (list.some((p) => p.name === spec.name)) return;
    list.push({ name: spec.name, type: spec.type || 'any', ...(spec.optional ? { optional: true } : {}) });
    this.setNodePorts(id, ports);
  }

  removeNodePort(id: string, dir: 'in' | 'out', portName: string): void {
    const node = this.doc.nodes.find((n) => n.id === id);
    if (!node) return;
    const ports = cloneNodePorts(getNodePorts(node));
    const list = dir === 'in' ? ports.inputs : ports.outputs;
    const idx = list.findIndex((p) => p.name === portName);
    if (idx < 0) return;
    list.splice(idx, 1);
    this.setNodePorts(id, ports);
  }

  renameNodePort(id: string, dir: 'in' | 'out', oldName: string, newName: string): void {
    const clean = newName.trim();
    const node = this.doc.nodes.find((n) => n.id === id);
    if (!node || !clean || clean === oldName) return;
    const ports = cloneNodePorts(getNodePorts(node));
    const list = dir === 'in' ? ports.inputs : ports.outputs;
    if (list.some((p) => p.name === clean)) return;
    const port = list.find((p) => p.name === oldName);
    if (!port) return;
    port.name = clean;
    let doc = updateNodeOp(this.doc, id, { ports });
    // Rewire edges that referenced the old port name.
    doc = {
      ...doc,
      edges: doc.edges.map((e) => {
        if (dir === 'in' && e.to.node === id && e.to.port === oldName) {
          return { ...e, to: { node: id, port: clean } };
        }
        if (dir === 'out' && e.from.node === id && e.from.port === oldName) {
          return { ...e, from: { node: id, port: clean } };
        }
        return e;
      }),
    };
    if (doc === this.doc) return;
    this.apply(pruneInvalidEdges(doc), 'Rename port');
  }

  setNodePortType(id: string, dir: 'in' | 'out', portName: string, type: string): void {
    const node = this.doc.nodes.find((n) => n.id === id);
    if (!node) return;
    const ports = cloneNodePorts(getNodePorts(node));
    const list = dir === 'in' ? ports.inputs : ports.outputs;
    const port = list.find((p) => p.name === portName);
    if (!port || port.type === type) return;
    port.type = type || 'any';
    this.setNodePorts(id, ports);
  }

  setNodePortOptional(id: string, dir: 'in' | 'out', portName: string, optional: boolean): void {
    const node = this.doc.nodes.find((n) => n.id === id);
    if (!node) return;
    const ports = cloneNodePorts(getNodePorts(node));
    const list = dir === 'in' ? ports.inputs : ports.outputs;
    const port = list.find((p) => p.name === portName);
    if (!port || Boolean(port.optional) === optional) return;
    if (optional) port.optional = true;
    else delete port.optional;
    this.setNodePorts(id, ports);
  }

  duplicateNodes(ids: readonly string[]): string[] {
    const res = duplicateNodesOp(this.doc, ids);
    if (res.nodeIds.length === 0) return [];
    this.apply(res.doc, ids.length > 1 ? `Duplicate ${ids.length} nodes` : 'Duplicate node', createSelection(res.nodeIds));
    return res.nodeIds;
  }

  duplicateSelected(): string[] {
    const ids = this.selection.nodeIds.length > 0 ? this.selection.nodeIds : this.selection.edgeIds
      .map((eid) => this.doc.edges.find((e) => e.id === eid)?.from.node)
      .filter((id): id is string => Boolean(id));
    return this.duplicateNodes([...new Set(ids)]);
  }

  /* ---------------------------------------------------------------------- */
  /* Edge mutations                                                         */
  /* ---------------------------------------------------------------------- */

  /**
   * Connect two ports with validation. Invalid connections leave the graph
   * untouched and return the error reason. Valid ones are committed and the
   * new edge becomes selected.
   */
  connect(from: PortRef, to: PortRef, options: ConnectOptions = {}): ConnectResult {
    const check = canConnect(this.doc, from, to);
    if (!check.ok) return { doc: this.doc, edge: null, error: check.error };
    const res = connectOp(this.doc, from, to, options);
    if (!res.edge) return res;
    this.apply(res.doc, 'Connect edge', this.selection.edgeIds.length > 0 ? createSelection([], [res.edge.id]) : this.selection);
    return res;
  }

  disconnect(edgeId: string): boolean {
    const res = removeEdgesOp(this.doc, [edgeId]);
    if (!res.removed) return false;
    this.apply(res.doc, 'Disconnect edge');
    return true;
  }

  /* ---------------------------------------------------------------------- */
  /* Selection                                                              */
  /* ---------------------------------------------------------------------- */

  select(selection: Selection, label = 'Select'): void {
    const next = this.sanitizeSelection(
      { nodeIds: unique(selection.nodeIds), edgeIds: unique(selection.edgeIds) },
      this.doc,
    );
    if (selectionsEqual(next, this.selection)) return;
    this.selection = next;
    this.emit(label);
  }

  selectNode(id: string, additive = false): void {
    if (additive) {
      this.toggleNode(id);
      return;
    }
    this.select(createSelection([id]));
  }

  selectEdge(id: string, additive = false): void {
    const exists = this.doc.edges.some((e) => e.id === id);
    if (!exists) return;
    if (additive) {
      const has = this.selection.edgeIds.includes(id);
      this.select({
        nodeIds: this.selection.nodeIds,
        edgeIds: has ? this.selection.edgeIds.filter((x) => x !== id) : [...this.selection.edgeIds, id],
      });
      return;
    }
    this.select(createSelection([], [id]));
  }

  toggleNode(id: string): void {
    if (!this.doc.nodes.some((n) => n.id === id)) return;
    const has = this.selection.nodeIds.includes(id);
    this.select({
      nodeIds: has ? this.selection.nodeIds.filter((x) => x !== id) : [...this.selection.nodeIds, id],
      edgeIds: this.selection.edgeIds,
    });
  }

  selectNodes(ids: readonly string[]): void {
    this.select(createSelection([...ids]));
  }

  selectAll(): void {
    this.select(createSelection(this.doc.nodes.map((n) => n.id), this.doc.edges.map((e) => e.id)));
  }

  clearSelection(): void {
    this.select(emptySelection());
  }

  /* ---------------------------------------------------------------------- */
  /* Clipboard                                                              */
  /* ---------------------------------------------------------------------- */

  copySelection(): ClipboardPayload | null {
    const payload = extractClipboard(this.doc, this.selection.nodeIds);
    if (payload) {
      this.clipboard = payload;
      this.emit('Copy');
    }
    return payload;
  }

  getClipboard(): ClipboardPayload | null {
    return this.clipboard;
  }

  setClipboard(payload: ClipboardPayload | null): void {
    this.clipboard = payload ? { ...payload, nodes: payload.nodes.map((n) => ({ ...n })), edges: payload.edges.map((e) => ({ ...e })) } : null;
    this.emit(payload ? 'Copy' : 'Clear clipboard');
  }

  paste(offset?: Point): string[] {
    if (!this.clipboard) return [];
    const res = pasteClipboardOp(this.doc, this.clipboard, offset);
    if (res.nodeIds.length === 0) return [];
    this.apply(res.doc, `Paste ${res.nodeIds.length} node${res.nodeIds.length === 1 ? '' : 's'}`, createSelection(res.nodeIds));
    return res.nodeIds;
  }

  /* ---------------------------------------------------------------------- */
  /* Layout                                                                 */
  /* ---------------------------------------------------------------------- */

  runLayout(options: LayoutOptions = {}): LayoutResult | null {
    if (this.doc.nodes.length === 0) return null;
    const result = layoutGraph(this.doc, options);
    let moved = false;
    const positions = new Map<string, Point>();
    for (const node of this.doc.nodes) {
      const pos = result.positions.get(node.id);
      if (!pos) continue;
      if (pos.x !== node.x || pos.y !== node.y) moved = true;
      positions.set(node.id, pos);
    }
    if (!moved) return result;
    const next = moveNodesOp(this.doc, positions);
    this.apply(next, 'Auto layout');
    return result;
  }

  /* ---------------------------------------------------------------------- */
  /* Undo / redo                                                            */
  /* ---------------------------------------------------------------------- */

  undo(): boolean {
    if (this.transaction) this.cancelTransaction();
    if (this.past.length === 0) return false;
    const prev = this.past.pop() as GraphSnapshot;
    this.future.push({ document: this.doc, selection: this.selection, label: prev.label });
    this.doc = prev.document;
    this.selection = this.sanitizeSelection(prev.selection, this.doc);
    this.emit(`Undo ${prev.label ?? ''}`.trim());
    return true;
  }

  redo(): boolean {
    if (this.transaction) this.commitTransaction();
    if (this.future.length === 0) return false;
    const next = this.future.pop() as GraphSnapshot;
    this.past.push({ document: this.doc, selection: this.selection, label: next.label });
    this.doc = next.document;
    this.selection = this.sanitizeSelection(next.selection, this.doc);
    this.emit(`Redo ${next.label ?? ''}`.trim());
    return true;
  }

  /* ---------------------------------------------------------------------- */
  /* Document lifecycle / spec I/O                                          */
  /* ---------------------------------------------------------------------- */

  loadDocument(doc: GraphDocument, options: LoadDocumentOptions = {}): void {
    const next = cloneDocument(doc);
    if (options.resetHistory) {
      this.past = [];
      this.future = [];
      this.transaction = null;
      const sel = this.sanitizeSelection(options.selection ?? emptySelection(), next);
      this.doc = next;
      this.selection = sel;
      this.emit(options.label ?? 'Load document');
      return;
    }
    const before = this.snapshot(options.label ?? 'Load document');
    this.past.push(before);
    if (this.past.length > HISTORY_LIMIT) this.past.shift();
    this.future = [];
    this.doc = next;
    this.selection = this.sanitizeSelection(options.selection ?? emptySelection(), next);
    this.emit(options.label ?? 'Load document');
  }

  newDocument(name = 'untitled'): void {
    this.loadDocument(createEmptyDocument(name), { label: 'New document', selection: emptySelection() });
  }

  loadDemo(): void {
    this.loadDocument(createDemoDocument(), { label: 'Load demo model', resetHistory: true });
  }

  setModelName(name: string): void {
    const clean = name.trim() || 'untitled';
    if (this.doc.name === clean) return;
    this.apply({ ...this.doc, name: clean }, 'Rename model');
  }

  setMeta(key: string, value: string): void {
    const clean = sanitizeAttrKey(key);
    if (!clean) return;
    const meta = { ...(this.doc.meta ?? {}), [clean]: value };
    this.apply({ ...this.doc, meta }, 'Set metadata');
  }

  removeMeta(key: string): void {
    if (!this.doc.meta || !(key in this.doc.meta)) return;
    const meta = { ...this.doc.meta };
    delete meta[key];
    const next: GraphDocument = { ...this.doc, meta };
    if (Object.keys(meta).length === 0) delete next.meta;
    this.apply(next, 'Remove metadata');
  }

  /** Canonical spec text (deterministic). */
  toSpec(): string {
    return printSpec(this.doc);
  }

  /**
   * Parse spec text and replace the document. Syntax errors leave the store
   * untouched. On success edge ids that still match an existing endpoint pair
   * are preserved so selection survives a round-trip.
   */
  loadSpec(text: string, options: { label?: string; history?: boolean } = {}): LoadSpecResult {
    const parsed = parseSpec(text);
    if (!parsed.ok || !parsed.document) {
      return { ok: false, errors: parsed.errors, issues: [] };
    }
    const next = remapEdgeIds(parsed.document, this.doc);
    if (options.history !== false) {
      const before = this.snapshot(options.label ?? 'Apply spec');
      this.past.push(before);
      if (this.past.length > HISTORY_LIMIT) this.past.shift();
      this.future = [];
    }
    this.transaction = null;
    this.doc = next;
    this.selection = this.sanitizeSelection(this.selection, next);
    this.emit(options.label ?? 'Apply spec');
    return { ok: true, errors: [], issues: this.state.issues };
  }

  validate(): GraphValidationResult {
    this.emit('Validate');
    return this.state.validation;
  }

  /** Subscribe helper that fires immediately with the current state. */
  subscribeImmediate(listener: GraphStoreListener): () => void {
    listener(this.state);
    return this.subscribe(listener);
  }

  /** Current workspace snapshot, suitable for persistence by the shell. */
  getSnapshot(): GraphSnapshot {
    return { document: this.doc, selection: this.selection, label: this.lastAction };
  }
}

/* -------------------------------------------------------------------------- */
/* Helpers                                                                    */
/* -------------------------------------------------------------------------- */

function unique<T>(values: readonly T[]): T[] {
  return [...new Set(values)];
}

function cloneNodePorts(ports: NodePorts): NodePorts {
  return {
    inputs: ports.inputs.map((p) => ({ ...p })),
    outputs: ports.outputs.map((p) => ({ ...p })),
  };
}

function normalizePorts(ports: NodePorts): NodePorts {
  const clean = (list: PortSpec[]): PortSpec[] => {
    const seen = new Set<string>();
    const out: PortSpec[] = [];
    for (const p of list) {
      const name = p.name.trim();
      if (!name || seen.has(name)) continue;
      seen.add(name);
      const spec: PortSpec = { name, type: p.type || 'any' };
      if (p.optional) spec.optional = true;
      out.push(spec);
    }
    return out;
  };
  return { inputs: clean(ports.inputs), outputs: clean(ports.outputs) };
}

/** Remove edges whose endpoint ports no longer exist after a port edit. */
function pruneInvalidEdges(doc: GraphDocument): GraphDocument {
  if (doc.edges.length === 0) return doc;
  const nodes = new Map(doc.nodes.map((n) => [n.id, n]));
  const edges = doc.edges.filter((e) => {
    const fromNode = nodes.get(e.from.node);
    const toNode = nodes.get(e.to.node);
    if (!fromNode || !toNode) return false;
    return (
      getNodePorts(fromNode).outputs.some((p) => p.name === e.from.port) &&
      getNodePorts(toNode).inputs.some((p) => p.name === e.to.port)
    );
  });
  if (edges.length === doc.edges.length) return doc;
  return { ...doc, edges };
}

/** Preserve old edge ids for unchanged endpoint pairs after parsing spec text. */
function remapEdgeIds(next: GraphDocument, oldDoc: GraphDocument): GraphDocument {
  if (next.edges.length === 0) return next;
  const key = (e: { from: { node: string; port: string }; to: { node: string; port: string } }): string =>
    `${e.from.node}\u0000${e.from.port}\u0000${e.to.node}\u0000${e.to.port}`;
  const oldByKey = new Map(oldDoc.edges.map((e) => [key(e), e.id]));
  const used = new Set<string>();
  const preserved: (string | null)[] = next.edges.map((e) => {
    const oldId = oldByKey.get(key(e));
    if (oldId && !used.has(oldId)) {
      used.add(oldId);
      return oldId;
    }
    return null;
  });
  let counter = 0;
  const edges: ModelEdge[] = next.edges.map((e, i) => {
    let id = preserved[i];
    if (!id) {
      do {
        counter++;
        id = `edge_${counter}`;
      } while (used.has(id));
      used.add(id);
    }
    return { ...e, id };
  });
  return { ...next, edges };
}

/** Re-export for consumers that only import the store. */
export { parseSpec, printSpec } from './spec_format.js';
export type { SpecError } from './spec_format.js';
export { GRAPH_SPEC_VERSION, createEmptyDocument, createDemoDocument };
export type { GraphDocument, GraphSnapshot, GraphStoreState as GraphStoreStateType };
export type { ModelNode, ModelEdge };

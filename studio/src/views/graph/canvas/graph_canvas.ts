/**
 * QWAN Studio — Graph / Model view: infinite pan/zoom canvas (Canvas 2D).
 *
 * Features: DPR-aware rendering via ResizeObserver, grid, op-colored nodes
 * with typed ports, bezier edges with arrowheads, selection / multi-select,
 * node dragging, wire dragging between ports, hover hints, marquee selection,
 * clickable minimap, drop target for palette items and zoom-to-fit.
 *
 * Keyboard shortcuts are owned by the view root (index.ts); this class only
 * exposes imperative helpers (zoomToFit, zoomToSelection, resetView, focus).
 */

import {
  type GraphDocument,
  type ModelEdge,
  type ModelNode,
  type NodePorts,
  type OpCategory,
  type Point,
  type PortRef,
  type Rect,
  type TensorType,
  CATEGORY_COLOR_VARS,
  CATEGORY_FALLBACK_COLORS,
  GRID_SIZE,
  NODE_HEADER_H,
  NODE_WIDTH,
  PORT_HIT_RADIUS,
  PORT_RADIUS,
  boundsOfNodes,
  canConnect,
  getNodePortsSafe,
  getOpCategory,
  getOpLabel,
  getNodeRect,
  getPortPosition,
  isKnownOp,
  rectsIntersect,
  snapToGrid,
} from '../model/graph_types.js';
import type { GraphStore, GraphStoreState } from '../state/graph_store.js';

export const MIN_ZOOM = 0.15;
export const MAX_ZOOM = 4;
const SNAP = 10;
const MINIMAP_PAD = 8;

export interface GraphCanvasOptions {
  onStatus?: (message: string, kind?: 'info' | 'error' | 'success') => void;
  onZoomChange?: (zoom: number) => void;
  onCursorMove?: (world: Point | null) => void;
  onSelectionInfo?: (text: string) => void;
}

export interface CanvasTheme {
  canvas: string;
  grid: string;
  edge: string;
  edgeActive: string;
  selection: string;
  surface: string;
  surfaceRaised: string;
  border: string;
  borderStrong: string;
  text: string;
  textMuted: string;
  accent: string;
  danger: string;
  warning: string;
  shadow: string;
  fontSans: string;
  fontMono: string;
  categories: Record<OpCategory, string>;
}

export interface PortHit {
  nodeId: string;
  side: 'in' | 'out';
  port: string;
  index: number;
  point: Point;
}

interface EdgeCurve {
  p0: Point;
  c1: Point;
  c2: Point;
  p1: Point;
}

interface ViewTransform {
  x: number;
  y: number;
  k: number;
}

type DragState =
  | { kind: 'pan'; pointerId: number; startX: number; startY: number; startViewX: number; startViewY: number; moved: boolean }
  | {
      kind: 'nodes';
      pointerId: number;
      startWorld: Point;
      origins: Map<string, Point>;
      clickNodeId: string;
      additive: boolean;
      collapseOnClick: boolean;
      moved: boolean;
      transactionOpen: boolean;
    }
  | {
      kind: 'wire';
      pointerId: number;
      from: PortHit;
      cursor: Point;
      target: PortHit | null;
      valid: boolean;
    }
  | { kind: 'marquee'; pointerId: number; start: Point; current: Point; additive: boolean; baseNodeIds: string[] }
  | { kind: 'minimap'; pointerId: number };

const defaultTheme: CanvasTheme = {
  canvas: '#090f17',
  grid: 'rgba(148, 180, 214, 0.075)',
  edge: 'rgba(148, 180, 214, 0.44)',
  edgeActive: '#57e3c2',
  selection: 'rgba(87, 227, 194, 0.3)',
  surface: '#0f1620',
  surfaceRaised: '#131c28',
  border: 'rgba(148, 180, 214, 0.2)',
  borderStrong: 'rgba(148, 180, 214, 0.36)',
  text: '#e8eef6',
  textMuted: '#9aa9bd',
  accent: '#57e3c2',
  danger: '#ff6f7f',
  warning: '#f6be5c',
  shadow: 'rgba(2, 6, 12, 0.45)',
  fontSans: 'ui-sans-serif, system-ui, -apple-system, "Segoe UI", sans-serif',
  fontMono: 'ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
  categories: { ...CATEGORY_FALLBACK_COLORS },
};

const PORT_TYPE_COLORS: Record<string, string> = {
  tensor: '#9aa9bd',
  tokens: '#5eb8ff',
  logits: '#ff9e64',
  probs: '#ff8fab',
  scalar: '#f6be5c',
  shape: '#4dd4c6',
  any: '#94a3b8',
};

function cssVar(style: CSSStyleDeclaration, name: string, fallback: string): string {
  const value = style.getPropertyValue(name).trim();
  return value || fallback;
}

/** Read the design tokens currently applied to an element. */
export function readCanvasTheme(el: HTMLElement): CanvasTheme {
  if (typeof getComputedStyle !== 'function') return defaultTheme;
  const style = getComputedStyle(el);
  const categories = { ...CATEGORY_FALLBACK_COLORS };
  for (const key of Object.keys(categories) as OpCategory[]) {
    categories[key] = cssVar(style, CATEGORY_COLOR_VARS[key], CATEGORY_FALLBACK_COLORS[key]);
  }
  return {
    canvas: cssVar(style, '--qw-graph-canvas', defaultTheme.canvas),
    grid: cssVar(style, '--qw-graph-grid', defaultTheme.grid),
    edge: cssVar(style, '--qw-graph-edge', defaultTheme.edge),
    edgeActive: cssVar(style, '--qw-graph-edge-active', defaultTheme.edgeActive),
    selection: cssVar(style, '--qw-graph-selection', defaultTheme.selection),
    surface: cssVar(style, '--qw-bg-surface', defaultTheme.surface),
    surfaceRaised: cssVar(style, '--qw-bg-surface-raised', defaultTheme.surfaceRaised),
    border: cssVar(style, '--qw-border', defaultTheme.border),
    borderStrong: cssVar(style, '--qw-border-strong', defaultTheme.borderStrong),
    text: cssVar(style, '--qw-text', defaultTheme.text),
    textMuted: cssVar(style, '--qw-text-muted', defaultTheme.textMuted),
    accent: cssVar(style, '--qw-accent', defaultTheme.accent),
    danger: cssVar(style, '--qw-danger', defaultTheme.danger),
    warning: cssVar(style, '--qw-warning', defaultTheme.warning),
    shadow: 'rgba(2, 6, 12, 0.45)',
    fontSans: cssVar(style, '--qw-font-sans', defaultTheme.fontSans),
    fontMono: cssVar(style, '--qw-font-mono', defaultTheme.fontMono),
    categories,
  };
}

/* -------------------------------------------------------------------------- */
/* Geometry helpers                                                           */
/* -------------------------------------------------------------------------- */

export function edgeCurve(p0: Point, p1: Point): EdgeCurve {
  const dx = p1.x - p0.x;
  const bend = Math.max(48, Math.min(220, Math.abs(dx) * 0.5 + 24));
  const direction = dx >= 0 ? 1 : -1;
  return {
    p0,
    c1: { x: p0.x + bend * direction, y: p0.y },
    c2: { x: p1.x - bend * direction, y: p1.y },
    p1,
  };
}

function curvePoint(c: EdgeCurve, t: number): Point {
  const mt = 1 - t;
  const a = mt * mt * mt;
  const b = 3 * mt * mt * t;
  const d = 3 * mt * t * t;
  const e = t * t * t;
  return {
    x: a * c.p0.x + b * c.c1.x + d * c.c2.x + e * c.p1.x,
    y: a * c.p0.y + b * c.c1.y + d * c.c2.y + e * c.p1.y,
  };
}

function pointToSegmentDistance(p: Point, a: Point, b: Point): number {
  const vx = b.x - a.x;
  const vy = b.y - a.y;
  const len2 = vx * vx + vy * vy;
  if (len2 === 0) return Math.hypot(p.x - a.x, p.y - a.y);
  let t = ((p.x - a.x) * vx + (p.y - a.y) * vy) / len2;
  t = Math.max(0, Math.min(1, t));
  return Math.hypot(p.x - (a.x + vx * t), p.y - (a.y + vy * t));
}

function roundedRectPath(
  ctx: CanvasRenderingContext2D,
  x: number,
  y: number,
  w: number,
  h: number,
  radii: [number, number, number, number],
): void {
  const [tl, tr, br, bl] = radii.map((r) => Math.max(0, Math.min(r, w / 2, h / 2))) as [number, number, number, number];
  ctx.beginPath();
  ctx.moveTo(x + tl, y);
  ctx.lineTo(x + w - tr, y);
  if (tr > 0) ctx.quadraticCurveTo(x + w, y, x + w, y + tr);
  ctx.lineTo(x + w, y + h - br);
  if (br > 0) ctx.quadraticCurveTo(x + w, y + h, x + w - br, y + h);
  ctx.lineTo(x + bl, y + h);
  if (bl > 0) ctx.quadraticCurveTo(x, y + h, x, y + h - bl);
  ctx.lineTo(x, y + tl);
  if (tl > 0) ctx.quadraticCurveTo(x, y, x + tl, y);
  ctx.closePath();
}

function truncateText(ctx: CanvasRenderingContext2D, text: string, maxWidth: number): string {
  if (maxWidth <= 0) return '';
  if (ctx.measureText(text).width <= maxWidth) return text;
  let lo = 0;
  let hi = text.length;
  while (lo < hi) {
    const mid = (lo + hi + 1) >> 1;
    if (ctx.measureText(`${text.slice(0, mid)}…`).width <= maxWidth) lo = mid;
    else hi = mid - 1;
  }
  return lo > 0 ? `${text.slice(0, lo)}…` : '…';
}

function portColor(type: TensorType): string {
  return PORT_TYPE_COLORS[type] ?? '#94a3b8';
}

function unionRect(a: Rect, b: Rect): Rect {
  const x = Math.min(a.x, b.x);
  const y = Math.min(a.y, b.y);
  const r = Math.max(a.x + a.width, b.x + b.width);
  const d = Math.max(a.y + a.height, b.y + b.height);
  return { x, y, width: r - x, height: d - y };
}

/* -------------------------------------------------------------------------- */
/* Canvas controller                                                          */
/* -------------------------------------------------------------------------- */

export class GraphCanvas {
  readonly root: HTMLDivElement;
  readonly canvas: HTMLCanvasElement;
  private ctx: CanvasRenderingContext2D;
  private store: GraphStore;
  private options: GraphCanvasOptions;
  private unsubscribe: () => void;
  private resizeObserver: ResizeObserver | null = null;
  private rafId: number | null = null;
  private themeObserver: MutationObserver | null = null;
  private destroyed = false;

  private view: ViewTransform = { x: 80, y: 60, k: 1 };
  private cssWidth = 0;
  private cssHeight = 0;
  private dpr = 1;

  private hoverNode: string | null = null;
  private hoverEdge: string | null = null;
  private hoverPort: PortHit | null = null;
  private drag: DragState | null = null;
  private spaceDown = false;

  private tooltip: HTMLDivElement;
  private minimapRect: Rect | null = null;
  private minimapTransform: { scale: number; originX: number; originY: number; worldX: number; worldY: number } | null = null;

  private state: GraphStoreState;
  private theme: CanvasTheme;
  private errorNodes = new Set<string>();
  private errorEdges = new Set<string>();
  private warningNodes = new Set<string>();

  constructor(container: HTMLElement, store: GraphStore, options: GraphCanvasOptions = {}) {
    this.store = store;
    this.options = options;
    this.state = store.getState();

    this.root = document.createElement('div');
    this.root.className = 'qw-graph-canvas-root';
    this.root.style.cssText = [
      'position:relative',
      'width:100%',
      'height:100%',
      'min-height:160px',
      'overflow:hidden',
      'background:var(--qw-graph-canvas,#090f17)',
      'outline:none',
      'user-select:none',
      '-webkit-user-select:none',
    ].join(';');

    this.canvas = document.createElement('canvas');
    this.canvas.className = 'qw-graph-canvas';
    this.canvas.tabIndex = 0;
    this.canvas.setAttribute('role', 'application');
    this.canvas.setAttribute('aria-label', 'Model graph canvas');
    this.canvas.style.cssText = 'display:block;width:100%;height:100%;touch-action:none;outline:none;cursor:default';
    this.root.appendChild(this.canvas);

    this.tooltip = document.createElement('div');
    this.tooltip.className = 'qw-graph-tooltip';
    this.tooltip.style.cssText = [
      'position:absolute',
      'pointer-events:none',
      'display:none',
      'padding:4px 8px',
      'border-radius:6px',
      'font:500 11px/1.4 var(--qw-font-mono,ui-monospace,monospace)',
      'background:var(--qw-bg-elevated,#182331)',
      'color:var(--qw-text,#e8eef6)',
      'border:1px solid var(--qw-border,#2a3a4d)',
      'box-shadow:0 6px 18px rgba(0,0,0,0.35)',
      'white-space:nowrap',
      'z-index:5',
    ].join(';');
    this.root.appendChild(this.tooltip);

    const ctx = this.canvas.getContext('2d');
    if (!ctx) throw new Error('GraphCanvas: 2D canvas context is unavailable.');
    this.ctx = ctx;

    container.appendChild(this.root);
    this.theme = readCanvasTheme(this.root);

    this.unsubscribe = store.subscribe((state) => this.onStoreChange(state));
    this.attachListeners();
    this.observeSize();
    this.observeTheme();
    this.applyState(this.state);
    this.requestRender();
  }

  /* ---------------------------------------------------------------------- */
  /* Lifecycle                                                              */
  /* ---------------------------------------------------------------------- */

  destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    if (this.drag?.kind === 'nodes' && this.drag.transactionOpen) {
      this.store.cancelTransaction();
    }
    this.drag = null;
    this.unsubscribe();
    if (this.resizeObserver) this.resizeObserver.disconnect();
    if (this.themeObserver) this.themeObserver.disconnect();
    if (this.rafId !== null) cancelAnimationFrame(this.rafId);
    this.detachListeners();
    if (this.root.parentElement) this.root.parentElement.removeChild(this.root);
  }

  focus(): void {
    this.canvas.focus({ preventScroll: true });
  }

  private attachListeners(): void {
    const c = this.canvas;
    c.addEventListener('pointerdown', this.onPointerDown);
    c.addEventListener('pointermove', this.onPointerMove);
    c.addEventListener('pointerup', this.onPointerUp);
    c.addEventListener('pointercancel', this.onPointerCancel);
    c.addEventListener('pointerleave', this.onPointerLeave);
    c.addEventListener('wheel', this.onWheel, { passive: false });
    c.addEventListener('contextmenu', this.onContextMenu);
    c.addEventListener('dblclick', this.onDoubleClick);
    c.addEventListener('keydown', this.onKeyDown);
    c.addEventListener('keyup', this.onKeyUp);
    c.addEventListener('blur', this.onBlur);
    this.root.addEventListener('dragover', this.onDragOver);
    this.root.addEventListener('dragleave', this.onDragLeave);
    this.root.addEventListener('drop', this.onDrop);
  }

  private detachListeners(): void {
    const c = this.canvas;
    c.removeEventListener('pointerdown', this.onPointerDown);
    c.removeEventListener('pointermove', this.onPointerMove);
    c.removeEventListener('pointerup', this.onPointerUp);
    c.removeEventListener('pointercancel', this.onPointerCancel);
    c.removeEventListener('pointerleave', this.onPointerLeave);
    c.removeEventListener('wheel', this.onWheel);
    c.removeEventListener('contextmenu', this.onContextMenu);
    c.removeEventListener('dblclick', this.onDoubleClick);
    c.removeEventListener('keydown', this.onKeyDown);
    c.removeEventListener('keyup', this.onKeyUp);
    c.removeEventListener('blur', this.onBlur);
    this.root.removeEventListener('dragover', this.onDragOver);
    this.root.removeEventListener('dragleave', this.onDragLeave);
    this.root.removeEventListener('drop', this.onDrop);
  }

  private observeSize(): void {
    const update = (): void => {
      const rect = this.root.getBoundingClientRect();
      const w = Math.max(1, Math.floor(rect.width));
      const h = Math.max(1, Math.floor(rect.height));
      const dpr = Math.max(1, Math.min(3, window.devicePixelRatio || 1));
      const changed = w !== this.cssWidth || h !== this.cssHeight || dpr !== this.dpr;
      this.cssWidth = w;
      this.cssHeight = h;
      this.dpr = dpr;
      const pw = Math.round(w * dpr);
      const ph = Math.round(h * dpr);
      if (this.canvas.width !== pw || this.canvas.height !== ph) {
        this.canvas.width = pw;
        this.canvas.height = ph;
      }
      if (changed) this.requestRender();
    };
    update();
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(update);
      this.resizeObserver.observe(this.root);
    } else {
      window.addEventListener('resize', update);
    }
  }

  private observeTheme(): void {
    if (typeof MutationObserver === 'undefined') return;
    this.themeObserver = new MutationObserver(() => {
      this.theme = readCanvasTheme(this.root);
      this.requestRender();
    });
    this.themeObserver.observe(document.documentElement, {
      attributes: true,
      attributeFilter: ['data-theme', 'class', 'style'],
    });
  }

  private onStoreChange(state: GraphStoreState): void {
    this.applyState(state);
    this.requestRender();
  }

  private applyState(state: GraphStoreState): void {
    this.state = state;
    this.errorNodes.clear();
    this.errorEdges.clear();
    this.warningNodes.clear();
    for (const issue of state.issues) {
      if (issue.severity === 'error') {
        if (issue.nodeId) this.errorNodes.add(issue.nodeId);
        if (issue.edgeId) this.errorEdges.add(issue.edgeId);
      } else if (issue.nodeId) {
        this.warningNodes.add(issue.nodeId);
      }
    }
  }

  /* ---------------------------------------------------------------------- */
  /* View helpers                                                           */
  /* ---------------------------------------------------------------------- */

  private clientToLocal(clientX: number, clientY: number): Point {
    const rect = this.canvas.getBoundingClientRect();
    return { x: clientX - rect.left, y: clientY - rect.top };
  }

  screenToWorld(localX: number, localY: number): Point {
    return {
      x: (localX - this.view.x) / this.view.k,
      y: (localY - this.view.y) / this.view.k,
    };
  }

  worldToScreen(worldX: number, worldY: number): Point {
    return {
      x: worldX * this.view.k + this.view.x,
      y: worldY * this.view.k + this.view.y,
    };
  }

  getZoom(): number {
    return this.view.k;
  }

  getView(): ViewTransform {
    return { ...this.view };
  }

  private setView(next: ViewTransform): void {
    this.view = {
      x: next.x,
      y: next.y,
      k: Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, next.k)),
    };
    this.options.onZoomChange?.(this.view.k);
    this.requestRender();
  }

  /** Center the viewport on a world point without changing zoom. */
  centerOn(worldX: number, worldY: number): void {
    this.setView({
      x: this.cssWidth / 2 - worldX * this.view.k,
      y: this.cssHeight / 2 - worldY * this.view.k,
      k: this.view.k,
    });
  }

  setZoom(k: number, anchorLocal?: Point): void {
    const anchor = anchorLocal ?? { x: this.cssWidth / 2, y: this.cssHeight / 2 };
    const world = this.screenToWorld(anchor.x, anchor.y);
    const nextK = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, k));
    this.setView({
      k: nextK,
      x: anchor.x - world.x * nextK,
      y: anchor.y - world.y * nextK,
    });
  }

  resetView(): void {
    this.setView({ x: 60, y: 60, k: 1 });
  }

  zoomToFit(padding = 72): void {
    const doc = this.state.document;
    const bounds = boundsOfNodes(doc.nodes);
    if (!bounds) {
      this.resetView();
      return;
    }
    const w = Math.max(1, this.cssWidth);
    const h = Math.max(1, this.cssHeight);
    const availW = Math.max(40, w - padding * 2);
    const availH = Math.max(40, h - padding * 2);
    let k = Math.min(availW / Math.max(1, bounds.width), availH / Math.max(1, bounds.height));
    k = Math.max(MIN_ZOOM, Math.min(1.35, k));
    this.setView({
      k,
      x: (w - bounds.width * k) / 2 - bounds.x * k,
      y: (h - bounds.height * k) / 2 - bounds.y * k,
    });
  }

  zoomToSelection(padding = 120): void {
    const sel = this.state.selection;
    const nodes = this.state.document.nodes.filter((n) => sel.nodeIds.includes(n.id));
    if (nodes.length === 0) {
      this.zoomToFit(padding);
      return;
    }
    const bounds = boundsOfNodes(nodes);
    if (!bounds) return;
    const w = Math.max(1, this.cssWidth);
    const h = Math.max(1, this.cssHeight);
    let k = Math.min((w - padding * 2) / Math.max(1, bounds.width), (h - padding * 2) / Math.max(1, bounds.height));
    k = Math.max(MIN_ZOOM, Math.min(2, k));
    this.setView({
      k,
      x: (w - bounds.width * k) / 2 - bounds.x * k,
      y: (h - bounds.height * k) / 2 - bounds.y * k,
    });
  }

  /** World point at the center of the viewport (used for click-to-add). */
  viewportCenterWorld(): Point {
    return this.screenToWorld(this.cssWidth / 2, this.cssHeight / 2);
  }

  /** Place a newly added node at the viewport center (snapped). */
  addNodeAtViewportCenter(opName: string): ModelNode | null {
    if (!isKnownOp(opName)) return null;
    const center = this.viewportCenterWorld();
    const x = snapToGrid(center.x - NODE_WIDTH / 2, SNAP);
    const y = snapToGrid(center.y - 44, SNAP);
    return this.store.addNode(opName, x, y);
  }

  /* ---------------------------------------------------------------------- */
  /* Hit testing                                                            */
  /* ---------------------------------------------------------------------- */

  private nodeById(doc: GraphDocument, id: string): ModelNode | undefined {
    return doc.nodes.find((n) => n.id === id);
  }

  private hitPort(world: Point, doc: GraphDocument): PortHit | null {
    const threshold = Math.max(PORT_RADIUS + 3, PORT_HIT_RADIUS / this.view.k);
    let best: PortHit | null = null;
    let bestDist = threshold;
    for (let i = doc.nodes.length - 1; i >= 0; i--) {
      const node = doc.nodes[i];
      const ports = getNodePortsSafe(node);
      const consider = (list: typeof ports.inputs, side: 'in' | 'out'): void => {
        for (let idx = 0; idx < list.length; idx++) {
          const p = getPortPosition(node, side, idx);
          const d = Math.hypot(p.x - world.x, p.y - world.y);
          if (d <= bestDist) {
            bestDist = d;
            best = { nodeId: node.id, side, port: list[idx].name, index: idx, point: p };
          }
        }
      };
      consider(ports.inputs, 'in');
      consider(ports.outputs, 'out');
    }
    return best;
  }

  private hitNode(world: Point, doc: GraphDocument): ModelNode | null {
    for (let i = doc.nodes.length - 1; i >= 0; i--) {
      const node = doc.nodes[i];
      const r = getNodeRect(node);
      if (world.x >= r.x && world.x <= r.x + r.width && world.y >= r.y && world.y <= r.y + r.height) {
        return node;
      }
    }
    return null;
  }

  private edgeGeometry(doc: GraphDocument, edge: ModelEdge): EdgeCurve | null {
    const fromNode = this.nodeById(doc, edge.from.node);
    const toNode = this.nodeById(doc, edge.to.node);
    if (!fromNode || !toNode) return null;
    const fromPorts = getNodePortsSafe(fromNode).outputs;
    const toPorts = getNodePortsSafe(toNode).inputs;
    const fi = fromPorts.findIndex((p) => p.name === edge.from.port);
    const ti = toPorts.findIndex((p) => p.name === edge.to.port);
    if (fi < 0 || ti < 0) return null;
    const p0 = getPortPosition(fromNode, 'out', fi);
    const p1 = getPortPosition(toNode, 'in', ti);
    return edgeCurve(p0, p1);
  }

  private hitEdge(world: Point, doc: GraphDocument): ModelEdge | null {
    const threshold = Math.max(5, 8 / this.view.k);
    let best: ModelEdge | null = null;
    let bestDist = threshold;
    for (let i = doc.edges.length - 1; i >= 0; i--) {
      const edge = doc.edges[i];
      const curve = this.edgeGeometry(doc, edge);
      if (!curve) continue;
      const samples = 16;
      let prev = curvePoint(curve, 0);
      for (let s = 1; s <= samples; s++) {
        const pt = curvePoint(curve, s / samples);
        const d = pointToSegmentDistance(world, prev, pt);
        if (d < bestDist) {
          bestDist = d;
          best = edge;
        }
        prev = pt;
      }
    }
    return best;
  }

  private hitMinimap(local: Point): boolean {
    const r = this.minimapRect;
    return Boolean(r && local.x >= r.x && local.x <= r.x + r.width && local.y >= r.y && local.y <= r.y + r.height);
  }

  /* ---------------------------------------------------------------------- */
  /* Pointer interaction                                                    */
  /* ---------------------------------------------------------------------- */

  private onContextMenu = (e: MouseEvent): void => {
    e.preventDefault();
  };

  private onDoubleClick = (e: MouseEvent): void => {
    const local = this.clientToLocal(e.clientX, e.clientY);
    const world = this.screenToWorld(local.x, local.y);
    const doc = this.state.document;
    if (this.hitPort(world, doc) || this.hitNode(world, doc) || this.hitEdge(world, doc)) return;
    e.preventDefault();
    this.zoomToFit();
  };

  private onKeyDown = (e: KeyboardEvent): void => {
    if (e.key === 'Escape' && this.drag) {
      e.preventDefault();
      e.stopPropagation();
      this.cancelDrag();
      return;
    }
    if (e.code === 'Space' && !this.spaceDown) {
      this.spaceDown = true;
      this.updateCursor();
      e.preventDefault();
    }
  };

  private onKeyUp = (e: KeyboardEvent): void => {
    if (e.code === 'Space') {
      this.spaceDown = false;
      this.updateCursor();
    }
  };

  private onBlur = (): void => {
    this.spaceDown = false;
    this.updateCursor();
  };

  private updateCursor(): void {
    const c = this.canvas;
    if (this.drag) {
      if (this.drag.kind === 'pan' || this.drag.kind === 'minimap') c.style.cursor = 'grabbing';
      else if (this.drag.kind === 'nodes') c.style.cursor = 'grabbing';
      else if (this.drag.kind === 'wire') c.style.cursor = 'crosshair';
      else c.style.cursor = 'crosshair';
      return;
    }
    if (this.spaceDown) {
      c.style.cursor = 'grab';
      return;
    }
    if (this.hoverPort) {
      c.style.cursor = 'crosshair';
      return;
    }
    if (this.hoverNode) {
      c.style.cursor = 'grab';
      return;
    }
    if (this.hoverEdge) {
      c.style.cursor = 'pointer';
      return;
    }
    c.style.cursor = 'default';
  }

  private onPointerDown = (e: PointerEvent): void => {
    this.canvas.focus({ preventScroll: true });
    if (this.drag) return;
    const local = this.clientToLocal(e.clientX, e.clientY);
    const world = this.screenToWorld(local.x, local.y);
    const doc = this.state.document;

    // Minimap scrubbing.
    if (e.button === 0 && this.hitMinimap(local) && this.minimapTransform) {
      this.projectMinimapToWorld(local);
      this.drag = { kind: 'minimap', pointerId: e.pointerId };
      this.capture(e.pointerId);
      this.updateCursor();
      this.requestRender();
      return;
    }

    // Pan: middle mouse or space + left.
    if (e.button === 1 || (e.button === 0 && this.spaceDown)) {
      e.preventDefault();
      this.drag = {
        kind: 'pan',
        pointerId: e.pointerId,
        startX: local.x,
        startY: local.y,
        startViewX: this.view.x,
        startViewY: this.view.y,
        moved: false,
      };
      this.capture(e.pointerId);
      this.updateCursor();
      return;
    }

    if (e.button !== 0) return;

    // Port → start wire.
    const portHit = this.hitPort(world, doc);
    if (portHit) {
      this.drag = {
        kind: 'wire',
        pointerId: e.pointerId,
        from: portHit,
        cursor: world,
        target: null,
        valid: false,
      };
      this.capture(e.pointerId);
      this.updateCursor();
      this.requestRender();
      return;
    }

    // Node → select and drag.
    const node = this.hitNode(world, doc);
    if (node) {
      const additive = e.shiftKey || e.metaKey || e.ctrlKey;
      const alreadySelected = this.state.selection.nodeIds.includes(node.id);
      let collapseOnClick = false;
      if (additive) {
        this.store.toggleNode(node.id);
      } else if (!alreadySelected) {
        this.store.selectNodes([node.id]);
      } else if (this.state.selection.nodeIds.length > 1) {
        collapseOnClick = true;
      }
      const selectedNow = this.store.getState().selection.nodeIds;
      const origins = new Map<string, Point>();
      for (const n of doc.nodes) {
        if (selectedNow.includes(n.id)) origins.set(n.id, { x: n.x, y: n.y });
      }
      if (!origins.has(node.id)) origins.set(node.id, { x: node.x, y: node.y });
      this.drag = {
        kind: 'nodes',
        pointerId: e.pointerId,
        startWorld: world,
        origins,
        clickNodeId: node.id,
        additive,
        collapseOnClick,
        moved: false,
        transactionOpen: false,
      };
      this.capture(e.pointerId);
      this.updateCursor();
      return;
    }

    // Edge → select.
    const edge = this.hitEdge(world, doc);
    if (edge) {
      this.store.selectEdge(edge.id, e.shiftKey);
      this.updateCursor();
      return;
    }

    // Background → marquee.
    const additive = e.shiftKey;
    if (!additive) this.store.clearSelection();
    this.drag = {
      kind: 'marquee',
      pointerId: e.pointerId,
      start: world,
      current: world,
      additive,
      baseNodeIds: additive ? [...this.store.getState().selection.nodeIds] : [],
    };
    this.capture(e.pointerId);
    this.updateCursor();
    this.requestRender();
  };

  private capture(pointerId: number): void {
    try {
      this.canvas.setPointerCapture(pointerId);
    } catch {
      // Synthetic events may not have a capturable pointer.
    }
  }

  private onPointerMove = (e: PointerEvent): void => {
    const local = this.clientToLocal(e.clientX, e.clientY);
    const world = this.screenToWorld(local.x, local.y);
    this.options.onCursorMove?.(world);

    const drag = this.drag;
    if (!drag) {
      this.updateHover(world, local);
      return;
    }

    switch (drag.kind) {
      case 'pan': {
        const dx = local.x - drag.startX;
        const dy = local.y - drag.startY;
        if (Math.abs(dx) + Math.abs(dy) > 1) drag.moved = true;
        this.view = { x: drag.startViewX + dx, y: drag.startViewY + dy, k: this.view.k };
        this.requestRender();
        break;
      }
      case 'minimap': {
        this.projectMinimapToWorld(local);
        break;
      }
      case 'nodes': {
        const doc = this.state.document;
        const dx = world.x - drag.startWorld.x;
        const dy = world.y - drag.startWorld.y;
        if (!drag.moved && Math.abs(dx) * this.view.k + Math.abs(dy) * this.view.k < 3) break;
        if (!drag.moved) {
          drag.moved = true;
          if (!drag.transactionOpen) {
            this.store.beginTransaction(drag.origins.size > 1 ? `Move ${drag.origins.size} nodes` : 'Move node');
            drag.transactionOpen = true;
          }
        }
        const snap = !e.altKey;
        const positions = new Map<string, Point>();
        for (const [id, origin] of drag.origins) {
          let nx = origin.x + dx;
          let ny = origin.y + dy;
          if (snap) {
            nx = Math.round(nx / SNAP) * SNAP;
            ny = Math.round(ny / SNAP) * SNAP;
          }
          positions.set(id, { x: nx, y: ny });
        }
        this.store.moveNodes(positions, { transient: true });
        // Keep origins based on doc positions so snapping doesn't drift.
        void doc;
        break;
      }
      case 'wire': {
        drag.cursor = world;
        const target = this.hitPort(world, this.state.document);
        drag.target = target && !(target.nodeId === drag.from.nodeId && target.side === drag.from.side) ? target : null;
        drag.valid = Boolean(drag.target && this.wireCheck(drag.from, drag.target));
        this.updateTooltipForWire(drag.from, drag.target, drag.valid, local);
        this.requestRender();
        break;
      }
      case 'marquee': {
        drag.current = world;
        this.requestRender();
        break;
      }
    }
  };

  private onPointerUp = (e: PointerEvent): void => {
    const drag = this.drag;
    if (!drag) return;
    this.drag = null;
    try {
      this.canvas.releasePointerCapture(e.pointerId);
    } catch {
      // ignore
    }
    const local = this.clientToLocal(e.clientX, e.clientY);
    const world = this.screenToWorld(local.x, local.y);

    switch (drag.kind) {
      case 'pan':
        break;
      case 'minimap':
        break;
      case 'nodes': {
        if (drag.transactionOpen) {
          this.store.commitTransaction();
        } else if (drag.collapseOnClick && !drag.moved && !drag.additive) {
          this.store.selectNodes([drag.clickNodeId]);
        }
        break;
      }
      case 'wire': {
        this.tooltip.style.display = 'none';
        const target = this.hitPort(world, this.state.document);
        if (target) this.finishWire(drag.from, target);
        break;
      }
      case 'marquee': {
        const rect: Rect = {
          x: Math.min(drag.start.x, drag.current.x),
          y: Math.min(drag.start.y, drag.current.y),
          width: Math.abs(drag.current.x - drag.start.x),
          height: Math.abs(drag.current.y - drag.start.y),
        };
        if (rect.width * this.view.k > 3 || rect.height * this.view.k > 3) {
          const doc = this.state.document;
          const hitIds = doc.nodes.filter((n) => rectsIntersect(getNodeRect(n), rect)).map((n) => n.id);
          const merged = new Set<string>([...(drag.additive ? drag.baseNodeIds : []), ...hitIds]);
          const ordered = doc.nodes.filter((n) => merged.has(n.id)).map((n) => n.id);
          this.store.selectNodes(ordered);
        }
        break;
      }
    }
    this.updateHover(world, local);
    this.updateCursor();
    this.requestRender();
  };

  private onPointerCancel = (): void => {
    this.cancelDrag();
  };

  private onPointerLeave = (): void => {
    if (this.drag) return;
    this.hoverNode = null;
    this.hoverEdge = null;
    this.hoverPort = null;
    this.tooltip.style.display = 'none';
    this.options.onCursorMove?.(null);
    this.updateCursor();
    this.requestRender();
  };

  private cancelDrag(): void {
    const drag = this.drag;
    this.drag = null;
    if (drag?.kind === 'nodes' && drag.transactionOpen) {
      this.store.cancelTransaction();
    }
    this.tooltip.style.display = 'none';
    this.updateCursor();
    this.requestRender();
  }

  private wireRefs(from: PortHit, to: PortHit): { outRef: PortRef; inRef: PortRef } | null {
    if (from.side === 'out' && to.side === 'in') {
      return {
        outRef: { node: from.nodeId, port: from.port },
        inRef: { node: to.nodeId, port: to.port },
      };
    }
    if (from.side === 'in' && to.side === 'out') {
      return {
        outRef: { node: to.nodeId, port: to.port },
        inRef: { node: from.nodeId, port: from.port },
      };
    }
    return null;
  }

  private wireCheck(from: PortHit, to: PortHit): boolean {
    if (from.nodeId === to.nodeId && from.side === to.side) return false;
    const refs = this.wireRefs(from, to);
    if (!refs) return false;
    return canConnect(this.state.document, refs.outRef, refs.inRef).ok;
  }

  private finishWire(from: PortHit, to: PortHit): void {
    if (from.nodeId === to.nodeId && from.side === to.side && from.port === to.port) return;
    const refs = this.wireRefs(from, to);
    if (!refs) {
      if (from.side === to.side) {
        this.options.onStatus?.('Connect an output port to an input port.', 'error');
      }
      return;
    }
    if (from.nodeId === to.nodeId) {
      this.options.onStatus?.('Self connections are not allowed.', 'error');
      return;
    }
    const res = this.store.connect(refs.outRef, refs.inRef);
    if (!res.edge) {
      this.options.onStatus?.(res.error ?? 'Cannot connect these ports.', 'error');
    } else {
      this.options.onStatus?.('Connected.', 'success');
    }
  }

  private onWheel = (e: WheelEvent): void => {
    e.preventDefault();
    const local = this.clientToLocal(e.clientX, e.clientY);
    if (e.shiftKey && !e.ctrlKey && !e.metaKey) {
      // Horizontal pan with shift+wheel; vertical wheel still zooms.
      this.setView({ x: this.view.x - e.deltaY, y: this.view.y, k: this.view.k });
      return;
    }
    const intensity = e.ctrlKey || e.metaKey ? 0.0025 : 0.0015;
    const factor = Math.exp(-e.deltaY * intensity);
    const world = this.screenToWorld(local.x, local.y);
    const nextK = Math.max(MIN_ZOOM, Math.min(MAX_ZOOM, this.view.k * factor));
    this.setView({
      k: nextK,
      x: local.x - world.x * nextK,
      y: local.y - world.y * nextK,
    });
  };

  /* ---------------------------------------------------------------------- */
  /* Drag & drop from palette                                               */
  /* ---------------------------------------------------------------------- */

  private onDragOver = (e: DragEvent): void => {
    if (!e.dataTransfer) return;
    const types = Array.from(e.dataTransfer.types ?? []);
    if (types.includes('application/x-qwan-op') || types.includes('text/plain')) {
      e.preventDefault();
      e.dataTransfer.dropEffect = 'copy';
    }
  };

  private onDragLeave = (e: DragEvent): void => {
    if (e.target === this.root) this.canvas.style.outline = '';
  };

  private onDrop = (e: DragEvent): void => {
    if (!e.dataTransfer) return;
    const raw = e.dataTransfer.getData('application/x-qwan-op') || e.dataTransfer.getData('text/plain');
    const opName = raw.trim();
    if (!isKnownOp(opName)) return;
    e.preventDefault();
    const local = this.clientToLocal(e.clientX, e.clientY);
    const world = this.screenToWorld(local.x, local.y);
    const x = Math.round((world.x - NODE_WIDTH / 2) / SNAP) * SNAP;
    const y = Math.round((world.y - NODE_HEADER_H) / SNAP) * SNAP;
    const node = this.store.addNode(opName, x, y);
    this.canvas.focus({ preventScroll: true });
    this.options.onStatus?.(`Added ${getOpLabel(opName)} "${node.name}".`, 'success');
  };

  /* ---------------------------------------------------------------------- */
  /* Hover / tooltip                                                        */
  /* ---------------------------------------------------------------------- */

  private updateHover(world: Point, local: Point): void {
    const doc = this.state.document;
    const port = this.hitPort(world, doc);
    const node = port ? null : this.hitNode(world, doc);
    const edge = port || node ? null : this.hitEdge(world, doc);
    const nextPort = port;
    const nextNode = node ? node.id : port ? port.nodeId : null;
    const nextEdge = edge ? edge.id : null;
    const changed =
      (nextPort?.nodeId ?? null) !== (this.hoverPort?.nodeId ?? null) ||
      (nextPort?.side ?? null) !== (this.hoverPort?.side ?? null) ||
      (nextPort?.port ?? null) !== (this.hoverPort?.port ?? null) ||
      nextNode !== this.hoverNode ||
      nextEdge !== this.hoverEdge;
    this.hoverPort = nextPort;
    this.hoverNode = nextNode;
    this.hoverEdge = nextEdge;

    if (port) {
      const n = this.nodeById(doc, port.nodeId);
      if (n) {
        const ports = getNodePortsSafe(n);
        const spec = (port.side === 'in' ? ports.inputs : ports.outputs).find((p) => p.name === port.port);
        this.showTooltip(local, `${n.name}.${port.port} : ${spec?.type ?? 'any'}${spec?.optional ? ' (optional)' : ''}`);
      }
    } else if (node) {
      this.showTooltip(local, `${node.name} · ${getOpLabel(node.op)}`);
    } else if (edge) {
      const fromN = this.nodeById(doc, edge.from.node);
      const toN = this.nodeById(doc, edge.to.node);
      this.showTooltip(local, `${fromN?.name ?? edge.from.node}.${edge.from.port} → ${toN?.name ?? edge.to.node}.${edge.to.port}`);
    } else {
      this.tooltip.style.display = 'none';
    }

    if (changed) {
      this.updateCursor();
      this.requestRender();
    }
  }

  private showTooltip(local: Point, text: string): void {
    this.tooltip.textContent = text;
    this.tooltip.style.display = 'block';
    this.tooltip.style.borderColor = 'var(--qw-border, #2a3a4d)';
    const pad = 14;
    const tw = this.tooltip.offsetWidth;
    const th = this.tooltip.offsetHeight;
    let x = local.x + pad;
    let y = local.y + pad;
    if (x + tw > this.cssWidth - 6) x = Math.max(6, local.x - tw - pad);
    if (y + th > this.cssHeight - 6) y = Math.max(6, local.y - th - pad);
    this.tooltip.style.left = `${Math.round(x)}px`;
    this.tooltip.style.top = `${Math.round(y)}px`;
  }

  private updateTooltipForWire(from: PortHit, target: PortHit | null, valid: boolean, local: Point): void {
    const n = this.nodeById(this.state.document, from.nodeId);
    if (!n) return;
    if (!target) {
      this.showTooltip(local, `${n.name}.${from.port} → drop on an input port`);
    } else {
      const tn = this.nodeById(this.state.document, target.nodeId);
      if (!tn) return;
      if (valid) {
        this.showTooltip(local, `Connect → ${tn.name}.${target.port}`);
      } else {
        const refs = this.wireRefs(from, target);
        const err = refs ? canConnect(this.state.document, refs.outRef, refs.inRef).error : 'Connect output → input';
        this.showTooltip(local, err ?? 'Invalid connection');
      }
    }
    this.tooltip.style.borderColor = valid ? this.theme.accent : this.theme.danger;
  }

  /* ---------------------------------------------------------------------- */
  /* Minimap                                                               */
  /* ---------------------------------------------------------------------- */

  private projectMinimapToWorld(local: Point): void {
    const m = this.minimapTransform;
    if (!m) return;
    const wx = m.worldX + (local.x - m.originX) / m.scale;
    const wy = m.worldY + (local.y - m.originY) / m.scale;
    this.centerOn(wx, wy);
  }

  /* ---------------------------------------------------------------------- */
  /* Rendering                                                              */
  /* ---------------------------------------------------------------------- */

  requestRender(): void {
    if (this.destroyed || this.rafId !== null) return;
    this.rafId = requestAnimationFrame(() => {
      this.rafId = null;
      if (!this.destroyed) this.render();
    });
  }

  private render(): void {
    const ctx = this.ctx;
    const w = this.cssWidth;
    const h = this.cssHeight;
    if (w <= 0 || h <= 0) return;
    const dpr = this.dpr;
    const k = this.view.k;
    const theme = this.theme;
    const doc = this.state.document;

    ctx.setTransform(1, 0, 0, 1, 0, 0);
    ctx.clearRect(0, 0, this.canvas.width, this.canvas.height);
    ctx.fillStyle = theme.canvas;
    ctx.fillRect(0, 0, this.canvas.width, this.canvas.height);

    // World transform: world * k + view, scaled by DPR.
    ctx.setTransform(dpr * k, 0, 0, dpr * k, dpr * this.view.x, dpr * this.view.y);

    this.drawGrid(ctx, doc, k, theme);
    this.drawEdges(ctx, doc, k, theme);
    this.drawWirePreview(ctx, k, theme);
    this.drawNodes(ctx, doc, k, theme);
    this.drawMarquee(ctx, k, theme);
    this.drawSelectionBox(ctx, doc, k, theme);

    // Screen-space overlays.
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    if (doc.nodes.length === 0) this.drawEmptyState(ctx, w, h, theme);
    this.drawMinimap(ctx, doc, w, h, k, theme);
    this.drawZoomBadge(ctx, w, h, k, theme);
  }

  private drawGrid(ctx: CanvasRenderingContext2D, doc: GraphDocument, k: number, theme: CanvasTheme): void {
    void doc;
    const left = -this.view.x / k;
    const top = -this.view.y / k;
    const right = (this.cssWidth - this.view.x) / k;
    const bottom = (this.cssHeight - this.view.y) / k;
    let step = GRID_SIZE;
    while (step * k < 14) step *= 5;
    while (step * k > 90) step /= 2;
    if (step < 2) step = 2;
    const startX = Math.floor(left / step) * step;
    const startY = Math.floor(top / step) * step;
    ctx.save();
    ctx.strokeStyle = theme.grid;
    ctx.lineWidth = 1 / k;
    ctx.beginPath();
    let guard = 0;
    for (let x = startX; x <= right && guard < 400; x += step, guard++) {
      ctx.moveTo(x, top);
      ctx.lineTo(x, bottom);
    }
    guard = 0;
    for (let y = startY; y <= bottom && guard < 400; y += step, guard++) {
      ctx.moveTo(left, y);
      ctx.lineTo(right, y);
    }
    ctx.stroke();

    // Origin cross axes (subtle).
    ctx.strokeStyle = theme.grid;
    ctx.lineWidth = 1.5 / k;
    ctx.beginPath();
    ctx.moveTo(0, top);
    ctx.lineTo(0, bottom);
    ctx.moveTo(left, 0);
    ctx.lineTo(right, 0);
    ctx.stroke();
    ctx.restore();
  }

  private drawEdges(ctx: CanvasRenderingContext2D, doc: GraphDocument, k: number, theme: CanvasTheme): void {
    const sel = this.state.selection;
    for (const edge of doc.edges) {
      const curve = this.edgeGeometry(doc, edge);
      if (!curve) continue;
      const selected = sel.edgeIds.includes(edge.id);
      const hovered = this.hoverEdge === edge.id;
      const invalid = this.errorEdges.has(edge.id);
      let color: string = theme.edge;
      if (invalid) color = theme.danger;
      if (hovered) color = theme.borderStrong;
      if (selected) color = theme.edgeActive;

      ctx.save();
      ctx.strokeStyle = color;
      ctx.lineWidth = (selected ? 3 : invalid ? 2.4 : hovered ? 2.4 : 1.8) / k;
      ctx.lineCap = 'round';
      if (selected) {
        ctx.shadowColor = theme.edgeActive;
        ctx.shadowBlur = 10;
      }
      ctx.beginPath();
      ctx.moveTo(curve.p0.x, curve.p0.y);
      ctx.bezierCurveTo(curve.c1.x, curve.c1.y, curve.c2.x, curve.c2.y, curve.p1.x, curve.p1.y);
      ctx.stroke();
      ctx.shadowBlur = 0;
      this.drawArrowhead(ctx, curve, color, selected ? 11 : 9, k);
      ctx.restore();
    }
  }

  private drawArrowhead(ctx: CanvasRenderingContext2D, curve: EdgeCurve, color: string, size: number, k: number): void {
    const angle = Math.atan2(curve.p1.y - curve.c2.y, curve.p1.x - curve.c2.x);
    const len = Math.max(8, size);
    const spread = 0.42;
    const x1 = curve.p1.x - len * Math.cos(angle - spread);
    const y1 = curve.p1.y - len * Math.sin(angle - spread);
    const x2 = curve.p1.x - len * Math.cos(angle + spread);
    const y2 = curve.p1.y - len * Math.sin(angle + spread);
    ctx.save();
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.moveTo(curve.p1.x, curve.p1.y);
    ctx.lineTo(x1, y1);
    ctx.lineTo(x2, y2);
    ctx.closePath();
    ctx.fill();
    ctx.restore();
    void k;
  }

  private drawWirePreview(ctx: CanvasRenderingContext2D, k: number, theme: CanvasTheme): void {
    const drag = this.drag;
    if (!drag || drag.kind !== 'wire') return;
    const from = drag.from;
    let end = drag.cursor;
    if (drag.target) end = drag.target.point;
    const start = from.point;
    const p0: Point = from.side === 'out' ? start : end;
    const p1: Point = from.side === 'out' ? end : start;
    const curve = edgeCurve(p0, p1);
    const color = drag.target ? (drag.valid ? theme.accent : theme.danger) : theme.edgeActive;
    ctx.save();
    ctx.strokeStyle = color;
    ctx.lineWidth = 2.6 / k;
    ctx.setLineDash(drag.valid ? [] : [6 / k, 5 / k]);
    ctx.lineCap = 'round';
    ctx.beginPath();
    ctx.moveTo(curve.p0.x, curve.p0.y);
    ctx.bezierCurveTo(curve.c1.x, curve.c1.y, curve.c2.x, curve.c2.y, curve.p1.x, curve.p1.y);
    ctx.stroke();
    ctx.setLineDash([]);
    ctx.fillStyle = color;
    ctx.beginPath();
    ctx.arc(end.x, end.y, 5 / k, 0, Math.PI * 2);
    ctx.fill();
    ctx.restore();
  }

  private drawNodes(ctx: CanvasRenderingContext2D, doc: GraphDocument, k: number, theme: CanvasTheme): void {
    const sel = this.state.selection;
    const lod = k >= 0.42;
    for (const node of doc.nodes) {
      const rect = getNodeRect(node);
      const selected = sel.nodeIds.includes(node.id);
      const hovered = this.hoverNode === node.id;
      const hasError = this.errorNodes.has(node.id);
      const category = getOpCategory(node.op);
      const color = theme.categories[category];

      ctx.save();

      // Card body.
      ctx.shadowColor = theme.shadow;
      ctx.shadowBlur = lod ? 14 : 0;
      ctx.shadowOffsetY = lod ? 5 : 0;
      roundedRectPath(ctx, rect.x, rect.y, rect.width, rect.height, [10, 10, 10, 10]);
      ctx.fillStyle = theme.surface;
      ctx.fill();
      ctx.shadowColor = 'transparent';
      ctx.shadowBlur = 0;
      ctx.shadowOffsetY = 0;

      if (!lod) {
        // Simplified LOD: header strip + outline only.
        roundedRectPath(ctx, rect.x, rect.y, rect.width, NODE_HEADER_H, [10, 10, 0, 0]);
        ctx.fillStyle = color;
        ctx.globalAlpha = 0.85;
        ctx.fill();
        ctx.globalAlpha = 1;
        ctx.lineWidth = (selected ? 2.5 : 1.4) / k;
        ctx.strokeStyle = selected ? theme.accent : hasError ? theme.danger : hovered ? theme.borderStrong : theme.border;
        roundedRectPath(ctx, rect.x, rect.y, rect.width, rect.height, [10, 10, 10, 10]);
        ctx.stroke();
        ctx.restore();
        continue;
      }

      // Header band.
      roundedRectPath(ctx, rect.x, rect.y, rect.width, NODE_HEADER_H, [10, 10, 0, 0]);
      const grad = ctx.createLinearGradient(rect.x, rect.y, rect.x + rect.width, rect.y);
      grad.addColorStop(0, color);
      grad.addColorStop(1, this.mixColor(color, theme.surface, 0.34));
      ctx.fillStyle = grad;
      ctx.fill();

      // Header text: name + op label.
      ctx.save();
      roundedRectPath(ctx, rect.x, rect.y, rect.width, rect.height, [10, 10, 10, 10]);
      ctx.clip();
      ctx.font = `600 12px ${theme.fontSans}`;
      ctx.textBaseline = 'middle';
      ctx.textAlign = 'left';
      const opText = getOpLabel(node.op);
      ctx.font = `600 9px ${theme.fontMono}`;
      const opWidth = Math.min(86, ctx.measureText(opText.toUpperCase()).width);
      ctx.font = `600 12px ${theme.fontSans}`;
      const nameMax = rect.width - 22 - (opWidth > 0 ? opWidth + 10 : 0);
      const name = truncateText(ctx, node.name, nameMax);
      ctx.fillStyle = '#07131a';
      ctx.fillText(name, rect.x + 11, rect.y + NODE_HEADER_H / 2 + 0.5);
      ctx.font = `600 9px ${theme.fontMono}`;
      ctx.textAlign = 'right';
      ctx.globalAlpha = 0.72;
      ctx.fillText(truncateText(ctx, opText.toUpperCase(), 84), rect.x + rect.width - 10, rect.y + NODE_HEADER_H / 2 + 0.5);
      ctx.restore();

      // Ports.
      const ports: NodePorts = getNodePortsSafe(node);
      const rowCount = Math.max(ports.inputs.length, ports.outputs.length, 1);
      ctx.font = `500 10.5px ${theme.fontSans}`;
      ctx.textBaseline = 'middle';

      const drawPorts = (list: typeof ports.inputs, side: 'in' | 'out'): void => {
        for (let i = 0; i < list.length; i++) {
          const spec = list[i];
          const pt = getPortPosition(node, side, i);
          const isHover = this.hoverPort?.nodeId === node.id && this.hoverPort.side === side && this.hoverPort.port === spec.name;
          const wireDrag = this.drag?.kind === 'wire' ? this.drag : null;
          let compatible = false;
          let activeTarget = false;
          if (wireDrag) {
            const hit: PortHit = { nodeId: node.id, side, port: spec.name, index: i, point: pt };
            if (hit.nodeId !== wireDrag.from.nodeId || hit.side !== wireDrag.from.side) {
              compatible = this.wireCheck(wireDrag.from, hit);
              if (wireDrag.target && wireDrag.target.nodeId === node.id && wireDrag.target.side === side && wireDrag.target.port === spec.name) {
                activeTarget = true;
              }
            }
          }
          const pColor = portColor(spec.type);
          const r = PORT_RADIUS;

          if (wireDrag && compatible) {
            ctx.beginPath();
            ctx.arc(pt.x, pt.y, r + 5 / k, 0, Math.PI * 2);
            ctx.fillStyle = withAlpha(theme.accent, 0.18);
            ctx.fill();
            ctx.strokeStyle = withAlpha(theme.accent, 0.6);
            ctx.lineWidth = 1.2 / k;
            ctx.stroke();
          }
          if (isHover || activeTarget) {
            ctx.beginPath();
            ctx.arc(pt.x, pt.y, r + 4, 0, Math.PI * 2);
            ctx.fillStyle = withAlpha(activeTarget ? (wireDrag?.valid ? theme.accent : theme.danger) : pColor, 0.22);
            ctx.fill();
          }

          ctx.beginPath();
          ctx.arc(pt.x, pt.y, r, 0, Math.PI * 2);
          ctx.fillStyle = pColor;
          ctx.fill();
          ctx.strokeStyle = theme.surface;
          ctx.lineWidth = 1.5;
          ctx.stroke();

          // Connected highlight: port filled accent when an edge attaches.
          const connected = doc.edges.some((e) =>
            side === 'in' ? e.to.node === node.id && e.to.port === spec.name : e.from.node === node.id && e.from.port === spec.name,
          );
          if (connected) {
            ctx.beginPath();
            ctx.arc(pt.x, pt.y, r - 1.6, 0, Math.PI * 2);
            ctx.fillStyle = theme.surface;
            ctx.fill();
          }

          // Label.
          ctx.fillStyle = spec.optional ? theme.textMuted : theme.text;
          ctx.globalAlpha = wireDrag && !compatible ? 0.45 : 0.92;
          if (side === 'in') {
            ctx.textAlign = 'left';
            ctx.fillText(truncateText(ctx, spec.name, rect.width - 26), rect.x + 13, pt.y + 0.5);
          } else {
            ctx.textAlign = 'right';
            ctx.fillText(truncateText(ctx, spec.name, rect.width - 26), rect.x + rect.width - 13, pt.y + 0.5);
          }
          ctx.globalAlpha = 1;
        }
      };
      drawPorts(ports.inputs, 'in');
      drawPorts(ports.outputs, 'out');

      // Selection / issue outline.
      if (selected || hovered || hasError) {
        ctx.lineWidth = (selected ? 2.4 : 1.6) / k;
        ctx.strokeStyle = selected ? theme.accent : hasError ? theme.danger : theme.borderStrong;
        if (selected) {
          ctx.shadowColor = theme.accent;
          ctx.shadowBlur = 16;
        }
        roundedRectPath(ctx, rect.x, rect.y, rect.width, rect.height, [10, 10, 10, 10]);
        ctx.stroke();
        ctx.shadowBlur = 0;
      } else {
        ctx.lineWidth = 1.2 / k;
        ctx.strokeStyle = theme.border;
        roundedRectPath(ctx, rect.x, rect.y, rect.width, rect.height, [10, 10, 10, 10]);
        ctx.stroke();
      }

      // Error badge.
      if (hasError) {
        ctx.beginPath();
        ctx.arc(rect.x + rect.width - 9, rect.y + 9, 4, 0, Math.PI * 2);
        ctx.fillStyle = theme.danger;
        ctx.fill();
      } else if (this.warningNodes.has(node.id)) {
        ctx.beginPath();
        ctx.arc(rect.x + rect.width - 9, rect.y + 9, 3.5, 0, Math.PI * 2);
        ctx.fillStyle = theme.warning;
        ctx.fill();
      }

      ctx.restore();
      void rowCount;
    }
  }

  private drawSelectionBox(ctx: CanvasRenderingContext2D, doc: GraphDocument, k: number, theme: CanvasTheme): void {
    const sel = this.state.selection;
    if (sel.nodeIds.length <= 1) return;
    const nodes = doc.nodes.filter((n) => sel.nodeIds.includes(n.id));
    const bounds = boundsOfNodes(nodes);
    if (!bounds) return;
    const pad = 10;
    ctx.save();
    ctx.strokeStyle = withAlpha(theme.accent, 0.55);
    ctx.fillStyle = withAlpha(theme.accent, 0.05);
    ctx.lineWidth = 1.2 / k;
    ctx.setLineDash([6 / k, 5 / k]);
    roundedRectPath(ctx, bounds.x - pad, bounds.y - pad, bounds.width + pad * 2, bounds.height + pad * 2, [12, 12, 12, 12]);
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }

  private drawMarquee(ctx: CanvasRenderingContext2D, k: number, theme: CanvasTheme): void {
    const drag = this.drag;
    if (!drag || drag.kind !== 'marquee') return;
    const x = Math.min(drag.start.x, drag.current.x);
    const y = Math.min(drag.start.y, drag.current.y);
    const w = Math.abs(drag.current.x - drag.start.x);
    const h = Math.abs(drag.current.y - drag.start.y);
    if (w * k < 2 && h * k < 2) return;
    ctx.save();
    ctx.fillStyle = theme.selection;
    ctx.strokeStyle = theme.accent;
    ctx.lineWidth = 1.2 / k;
    ctx.setLineDash([5 / k, 4 / k]);
    roundedRectPath(ctx, x, y, w, h, [4, 4, 4, 4]);
    ctx.fill();
    ctx.stroke();
    ctx.restore();
  }

  private drawEmptyState(ctx: CanvasRenderingContext2D, w: number, h: number, theme: CanvasTheme): void {
    ctx.save();
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillStyle = theme.textMuted;
    ctx.font = `600 15px ${theme.fontSans}`;
    ctx.fillText('Empty model graph', w / 2, h / 2 - 14);
    ctx.fillStyle = withAlpha(theme.textMuted, 0.8);
    ctx.font = `400 12.5px ${theme.fontSans}`;
    ctx.fillText('Click or drag an operator from the palette to add a node.', w / 2, h / 2 + 10);
    ctx.restore();
  }

  private drawZoomBadge(ctx: CanvasRenderingContext2D, w: number, h: number, k: number, theme: CanvasTheme): void {
    void w;
    void h;
    const text = `${Math.round(k * 100)}%`;
    ctx.save();
    ctx.font = `600 10.5px ${theme.fontMono}`;
    const tw = ctx.measureText(text).width;
    const bw = tw + 16;
    const bh = 22;
    const x = 12;
    const y = this.cssHeight - bh - 12;
    ctx.fillStyle = withAlpha(theme.surface, 0.86);
    roundedRectPath(ctx, x, y, bw, bh, [6, 6, 6, 6]);
    ctx.fill();
    ctx.strokeStyle = theme.border;
    ctx.lineWidth = 1;
    ctx.stroke();
    ctx.fillStyle = theme.textMuted;
    ctx.textAlign = 'center';
    ctx.textBaseline = 'middle';
    ctx.fillText(text, x + bw / 2, y + bh / 2 + 0.5);
    ctx.restore();
  }

  private drawMinimap(ctx: CanvasRenderingContext2D, doc: GraphDocument, w: number, h: number, k: number, theme: CanvasTheme): void {
    if (w < 360 || h < 240) {
      this.minimapRect = null;
      this.minimapTransform = null;
      return;
    }
    const mw = Math.min(184, Math.max(120, w * 0.24));
    const mh = 112;
    const rect: Rect = { x: w - mw - 14, y: h - mh - 14, width: mw, height: mh };
    this.minimapRect = rect;

    // World bounds: doc bounds union viewport.
    const viewWorld: Rect = {
      x: -this.view.x / k,
      y: -this.view.y / k,
      width: w / k,
      height: h / k,
    };
    const docBounds = boundsOfNodes(doc.nodes);
    const world = docBounds ? unionRect(docBounds, viewWorld) : viewWorld;
    const pad = 40;
    const full: Rect = { x: world.x - pad, y: world.y - pad, width: world.width + pad * 2, height: world.height + pad * 2 };
    const scale = Math.min((mw - MINIMAP_PAD * 2) / Math.max(1, full.width), (mh - MINIMAP_PAD * 2) / Math.max(1, full.height));
    const originX = rect.x + (mw - full.width * scale) / 2;
    const originY = rect.y + (mh - full.height * scale) / 2;
    this.minimapTransform = { scale, originX, originY, worldX: full.x, worldY: full.y };

    const fx = (x: number): number => originX + (x - full.x) * scale;
    const fy = (y: number): number => originY + (y - full.y) * scale;

    ctx.save();
    roundedRectPath(ctx, rect.x, rect.y, mw, mh, [8, 8, 8, 8]);
    ctx.fillStyle = withAlpha(theme.surface, 0.9);
    ctx.fill();
    ctx.strokeStyle = theme.border;
    ctx.lineWidth = 1;
    ctx.stroke();
    // Clip interior.
    roundedRectPath(ctx, rect.x + 1, rect.y + 1, mw - 2, mh - 2, [7, 7, 7, 7]);
    ctx.clip();

    const sel = this.state.selection;
    for (const node of doc.nodes) {
      const r = getNodeRect(node);
      const selected = sel.nodeIds.includes(node.id);
      ctx.fillStyle = selected ? theme.accent : withAlpha(theme.categories[getOpCategory(node.op)], 0.8);
      ctx.fillRect(fx(r.x), fy(r.y), Math.max(1.5, r.width * scale), Math.max(1.5, r.height * scale));
    }
    // Viewport rectangle.
    const vx = fx(viewWorld.x);
    const vy = fy(viewWorld.y);
    const vw = Math.max(2, viewWorld.width * scale);
    const vh = Math.max(2, viewWorld.height * scale);
    ctx.fillStyle = withAlpha(theme.accent, 0.08);
    ctx.fillRect(vx, vy, vw, vh);
    ctx.strokeStyle = withAlpha(theme.accent, 0.8);
    ctx.lineWidth = 1.2;
    ctx.strokeRect(vx + 0.5, vy + 0.5, vw, vh);
    ctx.restore();
  }

  private mixColor(a: string, b: string, t: number): string {
    const ca = parseCssColor(a);
    const cb = parseCssColor(b);
    if (!ca || !cb) return a;
    const mix = (x: number, y: number): number => Math.round(x + (y - x) * t);
    return `rgb(${mix(ca[0], cb[0])}, ${mix(ca[1], cb[1])}, ${mix(ca[2], cb[2])})`;
  }
}

/* -------------------------------------------------------------------------- */
/* Color utilities                                                            */
/* -------------------------------------------------------------------------- */

function withAlpha(color: string, alpha: number): string {
  const parsed = parseCssColor(color);
  if (!parsed) return color;
  return `rgba(${parsed[0]}, ${parsed[1]}, ${parsed[2]}, ${alpha})`;
}

function parseCssColor(color: string): [number, number, number] | null {
  const c = color.trim();
  if (c.startsWith('#')) {
    let hex = c.slice(1);
    if (hex.length === 3) hex = hex.split('').map((ch) => ch + ch).join('');
    if (hex.length === 6) {
      return [parseInt(hex.slice(0, 2), 16), parseInt(hex.slice(2, 4), 16), parseInt(hex.slice(4, 6), 16)];
    }
    if (hex.length === 8) {
      return [parseInt(hex.slice(0, 2), 16), parseInt(hex.slice(2, 4), 16), parseInt(hex.slice(4, 6), 16)];
    }
    return null;
  }
  const m = /^rgba?\(\s*([\d.]+)[,\s]+([\d.]+)[,\s]+([\d.]+)/i.exec(c);
  if (m) return [Number(m[1]), Number(m[2]), Number(m[3])];
  return null;
}

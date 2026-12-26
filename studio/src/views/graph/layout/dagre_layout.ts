/**
 * QWAN Studio — Graph / Model view: self-based layered DAG layout.
 *
 * No external layout library. Pipeline:
 *   1. deterministic cycle breaking (DFS back-edge removal)
 *   2. rank assignment: longest-path + network-simplex-lite tightening
 *   3. crossing reduction: alternating barycenter/median sweeps
 *   4. coordinate assignment: neighbor-aligned packing with edge-length
 *      objective tracking
 *
 * All tie-breaking uses node ids so identical input yields identical output.
 */

import {
  type GraphDocument,
  type ModelEdge,
  type ModelNode,
  type Point,
  compareIds,
  getNodeSize,
} from '../model/graph_types.js';

export type RankDir = 'TB' | 'LR' | 'BT' | 'RL';

export interface LayoutOptions {
  rankdir?: RankDir;
  /** Gap between nodes within a rank (px). Default 48. */
  nodesep?: number;
  /** Gap between ranks (px). Default 84. */
  ranksep?: number;
  /** Outer margin in world pixels. Default 60. */
  margin?: number;
  /** Crossing-reduction sweeps. Default 8. */
  sweeps?: number;
  /** Coordinate refinement passes. Default 6. */
  passes?: number;
}

export interface LayoutResult {
  positions: Map<string, Point>;
  ranks: Map<string, number>;
  /** Node ids per rank in final left-to-right / top-to-bottom order. */
  layers: string[][];
  width: number;
  height: number;
  reversedEdgeIds: string[];
  totalEdgeLength: number;
}

interface LayoutNode {
  id: string;
  width: number;
  height: number;
  rank: number;
}

interface LayoutEdge {
  id: string;
  from: string;
  to: string;
}

const DEFAULTS = {
  rankdir: 'LR' as RankDir,
  nodesep: 48,
  ranksep: 84,
  margin: 60,
  sweeps: 8,
  passes: 6,
};

function resolveOptions(options: LayoutOptions): Required<LayoutOptions> {
  return {
    rankdir: options.rankdir ?? DEFAULTS.rankdir,
    nodesep: Math.max(0, options.nodesep ?? DEFAULTS.nodesep),
    ranksep: Math.max(0, options.ranksep ?? DEFAULTS.ranksep),
    margin: Math.max(0, options.margin ?? DEFAULTS.margin),
    sweeps: Math.max(0, Math.floor(options.sweeps ?? DEFAULTS.sweeps)),
    passes: Math.max(0, Math.floor(options.passes ?? DEFAULTS.passes)),
  };
}

/** Remove self loops and dangling edges; keep reversible back edges aside. */
function buildEdges(
  nodes: LayoutNode[],
  rawEdges: ModelEdge[],
): { dag: LayoutEdge[]; reversed: Set<string>; ignored: Set<string> } {
  const ids = new Set(nodes.map((n) => n.id));
  const candidates: LayoutEdge[] = [];
  const ignored = new Set<string>();
  for (const e of rawEdges) {
    if (!ids.has(e.from.node) || !ids.has(e.to.node)) {
      ignored.add(e.id);
      continue;
    }
    if (e.from.node === e.to.node) {
      ignored.add(e.id);
      continue;
    }
    candidates.push({ id: e.id, from: e.from.node, to: e.to.node });
  }
  // De-duplicate parallel edges for layout purposes, preserving first id.
  const seen = new Set<string>();
  const unique: LayoutEdge[] = [];
  for (const e of candidates) {
    const key = `${e.from}\u0000${e.to}`;
    if (seen.has(key)) continue;
    seen.add(key);
    unique.push(e);
  }

  // Cycle breaking: DFS in sorted id order; back edges are dropped from the DAG.
  const out = new Map<string, LayoutEdge[]>();
  for (const n of nodes) out.set(n.id, []);
  for (const e of unique) out.get(e.from)!.push(e);
  for (const list of out.values()) list.sort((a, b) => compareIds(a.to, b.to) || compareIds(a.id, b.id));

  const color = new Map<string, 0 | 1 | 2>();
  const reversed = new Set<string>();
  const dag: LayoutEdge[] = [];

  const visit = (id: string): void => {
    color.set(id, 1);
    for (const e of out.get(id) ?? []) {
      const c = color.get(e.to) ?? 0;
      if (c === 1) {
        reversed.add(e.id);
      } else {
        dag.push(e);
        if (c === 0) visit(e.to);
      }
    }
    color.set(id, 2);
  };
  const sortedIds = nodes.map((n) => n.id).sort(compareIds);
  for (const id of sortedIds) {
    if ((color.get(id) ?? 0) === 0) visit(id);
  }
  dag.sort((a, b) => compareIds(a.from, b.from) || compareIds(a.to, b.to) || compareIds(a.id, b.id));
  return { dag, reversed, ignored };
}

/** Longest-path ranking on a DAG with deterministic topological order. */
function longestPathRanks(nodes: LayoutNode[], dag: LayoutEdge[]): Map<string, number> {
  const indeg = new Map<string, number>();
  const out = new Map<string, string[]>();
  for (const n of nodes) {
    indeg.set(n.id, 0);
    out.set(n.id, []);
  }
  for (const e of dag) {
    out.get(e.from)!.push(e.to);
    indeg.set(e.to, (indeg.get(e.to) ?? 0) + 1);
  }
  // Kahn with deterministic min-id priority (simple array; graphs are small).
  const ready = nodes.filter((n) => (indeg.get(n.id) ?? 0) === 0).map((n) => n.id).sort(compareIds);
  const rank = new Map<string, number>();
  for (const n of nodes) rank.set(n.id, 0);
  while (ready.length > 0) {
    const id = ready.shift() as string;
    for (const next of out.get(id) ?? []) {
      const r = Math.max(rank.get(next) ?? 0, (rank.get(id) ?? 0) + 1);
      rank.set(next, r);
      const d = (indeg.get(next) ?? 0) - 1;
      indeg.set(next, d);
      if (d === 0) {
        // Insert keeping sorted order.
        let lo = 0;
        let hi = ready.length;
        while (lo < hi) {
          const mid = (lo + hi) >> 1;
          if (compareIds(ready[mid], next) < 0) lo = mid + 1;
          else hi = mid;
        }
        ready.splice(lo, 0, next);
      }
    }
  }
  // Any nodes left (should not happen on a DAG) keep rank 0.
  return rank;
}

/**
 * Network-simplex-lite: tighten ranks by moving nodes toward the median of
 * their neighbors when that reduces total edge length, within feasibility
 * bounds (after all predecessors, before all successors).
 */
function tightenRanks(nodes: LayoutNode[], dag: LayoutEdge[], rank: Map<string, number>, passes = 6): void {
  const preds = new Map<string, string[]>();
  const succs = new Map<string, string[]>();
  for (const n of nodes) {
    preds.set(n.id, []);
    succs.set(n.id, []);
  }
  for (const e of dag) {
    preds.get(e.to)!.push(e.from);
    succs.get(e.from)!.push(e.to);
  }

  // Topological order for deterministic sweeps.
  const indeg = new Map<string, number>();
  for (const n of nodes) indeg.set(n.id, preds.get(n.id)!.length);
  const queue = nodes.filter((n) => (indeg.get(n.id) ?? 0) === 0).map((n) => n.id).sort(compareIds);
  const topo: string[] = [];
  while (queue.length > 0) {
    const id = queue.shift() as string;
    topo.push(id);
    for (const s of succs.get(id) ?? []) {
      const d = (indeg.get(s) ?? 0) - 1;
      indeg.set(s, d);
      if (d === 0) {
        let lo = 0;
        let hi = queue.length;
        while (lo < hi) {
          const mid = (lo + hi) >> 1;
          if (compareIds(queue[mid], s) < 0) lo = mid + 1;
          else hi = mid;
        }
        queue.splice(lo, 0, s);
      }
    }
  }

  const cost = (id: string, r: number): number => {
    let sum = 0;
    for (const p of preds.get(id) ?? []) sum += Math.abs(r - (rank.get(p) ?? 0));
    for (const s of succs.get(id) ?? []) sum += Math.abs((rank.get(s) ?? 0) - r);
    return sum;
  };
  const median = (values: number[]): number => {
    if (values.length === 0) return 0;
    const sorted = [...values].sort((a, b) => a - b);
    const mid = sorted.length >> 1;
    return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
  };

  for (let pass = 0; pass < passes; pass++) {
    const order = pass % 2 === 0 ? topo : [...topo].reverse();
    let changed = false;
    for (const id of order) {
      const p = preds.get(id) ?? [];
      const s = succs.get(id) ?? [];
      let lo = 0;
      for (const pid of p) lo = Math.max(lo, (rank.get(pid) ?? 0) + 1);
      let hi = Number.POSITIVE_INFINITY;
      for (const sid of s) hi = Math.min(hi, (rank.get(sid) ?? 0) - 1);
      if (!Number.isFinite(hi)) hi = Math.max(lo, ...nodes.map((n) => rank.get(n.id) ?? 0)) + 1;
      if (hi < lo) continue;
      const current = rank.get(id) ?? 0;
      const neighborRanks = [
        ...p.map((pid) => rank.get(pid) ?? 0),
        ...s.map((sid) => rank.get(sid) ?? 0),
      ];
      const candidateRaw = Math.round(median(neighborRanks));
      const candidates = [
        Math.min(hi, Math.max(lo, candidateRaw)),
        current - 1,
        current + 1,
      ].filter((r) => r >= lo && r <= hi);
      let best = current;
      let bestCost = cost(id, current);
      for (const c of candidates) {
        const cc = cost(id, c);
        if (cc < bestCost) {
          best = c;
          bestCost = cc;
        }
      }
      if (best !== current) {
        rank.set(id, best);
        changed = true;
      }
    }
    if (!changed) break;
  }

  // Normalize minimum rank to 0.
  let min = Infinity;
  for (const n of nodes) min = Math.min(min, rank.get(n.id) ?? 0);
  if (Number.isFinite(min) && min !== 0) {
    for (const n of nodes) rank.set(n.id, (rank.get(n.id) ?? 0) - min);
  }
}

interface OrderingState {
  rank: Map<string, number>;
  maxRank: number;
  layers: string[][];
}

function buildLayers(nodes: LayoutNode[], rank: Map<string, number>): OrderingState {
  let maxRank = 0;
  for (const n of nodes) maxRank = Math.max(maxRank, rank.get(n.id) ?? 0);
  const layers: string[][] = Array.from({ length: maxRank + 1 }, () => []);
  for (const n of nodes) {
    layers[rank.get(n.id) ?? 0].push(n.id);
  }
  for (const layer of layers) layer.sort(compareIds);
  return { rank, maxRank, layers };
}

function countCrossings(layers: string[][], dag: LayoutEdge[], rank: Map<string, number>): number {
  let total = 0;
  for (let r = 0; r < layers.length - 1; r++) {
    const posA = new Map<string, number>();
    layers[r].forEach((id, i) => posA.set(id, i));
    const posB = new Map<string, number>();
    layers[r + 1].forEach((id, i) => posB.set(id, i));
    const segs: [number, number][] = [];
    for (const e of dag) {
      if ((rank.get(e.from) ?? 0) === r && (rank.get(e.to) ?? 0) === r + 1) {
        segs.push([posA.get(e.from) ?? 0, posB.get(e.to) ?? 0]);
      }
    }
    for (let i = 0; i < segs.length; i++) {
      for (let j = i + 1; j < segs.length; j++) {
        if ((segs[i][0] - segs[j][0]) * (segs[i][1] - segs[j][1]) < 0) total++;
      }
    }
  }
  return total;
}

function median(values: number[]): number {
  if (values.length === 0) return 0;
  const sorted = [...values].sort((a, b) => a - b);
  const mid = sorted.length >> 1;
  return sorted.length % 2 === 1 ? sorted[mid] : (sorted[mid - 1] + sorted[mid]) / 2;
}

/**
 * Alternating barycenter sweeps (with median tie-break) over adjacent layers.
 * Keeps the ordering with the fewest crossings seen.
 */
function reduceCrossings(state: OrderingState, dag: LayoutEdge[], sweeps: number): void {
  const { layers, rank } = state;
  if (layers.length <= 1 || sweeps <= 0) return;

  const preds = new Map<string, string[]>();
  const succs = new Map<string, string[]>();
  for (const layer of layers) {
    for (const id of layer) {
      preds.set(id, []);
      succs.set(id, []);
    }
  }
  for (const e of dag) {
    const rf = rank.get(e.from) ?? 0;
    const rt = rank.get(e.to) ?? 0;
    if (rt === rf + 1) {
      succs.get(e.from)!.push(e.to);
      preds.get(e.to)!.push(e.from);
    }
  }

  let best = layers.map((l) => [...l]);
  let bestCross = countCrossings(layers, dag, rank);

  const reorderLayer = (
    layerIndex: number,
    neighbors: Map<string, string[]>,
    referenceLayer: string[],
  ): void => {
    const refPos = new Map<string, number>();
    referenceLayer.forEach((id, i) => refPos.set(id, i));
    const layer = layers[layerIndex];
    const entries = layer.map((id, index) => {
      const ns = neighbors.get(id) ?? [];
      const positions = ns.filter((n) => refPos.has(n)).map((n) => refPos.get(n) as number);
      const bary = positions.length > 0 ? positions.reduce((a, b) => a + b, 0) / positions.length : index;
      const med = positions.length > 0 ? median(positions) : index;
      return { id, index, bary, med };
    });
    entries.sort((a, b) => {
      if (a.bary !== b.bary) return a.bary - b.bary;
      if (a.med !== b.med) return a.med - b.med;
      if (a.index !== b.index) return a.index - b.index;
      return compareIds(a.id, b.id);
    });
    layers[layerIndex] = entries.map((e) => e.id);
  };

  for (let s = 0; s < sweeps; s++) {
    if (s % 2 === 0) {
      // Down sweep: use predecessors from the previous layer.
      for (let r = 1; r < layers.length; r++) {
        reorderLayer(r, preds, layers[r - 1]);
      }
    } else {
      // Up sweep: use successors from the next layer.
      for (let r = layers.length - 2; r >= 0; r--) {
        reorderLayer(r, succs, layers[r + 1]);
      }
    }
    const c = countCrossings(layers, dag, rank);
    if (c < bestCross) {
      bestCross = c;
      best = layers.map((l) => [...l]);
    }
  }
  for (let r = 0; r < layers.length; r++) layers[r] = best[r];
}

interface AxisDimensions {
  /** Size along the rank axis. */
  rankSize: (id: string) => number;
  /** Size along the cross axis. */
  crossSize: (id: string) => number;
}

function assignCoordinates(
  state: OrderingState,
  dag: LayoutEdge[],
  nodeById: Map<string, LayoutNode>,
  opts: Required<LayoutOptions>,
  iterPasses: number,
): { cross: Map<string, number>; rankStart: Map<number, number> } {
  const { layers, rank } = state;
  const nodes = [...nodeById.values()];
  const horizontalRanks = opts.rankdir === 'LR' || opts.rankdir === 'RL';
  const dims: AxisDimensions = horizontalRanks
    ? { rankSize: (id) => nodeById.get(id)!.width, crossSize: (id) => nodeById.get(id)!.height }
    : { rankSize: (id) => nodeById.get(id)!.height, crossSize: (id) => nodeById.get(id)!.width };

  const preds = new Map<string, string[]>();
  const succs = new Map<string, string[]>();
  for (const layer of layers) {
    for (const id of layer) {
      preds.set(id, []);
      succs.set(id, []);
    }
  }
  for (const e of dag) {
    if ((rank.get(e.to) ?? 0) === (rank.get(e.from) ?? 0) + 1) {
      succs.get(e.from)!.push(e.to);
      preds.get(e.to)!.push(e.from);
    }
  }

  // Initial placement: pack each rank centered at 0.
  const centers = new Map<string, number>();
  for (const layer of layers) {
    let cursor = 0;
    const positions: number[] = [];
    for (const id of layer) {
      const half = dims.crossSize(id) / 2;
      positions.push(cursor + half);
      cursor += dims.crossSize(id) + opts.nodesep;
    }
    cursor -= opts.nodesep;
    const shift = cursor / 2;
    layer.forEach((id, i) => centers.set(id, positions[i] - shift));
  }

  const edgeLength = (): number => {
    let sum = 0;
    for (const e of dag) {
      const a = centers.get(e.from) ?? 0;
      const b = centers.get(e.to) ?? 0;
      sum += Math.abs(a - b);
    }
    return sum;
  };

  const packLayer = (layer: string[], targets: Map<string, number>): void => {
    // Left-to-right push to satisfy spacing around per-node targets.
    let prevCenter = -Infinity;
    let prevHalf = 0;
    const placed: number[] = [];
    for (const id of layer) {
      const half = dims.crossSize(id) / 2;
      const target = targets.get(id) ?? centers.get(id) ?? 0;
      let c = target;
      if (prevCenter !== -Infinity) {
        const minCenter = prevCenter + prevHalf + opts.nodesep + half;
        if (c < minCenter) c = minCenter;
      }
      placed.push(c);
      prevCenter = c;
      prevHalf = half;
    }
    // Center the layer around the mean of its targets to avoid drift.
    if (layer.length > 0) {
      let deltaSum = 0;
      layer.forEach((id, i) => {
        deltaSum += (targets.get(id) ?? placed[i]) - placed[i];
      });
      const delta = deltaSum / layer.length;
      layer.forEach((id, i) => centers.set(id, placed[i] + delta));
    }
  };

  let bestCenters = new Map(centers);
  let bestLength = edgeLength();

  for (let pass = 0; pass < iterPasses; pass++) {
    const down = pass % 2 === 0;
    const order = down
      ? Array.from({ length: layers.length }, (_, i) => i)
      : Array.from({ length: layers.length }, (_, i) => layers.length - 1 - i);
    for (const r of order) {
      const layer = layers[r];
      const targets = new Map<string, number>();
      for (const id of layer) {
        const neighbors = down ? preds.get(id) ?? [] : succs.get(id) ?? [];
        const located = neighbors.filter((n) => centers.has(n));
        if (located.length === 0) {
          targets.set(id, centers.get(id) ?? 0);
        } else {
          const avg = located.reduce((sum, n) => sum + (centers.get(n) ?? 0), 0) / located.length;
          const med = median(located.map((n) => centers.get(n) ?? 0));
          targets.set(id, (avg + med) / 2);
        }
      }
      packLayer(layer, targets);
    }
    const len = edgeLength();
    if (len < bestLength) {
      bestLength = len;
      bestCenters = new Map(centers);
    }
  }
  for (const [id, c] of bestCenters) centers.set(id, c);

  // Normalize cross coordinates so the top-left cross edge sits at margin.
  let minCross = Infinity;
  for (const n of nodes) {
    const c = centers.get(n.id) ?? 0;
    minCross = Math.min(minCross, c - dims.crossSize(n.id) / 2);
  }
  const cross: Map<string, number> = new Map();
  for (const n of nodes) {
    const c = centers.get(n.id) ?? 0;
    cross.set(n.id, c - dims.crossSize(n.id) / 2 - minCross + opts.margin);
  }

  // Rank axis positions.
  const layerThickness: number[] = layers.map((layer) => {
    let t = 0;
    for (const id of layer) t = Math.max(t, dims.rankSize(id));
    return t;
  });
  const layerCenter: number[] = [];
  let cursor = opts.margin;
  for (let r = 0; r < layers.length; r++) {
    layerCenter[r] = cursor + layerThickness[r] / 2;
    cursor += layerThickness[r] + opts.ranksep;
  }
  const totalRankExtent = Math.max(0, cursor - opts.ranksep - opts.margin);

  const rankStart: Map<number, number> = new Map();
  for (let r = 0; r < layers.length; r++) {
    // Flip position along the rank axis for RL/BT.
    let start = layerCenter[r] - layerThickness[r] / 2;
    if (opts.rankdir === 'RL' || opts.rankdir === 'BT') {
      start = opts.margin + totalRankExtent - (layerCenter[r] - opts.margin) - layerThickness[r] / 2;
    }
    rankStart.set(r, start);
  }
  return { cross, rankStart };
}

/**
 * Compute deterministic node positions for a graph document.
 * Positions returned are top-left corners in world coordinates.
 */
export function layoutGraph(doc: GraphDocument, options: LayoutOptions = {}): LayoutResult {
  const opts = resolveOptions(options);
  const positions = new Map<string, Point>();
  const ranks = new Map<string, number>();
  if (doc.nodes.length === 0) {
    return {
      positions,
      ranks,
      layers: [],
      width: 0,
      height: 0,
      reversedEdgeIds: [],
      totalEdgeLength: 0,
    };
  }

  const layoutNodes: LayoutNode[] = doc.nodes.map((node: ModelNode) => {
    const size = getNodeSize(node);
    return { id: node.id, width: size.width, height: size.height, rank: 0 };
  });
  const nodeById = new Map(layoutNodes.map((n) => [n.id, n]));

  const { dag, reversed } = buildEdges(layoutNodes, doc.edges);
  const rank = longestPathRanks(layoutNodes, dag);
  tightenRanks(layoutNodes, dag, rank, 6);
  for (const n of layoutNodes) n.rank = rank.get(n.id) ?? 0;

  const state = buildLayers(layoutNodes, rank);
  reduceCrossings(state, dag, opts.sweeps);
  const { cross, rankStart } = assignCoordinates(state, dag, nodeById, opts, opts.passes);

  const horizontalRanks = opts.rankdir === 'LR' || opts.rankdir === 'RL';
  const crossIsY = horizontalRanks;
  let maxX = 0;
  let maxY = 0;
  let totalEdgeLength = 0;

  for (const n of layoutNodes) {
    const r = n.rank;
    const c = cross.get(n.id) ?? opts.margin;
    let x: number;
    let y: number;
    if (crossIsY) {
      x = rankStart.get(r) ?? opts.margin;
      y = c;
    } else {
      x = c;
      y = rankStart.get(r) ?? opts.margin;
    }
    // Clamp tiny floating point drift for deterministic integers.
    x = Math.round(x * 100) / 100;
    y = Math.round(y * 100) / 100;
    positions.set(n.id, { x, y });
    ranks.set(n.id, r);
    maxX = Math.max(maxX, x + n.width);
    maxY = Math.max(maxY, y + n.height);
  }

  // Edge length objective: cross-axis delta plus rank-axis gap.
  for (const e of dag) {
    const a = positions.get(e.from);
    const b = positions.get(e.to);
    if (!a || !b) continue;
    totalEdgeLength += Math.abs(a.x - b.x) + Math.abs(a.y - b.y);
  }
  totalEdgeLength = Math.round(totalEdgeLength * 100) / 100;

  const layers = state.layers.map((layer) => [...layer]);
  return {
    positions,
    ranks,
    layers,
    width: Math.round((maxX + opts.margin) * 100) / 100,
    height: Math.round((maxY + opts.margin) * 100) / 100,
    reversedEdgeIds: [...reversed].sort(compareIds),
    totalEdgeLength,
  };
}

/** Convenience wrapper: document -> positioned document (pure). */
export function layoutDocument(doc: GraphDocument, options: LayoutOptions = {}): GraphDocument {
  const result = layoutGraph(doc, options);
  return {
    ...doc,
    nodes: doc.nodes.map((n) => {
      const p = result.positions.get(n.id);
      return p && (p.x !== n.x || p.y !== n.y) ? { ...n, x: p.x, y: p.y } : n;
    }),
  };
}

export interface LayerSummary {
  rank: number;
  nodeIds: string[];
  nodeCount: number;
}

/** Inspect rank assignment without full coordinate work (useful for tests). */
export function rankSummary(doc: GraphDocument, options: LayoutOptions = {}): LayerSummary[] {
  const result = layoutGraph(doc, options);
  return result.layers.map((nodeIds, rank) => ({
    rank,
    nodeIds,
    nodeCount: nodeIds.length,
  }));
}

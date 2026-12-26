/**
 * Observable training run store.
 *
 * Holds all runs, metric series, checkpoints, and selection state. When no
 * compiler bridge (A19) is attached it serves deterministic, clearly labelled
 * demo runs so the dashboard is fully usable offline. Bridge messages arrive
 * via window CustomEvents (`qwan:bridge:message`) and commands are broadcast
 * on `qwan:train:command`.
 */

import {
  CheckpointInfo,
  isRunStatus,
  LossSeries,
  MetricKind,
  MetricPoint,
  RunStatus,
  SplitName,
  TrainBridgeEvent,
  TrainCommand,
  TrainConfig,
  TrainRunState,
  TrainStoreState,
} from '../types';
import { clamp, gaussian, makeRng } from '../util';

const METRIC_KIND_TO_LABEL: Record<MetricKind, string> = {
  loss: 'Loss',
  lr: 'Learning rate',
  grad_norm: 'Grad norm',
  tokens_per_sec: 'Tokens / s',
  accuracy: 'Accuracy',
  custom: 'Metric',
};

const SERIES_COLORS: Record<string, string> = {
  'loss:train': '#57e3c2',
  'loss:val': '#f6be5c',
  lr: '#62b6ff',
  grad_norm: '#b49cff',
  tokens_per_sec: '#ff9e64',
  accuracy: '#47df9a',
};

export function baseConfig(overrides: Partial<TrainConfig> = {}): TrainConfig {
  return {
    model: 'qwan-tiny',
    dataset: 'qwan-corpus-v2',
    optimizer: 'adamw',
    learningRate: 3e-3,
    minLearningRate: 1e-4,
    batchSize: 32,
    seqLen: 512,
    totalSteps: 2000,
    totalEpochs: 4,
    warmupSteps: 100,
    weightDecay: 0.01,
    gradClip: 1.0,
    seed: 1337,
    precision: 'f32',
    lora: null,
    ...overrides,
  };
}

export function emptySummary(): TrainRunState['summary'] {
  return {
    currentStep: 0,
    totalSteps: 0,
    epoch: 0,
    totalEpochs: 0,
    loss: null,
    bestLoss: null,
    bestStep: null,
    learningRate: null,
    gradNorm: null,
    tokensPerSec: null,
    tokensSeen: 0,
    elapsedMs: 0,
    etaMs: null,
    progress: 0,
  };
}

export function seriesColor(kind: MetricKind, split?: SplitName): string {
  const key = split ? `${kind}:${split}` : kind;
  return SERIES_COLORS[key] ?? SERIES_COLORS[kind] ?? '#57e3c2';
}

function makeSeries(id: string, label: string, kind: MetricKind, split?: SplitName, color?: string): LossSeries {
  return { id, label, kind, split, color: color ?? seriesColor(kind, split), points: [] };
}

export function createDefaultSeries(runId: string): LossSeries[] {
  return [
    makeSeries(`${runId}:loss:train`, 'Train loss', 'loss', 'train', SERIES_COLORS['loss:train']),
    makeSeries(`${runId}:loss:val`, 'Validation loss', 'loss', 'val', SERIES_COLORS['loss:val']),
    makeSeries(`${runId}:lr`, 'Learning rate', 'lr', undefined, SERIES_COLORS.lr),
    makeSeries(`${runId}:grad_norm`, 'Grad norm', 'grad_norm', undefined, SERIES_COLORS.grad_norm),
  ];
}

/** LR schedule shared by demo generator and controls preview. */
export function lrAtStep(config: Pick<TrainConfig, 'learningRate' | 'minLearningRate' | 'warmupSteps' | 'totalSteps'>, step: number): number {
  const { learningRate, minLearningRate, warmupSteps, totalSteps } = config;
  if (step <= 0) return warmupSteps > 0 ? 0 : learningRate;
  if (warmupSteps > 0 && step < warmupSteps) {
    return (learningRate * step) / warmupSteps;
  }
  const decaySteps = Math.max(1, totalSteps - warmupSteps);
  const t = clamp((step - warmupSteps) / decaySteps, 0, 1);
  const cosine = 0.5 * (1 + Math.cos(Math.PI * t));
  return minLearningRate + (learningRate - minLearningRate) * cosine;
}

export function recomputeSummary(run: TrainRunState): void {
  const summary = run.summary;
  const trainLoss = run.series.find((s) => s.kind === 'loss' && (s.split ?? 'train') === 'train');
  const valLoss = run.series.find((s) => s.kind === 'loss' && s.split === 'val');
  const lrSeries = run.series.find((s) => s.kind === 'lr');
  const gradSeries = run.series.find((s) => s.kind === 'grad_norm');
  const tpsSeries = run.series.find((s) => s.kind === 'tokens_per_sec');

  const lastTrain = trainLoss?.points[trainLoss.points.length - 1];
  const lastLr = lrSeries?.points[lrSeries.points.length - 1];
  const lastGrad = gradSeries?.points[gradSeries.points.length - 1];
  const lastTps = tpsSeries?.points[tpsSeries.points.length - 1];

  summary.loss = lastTrain && Number.isFinite(lastTrain.value) ? lastTrain.value : null;
  summary.learningRate = lastLr ? lastLr.value : summary.learningRate;
  summary.gradNorm = lastGrad && Number.isFinite(lastGrad.value) ? lastGrad.value : null;
  summary.tokensPerSec = lastTps && Number.isFinite(lastTps.value) ? lastTps.value : summary.tokensPerSec;

  if (valLoss && valLoss.points.length > 0) {
    let best: MetricPoint | null = null;
    for (const p of valLoss.points) {
      if (!Number.isFinite(p.value)) continue;
      if (!best || p.value < best.value) best = p;
    }
    summary.bestLoss = best ? best.value : null;
    summary.bestStep = best ? best.step : null;
  }

  // Advance headline step/progress/epoch from the furthest loss point.
  if (lastTrain) {
    summary.currentStep = Math.max(summary.currentStep, lastTrain.step);
    summary.epoch = Math.max(summary.epoch, lastTrain.epoch);
  }
  if (run.config.totalSteps > 0) {
    summary.totalSteps = run.config.totalSteps;
    summary.progress = clamp((summary.currentStep / run.config.totalSteps) * 100, 0, 100);
  }
  summary.totalEpochs = run.config.totalEpochs;
  summary.tokensSeen = summary.currentStep * run.config.batchSize * run.config.seqLen;

  if (run.status === 'running' && summary.tokensPerSec && summary.tokensPerSec > 0) {
    const remainingTokens = Math.max(0, summary.totalSteps - summary.currentStep) * run.config.batchSize * run.config.seqLen;
    summary.etaMs = (remainingTokens / summary.tokensPerSec) * 1000;
  } else if (run.status === 'completed') {
    summary.etaMs = 0;
    summary.progress = 100;
  } else {
    summary.etaMs = null;
  }
  if (!run.sparkline.length && trainLoss) {
    run.sparkline = trainLoss.points.slice(-24).map((p) => p.value);
  }
}

function pushPoint(series: LossSeries, point: MetricPoint): void {
  const pts = series.points;
  const last = pts[pts.length - 1];
  if (last && point.step === last.step) {
    pts[pts.length - 1] = point;
    return;
  }
  if (!last || point.step > last.step) {
    pts.push(point);
  } else {
    let lo = 0;
    let hi = pts.length;
    while (lo < hi) {
      const mid = (lo + hi) >> 1;
      if (pts[mid].step < point.step) lo = mid + 1;
      else hi = mid;
    }
    if (pts[lo]?.step === point.step) pts[lo] = point;
    else pts.splice(lo, 0, point);
  }
}

// ---------------------------------------------------------------------------
// Deterministic demo generation
// ---------------------------------------------------------------------------

export interface DemoRunSpec {
  id: string;
  name: string;
  description: string;
  status: RunStatus;
  config: TrainConfig;
  seed: number;
  /** Step the run has reached (for paused/running snapshots). */
  atStep?: number;
  /** Inject a divergence near the end for failed runs. */
  failAtStep?: number;
}

interface DemoModel {
  floor: number;
  ceiling: number;
  decayStep: number;
  valGap: number;
  gradBase: number;
  tps: number;
  noise: number;
}

function demoModelFor(spec: DemoRunSpec): DemoModel {
  const isSmall = spec.config.model.includes('small');
  return {
    floor: isSmall ? 0.31 : 0.22,
    ceiling: isSmall ? 4.6 : 4.9,
    decayStep: spec.config.totalSteps * (isSmall ? 0.22 : 0.16),
    valGap: isSmall ? 0.05 : 0.08,
    gradBase: isSmall ? 1.35 : 1.15,
    tps: isSmall ? 18200 : 12400,
    noise: 0.015,
  };
}

function trueLoss(model: DemoModel, step: number, totalSteps: number): number {
  const decay = model.ceiling * Math.exp(-step / model.decayStep);
  const tail = 0.32 / (1 + step / Math.max(1, totalSteps * 0.18));
  return model.floor + decay + tail;
}

function evalPoint(spec: DemoRunSpec, model: DemoModel, rng: () => number, step: number, epoch: number): {
  train: number;
  val: number;
  lr: number;
  grad: number;
  tps: number;
} {
  const cfg = spec.config;
  const base = trueLoss(model, step, cfg.totalSteps);
  const jitter = gaussian(rng) * model.noise * (0.4 + base * 0.2);
  let train = Math.max(0.02, base + jitter);
  let val = Math.max(0.02, base + model.valGap + gaussian(rng) * model.noise * 0.9);
  let grad = Math.max(0.05, model.gradBase * (0.35 + 1.8 * Math.exp(-step / (cfg.totalSteps * 0.3))) + Math.abs(gaussian(rng)) * 0.35);
  // Occasional benign gradient spikes.
  if (rng() < 0.045) grad *= 1.7 + rng() * 1.2;
  const lr = lrAtStep(cfg, step);
  const tps = model.tps * (0.9 + rng() * 0.2) * (1 - 0.12 * (step / Math.max(1, cfg.totalSteps)));

  if (spec.failAtStep !== undefined && step >= spec.failAtStep) {
    const over = step - spec.failAtStep;
    train = over === 0 ? 9.4 : NaN;
    val = over === 0 ? 11.2 : NaN;
    grad = over === 0 ? 68.0 + rng() * 12 : NaN;
  }
  return { train, val, lr, grad, tps };
}

function makeDemoCheckpoint(
  spec: DemoRunSpec,
  model: DemoModel,
  step: number,
  kind: CheckpointInfo['kind'],
  trainLoss: number | null,
  valLoss: number | null,
  rng: () => number,
): CheckpointInfo {
  const cfg = spec.config;
  const epoch = Math.floor((step / Math.max(1, cfg.totalSteps)) * cfg.totalEpochs);
  const params = cfg.model.includes('small') ? 38_000_000 : 4_200_000;
  const bytes = Math.round(params * (cfg.precision === 'f32' ? 4 : 2) + 65536 + rng() * 8192);
  const createdAt = 1_764_000_000_000 + step * 1400;
  return {
    id: `${spec.id}-ckpt-${step}`,
    runId: spec.id,
    kind,
    step,
    epoch,
    trainLoss,
    valLoss,
    learningRate: lrAtStep(cfg, step),
    tokensSeen: step * cfg.batchSize * cfg.seqLen,
    sizeBytes: bytes,
    createdAt,
    path: `runs/${spec.id}/step-${String(step).padStart(6, '0')}.qbin`,
    blob: null,
    tags: kind === 'best' ? ['best-val'] : kind === 'final' ? ['final'] : [],
  };
}

export function generateDemoRun(spec: DemoRunSpec): TrainRunState {
  const cfg = spec.config;
  const model = demoModelFor(spec);
  const rng = makeRng(spec.seed);
  const series = createDefaultSeries(spec.id);
  const [lossTrain, lossVal, lrSeries, gradSeries] = series;
  const tpsSeries = makeSeries(`${spec.id}:tokens_per_sec`, 'Tokens / s', 'tokens_per_sec', undefined, SERIES_COLORS.tokens_per_sec);
  series.push(tpsSeries);

  const targetStep = spec.status === 'completed' ? cfg.totalSteps : spec.atStep ?? 0;
  const stride = Math.max(1, Math.round(targetStep / 140));
  let bestVal = Infinity;
  let bestStep = 0;
  const checkpoints: CheckpointInfo[] = [];
  let lastTrain: number | null = null;
  let lastVal: number | null = null;
  const startedAt = 1_764_000_000_000;

  const recordAt = (step: number, epoch: number, forceCheckpoint = false): void => {
    const p = evalPoint(spec, model, rng, step, epoch);
    const ts = startedAt + step * 1350;
    pushPoint(lossTrain, { step, epoch, value: p.train, timestamp: ts, split: 'train' });
    pushPoint(lossVal, { step, epoch, value: p.val, timestamp: ts, split: 'val' });
    pushPoint(lrSeries, { step, epoch, value: p.lr, timestamp: ts });
    pushPoint(gradSeries, { step, epoch, value: p.grad, timestamp: ts });
    pushPoint(tpsSeries, { step, epoch, value: p.tps, timestamp: ts });
    lastTrain = p.train;
    lastVal = p.val;
    if (Number.isFinite(p.val) && p.val < bestVal) {
      bestVal = p.val;
      bestStep = step;
    }
    if (forceCheckpoint) {
      const kind: CheckpointInfo['kind'] = step === cfg.totalSteps ? 'final' : step % Math.max(1, Math.round(cfg.totalSteps / 2)) === 0 ? 'epoch' : 'step';
      checkpoints.push(makeDemoCheckpoint(spec, model, step, kind, Number.isFinite(p.train) ? p.train : null, Number.isFinite(p.val) ? p.val : null, rng));
    }
  };

  const ckptEvery = Math.max(1, Math.round(cfg.totalSteps / 4));
  const failStep = spec.failAtStep;
  for (let step = 0; step <= targetStep; step += stride) {
    recordAt(step, Math.floor((step / Math.max(1, cfg.totalSteps)) * cfg.totalEpochs), false);
    // Checkpoint ticks are handled separately below for exact step alignment.
    if (failStep !== undefined && step > failStep) break;
  }
  // Ensure the final observed step is present even when stride doesn't divide it.
  if (targetStep > 0 && targetStep % stride !== 0) {
    recordAt(targetStep, Math.floor((targetStep / Math.max(1, cfg.totalSteps)) * cfg.totalEpochs), false);
  }

  const ckptSteps: number[] = [];
  if (spec.status === 'completed' || targetStep > 0) {
    for (let s = ckptEvery; s < Math.min(targetStep, cfg.totalSteps); s += ckptEvery) ckptSteps.push(s);
    if (bestStep > 0 && bestStep < targetStep && !ckptSteps.includes(bestStep)) {
      // Best-val checkpoint only materialises when a full evaluation ran.
      if (bestStep % Math.max(1, Math.round(ckptEvery / 4)) === 0) ckptSteps.push(bestStep);
    }
    if (spec.status === 'completed' || spec.status === 'stopped') ckptSteps.push(cfg.totalSteps);
    else if (targetStep > 0) ckptSteps.push(targetStep);
  }
  ckptSteps.sort((a, b) => a - b);
  for (const s of ckptSteps) {
    const p = evalPoint(spec, model, makeRng(spec.seed + s), s, Math.floor((s / Math.max(1, cfg.totalSteps)) * cfg.totalEpochs));
    const isBestStep = s === bestStep;
    const kind: CheckpointInfo['kind'] = s === cfg.totalSteps ? 'final' : isBestStep ? 'best' : 'epoch';
    const cp = makeDemoCheckpoint(spec, model, s, kind, Number.isFinite(p.train) ? p.train : null, Number.isFinite(p.val) ? p.val : null, makeRng(spec.seed + s * 7));
    checkpoints.push(cp);
  }
  // Keep only the most recent checkpoints, best, and final to keep the table readable.
  const sortedCkpts = checkpoints
    .filter((cp, i, arr) => arr.findIndex((c) => c.step === cp.step) === i)
    .sort((a, b) => a.step - b.step);
  const keep = new Set<CheckpointInfo>();
  for (const cp of sortedCkpts) if (cp.kind !== 'epoch') keep.add(cp);
  for (const cp of sortedCkpts.slice(-6)) keep.add(cp);
  const finalCheckpoints = sortedCkpts.filter((cp) => keep.has(cp));

  const failed = spec.status === 'failed';
  let error: string | null = null;
  if (failed) {
    const failStepActual = failStep ?? targetStep;
    error = `Gradient overflow at step ${failStepActual} (grad_norm > 68, loss became NaN). Try lowering LR or enabling gradient clipping.`;
  }

  const run: TrainRunState = {
    id: spec.id,
    name: spec.name,
    description: spec.description,
    status: spec.status,
    config: cfg,
    summary: {
      currentStep: targetStep,
      totalSteps: cfg.totalSteps,
      epoch: Math.floor((targetStep / Math.max(1, cfg.totalSteps)) * cfg.totalEpochs),
      totalEpochs: cfg.totalEpochs,
      loss: lastTrain !== null && Number.isFinite(lastTrain) ? lastTrain : null,
      bestLoss: Number.isFinite(bestVal) ? bestVal : null,
      bestStep: bestStep || null,
      learningRate: lrAtStep(cfg, targetStep),
      gradNorm: null,
      tokensPerSec: model.tps,
      tokensSeen: targetStep * cfg.batchSize * cfg.seqLen,
      elapsedMs: targetStep * 1350,
      etaMs: spec.status === 'completed' ? 0 : spec.status === 'running' ? (cfg.totalSteps - targetStep) * 1350 : null,
      progress: clamp((targetStep / Math.max(1, cfg.totalSteps)) * 100, 0, 100),
    },
    series,
    checkpoints: finalCheckpoints,
    selectedCheckpointId: finalCheckpoints.length ? finalCheckpoints[finalCheckpoints.length - 1].id : null,
    compareCheckpointIds: [],
    startedAt,
    updatedAt: startedAt + targetStep * 1350,
    error,
    isDemo: true,
    source: 'demo',
    sparkline: lossTrain.points.slice(-24).map((p) => p.value),
  };
  recomputeSummary(run);
  run.summary.gradNorm = gradSeries.points.length ? gradSeries.points[gradSeries.points.length - 1].value : null;
  run.summary.tokensPerSec = model.tps;
  return run;
}

export function defaultDemoRuns(): TrainRunState[] {
  const tinyConfig = baseConfig({
    model: 'qwan-tiny',
    learningRate: 3e-3,
    totalSteps: 1200,
    totalEpochs: 4,
    warmupSteps: 80,
    batchSize: 32,
    seqLen: 512,
  });
  const smallConfig = baseConfig({
    model: 'qwan-small',
    dataset: 'qwan-corpus-v2 + synth-qa',
    learningRate: 1.8e-3,
    totalSteps: 2400,
    totalEpochs: 6,
    warmupSteps: 160,
    batchSize: 48,
    seqLen: 1024,
    precision: 'bf16',
    lora: null,
    seed: 4242,
  });
  const sweepConfig = baseConfig({
    model: 'qwan-tiny',
    dataset: 'qwan-corpus-v2',
    learningRate: 1.2e-2,
    totalSteps: 900,
    totalEpochs: 3,
    warmupSteps: 40,
    batchSize: 32,
    seqLen: 512,
    seed: 9001,
  });
  return [
    generateDemoRun({
      id: 'demo-tiny-001',
      name: 'qwan-tiny · ternary-lm',
      description: 'Demo trace — ternary-weight tiny LM, cosine LR, 4 epochs.',
      status: 'completed',
      config: tinyConfig,
      seed: 1337,
    }),
    generateDemoRun({
      id: 'demo-small-002',
      name: 'qwan-small · dense-bf16',
      description: 'Demo trace — 38M dense baseline with bf16 activations (live simulation).',
      status: 'running',
      config: smallConfig,
      seed: 4242,
      atStep: 760,
    }),
    generateDemoRun({
      id: 'demo-sweep-003',
      name: 'qwan-tiny · lr-sweep-1.2e-2',
      description: 'Demo trace — intentionally high LR to showcase divergence diagnostics.',
      status: 'failed',
      config: sweepConfig,
      seed: 9001,
      atStep: 340,
      failAtStep: 330,
    }),
  ];
}

// ---------------------------------------------------------------------------
// Store
// ---------------------------------------------------------------------------

type Listener = (state: TrainStoreState, prev: TrainStoreState) => void;

export interface RunStoreOptions {
  /** Seed deterministic demo runs on construction (default true). */
  seedDemo?: boolean;
  /** Auto-start the demo simulation ticker (default false). */
  autoTick?: boolean;
  /** Demo ticker period in ms (default 900). */
  tickMs?: number;
  /** Attach window bridge listener automatically (default true in browser). */
  listenBridge?: boolean;
}

export class RunStore {
  private state: TrainStoreState;
  private listeners = new Set<Listener>();
  private demoRng = new Map<string, () => number>();
  private timer: ReturnType<typeof setInterval> | null = null;
  private tickMs: number;
  private bridgeAttached = false;
  private bridgeImportAttempted = false;
  private bridgeMessageHandler: ((ev: Event) => void) | null = null;
  private demoCounter = 4;

  constructor(options: RunStoreOptions = {}) {
    this.tickMs = options.tickMs ?? 900;
    const runs = options.seedDemo === false ? [] : defaultDemoRuns();
    this.state = {
      runs,
      selectedRunId: runs.length ? runs[0].id : null,
      demoMode: runs.some((r) => r.isDemo),
      bridgeConnected: false,
      notice: runs.length ? 'Showing deterministic demo runs — no training bridge detected.' : null,
      revision: 0,
    };
    for (const run of runs) {
      if (run.isDemo) this.demoRng.set(run.id, makeRng(0x51a7 + run.id.length * 97 + run.config.seed));
    }
    if (options.listenBridge !== false && typeof window !== 'undefined') {
      this.attachBridge();
    }
    if (options.autoTick) this.startTicker();
  }

  // -- subscription ---------------------------------------------------------

  subscribe(listener: Listener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  getState(): TrainStoreState {
    return this.state;
  }

  getRun(runId: string | null): TrainRunState | null {
    if (!runId) return null;
    return this.state.runs.find((r) => r.id === runId) ?? null;
  }

  getSelectedRun(): TrainRunState | null {
    return this.getRun(this.state.selectedRunId);
  }

  private emit(prev: TrainStoreState, notice?: string | null): void {
    const next: TrainStoreState = {
      ...this.state,
      notice: notice !== undefined ? notice : this.state.notice,
      revision: this.state.revision + 1,
    };
    this.state = next;
    for (const listener of [...this.listeners]) {
      try {
        listener(next, prev);
      } catch (err) {
        // One broken subscriber must not stop the store.
        console.error('[train] store listener failed', err);
      }
    }
  }

  /** Mutate state through an updater while keeping revision/notice semantics. */
  private update(mutator: (state: TrainStoreState) => void, notice?: string | null): void {
    const prev = this.state;
    mutator(this.state);
    this.emit(prev, notice);
  }

  dispose(): void {
    this.stopTicker();
    if (this.bridgeMessageHandler && typeof window !== 'undefined') {
      window.removeEventListener('qwan:bridge:message', this.bridgeMessageHandler);
      window.removeEventListener('qwan:train:event', this.bridgeMessageHandler);
    }
    this.bridgeMessageHandler = null;
    this.bridgeAttached = false;
    this.listeners.clear();
  }

  // -- selection ------------------------------------------------------------

  selectRun(runId: string): void {
    if (!this.getRun(runId) || this.state.selectedRunId === runId) return;
    this.update((s) => {
      s.selectedRunId = runId;
    });
  }

  selectCheckpoint(runId: string, checkpointId: string | null): void {
    const run = this.getRun(runId);
    if (!run) return;
    if (checkpointId !== null && !run.checkpoints.some((c) => c.id === checkpointId)) return;
    if (run.selectedCheckpointId === checkpointId) return;
    this.update((s) => {
      const r = s.runs.find((x) => x.id === runId);
      if (r) r.selectedCheckpointId = checkpointId;
    });
  }

  toggleCompareCheckpoint(runId: string, checkpointId: string): void {
    const run = this.getRun(runId);
    if (!run || !run.checkpoints.some((c) => c.id === checkpointId)) return;
    this.update((s) => {
      const r = s.runs.find((x) => x.id === runId);
      if (!r) return;
      const idx = r.compareCheckpointIds.indexOf(checkpointId);
      if (idx >= 0) r.compareCheckpointIds.splice(idx, 1);
      else {
        if (r.compareCheckpointIds.length >= 4) r.compareCheckpointIds.shift();
        r.compareCheckpointIds.push(checkpointId);
      }
    });
  }

  clearCompare(runId: string): void {
    const run = this.getRun(runId);
    if (!run || run.compareCheckpointIds.length === 0) return;
    this.update((s) => {
      const r = s.runs.find((x) => x.id === runId);
      if (r) r.compareCheckpointIds = [];
    });
  }

  setNotice(notice: string | null): void {
    if (this.state.notice === notice) return;
    this.update(() => undefined, notice);
  }

  // -- runs -----------------------------------------------------------------

  addRun(run: TrainRunState, select = true): void {
    this.update((s) => {
      const idx = s.runs.findIndex((r) => r.id === run.id);
      if (idx >= 0) s.runs[idx] = run;
      else s.runs.unshift(run);
      if (select) s.selectedRunId = run.id;
      if (!run.isDemo) s.demoMode = false;
    });
  }

  removeRun(runId: string): void {
    const run = this.getRun(runId);
    if (!run) return;
    this.update((s) => {
      s.runs = s.runs.filter((r) => r.id !== runId);
      if (s.selectedRunId === runId) s.selectedRunId = s.runs.length ? s.runs[0].id : null;
      s.demoMode = s.runs.length > 0 && s.runs.every((r) => r.isDemo);
    });
  }

  setRunStatus(runId: string, status: RunStatus, error: string | null = null): void {
    const run = this.getRun(runId);
    if (!run) return;
    this.update((s) => {
      const r = s.runs.find((x) => x.id === runId);
      if (!r) return;
      r.status = status;
      r.error = status === 'failed' ? error ?? r.error ?? 'Run failed' : null;
      r.updatedAt = Date.now();
      if (status === 'completed') {
        r.summary.progress = 100;
        r.summary.etaMs = 0;
      }
      recomputeSummary(r);
    });
  }

  // -- metrics --------------------------------------------------------------

  ingestMetric(runId: string, kind: MetricKind, point: MetricPoint & { label?: string }): void {
    const run = this.getRun(runId);
    if (!run) return;
    this.update((s) => {
      const r = s.runs.find((x) => x.id === runId);
      if (!r) return;
      const split = point.split ?? (kind === 'loss' ? 'train' : undefined);
      const label = point.label ?? (kind === 'loss' ? `${split === 'val' ? 'Validation' : 'Train'} loss` : METRIC_KIND_TO_LABEL[kind]);
      let series = r.series.find((sr) => sr.kind === kind && (sr.split ?? null) === (split ?? null) && sr.label === label);
      if (!series) {
        series = makeSeries(`${runId}:${kind}:${split ?? 'main'}:${label}`, label, kind, split, seriesColor(kind, split));
        r.series.push(series);
      }
      pushPoint(series, { ...point, split });
      if (kind === 'loss' && (split ?? 'train') === 'train') {
        r.sparkline.push(point.value);
        if (r.sparkline.length > 32) r.sparkline.splice(0, r.sparkline.length - 32);
      }
      r.updatedAt = point.timestamp ?? Date.now();
      r.summary.elapsedMs = Math.max(r.summary.elapsedMs, r.updatedAt - r.startedAt);
      recomputeSummary(r);
    });
  }

  ingestBatch(runId: string, kind: MetricKind, points: MetricPoint[]): void {
    const run = this.getRun(runId);
    if (!run) return;
    this.update((s) => {
      const r = s.runs.find((x) => x.id === runId);
      if (!r) return;
      for (const point of points) {
        const split = point.split ?? (kind === 'loss' ? 'train' : undefined);
        const label = kind === 'loss' ? `${split === 'val' ? 'Validation' : 'Train'} loss` : METRIC_KIND_TO_LABEL[kind];
        let series = r.series.find((sr) => sr.kind === kind && (sr.split ?? null) === (split ?? null) && sr.label === label);
        if (!series) {
          series = makeSeries(`${runId}:${kind}:${split ?? 'main'}:${label}`, label, kind, split, seriesColor(kind, split));
          r.series.push(series);
        }
        pushPoint(series, { ...point, split });
      }
      recomputeSummary(r);
    });
  }

  // -- checkpoints ----------------------------------------------------------

  addCheckpoint(checkpoint: CheckpointInfo): void {
    const run = this.getRun(checkpoint.runId);
    if (!run) return;
    this.update((s) => {
      const r = s.runs.find((x) => x.id === checkpoint.runId);
      if (!r) return;
      const idx = r.checkpoints.findIndex((c) => c.id === checkpoint.id);
      if (idx >= 0) r.checkpoints[idx] = checkpoint;
      else r.checkpoints.push(checkpoint);
      r.checkpoints.sort((a, b) => a.step - b.step);
      if (!r.selectedCheckpointId) r.selectedCheckpointId = checkpoint.id;
      r.updatedAt = Date.now();
    });
  }

  selectBestCheckpoint(runId: string): void {
    const run = this.getRun(runId);
    if (!run) return;
    const best = run.checkpoints.find((c) => c.kind === 'best') ?? run.checkpoints[run.checkpoints.length - 1];
    if (best) this.selectCheckpoint(runId, best.id);
  }

  /**
   * Build a downloadable representation of a checkpoint. Real checkpoints may
   * carry a Blob; demo checkpoints yield a deterministic JSON manifest named
   * like the logical .qbin path so the download flow is demonstrable.
   */
  buildCheckpointBlob(runId: string, checkpointId: string): Blob | null {
    const run = this.getRun(runId);
    const cp = run?.checkpoints.find((c) => c.id === checkpointId);
    if (!run || !cp) return null;
    if (cp.blob) return cp.blob;
    if (!cp.tags?.includes('demo-manifest') && !run.isDemo) return null;
    const manifest = {
      format: 'qwan-checkpoint-manifest-demo',
      note: 'Demo manifest only; not a loadable qbin binary.',
      run: run.id,
      checkpoint: cp.id,
      step: cp.step,
      epoch: cp.epoch,
      trainLoss: cp.trainLoss,
      valLoss: cp.valLoss,
      config: run.config,
      path: cp.path,
    };
    return new Blob([JSON.stringify(manifest, null, 2)], { type: 'application/json' });
  }

  // -- commands -------------------------------------------------------------

  /** Emit a command toward the bridge; falls back to local demo simulation. */
  sendCommand(command: TrainCommand): void {
    try {
      if (typeof window !== 'undefined') {
        window.dispatchEvent(new CustomEvent('qwan:train:command', { detail: command }));
        window.dispatchEvent(new CustomEvent('qwan:bridge:command', { detail: { channel: 'train', command } }));
      }
    } catch (err) {
      console.warn('[train] command dispatch failed', err);
    }
    void this.forwardToBridgeModule(command);

    // Local fallback so controls remain functional without a bridge.
    const run = this.getRun(command.runId);
    if (!run || !run.isDemo) {
      if (!run) return;
      if (command.type === 'loadCheckpoint') {
        const cp = run.checkpoints.find((c) => c.id === command.checkpointId);
        this.setNotice(cp ? `Requested load of ${cp.path} from bridge.` : 'Checkpoint not found.');
      }
      return;
    }
    switch (command.type) {
      case 'start':
        this.setRunStatus(run.id, 'running');
        this.startTicker();
        this.setNotice('Demo simulation running.');
        break;
      case 'pause':
        this.setRunStatus(run.id, 'paused');
        this.setNotice('Demo simulation paused.');
        break;
      case 'resume':
        this.setRunStatus(run.id, 'running');
        this.startTicker();
        this.setNotice('Demo simulation resumed.');
        break;
      case 'stop':
        this.setRunStatus(run.id, 'stopped');
        this.setNotice('Demo simulation stopped at current step.');
        break;
      case 'loadCheckpoint': {
        const cp = run.checkpoints.find((c) => c.id === command.checkpointId);
        if (cp) {
          // Loading a demo checkpoint rewinds the displayed trace to that step.
          this.rewindDemoRunTo(run.id, cp.step);
        }
        break;
      }
      default:
        break;
    }
  }

  startRun(runId: string): void {
    this.sendCommand({ type: 'start', runId });
  }
  pauseRun(runId: string): void {
    this.sendCommand({ type: 'pause', runId });
  }
  resumeRun(runId: string): void {
    this.sendCommand({ type: 'resume', runId });
  }
  stopRun(runId: string): void {
    this.sendCommand({ type: 'stop', runId });
  }
  loadCheckpoint(runId: string, checkpointId: string): void {
    this.sendCommand({ type: 'loadCheckpoint', runId, checkpointId });
  }

  /** Create a new deterministic demo run and select it. */
  createDemoRun(): string {
    const n = this.demoCounter++;
    const seed = 1000 + n * 37;
    const lr = [2.4e-3, 3.2e-3, 1.5e-3, 4.0e-3][n % 4];
    const config = baseConfig({
      model: n % 2 === 0 ? 'qwan-tiny' : 'qwan-small',
      dataset: 'qwan-corpus-v2',
      learningRate: lr,
      totalSteps: 1200 + (n % 3) * 300,
      totalEpochs: 4,
      warmupSteps: 80,
      batchSize: 32,
      seqLen: 512,
      seed,
      precision: n % 2 === 0 ? 'f32' : 'bf16',
    });
    const run = generateDemoRun({
      id: `demo-run-${String(n).padStart(3, '0')}`,
      name: `qwan-${n % 2 === 0 ? 'tiny' : 'small'} · demo-${String(n).padStart(2, '0')}`,
      description: `Demo trace #${n} — freshly queued with lr ${lr.toExponential(1)}.`,
      status: 'queued',
      config,
      seed,
      atStep: 0,
    });
    this.demoRng.set(run.id, makeRng(0x51a7 + seed));
    this.addRun(run, true);
    this.setNotice(`Created demo run ${run.name}. Press Start to simulate.`);
    return run.id;
  }

  // -- demo simulation ------------------------------------------------------

  startTicker(): void {
    if (this.timer !== null || typeof setInterval === 'undefined') return;
    this.timer = setInterval(() => this.tick(), this.tickMs);
  }

  stopTicker(): void {
    if (this.timer !== null) {
      clearInterval(this.timer);
      this.timer = null;
    }
  }

  /** Advance all running demo runs by one simulation tick. */
  tick(): void {
    const running = this.state.runs.filter((r) => r.isDemo && r.status === 'running');
    if (running.length === 0) {
      this.stopTicker();
      return;
    }
    this.update((s) => {
      for (const r of s.runs) {
        if (!r.isDemo || r.status !== 'running') continue;
        const cfg = r.config;
        const stride = Math.max(1, Math.round(cfg.totalSteps / 160));
        const nextStep = Math.min(cfg.totalSteps, r.summary.currentStep + stride);
        const model = demoModelFor({ id: r.id, name: r.name, description: r.description, status: r.status, config: cfg, seed: cfg.seed });
        const rng = this.demoRng.get(r.id) ?? makeRng(cfg.seed);
        this.demoRng.set(r.id, rng);
        const epoch = Math.floor((nextStep / Math.max(1, cfg.totalSteps)) * cfg.totalEpochs);
        const p = evalPoint({ id: r.id, name: r.name, description: r.description, status: r.status, config: cfg, seed: cfg.seed }, model, rng, nextStep, epoch);
        const ts = Date.now();
        const seriesFor = (kind: MetricKind, split?: SplitName, label?: string): LossSeries => {
          let sr = r.series.find((x) => x.kind === kind && (x.split ?? null) === (split ?? null));
          if (!sr) {
            sr = makeSeries(`${r.id}:${kind}:${split ?? 'main'}`, label ?? METRIC_KIND_TO_LABEL[kind], kind, split, seriesColor(kind, split));
            r.series.push(sr);
          }
          return sr;
        };
        pushPoint(seriesFor('loss', 'train', 'Train loss'), { step: nextStep, epoch, value: p.train, timestamp: ts, split: 'train' });
        pushPoint(seriesFor('loss', 'val', 'Validation loss'), { step: nextStep, epoch, value: p.val, timestamp: ts, split: 'val' });
        pushPoint(seriesFor('lr'), { step: nextStep, epoch, value: p.lr, timestamp: ts });
        pushPoint(seriesFor('grad_norm'), { step: nextStep, epoch, value: p.grad, timestamp: ts });
        pushPoint(seriesFor('tokens_per_sec'), { step: nextStep, epoch, value: p.tps, timestamp: ts });

        r.summary.currentStep = nextStep;
        r.summary.epoch = epoch;
        r.summary.tokensPerSec = p.tps;
        r.updatedAt = ts;
        r.summary.elapsedMs = Math.max(r.summary.elapsedMs, nextStep * 1350);
        r.sparkline.push(p.train);
        if (r.sparkline.length > 32) r.sparkline.splice(0, r.sparkline.length - 32);

        const ckptEvery = Math.max(1, Math.round(cfg.totalSteps / 4));
        const shouldCkpt = nextStep === cfg.totalSteps || nextStep % ckptEvery < stride;
        if (shouldCkpt) {
          const already = r.checkpoints.some((c) => c.step === nextStep);
          if (!already) {
            const cp = makeDemoCheckpoint(
              { id: r.id, name: r.name, description: r.description, status: r.status, config: cfg, seed: cfg.seed },
              model,
              nextStep,
              nextStep === cfg.totalSteps ? 'final' : 'epoch',
              Number.isFinite(p.train) ? p.train : null,
              Number.isFinite(p.val) ? p.val : null,
              rng,
            );
            r.checkpoints.push(cp);
            r.checkpoints.sort((a, b) => a.step - b.step);
            if (!r.selectedCheckpointId) r.selectedCheckpointId = cp.id;
          }
        }
        if (nextStep >= cfg.totalSteps) {
          r.status = 'completed';
          r.summary.progress = 100;
          r.summary.etaMs = 0;
          p.train = Number.isFinite(p.train) ? p.train : 0;
        }
        recomputeSummary(r);
        r.summary.gradNorm = Number.isFinite(p.grad) ? p.grad : null;
        r.summary.tokensPerSec = p.tps;
      }
    });
  }

  private rewindDemoRunTo(runId: string, step: number): void {
    const run = this.getRun(runId);
    if (!run) return;
    this.update((s) => {
      const r = s.runs.find((x) => x.id === runId);
      if (!r) return;
      r.status = 'paused';
      for (const sr of r.series) {
        sr.points = sr.points.filter((p) => p.step <= step);
      }
      r.checkpoints = r.checkpoints.filter((c) => c.step <= step);
      r.summary.currentStep = 0;
      r.summary.epoch = 0;
      r.sparkline = [];
      const train = r.series.find((sr) => sr.kind === 'loss' && (sr.split ?? 'train') === 'train');
      r.sparkline = train ? train.points.slice(-24).map((p) => p.value) : [];
      recomputeSummary(r);
      if (!r.checkpoints.some((c) => c.id === r.selectedCheckpointId)) {
        r.selectedCheckpointId = r.checkpoints.length ? r.checkpoints[r.checkpoints.length - 1].id : null;
      }
    }, `Rewound demo run to step ${step}.`);
  }

  // -- bridge ---------------------------------------------------------------

  attachBridge(): void {
    if (this.bridgeAttached || typeof window === 'undefined') return;
    this.bridgeAttached = true;
    this.bridgeMessageHandler = (ev: Event) => {
      const detail = (ev as CustomEvent).detail;
      if (!detail || typeof detail !== 'object') return;
      if (detail.channel && detail.channel !== 'train') return;
      if (detail.type && typeof detail.type === 'string') this.handleBridgeEvent(detail as TrainBridgeEvent);
    };
    window.addEventListener('qwan:bridge:message', this.bridgeMessageHandler);
    window.addEventListener('qwan:train:event', this.bridgeMessageHandler);
  }

  handleBridgeEvent(event: TrainBridgeEvent): void {
    if (!event || typeof event !== 'object') return;
    const now = event.timestamp ?? Date.now();
    const payload = event.payload as Record<string, unknown> | undefined;

    const markBridge = (): void => {
      this.state.bridgeConnected = true;
      this.state.demoMode = false;
    };

    switch (event.type) {
      case 'train.run': {
        const run = normalizeBridgeRun(payload, event.runId, now);
        if (!run) return;
        markBridge();
        this.addRun(run, true);
        this.setNotice(`Bridge attached — run "${run.name}" loaded.`);
        break;
      }
      case 'train.status': {
        const runId = event.runId ?? (payload?.runId as string | undefined);
        if (!runId || !payload) return;
        const status = payload.status;
        if (!isRunStatus(status)) return;
        let run = this.getRun(runId);
        if (!run) {
          run = normalizeBridgeRun({ id: runId, name: runId }, runId, now);
          if (!run) return;
          markBridge();
          this.addRun(run, true);
        }
        markBridge();
        this.setRunStatus(runId, status, typeof payload.error === 'string' ? payload.error : null);
        break;
      }
      case 'train.metric': {
        const runId = event.runId ?? (payload?.runId as string | undefined);
        if (!runId || !payload) return;
        let run = this.getRun(runId);
        if (!run) {
          run = normalizeBridgeRun({ id: runId, name: runId }, runId, now);
          if (!run) return;
          markBridge();
          this.addRun(run, true);
        }
        markBridge();
        const items = Array.isArray(payload.points) ? payload.points : [payload];
        for (const raw of items) {
          if (!raw || typeof raw !== 'object') continue;
          const p = raw as Record<string, unknown>;
          const kind = (p.kind ?? payload.kind ?? 'loss') as MetricKind;
          const step = typeof p.step === 'number' ? p.step : Number(p.step);
          const value = typeof p.value === 'number' ? p.value : Number(p.value);
          if (!Number.isFinite(step) || Number.isNaN(step)) continue;
          this.ingestMetric(runId, kind, {
            step,
            epoch: typeof p.epoch === 'number' ? p.epoch : typeof payload.epoch === 'number' ? payload.epoch : 0,
            value,
            timestamp: typeof p.timestamp === 'number' ? p.timestamp : now,
            split: typeof p.split === 'string' ? p.split : typeof payload.split === 'string' ? payload.split : undefined,
            label: typeof p.label === 'string' ? p.label : typeof payload.label === 'string' ? payload.label : undefined,
          } as MetricPoint & { label?: string });
        }
        break;
      }
      case 'train.checkpoint': {
        const runId = event.runId ?? (payload?.runId as string | undefined);
        if (!runId || !payload) return;
        let run = this.getRun(runId);
        if (!run) {
          run = normalizeBridgeRun({ id: runId, name: runId }, runId, now);
          if (!run) return;
          markBridge();
          this.addRun(run, true);
        }
        markBridge();
        const cp = normalizeBridgeCheckpoint(payload, runId, now);
        if (cp) this.addCheckpoint(cp);
        break;
      }
      case 'train.log': {
        const message = typeof payload?.message === 'string' ? payload.message : typeof payload === 'string' ? payload : null;
        if (message) {
          this.state.bridgeConnected = true;
          this.setNotice(message);
        }
        break;
      }
      default:
        break;
    }
  }

  private async forwardToBridgeModule(command: TrainCommand): Promise<void> {
    if (this.bridgeImportAttempted) {
      const bridge = getBridgeModule();
      if (bridge && typeof bridge.sendTrainCommand === 'function') {
        try {
          await bridge.sendTrainCommand(command);
        } catch (err) {
          console.warn('[train] bridge command failed', err);
        }
      }
      return;
    }
    this.bridgeImportAttempted = true;
    try {
      const url = new URL('../../../compiler-bridge/index.js', import.meta.url).href;
      const mod = await import(/* @vite-ignore */ url);
      if (mod) setBridgeModule(mod);
    } catch {
      // No bridge build present — local events/demo simulation remain active.
    }
    const bridge = getBridgeModule();
    if (bridge && typeof bridge.sendTrainCommand === 'function') {
      try {
        await bridge.sendTrainCommand(command);
      } catch (err) {
        console.warn('[train] bridge command failed', err);
      }
    }
  }
}

// Optional bridge module cache (kept module-scoped so multiple stores share it).
interface BridgeModuleLike {
  sendTrainCommand?: (command: TrainCommand) => unknown;
  subscribe?: (channel: string, cb: (event: TrainBridgeEvent) => void) => () => void;
}

let bridgeModule: BridgeModuleLike | null = null;

function setBridgeModule(mod: unknown): void {
  const candidate =
    (mod as { bridge?: BridgeModuleLike; default?: BridgeModuleLike } | null)?.bridge ??
    (mod as { default?: BridgeModuleLike } | null)?.default ??
    (mod as BridgeModuleLike | null);
  if (candidate && typeof candidate === 'object') {
    bridgeModule = candidate;
  }
}

function getBridgeModule(): BridgeModuleLike | null {
  return bridgeModule;
}

function normalizeBridgeRun(payload: Record<string, unknown> | undefined, runId: string | undefined, now: number): TrainRunState | null {
  if (!payload) return null;
  const id = (typeof payload.id === 'string' && payload.id) || runId || (typeof payload.runId === 'string' ? payload.runId : undefined);
  if (!id) return null;
  // Already a full TrainRunState-shaped object.
  if (payload.config && typeof payload.config === 'object' && payload.summary && typeof payload.summary === 'object') {
    const raw = payload as unknown as TrainRunState;
    const run: TrainRunState = {
      ...raw,
      id,
      name: raw.name ?? id,
      description: raw.description ?? 'Bridge run',
      status: isRunStatus(raw.status) ? raw.status : 'queued',
      config: baseConfig(raw.config ?? {}),
      summary: { ...emptySummary(), ...raw.summary },
      series: Array.isArray(raw.series) ? raw.series : createDefaultSeries(id),
      checkpoints: Array.isArray(raw.checkpoints) ? raw.checkpoints : [],
      selectedCheckpointId: raw.selectedCheckpointId ?? null,
      compareCheckpointIds: Array.isArray(raw.compareCheckpointIds) ? raw.compareCheckpointIds : [],
      startedAt: typeof raw.startedAt === 'number' ? raw.startedAt : now,
      updatedAt: typeof raw.updatedAt === 'number' ? raw.updatedAt : now,
      error: raw.error ?? null,
      isDemo: false,
      source: 'bridge',
      sparkline: Array.isArray(raw.sparkline) ? raw.sparkline : [],
    };
    recomputeSummary(run);
    return run;
  }
  const cfg = baseConfig((payload.config as Partial<TrainConfig> | undefined) ?? {});
  const run: TrainRunState = {
    id,
    name: typeof payload.name === 'string' ? payload.name : id,
    description: typeof payload.description === 'string' ? payload.description : 'Bridge run',
    status: isRunStatus(payload.status) ? payload.status : 'queued',
    config: cfg,
    summary: { ...emptySummary(), totalSteps: cfg.totalSteps, totalEpochs: cfg.totalEpochs },
    series: createDefaultSeries(id),
    checkpoints: [],
    selectedCheckpointId: null,
    compareCheckpointIds: [],
    startedAt: typeof payload.startedAt === 'number' ? payload.startedAt : now,
    updatedAt: now,
    error: typeof payload.error === 'string' ? payload.error : null,
    isDemo: false,
    source: 'bridge',
    sparkline: [],
  };
  return run;
}

function normalizeBridgeCheckpoint(payload: Record<string, unknown>, runId: string, now: number): CheckpointInfo | null {
  const step = typeof payload.step === 'number' ? payload.step : Number(payload.step);
  if (!Number.isFinite(step)) return null;
  const id = typeof payload.id === 'string' ? payload.id : `${runId}-ckpt-${step}`;
  const kindRaw = payload.kind;
  const kind: CheckpointInfo['kind'] = kindRaw === 'best' || kindRaw === 'final' || kindRaw === 'epoch' || kindRaw === 'step' ? kindRaw : 'step';
  return {
    id,
    runId,
    kind,
    step,
    epoch: typeof payload.epoch === 'number' ? payload.epoch : 0,
    trainLoss: typeof payload.trainLoss === 'number' ? payload.trainLoss : null,
    valLoss: typeof payload.valLoss === 'number' ? payload.valLoss : null,
    learningRate: typeof payload.learningRate === 'number' ? payload.learningRate : null,
    tokensSeen: typeof payload.tokensSeen === 'number' ? payload.tokensSeen : 0,
    sizeBytes: typeof payload.sizeBytes === 'number' ? payload.sizeBytes : 0,
    createdAt: typeof payload.createdAt === 'number' ? payload.createdAt : now,
    path: typeof payload.path === 'string' ? payload.path : `runs/${runId}/step-${String(step).padStart(6, '0')}.qbin`,
    blob: payload.blob instanceof Blob ? payload.blob : null,
    handle: typeof payload.handle === 'string' ? payload.handle : undefined,
    tags: Array.isArray(payload.tags) ? payload.tags.filter((t): t is string => typeof t === 'string') : [],
  };
}

/** Shared singleton used by the training view; created lazily. */
let sharedStore: RunStore | null = null;

export function getSharedRunStore(): RunStore {
  if (!sharedStore) {
    sharedStore = new RunStore({ seedDemo: true, listenBridge: true });
  }
  return sharedStore;
}

export function resetSharedRunStore(): void {
  if (sharedStore) sharedStore.dispose();
  sharedStore = null;
}

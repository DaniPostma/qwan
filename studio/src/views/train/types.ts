/**
 * QWAN Studio — Training dashboard types.
 *
 * Pure data contracts consumed by the run store, charts, and components.
 * Nothing here touches the DOM so the store can be unit-tested or driven by
 * a bridge (A19) without a browser.
 */

export type RunStatus = 'queued' | 'running' | 'paused' | 'completed' | 'failed' | 'stopped';

export const RUN_STATUSES: readonly RunStatus[] = [
  'queued',
  'running',
  'paused',
  'completed',
  'failed',
  'stopped',
] as const;

export function isRunStatus(value: unknown): value is RunStatus {
  return typeof value === 'string' && (RUN_STATUSES as readonly string[]).includes(value);
}

export function isTerminalStatus(status: RunStatus): boolean {
  return status === 'completed' || status === 'failed' || status === 'stopped';
}

export function isActiveStatus(status: RunStatus): boolean {
  return status === 'running' || status === 'paused' || status === 'queued';
}

/** Metric families rendered by the dashboard. */
export type MetricKind = 'loss' | 'lr' | 'grad_norm' | 'tokens_per_sec' | 'accuracy' | 'custom';

export const METRIC_KINDS: readonly MetricKind[] = [
  'loss',
  'lr',
  'grad_norm',
  'tokens_per_sec',
  'accuracy',
  'custom',
] as const;

export type SplitName = 'train' | 'val' | 'eval' | 'test' | string;

/** One scalar observation at a training step. */
export interface MetricPoint {
  /** Global optimizer step (>= 0). */
  step: number;
  epoch: number;
  /** Observed value. May be NaN if the run diverged; charts handle gaps. */
  value: number;
  /** Unix milliseconds when recorded (optional for imported traces). */
  timestamp?: number;
  /** Split this point belongs to (train/val/...). */
  split?: SplitName;
}

/** A named curve inside a run (e.g. "train loss", "val loss", "lr"). */
export interface LossSeries {
  /** Stable key unique within a run. */
  id: string;
  /** Human label shown in legends and tooltips. */
  label: string;
  kind: MetricKind;
  split?: SplitName;
  /** Accent color override (CSS color string). Otherwise chart palette picks. */
  color?: string;
  /** Sorted ascending by step. */
  points: MetricPoint[];
}

/** Lightweight per-run headline numbers derived from metrics. */
export interface RunSummary {
  currentStep: number;
  totalSteps: number;
  epoch: number;
  totalEpochs: number;
  /** Latest training loss, or null before the first point. */
  loss: number | null;
  /** Best (lowest) validation loss observed. */
  bestLoss: number | null;
  bestStep: number | null;
  learningRate: number | null;
  gradNorm: number | null;
  tokensPerSec: number | null;
  tokensSeen: number;
  /** Wall-clock elapsed training milliseconds. */
  elapsedMs: number;
  /** Estimated remaining milliseconds, or null if unknown. */
  etaMs: number | null;
  /** Percent complete 0..100. */
  progress: number;
}

/** Training hyperparameters shown in controls / checkpoint metadata. */
export interface TrainConfig {
  model: string;
  dataset: string;
  optimizer: string;
  learningRate: number;
  minLearningRate: number;
  batchSize: number;
  seqLen: number;
  totalSteps: number;
  totalEpochs: number;
  warmupSteps: number;
  weightDecay: number;
  gradClip: number;
  seed: number;
  precision: 'f32' | 'f16' | 'bf16' | string;
  lora?: { rank: number; alpha: number } | null;
}

export type CheckpointKind = 'step' | 'epoch' | 'best' | 'final';

/** A saved checkpoint for a run. */
export interface CheckpointInfo {
  id: string;
  runId: string;
  kind: CheckpointKind;
  step: number;
  epoch: number;
  trainLoss: number | null;
  valLoss: number | null;
  learningRate: number | null;
  tokensSeen: number;
  sizeBytes: number;
  createdAt: number;
  /** Logical export path, e.g. `runs/run-001/step-2000.qbin`. */
  path: string;
  /** Optional base64/file payload for demo downloads. */
  blob?: Blob | null;
  /** Optional bridge handle used by "load" to request a resume. */
  handle?: string;
  tags?: string[];
}

/** Complete state for a single training run. */
export interface TrainRunState {
  id: string;
  name: string;
  /** Short description / command line provenance. */
  description: string;
  status: RunStatus;
  config: TrainConfig;
  summary: RunSummary;
  series: LossSeries[];
  checkpoints: CheckpointInfo[];
  selectedCheckpointId: string | null;
  compareCheckpointIds: string[];
  startedAt: number;
  updatedAt: number;
  /** Last error message for failed runs. */
  error: string | null;
  /** True when produced by the local deterministic demo generator. */
  isDemo: boolean;
  /** Origin of the run: demo generator, live bridge, or imported trace. */
  source: 'demo' | 'bridge' | 'import';
  /** Rolling recent loss values for sparklines. */
  sparkline: number[];
}

/** Top-level store snapshot. */
export interface TrainStoreState {
  runs: TrainRunState[];
  selectedRunId: string | null;
  /** True when data came from the local demo generator (no bridge). */
  demoMode: boolean;
  /** True once a bridge explicitly reported availability. */
  bridgeConnected: boolean;
  /** Last user-facing status/notice. */
  notice: string | null;
  /** Incremented on every emitted change for cheap change detection. */
  revision: number;
}

/** Events accepted from an A19 bridge (window CustomEvent `qwan:bridge:message`). */
export interface TrainBridgeEvent {
  type: 'train.status' | 'train.metric' | 'train.checkpoint' | 'train.run' | 'train.log';
  runId?: string;
  payload?: unknown;
  source?: string;
  timestamp?: number;
}

/** Commands emitted by run controls toward a bridge. */
export type TrainCommand =
  | { type: 'start'; runId: string; config?: Partial<TrainConfig> }
  | { type: 'pause'; runId: string }
  | { type: 'resume'; runId: string }
  | { type: 'stop'; runId: string }
  | { type: 'loadCheckpoint'; runId: string; checkpointId: string }
  | { type: 'subscribe'; runId: string | null };

export const DEMO_BADGE = 'DEMO DATA';

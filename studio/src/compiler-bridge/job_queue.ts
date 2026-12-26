/**
 * QWAN Studio compiler bridge — deterministic build queue state machine.
 *
 * Pure logic: no DOM access, no timers of its own. All asynchronous work is
 * delegated to a CompileTransport. The queue owns ordering, concurrency,
 * cancellation, retry, logs, diagnostics, and optional localStorage
 * serialization (via an injected StorageLike).
 *
 * State transitions:
 *
 *   (new) --enqueue--> queued --start--> running --result--> ok
 *                                          |--error--> error      --retry--> queued
 *                                          |--cancel--> canceled  --retry--> queued
 *   queued --cancel--> canceled
 *   ok/error/canceled --clearCompleted--> (removed)
 */

import {
  BuildState,
  TERMINAL_BUILD_STATES,
  createCompileRequest,
  validateCompileRequest,
  validateDiagnostic,
  validateErrorMessage,
  validateResultMessage,
  type CompileErrorPayload,
  type CompileOptions,
  type CompileRequestMessage,
  type Diagnostic,
  type ProgressMessage,
  type ResultMessage,
  type ServerMessage,
} from './protocol.js';
import type { CompileOperation, CompileOutcome, CompileTransport, TransportLogEntry } from './transport.js';

export type LogLevel = 'debug' | 'info' | 'warning' | 'error';

export interface BuildJobLog {
  timestamp: number;
  level: LogLevel;
  message: string;
  source: 'queue' | 'transport';
}

/** Immutable-by-convention job record; replaced on every mutation. */
export interface BuildJob {
  id: string;
  request: CompileRequestMessage;
  state: BuildState;
  /** 0..1; monotonic while running. */
  progress: number;
  stage: string;
  stageMessage: string;
  createdAt: number;
  startedAt: number | null;
  finishedAt: number | null;
  attempts: number;
  diagnostics: Diagnostic[];
  logs: BuildJobLog[];
  result: ResultMessage | null;
  error: CompileErrorPayload | null;
  cancelReason: string | null;
  transportId: string;
  transportLabel: string;
  /** null until a result arrives; preview results are always true:false flagged. */
  preview: boolean | null;
}

export interface QueueSnapshot {
  readonly jobs: readonly BuildJob[];
  readonly runningCount: number;
  readonly queuedCount: number;
  readonly maxConcurrency: number;
  readonly version: number;
}

export type QueueEventType =
  | 'job-added'
  | 'job-state'
  | 'job-progress'
  | 'job-diagnostic'
  | 'job-log'
  | 'job-result'
  | 'job-error'
  | 'job-canceled'
  | 'job-retried'
  | 'job-removed'
  | 'jobs-cleared'
  | 'queue-restored'
  | 'queue-config'
  | 'queue-changed';

export interface QueueEvent {
  type: QueueEventType;
  jobId?: string;
}

export type QueueListener = (snapshot: QueueSnapshot, event: QueueEvent) => void;

export interface StorageLike {
  getItem(key: string): string | null;
  setItem(key: string, value: string): void;
  removeItem(key: string): void;
}

export interface BuildQueueOptions {
  /** Maximum number of simultaneously running jobs. Default 1. */
  maxConcurrency?: number;
  /** If true (default), enqueue/retry automatically start jobs when slots free. */
  autoStart?: boolean;
  idPrefix?: string;
  now?: () => number;
}

export interface EnqueueMeta {
  /** Explicit job id (must match [A-Za-z0-9_.:-]{1,128} and be unused). */
  jobId?: string;
  /** Transport override for this job; defaults to the queue transport. */
  transport?: CompileTransport;
}

export const QUEUE_STORAGE_KEY = 'qwan.compiler.queue.v1';

interface SerializedQueue {
  format: 'qwan-build-queue';
  version: 1;
  savedAt: number;
  maxConcurrency: number;
  jobs: BuildJob[];
}

const LOG_LEVELS: readonly LogLevel[] = ['debug', 'info', 'warning', 'error'];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isTerminal(state: BuildState): boolean {
  return TERMINAL_BUILD_STATES.includes(state);
}

function clampProgress(value: number): number {
  if (!Number.isFinite(value)) return 0;
  return Math.max(0, Math.min(1, value));
}

function diagnosticKey(diag: Diagnostic): string {
  return [
    diag.severity,
    diag.code,
    diag.message,
    diag.file ?? '',
    diag.line ?? '',
    diag.column ?? '',
  ].join('\u0000');
}

function appendUniqueDiagnostics(existing: Diagnostic[], incoming: readonly Diagnostic[]): Diagnostic[] {
  if (incoming.length === 0) return existing;
  const seen = new Set(existing.map(diagnosticKey));
  const next = existing.slice();
  for (const diag of incoming) {
    const key = diagnosticKey(diag);
    if (seen.has(key)) continue;
    seen.add(key);
    next.push(diag);
  }
  return next;
}

export class BuildQueue {
  private transport: CompileTransport;
  private readonly listeners = new Set<QueueListener>();
  private jobs: BuildJob[] = [];
  private readonly jobTransports = new Map<string, CompileTransport>();
  private readonly operations = new Map<string, { operation: CompileOperation; token: number }>();
  private tokenCounter = 0;
  private idCounter = 0;
  private version = 0;
  private snapshot: QueueSnapshot;
  private maxConcurrency: number;
  private autoStart: boolean;
  private readonly idPrefix: string;
  private readonly now: () => number;
  private disposed = false;
  private readonly onOutcomeSettled: (jobId: string, token: number, outcome: CompileOutcome) => void;

  constructor(transport: CompileTransport, options: BuildQueueOptions = {}) {
    this.transport = transport;
    this.maxConcurrency = Math.max(1, Math.floor(options.maxConcurrency ?? 1));
    this.autoStart = options.autoStart !== false;
    this.idPrefix = options.idPrefix ?? 'job-';
    this.now = options.now ?? (() => Date.now());
    this.snapshot = {
      jobs: [],
      runningCount: 0,
      queuedCount: 0,
      maxConcurrency: this.maxConcurrency,
      version: 0,
    };
    this.onOutcomeSettled = (jobId, token, outcome) => this.handleOutcome(jobId, token, outcome);
  }

  // --- Introspection -------------------------------------------------------

  getSnapshot(): QueueSnapshot {
    return this.snapshot;
  }

  getJobs(): readonly BuildJob[] {
    return this.snapshot.jobs;
  }

  getJob(jobId: string): BuildJob | undefined {
    return this.jobs.find((job) => job.id === jobId);
  }

  getTransport(): CompileTransport {
    return this.transport;
  }

  getMaxConcurrency(): number {
    return this.maxConcurrency;
  }

  isAutoStart(): boolean {
    return this.autoStart;
  }

  subscribe(listener: QueueListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }

  // --- Configuration -------------------------------------------------------

  setMaxConcurrency(value: number): void {
    const next = Math.max(1, Math.floor(value));
    if (next === this.maxConcurrency) return;
    this.maxConcurrency = next;
    this.notify('queue-config');
    if (this.autoStart) this.pump();
  }

  setAutoStart(enabled: boolean): void {
    this.autoStart = enabled;
    this.notify('queue-config');
    if (enabled) this.pump();
  }

  /**
   * Switch the default transport. Running jobs keep their original transport;
   * returns false if any job is currently running.
   */
  setTransport(transport: CompileTransport): boolean {
    if (this.runningCount() > 0) return false;
    this.transport = transport;
    this.notify('queue-config');
    return true;
  }

  // --- State machine transitions ------------------------------------------

  enqueue(specSource: string, options: CompileOptions, meta: EnqueueMeta = {}): BuildJob {
    this.assertNotDisposed();
    const transport = meta.transport ?? this.transport;
    const jobId = this.allocateJobId(meta.jobId);
    const request = createCompileRequest(jobId, specSource, options, Math.floor(this.now() / 1000));
    const validation = validateCompileRequest(request);
    if (!validation.ok) {
      throw new Error(`Invalid compile request: ${validation.errors.join('; ')}`);
    }
    const timestamp = this.now();
    const job: BuildJob = {
      id: jobId,
      request: validation.value,
      state: BuildState.Queued,
      progress: 0,
      stage: 'queued',
      stageMessage: 'Waiting for a free build slot',
      createdAt: timestamp,
      startedAt: null,
      finishedAt: null,
      attempts: 0,
      diagnostics: [],
      logs: [
        {
          timestamp,
          level: 'info',
          message: `Queued ${options.modelName} (${options.quantization}, align ${options.alignment}) via ${transport.label}.`,
          source: 'queue',
        },
      ],
      result: null,
      error: null,
      cancelReason: null,
      transportId: transport.id,
      transportLabel: transport.label,
      preview: null,
    };
    this.jobs.push(job);
    this.jobTransports.set(jobId, transport);
    this.notify('job-added', jobId);
    if (this.autoStart) this.pump();
    return this.getJob(jobId) ?? job;
  }

  /** Start a specific queued job if a concurrency slot is free. */
  start(jobId: string): boolean {
    if (this.disposed) return false;
    const job = this.getJob(jobId);
    if (!job || job.state !== BuildState.Queued) return false;
    if (this.runningCount() >= this.maxConcurrency) return false;
    this.startJob(job);
    return true;
  }

  /** Start as many queued jobs as free slots allow. Returns started job ids. */
  pump(): string[] {
    if (this.disposed) return [];
    const started: string[] = [];
    while (this.runningCount() < this.maxConcurrency) {
      const next = this.jobs.find((job) => job.state === BuildState.Queued);
      if (!next) break;
      this.startJob(next);
      started.push(next.id);
    }
    return started;
  }

  /** Update progress for a running job (also used by transport handlers). */
  reportProgress(
    jobId: string,
    update: Pick<ProgressMessage, 'stage' | 'progress'> & { message?: string },
  ): boolean {
    const job = this.getJob(jobId);
    if (!job || job.state !== BuildState.Running) return false;
    const next = this.patchJob(jobId, {
      stage: update.stage,
      progress: Math.max(job.progress, clampProgress(update.progress)),
      stageMessage: update.message ?? '',
    });
    if (next) this.notify('job-progress', jobId);
    return next !== undefined;
  }

  /** Append a diagnostic to a job (public for manual/external feeds). */
  addDiagnostic(jobId: string, diagnostic: Diagnostic): boolean {
    const job = this.getJob(jobId);
    if (!job) return false;
    if (isTerminal(job.state) && job.state !== BuildState.Ok) {
      // Allow diagnostics on completed jobs for inspection, but never duplicate.
    }
    const validation = validateDiagnostic(diagnostic);
    if (!validation.ok) return false;
    const nextDiagnostics = appendUniqueDiagnostics(job.diagnostics, [validation.value]);
    if (nextDiagnostics.length === job.diagnostics.length) return false;
    if (!this.patchJob(jobId, { diagnostics: nextDiagnostics })) return false;
    this.notify('job-diagnostic', jobId);
    return true;
  }

  addLog(jobId: string, level: LogLevel, message: string, source: 'queue' | 'transport' = 'queue'): boolean {
    const job = this.getJob(jobId);
    if (!job) return false;
    const entry: BuildJobLog = {
      timestamp: this.now(),
      level,
      message,
      source,
    };
    const logs = job.logs.concat(entry);
    if (!this.patchJob(jobId, { logs })) return false;
    this.notify('job-log', jobId);
    return true;
  }

  cancel(jobId: string, reason = 'Canceled by user'): boolean {
    const job = this.getJob(jobId);
    if (!job) return false;
    if (job.state === BuildState.Queued) {
      const next = this.patchJob(jobId, {
        state: BuildState.Canceled,
        stage: 'cancel',
        stageMessage: reason,
        cancelReason: reason,
        finishedAt: this.now(),
        logs: job.logs.concat({
          timestamp: this.now(),
          level: 'warning',
          message: `Canceled before start: ${reason}`,
          source: 'queue',
        }),
      });
      if (!next) return false;
      this.notify('job-canceled', jobId);
      if (this.autoStart) this.pump();
      return true;
    }
    if (job.state === BuildState.Running) {
      this.tokenCounter += 1; // invalidate in-flight transport callbacks
      const active = this.operations.get(jobId);
      this.operations.delete(jobId);
      const next = this.patchJob(jobId, {
        state: BuildState.Canceled,
        stage: 'cancel',
        stageMessage: reason,
        cancelReason: reason,
        finishedAt: this.now(),
        logs: job.logs.concat({
          timestamp: this.now(),
          level: 'warning',
          message: `Cancel requested: ${reason}`,
          source: 'queue',
        }),
      });
      if (active) {
        try {
          active.operation.cancel(reason);
        } catch {
          // transport cancellation is best-effort
        }
      }
      if (!next) return false;
      this.notify('job-canceled', jobId);
      if (this.autoStart) this.pump();
      return true;
    }
    return false;
  }

  /** Retry a failed or canceled job by re-queueing the same request. */
  retry(jobId: string, transport?: CompileTransport): boolean {
    const job = this.getJob(jobId);
    if (!job) return false;
    if (job.state !== BuildState.Error && job.state !== BuildState.Canceled) return false;
    if (transport) this.jobTransports.set(jobId, transport);
    const activeTransport = this.jobTransports.get(jobId) ?? this.transport;
    const next = this.patchJob(jobId, {
      state: BuildState.Queued,
      progress: 0,
      stage: 'queued',
      stageMessage: 'Waiting for a free build slot',
      startedAt: null,
      finishedAt: null,
      diagnostics: [],
      result: null,
      error: null,
      cancelReason: null,
      preview: null,
      transportId: activeTransport.id,
      transportLabel: activeTransport.label,
      logs: job.logs.concat({
        timestamp: this.now(),
        level: 'info',
        message: `Retry queued via ${activeTransport.label} (next attempt ${job.attempts + 1}).`,
        source: 'queue',
      }),
    });
    if (!next) return false;
    this.notify('job-retried', jobId);
    if (this.autoStart) this.pump();
    return true;
  }

  /** Remove all terminal jobs (ok / error / canceled). Returns removed ids. */
  clearCompleted(): string[] {
    const removed: string[] = [];
    const kept: BuildJob[] = [];
    for (const job of this.jobs) {
      if (isTerminal(job.state)) {
        removed.push(job.id);
        this.jobTransports.delete(job.id);
      } else {
        kept.push(job);
      }
    }
    if (removed.length === 0) return removed;
    this.jobs = kept;
    for (const id of removed) this.notify('job-removed', id);
    this.notify('jobs-cleared');
    return removed;
  }

  runningCount(): number {
    let count = 0;
    for (const job of this.jobs) if (job.state === BuildState.Running) count += 1;
    return count;
  }

  queuedCount(): number {
    let count = 0;
    for (const job of this.jobs) if (job.state === BuildState.Queued) count += 1;
    return count;
  }

  /** Cancel every running job and prevent future callbacks. */
  dispose(): void {
    if (this.disposed) return;
    this.disposed = true;
    for (const [jobId, active] of Array.from(this.operations.entries())) {
      this.operations.delete(jobId);
      try {
        active.operation.cancel('Queue disposed');
      } catch {
        // best-effort
      }
      const job = this.getJob(jobId);
      if (job && job.state === BuildState.Running) {
        this.patchJob(jobId, {
          state: BuildState.Canceled,
          stage: 'cancel',
          stageMessage: 'Queue disposed',
          cancelReason: 'Queue disposed',
          finishedAt: this.now(),
        });
      }
    }
    this.listeners.clear();
  }

  // --- Internal scheduling / transport wiring -----------------------------

  private startJob(job: BuildJob): void {
    const transport = this.jobTransports.get(job.id) ?? this.transport;
    const startedAt = this.now();
    const updated = this.patchJob(job.id, {
      state: BuildState.Running,
      progress: 0,
      stage: 'preflight',
      stageMessage: 'Starting compile transport',
      startedAt,
      finishedAt: null,
      attempts: job.attempts + 1,
      error: null,
      result: null,
      cancelReason: null,
      preview: null,
      transportId: transport.id,
      transportLabel: transport.label,
      logs: job.logs.concat({
        timestamp: startedAt,
        level: 'info',
        message: `Attempt ${job.attempts + 1} started via ${transport.label}.`,
        source: 'queue',
      }),
    });
    if (!updated) return;
    this.tokenCounter += 1;
    const token = this.tokenCounter;
    this.notify('job-state', job.id);

    let operation: CompileOperation;
    try {
      operation = transport.compile(updated.request, {
        onProgress: (event) => this.handleTransportProgress(job.id, token, event),
        onDiagnostic: (diagnostic) => this.handleTransportDiagnostic(job.id, token, diagnostic),
        onLog: (entry) => this.handleTransportLog(job.id, token, entry),
      });
    } catch (error) {
      this.handleOutcome(job.id, token, {
        kind: 'error',
        error: {
          code: 'TRANSPORT_THROW',
          message: `Transport '${transport.id}' threw while starting: ${error instanceof Error ? error.message : String(error)}`,
          retryable: true,
        },
      });
      return;
    }
    this.operations.set(job.id, { operation, token });
    operation.promise.then(
      (outcome) => this.onOutcomeSettled(job.id, token, outcome),
      (error: unknown) =>
        this.onOutcomeSettled(job.id, token, {
          kind: 'error',
          error: {
            code: 'TRANSPORT_REJECTION',
            message: `Transport promise rejected: ${error instanceof Error ? error.message : String(error)}`,
            retryable: true,
          },
        }),
    );
  }

  private isActive(jobId: string, token: number): boolean {
    const active = this.operations.get(jobId);
    return active !== undefined && active.token === token;
  }

  private handleTransportProgress(jobId: string, token: number, event: ProgressMessage): void {
    if (!this.isActive(jobId, token)) return;
    this.reportProgress(jobId, event);
  }

  private handleTransportDiagnostic(jobId: string, token: number, diagnostic: Diagnostic): void {
    if (!this.isActive(jobId, token)) return;
    const job = this.getJob(jobId);
    if (!job || job.state !== BuildState.Running) return;
    const validation = validateDiagnostic(diagnostic);
    if (!validation.ok) return;
    const nextDiagnostics = appendUniqueDiagnostics(job.diagnostics, [validation.value]);
    if (nextDiagnostics.length === job.diagnostics.length) return;
    this.patchJob(jobId, { diagnostics: nextDiagnostics });
    this.notify('job-diagnostic', jobId);
  }

  private handleTransportLog(jobId: string, token: number, entry: TransportLogEntry): void {
    if (!this.isActive(jobId, token)) return;
    const job = this.getJob(jobId);
    if (!job || job.state !== BuildState.Running) return;
    const level: LogLevel = LOG_LEVELS.includes(entry.level) ? entry.level : 'info';
    const logs = job.logs.concat({
      timestamp: entry.timestamp ?? this.now(),
      level,
      message: entry.message,
      source: 'transport',
    });
    this.patchJob(jobId, { logs });
    this.notify('job-log', jobId);
  }

  private handleOutcome(jobId: string, token: number, outcome: CompileOutcome): void {
    if (this.disposed) return;
    if (!this.isActive(jobId, token)) return;
    this.operations.delete(jobId);
    const job = this.getJob(jobId);
    if (!job || job.state !== BuildState.Running) {
      if (this.autoStart) this.pump();
      return;
    }
    const finishedAt = this.now();
    if (outcome.kind === 'result') {
      const result = outcome.result;
      const diagnostics = appendUniqueDiagnostics(job.diagnostics, result.diagnostics ?? []);
      let logs = job.logs;
      if (result.logs && result.logs.length > 0) {
        for (const line of result.logs) {
          logs = logs.concat({
            timestamp: finishedAt,
            level: 'info',
            message: line,
            source: 'transport',
          });
        }
      }
      logs = logs.concat({
        timestamp: finishedAt,
        level: result.preview ? 'warning' : 'info',
        message: result.preview
          ? `Build completed (PREVIEW only): ${result.outputPath} (${result.size} bytes)`
          : `Build completed: ${result.outputPath} (${result.size} bytes)`,
        source: 'queue',
      });
      this.patchJob(jobId, {
        state: BuildState.Ok,
        progress: 1,
        stage: 'done',
        stageMessage: result.previewLabel ?? 'Build completed',
        finishedAt,
        diagnostics,
        logs,
        result,
        error: null,
        cancelReason: null,
        preview: result.preview,
      });
      this.notify('job-result', jobId);
      if (this.autoStart) this.pump();
      return;
    }
    if (outcome.kind === 'error') {
      const errorPayload = outcome.error;
      const diagnostics = appendUniqueDiagnostics(job.diagnostics, errorPayload.diagnostics ?? []);
      this.patchJob(jobId, {
        state: BuildState.Error,
        stage: 'error',
        stageMessage: errorPayload.message,
        finishedAt,
        diagnostics,
        logs: job.logs.concat({
          timestamp: finishedAt,
          level: 'error',
          message: `Build failed [${errorPayload.code}]: ${errorPayload.message}`,
          source: 'queue',
        }),
        result: null,
        error: errorPayload,
        cancelReason: null,
        preview: false,
      });
      this.notify('job-error', jobId);
      if (this.autoStart) this.pump();
      return;
    }
    // canceled
    const reason = outcome.reason ?? 'Canceled';
    this.patchJob(jobId, {
      state: BuildState.Canceled,
      stage: 'cancel',
      stageMessage: reason,
      finishedAt,
      cancelReason: reason,
      logs: job.logs.concat({
        timestamp: finishedAt,
        level: 'warning',
        message: `Canceled: ${reason}`,
        source: 'queue',
      }),
    });
    this.notify('job-canceled', jobId);
    if (this.autoStart) this.pump();
  }

  private patchJob(jobId: string, patch: Partial<BuildJob>): BuildJob | undefined {
    const index = this.jobs.findIndex((job) => job.id === jobId);
    if (index === -1) return undefined;
    const current = this.jobs[index];
    const next: BuildJob = { ...current, ...patch };
    this.jobs = this.jobs.slice();
    this.jobs[index] = next;
    return next;
  }

  private allocateJobId(explicit?: string): string {
    if (explicit !== undefined) {
      if (typeof explicit !== 'string' || !/^[A-Za-z0-9_.:-]{1,128}$/.test(explicit)) {
        throw new Error('Explicit jobId must match [A-Za-z0-9_.:-]{1,128}.');
      }
      if (this.getJob(explicit) || this.jobTransports.has(explicit)) {
        throw new Error(`Job id "${explicit}" is already in use.`);
      }
      const numeric = this.numericIdSuffix(explicit);
      if (numeric > this.idCounter) this.idCounter = numeric;
      return explicit;
    }
    let candidate = '';
    do {
      this.idCounter += 1;
      candidate = `${this.idPrefix}${String(this.idCounter).padStart(6, '0')}`;
    } while (this.getJob(candidate));
    return candidate;
  }

  private numericIdSuffix(id: string): number {
    const match = /(\d+)$/.exec(id);
    if (!match) return 0;
    const value = Number.parseInt(match[1], 10);
    return Number.isFinite(value) ? value : 0;
  }

  private assertNotDisposed(): void {
    if (this.disposed) throw new Error('BuildQueue has been disposed.');
  }

  private notify(type: QueueEventType, jobId?: string): void {
    this.version += 1;
    this.snapshot = {
      jobs: this.jobs.slice(),
      runningCount: this.runningCount(),
      queuedCount: this.queuedCount(),
      maxConcurrency: this.maxConcurrency,
      version: this.version,
    };
    const event: QueueEvent = jobId !== undefined ? { type, jobId } : { type };
    for (const listener of Array.from(this.listeners)) {
      try {
        listener(this.snapshot, event);
      } catch {
        // listener errors must not corrupt queue state
      }
    }
  }

  // --- Serialization / localStorage persistence ---------------------------

  toJSON(): SerializedQueue {
    return {
      format: 'qwan-build-queue',
      version: 1,
      savedAt: this.now(),
      maxConcurrency: this.maxConcurrency,
      jobs: this.jobs.map((job) => ({
        ...job,
        diagnostics: job.diagnostics.slice(),
        logs: job.logs.slice(),
        request: { ...job.request, options: { ...job.request.options } },
        result: job.result ? { ...job.result } : null,
        error: job.error ? { ...job.error } : null,
      })),
    };
  }

  serialize(): string {
    return JSON.stringify(this.toJSON());
  }

  /**
   * Replace queue contents with a serialized queue. In-flight running jobs are
   * demoted to canceled ("interrupted") so canvas reloads never silently resume
   * a native compile; queued jobs are restored as queued (not auto-started).
   * Returns the number of restored jobs.
   */
  loadSerialized(serialized: string | SerializedQueue): number {
    this.assertNotDisposed();
    let parsed: unknown;
    if (typeof serialized === 'string') {
      try {
        parsed = JSON.parse(serialized);
      } catch {
        return 0;
      }
    } else {
      parsed = serialized;
    }
    if (!isRecord(parsed) || parsed.format !== 'qwan-build-queue' || parsed.version !== 1) return 0;
    if (!Array.isArray(parsed.jobs)) return 0;
    if (typeof parsed.maxConcurrency === 'number' && Number.isFinite(parsed.maxConcurrency)) {
      this.maxConcurrency = Math.max(1, Math.floor(parsed.maxConcurrency));
    }

    // Stop existing in-flight work silently (listeners still get queue-restored).
    for (const active of Array.from(this.operations.values())) {
      try {
        active.operation.cancel('Queue restored');
      } catch {
        // ignore
      }
    }
    this.operations.clear();
    this.jobTransports.clear();
    const restored: BuildJob[] = [];
    const seen = new Set<string>();
    const savedNow = this.now();

    for (const raw of parsed.jobs) {
      if (!isRecord(raw)) continue;
      if (typeof raw.id !== 'string' || seen.has(raw.id)) continue;
      const requestValidation = validateCompileRequest(raw.request);
      if (!requestValidation.ok) continue;
      const request = requestValidation.value;
      if (request.jobId !== raw.id) continue;
      if (!this.idPrefix && raw.id.length === 0) continue;

      const state = typeof raw.state === 'string' && (Object.values(BuildState) as string[]).includes(raw.state)
        ? (raw.state as BuildState)
        : BuildState.Canceled;

      let diagnostics: Diagnostic[] = [];
      if (Array.isArray(raw.diagnostics)) {
        for (const entry of raw.diagnostics) {
          const check = validateDiagnostic(entry);
          if (check.ok) diagnostics = appendUniqueDiagnostics(diagnostics, [check.value]);
        }
      }

      const logs: BuildJobLog[] = [];
      if (Array.isArray(raw.logs)) {
        for (const entry of raw.logs) {
          if (!isRecord(entry)) continue;
          if (typeof entry.message !== 'string') continue;
          const level = typeof entry.level === 'string' && (LOG_LEVELS as string[]).includes(entry.level)
            ? (entry.level as LogLevel)
            : 'info';
          logs.push({
            timestamp: typeof entry.timestamp === 'number' && Number.isFinite(entry.timestamp) ? entry.timestamp : savedNow,
            level,
            message: entry.message,
            source: entry.source === 'transport' ? 'transport' : 'queue',
          });
        }
      }

      let result: ResultMessage | null = null;
      if (raw.result !== null && raw.result !== undefined) {
        const rv = validateResultMessage(raw.result);
        if (rv.ok && rv.value.jobId === raw.id) result = rv.value;
      }
      let error: CompileErrorPayload | null = null;
      if (isRecord(raw.error)) {
        const ev = validateErrorMessage({ type: 'error', jobId: raw.id, error: raw.error });
        if (ev.ok) error = ev.value.error;
      }

      let nextState: BuildState = state;
      let cancelReason = typeof raw.cancelReason === 'string' ? raw.cancelReason : null;
      let stage = typeof raw.stage === 'string' && raw.stage.length > 0 ? raw.stage : 'queued';
      let stageMessage = typeof raw.stageMessage === 'string' ? raw.stageMessage : '';
      let progress = typeof raw.progress === 'number' ? clampProgress(raw.progress) : 0;
      let finishedAt = typeof raw.finishedAt === 'number' && Number.isFinite(raw.finishedAt) ? raw.finishedAt : null;
      if (nextState === BuildState.Running) {
        nextState = BuildState.Canceled;
        cancelReason = 'Interrupted before the studio was reloaded';
        stage = 'cancel';
        stageMessage = cancelReason;
        finishedAt = finishedAt ?? savedNow;
        logs.push({ timestamp: savedNow, level: 'warning', message: cancelReason, source: 'queue' });
        result = null;
        error = null;
      } else if (nextState === BuildState.Queued) {
        stage = 'queued';
        stageMessage = 'Restored from local storage; click Start to resume';
        progress = 0;
      } else if (nextState === BuildState.Ok && result === null) {
        nextState = BuildState.Error;
        error = { code: 'RESTORE_MISSING_RESULT', message: 'Stored ok job had no valid result payload.', retryable: true };
      }

      const preview = nextState === BuildState.Ok ? (result ? result.preview : null) : null;
      const job: BuildJob = {
        id: raw.id,
        request,
        state: nextState,
        progress: nextState === BuildState.Ok ? 1 : progress,
        stage,
        stageMessage,
        createdAt: typeof raw.createdAt === 'number' && Number.isFinite(raw.createdAt) ? raw.createdAt : savedNow,
        startedAt: typeof raw.startedAt === 'number' && Number.isFinite(raw.startedAt) ? raw.startedAt : null,
        finishedAt,
        attempts: typeof raw.attempts === 'number' && Number.isFinite(raw.attempts) ? Math.max(0, Math.floor(raw.attempts)) : 0,
        diagnostics,
        logs,
        result,
        error,
        cancelReason,
        transportId: typeof raw.transportId === 'string' ? raw.transportId : this.transport.id,
        transportLabel: typeof raw.transportLabel === 'string' ? raw.transportLabel : this.transport.label,
        preview,
      };
      restored.push(job);
      seen.add(job.id);
      this.jobTransports.set(job.id, this.transport);
      const numeric = this.numericIdSuffix(job.id);
      if (numeric > this.idCounter) this.idCounter = numeric;
    }

    this.jobs = restored;
    this.notify('queue-restored');
    return restored.length;
  }

  /** Persist the queue to a StorageLike (e.g. window.localStorage). */
  saveToStorage(storage: StorageLike | null | undefined, key = QUEUE_STORAGE_KEY): boolean {
    if (!storage) return false;
    try {
      storage.setItem(key, this.serialize());
      return true;
    } catch {
      return false;
    }
  }

  /** Restore the queue from a StorageLike. Returns the number of restored jobs. */
  loadFromStorage(storage: StorageLike | null | undefined, key = QUEUE_STORAGE_KEY): number {
    if (!storage) return 0;
    let raw: string | null = null;
    try {
      raw = storage.getItem(key);
    } catch {
      return 0;
    }
    if (raw === null) return 0;
    return this.loadSerialized(raw);
  }
}

/** Helper to narrow a ServerMessage-like result for consumers. */
export function isPreviewJob(job: BuildJob): boolean {
  return job.preview === true || (job.result !== null && job.result.preview === true);
}

/** Human-readable state label for UI badges. */
export function buildStateLabel(state: BuildState): string {
  switch (state) {
    case BuildState.Queued:
      return 'Queued';
    case BuildState.Running:
      return 'Running';
    case BuildState.Ok:
      return 'OK';
    case BuildState.Error:
      return 'Error';
    case BuildState.Canceled:
      return 'Canceled';
    default:
      return String(state);
  }
}

/** Type guard used by persistence tests. */
export function isServerMessage(value: unknown): value is ServerMessage {
  return isRecord(value) && typeof value.type === 'string';
}

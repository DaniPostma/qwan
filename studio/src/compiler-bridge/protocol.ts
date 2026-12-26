/**
 * QWAN Studio compiler bridge — wire protocol and validators.
 *
 * This module is dependency-free and safe to import from any worker, window,
 * or test harness. It defines the messages exchanged between the studio
 * compiler view, the build queue, and a compile transport (local HTTP bridge,
 * local stdio bridge, or the in-process preview transport).
 *
 * The wire protocol is intentionally line-oriented (NDJSON) and also maps
 * cleanly onto server-sent events (`text/event-stream`). Every frame is a
 * single JSON object with a discriminating `type` field.
 *
 * Protocol version: 1.
 */

export const PROTOCOL_VERSION = 1 as const;
export const DEFAULT_COMPILE_ENDPOINT = '/api/compile';

/** Quantized tensor storage modes understood by the compiler backend. */
export type Quantization = 'fp32' | 'int8' | 'int4';

export const QUANTIZATIONS: readonly Quantization[] = ['fp32', 'int8', 'int4'] as const;

/** Alignment values accepted for section payloads in the studio UI. */
export const ALIGNMENTS: readonly number[] = [64, 128, 256, 512] as const;

/** Lifecycle state of a build job. */
export enum BuildState {
  Queued = 'queued',
  Running = 'running',
  Ok = 'ok',
  Error = 'error',
  Canceled = 'canceled',
}

export const BUILD_STATES: readonly BuildState[] = [
  BuildState.Queued,
  BuildState.Running,
  BuildState.Ok,
  BuildState.Error,
  BuildState.Canceled,
] as const;

/** States in which a job has reached a terminal outcome. */
export const TERMINAL_BUILD_STATES: readonly BuildState[] = [
  BuildState.Ok,
  BuildState.Error,
  BuildState.Canceled,
] as const;

/** Progress stages emitted by transports. */
export type ProgressStage =
  | 'queued'
  | 'preflight'
  | 'parse'
  | 'lower'
  | 'layout'
  | 'checksums'
  | 'write'
  | 'manifest'
  | 'done'
  | 'cancel';

export const PROGRESS_STAGES: readonly ProgressStage[] = [
  'queued',
  'preflight',
  'parse',
  'lower',
  'layout',
  'checksums',
  'write',
  'manifest',
  'done',
  'cancel',
] as const;

export type DiagnosticSeverity = 'error' | 'warning' | 'info';

export const DIAGNOSTIC_SEVERITIES: readonly DiagnosticSeverity[] = ['error', 'warning', 'info'] as const;

/** A single compiler/preflight diagnostic with optional source location. */
export interface Diagnostic {
  severity: DiagnosticSeverity;
  code: string;
  message: string;
  /** Source file or logical unit, e.g. "model.qspec" or "model.qbin". */
  file?: string;
  /** 1-based line number in the source file. */
  line?: number;
  /** 1-based column number in the source file. */
  column?: number;
}

export interface CompileOptions {
  /** Base/output model name, also used for a default output path. */
  modelName: string;
  quantization: Quantization;
  alignment: number;
  includeTokenizer: boolean;
  includeIndex: boolean;
  includePatterns: boolean;
  /** Output `.qbin` path. Relative paths resolve against the bridge cwd. */
  outputPath: string;
  /** Optional dataset directory for the native compiler frontend. */
  datasetPath?: string;
  /** Optional tokenizer source path for the native compiler. */
  tokenizerPath?: string;
  /** Optional worker thread count hint for the native compiler. */
  threads?: number;
}

export const DEFAULT_COMPILE_OPTIONS: Readonly<CompileOptions> = Object.freeze({
  modelName: 'qwan-model',
  quantization: 'fp32',
  alignment: 64,
  includeTokenizer: true,
  includeIndex: true,
  includePatterns: true,
  outputPath: 'compiled/qwan-model.qbin',
});

/** Build a fresh options object, applying overrides on top of the defaults. */
export function defaultCompileOptions(overrides: Partial<CompileOptions> = {}): CompileOptions {
  const merged: CompileOptions = { ...DEFAULT_COMPILE_OPTIONS, ...overrides };
  if (overrides.modelName !== undefined && overrides.outputPath === undefined) {
    const safe = sanitizeModelName(overrides.modelName) || DEFAULT_COMPILE_OPTIONS.modelName;
    merged.outputPath = `compiled/${safe}.qbin`;
  }
  return merged;
}

/** Make a model name safe for use as a default output basename. */
export function sanitizeModelName(name: string): string {
  return name
    .trim()
    .replace(/[^A-Za-z0-9_.-]+/g, '-')
    .replace(/^-+|-+$/g, '')
    .slice(0, 96);
}

/** Client -> bridge: start a compile job. */
export interface CompileRequestMessage {
  type: 'compile-request';
  protocolVersion: number;
  jobId: string;
  specSource: string;
  options: CompileOptions;
  submittedUnix?: number;
}

/** Bridge -> client: incremental progress for a job. */
export interface ProgressMessage {
  type: 'progress';
  jobId: string;
  stage: ProgressStage | string;
  /** Normalized progress in [0, 1]. */
  progress: number;
  message?: string;
  seq?: number;
  timestamp?: number;
}

/** Bridge -> client: a standalone diagnostic outside/before a result. */
export interface DiagnosticMessage {
  type: 'diagnostic';
  jobId: string;
  diagnostic: Diagnostic;
}

/** Bridge -> client: a log line for the job. */
export interface LogMessage {
  type: 'log';
  jobId: string;
  level: 'debug' | 'info' | 'warning' | 'error';
  message: string;
  timestamp?: number;
}

export interface BuildChecksums {
  fileCrc32c: string;
  fileCrc32: string;
  headerCrc32c?: string;
  directoryCrc32c?: string;
  footerCrc32c?: string;
}

/** One qbin v2 section directory summary. */
export interface SectionSummary {
  id: number;
  kind: number;
  name: string;
  offset: number;
  size: number;
  count: number;
  alignment: number;
  crc32c: string;
  crc32: string;
  payloadVersion: number;
  flags?: number;
}

export interface BuildManifest {
  format: 'qbin-v2';
  version: string;
  preview: boolean;
  createdUnix: number;
  flags: number;
  featureBits: number | string;
  sectionCount: number;
  fileSize: number;
  footerOffset: number;
  alignment: number;
  modelName: string;
  quantization: Quantization;
  includes: {
    tokenizer: boolean;
    index: boolean;
    patterns: boolean;
  };
  sections: SectionSummary[];
  notes?: string[];
}

/** Bridge -> client: successful compile result. */
export interface ResultMessage {
  type: 'result';
  jobId: string;
  status: 'ok';
  preview: boolean;
  backend: string;
  outputPath: string;
  size: number;
  sections: SectionSummary[];
  checksums: BuildChecksums;
  manifest: BuildManifest;
  diagnostics: Diagnostic[];
  logs?: string[];
  previewLabel?: string;
}

export interface CompileErrorPayload {
  code: string;
  message: string;
  diagnostics?: Diagnostic[];
  retryable?: boolean;
  detail?: string;
}

/** Bridge -> client: terminal failure. */
export interface ErrorMessage {
  type: 'error';
  jobId: string;
  error: CompileErrorPayload;
}

/** Client -> bridge: request cancellation. */
export interface CancelMessage {
  type: 'cancel';
  jobId: string;
  reason?: string;
}

/** Bridge -> client: acknowledgement that a job was canceled. */
export interface CanceledMessage {
  type: 'canceled';
  jobId: string;
  reason?: string;
}

export type ClientMessage = CompileRequestMessage | CancelMessage;

export type ServerMessage =
  | ProgressMessage
  | DiagnosticMessage
  | LogMessage
  | ResultMessage
  | ErrorMessage
  | CanceledMessage;

export type CompileMessage = ClientMessage | ServerMessage;

/** Create a compile request with a stamped protocol version. */
export function createCompileRequest(
  jobId: string,
  specSource: string,
  options: CompileOptions,
  submittedUnix?: number,
): CompileRequestMessage {
  return {
    type: 'compile-request',
    protocolVersion: PROTOCOL_VERSION,
    jobId,
    specSource,
    options: { ...options },
    ...(submittedUnix !== undefined ? { submittedUnix } : {}),
  };
}

// ---------------------------------------------------------------------------
// Validators (JSON-schema-ish, hand-written, zero dependencies)
// ---------------------------------------------------------------------------

export interface ValidationSuccess<T> {
  ok: true;
  value: T;
}

export interface ValidationFailure {
  ok: false;
  errors: string[];
}

export type ValidationResult<T> = ValidationSuccess<T> | ValidationFailure;

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function isNonEmptyString(value: unknown): value is string {
  return typeof value === 'string' && value.trim().length > 0;
}

function isFiniteNumber(value: unknown): value is number {
  return typeof value === 'number' && Number.isFinite(value);
}

function isPositiveInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 1;
}

function isNonNegativeInteger(value: unknown): value is number {
  return typeof value === 'number' && Number.isInteger(value) && value >= 0;
}

function isPowerOfTwo(value: number): boolean {
  return value > 0 && (value & (value - 1)) === 0;
}

function isChecksumHex(value: unknown): value is string {
  return typeof value === 'string' && /^[0-9a-fA-F]{8}$/.test(value);
}

function checkOptionalString(
  obj: Record<string, unknown>,
  key: string,
  path: string,
  errors: string[],
  allowEmpty = false,
): void {
  if (obj[key] === undefined) return;
  if (typeof obj[key] !== 'string') {
    errors.push(`${path}.${key}: expected string`);
  } else if (!allowEmpty && (obj[key] as string).trim().length === 0) {
    errors.push(`${path}.${key}: expected non-empty string`);
  }
}

function checkOptionalInteger(
  obj: Record<string, unknown>,
  key: string,
  path: string,
  errors: string[],
  min: number,
): void {
  if (obj[key] === undefined) return;
  if (!isNonNegativeInteger(obj[key]) || (obj[key] as number) < min) {
    errors.push(`${path}.${key}: expected integer >= ${min}`);
  }
}

const JOB_ID_RE = /^[A-Za-z0-9_.:-]{1,128}$/;

export function isValidJobId(value: unknown): value is string {
  return typeof value === 'string' && JOB_ID_RE.test(value);
}

export function validateDiagnostic(value: unknown, path = 'diagnostic'): ValidationResult<Diagnostic> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (typeof value.severity !== 'string' || !(DIAGNOSTIC_SEVERITIES as readonly string[]).includes(value.severity)) {
    errors.push(`${path}.severity: expected one of ${DIAGNOSTIC_SEVERITIES.join(', ')}`);
  }
  if (!isNonEmptyString(value.code)) errors.push(`${path}.code: expected non-empty string`);
  else if (value.code.length > 64) errors.push(`${path}.code: too long (max 64)`);
  if (typeof value.message !== 'string' || value.message.length === 0) {
    errors.push(`${path}.message: expected non-empty string`);
  }
  checkOptionalString(value, 'file', path, errors);
  checkOptionalInteger(value, 'line', path, errors, 1);
  checkOptionalInteger(value, 'column', path, errors, 1);
  // Tolerate `col` as an alias for `column` from external bridges.
  if (value.col !== undefined) {
    if (!isPositiveInteger(value.col)) errors.push(`${path}.col: expected integer >= 1`);
  }
  if (errors.length > 0) return { ok: false, errors };
  const out: Diagnostic = {
    severity: value.severity as DiagnosticSeverity,
    code: value.code as string,
    message: value.message as string,
  };
  if (value.file !== undefined) out.file = value.file as string;
  const line = value.line !== undefined ? (value.line as number) : undefined;
  const column = value.column !== undefined ? (value.column as number) : value.col !== undefined ? (value.col as number) : undefined;
  if (line !== undefined) out.line = line;
  if (column !== undefined) out.column = column;
  return { ok: true, value: out };
}

export function validateCompileOptions(value: unknown, path = 'options'): ValidationResult<CompileOptions> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (!isNonEmptyString(value.modelName)) {
    errors.push(`${path}.modelName: expected non-empty string`);
  } else if (value.modelName.length > 128) {
    errors.push(`${path}.modelName: too long (max 128)`);
  } else if (/[\u0000-\u001f\u007f]/.test(value.modelName)) {
    errors.push(`${path}.modelName: control characters are not allowed`);
  }
  if (typeof value.quantization !== 'string' || !(QUANTIZATIONS as readonly string[]).includes(value.quantization)) {
    errors.push(`${path}.quantization: expected one of ${QUANTIZATIONS.join(', ')}`);
  }
  if (!isPositiveInteger(value.alignment)) {
    errors.push(`${path}.alignment: expected positive integer`);
  } else if (!isPowerOfTwo(value.alignment) || value.alignment < 64 || value.alignment > 65536) {
    errors.push(`${path}.alignment: expected power of two between 64 and 65536`);
  }
  for (const key of ['includeTokenizer', 'includeIndex', 'includePatterns'] as const) {
    if (typeof value[key] !== 'boolean') errors.push(`${path}.${key}: expected boolean`);
  }
  if (!isNonEmptyString(value.outputPath)) {
    errors.push(`${path}.outputPath: expected non-empty string`);
  } else if (value.outputPath.length > 1024) {
    errors.push(`${path}.outputPath: too long (max 1024)`);
  } else if (/[\u0000-\u001f\u007f]/.test(value.outputPath)) {
    errors.push(`${path}.outputPath: control characters are not allowed`);
  }
  checkOptionalString(value, 'datasetPath', path, errors);
  checkOptionalString(value, 'tokenizerPath', path, errors);
  if (value.threads !== undefined && (!isPositiveInteger(value.threads) || value.threads > 4096)) {
    errors.push(`${path}.threads: expected integer between 1 and 4096`);
  }
  if (errors.length > 0) return { ok: false, errors };
  const out: CompileOptions = {
    modelName: value.modelName as string,
    quantization: value.quantization as Quantization,
    alignment: value.alignment as number,
    includeTokenizer: value.includeTokenizer as boolean,
    includeIndex: value.includeIndex as boolean,
    includePatterns: value.includePatterns as boolean,
    outputPath: value.outputPath as string,
  };
  if (value.datasetPath !== undefined) out.datasetPath = value.datasetPath as string;
  if (value.tokenizerPath !== undefined) out.tokenizerPath = value.tokenizerPath as string;
  if (value.threads !== undefined) out.threads = value.threads as number;
  return { ok: true, value: out };
}

export function validateCompileRequest(value: unknown, path = 'request'): ValidationResult<CompileRequestMessage> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (value.type !== 'compile-request') errors.push(`${path}.type: expected "compile-request"`);
  if (value.protocolVersion !== PROTOCOL_VERSION) {
    errors.push(`${path}.protocolVersion: expected ${PROTOCOL_VERSION}`);
  }
  if (!isValidJobId(value.jobId)) errors.push(`${path}.jobId: expected 1..128 chars of [A-Za-z0-9_.:-]`);
  if (typeof value.specSource !== 'string') {
    errors.push(`${path}.specSource: expected string`);
  } else if (value.specSource.length > 4 * 1024 * 1024) {
    errors.push(`${path}.specSource: too large (max 4 MiB)`);
  }
  const optionsResult = validateCompileOptions(value.options, `${path}.options`);
  if (!optionsResult.ok) errors.push(...optionsResult.errors);
  if (value.submittedUnix !== undefined && !isNonNegativeInteger(value.submittedUnix)) {
    errors.push(`${path}.submittedUnix: expected non-negative integer`);
  }
  if (errors.length > 0) return { ok: false, errors };
  const out: CompileRequestMessage = {
    type: 'compile-request',
    protocolVersion: PROTOCOL_VERSION,
    jobId: value.jobId as string,
    specSource: value.specSource as string,
    options: (optionsResult as ValidationSuccess<CompileOptions>).value,
  };
  if (value.submittedUnix !== undefined) out.submittedUnix = value.submittedUnix as number;
  return { ok: true, value: out };
}

export function validateProgressMessage(value: unknown, path = 'progress'): ValidationResult<ProgressMessage> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (value.type !== 'progress') errors.push(`${path}.type: expected "progress"`);
  if (!isValidJobId(value.jobId)) errors.push(`${path}.jobId: invalid`);
  if (!isNonEmptyString(value.stage) || value.stage.length > 64) {
    errors.push(`${path}.stage: expected non-empty string (max 64)`);
  }
  if (!isFiniteNumber(value.progress) || value.progress < 0 || value.progress > 1) {
    errors.push(`${path}.progress: expected number in [0, 1]`);
  }
  checkOptionalString(value, 'message', path, errors);
  if (value.seq !== undefined && !isNonNegativeInteger(value.seq)) {
    errors.push(`${path}.seq: expected non-negative integer`);
  }
  if (value.timestamp !== undefined && !isFiniteNumber(value.timestamp)) {
    errors.push(`${path}.timestamp: expected finite number`);
  }
  if (errors.length > 0) return { ok: false, errors };
  const out: ProgressMessage = {
    type: 'progress',
    jobId: value.jobId as string,
    stage: value.stage as ProgressStage | string,
    progress: value.progress as number,
  };
  if (value.message !== undefined) out.message = value.message as string;
  if (value.seq !== undefined) out.seq = value.seq as number;
  if (value.timestamp !== undefined) out.timestamp = value.timestamp as number;
  return { ok: true, value: out };
}

export function validateDiagnosticMessage(value: unknown, path = 'diagnostic'): ValidationResult<DiagnosticMessage> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (value.type !== 'diagnostic') errors.push(`${path}.type: expected "diagnostic"`);
  if (!isValidJobId(value.jobId)) errors.push(`${path}.jobId: invalid`);
  const diag = validateDiagnostic(value.diagnostic, `${path}.diagnostic`);
  if (!diag.ok) errors.push(...diag.errors);
  if (errors.length > 0) return { ok: false, errors };
  return {
    ok: true,
    value: {
      type: 'diagnostic',
      jobId: value.jobId as string,
      diagnostic: (diag as ValidationSuccess<Diagnostic>).value,
    },
  };
}

export function validateLogMessage(value: unknown, path = 'log'): ValidationResult<LogMessage> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (value.type !== 'log') errors.push(`${path}.type: expected "log"`);
  if (!isValidJobId(value.jobId)) errors.push(`${path}.jobId: invalid`);
  if (typeof value.level !== 'string' || !['debug', 'info', 'warning', 'error'].includes(value.level)) {
    errors.push(`${path}.level: expected debug|info|warning|error`);
  }
  if (typeof value.message !== 'string' || value.message.length === 0) {
    errors.push(`${path}.message: expected non-empty string`);
  }
  if (value.timestamp !== undefined && !isFiniteNumber(value.timestamp)) {
    errors.push(`${path}.timestamp: expected finite number`);
  }
  if (errors.length > 0) return { ok: false, errors };
  const out: LogMessage = {
    type: 'log',
    jobId: value.jobId as string,
    level: value.level as LogMessage['level'],
    message: value.message as string,
  };
  if (value.timestamp !== undefined) out.timestamp = value.timestamp as number;
  return { ok: true, value: out };
}

export function validateSectionSummary(value: unknown, path = 'section'): ValidationResult<SectionSummary> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (!isNonNegativeInteger(value.id) || (value.id as number) > 65535) {
    errors.push(`${path}.id: expected integer in 0..65535`);
  }
  if (!isNonNegativeInteger(value.kind) || (value.kind as number) > 255) {
    errors.push(`${path}.kind: expected integer in 0..255`);
  }
  if (!isNonEmptyString(value.name) || (value.name as string).length > 128) {
    errors.push(`${path}.name: expected non-empty string (max 128)`);
  }
  for (const key of ['offset', 'size', 'count'] as const) {
    if (!isNonNegativeInteger(value[key])) errors.push(`${path}.${key}: expected non-negative integer`);
  }
  if (!isPositiveInteger(value.alignment) || !isPowerOfTwo(value.alignment) || value.alignment < 64) {
    errors.push(`${path}.alignment: expected power of two >= 64`);
  }
  if (!isChecksumHex(value.crc32c)) errors.push(`${path}.crc32c: expected 8 hex digits`);
  if (!isChecksumHex(value.crc32)) errors.push(`${path}.crc32: expected 8 hex digits`);
  if (!isPositiveInteger(value.payloadVersion)) errors.push(`${path}.payloadVersion: expected positive integer`);
  if (value.flags !== undefined && (!isNonNegativeInteger(value.flags) || (value.flags as number) > 65535)) {
    errors.push(`${path}.flags: expected integer in 0..65535`);
  }
  if (errors.length > 0) return { ok: false, errors };
  const out: SectionSummary = {
    id: value.id as number,
    kind: value.kind as number,
    name: value.name as string,
    offset: value.offset as number,
    size: value.size as number,
    count: value.count as number,
    alignment: value.alignment as number,
    crc32c: (value.crc32c as string).toLowerCase(),
    crc32: (value.crc32 as string).toLowerCase(),
    payloadVersion: value.payloadVersion as number,
  };
  if (value.flags !== undefined) out.flags = value.flags as number;
  return { ok: true, value: out };
}

export function validateChecksums(value: unknown, path = 'checksums'): ValidationResult<BuildChecksums> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (!isChecksumHex(value.fileCrc32c)) errors.push(`${path}.fileCrc32c: expected 8 hex digits`);
  if (!isChecksumHex(value.fileCrc32)) errors.push(`${path}.fileCrc32: expected 8 hex digits`);
  for (const key of ['headerCrc32c', 'directoryCrc32c', 'footerCrc32c'] as const) {
    if (value[key] !== undefined && !isChecksumHex(value[key])) {
      errors.push(`${path}.${key}: expected 8 hex digits`);
    }
  }
  if (errors.length > 0) return { ok: false, errors };
  const out: BuildChecksums = {
    fileCrc32c: (value.fileCrc32c as string).toLowerCase(),
    fileCrc32: (value.fileCrc32 as string).toLowerCase(),
  };
  if (value.headerCrc32c !== undefined) out.headerCrc32c = (value.headerCrc32c as string).toLowerCase();
  if (value.directoryCrc32c !== undefined) out.directoryCrc32c = (value.directoryCrc32c as string).toLowerCase();
  if (value.footerCrc32c !== undefined) out.footerCrc32c = (value.footerCrc32c as string).toLowerCase();
  return { ok: true, value: out };
}

export function validateManifest(value: unknown, path = 'manifest'): ValidationResult<BuildManifest> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (value.format !== 'qbin-v2') errors.push(`${path}.format: expected "qbin-v2"`);
  if (!isNonEmptyString(value.version)) errors.push(`${path}.version: expected non-empty string`);
  if (typeof value.preview !== 'boolean') errors.push(`${path}.preview: expected boolean`);
  if (!isNonNegativeInteger(value.createdUnix)) errors.push(`${path}.createdUnix: expected non-negative integer`);
  if (!isNonNegativeInteger(value.flags) || (value.flags as number) > 0xffffffff) {
    errors.push(`${path}.flags: expected u32`);
  }
  if (
    !(
      isNonNegativeInteger(value.featureBits) ||
      (typeof value.featureBits === 'string' && /^(0x[0-9a-fA-F]+|[0-9]+)$/.test(value.featureBits))
    )
  ) {
    errors.push(`${path}.featureBits: expected u64 number or numeric string`);
  }
  if (!isNonNegativeInteger(value.sectionCount)) errors.push(`${path}.sectionCount: expected non-negative integer`);
  if (!isNonNegativeInteger(value.fileSize)) errors.push(`${path}.fileSize: expected non-negative integer`);
  if (!isNonNegativeInteger(value.footerOffset)) errors.push(`${path}.footerOffset: expected non-negative integer`);
  if (!isPositiveInteger(value.alignment) || !isPowerOfTwo(value.alignment) || value.alignment < 64) {
    errors.push(`${path}.alignment: expected power of two >= 64`);
  }
  if (!isNonEmptyString(value.modelName)) errors.push(`${path}.modelName: expected non-empty string`);
  if (typeof value.quantization !== 'string' || !(QUANTIZATIONS as readonly string[]).includes(value.quantization)) {
    errors.push(`${path}.quantization: expected one of ${QUANTIZATIONS.join(', ')}`);
  }
  if (!isRecord(value.includes)) {
    errors.push(`${path}.includes: expected object`);
  } else {
    for (const key of ['tokenizer', 'index', 'patterns'] as const) {
      if (typeof value.includes[key] !== 'boolean') errors.push(`${path}.includes.${key}: expected boolean`);
    }
  }
  if (!Array.isArray(value.sections)) {
    errors.push(`${path}.sections: expected array`);
  } else {
    value.sections.forEach((section, index) => {
      const res = validateSectionSummary(section, `${path}.sections[${index}]`);
      if (!res.ok) errors.push(...res.errors);
    });
    if (isNonNegativeInteger(value.sectionCount) && value.sections.length !== value.sectionCount) {
      errors.push(`${path}.sectionCount: does not match sections.length`);
    }
  }
  if (value.notes !== undefined) {
    if (!Array.isArray(value.notes) || value.notes.some((note) => typeof note !== 'string')) {
      errors.push(`${path}.notes: expected string array`);
    }
  }
  if (errors.length > 0) return { ok: false, errors };
  const out: BuildManifest = {
    format: 'qbin-v2',
    version: value.version as string,
    preview: value.preview as boolean,
    createdUnix: value.createdUnix as number,
    flags: value.flags as number,
    featureBits: value.featureBits as number | string,
    sectionCount: value.sectionCount as number,
    fileSize: value.fileSize as number,
    footerOffset: value.footerOffset as number,
    alignment: value.alignment as number,
    modelName: value.modelName as string,
    quantization: value.quantization as Quantization,
    includes: {
      tokenizer: (value.includes as Record<string, unknown>).tokenizer as boolean,
      index: (value.includes as Record<string, unknown>).index as boolean,
      patterns: (value.includes as Record<string, unknown>).patterns as boolean,
    },
    sections: (value.sections as unknown[]).map(
      (section) => (validateSectionSummary(section) as ValidationSuccess<SectionSummary>).value,
    ),
  };
  if (value.notes !== undefined) out.notes = [...(value.notes as string[])];
  return { ok: true, value: out };
}

export function validateResultMessage(value: unknown, path = 'result'): ValidationResult<ResultMessage> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (value.type !== 'result') errors.push(`${path}.type: expected "result"`);
  if (!isValidJobId(value.jobId)) errors.push(`${path}.jobId: invalid`);
  if (value.status !== 'ok') errors.push(`${path}.status: expected "ok"`);
  if (typeof value.preview !== 'boolean') errors.push(`${path}.preview: expected boolean`);
  if (!isNonEmptyString(value.backend)) errors.push(`${path}.backend: expected non-empty string`);
  if (!isNonEmptyString(value.outputPath)) errors.push(`${path}.outputPath: expected non-empty string`);
  if (!isNonNegativeInteger(value.size)) errors.push(`${path}.size: expected non-negative integer`);
  if (!Array.isArray(value.sections)) {
    errors.push(`${path}.sections: expected array`);
  } else {
    value.sections.forEach((section, index) => {
      const res = validateSectionSummary(section, `${path}.sections[${index}]`);
      if (!res.ok) errors.push(...res.errors);
    });
  }
  const checksums = validateChecksums(value.checksums, `${path}.checksums`);
  if (!checksums.ok) errors.push(...checksums.errors);
  const manifest = validateManifest(value.manifest, `${path}.manifest`);
  if (!manifest.ok) errors.push(...manifest.errors);
  if (!Array.isArray(value.diagnostics)) {
    errors.push(`${path}.diagnostics: expected array`);
  } else {
    value.diagnostics.forEach((diag, index) => {
      const res = validateDiagnostic(diag, `${path}.diagnostics[${index}]`);
      if (!res.ok) errors.push(...res.errors);
    });
  }
  if (value.logs !== undefined) {
    if (!Array.isArray(value.logs) || value.logs.some((line) => typeof line !== 'string')) {
      errors.push(`${path}.logs: expected string array`);
    }
  }
  checkOptionalString(value, 'previewLabel', path, errors);
  if (errors.length > 0) return { ok: false, errors };
  const out: ResultMessage = {
    type: 'result',
    jobId: value.jobId as string,
    status: 'ok',
    preview: value.preview as boolean,
    backend: value.backend as string,
    outputPath: value.outputPath as string,
    size: value.size as number,
    sections: (value.sections as unknown[]).map(
      (section) => (validateSectionSummary(section) as ValidationSuccess<SectionSummary>).value,
    ),
    checksums: (checksums as ValidationSuccess<BuildChecksums>).value,
    manifest: (manifest as ValidationSuccess<BuildManifest>).value,
    diagnostics: (value.diagnostics as unknown[]).map(
      (diag) => (validateDiagnostic(diag) as ValidationSuccess<Diagnostic>).value,
    ),
  };
  if (value.logs !== undefined) out.logs = [...(value.logs as string[])];
  if (value.previewLabel !== undefined) out.previewLabel = value.previewLabel as string;
  return { ok: true, value: out };
}

export function validateErrorMessage(value: unknown, path = 'error'): ValidationResult<ErrorMessage> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (value.type !== 'error') errors.push(`${path}.type: expected "error"`);
  if (!isValidJobId(value.jobId)) errors.push(`${path}.jobId: invalid`);
  if (!isRecord(value.error)) {
    errors.push(`${path}.error: expected object`);
  } else {
    const err = value.error;
    if (!isNonEmptyString(err.code)) errors.push(`${path}.error.code: expected non-empty string`);
    if (typeof err.message !== 'string' || err.message.length === 0) {
      errors.push(`${path}.error.message: expected non-empty string`);
    }
    if (err.diagnostics !== undefined) {
      if (!Array.isArray(err.diagnostics)) {
        errors.push(`${path}.error.diagnostics: expected array`);
      } else {
        err.diagnostics.forEach((diag, index) => {
          const res = validateDiagnostic(diag, `${path}.error.diagnostics[${index}]`);
          if (!res.ok) errors.push(...res.errors);
        });
      }
    }
    if (err.retryable !== undefined && typeof err.retryable !== 'boolean') {
      errors.push(`${path}.error.retryable: expected boolean`);
    }
    checkOptionalString(err, 'detail', `${path}.error`, errors, true);
  }
  if (errors.length > 0) return { ok: false, errors };
  const err = value.error as Record<string, unknown>;
  const out: ErrorMessage = {
    type: 'error',
    jobId: value.jobId as string,
    error: {
      code: err.code as string,
      message: err.message as string,
      ...(err.diagnostics !== undefined
        ? {
            diagnostics: (err.diagnostics as unknown[]).map(
              (diag) => (validateDiagnostic(diag) as ValidationSuccess<Diagnostic>).value,
            ),
          }
        : {}),
      ...(err.retryable !== undefined ? { retryable: err.retryable as boolean } : {}),
      ...(err.detail !== undefined ? { detail: err.detail as string } : {}),
    },
  };
  return { ok: true, value: out };
}

export function validateCancelMessage(value: unknown, path = 'cancel'): ValidationResult<CancelMessage> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (value.type !== 'cancel') errors.push(`${path}.type: expected "cancel"`);
  if (!isValidJobId(value.jobId)) errors.push(`${path}.jobId: invalid`);
  checkOptionalString(value, 'reason', path, errors, true);
  if (errors.length > 0) return { ok: false, errors };
  const out: CancelMessage = { type: 'cancel', jobId: value.jobId as string };
  if (value.reason !== undefined) out.reason = value.reason as string;
  return { ok: true, value: out };
}

export function validateCanceledMessage(value: unknown, path = 'canceled'): ValidationResult<CanceledMessage> {
  const errors: string[] = [];
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  if (value.type !== 'canceled') errors.push(`${path}.type: expected "canceled"`);
  if (!isValidJobId(value.jobId)) errors.push(`${path}.jobId: invalid`);
  checkOptionalString(value, 'reason', path, errors, true);
  if (errors.length > 0) return { ok: false, errors };
  const out: CanceledMessage = { type: 'canceled', jobId: value.jobId as string };
  if (value.reason !== undefined) out.reason = value.reason as string;
  return { ok: true, value: out };
}

/** Validate any server -> client frame. */
export function validateServerMessage(value: unknown, path = 'message'): ValidationResult<ServerMessage> {
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  switch (value.type) {
    case 'progress':
      return validateProgressMessage(value, path);
    case 'diagnostic':
      return validateDiagnosticMessage(value, path);
    case 'log':
      return validateLogMessage(value, path);
    case 'result':
      return validateResultMessage(value, path);
    case 'error':
      return validateErrorMessage(value, path);
    case 'canceled':
      return validateCanceledMessage(value, path);
    default:
      return { ok: false, errors: [`${path}.type: unknown server message type ${String(value.type)}`] };
  }
}

/** Validate any client -> bridge frame. */
export function validateClientMessage(value: unknown, path = 'message'): ValidationResult<ClientMessage> {
  if (!isRecord(value)) return { ok: false, errors: [`${path}: expected object`] };
  switch (value.type) {
    case 'compile-request':
      return validateCompileRequest(value, path);
    case 'cancel':
      return validateCancelMessage(value, path);
    default:
      return { ok: false, errors: [`${path}.type: unknown client message type ${String(value.type)}`] };
  }
}

/** Parse a JSON frame and validate it as a server message. */
export function parseServerMessageJson(text: string): ValidationResult<ServerMessage> {
  let parsed: unknown;
  try {
    parsed = JSON.parse(text);
  } catch (error) {
    return { ok: false, errors: [`invalid JSON: ${error instanceof Error ? error.message : String(error)}`] };
  }
  return validateServerMessage(parsed);
}

/** True when the message terminates a job's stream. */
export function isTerminalServerMessage(message: ServerMessage): message is ResultMessage | ErrorMessage | CanceledMessage {
  return message.type === 'result' || message.type === 'error' || message.type === 'canceled';
}

/** True when a diagnostic has error severity. */
export function hasErrorDiagnostic(diagnostics: readonly Diagnostic[]): boolean {
  return diagnostics.some((diag) => diag.severity === 'error');
}

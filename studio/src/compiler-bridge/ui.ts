/**
 * QWAN Studio compiler bridge — compiler view.
 *
 * Exposes `mount(root: HTMLElement, ctx?: ShellContext): ViewHandle` for the
 * studio shell route `#/compiler`. Everything is plain DOM + ES modules with
 * zero third-party dependencies.
 *
 * The view wires:
 *  - a model-spec editor with line gutter, cursor status, and click-to-line
 *    diagnostics,
 *  - an options panel (output name/path, quantization, alignment, includes),
 *  - the deterministic BuildQueue + a selected CompileTransport (in-process
 *    preview by default; local HTTP bridge; local stdio WebSocket bridge),
 *  - a build queue list, diagnostics list, result/manifest viewer, and logs,
 *  - localStorage persistence for draft spec/options and queue history,
 *  - the A17 graph view bridge: key `qwan.modelSpec` and CustomEvent
 *    `qwan:spec-export`.
 */

import {
  ALIGNMENTS,
  QUANTIZATIONS,
  BuildState,
  defaultCompileOptions,
  sanitizeModelName,
  validateCompileOptions,
  type CompileOptions,
  type Diagnostic,
  type Quantization,
  type SectionSummary,
} from './protocol.js';
import { preflightSpec, countDiagnostics, formatDiagnosticLocation, type PreflightResult } from './spec_preflight.js';
import {
  BuildQueue,
  buildStateLabel,
  type BuildJob,
  type BuildQueueOptions,
  type QueueEvent,
  type QueueSnapshot,
  type StorageLike,
  QUEUE_STORAGE_KEY,
} from './job_queue.js';
import {
  InProcessPreviewTransport,
  LocalHttpTransport,
  StdioBridgeTransport,
  isTransportId,
  type CompileTransport,
  type TransportId,
} from './transport.js';

// ---------------------------------------------------------------------------
// Public constants / contracts
// ---------------------------------------------------------------------------

export const SPEC_STORAGE_KEY = 'qwan.compiler.spec.v1';
export const OPTIONS_STORAGE_KEY = 'qwan.compiler.options.v1';
export const TRANSPORT_STORAGE_KEY = 'qwan.compiler.transport.v1';
export const EXPORTED_SPEC_KEY = 'qwan.modelSpec';
export const SPEC_EXPORT_EVENT = 'qwan:spec-export';

export const DEFAULT_MODEL_SPEC = `# QWAN model spec (draft starter)
version 1

model qwan-demo {
  dim = 256
  layers = 4
  vocab = 1024
}

tensor embedding {
  shape = [1024, 256]
  dtype = fp32
}

tensor attn_weight {
  shape = [256, 256]
  dtype = fp32
}

graph main {
  node embed: embedding
  node attn: attn_weight
  edge embed.out -> attn.in
}

train {
  optimizer = "adamw"
  learning_rate = 3e-4
  epochs = 8
}
`;

/** Minimal shell context accepted by `mount`. Unknown extra fields are ignored. */
export interface ShellContext {
  /** Optional pre-built transport override. */
  readonly transport?: CompileTransport;
  /** Which transport slot the override belongs to. */
  readonly transportId?: TransportId;
  /** Optional storage override (defaults to window.localStorage when available). */
  readonly storage?: StorageLike;
  /** Optional shell status-bar hook (A16 ShellContext.setStatus(text, tone)). */
  readonly setStatus?: unknown;
  /** Optional shell toast hook (A16 ShellContext.notify(text, options)). */
  readonly notify?: unknown;
}

/** Handle returned to the A16 shell; includes a few aliases for teardown. */
export interface ViewHandle {
  readonly element: HTMLElement;
  readonly root: HTMLElement;
  readonly queue: BuildQueue;
  readonly transportKind: TransportId;
  getSpec(): string;
  setSpec(spec: string): void;
  getOptions(): CompileOptions;
  setOptions(patch: Partial<CompileOptions>): void;
  exportModelSpec(): void;
  destroy(): void;
  dispose(): void;
  unmount(): void;
}

type Tone = 'neutral' | 'accent' | 'success' | 'warning' | 'danger' | 'info';
type InspectorTab = 'diagnostics' | 'result' | 'logs';

// ---------------------------------------------------------------------------
// Storage helpers (safe; memory fallback for privacy modes / headless tests)
// ---------------------------------------------------------------------------

const memoryStore = new Map<string, string>();

function storageGet(storage: StorageLike | null, key: string): string | null {
  if (storage) {
    try {
      const value = storage.getItem(key);
      if (value !== null) return value;
    } catch {
      // fall through to memory
    }
  }
  return memoryStore.has(key) ? (memoryStore.get(key) as string) : null;
}

function storageSet(storage: StorageLike | null, key: string, value: string): void {
  memoryStore.set(key, value);
  if (!storage) return;
  try {
    storage.setItem(key, value);
  } catch {
    // memory already updated
  }
}

function detectStorage(doc: Document): StorageLike | null {
  try {
    const win = doc.defaultView;
    if (!win) return null;
    const candidate = win.localStorage;
    if (!candidate) return null;
    const probe = '__qcb_probe__';
    candidate.setItem(probe, '1');
    candidate.removeItem(probe);
    return candidate as StorageLike;
  } catch {
    return null;
  }
}

function getWindowOf(doc: Document): Window | null {
  try {
    if (doc.defaultView) return doc.defaultView;
  } catch {
    // ignore
  }
  return typeof window !== 'undefined' ? window : null;
}

// ---------------------------------------------------------------------------
// Draft option normalization
// ---------------------------------------------------------------------------

function isPowerOfTwo(value: number): boolean {
  return Number.isInteger(value) && value > 0 && (value & (value - 1)) === 0;
}

function sanitizeStoredOptions(raw: unknown): CompileOptions {
  const opts = defaultCompileOptions();
  if (!raw || typeof raw !== 'object' || Array.isArray(raw)) return opts;
  const r = raw as Record<string, unknown>;
  let modelNameSeen = false;
  let outputPathSeen = false;
  if (typeof r.modelName === 'string' && r.modelName.trim().length > 0) {
    opts.modelName = r.modelName.trim().slice(0, 128);
    modelNameSeen = true;
  }
  if (typeof r.quantization === 'string' && (QUANTIZATIONS as readonly string[]).includes(r.quantization)) {
    opts.quantization = r.quantization as Quantization;
  }
  if (typeof r.alignment === 'number' && isPowerOfTwo(r.alignment) && r.alignment >= 64 && r.alignment <= 65536) {
    opts.alignment = r.alignment;
  }
  if (typeof r.includeTokenizer === 'boolean') opts.includeTokenizer = r.includeTokenizer;
  if (typeof r.includeIndex === 'boolean') opts.includeIndex = r.includeIndex;
  if (typeof r.includePatterns === 'boolean') opts.includePatterns = r.includePatterns;
  if (typeof r.outputPath === 'string' && r.outputPath.trim().length > 0) {
    opts.outputPath = r.outputPath.trim().slice(0, 1024);
    outputPathSeen = true;
  }
  if (!outputPathSeen && modelNameSeen) {
    opts.outputPath = `compiled/${sanitizeModelName(opts.modelName) || 'qwan-model'}.qbin`;
  }
  if (typeof r.datasetPath === 'string' && r.datasetPath.trim().length > 0) {
    opts.datasetPath = r.datasetPath.trim();
  }
  if (typeof r.tokenizerPath === 'string' && r.tokenizerPath.trim().length > 0) {
    opts.tokenizerPath = r.tokenizerPath.trim();
  }
  if (typeof r.threads === 'number' && Number.isInteger(r.threads) && r.threads >= 1 && r.threads <= 4096) {
    opts.threads = r.threads;
  }
  return opts;
}

// ---------------------------------------------------------------------------
// Graph view (A17) export API — localStorage + CustomEvent bridge
// ---------------------------------------------------------------------------

/**
 * Publish a model spec for the graph view: writes localStorage key
 * `qwan.modelSpec` (raw spec source) and dispatches `qwan:spec-export` with
 * `{ source: 'compiler-bridge', spec, options }` on the window.
 */
export function publishModelSpec(
  spec: string,
  options?: CompileOptions,
  win?: Window | null,
  storage?: StorageLike | null,
): void {
  const targetWin = win ?? (typeof window !== 'undefined' ? window : null);
  let targetStorage: StorageLike | null = storage ?? null;
  if (!targetStorage && targetWin) {
    try {
      targetStorage = targetWin.localStorage as StorageLike;
    } catch {
      targetStorage = null;
    }
  }
  storageSet(targetStorage, EXPORTED_SPEC_KEY, spec);
  if (targetWin && typeof targetWin.dispatchEvent === 'function' && typeof targetWin.CustomEvent === 'function') {
    try {
      targetWin.dispatchEvent(
        new targetWin.CustomEvent(SPEC_EXPORT_EVENT, {
          detail: { source: 'compiler-bridge', spec, ...(options ? { options: { ...options } } : {}) },
        }),
      );
    } catch {
      // CustomEvent dispatch is best-effort.
    }
  }
}

/** Read the last exported model spec from localStorage, if any. */
export function readModelSpec(win?: Window | null): string | null {
  const targetWin = win ?? (typeof window !== 'undefined' ? window : null);
  if (!targetWin) return null;
  try {
    const raw = targetWin.localStorage.getItem(EXPORTED_SPEC_KEY);
    return typeof raw === 'string' ? raw : null;
  } catch {
    return null;
  }
}

// ---------------------------------------------------------------------------
// Small DOM/element helpers
// ---------------------------------------------------------------------------

function formatBytes(bytes: number): string {
  if (!Number.isFinite(bytes) || bytes < 0) return '—';
  if (bytes < 1024) return `${bytes} B`;
  const units = ['KiB', 'MiB', 'GiB', 'TiB'];
  let value = bytes / 1024;
  let unit = 0;
  while (value >= 1024 && unit < units.length - 1) {
    value /= 1024;
    unit += 1;
  }
  return `${value.toFixed(value >= 100 ? 0 : 1)} ${units[unit]} (${bytes.toLocaleString('en-US')} B)`;
}

function formatLogTime(timestamp: number): string {
  if (!Number.isFinite(timestamp) || timestamp <= 0) return '00:00:00';
  try {
    return new Date(timestamp).toISOString().slice(11, 19);
  } catch {
    return '—';
  }
}

let mountCounter = 0;

// ---------------------------------------------------------------------------
// mount()
// ---------------------------------------------------------------------------

export function mount(root: HTMLElement, ctx: ShellContext = {}): ViewHandle {
  const doc = root.ownerDocument;
  const win = getWindowOf(doc);
  mountCounter += 1;
  const idPrefix = `qcb-${mountCounter}`;
  const storage = ctx.storage ?? detectStorage(doc);

  // --- Stylesheet injection ------------------------------------------------
  try {
    const href = new URL('./styles.css', import.meta.url).href;
    if (!doc.head.querySelector('link[data-qcb-styles="1"]')) {
      const link = doc.createElement('link');
      link.rel = 'stylesheet';
      link.href = href;
      link.setAttribute('data-qcb-styles', '1');
      doc.head.appendChild(link);
    }
  } catch {
    // Stylesheet injection is best-effort; host shell may link it itself.
  }

  // --- Persistent draft state ---------------------------------------------
  const storedSpec = storageGet(storage, SPEC_STORAGE_KEY);
  const storedExported = storageGet(storage, EXPORTED_SPEC_KEY);
  let specSource = storedSpec ?? storedExported ?? DEFAULT_MODEL_SPEC;
  if (storedSpec === null) storageSet(storage, SPEC_STORAGE_KEY, specSource);
  storageSet(storage, EXPORTED_SPEC_KEY, specSource);

  const storedOptionsRaw = storageGet(storage, OPTIONS_STORAGE_KEY);
  let loadedOptions = defaultCompileOptions();
  if (storedOptionsRaw !== null) {
    try {
      loadedOptions = sanitizeStoredOptions(JSON.parse(storedOptionsRaw));
    } catch {
      loadedOptions = defaultCompileOptions();
    }
  }
  let optionsState: CompileOptions = { ...loadedOptions };

  // --- Transports + queue --------------------------------------------------
  const transports: Record<TransportId, CompileTransport> = {
    preview: new InProcessPreviewTransport({ specFile: 'model.qspec' }),
    http: new LocalHttpTransport(),
    stdio: new StdioBridgeTransport(),
  };
  if (ctx.transport) {
    const injectedId = ctx.transportId ?? ctx.transport.id;
    if (isTransportId(injectedId)) {
      transports[injectedId] = ctx.transport;
    }
  }
  let transportKind: TransportId = 'preview';
  const storedTransport = storageGet(storage, TRANSPORT_STORAGE_KEY);
  if (isTransportId(storedTransport)) transportKind = storedTransport;
  else if (ctx.transportId && isTransportId(ctx.transportId)) transportKind = ctx.transportId;
  else if (ctx.transport) {
    const ctxId = ctx.transport.id;
    if (isTransportId(ctxId)) transportKind = ctxId;
  }
  const queueOptions: BuildQueueOptions = { maxConcurrency: 1, autoStart: true };
  const queue = new BuildQueue(transports[transportKind], queueOptions);
  queue.loadFromStorage(storage, QUEUE_STORAGE_KEY);

  let disposed = false;
  let selectedJobId: string | null = null;
  let activeTab: InspectorTab = 'diagnostics';
  let draftPreflight: PreflightResult = preflightSpec(specSource, { file: `${optionsState.modelName || 'model'}.qspec` });
  let outputTouched = optionsState.outputPath !== `compiled/${sanitizeModelName(optionsState.modelName)}.qbin`;
  let preflightTimer: ReturnType<typeof setTimeout> | null = null;
  let persistScheduled = false;

  // pick newest job after restore
  const restoredJobs = queue.getJobs();
  if (restoredJobs.length > 0) selectedJobId = restoredJobs[restoredJobs.length - 1].id;

  // --- DOM skeleton --------------------------------------------------------
  while (root.firstChild) root.removeChild(root.firstChild);

  const create = <K extends keyof HTMLElementTagNameMap>(
    tag: K,
    className = '',
    text?: string,
  ): HTMLElementTagNameMap[K] => {
    const node = doc.createElement(tag);
    if (className) node.className = className;
    if (text !== undefined) node.textContent = text;
    return node;
  };

  const createButton = (
    label: string,
    className: string,
    onClick: (event: MouseEvent) => void,
    title?: string,
  ): HTMLButtonElement => {
    const btn = create('button', `qcb-btn ${className}`.trim(), label);
    btn.type = 'button';
    if (title) btn.title = title;
    btn.addEventListener('click', onClick);
    return btn;
  };

  const view = create('div', 'qcb-view');
  view.setAttribute('data-qcb-view', '1');

  // Header
  const header = create('header', 'qcb-header');
  const headerBrand = create('div', 'qcb-header__brand');
  const title = create('h1', 'qcb-title', 'Compiler');
  const subtitle = create('span', 'qcb-subtitle', 'Model spec → qbin v2 manifest');
  headerBrand.append(title, subtitle);

  const headerActions = create('div', 'qcb-header__actions');

  const transportField = create('label', 'qcb-field qcb-field--inline');
  const transportLabelEl = create('span', 'qcb-field__label', 'Transport');
  const transportSelect = create('select', 'qcb-select');
  transportSelect.id = `${idPrefix}-transport`;
  transportField.htmlFor = transportSelect.id;
  const transportChoices: Array<{ id: TransportId; label: string }> = [
    { id: 'preview', label: 'Preview (in-process, no native compile)' },
    { id: 'http', label: 'Local HTTP bridge (/api/compile)' },
    { id: 'stdio', label: 'Local stdio bridge (WebSocket)' },
  ];
  for (const choice of transportChoices) {
    const opt = create('option', '', choice.label);
    opt.value = choice.id;
    transportSelect.appendChild(opt);
  }
  transportSelect.value = transportKind;
  transportField.append(transportLabelEl, transportSelect);

  const transportBadge = create('span', 'qcb-badge qcb-badge--preview');
  const preflightBadge = create('span', 'qcb-badge');

  const preflightBtn = createButton('Check spec', 'qcb-btn--ghost', () => {
    runPreflightNow();
    setStatus(
      draftPreflight.ok
        ? `Spec checks passed (${draftPreflight.diagnostics.length} note${draftPreflight.diagnostics.length === 1 ? '' : 's'}).`
        : `Spec checks found ${countDiagnostics(draftPreflight.diagnostics).errors} error(s).`,
      draftPreflight.ok ? 'success' : 'danger',
    );
  }, 'Run client-side preflight checks now');

  const exportBtn = createButton('Export spec', 'qcb-btn--ghost', () => {
    exportCurrentSpec();
    setStatus('Exported spec to localStorage qwan.modelSpec and dispatched qwan:spec-export.', 'accent');
  }, 'Publish current spec for the graph view (localStorage + qwan:spec-export event)');

  const compileBtn = createButton('Compile', 'qcb-btn--primary', () => startCompile(), 'Enqueue a compile job');
  const cancelBtn = createButton('Cancel job', 'qcb-btn--danger', () => cancelSelectedJob(), 'Cancel the selected queued/running job');

  headerActions.append(transportField, transportBadge, preflightBadge, preflightBtn, exportBtn, compileBtn, cancelBtn);
  header.append(headerBrand, headerActions);

  // Layout
  const main = create('div', 'qcb-layout');
  const leftCol = create('div', 'qcb-col qcb-col--left');
  const rightCol = create('div', 'qcb-col qcb-col--right');

  // Editor panel
  const editorPanel = create('section', 'qcb-panel qcb-editor-panel');
  const editorHead = create('div', 'qcb-panel__head');
  const editorTitle = create('h2', 'qcb-panel__title', 'Model spec');
  const editorMeta = create('div', 'qcb-editor-meta');
  const cursorStatus = create('span', 'qcb-mono qcb-cursor', 'Ln 1, Col 1');
  const specSummary = create('span', 'qcb-summary', '');
  editorMeta.append(cursorStatus, specSummary);
  editorHead.append(editorTitle, editorMeta);

  const editorWrap = create('div', 'qcb-editor');
  const gutter = create('pre', 'qcb-gutter');
  gutter.setAttribute('aria-hidden', 'true');
  const textarea = create('textarea', 'qcb-textarea');
  textarea.id = `${idPrefix}-spec`;
  textarea.spellcheck = false;
  textarea.autocomplete = 'off';
  textarea.setAttribute('autocapitalize', 'off');
  textarea.setAttribute('autocorrect', 'off');
  textarea.setAttribute('wrap', 'off');
  textarea.setAttribute('aria-label', 'Model spec source');
  textarea.value = specSource;
  editorWrap.append(gutter, textarea);
  editorPanel.append(editorHead, editorWrap);

  // Options panel
  const optionsPanel = create('section', 'qcb-panel qcb-options-panel');
  const optionsHead = create('div', 'qcb-panel__head');
  optionsHead.append(create('h2', 'qcb-panel__title', 'Compile options'));

  const optionsGrid = create('div', 'qcb-options-grid');

  const makeField = (
    labelText: string,
    control: HTMLElement,
    hint?: string,
  ): HTMLDivElement => {
    const field = create('div', 'qcb-field');
    const label = create('label', 'qcb-field__label', labelText);
    if (control instanceof HTMLInputElement || control instanceof HTMLSelectElement || control instanceof HTMLTextAreaElement) {
      if (!control.id) control.id = `${idPrefix}-${labelText.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
      label.htmlFor = control.id;
    }
    field.appendChild(label);
    field.appendChild(control);
    if (hint) field.appendChild(create('span', 'qcb-hint', hint));
    return field;
  };

  const modelNameInput = create('input', 'qcb-input') as HTMLInputElement;
  modelNameInput.type = 'text';
  modelNameInput.value = optionsState.modelName;
  modelNameInput.maxLength = 128;
  modelNameInput.placeholder = 'qwan-model';

  const outputPathInput = create('input', 'qcb-input qcb-input--mono') as HTMLInputElement;
  outputPathInput.type = 'text';
  outputPathInput.value = optionsState.outputPath;
  outputPathInput.maxLength = 1024;
  outputPathInput.placeholder = 'compiled/qwan-model.qbin';

  const quantSelect = create('select', 'qcb-select') as HTMLSelectElement;
  for (const quant of QUANTIZATIONS) {
    const opt = create('option', '', quant);
    opt.value = quant;
    quantSelect.appendChild(opt);
  }
  quantSelect.value = optionsState.quantization;

  const alignSelect = create('select', 'qcb-select') as HTMLSelectElement;
  const alignValues = new Set<number>(ALIGNMENTS);
  alignValues.add(optionsState.alignment);
  for (const align of Array.from(alignValues).sort((a, b) => a - b)) {
    const opt = create('option', '', String(align));
    opt.value = String(align);
    alignSelect.appendChild(opt);
  }
  alignSelect.value = String(optionsState.alignment);

  const includeTokenizer = create('input', 'qcb-check') as HTMLInputElement;
  includeTokenizer.type = 'checkbox';
  includeTokenizer.checked = optionsState.includeTokenizer;
  const includeIndex = create('input', 'qcb-check') as HTMLInputElement;
  includeIndex.type = 'checkbox';
  includeIndex.checked = optionsState.includeIndex;
  const includePatterns = create('input', 'qcb-check') as HTMLInputElement;
  includePatterns.type = 'checkbox';
  includePatterns.checked = optionsState.includePatterns;

  const checkRow = create('div', 'qcb-checks');
  const makeCheckLabel = (input: HTMLInputElement, text: string): HTMLLabelElement => {
    const lbl = create('label', 'qcb-check-label');
    input.id = `${idPrefix}-${text.toLowerCase().replace(/[^a-z0-9]+/g, '-')}`;
    lbl.append(input, create('span', '', text));
    return lbl;
  };
  checkRow.append(
    makeCheckLabel(includeTokenizer, 'Tokenizer'),
    makeCheckLabel(includeIndex, 'Index'),
    makeCheckLabel(includePatterns, 'Patterns'),
  );
  const checksField = create('div', 'qcb-field qcb-field--wide');
  checksField.append(create('span', 'qcb-field__label', 'Include sections'));
  checksField.appendChild(checkRow);

  const datasetInput = create('input', 'qcb-input qcb-input--mono') as HTMLInputElement;
  datasetInput.type = 'text';
  datasetInput.value = optionsState.datasetPath ?? '';
  datasetInput.placeholder = 'dataset/ (optional, native backend)';

  optionsGrid.append(
    makeField('Output name', modelNameInput),
    makeField('Output path', outputPathInput),
    makeField('Quantization', quantSelect),
    makeField('Alignment', alignSelect),
    checksField,
    makeField('Dataset path', datasetInput, 'Optional; forwarded to the native compiler when set.'),
  );
  optionsPanel.append(optionsHead, optionsGrid);

  leftCol.append(editorPanel, optionsPanel);

  // Queue panel
  const queuePanel = create('section', 'qcb-panel qcb-queue-panel');
  const queueHead = create('div', 'qcb-panel__head');
  const queueTitleWrap = create('div', 'qcb-panel__title-wrap');
  const queueTitle = create('h2', 'qcb-panel__title', 'Build queue');
  const queueCounts = create('span', 'qcb-muted', '0 jobs');
  queueTitleWrap.append(queueTitle, queueCounts);
  const queueHeadActions = create('div', 'qcb-panel__actions');

  const slotsField = create('label', 'qcb-field qcb-field--inline');
  const slotsSelect = create('select', 'qcb-select qcb-select--compact') as HTMLSelectElement;
  slotsSelect.id = `${idPrefix}-slots`;
  for (const n of [1, 2, 4]) {
    const opt = create('option', '', `${n} slot${n === 1 ? '' : 's'}`);
    opt.value = String(n);
    slotsSelect.appendChild(opt);
  }
  const initialSlots = queue.getMaxConcurrency();
  if (![1, 2, 4].includes(initialSlots)) {
    const opt = create('option', '', `${initialSlots} slots`);
    opt.value = String(initialSlots);
    slotsSelect.appendChild(opt);
  }
  slotsSelect.value = String(initialSlots);
  slotsField.htmlFor = slotsSelect.id;
  slotsField.append(create('span', 'qcb-field__label', 'Concurrency'), slotsSelect);

  const clearBtn = createButton('Clear completed', 'qcb-btn--ghost qcb-btn--sm', () => {
    const removed = queue.clearCompleted();
    if (removed.length === 0) return;
    if (selectedJobId && !queue.getJob(selectedJobId)) {
      const remaining = queue.getJobs();
      selectedJobId = remaining.length > 0 ? remaining[remaining.length - 1].id : null;
    }
    setStatus(`Cleared ${removed.length} completed job${removed.length === 1 ? '' : 's'}.`, 'neutral');
    renderAll();
  });
  queueHeadActions.append(slotsField, clearBtn);
  queueHead.append(queueTitleWrap, queueHeadActions);
  const queueList = create('div', 'qcb-queue-list');
  queueList.setAttribute('role', 'list');
  queuePanel.append(queueHead, queueList);

  // Inspector panel
  const inspectorPanel = create('section', 'qcb-panel qcb-inspector-panel');
  const inspectorHead = create('div', 'qcb-panel__head');
  const inspectorTitle = create('h2', 'qcb-panel__title', 'Job inspector');
  const inspectorJobLabel = create('span', 'qcb-mono qcb-muted', 'No job selected');
  inspectorHead.append(inspectorTitle, inspectorJobLabel);
  const tabsBar = create('div', 'qcb-tabs');
  tabsBar.setAttribute('role', 'tablist');
  const tabBody = create('div', 'qcb-tab-body');
  inspectorPanel.append(inspectorHead, tabsBar, tabBody);

  rightCol.append(queuePanel, inspectorPanel);
  main.append(leftCol, rightCol);

  const statusEl = create('div', 'qcb-status', 'Ready.');
  statusEl.setAttribute('role', 'status');
  statusEl.setAttribute('aria-live', 'polite');

  view.append(header, main, statusEl);
  root.appendChild(view);

  // --- Status / notification ----------------------------------------------
  const ctxHooks = ctx as { setStatus?: unknown; notify?: unknown };
  function setStatus(message: string, tone: Tone = 'neutral'): void {
    statusEl.textContent = message;
    statusEl.className = `qcb-status qcb-status--${tone}`;
    try {
      if (typeof ctxHooks.setStatus === 'function') {
        (ctxHooks.setStatus as (text: string, tone?: string) => unknown)(message, tone);
      } else if (typeof ctxHooks.notify === 'function') {
        // A16 ShellContext.notify(text, NotifyOptions) — pass an options object.
        (ctxHooks.notify as (text: string, options?: { tone?: string; toast?: boolean }) => unknown)(message, {
          tone,
          toast: tone === 'danger' || tone === 'warning',
        });
      }
    } catch {
      // host status/toast hooks must not break the view
    }
  }

  // --- Editor gutter / cursor / draft persistence -------------------------
  function updateGutter(): void {
    const lines = textarea.value.split('\n');
    const numbers: string[] = [];
    for (let i = 1; i <= lines.length; i += 1) numbers.push(String(i));
    gutter.textContent = numbers.join('\n');
    gutter.scrollTop = textarea.scrollTop;
  }

  function updateCursorStatus(): void {
    const pos = textarea.selectionStart ?? 0;
    const before = textarea.value.slice(0, pos);
    const lines = before.split('\n');
    const line = lines.length;
    const column = lines[lines.length - 1].length + 1;
    cursorStatus.textContent = `Ln ${line}, Col ${column}`;
  }

  function persistDraft(): void {
    storageSet(storage, SPEC_STORAGE_KEY, textarea.value);
    storageSet(storage, EXPORTED_SPEC_KEY, textarea.value);
  }

  function schedulePreflight(): void {
    if (preflightTimer !== null) clearTimeout(preflightTimer);
    preflightTimer = setTimeout(() => {
      preflightTimer = null;
      runPreflightNow();
      renderInspector();
    }, 180);
  }

  function onSpecInput(): void {
    specSource = textarea.value;
    updateGutter();
    updateCursorStatus();
    persistDraft();
    schedulePreflight();
  }

  textarea.addEventListener('input', onSpecInput);
  textarea.addEventListener('scroll', () => {
    gutter.scrollTop = textarea.scrollTop;
  });
  textarea.addEventListener('keyup', updateCursorStatus);
  textarea.addEventListener('click', updateCursorStatus);
  textarea.addEventListener('keydown', (event: KeyboardEvent) => {
    if (event.key === 'Tab' && !event.shiftKey && !event.ctrlKey && !event.metaKey && !event.altKey) {
      event.preventDefault();
      const start = textarea.selectionStart ?? textarea.value.length;
      const end = textarea.selectionEnd ?? start;
      const value = textarea.value;
      textarea.value = `${value.slice(0, start)}  ${value.slice(end)}`;
      const caret = start + 2;
      textarea.setSelectionRange(caret, caret);
      onSpecInput();
    }
  });

  // --- Options controls ----------------------------------------------------
  function readOptionsFromControls(): CompileOptions {
    const dataset = datasetInput.value.trim();
    const opts: CompileOptions = {
      modelName: modelNameInput.value.trim(),
      quantization: quantSelect.value as Quantization,
      alignment: Number(alignSelect.value),
      includeTokenizer: includeTokenizer.checked,
      includeIndex: includeIndex.checked,
      includePatterns: includePatterns.checked,
      outputPath: outputPathInput.value.trim(),
    };
    if (dataset.length > 0) opts.datasetPath = dataset;
    return opts;
  }

  function optionsChanged(): void {
    optionsState = readOptionsFromControls();
    storageSet(storage, OPTIONS_STORAGE_KEY, JSON.stringify(optionsState));
    renderHeaderState();
  }

  function applyOptionsToControls(opts: CompileOptions): void {
    optionsState = { ...opts };
    modelNameInput.value = opts.modelName;
    outputPathInput.value = opts.outputPath;
    quantSelect.value = opts.quantization;
    if (!Array.from(alignSelect.options).some((option) => option.value === String(opts.alignment))) {
      const opt = create('option', '', String(opts.alignment));
      opt.value = String(opts.alignment);
      alignSelect.appendChild(opt);
    }
    alignSelect.value = String(opts.alignment);
    includeTokenizer.checked = opts.includeTokenizer;
    includeIndex.checked = opts.includeIndex;
    includePatterns.checked = opts.includePatterns;
    datasetInput.value = opts.datasetPath ?? '';
    storageSet(storage, OPTIONS_STORAGE_KEY, JSON.stringify(optionsState));
  }

  modelNameInput.addEventListener('input', () => {
    const prevDefault = `compiled/${sanitizeModelName(optionsState.modelName) || 'qwan-model'}.qbin`;
    const nextName = modelNameInput.value;
    if (!outputTouched && outputPathInput.value.trim() === prevDefault) {
      outputPathInput.value = `compiled/${sanitizeModelName(nextName) || 'qwan-model'}.qbin`;
    }
    optionsChanged();
  });
  outputPathInput.addEventListener('input', () => {
    outputTouched = true;
    optionsChanged();
  });
  quantSelect.addEventListener('change', optionsChanged);
  alignSelect.addEventListener('change', optionsChanged);
  includeTokenizer.addEventListener('change', optionsChanged);
  includeIndex.addEventListener('change', optionsChanged);
  includePatterns.addEventListener('change', optionsChanged);
  datasetInput.addEventListener('input', optionsChanged);

  // --- Preflight -----------------------------------------------------------
  function runPreflightNow(): void {
    draftPreflight = preflightSpec(textarea.value, {
      file: `${optionsState.modelName || 'model'}.qspec`,
    });
    renderHeaderState();
    renderInspector();
  }

  // --- Click-to-line -------------------------------------------------------
  function gotoDiagnostic(diag: Diagnostic): void {
    if (diag.line === undefined || diag.line < 1 || diag.file === 'bridge' || diag.file === 'options') {
      setStatus(`${diag.code}: ${diag.message}`, diag.severity === 'error' ? 'danger' : diag.severity === 'warning' ? 'warning' : 'info');
      return;
    }
    const line = Math.max(1, diag.line);
    const column = Math.max(1, diag.column ?? 1);
    const lines = textarea.value.split('\n');
    const targetLine = Math.min(line, lines.length);
    let offset = 0;
    for (let i = 0; i < targetLine - 1; i += 1) offset += lines[i].length + 1;
    offset += Math.min(column - 1, lines[targetLine - 1].length);
    textarea.focus();
    textarea.setSelectionRange(offset, offset);
    const docWindow = doc.defaultView;
    const lineHeight = docWindow ? parseFloat(docWindow.getComputedStyle(textarea).lineHeight) || 20 : 20;
    const visibleLines = Math.max(1, Math.floor(textarea.clientHeight / lineHeight));
    const targetScrollLine = Math.max(0, targetLine - Math.floor(visibleLines / 2));
    textarea.scrollTop = targetScrollLine * lineHeight;
    gutter.scrollTop = textarea.scrollTop;
    updateCursorStatus();
    setStatus(`Jumped to ${formatDiagnosticLocation(diag)}.`, diag.severity === 'error' ? 'danger' : 'info');
  }

  // --- Compile / cancel / queue actions ------------------------------------
  function startCompile(): void {
    const opts = readOptionsFromControls();
    const validation = validateCompileOptions(opts);
    if (!validation.ok) {
      setStatus(`Invalid compile options: ${validation.errors.join('; ')}`, 'danger');
      return;
    }
    optionsState = validation.value;
    storageSet(storage, OPTIONS_STORAGE_KEY, JSON.stringify(optionsState));
    persistDraft();
    try {
      const job = queue.enqueue(textarea.value, validation.value, {
        transport: transports[transportKind],
      });
      selectedJobId = job.id;
      activeTab = 'diagnostics';
      setStatus(`Queued ${job.id} via ${transports[transportKind].label}.`, 'accent');
      renderAll();
    } catch (error) {
      setStatus(`Could not queue build: ${error instanceof Error ? error.message : String(error)}`, 'danger');
    }
  }

  function cancelSelectedJob(): void {
    const job = selectedJobId ? queue.getJob(selectedJobId) : undefined;
    const target = job && (job.state === BuildState.Running || job.state === BuildState.Queued)
      ? job
      : queue.getJobs().find((candidate) => candidate.state === BuildState.Running || candidate.state === BuildState.Queued);
    if (!target) {
      setStatus('No queued or running job to cancel.', 'neutral');
      return;
    }
    selectedJobId = target.id;
    const ok = queue.cancel(target.id, 'Canceled from compiler view');
    setStatus(ok ? `Cancellation requested for ${target.id}.` : `Could not cancel ${target.id}.`, ok ? 'warning' : 'danger');
  }

  function exportCurrentSpec(): void {
    specSource = textarea.value;
    persistDraft();
    publishModelSpec(specSource, optionsState, win, storage);
  }

  function importSpec(nextSpec: string, sourceLabel = 'external'): void {
    specSource = nextSpec;
    textarea.value = nextSpec;
    updateGutter();
    updateCursorStatus();
    persistDraft();
    runPreflightNow();
    setStatus(`Imported model spec from ${sourceLabel}; saved to qwan.modelSpec.`, 'accent');
  }

  // --- Window event bridge (A17 graph view export) -------------------------
  const onSpecExportEvent = (event: Event): void => {
    if (disposed) return;
    const detail = (event as CustomEvent<unknown>).detail;
    if (detail && typeof detail === 'object' && (detail as { source?: unknown }).source === 'compiler-bridge') return;
    if (typeof detail === 'string') {
      importSpec(detail, 'qwan:spec-export');
      return;
    }
    if (detail && typeof detail === 'object' && typeof (detail as { spec?: unknown }).spec === 'string') {
      importSpec((detail as { spec: string }).spec, 'qwan:spec-export');
      const incomingOptions = (detail as { options?: unknown }).options;
      if (incomingOptions && typeof incomingOptions === 'object' && !Array.isArray(incomingOptions)) {
        const merged = sanitizeStoredOptions({ ...optionsState, ...(incomingOptions as Record<string, unknown>) });
        applyOptionsToControls(merged);
        outputTouched = merged.outputPath !== `compiled/${sanitizeModelName(merged.modelName)}.qbin`;
        renderHeaderState();
      }
      return;
    }
    // Event with no spec payload: treat as an export request for the current spec.
    exportCurrentSpec();
    setStatus('Published current spec to qwan.modelSpec (qwan:spec-export request).', 'accent');
  };
  if (win) {
    try {
      win.addEventListener(SPEC_EXPORT_EVENT, onSpecExportEvent as EventListener);
    } catch {
      // ignore environments without event dispatch
    }
  }

  // --- Queue subscription + persistence ------------------------------------
  function scheduleQueuePersist(): void {
    if (persistScheduled || disposed) return;
    persistScheduled = true;
    queueMicrotask(() => {
      persistScheduled = false;
      if (disposed) return;
      queue.saveToStorage(storage, QUEUE_STORAGE_KEY);
    });
  }

  const unsubscribeQueue = queue.subscribe((_snapshot: QueueSnapshot, event: QueueEvent) => {
    if (disposed) return;
    if (event.type === 'job-result' && event.jobId === selectedJobId) {
      activeTab = 'result';
    } else if (event.type === 'job-error' && event.jobId === selectedJobId) {
      activeTab = 'diagnostics';
    }
    if (selectedJobId && !queue.getJob(selectedJobId)) {
      const jobs = queue.getJobs();
      selectedJobId = jobs.length > 0 ? jobs[jobs.length - 1].id : null;
    }
    scheduleQueuePersist();
    renderAll();
  });

  // --- Transport / slots handlers ------------------------------------------
  transportSelect.addEventListener('change', () => {
    const requested = transportSelect.value;
    if (!isTransportId(requested)) return;
    if (requested === transportKind) return;
    if (!queue.setTransport(transports[requested])) {
      transportSelect.value = transportKind;
      setStatus('Cannot switch transport while a job is running.', 'warning');
      return;
    }
    transportKind = requested;
    storageSet(storage, TRANSPORT_STORAGE_KEY, transportKind);
    setStatus(`Transport set to ${transports[transportKind].label}${transports[transportKind].preview ? ' (preview only)' : ''}.`, transports[transportKind].preview ? 'warning' : 'accent');
    renderHeaderState();
  });

  slotsSelect.addEventListener('change', () => {
    const value = Number(slotsSelect.value);
    if (Number.isFinite(value)) queue.setMaxConcurrency(value);
  });

  // --- Rendering -----------------------------------------------------------
  function renderHeaderState(): void {
    const activeTransport = transports[transportKind];
    transportBadge.textContent = activeTransport.preview ? 'PREVIEW ONLY' : activeTransport.label;
    transportBadge.className = `qcb-badge ${activeTransport.preview ? 'qcb-badge--preview' : 'qcb-badge--native'}`;
    transportBadge.title = activeTransport.preview
      ? 'In-process preview transport: no native compiler is executed.'
      : 'Native compile bridge transport.';

    const counts = countDiagnostics(draftPreflight.diagnostics);
    if (counts.errors > 0) {
      preflightBadge.textContent = `Preflight: ${counts.errors} error${counts.errors === 1 ? '' : 's'}`;
      preflightBadge.className = 'qcb-badge qcb-badge--danger';
    } else if (counts.warnings > 0) {
      preflightBadge.textContent = `Preflight: ${counts.warnings} warning${counts.warnings === 1 ? '' : 's'}`;
      preflightBadge.className = 'qcb-badge qcb-badge--warning';
    } else {
      preflightBadge.textContent = 'Preflight: OK';
      preflightBadge.className = 'qcb-badge qcb-badge--success';
    }
    const summary = draftPreflight.summary;
    const parts = [
      summary.version ? `version ${summary.version}` : 'no version',
      `${summary.symbols.length} symbol${summary.symbols.length === 1 ? '' : 's'}`,
      summary.unresolvedReferences.length > 0 ? `${summary.unresolvedReferences.length} unresolved` : 'no unresolved refs',
      `${summary.references.length} ref${summary.references.length === 1 ? '' : 's'}`,
    ];
    specSummary.textContent = parts.join(' · ');

    const selected = selectedJobId ? queue.getJob(selectedJobId) : undefined;
    const canCancel = Boolean(
      selected && (selected.state === BuildState.Queued || selected.state === BuildState.Running),
    ) || queue.getJobs().some((job) => job.state === BuildState.Queued || job.state === BuildState.Running);
    cancelBtn.disabled = !canCancel;
    const anyTerminal = queue.getJobs().some(
      (job) => job.state === BuildState.Ok || job.state === BuildState.Error || job.state === BuildState.Canceled,
    );
    clearBtn.disabled = !anyTerminal;
  }

  function makeStateBadge(job: BuildJob): HTMLSpanElement {
    const badge = create('span', `qcb-badge qcb-state qcb-state--${job.state}`, buildStateLabel(job.state));
    badge.title = job.stageMessage || job.stage;
    return badge;
  }

  function renderQueue(): void {
    const jobs = queue.getJobs();
    const running = queue.runningCount();
    const queued = queue.queuedCount();
    queueCounts.textContent = `${jobs.length} job${jobs.length === 1 ? '' : 's'} · ${running} running · ${queued} queued`;
    if (slotsSelect.value !== String(queue.getMaxConcurrency())) {
      if (!Array.from(slotsSelect.options).some((option) => option.value === String(queue.getMaxConcurrency()))) {
        const opt = create('option', '', `${queue.getMaxConcurrency()} slots`);
        opt.value = String(queue.getMaxConcurrency());
        slotsSelect.appendChild(opt);
      }
      slotsSelect.value = String(queue.getMaxConcurrency());
    }

    while (queueList.firstChild) queueList.removeChild(queueList.firstChild);
    if (jobs.length === 0) {
      const empty = create('div', 'qcb-empty');
      empty.append(
        create('strong', '', 'No builds yet.'),
        create('span', 'qcb-muted', 'Click Compile to enqueue a job. Preview transport produces a deterministic manifest without running the native compiler.'),
      );
      queueList.appendChild(empty);
      return;
    }

    const ordered = jobs.slice().reverse();
    for (const job of ordered) {
      const row = create('div', `qcb-job qcb-job--${job.state}${job.id === selectedJobId ? ' qcb-job--selected' : ''}`);
      row.setAttribute('role', 'listitem');
      row.tabIndex = 0;
      row.dataset.jobId = job.id;
      const select = (): void => {
        selectedJobId = job.id;
        renderQueue();
        renderInspector();
        renderHeaderState();
      };
      row.addEventListener('click', select);
      row.addEventListener('keydown', (event: KeyboardEvent) => {
        if (event.key === 'Enter' || event.key === ' ') {
          event.preventDefault();
          select();
        }
      });

      const top = create('div', 'qcb-job__top');
      top.append(
        create('span', 'qcb-job__id qcb-mono', job.id),
        create('span', 'qcb-job__name', job.request.options.modelName || '(unnamed)'),
        makeStateBadge(job),
      );
      if (job.preview === true) {
        top.appendChild(create('span', 'qcb-badge qcb-badge--preview', 'PREVIEW'));
      }
      if (job.attempts > 1) top.appendChild(create('span', 'qcb-muted qcb-mono', `attempt ${job.attempts}`));

      const meta = create('div', 'qcb-job__meta');
      meta.textContent = `${job.transportLabel} · ${job.request.options.quantization} · align ${job.request.options.alignment} · ${job.stageMessage || job.stage}`;

      const progressWrap = create('div', 'qcb-progress');
      const progressOuter = create('div', 'qcb-progress__track');
      progressOuter.setAttribute('role', 'progressbar');
      progressOuter.setAttribute('aria-valuemin', '0');
      progressOuter.setAttribute('aria-valuemax', '100');
      const pct = Math.round(job.progress * 100);
      progressOuter.setAttribute('aria-valuenow', String(pct));
      const fill = create('div', 'qcb-progress__fill');
      fill.style.width = `${pct}%`;
      progressOuter.appendChild(fill);
      progressWrap.append(progressOuter, create('span', 'qcb-progress__label qcb-mono', `${pct}%`));

      const actions = create('div', 'qcb-job__actions');
      const addAction = (label: string, cls: string, fn: () => void, title?: string): void => {
        const btn = createButton(label, `qcb-btn--sm ${cls}`, (event) => {
          event.stopPropagation();
          fn();
        }, title);
        btn.addEventListener('keydown', (event: KeyboardEvent) => event.stopPropagation());
        actions.appendChild(btn);
      };
      if (job.state === BuildState.Queued) {
        addAction('Start', 'qcb-btn--secondary', () => queue.start(job.id), 'Start this queued job now');
        addAction('Cancel', 'qcb-btn--danger', () => queue.cancel(job.id, 'Canceled from queue list'));
      } else if (job.state === BuildState.Running) {
        addAction('Cancel', 'qcb-btn--danger', () => queue.cancel(job.id, 'Canceled from queue list'));
      } else if (job.state === BuildState.Error || job.state === BuildState.Canceled) {
        addAction('Retry', 'qcb-btn--secondary', () => {
          const ok = queue.retry(job.id, transports[transportKind]);
          setStatus(ok ? `Re-queued ${job.id}.` : `Could not retry ${job.id}.`, ok ? 'info' : 'danger');
        }, 'Re-queue this job');
      } else if (job.state === BuildState.Ok) {
        const viewBtn = createButton('View result', 'qcb-btn--sm qcb-btn--ghost', (event) => {
          event.stopPropagation();
          selectedJobId = job.id;
          activeTab = 'result';
          renderAll();
        });
        viewBtn.addEventListener('keydown', (event: KeyboardEvent) => event.stopPropagation());
        actions.appendChild(viewBtn);
      }
      if (actions.childNodes.length > 0) {
        row.append(top, meta, progressWrap, actions);
      } else {
        row.append(top, meta, progressWrap);
      }
      queueList.appendChild(row);
    }
  }

  function renderDiagnosticsContent(): void {
    const selected = selectedJobId ? queue.getJob(selectedJobId) : undefined;
    const sections: Array<{ heading: string; diagnostics: Diagnostic[]; emptyText: string }> = [];
    if (selected) {
      sections.push({
        heading: `Selected job ${selected.id}`,
        diagnostics: selected.diagnostics,
        emptyText: 'No diagnostics reported for this job yet.',
      });
    }
    sections.push({
      heading: 'Live spec checks (draft)',
      diagnostics: draftPreflight.diagnostics,
      emptyText: 'No preflight diagnostics — spec looks structurally sound.',
    });
    for (const section of sections) {
      const group = create('div', 'qcb-diag-group');
      group.appendChild(create('h3', 'qcb-subhead', `${section.heading} (${section.diagnostics.length})`));
      if (section.diagnostics.length === 0) {
        group.appendChild(create('p', 'qcb-empty-inline', section.emptyText));
        tabBody.appendChild(group);
        continue;
      }
      const list = create('ul', 'qcb-diag-list');
      for (const diag of section.diagnostics) {
        const item = create('li', 'qcb-diag-item');
        const btn = create('button', `qcb-diag qcb-diag--${diag.severity}`);
        btn.type = 'button';
        btn.title = 'Click to jump to this line in the spec editor';
        const top = create('div', 'qcb-diag__top');
        top.append(
          create('span', 'qcb-diag__code qcb-mono', diag.code),
          create('span', 'qcb-diag__loc qcb-mono qcb-muted', formatDiagnosticLocation(diag)),
        );
        btn.append(top, create('div', 'qcb-diag__message', diag.message));
        btn.addEventListener('click', () => gotoDiagnostic(diag));
        item.appendChild(btn);
        list.appendChild(item);
      }
      group.appendChild(list);
      tabBody.appendChild(group);
    }
  }

  function renderSectionsTable(sections: readonly SectionSummary[]): HTMLElement {
    const wrap = create('div', 'qcb-table-wrap');
    const table = create('table', 'qcb-table');
    const thead = create('thead');
    const headRow = create('tr');
    for (const heading of ['ID', 'Section', 'Kind', 'Offset', 'Size', 'Count', 'Align', 'CRC32C']) {
      headRow.appendChild(create('th', '', heading));
    }
    thead.appendChild(headRow);
    const tbody = create('tbody');
    for (const section of sections) {
      const tr = create('tr');
      const cells: Array<[string, string]> = [
        [String(section.id), 'qcb-mono'],
        [section.name, ''],
        [String(section.kind), 'qcb-mono'],
        [String(section.offset), 'qcb-mono qcb-num'],
        [String(section.size), 'qcb-mono qcb-num'],
        [String(section.count), 'qcb-mono qcb-num'],
        [String(section.alignment), 'qcb-mono qcb-num'],
        [section.crc32c, 'qcb-mono'],
      ];
      for (const [text, cls] of cells) {
        const td = create('td', cls, text);
        tr.appendChild(td);
      }
      tbody.appendChild(tr);
    }
    table.append(thead, tbody);
    wrap.appendChild(table);
    return wrap;
  }

  function renderResultContent(): void {
    const selected = selectedJobId ? queue.getJob(selectedJobId) : undefined;
    if (!selected) {
      tabBody.appendChild(create('p', 'qcb-empty-inline', 'No job selected. Compile a spec to inspect its result and manifest.'));
      return;
    }
    if (selected.state === BuildState.Error && selected.error) {
      const box = create('div', 'qcb-error-box');
      box.appendChild(create('div', 'qcb-error-box__code qcb-mono', `Error ${selected.error.code}`));
      box.appendChild(create('div', 'qcb-error-box__message', selected.error.message));
      if (selected.error.detail) {
        const pre = create('pre', 'qcb-pre', selected.error.detail);
        box.appendChild(pre);
      }
      tabBody.appendChild(box);
      return;
    }
    if (!selected.result) {
      const messages: Record<string, string> = {
        [BuildState.Queued]: 'Job is queued and has not produced a result yet.',
        [BuildState.Running]: 'Job is running; result and manifest will appear when it completes.',
        [BuildState.Canceled]: `Job was canceled${selected.cancelReason ? `: ${selected.cancelReason}` : '.'}`,
      };
      tabBody.appendChild(create('p', 'qcb-empty-inline', messages[selected.state] ?? 'No result available.'));
      return;
    }
    const result = selected.result;
    if (result.preview) {
      const banner = create('div', 'qcb-preview-banner');
      banner.appendChild(create('strong', '', 'PREVIEW ONLY'));
      banner.appendChild(
        create(
          'span',
          '',
          result.previewLabel ?? 'No native compiler was executed; sizes and checksums are deterministic estimates.',
        ),
      );
      tabBody.appendChild(banner);
    }

    const metaGrid = create('dl', 'qcb-meta-grid');
    const addMeta = (term: string, value: string, mono = false): void => {
      const dt = create('dt', '', term);
      const dd = create('dd', mono ? 'qcb-mono' : '', value);
      metaGrid.append(dt, dd);
    };
    addMeta('Output path', result.outputPath, true);
    addMeta('Backend', result.backend);
    addMeta('Size', formatBytes(result.size));
    addMeta('Sections', String(result.sections.length));
    addMeta('File CRC32C', result.checksums.fileCrc32c, true);
    addMeta('File CRC32', result.checksums.fileCrc32, true);
    if (result.checksums.headerCrc32c) addMeta('Header CRC32C', result.checksums.headerCrc32c, true);
    if (result.checksums.directoryCrc32c) addMeta('Directory CRC32C', result.checksums.directoryCrc32c, true);
    if (result.checksums.footerCrc32c) addMeta('Footer CRC32C', result.checksums.footerCrc32c, true);
    tabBody.appendChild(metaGrid);

    tabBody.appendChild(create('h3', 'qcb-subhead', 'Sections'));
    tabBody.appendChild(renderSectionsTable(result.sections));

    const manifestDetails = create('details', 'qcb-details');
    const summary = create('summary', '', 'Manifest JSON');
    const manifestPre = create('pre', 'qcb-pre qcb-manifest-json', JSON.stringify(result.manifest, null, 2));
    const copyRow = create('div', 'qcb-copy-row');
    const copyBtn = createButton('Copy manifest JSON', 'qcb-btn--sm qcb-btn--ghost', () => {
      const text = JSON.stringify(result.manifest, null, 2);
      const nav = win?.navigator;
      if (nav && nav.clipboard && typeof nav.clipboard.writeText === 'function') {
        nav.clipboard.writeText(text).then(
          () => setStatus('Manifest JSON copied to clipboard.', 'success'),
          () => setStatus('Clipboard unavailable; select the manifest JSON manually.', 'warning'),
        );
      } else {
        setStatus('Clipboard unavailable; select the manifest JSON manually.', 'warning');
      }
    });
    copyRow.appendChild(copyBtn);
    manifestDetails.append(summary, copyRow, manifestPre);
    tabBody.appendChild(manifestDetails);

    if (result.manifest.notes && result.manifest.notes.length > 0) {
      const notes = create('ul', 'qcb-notes');
      for (const note of result.manifest.notes) notes.appendChild(create('li', '', note));
      tabBody.appendChild(notes);
    }
  }

  function renderLogsContent(): void {
    const selected = selectedJobId ? queue.getJob(selectedJobId) : undefined;
    if (!selected) {
      tabBody.appendChild(create('p', 'qcb-empty-inline', 'No job selected. Build logs appear here.'));
      return;
    }
    if (selected.logs.length === 0) {
      tabBody.appendChild(create('p', 'qcb-empty-inline', 'No logs for this job yet.'));
      return;
    }
    const logList = create('div', 'qcb-log-list');
    for (const entry of selected.logs) {
      const line = create('div', `qcb-log qcb-log--${entry.level}`);
      line.append(
        create('span', 'qcb-log__time qcb-mono', formatLogTime(entry.timestamp)),
        create('span', 'qcb-log__level qcb-mono', entry.level.toUpperCase()),
        create('span', 'qcb-log__message', entry.message),
      );
      logList.appendChild(line);
    }
    tabBody.appendChild(logList);
    queueMicrotask(() => {
      logList.scrollTop = logList.scrollHeight;
    });
  }

  function renderInspector(): void {
    const selected = selectedJobId ? queue.getJob(selectedJobId) : undefined;
    inspectorJobLabel.textContent = selected
      ? `${selected.id} · ${buildStateLabel(selected.state)}${selected.preview ? ' · PREVIEW' : ''}`
      : 'No job selected';

    const jobDiagCount = selected ? selected.diagnostics.length : 0;
    const logCount = selected ? selected.logs.length : 0;
    const tabs: Array<{ id: InspectorTab; label: string }> = [
      { id: 'diagnostics', label: `Diagnostics (${jobDiagCount + draftPreflight.diagnostics.length})` },
      { id: 'result', label: 'Result / manifest' },
      { id: 'logs', label: `Logs (${logCount})` },
    ];
    while (tabsBar.firstChild) tabsBar.removeChild(tabsBar.firstChild);
    for (const tab of tabs) {
      const btn = create('button', `qcb-tab${tab.id === activeTab ? ' qcb-tab--active' : ''}`, tab.label);
      btn.type = 'button';
      btn.setAttribute('role', 'tab');
      btn.setAttribute('aria-selected', tab.id === activeTab ? 'true' : 'false');
      btn.addEventListener('click', () => {
        activeTab = tab.id;
        renderInspector();
      });
      tabsBar.appendChild(btn);
    }

    while (tabBody.firstChild) tabBody.removeChild(tabBody.firstChild);
    if (activeTab === 'diagnostics') renderDiagnosticsContent();
    else if (activeTab === 'result') renderResultContent();
    else renderLogsContent();
  }

  function renderAll(): void {
    if (disposed) return;
    renderHeaderState();
    renderQueue();
    renderInspector();
  }

  // Initial paint + initial preflight
  updateGutter();
  updateCursorStatus();
  renderAll();

  // Keep localStorage queue in sync when the page unloads.
  const onBeforeUnload = (): void => {
    if (!disposed) queue.saveToStorage(storage, QUEUE_STORAGE_KEY);
  };
  if (win) {
    try {
      win.addEventListener('beforeunload', onBeforeUnload);
    } catch {
      // ignore
    }
  }

  let destroyed = false;
  const destroy = (): void => {
    if (destroyed) return;
    destroyed = true;
    disposed = true;
    if (preflightTimer !== null) {
      clearTimeout(preflightTimer);
      preflightTimer = null;
    }
    queue.saveToStorage(storage, QUEUE_STORAGE_KEY);
    unsubscribeQueue();
    queue.dispose();
    if (win) {
      try {
        win.removeEventListener(SPEC_EXPORT_EVENT, onSpecExportEvent as EventListener);
      } catch {
        // ignore
      }
      try {
        win.removeEventListener('beforeunload', onBeforeUnload);
      } catch {
        // ignore
      }
    }
    if (view.parentNode === root) root.removeChild(view);
    else if (view.parentNode) view.parentNode.removeChild(view);
  };

  const handle: ViewHandle = {
    element: view,
    root: view,
    queue,
    get transportKind(): TransportId {
      return transportKind;
    },
    getSpec(): string {
      return textarea.value;
    },
    setSpec(spec: string): void {
      importSpec(String(spec), 'ViewHandle.setSpec');
    },
    getOptions(): CompileOptions {
      return { ...readOptionsFromControls() };
    },
    setOptions(patch: Partial<CompileOptions>): void {
      const merged = sanitizeStoredOptions({ ...readOptionsFromControls(), ...patch });
      applyOptionsToControls(merged);
      outputTouched = merged.outputPath !== `compiled/${sanitizeModelName(merged.modelName)}.qbin`;
      runPreflightNow();
      renderAll();
    },
    exportModelSpec(): void {
      exportCurrentSpec();
    },
    destroy,
    dispose: destroy,
    unmount: destroy,
  };

  return handle;
}

export default { mount };

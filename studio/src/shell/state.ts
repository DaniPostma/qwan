/**
 * QWAN Studio app state, persistence and typed event bus.
 * State is immutable between updates; setState shallow-merges a patch,
 * persists the durable subset to localStorage (with in-memory fallback),
 * then notifies subscribers and emits `state:change`.
 */

import { STORAGE_KEYS, storageGet, storageSet } from '../design/storage.js';
import { isThemeName, systemTheme, type ThemeName, type Tone } from '../design/tokens.js';

export type { ThemeName, Tone } from '../design/tokens.js';

export type RouteId = 'home' | 'graph' | 'compiler' | 'train' | 'inspect';

export type CommandRunSource = 'palette' | 'shortcut' | 'api' | 'button';

export interface BankInfo {
  id: string;
  name: string;
  /** Filesystem or URL path when known. */
  path?: string;
  format?: string;
  sizeBytes?: number;
  tensorCount?: number;
  nodeCount?: number;
  /** Free-form lifecycle state, e.g. 'ready' | 'loading' | 'missing' | 'error'. */
  status?: string;
  detail?: string;
}

export interface ModelSpecInfo {
  name: string;
  path?: string;
  source?: string;
  summary?: string;
  target?: string;
  updatedAt?: number;
  dirty?: boolean;
}

export interface StatusMessage {
  id: string;
  text: string;
  tone: Tone;
  timestamp: number;
}

export interface AppState {
  theme: ThemeName;
  activeBank: BankInfo | null;
  modelSpec: ModelSpecInfo | null;
  sidebarCollapsed: boolean;
  rightPanelOpen: boolean;
  statusMessages: StatusMessage[];
}

export type StateListener = (state: Readonly<AppState>, changed: ReadonlyArray<keyof AppState>) => void;

export type StatePatch = Partial<AppState> | ((state: Readonly<AppState>) => Partial<AppState> | void);

export const MAX_STATUS_MESSAGES = 50;

/* ------------------------------------------------------------------ */
/* Event bus                                                           */
/* ------------------------------------------------------------------ */

export interface ShellEventMap {
  'state:change': { state: Readonly<AppState>; changed: ReadonlyArray<keyof AppState> };
  'theme:change': { theme: ThemeName };
  'bank:change': { bank: BankInfo | null };
  'model-spec:change': { spec: ModelSpecInfo | null };
  'status:message': { message: StatusMessage };
  'route:change': { from: RouteId | null; to: RouteId; path: string };
  'route:error': { path: string; route: RouteId | null; error: Error };
  'view:ready': { route: RouteId };
  'view:unmounted': { route: RouteId };
  'panel:change': { open: boolean; custom: boolean };
  'command:run': { id: string; source: CommandRunSource };
  'command:register': { id: string };
}

type UnknownHandler = (payload: unknown) => void;

export class EventBus<Events extends object> {
  private readonly listeners = new Map<keyof Events, Set<UnknownHandler>>();

  /** Subscribe to an event. Returns an unsubscribe function. */
  on<K extends keyof Events>(type: K, handler: (payload: Events[K]) => void): () => void {
    let set = this.listeners.get(type);
    if (!set) {
      set = new Set<UnknownHandler>();
      this.listeners.set(type, set);
    }
    const wrapped = handler as unknown as UnknownHandler;
    set.add(wrapped);
    return () => {
      const current = this.listeners.get(type);
      if (!current) return;
      current.delete(wrapped);
      if (current.size === 0) this.listeners.delete(type);
    };
  }

  once<K extends keyof Events>(type: K, handler: (payload: Events[K]) => void): () => void {
    const off = this.on(type, (payload) => {
      off();
      handler(payload);
    });
    return off;
  }

  off<K extends keyof Events>(type: K, handler: (payload: Events[K]) => void): void {
    const set = this.listeners.get(type);
    if (set) {
      set.delete(handler as unknown as UnknownHandler);
      if (set.size === 0) this.listeners.delete(type);
    }
  }

  emit<K extends keyof Events>(type: K, payload: Events[K]): void {
    const set = this.listeners.get(type);
    if (!set || set.size === 0) return;
    for (const handler of Array.from(set)) {
      try {
        handler(payload);
      } catch (error) {
        console.error(`[QWAN Studio] listener for "${String(type)}" failed`, error);
      }
    }
  }

  clear(): void {
    this.listeners.clear();
  }
}

/* ------------------------------------------------------------------ */
/* Persistence + initial state                                         */
/* ------------------------------------------------------------------ */

const PERSISTED_KEYS: ReadonlyArray<keyof AppState> = [
  'theme',
  'activeBank',
  'modelSpec',
  'sidebarCollapsed',
  'rightPanelOpen',
];

function isRecord(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function optionalString(value: unknown): string | undefined {
  return typeof value === 'string' && value.length > 0 ? value : undefined;
}

function optionalNumber(value: unknown): number | undefined {
  return typeof value === 'number' && Number.isFinite(value) ? value : undefined;
}

function sanitizeBank(value: unknown): BankInfo | null {
  if (!isRecord(value)) return null;
  const name = optionalString(value.name);
  const id = optionalString(value.id) ?? name;
  if (!name || !id) return null;
  const bank: BankInfo = { id, name };
  const path = optionalString(value.path);
  const format = optionalString(value.format);
  const status = optionalString(value.status);
  const detail = optionalString(value.detail);
  const sizeBytes = optionalNumber(value.sizeBytes);
  const tensorCount = optionalNumber(value.tensorCount);
  const nodeCount = optionalNumber(value.nodeCount);
  if (path !== undefined) bank.path = path;
  if (format !== undefined) bank.format = format;
  if (status !== undefined) bank.status = status;
  if (detail !== undefined) bank.detail = detail;
  if (sizeBytes !== undefined) bank.sizeBytes = sizeBytes;
  if (tensorCount !== undefined) bank.tensorCount = tensorCount;
  if (nodeCount !== undefined) bank.nodeCount = nodeCount;
  return bank;
}

function sanitizeSpec(value: unknown): ModelSpecInfo | null {
  if (!isRecord(value)) return null;
  const name = optionalString(value.name);
  if (!name) return null;
  const spec: ModelSpecInfo = { name };
  const path = optionalString(value.path);
  const source = optionalString(value.source);
  const summary = optionalString(value.summary);
  const target = optionalString(value.target);
  const updatedAt = optionalNumber(value.updatedAt);
  if (path !== undefined) spec.path = path;
  if (source !== undefined) spec.source = source;
  if (summary !== undefined) spec.summary = summary;
  if (target !== undefined) spec.target = target;
  if (updatedAt !== undefined) spec.updatedAt = updatedAt;
  if (typeof value.dirty === 'boolean') spec.dirty = value.dirty;
  return spec;
}

function defaultRightPanelOpen(): boolean {
  if (typeof window === 'undefined') return true;
  return window.innerWidth >= 1100;
}

/** Fresh state with system-preferred theme and no persisted data. */
export function createDefaultState(): AppState {
  return {
    theme: systemTheme(),
    activeBank: null,
    modelSpec: null,
    sidebarCollapsed: false,
    rightPanelOpen: defaultRightPanelOpen(),
    statusMessages: [],
  };
}

/** Build initial state from localStorage, tolerating malformed/legacy data. */
export function loadInitialState(): AppState {
  const state = createDefaultState();
  const raw = storageGet(STORAGE_KEYS.studioState);
  if (!raw) return state;
  try {
    const parsed: unknown = JSON.parse(raw);
    if (!isRecord(parsed)) return state;
    if (isThemeName(parsed.theme)) state.theme = parsed.theme;
    state.activeBank = sanitizeBank(parsed.activeBank);
    state.modelSpec = sanitizeSpec(parsed.modelSpec);
    if (typeof parsed.sidebarCollapsed === 'boolean') state.sidebarCollapsed = parsed.sidebarCollapsed;
    if (typeof parsed.rightPanelOpen === 'boolean') state.rightPanelOpen = parsed.rightPanelOpen;
  } catch {
    // Corrupt payload: keep safe defaults (and overwrite on next change).
  }
  return state;
}

function persistState(state: AppState): void {
  const snapshot = {
    version: 2,
    theme: state.theme,
    activeBank: state.activeBank,
    modelSpec: state.modelSpec,
    sidebarCollapsed: state.sidebarCollapsed,
    rightPanelOpen: state.rightPanelOpen,
  };
  try {
    storageSet(STORAGE_KEYS.studioState, JSON.stringify(snapshot));
  } catch {
    // storageSet already falls back to memory; serialization should not fail for this shape.
  }
}

/* ------------------------------------------------------------------ */
/* State store                                                         */
/* ------------------------------------------------------------------ */

export class StateStore {
  private state: AppState;
  private readonly listeners = new Set<StateListener>();

  constructor(initial: AppState = loadInitialState()) {
    this.state = { ...initial, statusMessages: [...(initial.statusMessages ?? [])] };
  }

  getState(): Readonly<AppState> {
    return this.state;
  }

  setState(patch: StatePatch): void {
    const partial = typeof patch === 'function' ? patch(this.state) : patch;
    if (!partial) return;

    const next: AppState = { ...this.state };
    const changed: Array<keyof AppState> = [];
    const record = next as unknown as Record<string, unknown>;

    for (const key of Object.keys(partial) as Array<keyof AppState>) {
      if (!(key in this.state)) continue;
      const value = partial[key];
      if (value === undefined) continue;
      if (key === 'theme' && !isThemeName(value)) continue;
      if (record[key] === value) continue;
      record[key] = value;
      changed.push(key);
    }
    if (changed.length === 0) return;

    this.state = next;
    if (changed.some((key) => PERSISTED_KEYS.includes(key))) persistState(next);

    for (const listener of Array.from(this.listeners)) {
      try {
        listener(this.state, changed);
      } catch (error) {
        console.error('[QWAN Studio] state listener failed', error);
      }
    }
  }

  subscribe(listener: StateListener): () => void {
    this.listeners.add(listener);
    return () => {
      this.listeners.delete(listener);
    };
  }
}

/* ------------------------------------------------------------------ */
/* Helpers                                                             */
/* ------------------------------------------------------------------ */

let statusSeq = 0;

export function createStatusMessage(text: string, tone: Tone = 'info'): StatusMessage {
  statusSeq += 1;
  return {
    id: `status-${Date.now().toString(36)}-${statusSeq.toString(36)}`,
    text,
    tone,
    timestamp: Date.now(),
  };
}

export function appendStatusMessage(messages: ReadonlyArray<StatusMessage>, message: StatusMessage): StatusMessage[] {
  return [message, ...messages].slice(0, MAX_STATUS_MESSAGES);
}

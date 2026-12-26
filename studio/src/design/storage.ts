/**
 * Small, defensive localStorage wrapper.
 *
 * Browsers can throw on localStorage access (private mode, blocked cookies,
 * file:// origins, embedded webviews). Every helper falls back to an in-memory
 * map so the Studio keeps working for the lifetime of the page.
 */

const memory = new Map<string, string>();
let storageAvailable: boolean | null = null;

function probe(): boolean {
  if (storageAvailable !== null) return storageAvailable;
  storageAvailable = false;
  try {
    if (typeof window === 'undefined' || !window.localStorage) return false;
    const key = '__qw_probe__';
    window.localStorage.setItem(key, '1');
    window.localStorage.removeItem(key);
    storageAvailable = true;
  } catch {
    storageAvailable = false;
  }
  return storageAvailable;
}

export function storageGet(key: string): string | null {
  if (probe()) {
    try {
      const value = window.localStorage.getItem(key);
      if (value !== null) return value;
    } catch {
      // fall through to memory
    }
  }
  return memory.has(key) ? (memory.get(key) as string) : null;
}

export function storageSet(key: string, value: string): boolean {
  memory.set(key, value);
  if (!probe()) return false;
  try {
    window.localStorage.setItem(key, value);
    return true;
  } catch {
    return false;
  }
}

export function storageRemove(key: string): void {
  memory.delete(key);
  if (!probe()) return;
  try {
    window.localStorage.removeItem(key);
  } catch {
    // memory already cleared
  }
}

export function storageGetJSON<T>(key: string, fallback: T): T {
  const raw = storageGet(key);
  if (raw === null) return fallback;
  try {
    return JSON.parse(raw) as T;
  } catch {
    return fallback;
  }
}

export function storageSetJSON(key: string, value: unknown): boolean {
  try {
    return storageSet(key, JSON.stringify(value));
  } catch {
    return false;
  }
}

export const STORAGE_KEYS = {
  studioState: 'qwan.studio.state.v2',
  splitPane: 'qwan.studio.splitpane.',
} as const;

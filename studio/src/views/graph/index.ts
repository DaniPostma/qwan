/**
 * QWAN Studio — Graph / Model view (A17).
 *
 * View contract:
 *   export function mount(root: HTMLElement, ctx?: ShellContext): ViewHandle
 *
 * Self-contained: zero build-time or runtime dependencies beyond the DOM,
 * Canvas 2D and the optional design-token CSS variables from A16. Works with
 * no shell context (ctx is optional and read defensively).
 *
 * Layout: toolbar · left op palette · center canvas + status bar · right panel
 * with Inspector / Spec tabs. Below 1040px the side panels become overlay
 * drawers toggled from the toolbar.
 */

import {
  CATEGORY_FALLBACK_COLORS,
  OP_CATEGORIES,
  OP_LIST,
  categoryColorVar,
  createDemoDocument,
  createEmptyDocument,
} from './model/graph_types.js';
import { GraphStore, type GraphStoreState } from './state/graph_store.js';
import { parseSpec } from './state/spec_format.js';
import { GraphCanvas } from './canvas/graph_canvas.js';
import { createPalette, type OpPaletteHandle } from './ui/palette.js';
import { createInspector, type InspectorHandle } from './ui/inspector.js';
import { createSpecEditor, type SpecEditorHandle } from './ui/spec_editor.js';
import type { LayoutOptions, RankDir } from './layout/dagre_layout.js';

/* -------------------------------------------------------------------------- */
/* Public contracts (loose structural types; compatible with A16 shell)       */
/* -------------------------------------------------------------------------- */

export interface ShellContext {
  theme?: string;
  notify?: (message: string, kind?: 'info' | 'success' | 'warning' | 'error') => void;
  toast?: (message: string, kind?: string) => void;
  storage?: { get?: (key: string) => string | null; set?: (key: string, value: string) => void } | null;
  initialSpec?: string;
  initialDocument?: unknown;
  [key: string]: unknown;
}

export interface ViewHandle {
  id: string;
  element: HTMLElement;
  unmount: () => void;
  destroy: () => void;
  getStore: () => GraphStore;
  getSpec: () => string;
  applySpec: (text: string) => boolean;
  zoomToFit: () => void;
  refresh: () => void;
}

export const VIEW_ID = 'graph';
const STYLE_ID = 'qw-graph-view-styles';
const STORAGE_KEY_SPEC = 'qwan.studio.graph.spec.v1';

type StatusKind = 'info' | 'success' | 'warning' | 'error';
type RightTab = 'inspector' | 'spec';

/* -------------------------------------------------------------------------- */
/* Small DOM helpers                                                          */
/* -------------------------------------------------------------------------- */

function htag<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  className?: string,
  text?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (className) node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

const ICONS: Record<string, string> = {
  plus: '<path d="M7 2.5v9M2.5 7h9"/>',
  trash: '<path d="M2.5 4h9M5.5 4V2.8h3V4M4 4l.5 7.2h5L10 4M6 6.2v3.2M8 6.2v3.2"/>',
  undo: '<path d="M5 3.2 2.4 5.8 5 8.4M2.8 5.8h5.4a3 3 0 0 1 0 6H6"/>',
  redo: '<path d="M9 3.2 11.6 5.8 9 8.4M11.2 5.8H5.8a3 3 0 0 0 0 6H8"/>',
  layout: '<rect x="2" y="2.5" width="4" height="3.2" rx=".7"/><rect x="8" y="2.5" width="4" height="3.2" rx=".7"/><rect x="5" y="8.6" width="4" height="3.2" rx=".7"/><path d="M4 5.7v1.4h4V5.7M8 8.6V7.1"/>',
  fit: '<path d="M2.5 5.2V2.5h2.7M11.5 5.2V2.5H8.8M2.5 8.8v2.7h2.7M11.5 8.8v2.7H8.8"/>',
  download: '<path d="M7 2v7.2M4.2 6.5 7 9.3l2.8-2.8M2.6 11.8h8.8"/>',
  check: '<path d="M2.4 7.3 5.6 10.4 11.6 3.6"/>',
  panel: '<rect x="2" y="2.5" width="10" height="9" rx="1.2"/><path d="M2 5.2h10M5.5 5.2v6.3"/>',
  side: '<rect x="2" y="2.5" width="10" height="9" rx="1.2"/><path d="M8.6 2.5v9"/>',
  code: '<path d="M5 4.2 2.3 7 5 9.8M9 4.2 11.7 7 9 9.8M8 2.8 6 11.2"/>',
  grid: '<rect x="2" y="2.5" width="10" height="9" rx="1.2"/><path d="M2 5.5h10M2 8.5h10M5.3 2.5v9M8.7 2.5v9"/>',
  chevron: '<path d="m4 5.6 3 3 3-3"/>',
};

function makeIcon(name: string): HTMLSpanElement {
  const span = document.createElement('span');
  span.className = 'qw-gv-icon';
  span.setAttribute('aria-hidden', 'true');
  span.innerHTML = `<svg viewBox="0 0 14 14" width="14" height="14" fill="none" stroke="currentColor" stroke-width="1.35" stroke-linecap="round" stroke-linejoin="round">${ICONS[name] ?? ''}</svg>`;
  return span;
}

/* -------------------------------------------------------------------------- */
/* Styles                                                                     */
/* -------------------------------------------------------------------------- */

const VIEW_CSS = `
.qw-graph-view {
  position: relative;
  display: flex;
  flex-direction: column;
  width: 100%;
  height: 100%;
  min-height: 480px;
  min-width: 0;
  overflow: hidden;
  background: var(--qw-bg-canvas, #080c12);
  color: var(--qw-text, #e8eef6);
  font-family: var(--qw-font-sans, 'Inter', system-ui, -apple-system, 'Segoe UI', sans-serif);
  font-size: 12px;
  box-sizing: border-box;
}
.qw-graph-view *, .qw-graph-view *::before, .qw-graph-view *::after { box-sizing: border-box; }
.qw-graph-view button:focus-visible,
.qw-graph-view input:focus-visible,
.qw-graph-view select:focus-visible,
.qw-graph-view textarea:focus-visible {
  outline: 2px solid var(--qw-focus-ring, #7cefd6);
  outline-offset: 1px;
}
.qw-gv-toolbar {
  flex: 0 0 auto;
  display: flex;
  align-items: center;
  flex-wrap: wrap;
  gap: 6px;
  padding: 7px 10px;
  background: var(--qw-bg-surface, #0f1620);
  border-bottom: 1px solid var(--qw-border, rgba(148,180,214,0.16));
  position: relative;
  z-index: 20;
}
.qw-gv-brand {
  display: flex;
  align-items: center;
  gap: 8px;
  margin-right: 4px;
  padding-right: 10px;
  border-right: 1px solid var(--qw-border-subtle, rgba(148,180,214,0.1));
  height: 28px;
  min-width: 0;
}
.qw-gv-brand-dot {
  width: 9px; height: 9px; border-radius: 3px; flex: 0 0 auto;
  background: linear-gradient(135deg, var(--qw-graph-node-input, #5eb8ff), var(--qw-graph-node-op, #b49cff));
  box-shadow: 0 0 10px rgba(87, 227, 194, 0.3);
}
.qw-gv-brand-title {
  font-size: 12px; font-weight: 700; letter-spacing: 0.02em; white-space: nowrap;
}
.qw-gv-brand-sub {
  font-size: 10px; color: var(--qw-text-subtle, #6f7f94);
  font-family: var(--qw-font-mono, ui-monospace, monospace);
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis; max-width: 140px;
}
.qw-gv-group { display: flex; align-items: center; gap: 4px; }
.qw-gv-sep {
  width: 1px; height: 20px; background: var(--qw-border-subtle, rgba(148,180,214,0.1));
  margin: 0 2px;
}
.qw-gv-btn {
  display: inline-flex; align-items: center; gap: 5px;
  height: 28px; padding: 0 8px;
  border-radius: 6px;
  border: 1px solid transparent;
  background: transparent;
  color: var(--qw-text-muted, #9aa9bd);
  font: inherit; font-size: 11.5px; font-weight: 600;
  cursor: pointer; white-space: nowrap;
  transition: background 100ms ease, color 100ms ease, border-color 100ms ease;
}
.qw-gv-btn:hover:not(:disabled) {
  background: var(--qw-bg-hover, rgba(148,180,214,0.08));
  color: var(--qw-text, #e8eef6);
}
.qw-gv-btn:active:not(:disabled) { background: var(--qw-bg-active, rgba(87,227,194,0.1)); }
.qw-gv-btn:disabled { opacity: 0.38; cursor: default; }
.qw-gv-btn.is-active {
  background: var(--qw-accent-soft, rgba(87,227,194,0.12));
  color: var(--qw-accent, #57e3c2);
  border-color: var(--qw-accent-border, rgba(87,227,194,0.32));
}
.qw-gv-btn.is-primary {
  background: var(--qw-accent, #57e3c2);
  color: var(--qw-text-on-accent, #05201a);
  border-color: var(--qw-accent-border, rgba(87,227,194,0.32));
}
.qw-gv-btn.is-primary:hover:not(:disabled) {
  background: var(--qw-accent-hover, #72eed1);
  color: var(--qw-text-on-accent, #05201a);
}
.qw-gv-btn.is-danger:hover:not(:disabled) {
  color: var(--qw-danger, #ff6f7f);
  background: var(--qw-danger-soft, rgba(255,111,127,0.12));
}
.qw-gv-icon { display: inline-flex; align-items: center; justify-content: center; flex: 0 0 auto; }
.qw-gv-layout-select {
  height: 28px; padding: 0 4px 0 6px;
  border-radius: 6px;
  border: 1px solid var(--qw-border, rgba(148,180,214,0.16));
  background: var(--qw-bg-inset, #0a1018);
  color: var(--qw-text-muted, #9aa9bd);
  font: inherit; font-size: 11px; cursor: pointer;
}
.qw-gv-spacer { flex: 1 1 auto; }
.qw-gv-counts {
  font-family: var(--qw-font-mono, ui-monospace, monospace);
  font-size: 10.5px; color: var(--qw-text-subtle, #6f7f94);
  white-space: nowrap; padding: 0 4px;
}
.qw-gv-body {
  flex: 1 1 auto; min-height: 0; min-width: 0;
  display: grid;
  grid-template-columns: 214px minmax(0, 1fr) 330px;
  grid-template-rows: minmax(0, 1fr);
  position: relative;
}
.qw-gv-palette {
  min-width: 0; min-height: 0; overflow: hidden;
  border-right: 1px solid var(--qw-border, rgba(148,180,214,0.16));
  display: flex; flex-direction: column;
  background: var(--qw-bg-surface, #0f1620);
}
.qw-gv-palette > * { flex: 1 1 auto; min-height: 0; }
.qw-gv-center {
  display: flex; flex-direction: column; min-width: 0; min-height: 0;
  position: relative; background: var(--qw-graph-canvas, #090f17);
}
.qw-gv-canvas-host { flex: 1 1 auto; min-height: 0; min-width: 0; position: relative; }
.qw-gv-status {
  flex: 0 0 auto;
  display: flex; align-items: center; gap: 10px;
  height: 27px; padding: 0 10px;
  border-top: 1px solid var(--qw-border, rgba(148,180,214,0.16));
  background: var(--qw-bg-surface, #0f1620);
  color: var(--qw-text-subtle, #6f7f94);
  font-size: 10.5px;
  white-space: nowrap;
  overflow: hidden;
  font-family: var(--qw-font-mono, ui-monospace, monospace);
}
.qw-gv-status-msg {
  flex: 1 1 auto; min-width: 0; overflow: hidden; text-overflow: ellipsis;
  font-family: var(--qw-font-sans, 'Inter', system-ui, sans-serif);
  font-size: 11px;
  color: var(--qw-text-muted, #9aa9bd);
}
.qw-gv-status-item { flex: 0 0 auto; }
.qw-gv-status-badge {
  flex: 0 0 auto;
  border: 1px solid transparent;
  background: transparent;
  color: inherit;
  font: inherit;
  font-size: 10px;
  padding: 1px 6px;
  border-radius: 99px;
  cursor: pointer;
}
.qw-gv-status-badge:hover { background: var(--qw-bg-hover, rgba(148,180,214,0.08)); }
.qw-gv-status-badge.is-ok { color: var(--qw-success, #47df9a); background: var(--qw-success-soft, rgba(71,223,154,0.12)); }
.qw-gv-status-badge.is-warn { color: var(--qw-warning, #f6be5c); background: var(--qw-warning-soft, rgba(246,190,92,0.13)); }
.qw-gv-status-badge.is-error { color: var(--qw-danger, #ff6f7f); background: var(--qw-danger-soft, rgba(255,111,127,0.12)); }
.qw-gv-right {
  min-width: 0; min-height: 0;
  display: flex; flex-direction: column;
  border-left: 1px solid var(--qw-border, rgba(148,180,214,0.16));
  background: var(--qw-bg-surface, #0f1620);
  overflow: hidden;
}
.qw-gv-tabs {
  flex: 0 0 auto;
  display: flex; align-items: center; gap: 2px;
  height: 36px; padding: 0 8px;
  border-bottom: 1px solid var(--qw-border, rgba(148,180,214,0.16));
  background: var(--qw-bg-surface-raised, #131c28);
}
.qw-gv-tab {
  display: inline-flex; align-items: center; gap: 5px;
  height: 26px; padding: 0 10px;
  border-radius: 6px; border: 1px solid transparent;
  background: transparent; color: var(--qw-text-muted, #9aa9bd);
  font: inherit; font-size: 11.5px; font-weight: 600; cursor: pointer;
}
.qw-gv-tab:hover { color: var(--qw-text, #e8eef6); background: var(--qw-bg-hover, rgba(148,180,214,0.08)); }
.qw-gv-tab.is-active {
  color: var(--qw-text, #e8eef6);
  background: var(--qw-bg-surface, #0f1620);
  border-color: var(--qw-border, rgba(148,180,214,0.16));
}
.qw-gv-tab-count {
  font-family: var(--qw-font-mono, monospace); font-size: 9.5px;
  padding: 0 4px; border-radius: 99px; min-width: 15px; text-align: center;
}
.qw-gv-tab-count.is-ok { background: var(--qw-success-soft, rgba(71,223,154,0.12)); color: var(--qw-success, #47df9a); }
.qw-gv-tab-count.is-error { background: var(--qw-danger-soft, rgba(255,111,127,0.12)); color: var(--qw-danger, #ff6f7f); }
.qw-gv-tab-count.is-warn { background: var(--qw-warning-soft, rgba(246,190,92,0.13)); color: var(--qw-warning, #f6be5c); }
.qw-gv-pane { flex: 1 1 auto; min-height: 0; display: none; overflow: hidden; }
.qw-gv-pane > * { flex: 1 1 auto; min-height: 0; width: 100%; }
.qw-gv-pane.is-active { display: flex; flex-direction: column; }

.qw-gv-addmenu {
  position: absolute;
  top: calc(100% - 2px);
  left: 10px;
  z-index: 60;
  width: min(360px, calc(100vw - 24px));
  max-height: min(440px, 68vh);
  overflow-y: auto;
  padding: 6px;
  border-radius: 10px;
  border: 1px solid var(--qw-border-strong, rgba(148,180,214,0.28));
  background: var(--qw-bg-elevated, #182331);
  box-shadow: var(--qw-shadow-lg, 0 24px 64px rgba(2,6,12,0.55));
  display: none;
}
.qw-gv-addmenu.is-open { display: block; }
.qw-gv-addmenu-group {
  display: grid; grid-template-columns: 1fr 1fr; gap: 2px;
  padding-bottom: 5px; margin-bottom: 5px;
  border-bottom: 1px solid var(--qw-border-subtle, rgba(148,180,214,0.1));
}
.qw-gv-addmenu-group:last-child { border-bottom: 0; margin-bottom: 0; }
.qw-gv-addmenu-head {
  grid-column: 1 / -1;
  padding: 4px 6px 2px;
  font-size: 9.5px; font-weight: 700; letter-spacing: 0.08em; text-transform: uppercase;
  color: var(--qw-text-subtle, #6f7f94);
}
.qw-gv-addmenu-item {
  display: flex; align-items: center; gap: 6px;
  padding: 5px 6px; border-radius: 6px; border: 0;
  background: transparent; color: var(--qw-text, #e8eef6);
  font: inherit; font-size: 11.5px; text-align: left; cursor: pointer;
  white-space: nowrap; overflow: hidden; text-overflow: ellipsis;
}
.qw-gv-addmenu-item:hover { background: var(--qw-bg-hover, rgba(148,180,214,0.08)); }
.qw-gv-addmenu-dot { width: 7px; height: 7px; border-radius: 50%; flex: 0 0 auto; }
.qw-gv-addmenu-tag {
  margin-left: auto; font-family: var(--qw-font-mono, monospace);
  font-size: 9.5px; color: var(--qw-text-subtle, #6f7f94);
}
.qw-gv-empty-right {
  padding: 18px; color: var(--qw-text-muted, #9aa9bd); font-size: 12px; line-height: 1.5;
}

@media (max-width: 1040px) {
  .qw-gv-body { grid-template-columns: minmax(0, 1fr); }
  .qw-gv-palette, .qw-gv-right {
    position: absolute; top: 0; bottom: 0; z-index: 40;
    display: none;
    box-shadow: var(--qw-shadow-lg, 0 24px 64px rgba(2,6,12,0.55));
  }
  .qw-gv-palette { left: 0; width: 244px; border-right: 1px solid var(--qw-border-strong, rgba(148,180,214,0.28)); }
  .qw-gv-right { right: 0; width: min(340px, 90%); border-left: 1px solid var(--qw-border-strong, rgba(148,180,214,0.28)); }
  .qw-gv-palette.is-open, .qw-gv-right.is-open { display: flex; }
  .qw-gv-brand-sub { display: none; }
}
@media (max-width: 640px) {
  .qw-gv-toolbar { padding: 6px; gap: 4px; }
  .qw-gv-btn { padding: 0 6px; font-size: 11px; }
  .qw-gv-btn .qw-gv-btn-label { display: none; }
  .qw-gv-btn.is-primary .qw-gv-btn-label,
  .qw-gv-btn[data-keep-label="true"] .qw-gv-btn-label { display: inline; }
  .qw-gv-brand { display: none; }
  .qw-gv-counts { display: none; }
}
`;

/* -------------------------------------------------------------------------- */
/* mount                                                                      */
/* -------------------------------------------------------------------------- */

export function mount(root: HTMLElement, ctx: ShellContext = {}): ViewHandle {
  if (!root) throw new Error('Graph view: mount root element is required.');

  /* ---- shared style (idempotent) ---- */
  let styleEl = document.getElementById(STYLE_ID) as HTMLStyleElement | null;
  if (!styleEl) {
    styleEl = document.createElement('style');
    styleEl.id = STYLE_ID;
    styleEl.textContent = VIEW_CSS;
    document.head.appendChild(styleEl);
  }

  /* ---- root wrapper (attached after toolbar + body are built) ---- */
  const wrapper = htag('div', 'qw-graph-view');
  wrapper.tabIndex = -1;
  wrapper.setAttribute('data-view', 'graph');

  /* ---- store ---- */
  const store = new GraphStore(createDemoDocument());
  if (ctx && typeof ctx.initialSpec === 'string' && ctx.initialSpec.trim()) {
    const parsed = parseSpec(ctx.initialSpec);
    if (parsed.ok && parsed.document) store.loadDocument(parsed.document, { resetHistory: true, label: 'Load initial spec' });
  } else if (ctx && ctx.initialDocument && typeof ctx.initialDocument === 'object') {
    try {
      const candidate = ctx.initialDocument as { nodes?: unknown; edges?: unknown; name?: unknown };
      if (Array.isArray(candidate.nodes) && Array.isArray(candidate.edges)) {
        store.loadDocument(candidate as unknown as ReturnType<typeof createEmptyDocument>, {
          resetHistory: true,
          label: 'Load initial document',
        });
      }
    } catch {
      // keep demo document on malformed input
    }
  }

  /* ---- status plumbing ---- */
  const isNarrowViewport = (): boolean =>
    typeof window !== 'undefined' && typeof window.matchMedia === 'function'
      ? window.matchMedia('(max-width: 1040px)').matches
      : false;

  let rightTab: RightTab = 'inspector';
  let paletteOpen = false;
  let rightOpen = !isNarrowViewport();
  let layoutDir: RankDir = 'LR';
  let statusTimer: number | null = null;

  const setStatus = (message: string, kind: StatusKind = 'info'): void => {
    if (!statusMsg) return;
    statusMsg.textContent = message;
    statusMsg.style.color =
      kind === 'error'
        ? 'var(--qw-danger, #ff6f7f)'
        : kind === 'success'
          ? 'var(--qw-success, #47df9a)'
          : kind === 'warning'
            ? 'var(--qw-warning, #f6be5c)'
            : 'var(--qw-text-muted, #9aa9bd)';
    if (statusTimer !== null) window.clearTimeout(statusTimer);
    if (kind === 'success' || kind === 'info') {
      statusTimer = window.setTimeout(() => {
        if (statusMsg) {
          statusMsg.textContent = '';
          statusTimer = null;
        }
      }, 4200);
    }
    if (kind === 'error' || kind === 'success') {
      if (typeof ctx.notify === 'function') ctx.notify(message, kind);
      else if (typeof ctx.toast === 'function') ctx.toast(message, kind);
    }
  };

  /* ---- toolbar ---- */
  const toolbar = htag('div', 'qw-gv-toolbar');
  toolbar.setAttribute('role', 'toolbar');
  toolbar.setAttribute('aria-label', 'Model graph toolbar');

  const brand = htag('div', 'qw-gv-brand');
  brand.append(htag('span', 'qw-gv-brand-dot'));
  const brandTitle = htag('span', 'qw-gv-brand-title', 'Model Graph');
  const brandSub = htag('span', 'qw-gv-brand-sub', 'tiny-attention-lm');
  brand.append(brandTitle, brandSub);

  interface ToolButton {
    button: HTMLButtonElement;
    label: HTMLSpanElement;
  }
  const makeButton = (
    label: string,
    iconName: string,
    title: string,
    onClick: () => void,
    opts: { primary?: boolean; danger?: boolean; keepLabel?: boolean; ariaLabel?: string } = {},
  ): ToolButton => {
    const btn = htag('button', `qw-gv-btn${opts.primary ? ' is-primary' : ''}${opts.danger ? ' is-danger' : ''}`);
    btn.type = 'button';
    btn.title = title;
    btn.setAttribute('aria-label', opts.ariaLabel ?? label);
    if (opts.keepLabel) btn.dataset.keepLabel = 'true';
    const labelEl = htag('span', 'qw-gv-btn-label', label);
    btn.append(makeIcon(iconName), labelEl);
    btn.addEventListener('click', onClick);
    return { button: btn, label: labelEl };
  };

  // Add menu.
  const addWrap = htag('div', 'qw-gv-group');
  addWrap.style.position = 'relative';
  const addBtn = htag('button', 'qw-gv-btn is-primary');
  addBtn.type = 'button';
  addBtn.title = 'Add operator (choose from menu)';
  addBtn.setAttribute('aria-haspopup', 'menu');
  addBtn.setAttribute('aria-expanded', 'false');
  addBtn.append(makeIcon('plus'), htag('span', 'qw-gv-btn-label', 'Add'));
  const addMenu = htag('div', 'qw-gv-addmenu');
  addMenu.setAttribute('role', 'menu');
  for (const cat of OP_CATEGORIES) {
    const group = htag('div', 'qw-gv-addmenu-group');
    const head = htag('div', 'qw-gv-addmenu-head', cat);
    head.style.color = `var(${categoryColorVar(cat)}, ${CATEGORY_FALLBACK_COLORS[cat]})`;
    group.appendChild(head);
    for (const def of OP_LIST) {
      if (def.category !== cat) continue;
      const item = htag('button', 'qw-gv-addmenu-item');
      item.type = 'button';
      item.setAttribute('role', 'menuitem');
      item.title = def.description;
      const dot = htag('span', 'qw-gv-addmenu-dot');
      dot.style.background = `var(${categoryColorVar(cat)}, ${CATEGORY_FALLBACK_COLORS[cat]})`;
      item.append(dot, htag('span', '', def.label), htag('span', 'qw-gv-addmenu-tag', def.op));
      item.addEventListener('click', () => {
        closeAddMenu();
        const node = canvas.addNodeAtViewportCenter(def.op);
        if (node) setStatus(`Added ${def.label} "${node.name}".`, 'success');
      });
      group.appendChild(item);
    }
    addMenu.appendChild(group);
  }
  addWrap.append(addBtn, addMenu);

  let addMenuOpen = false;
  const closeAddMenu = (): void => {
    if (!addMenuOpen) return;
    addMenuOpen = false;
    addMenu.classList.remove('is-open');
    addBtn.setAttribute('aria-expanded', 'false');
    document.removeEventListener('pointerdown', onDocPointerDown, true);
  };
  const onDocPointerDown = (e: PointerEvent): void => {
    if (!addWrap.contains(e.target as Node)) closeAddMenu();
  };
  const openAddMenu = (): void => {
    addMenuOpen = true;
    addMenu.classList.add('is-open');
    addBtn.setAttribute('aria-expanded', 'true');
    document.addEventListener('pointerdown', onDocPointerDown, true);
  };
  addBtn.addEventListener('click', (e) => {
    e.stopPropagation();
    if (addMenuOpen) closeAddMenu();
    else openAddMenu();
  });

  // Undo / redo / delete.
  const undoBtn = makeButton('Undo', 'undo', 'Undo (Ctrl/Cmd+Z)', () => {
    if (store.undo()) refreshAll();
    else setStatus('Nothing to undo.', 'info');
  });
  const redoBtn = makeButton('Redo', 'redo', 'Redo (Ctrl/Cmd+Shift+Z)', () => {
    if (store.redo()) refreshAll();
    else setStatus('Nothing to redo.', 'info');
  });
  const deleteBtn = makeButton(
    'Delete',
    'trash',
    'Delete selection (Delete)',
    () => {
      const n = store.removeSelected();
      if (n > 0) setStatus(`Deleted ${n} item${n === 1 ? '' : 's'}.`, 'info');
    },
    { danger: true },
  );

  // Layout + direction.
  const layoutSelect = htag('select', 'qw-gv-layout-select');
  layoutSelect.title = 'Layout direction';
  layoutSelect.setAttribute('aria-label', 'Layout direction');
  for (const [value, label] of [
    ['LR', 'Left → Right'],
    ['TB', 'Top → Bottom'],
    ['RL', 'Right → Left'],
    ['BT', 'Bottom → Top'],
  ] as [RankDir, string][]) {
    const opt = htag('option');
    opt.value = value;
    opt.textContent = label;
    layoutSelect.appendChild(opt);
  }
  layoutSelect.value = layoutDir;
  layoutSelect.addEventListener('change', () => {
    layoutDir = layoutSelect.value as RankDir;
  });
  const layoutBtn = makeButton('Layout', 'layout', 'Auto-arrange graph (L)', () => {
    const opts: LayoutOptions = { rankdir: layoutDir };
    const res = store.runLayout(opts);
    if (!res) {
      setStatus('Nothing to lay out.', 'info');
      return;
    }
    canvas.zoomToFit();
    setStatus(`Applied ${layoutDir} layered layout (${res.layers.length} ranks).`, 'success');
  });

  const fitBtn = makeButton('Zoom fit', 'fit', 'Zoom to fit (F)', () => {
    canvas.zoomToFit();
    setStatus('Zoomed to fit.', 'info');
  });

  const exportBtn = makeButton('Export spec', 'download', 'Download the canonical model spec', () => {
    const text = store.toSpec();
    try {
      const blob = new Blob([text], { type: 'text/plain;charset=utf-8' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      const safeName = (store.getDocument().name || 'model').replace(/[^A-Za-z0-9_-]+/g, '_');
      a.href = url;
      a.download = `${safeName}.qwan.spec`;
      document.body.appendChild(a);
      a.click();
      a.remove();
      window.setTimeout(() => URL.revokeObjectURL(url), 1000);
      try {
        if (ctx.storage && typeof ctx.storage.set === 'function') ctx.storage.set(STORAGE_KEY_SPEC, text);
        else window.localStorage.setItem(STORAGE_KEY_SPEC, text);
      } catch {
        // storage is optional
      }
      setStatus('Exported model spec.', 'success');
    } catch {
      setStatus('Could not download spec; open the Spec tab to copy it.', 'warning');
    }
    rightOpen = true;
    paletteOpen = false;
    setRightTab('spec');
  });

  const validateBtn = makeButton('Validate', 'check', 'Validate graph structure', () => {
    const res = store.validate();
    if (res.errorCount === 0 && res.warningCount === 0) {
      setStatus('Valid — no errors or warnings.', 'success');
    } else {
      setStatus(`Validation: ${res.errorCount} error${res.errorCount === 1 ? '' : 's'}, ${res.warningCount} warning${res.warningCount === 1 ? '' : 's'}.`, res.errorCount > 0 ? 'error' : 'warning');
    }
    setRightTab('inspector');
    rightOpen = true;
    syncPanelClasses();
  });

  // Panel toggles.
  const paletteBtn = makeButton('Palette', 'panel', 'Toggle operator palette', () => {
    paletteOpen = !paletteOpen;
    if (paletteOpen) {
      if (isNarrowViewport()) rightOpen = false;
      syncPanelClasses();
      paletteHandle.focusSearch();
    } else {
      syncPanelClasses();
    }
  });
  const inspectorBtn = makeButton('Inspector', 'side', 'Show inspector', () => {
    if (rightTab === 'inspector' && rightOpen && isNarrowViewport()) {
      rightOpen = false;
    } else {
      rightTab = 'inspector';
      rightOpen = true;
      if (isNarrowViewport()) paletteOpen = false;
    }
    setRightTab('inspector');
  });
  const specBtn = makeButton('Spec', 'code', 'Show model spec editor', () => {
    if (rightTab === 'spec' && rightOpen && isNarrowViewport()) {
      rightOpen = false;
    } else {
      rightTab = 'spec';
      rightOpen = true;
      if (isNarrowViewport()) paletteOpen = false;
    }
    setRightTab('spec');
  });

  const countsEl = htag('span', 'qw-gv-counts', '0 nodes · 0 edges');
  toolbar.append(
    brand,
    addWrap,
    deleteBtn.button,
    htag('span', 'qw-gv-sep'),
    undoBtn.button,
    redoBtn.button,
    htag('span', 'qw-gv-sep'),
    layoutBtn.button,
    layoutSelect,
    fitBtn.button,
    htag('span', 'qw-gv-sep'),
    validateBtn.button,
    exportBtn.button,
    htag('span', 'qw-gv-spacer'),
    countsEl,
    paletteBtn.button,
    inspectorBtn.button,
    specBtn.button,
  );

  /* ---- body ---- */
  const body = htag('div', 'qw-gv-body');

  const paletteHost = htag('div', 'qw-gv-palette');
  const center = htag('div', 'qw-gv-center');
  const canvasHost = htag('div', 'qw-gv-canvas-host');
  const statusBar = htag('div', 'qw-gv-status');
  const statusMsg = htag('span', 'qw-gv-status-msg', '');
  const statusSel = htag('span', 'qw-gv-status-item', '');
  const statusCursor = htag('span', 'qw-gv-status-item', '');
  const statusZoom = htag('span', 'qw-gv-status-item', '100%');
  const statusBadge = htag('button', 'qw-gv-status-badge is-ok', '✓ valid');
  statusBadge.type = 'button';
  statusBadge.title = 'Show validation issues in the inspector';
  statusBadge.addEventListener('click', () => {
    setRightTab('inspector');
    rightOpen = true;
    syncPanelClasses();
  });
  statusBar.append(statusMsg, statusSel, statusCursor, statusZoom, statusBadge);
  center.append(canvasHost, statusBar);

  const rightPanel = htag('div', 'qw-gv-right');
  const tabs = htag('div', 'qw-gv-tabs');
  tabs.setAttribute('role', 'tablist');
  const inspectorTab = htag('button', 'qw-gv-tab is-active');
  inspectorTab.type = 'button';
  inspectorTab.setAttribute('role', 'tab');
  inspectorTab.append(htag('span', '', 'Inspector'));
  const inspectorTabCount = htag('span', 'qw-gv-tab-count is-ok', '0');
  inspectorTab.appendChild(inspectorTabCount);
  const specTab = htag('button', 'qw-gv-tab');
  specTab.type = 'button';
  specTab.setAttribute('role', 'tab');
  specTab.append(htag('span', '', 'Spec'));
  tabs.append(inspectorTab, specTab);
  const inspectorPane = htag('div', 'qw-gv-pane is-active');
  const specPane = htag('div', 'qw-gv-pane');
  rightPanel.append(tabs, inspectorPane, specPane);

  body.append(paletteHost, center, rightPanel);
  wrapper.append(toolbar, body);
  root.appendChild(wrapper);

  const setRightTab = (tab: RightTab): void => {
    rightTab = tab;
    if (tab === 'inspector') {
      inspectorTab.classList.add('is-active');
      specTab.classList.remove('is-active');
      inspectorPane.classList.add('is-active');
      specPane.classList.remove('is-active');
      inspectorTab.setAttribute('aria-selected', 'true');
      specTab.setAttribute('aria-selected', 'false');
    } else {
      specTab.classList.add('is-active');
      inspectorTab.classList.remove('is-active');
      specPane.classList.add('is-active');
      inspectorPane.classList.remove('is-active');
      specTab.setAttribute('aria-selected', 'true');
      inspectorTab.setAttribute('aria-selected', 'false');
    }
    syncPanelClasses();
  };

  function syncPanelClasses(): void {
    paletteHost.classList.toggle('is-open', paletteOpen);
    rightPanel.classList.toggle('is-open', rightOpen);
    paletteBtn.button.classList.toggle('is-active', paletteOpen);
    inspectorBtn.button.classList.toggle('is-active', rightOpen && rightTab === 'inspector');
    specBtn.button.classList.toggle('is-active', rightOpen && rightTab === 'spec');
  }

  inspectorTab.addEventListener('click', () => {
    setRightTab('inspector');
    rightOpen = true;
    paletteOpen = false;
    syncPanelClasses();
  });
  specTab.addEventListener('click', () => {
    setRightTab('spec');
    rightOpen = true;
    paletteOpen = false;
    syncPanelClasses();
  });

  /* ---- canvas ---- */
  let canvas: GraphCanvas;
  try {
    canvas = new GraphCanvas(canvasHost, store, {
      onStatus: (message, kind) => setStatus(message, kind === 'error' ? 'error' : kind === 'success' ? 'success' : 'info'),
      onZoomChange: (zoom) => {
        if (statusZoom) statusZoom.textContent = `${Math.round(zoom * 100)}%`;
      },
      onCursorMove: (world) => {
        if (!statusCursor) return;
        statusCursor.textContent = world ? `${Math.round(world.x)}, ${Math.round(world.y)}` : '';
      },
    });
  } catch (err) {
    wrapper.textContent = '';
    const fallback = htag('div', 'qw-gv-empty-right', `Model graph canvas could not start: ${(err as Error).message}`);
    fallback.style.padding = '32px';
    wrapper.appendChild(fallback);
    return {
      id: VIEW_ID,
      element: wrapper,
      unmount: () => {
        if (wrapper.parentElement) wrapper.parentElement.removeChild(wrapper);
      },
      destroy: () => {
        if (wrapper.parentElement) wrapper.parentElement.removeChild(wrapper);
      },
      getStore: () => store,
      getSpec: () => store.toSpec(),
      applySpec: () => false,
      zoomToFit: () => undefined,
      refresh: () => undefined,
    };
  }

  /* ---- panels ---- */
  const paletteHandle: OpPaletteHandle = createPalette(store, {
    onAddOp: (opName) => {
      const def = OP_LIST.find((d) => d.op === opName);
      const node = canvas.addNodeAtViewportCenter(opName);
      if (node) setStatus(`Added ${def?.label ?? opName} "${node.name}".`, 'success');
      rightOpen = false;
      syncPanelClasses();
    },
    onStatus: (message, kind) => setStatus(message, kind === 'error' ? 'error' : kind === 'success' ? 'success' : 'info'),
  });
  paletteHost.appendChild(paletteHandle.element);

  let specEditor: SpecEditorHandle;
  const inspectorHandle: InspectorHandle = createInspector(store, {
    onStatus: (message, kind) => setStatus(message, kind === 'error' ? 'error' : kind === 'success' ? 'success' : 'info'),
    onRevealLine: (line) => {
      setRightTab('spec');
      rightOpen = true;
      syncPanelClasses();
      specEditor.revealLine(line);
    },
  });
  inspectorPane.appendChild(inspectorHandle.element);

  specEditor = createSpecEditor(store, {
    onStatus: (message, kind) => setStatus(message, kind === 'error' ? 'error' : kind === 'success' ? 'success' : 'info'),
  });
  specPane.appendChild(specEditor.element);

  /* ---- store -> chrome ---- */
  const updateChrome = (state: GraphStoreState): void => {
    const doc = state.document;
    const sel = state.selection;
    brandSub.textContent = doc.name;
    brandSub.title = doc.name;
    countsEl.textContent = `${doc.nodes.length} node${doc.nodes.length === 1 ? '' : 's'} · ${doc.edges.length} edge${doc.edges.length === 1 ? '' : 's'}`;

    // Status selection summary.
    const totalSel = sel.nodeIds.length + sel.edgeIds.length;
    if (totalSel === 0) {
      statusSel.textContent = '';
    } else if (sel.nodeIds.length === 1 && sel.edgeIds.length === 0) {
      const n = doc.nodes.find((x) => x.id === sel.nodeIds[0]);
      statusSel.textContent = n ? `${n.name} · ${n.op}` : '';
    } else if (sel.edgeIds.length === 1 && sel.nodeIds.length === 0) {
      const e = doc.edges.find((x) => x.id === sel.edgeIds[0]);
      statusSel.textContent = e ? `${e.from.node}.${e.from.port} → ${e.to.node}.${e.to.port}` : '';
    } else {
      const parts: string[] = [];
      if (sel.nodeIds.length) parts.push(`${sel.nodeIds.length} node${sel.nodeIds.length === 1 ? '' : 's'}`);
      if (sel.edgeIds.length) parts.push(`${sel.edgeIds.length} edge${sel.edgeIds.length === 1 ? '' : 's'}`);
      statusSel.textContent = `${parts.join(' + ')} selected`;
    }

    // Undo / redo / delete.
    undoBtn.button.disabled = !state.canUndo;
    redoBtn.button.disabled = !state.canRedo;
    undoBtn.button.title = state.canUndo ? `Undo ${state.undoLabel ?? ''} (Ctrl/Cmd+Z)`.replace(/\s+/g, ' ').trim() : 'Nothing to undo';
    redoBtn.button.title = state.canRedo ? `Redo ${state.redoLabel ?? ''} (Ctrl/Cmd+Shift+Z)`.replace(/\s+/g, ' ').trim() : 'Nothing to redo';
    deleteBtn.button.disabled = totalSel === 0;

    // Validation badge + tab count.
    const v = state.validation;
    const badge = statusBadge;
    badge.classList.remove('is-ok', 'is-warn', 'is-error');
    if (v.errorCount > 0) {
      badge.classList.add('is-error');
      badge.textContent = `✕ ${v.errorCount} error${v.errorCount === 1 ? '' : 's'}${v.warningCount ? ` · ${v.warningCount} warn` : ''}`;
    } else if (v.warningCount > 0) {
      badge.classList.add('is-warn');
      badge.textContent = `! ${v.warningCount} warning${v.warningCount === 1 ? '' : 's'}`;
    } else {
      badge.classList.add('is-ok');
      badge.textContent = '✓ valid';
    }
    inspectorTabCount.className = `qw-gv-tab-count ${v.errorCount > 0 ? 'is-error' : v.warningCount > 0 ? 'is-warn' : 'is-ok'}`;
    inspectorTabCount.textContent = String(v.errorCount + v.warningCount);
  };

  const unsubscribe = store.subscribe(updateChrome);
  updateChrome(store.getState());
  rightTab = 'inspector';
  rightOpen = !isNarrowViewport();
  paletteOpen = false;
  setRightTab('inspector');

  /* ---- keyboard shortcuts ---- */
  const isEditable = (target: EventTarget | null): boolean => {
    if (!(target instanceof HTMLElement)) return false;
    const tag = target.tagName;
    if (tag === 'INPUT' || tag === 'TEXTAREA' || tag === 'SELECT') return true;
    return target.isContentEditable;
  };

  const onKeyDown = (e: KeyboardEvent): void => {
    if (isEditable(e.target)) return;
    const mod = e.ctrlKey || e.metaKey;
    const key = e.key;

    if (mod && !e.altKey) {
      const lower = key.toLowerCase();
      if (lower === 'z') {
        e.preventDefault();
        if (e.shiftKey) {
          if (store.redo()) setStatus('Redid last change.', 'info');
        } else if (store.undo()) {
          setStatus('Undid last change.', 'info');
        }
        return;
      }
      if (lower === 'y') {
        e.preventDefault();
        if (store.redo()) setStatus('Redid last change.', 'info');
        return;
      }
      if (lower === 'd') {
        e.preventDefault();
        const ids = store.duplicateSelected();
        if (ids.length) setStatus(`Duplicated ${ids.length} node${ids.length === 1 ? '' : 's'}.`, 'success');
        return;
      }
      if (lower === 'a') {
        e.preventDefault();
        store.selectAll();
        return;
      }
      if (lower === 'c') {
        e.preventDefault();
        const payload = store.copySelection();
        if (payload) setStatus(`Copied ${payload.nodes.length} node${payload.nodes.length === 1 ? '' : 's'}.`, 'info');
        return;
      }
      if (lower === 'v') {
        e.preventDefault();
        const ids = store.paste();
        if (ids.length) setStatus(`Pasted ${ids.length} node${ids.length === 1 ? '' : 's'}.`, 'success');
        else setStatus('Clipboard is empty.', 'warning');
        return;
      }
      return;
    }

    if (key === 'Delete' || key === 'Backspace') {
      e.preventDefault();
      const n = store.removeSelected();
      if (n > 0) setStatus(`Deleted ${n} item${n === 1 ? '' : 's'}.`, 'info');
      return;
    }
    if (key === 'Escape') {
      if (addMenuOpen) {
        closeAddMenu();
        return;
      }
      if (store.getSelection().nodeIds.length || store.getSelection().edgeIds.length) {
        store.clearSelection();
      }
      paletteOpen = false;
      rightOpen = false;
      syncPanelClasses();
      return;
    }
    if (key === 'f' || key === 'F') {
      e.preventDefault();
      canvas.zoomToFit();
      setStatus('Zoomed to fit.', 'info');
      return;
    }
    if (key === 'l' || key === 'L') {
      e.preventDefault();
      layoutBtn.button.click();
      return;
    }
    if (key === '1' && e.shiftKey) {
      e.preventDefault();
      canvas.zoomToSelection();
      return;
    }
    if (key === '?' || key === '/') {
      e.preventDefault();
      setStatus('Shortcuts: Del delete · Ctrl+Z/Y undo/redo · Ctrl+D duplicate · Ctrl+C/V copy/paste · Ctrl+A select all · F fit · L layout · Shift+1 zoom selection · Esc clear', 'info');
    }
  };
  wrapper.addEventListener('keydown', onKeyDown);

  /* ---- public actions ---- */
  const refreshAll = (): void => {
    updateChrome(store.getState());
    inspectorHandle.refresh();
    specEditor.refresh();
    canvas.requestRender();
  };

  const doApplySpec = (text: string): boolean => {
    specEditor.setText(text, true);
    const ok = specEditor.apply();
    if (ok) setRightTab('spec');
    return ok;
  };

  const unmount = (): void => {
    document.removeEventListener('pointerdown', onDocPointerDown, true);
    wrapper.removeEventListener('keydown', onKeyDown);
    if (statusTimer !== null) window.clearTimeout(statusTimer);
    unsubscribe();
    canvas.destroy();
    paletteHandle.destroy();
    inspectorHandle.destroy();
    specEditor.destroy();
    if (wrapper.parentElement) wrapper.parentElement.removeChild(wrapper);
  };

  // Initial camera framing once layout has settled.
  requestAnimationFrame(() => {
    try {
      canvas.zoomToFit();
    } catch {
      // canvas may be unmounted in the meantime
    }
  });

  return {
    id: VIEW_ID,
    element: wrapper,
    unmount,
    destroy: unmount,
    getStore: () => store,
    getSpec: () => store.toSpec(),
    applySpec: doApplySpec,
    zoomToFit: () => canvas.zoomToFit(),
    refresh: refreshAll,
  };
}

export default mount;

/* Re-export useful pieces for A19 / shell embedding without deep imports. */
export { GraphStore } from './state/graph_store.js';
export { GraphCanvas } from './canvas/graph_canvas.js';
export { layoutGraph } from './layout/dagre_layout.js';
export { parseSpec, printSpec } from './state/spec_format.js';
export * from './model/graph_types.js';
export type { GraphStoreState } from './state/graph_store.js';

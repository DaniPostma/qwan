/**
 * QWAN Studio — Graph / Model view: model-spec text editor pane.
 *
 * Monospace editor with line numbers, Apply (Ctrl/Cmd+Enter), Revert, Format
 * (deterministic canonical print) and clickable parse/validation errors with
 * line references. Syncs from the graph store when the user has no unsaved
 * edits; otherwise shows an out-of-sync banner with a reload action.
 */

import type { ValidationIssue } from '../model/graph_types.js';
import type { SpecError } from '../state/spec_format.js';
import type { GraphStore, GraphStoreState } from '../state/graph_store.js';

export interface SpecEditorOptions {
  onStatus?: (message: string, kind?: 'info' | 'error' | 'success') => void;
}

export interface SpecEditorHandle {
  element: HTMLElement;
  getText: () => string;
  setText: (text: string, markDirty?: boolean) => void;
  apply: () => boolean;
  format: () => void;
  revert: () => void;
  revealLine: (line: number) => void;
  focus: () => void;
  refresh: () => void;
  destroy: () => void;
}

const LINE_HEIGHT = 18;

const S = {
  panel: [
    'display:flex',
    'flex-direction:column',
    'min-height:0',
    'height:100%',
    'background:var(--qw-code-bg,#070c12)',
    'color:var(--qw-code-text,#c9d5e4)',
    "font-family:var(--qw-font-mono,'JetBrains Mono',ui-monospace,monospace)",
    'font-size:12px',
  ].join(';'),
  header: [
    'display:flex',
    'align-items:center',
    'gap:8px',
    'flex:0 0 auto',
    'padding:7px 10px',
    'background:var(--qw-code-bg-header,#0c131d)',
    'border-bottom:1px solid var(--qw-code-border,rgba(148,180,214,0.14))',
  ].join(';'),
  title: [
    "font-family:var(--qw-font-sans,'Inter',system-ui,sans-serif)",
    'font-size:10.5px',
    'font-weight:700',
    'letter-spacing:0.08em',
    'text-transform:uppercase',
    'color:var(--qw-text-muted,#9aa9bd)',
    'margin-right:auto',
    'display:flex',
    'align-items:center',
    'gap:7px',
  ].join(';'),
  btn: [
    "font-family:var(--qw-font-sans,'Inter',system-ui,sans-serif)",
    'height:26px',
    'padding:0 9px',
    'border-radius:6px',
    'border:1px solid var(--qw-border,rgba(148,180,214,0.16))',
    'background:var(--qw-bg-surface-raised,#131c28)',
    'color:var(--qw-text,#e8eef6)',
    'font-size:11px',
    'font-weight:600',
    'cursor:pointer',
    'white-space:nowrap',
  ].join(';'),
  btnPrimary: [
    "font-family:var(--qw-font-sans,'Inter',system-ui,sans-serif)",
    'height:26px',
    'padding:0 11px',
    'border-radius:6px',
    'border:1px solid var(--qw-accent-border,rgba(87,227,194,0.32))',
    'background:var(--qw-accent,#57e3c2)',
    'color:var(--qw-text-on-accent,#05201a)',
    'font-size:11px',
    'font-weight:700',
    'cursor:pointer',
    'white-space:nowrap',
  ].join(';'),
  banner: [
    "font-family:var(--qw-font-sans,'Inter',system-ui,sans-serif)",
    'display:none',
    'align-items:center',
    'gap:8px',
    'flex:0 0 auto',
    'padding:6px 10px',
    'background:var(--qw-warning-soft,rgba(246,190,92,0.13))',
    'border-bottom:1px solid var(--qw-border-subtle,rgba(148,180,214,0.1))',
    'color:var(--qw-warning,#f6be5c)',
    'font-size:11px',
  ].join(';'),
  editorWrap: 'position:relative;flex:1 1 auto;min-height:80px;display:flex;overflow:hidden',
  gutter: [
    'flex:0 0 auto',
    'min-width:38px',
    'padding:8px 8px 8px 10px',
    'text-align:right',
    'color:var(--qw-code-muted,#6f8198)',
    'background:var(--qw-code-bg,#070c12)',
    'border-right:1px solid var(--qw-code-border,rgba(148,180,214,0.14))',
    'overflow:hidden',
    'user-select:none',
    'font-size:11px',
    'line-height:18px',
    'box-sizing:border-box',
    'white-space:pre',
  ].join(';'),
  textarea: [
    'flex:1 1 auto',
    'width:100%',
    'min-width:0',
    'height:100%',
    'margin:0',
    'padding:8px 10px',
    'border:0',
    'outline:none',
    'resize:none',
    'background:transparent',
    'color:var(--qw-code-text,#c9d5e4)',
    'caret-color:var(--qw-accent,#57e3c2)',
    'font:inherit',
    'font-size:12px',
    'line-height:18px',
    'tab-size:2',
    'white-space:pre',
    'overflow:auto',
    'box-sizing:border-box',
    'scrollbar-width:thin',
  ].join(';'),
  status: [
    "font-family:var(--qw-font-sans,'Inter',system-ui,sans-serif)",
    'flex:0 0 auto',
    'display:flex',
    'align-items:center',
    'justify-content:space-between',
    'gap:8px',
    'padding:5px 10px',
    'border-top:1px solid var(--qw-code-border,rgba(148,180,214,0.14))',
    'font-size:10.5px',
    'color:var(--qw-code-muted,#6f8198)',
  ].join(';'),
  problems: [
    "font-family:var(--qw-font-sans,'Inter',system-ui,sans-serif)",
    'flex:0 0 auto',
    'max-height:150px',
    'overflow-y:auto',
    'border-top:1px solid var(--qw-code-border,rgba(148,180,214,0.14))',
    'padding:5px 6px',
    'display:none',
    'background:var(--qw-bg-surface,#0f1620)',
  ].join(';'),
};

function el<K extends keyof HTMLElementTagNameMap>(tag: K, style?: string, text?: string, className?: string): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (style) node.style.cssText = style;
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

interface Problem {
  severity: 'error' | 'warning';
  message: string;
  line?: number;
  code?: string;
}

export function createSpecEditor(store: GraphStore, options: SpecEditorOptions = {}): SpecEditorHandle {
  const element = el('div', S.panel, undefined, 'qw-spec-editor');
  element.setAttribute('aria-label', 'Model spec editor');

  /* ---- header ---- */
  const header = el('div', S.header);
  const title = el('div', S.title);
  const titleDot = el('span', 'width:7px;height:7px;border-radius:50%;background:var(--qw-accent,#57e3c2)');
  title.append(titleDot, document.createTextNode('Model spec'));
  const revertBtn = el('button', S.btn, 'Revert');
  revertBtn.type = 'button';
  revertBtn.title = 'Discard edits and reload the spec from the graph';
  const formatBtn = el('button', S.btn, 'Format');
  formatBtn.type = 'button';
  formatBtn.title = 'Print the canonical deterministic spec';
  const applyBtn = el('button', S.btnPrimary, 'Apply');
  applyBtn.type = 'button';
  applyBtn.title = 'Parse and apply to the graph (Ctrl/Cmd+Enter)';
  header.append(title, revertBtn, formatBtn, applyBtn);

  /* ---- out-of-sync banner ---- */
  const banner = el('div', S.banner);
  const bannerText = el('span', 'flex:1 1 auto', 'Graph changed while you have unsaved spec edits.');
  const reloadBtn = el('button', `${S.btn};height:22px;font-size:10.5px;padding:0 7px`, 'Reload from graph');
  reloadBtn.type = 'button';
  banner.append(bannerText, reloadBtn);

  /* ---- editor ---- */
  const editorWrap = el('div', S.editorWrap);
  const gutter = el('div', S.gutter);
  gutter.setAttribute('aria-hidden', 'true');
  const textarea = el('textarea', S.textarea, undefined, 'qw-spec-textarea');
  textarea.spellcheck = false;
  textarea.wrap = 'off';
  textarea.setAttribute('aria-label', 'Model spec text');
  textarea.setAttribute('autocapitalize', 'off');
  textarea.setAttribute('autocomplete', 'off');
  textarea.setAttribute('autocorrect', 'off');
  editorWrap.append(gutter, textarea);

  /* ---- problems + status ---- */
  const problemsEl = el('div', S.problems);
  const status = el('div', S.status);
  const statusLeft = el('span', '', 'Synced with graph');
  const statusRight = el('span', '', 'Ctrl/⌘+Enter to apply');
  status.append(statusLeft, statusRight);

  element.append(header, banner, editorWrap, problemsEl, status);

  /* ---- state ---- */
  let destroyed = false;
  let dirty = false;
  let lastDoc: unknown = null;
  let parseErrors: SpecError[] = [];
  let lastAttemptFailed = false;
  let unsubscribe: (() => void) | null = null;

  const setStatus = (text: string, tone: 'muted' | 'ok' | 'warn' | 'error' = 'muted'): void => {
    statusLeft.textContent = text;
    statusLeft.style.color =
      tone === 'ok'
        ? 'var(--qw-success,#47df9a)'
        : tone === 'warn'
          ? 'var(--qw-warning,#f6be5c)'
          : tone === 'error'
            ? 'var(--qw-danger,#ff6f7f)'
            : 'var(--qw-code-muted,#6f8198)';
  };

  const renderGutter = (errorLines: Set<number>): void => {
    const count = Math.max(1, textarea.value.split('\n').length);
    const frag = document.createDocumentFragment();
    for (let i = 1; i <= count; i++) {
      const lineEl = document.createElement('div');
      lineEl.textContent = String(i);
      if (errorLines.has(i)) {
        lineEl.style.color = 'var(--qw-danger,#ff6f7f)';
        lineEl.style.fontWeight = '700';
      }
      frag.appendChild(lineEl);
    }
    gutter.textContent = '';
    gutter.appendChild(frag);
    gutter.scrollTop = textarea.scrollTop;
  };

  const currentProblems = (): Problem[] => {
    if (parseErrors.length > 0 && lastAttemptFailed) {
      return parseErrors.map((e) => ({ severity: 'error' as const, message: e.message, line: e.line, code: e.code }));
    }
    if (dirty) return [];
    const issues: ValidationIssue[] = store.getState().issues;
    return issues.map((i) => ({ severity: i.severity, message: i.message, line: i.line, code: i.code }));
  };

  const renderProblems = (): void => {
    const problems = currentProblems();
    const errorLines = new Set<number>();
    for (const p of problems) if (p.severity === 'error' && p.line !== undefined) errorLines.add(p.line);
    renderGutter(errorLines);

    problemsEl.textContent = '';
    if (problems.length === 0) {
      problemsEl.style.display = 'none';
      return;
    }
    problemsEl.style.display = 'block';
    const sorted = [...problems].sort((a, b) => {
      if (a.severity !== b.severity) return a.severity === 'error' ? -1 : 1;
      return (a.line ?? 1e9) - (b.line ?? 1e9);
    });
    let errors = 0;
    let warnings = 0;
    for (const p of sorted) {
      if (p.severity === 'error') errors++;
      else warnings++;
      const isError = p.severity === 'error';
      const color = isError ? 'var(--qw-danger,#ff6f7f)' : 'var(--qw-warning,#f6be5c)';
      const row = el(
        'button',
        [
          'display:flex',
          'align-items:flex-start',
          'gap:7px',
          'width:100%',
          'text-align:left',
          'border:0',
          'background:transparent',
          'color:var(--qw-text,#e8eef6)',
          'padding:4px 5px',
          'border-radius:5px',
          'cursor:pointer',
          'font:inherit',
          'font-family:var(--qw-font-sans,Inter,system-ui,sans-serif)',
          'font-size:11px',
          'line-height:1.4',
        ].join(';'),
      );
      row.type = 'button';
      row.title = p.line !== undefined ? `Jump to line ${p.line}` : p.message;
      row.append(el('span', `width:6px;height:6px;border-radius:50%;flex:0 0 auto;margin-top:4px;background:${color}`));
      const body = el('span', 'flex:1 1 auto;min-width:0;overflow-wrap:anywhere');
      if (p.line !== undefined) {
        body.appendChild(el('span', `color:${color};font-family:var(--qw-font-mono,monospace);font-size:10px;margin-right:6px`, `L${p.line}`));
      }
      body.appendChild(document.createTextNode(p.message));
      row.appendChild(body);
      row.addEventListener('mouseenter', () => {
        row.style.background = 'var(--qw-bg-hover, rgba(148,180,214,0.08))';
      });
      row.addEventListener('mouseleave', () => {
        row.style.background = 'transparent';
      });
      row.addEventListener('click', () => {
        if (p.line !== undefined) revealLine(p.line);
      });
      problemsEl.appendChild(row);
    }
    if (!dirty || parseErrors.length > 0) {
      statusRight.textContent = `${errors} error${errors === 1 ? '' : 's'} · ${warnings} warning${warnings === 1 ? '' : 's'}`;
      statusRight.style.color = errors > 0 ? 'var(--qw-danger,#ff6f7f)' : 'var(--qw-code-muted,#6f8198)';
    }
  };

  const updateSyncBanner = (): void => {
    banner.style.display = dirty ? 'flex' : 'none';
  };

  const setDirty = (value: boolean): void => {
    dirty = value;
    updateSyncBanner();
    if (dirty) {
      setStatus('Unsaved spec edits', 'warn');
      statusRight.textContent = 'Ctrl/⌘+Enter to apply';
      statusRight.style.color = 'var(--qw-code-muted,#6f8198)';
    }
  };

  const setTextInternal = (text: string, markDirty: boolean): void => {
    textarea.value = text;
    if (markDirty) {
      parseErrors = [];
      lastAttemptFailed = false;
      setDirty(true);
      renderProblems();
      setStatus('Unsaved spec edits', 'warn');
    } else {
      parseErrors = [];
      lastAttemptFailed = false;
      dirty = false;
      updateSyncBanner();
      renderProblems();
      setStatus('Synced with graph', 'ok');
    }
    gutter.scrollTop = textarea.scrollTop;
  };

  const revealLine = (line: number): void => {
    const lines = textarea.value.split('\n');
    const clamped = Math.max(1, Math.min(lines.length, line));
    let start = 0;
    for (let i = 0; i < clamped - 1; i++) start += lines[i].length + 1;
    const end = start + lines[clamped - 1].length;
    textarea.focus({ preventScroll: true });
    try {
      textarea.setSelectionRange(start, end);
    } catch {
      // ignore
    }
    const targetTop = Math.max(0, (clamped - 1) * LINE_HEIGHT - textarea.clientHeight / 2 + LINE_HEIGHT);
    textarea.scrollTop = targetTop;
    gutter.scrollTop = textarea.scrollTop;
  };

  const apply = (): boolean => {
    const text = textarea.value;
    const res = store.loadSpec(text, { label: 'Apply spec' });
    lastDoc = store.getDocument();
    if (!res.ok) {
      parseErrors = res.errors;
      lastAttemptFailed = true;
      setStatus(`Parse failed · ${res.errors.length} error${res.errors.length === 1 ? '' : 's'}`, 'error');
      renderProblems();
      options.onStatus?.(`Spec parse failed (${res.errors[0]?.line ?? '?'}: ${res.errors[0]?.message ?? 'error'}).`, 'error');
      return false;
    }
    parseErrors = [];
    lastAttemptFailed = false;
    dirty = false;
    updateSyncBanner();
    const v = store.getState().validation;
    setStatus(
      v.errorCount > 0 ? `Applied with ${v.errorCount} validation error${v.errorCount === 1 ? '' : 's'}` : 'Applied to graph',
      v.errorCount > 0 ? 'warn' : 'ok',
    );
    renderProblems();
    options.onStatus?.(
      v.errorCount > 0 ? `Spec applied with ${v.errorCount} validation error(s).` : 'Spec applied to graph.',
      v.errorCount > 0 ? 'info' : 'success',
    );
    return true;
  };

  const revert = (): void => {
    const canonical = store.toSpec();
    textarea.value = canonical;
    // Re-parse the canonical text without touching history so validation line
    // references match what is shown in the editor.
    const res = store.loadSpec(canonical, { history: false, label: 'Reload spec' });
    lastDoc = store.getDocument();
    parseErrors = [];
    lastAttemptFailed = false;
    dirty = false;
    updateSyncBanner();
    if (!res.ok) {
      parseErrors = res.errors;
      lastAttemptFailed = true;
    }
    renderProblems();
    setStatus(res.ok ? 'Synced with graph' : 'Reload failed', res.ok ? 'ok' : 'error');
    gutter.scrollTop = textarea.scrollTop;
    options.onStatus?.('Reloaded spec from graph.', 'info');
  };

  const format = (): void => {
    const canonical = store.toSpec();
    if (textarea.value === canonical) {
      setTextInternal(canonical, false);
      options.onStatus?.('Spec is already canonical.', 'info');
      return;
    }
    textarea.value = canonical;
    const ok = apply();
    if (ok) {
      setTextInternal(store.toSpec(), false);
      options.onStatus?.('Spec formatted canonically.', 'success');
    }
  };

  /* ---- events ---- */
  textarea.addEventListener('input', () => {
    setDirty(textarea.value !== store.toSpec());
    parseErrors = [];
    lastAttemptFailed = false;
    renderProblems();
    gutter.scrollTop = textarea.scrollTop;
  });

  textarea.addEventListener('scroll', () => {
    gutter.scrollTop = textarea.scrollTop;
  });

  textarea.addEventListener('keydown', (e) => {
    if ((e.ctrlKey || e.metaKey) && e.key === 'Enter') {
      e.preventDefault();
      apply();
      return;
    }
    if (e.key === 'Tab' && !e.shiftKey && !e.ctrlKey && !e.metaKey && !e.altKey) {
      e.preventDefault();
      const start = textarea.selectionStart;
      const end = textarea.selectionEnd;
      const value = textarea.value;
      textarea.value = `${value.slice(0, start)}  ${value.slice(end)}`;
      textarea.selectionStart = textarea.selectionEnd = start + 2;
      setDirty(textarea.value !== store.toSpec());
      renderProblems();
      gutter.scrollTop = textarea.scrollTop;
    }
  });

  applyBtn.addEventListener('click', () => apply());
  revertBtn.addEventListener('click', () => revert());
  formatBtn.addEventListener('click', () => format());
  reloadBtn.addEventListener('click', () => revert());

  const onStoreChange = (state: GraphStoreState): void => {
    if (destroyed) return;
    if (state.document !== lastDoc) {
      lastDoc = state.document;
      if (!dirty) {
        textarea.value = store.toSpec();
        parseErrors = [];
        lastAttemptFailed = false;
        renderProblems();
        setStatus('Synced with graph', 'ok');
        gutter.scrollTop = textarea.scrollTop;
        updateSyncBanner();
      } else {
        updateSyncBanner();
      }
      return;
    }
    // Validation/selection emits only refresh the problem list when synced.
    if (!dirty) renderProblems();
  };

  // Initial sync.
  lastDoc = store.getDocument();
  unsubscribe = store.subscribe(onStoreChange);
  setTextInternal(store.toSpec(), false);

  return {
    element,
    getText: () => textarea.value,
    setText: (text: string, markDirty = true) => {
      setTextInternal(text, markDirty);
    },
    apply,
    format,
    revert,
    revealLine,
    focus: () => {
      textarea.focus({ preventScroll: true });
    },
    refresh: () => {
      if (!dirty) setTextInternal(store.toSpec(), false);
      else renderProblems();
    },
    destroy: () => {
      destroyed = true;
      if (unsubscribe) unsubscribe();
      if (element.parentElement) element.parentElement.removeChild(element);
    },
  };
}

/**
 * QWAN Studio — qbin Inspector view.
 *
 * Complete inspector shell: file open (picker + drag/drop + demo), overview
 * cards, error/warning surfaces, and accessible tabs for
 * Sections / Tensors / Graph / Strings.
 *
 * View contract: mount(root, ctx) -> ViewHandle. The context is treated
 * structurally so the view has no hard dependency on the shell build.
 */

import {
  makeDemoQbin,
  parseQbin,
  parseQbinFile,
} from './qbin_model';
import { QbinBankInfo, StringPoolEntryInfo } from './types';
import { createSectionViewer } from './components/section_viewer';
import { createTensorInspector } from './components/tensor_inspector';
import { createGraphInspector } from './components/graph_inspector';
import { fmtBytes, fmtClock, fmtInt, h, escapeHtml } from '../train/util';

export interface ViewHandle {
  element?: HTMLElement;
  unmount(): void;
  /** Optional shell hook to refresh theme-dependent rendering. */
  refresh?(): void;
}

type TabId = 'sections' | 'tensors' | 'graph' | 'strings';

const STYLE_ID = 'qw-a18-inspect-styles';

const INSPECT_CSS = `
.qw-inspect-shell, .qw-inspect-shell * { box-sizing: border-box; }
.qw-inspect-shell [hidden] { display: none !important; }
.qw-inspect-shell {
  --qi-bg: var(--qw-bg-canvas, #080c12);
  --qi-surface: var(--qw-bg-surface, #0f1620);
  --qi-raised: var(--qw-bg-surface-raised, #131c28);
  --qi-inset: var(--qw-bg-inset, #0a1018);
  --qi-border: var(--qw-border, rgba(148,180,214,0.16));
  --qi-border-strong: var(--qw-border-strong, rgba(148,180,214,0.28));
  --qi-text: var(--qw-text, #e8eef6);
  --qi-muted: var(--qw-text-muted, #9aa9bd);
  --qi-subtle: var(--qw-text-subtle, #6f7f94);
  --qi-accent: var(--qw-accent, #57e3c2);
  --qi-accent-soft: var(--qw-accent-soft, rgba(87,227,194,0.12));
  --qi-info: var(--qw-info, #62b6ff);
  --qi-success: var(--qw-success, #47df9a);
  --qi-warning: var(--qw-warning, #f6be5c);
  --qi-danger: var(--qw-danger, #ff6f7f);
  --qi-mono: var(--qw-font-mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace);
  color: var(--qi-text);
  font-family: var(--qw-font-sans, system-ui, -apple-system, 'Segoe UI', sans-serif);
  font-size: 13px;
  line-height: 1.45;
  padding: 18px 20px 28px;
  max-width: 1560px;
  margin: 0 auto;
  overflow-y: auto;
  height: 100%;
}
.qw-inspect-shell h2, .qw-inspect-shell h3, .qw-inspect-shell h4 { color: var(--qi-text); margin: 0; font-weight: 600; letter-spacing: -0.01em; }
.qw-inspect-shell h2 { font-size: 20px; }
.qw-inspect-shell h3 { font-size: 14px; }
.qw-inspect-shell h4 { font-size: 12.5px; }
.qw-inspect-shell p { margin: 0; }
.qw-inspect-shell .qw-muted { color: var(--qi-muted); }
.qw-inspect-shell .qw-mono { font-family: var(--qi-mono); font-size: 12px; }
.qw-inspect-shell .qw-break { word-break: break-all; overflow-wrap: anywhere; }
.qw-inspect-shell .qw-sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0; }
.qw-inspect-shell .qw-card { background: var(--qi-surface); border: 1px solid var(--qi-border); border-radius: 10px; overflow: hidden; }
.qw-inspect-shell .qw-card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 14px; border-bottom: 1px solid var(--qi-border); flex-wrap: wrap; }
.qw-inspect-shell .qw-card-headline { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.qw-inspect-shell .qw-card-title { font-size: 13.5px; font-weight: 600; }
.qw-inspect-shell .qw-card-subtitle { color: var(--qi-muted); font-size: 11.5px; }
.qw-inspect-shell .qw-card-actions { display: flex; gap: 6px; align-items: center; }
.qw-inspect-shell .qw-btn { display: inline-flex; align-items: center; gap: 6px; height: 30px; padding: 0 11px; border-radius: 7px; border: 1px solid transparent; font: inherit; font-size: 12px; font-weight: 500; cursor: pointer; background: transparent; color: var(--qi-text); transition: background .12s, border-color .12s, color .12s; white-space: nowrap; }
.qw-inspect-shell .qw-btn:focus-visible { outline: 2px solid var(--qi-accent); outline-offset: 1px; }
.qw-inspect-shell .qw-btn:disabled { opacity: .45; cursor: not-allowed; }
.qw-inspect-shell .qw-btn-primary { background: var(--qi-accent); color: var(--qw-text-on-accent, #05201a); }
.qw-inspect-shell .qw-btn-primary:hover:not(:disabled) { background: var(--qw-accent-hover, #72eed1); }
.qw-inspect-shell .qw-btn-secondary { background: var(--qi-raised); border-color: var(--qi-border); }
.qw-inspect-shell .qw-btn-secondary:hover:not(:disabled) { border-color: var(--qi-border-strong); background: var(--qw-bg-hover, rgba(148,180,214,.08)); }
.qw-inspect-shell .qw-btn-ghost { color: var(--qi-muted); }
.qw-inspect-shell .qw-btn-ghost:hover:not(:disabled) { color: var(--qi-text); background: var(--qw-bg-hover, rgba(148,180,214,.08)); }
.qw-inspect-shell .qw-btn-sm { height: 26px; padding: 0 9px; font-size: 11.5px; }
.qw-inspect-shell .qw-btn-xs { height: 22px; padding: 0 7px; font-size: 11px; }
.qw-inspect-shell .qw-input, .qw-inspect-shell .qw-select { background: var(--qi-inset); border: 1px solid var(--qi-border); color: var(--qi-text); border-radius: 7px; height: 30px; padding: 0 9px; font: inherit; font-size: 12px; min-width: 0; }
.qw-inspect-shell .qw-input:focus, .qw-inspect-shell .qw-select:focus { outline: none; border-color: var(--qi-accent); box-shadow: 0 0 0 2px var(--qi-accent-soft); }
.qw-inspect-shell .qw-input-sm { height: 26px; font-size: 11.5px; width: 190px; max-width: 100%; }
.qw-inspect-shell .qw-input-mono { font-family: var(--qi-mono); }
.qw-inspect-shell .qw-inline-field { display: inline-flex; align-items: center; gap: 6px; color: var(--qi-muted); font-size: 11.5px; }
.qw-inspect-shell .qw-badge, .qw-inspect-shell .qw-kind-badge, .qw-inspect-shell .qw-crc-badge, .qw-inspect-shell .qw-dtype-badge, .qw-inspect-shell .qw-op-badge, .qw-inspect-shell .qw-op-tag {
  display: inline-flex; align-items: center; gap: 4px; padding: 1px 7px; border-radius: 999px; font-size: 10.5px; font-weight: 600; letter-spacing: .02em; white-space: nowrap; border: 1px solid var(--qi-border); background: var(--qi-raised); color: var(--qi-muted);
}
.qw-inspect-shell .qw-badge-neutral { color: var(--qi-muted); }
.qw-inspect-shell .qw-kind-badge { color: var(--qi-info); border-color: rgba(98,182,255,.3); background: rgba(98,182,255,.1); font-weight: 500; }
.qw-inspect-shell .qw-crc-badge.is-ok { color: var(--qi-success); border-color: rgba(71,223,154,.35); background: rgba(71,223,154,.1); }
.qw-inspect-shell .qw-crc-badge.is-mismatch { color: var(--qi-danger); border-color: rgba(255,111,127,.4); background: rgba(255,111,127,.12); }
.qw-inspect-shell .qw-crc-badge.is-deferred, .qw-inspect-shell .qw-crc-badge.is-unchecked { color: var(--qi-warning); border-color: rgba(246,190,92,.35); background: rgba(246,190,92,.1); }
.qw-inspect-shell .qw-dtype-badge { color: var(--qi-accent); border-color: rgba(87,227,194,.3); background: rgba(87,227,194,.1); font-family: var(--qi-mono); }
.qw-inspect-shell .qw-op-badge { color: #b49cff; border-color: rgba(180,156,255,.35); background: rgba(180,156,255,.1); font-family: var(--qi-mono); font-weight: 500; }
.qw-inspect-shell .qw-op-tag { font-size: 10px; padding: 0 5px; margin-left: 5px; font-family: var(--qi-mono); font-weight: 500; }
.qw-inspect-shell .qw-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; padding: 34px 18px; text-align: center; color: var(--qi-muted); }
.qw-inspect-shell .qw-empty-sm { padding: 18px 12px; font-size: 12px; }
.qw-inspect-shell .qw-alert { padding: 9px 12px; border-radius: 8px; font-size: 12px; border: 1px solid var(--qi-border); line-height: 1.45; }
.qw-inspect-shell .qw-alert-danger { background: rgba(255,111,127,.1); border-color: rgba(255,111,127,.35); color: #ffd4d9; }
.qw-inspect-shell .qw-alert-warning { background: rgba(246,190,92,.1); border-color: rgba(246,190,92,.3); color: #f9e2b6; margin-top: 8px; }
.qw-inspect-shell .qw-error-list { margin: 6px 0 0; padding-left: 18px; list-style: disc; font-family: var(--qi-mono); font-size: 11.5px; }
.qw-inspect-shell .qw-btn-icon { width: 32px; padding: 0; justify-content: center; }

/* Toolbar + drop zone */
.qw-inspect-toolbar { display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap; margin-bottom: 14px; }
.qw-inspect-title-block { display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.qw-inspect-eyebrow { font-size: 10.5px; letter-spacing: .12em; text-transform: uppercase; color: var(--qi-accent); font-weight: 600; }
.qw-inspect-fileline { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.qw-inspect-filename { font-family: var(--qi-mono); font-size: 13px; color: var(--qi-muted); word-break: break-all; }
.qw-inspect-actions { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.qw-inspect-drop {
  border: 1px dashed var(--qi-border-strong); border-radius: 12px; padding: 14px 16px; display: flex; align-items: center; justify-content: space-between; gap: 14px; flex-wrap: wrap; background: linear-gradient(180deg, rgba(87,227,194,.035), transparent); margin-bottom: 14px;
}
.qw-inspect-drop.is-dragover { border-color: var(--qi-accent); background: var(--qi-accent-soft); }
.qw-inspect-drop-text { display: flex; flex-direction: column; gap: 3px; min-width: 220px; }
.qw-inspect-drop-title { font-weight: 600; font-size: 13px; }
.qw-inspect-drop-hint { color: var(--qi-muted); font-size: 11.5px; }
.qw-inspect-drop.is-compact { padding: 8px 12px; margin-bottom: 12px; }

/* Overview */
.qw-inspect-overview { display: flex; flex-direction: column; gap: 12px; margin-bottom: 14px; }
.qw-overview-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(150px, 1fr)); gap: 10px; }
.qw-overview-card { background: var(--qi-surface); border: 1px solid var(--qi-border); border-radius: 10px; padding: 10px 12px; display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.qw-overview-card.is-good { border-color: rgba(71,223,154,.32); }
.qw-overview-card.is-bad { border-color: rgba(255,111,127,.42); background: rgba(255,111,127,.06); }
.qw-overview-card.is-warn { border-color: rgba(246,190,92,.32); }
.qw-overview-label { font-size: 10.5px; text-transform: uppercase; letter-spacing: .07em; color: var(--qi-subtle); font-weight: 600; }
.qw-overview-value { font-size: 16px; font-weight: 600; font-family: var(--qi-mono); word-break: break-word; line-height: 1.25; }
.qw-overview-sub { font-size: 11px; color: var(--qi-muted); font-family: var(--qi-mono); word-break: break-word; }
.qw-overview-two-col { display: grid; grid-template-columns: repeat(auto-fit, minmax(320px, 1fr)); gap: 12px; }
.qw-overview-panel { padding: 10px 12px; display: flex; flex-direction: column; gap: 8px; }
.qw-overview-panel h3 { display: flex; align-items: center; gap: 6px; }
.qw-kv-list { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 6px 14px; }
.qw-kv { display: flex; gap: 8px; align-items: baseline; min-width: 0; font-size: 11.5px; }
.qw-kv dt { color: var(--qi-subtle); white-space: nowrap; min-width: 92px; }
.qw-kv dd { margin: 0; font-family: var(--qi-mono); color: var(--qi-text); word-break: break-all; min-width: 0; }
.qw-meta-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(230px, 1fr)); gap: 8px 16px; padding: 12px 14px; }
.qw-meta-item { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.qw-meta-item dt { font-size: 10.5px; text-transform: uppercase; letter-spacing: .05em; color: var(--qi-subtle); font-weight: 600; }
.qw-meta-item dd { margin: 0; font-size: 12px; color: var(--qi-text); min-width: 0; }
.qw-inspect-errors { display: flex; flex-direction: column; gap: 8px; margin-bottom: 14px; }
.qw-inspect-errors .qw-alert { max-height: 180px; overflow: auto; }
.qw-error-title { font-weight: 600; margin-bottom: 4px; display: flex; gap: 6px; align-items: center; }

/* Tabs */
.qw-inspect-tabs { display: flex; gap: 2px; border-bottom: 1px solid var(--qi-border); margin-bottom: 14px; overflow-x: auto; }
.qw-inspect-tab { display: inline-flex; align-items: center; gap: 7px; padding: 8px 12px; background: transparent; border: none; border-bottom: 2px solid transparent; color: var(--qi-muted); font: inherit; font-size: 12.5px; font-weight: 500; cursor: pointer; white-space: nowrap; }
.qw-inspect-tab:hover { color: var(--qi-text); }
.qw-inspect-tab:focus-visible { outline: 2px solid var(--qi-accent); outline-offset: -2px; border-radius: 4px 4px 0 0; }
.qw-inspect-tab.is-active { color: var(--qi-accent); border-bottom-color: var(--qi-accent); }
.qw-inspect-tab-count { font-family: var(--qi-mono); font-size: 10.5px; padding: 0 5px; border-radius: 999px; background: var(--qi-raised); border: 1px solid var(--qi-border); color: var(--qi-muted); }
.qw-inspect-panel { display: flex; flex-direction: column; gap: 12px; }
.qw-section-note { color: var(--qi-muted); font-size: 12px; }

/* Tables */
.qw-table-scroll { overflow: auto; max-width: 100%; }
.qw-data-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.qw-data-table th { text-align: left; font-size: 10.5px; text-transform: uppercase; letter-spacing: .05em; color: var(--qi-subtle); font-weight: 600; padding: 7px 10px; border-bottom: 1px solid var(--qi-border); white-space: nowrap; position: sticky; top: 0; background: var(--qi-surface); z-index: 1; }
.qw-data-table td { padding: 6px 10px; border-bottom: 1px solid var(--qi-border); vertical-align: top; }
.qw-data-table tbody tr:last-child td { border-bottom: none; }
.qw-data-table tbody tr:hover td { background: var(--qw-bg-hover, rgba(148,180,214,.06)); }
.qw-data-table tbody tr.is-selected td { background: var(--qi-accent-soft); }
.qw-data-table tbody tr[tabindex] { cursor: pointer; }
.qw-data-table tbody tr:focus-visible { outline: 2px solid var(--qi-accent); outline-offset: -2px; }
.qw-nowrap { white-space: nowrap; }
.qw-crc-cell { color: var(--qi-muted); }
.qw-section-table-wrap { max-height: 340px; }
.qw-section-row.is-error td { background: rgba(255,111,127,.05); }
.qw-section-name { display: block; font-weight: 600; font-size: 12px; }
.qw-section-desc { display: block; color: var(--qi-muted); font-size: 11px; margin-top: 1px; }
.qw-inspect-sections { display: flex; flex-direction: column; gap: 12px; }
.qw-section-detail { padding-bottom: 12px; }
.qw-section-detail .qw-meta-grid { padding-top: 0; }
.qw-section-detail-head { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 0 14px 8px; }

/* Hex preview */
.qw-hex-pane { display: flex; flex-direction: column; }
.qw-hex-head { align-items: flex-start; }
.qw-hex-tools { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.qw-hex-jump { width: 132px; height: 26px; font-size: 11.5px; }
.qw-hex-note { padding: 6px 14px; color: var(--qi-muted); font-size: 11px; border-bottom: 1px solid var(--qi-border); }
.qw-hex-scroll { height: 396px; overflow: auto; background: var(--qi-inset); position: relative; font-family: var(--qi-mono); font-size: 12px; outline: none; }
.qw-hex-scroll:focus-visible { box-shadow: inset 0 0 0 2px var(--qi-accent); }
.qw-hex-spacer { position: relative; min-width: 100%; width: max-content; }
.qw-hex-rows { font-family: var(--qi-mono); }
.qw-hex-row { display: flex; align-items: center; gap: 14px; padding: 0 14px; white-space: pre; line-height: 22px; font-family: var(--qi-mono); }
.qw-hex-row:hover { background: var(--qw-bg-hover, rgba(148,180,214,.06)); }
.qw-hex-off { color: var(--qi-subtle); user-select: none; min-width: 72px; }
.qw-hex-bytes { color: var(--qi-text); letter-spacing: .02em; }
.qw-hex-ascii { color: var(--qi-info); opacity: .85; }
.qw-hex-more { padding: 8px 14px; color: var(--qi-muted); font-size: 11.5px; font-family: var(--qi-mono); }

/* Tensors */
.qw-tensor-inspector { display: grid; grid-template-columns: minmax(230px, 300px) minmax(0, 1fr); gap: 12px; align-items: start; }
.qw-tensor-list-pane { display: flex; flex-direction: column; max-height: 760px; }
.qw-tensor-filters { display: flex; flex-direction: column; gap: 6px; padding: 10px 12px; border-bottom: 1px solid var(--qi-border); }
.qw-tensor-list { overflow-y: auto; padding: 6px; display: flex; flex-direction: column; gap: 3px; }
.qw-tensor-item { display: flex; flex-direction: column; gap: 3px; text-align: left; background: transparent; border: 1px solid transparent; border-radius: 7px; padding: 7px 8px; color: var(--qi-text); cursor: pointer; font: inherit; width: 100%; }
.qw-tensor-item:hover { background: var(--qw-bg-hover, rgba(148,180,214,.06)); }
.qw-tensor-item:focus-visible { outline: 2px solid var(--qi-accent); outline-offset: -1px; }
.qw-tensor-item.is-selected { background: var(--qi-accent-soft); border-color: var(--qi-accent-border, rgba(87,227,194,.32)); }
.qw-tensor-item.is-error { border-color: rgba(255,111,127,.4); }
.qw-tensor-item-top { display: flex; align-items: center; justify-content: space-between; gap: 6px; }
.qw-tensor-item-name { font-family: var(--qi-mono); font-size: 11.5px; font-weight: 600; word-break: break-all; }
.qw-tensor-item-meta { display: flex; align-items: center; justify-content: space-between; gap: 8px; font-size: 11px; color: var(--qi-muted); }
.qw-tensor-detail { padding-bottom: 6px; min-width: 0; }
.qw-tensor-detail-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; padding: 12px 14px; border-bottom: 1px solid var(--qi-border); flex-wrap: wrap; }
.qw-tensor-title-row { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.qw-tensor-meta { border-bottom: 1px solid var(--qi-border); }
.qw-tensor-section { padding: 12px 14px; display: flex; flex-direction: column; gap: 10px; border-bottom: 1px solid var(--qi-border); }
.qw-tensor-section:last-child { border-bottom: none; }
.qw-tensor-section-head { display: flex; align-items: center; justify-content: space-between; gap: 10px; flex-wrap: wrap; }
.qw-subtitle { font-size: 12.5px; font-weight: 600; }
.qw-stat-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(108px, 1fr)); gap: 8px; }
.qw-stat-card { background: var(--qi-raised); border: 1px solid var(--qi-border); border-radius: 8px; padding: 7px 9px; display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.qw-stat-card.is-good { border-color: rgba(71,223,154,.3); }
.qw-stat-card.is-bad { border-color: rgba(255,111,127,.4); }
.qw-stat-card.is-warn { border-color: rgba(246,190,92,.35); }
.qw-stat-label { font-size: 10px; text-transform: uppercase; letter-spacing: .06em; color: var(--qi-subtle); font-weight: 600; }
.qw-stat-value { font-size: 13px; font-weight: 600; color: var(--qi-text); word-break: break-word; }
.qw-histogram-wrap { background: var(--qi-inset); border: 1px solid var(--qi-border); border-radius: 8px; padding: 8px 10px; }
.qw-histogram { display: block; max-width: 480px; width: 100%; height: auto; }
.qw-tensor-sample-wrap { max-height: 300px; border: 1px solid var(--qi-border); border-radius: 8px; }
.qw-tensor-preview-note { font-size: 11px; }
.qw-segmented { display: inline-flex; background: var(--qi-inset); border: 1px solid var(--qi-border); border-radius: 7px; padding: 2px; gap: 2px; }
.qw-seg-btn { background: transparent; border: none; color: var(--qi-muted); font: inherit; font-size: 11.5px; padding: 4px 9px; border-radius: 5px; cursor: pointer; }
.qw-seg-btn:hover { color: var(--qi-text); }
.qw-seg-btn:focus-visible { outline: 2px solid var(--qi-accent); outline-offset: 1px; }
.qw-seg-btn.is-active { background: var(--qi-raised); color: var(--qi-accent); box-shadow: 0 1px 2px rgba(0,0,0,.25); }
.qw-tensor-hex { background: var(--qi-inset); border: 1px solid var(--qi-border); border-radius: 8px; padding: 8px 0; overflow-x: auto; max-height: 300px; overflow-y: auto; }
.qw-float-grid { display: grid; grid-template-columns: repeat(auto-fill, minmax(118px, 1fr)); gap: 4px; background: var(--qi-inset); border: 1px solid var(--qi-border); border-radius: 8px; padding: 8px; max-height: 300px; overflow: auto; }
.qw-float-cell { display: flex; align-items: baseline; gap: 6px; padding: 2px 5px; border-radius: 4px; font-family: var(--qi-mono); font-size: 11px; }
.qw-float-cell:hover { background: var(--qw-bg-hover, rgba(148,180,214,.06)); }
.qw-float-cell.is-bad .qw-float-val { color: var(--qi-danger); }
.qw-float-cell.is-warn .qw-float-val { color: var(--qi-warning); }
.qw-float-idx { color: var(--qi-subtle); min-width: 22px; text-align: right; user-select: none; }
.qw-float-val { color: var(--qi-text); word-break: break-all; }

/* Graph */
.qw-graph-inspector { display: flex; flex-direction: column; gap: 12px; }
.qw-graph-content { display: flex; flex-direction: column; gap: 12px; }
.qw-graph-content[hidden] { display: none !important; }
.qw-graph-stats { grid-template-columns: repeat(auto-fit, minmax(128px, 1fr)); }
.qw-graph-warnings:empty { display: none; }
.qw-graph-warnings { display: flex; flex-direction: column; gap: 6px; }
.qw-graph-warnings .qw-alert-warning { margin-top: 0; }
.qw-op-list { display: flex; flex-direction: column; gap: 2px; padding: 8px 12px 12px; max-height: 240px; overflow-y: auto; }
.qw-op-row { display: grid; grid-template-columns: minmax(90px, 160px) 1fr 38px; align-items: center; gap: 10px; background: transparent; border: 1px solid transparent; border-radius: 6px; padding: 4px 6px; cursor: pointer; color: var(--qi-text); font: inherit; text-align: left; }
.qw-op-row:hover { background: var(--qw-bg-hover, rgba(148,180,214,.06)); }
.qw-op-row:focus-visible { outline: 2px solid var(--qi-accent); outline-offset: -1px; }
.qw-op-row.is-active { background: var(--qi-accent-soft); border-color: var(--qi-accent-border, rgba(87,227,194,.32)); }
.qw-op-name { font-size: 11.5px; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.qw-op-bar { height: 6px; background: var(--qi-inset); border-radius: 999px; overflow: hidden; border: 1px solid var(--qi-border); }
.qw-op-bar-fill { display: block; height: 100%; background: linear-gradient(90deg, var(--qi-accent), var(--qi-info)); border-radius: 999px; min-width: 2px; }
.qw-op-count { text-align: right; font-size: 11.5px; color: var(--qi-muted); }
.qw-topo-card .qw-card-head { border-bottom: none; padding-bottom: 4px; }
.qw-topo-strip { display: flex; flex-wrap: wrap; gap: 4px; list-style: none; margin: 0; padding: 4px 12px 12px; max-height: 180px; overflow-y: auto; }
.qw-topo-item { display: inline-flex; align-items: center; }
.qw-topo-item:not(:last-child)::after { content: '→'; color: var(--qi-subtle); font-size: 11px; margin: 0 2px; }
.qw-topo-chip { display: inline-flex; align-items: center; gap: 5px; background: var(--qi-raised); border: 1px solid var(--qi-border); border-radius: 999px; padding: 2px 8px 2px 3px; color: var(--qi-text); font: inherit; font-size: 11px; cursor: pointer; }
.qw-topo-chip:hover { border-color: var(--qi-border-strong); }
.qw-topo-chip:focus-visible { outline: 2px solid var(--qi-accent); outline-offset: 1px; }
.qw-topo-chip.is-selected { border-color: var(--qi-accent); background: var(--qi-accent-soft); }
.qw-topo-rank { display: inline-flex; align-items: center; justify-content: center; min-width: 17px; height: 17px; border-radius: 999px; background: var(--qi-inset); color: var(--qi-muted); font-family: var(--qi-mono); font-size: 9.5px; padding: 0 3px; }
.qw-topo-name { font-family: var(--qi-mono); font-size: 10.5px; }
.qw-graph-io { display: flex; flex-wrap: wrap; gap: 6px; padding: 0 12px 12px; }
.qw-graph-io .qw-fact-chip { display: inline-flex; gap: 5px; align-items: baseline; background: var(--qi-inset); border: 1px solid var(--qi-border); border-radius: 6px; padding: 3px 7px; font-size: 11px; }
.qw-graph-io .qw-fact-key { color: var(--qi-subtle); text-transform: uppercase; font-size: 9.5px; letter-spacing: .05em; }
.qw-graph-node-tools { display: flex; gap: 6px; align-items: center; flex-wrap: wrap; }
.qw-graph-table-wrap { max-height: 320px; }
.qw-graph-node-row.is-selected td { background: var(--qi-accent-soft); }
.qw-graph-refs { max-width: 240px; }
.qw-ref-chip { display: inline-block; background: var(--qi-inset); border: 1px solid var(--qi-border); border-radius: 4px; padding: 0 4px; font-size: 10.5px; margin: 1px 2px 1px 0; max-width: 160px; overflow: hidden; text-overflow: ellipsis; white-space: nowrap; vertical-align: bottom; }
.qw-graph-lower { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 12px; align-items: start; }
.qw-graph-edge-row.is-highlighted td { background: rgba(98,182,255,.06); }
.qw-attr-list { display: flex; flex-direction: column; gap: 8px; padding: 10px 12px 12px; max-height: 340px; overflow-y: auto; }
.qw-attr-item { background: var(--qi-inset); border: 1px solid var(--qi-border); border-radius: 8px; padding: 7px 9px; display: flex; flex-direction: column; gap: 4px; }
.qw-attr-head { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; font-size: 11px; }
.qw-attr-key { font-weight: 600; color: var(--qi-accent); font-size: 11.5px; }
.qw-attr-value { margin: 0; font-size: 11.5px; color: var(--qi-text); white-space: pre-wrap; word-break: break-word; max-height: 100px; overflow-y: auto; font-family: var(--qi-mono); }

/* Strings + metadata */
.qw-strings-layout { display: grid; grid-template-columns: minmax(0, 1.5fr) minmax(280px, 1fr); gap: 12px; align-items: start; }
.qw-strings-tools { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; }
.qw-string-table-wrap { max-height: 520px; }
.qw-string-text { font-family: var(--qi-mono); font-size: 11.5px; white-space: pre-wrap; word-break: break-all; max-width: 520px; }
.qw-string-table td:first-child { color: var(--qi-subtle); }
.qw-meta-table td:first-child { font-family: var(--qi-mono); color: var(--qi-accent); white-space: nowrap; }
.qw-meta-table td:last-child { font-family: var(--qi-mono); word-break: break-all; }
.qw-empty-hero { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 10px; padding: 54px 20px; text-align: center; border: 1px dashed var(--qi-border-strong); border-radius: 12px; background: linear-gradient(180deg, rgba(87,227,194,.03), transparent); }
.qw-empty-hero h2 { font-size: 16px; }
.qw-empty-hero p { color: var(--qi-muted); max-width: 520px; font-size: 12.5px; }
.qw-empty-hero .qw-empty-icon { color: var(--qi-accent); opacity: .8; margin-bottom: 2px; }
.qw-inspect-loading { display: flex; align-items: center; gap: 8px; color: var(--qi-muted); font-size: 12px; padding: 8px 0; }
.qw-spinner { width: 14px; height: 14px; border-radius: 50%; border: 2px solid var(--qi-border); border-top-color: var(--qi-accent); animation: qw-spin .8s linear infinite; }
@keyframes qw-spin { to { transform: rotate(360deg); } }
@media (prefers-reduced-motion: reduce) { .qw-inspect-shell .qw-spinner { animation: none; } }
@media (max-width: 920px) {
  .qw-inspect-shell { padding: 12px 12px 24px; }
  .qw-tensor-inspector { grid-template-columns: 1fr; }
  .qw-tensor-list-pane { max-height: 280px; }
  .qw-strings-layout { grid-template-columns: 1fr; }
}
`;

function injectStyles(): void {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = INSPECT_CSS;
  document.head.append(style);
}

function tabButton(id: TabId, label: string): HTMLButtonElement {
  const btn = h('button', {
    class: 'qw-inspect-tab',
    attrs: { type: 'button', role: 'tab', id: `qw-inspect-tab-${id}`, 'aria-controls': `qw-inspect-panel-${id}`, 'aria-selected': 'false', tabindex: '-1', 'data-tab': id },
  });
  btn.append(h('span', { text: label }), h('span', { class: 'qw-inspect-tab-count', text: '0' }));
  return btn;
}

function stringMatches(entry: StringPoolEntryInfo, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  return entry.text.toLowerCase().includes(q) || String(entry.index).includes(q) || entry.offset.toString(16).includes(q.replace(/^0x/, ''));
}

/** Mount the qbin inspector view into `root`. */
export function mount(root: HTMLElement, ctx?: unknown): ViewHandle {
  injectStyles();

  const shell = h('div', { class: 'qw-inspect-shell', attrs: { 'data-view': 'inspect' } });
  root.append(shell);

  // -- Header / toolbar -----------------------------------------------------
  const fileInput = h('input', {
    class: 'qw-sr-only',
    attrs: { type: 'file', accept: '.qbin,application/octet-stream', 'aria-label': 'Open qbin file' },
  });
  const openBtn = h('button', { class: 'qw-btn qw-btn-primary', attrs: { type: 'button' }, html: `<svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true"><path d="M2 4.5A1.5 1.5 0 0 1 3.5 3h3l1.2 1.5h4.8A1.5 1.5 0 0 1 14 6v6A1.5 1.5 0 0 1 12.5 13.5h-9A1.5 1.5 0 0 1 2 12V4.5Z" fill="none" stroke="currentColor" stroke-width="1.4"/></svg><span>Open .qbin</span>` });
  const demoBtn = h('button', { class: 'qw-btn qw-btn-secondary', attrs: { type: 'button' }, text: 'Load demo qbin' });
  const fileline = h('div', { class: 'qw-inspect-fileline' });
  const statusPill = h('span', { class: 'qw-badge qw-badge-neutral', attrs: { 'data-role': 'status' }, text: 'NO FILE' });
  fileline.append(h('h2', { text: 'qbin Inspector' }), statusPill);

  const header = h('div', { class: 'qw-inspect-toolbar' },
    h('div', { class: 'qw-inspect-title-block' },
      h('span', { class: 'qw-inspect-eyebrow', text: 'MODEL ARTIFACT · QBIN v2' }),
      fileline,
      h('span', { class: 'qw-inspect-filename', attrs: { 'data-role': 'filename' }, text: 'No file loaded' }),
    ),
    h('div', { class: 'qw-inspect-actions' }, openBtn, demoBtn, fileInput),
  );

  // -- Drop zone ------------------------------------------------------------
  const dropText = h('div', { class: 'qw-inspect-drop-text' },
    h('span', { class: 'qw-inspect-drop-title', text: 'Drop a .qbin file here' }),
    h('span', { class: 'qw-inspect-drop-hint', text: 'Parsed entirely in your browser with bounds-checked DataView reads and CRC32C verification. Nothing is uploaded.' }),
  );
  const dropBtn = h('button', { class: 'qw-btn qw-btn-secondary', attrs: { type: 'button' }, text: 'Choose file…' });
  const dropZone = h('div', { class: 'qw-inspect-drop' }, dropText, dropBtn);

  // -- Error / warnings / loading ------------------------------------------
  const loadingEl = h('div', { class: 'qw-inspect-loading', hidden: true }, h('span', { class: 'qw-spinner' }), h('span', { text: 'Reading file…' }));
  const errorEl = h('div', { class: 'qw-inspect-errors', hidden: true });
  const warningEl = h('div', { class: 'qw-inspect-errors', hidden: true });

  // -- Empty state ----------------------------------------------------------
  const emptyHero = h('div', { class: 'qw-empty-hero' },
    h('div', { class: 'qw-empty-icon', attrs: { 'aria-hidden': 'true' }, html: '<svg width="44" height="44" viewBox="0 0 44 44" fill="none"><rect x="7" y="5" width="30" height="34" rx="4" stroke="currentColor" stroke-width="1.8"/><path d="M14 14h16M14 20h16M14 26h10M14 32h7" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" opacity="0.65"/><path d="M28 5v7h9" stroke="currentColor" stroke-width="1.8" stroke-linejoin="round"/></svg>' }),
    h('h2', { text: 'Inspect a qbin v2 artifact' }),
    h('p', { text: 'Open a compiled .qbin to browse section directory checksums, hex payloads, tensor descriptors and statistics, graph topology, and the string pool. Or load the synthetic demo to explore the inspector.' }),
    h('div', { class: 'qw-inspect-actions' },
      h('button', { class: 'qw-btn qw-btn-primary', text: 'Open .qbin file', attrs: { type: 'button' }, on: { click: () => fileInput.click() } }),
      h('button', { class: 'qw-btn qw-btn-secondary', text: 'Load demo qbin', attrs: { type: 'button' }, on: { click: () => loadDemo() } }),
    ),
  );

  // -- Overview -------------------------------------------------------------
  const overviewEl = h('div', { class: 'qw-inspect-overview', hidden: true });
  const overviewGrid = h('div', { class: 'qw-overview-grid', attrs: { 'aria-label': 'File overview' } });
  const overviewPanels = h('div', { class: 'qw-overview-two-col' });
  overviewEl.append(overviewGrid, overviewPanels);

  // -- Tabs -----------------------------------------------------------------
  const tabsBar = h('div', { class: 'qw-inspect-tabs', attrs: { role: 'tablist', 'aria-label': 'Inspector sections' } });
  const tabDefs: Array<{ id: TabId; label: string }> = [
    { id: 'sections', label: 'Sections' },
    { id: 'tensors', label: 'Tensors' },
    { id: 'graph', label: 'Graph' },
    { id: 'strings', label: 'Strings' },
  ];
  const tabButtons = new Map<TabId, HTMLButtonElement>();
  const panels = new Map<TabId, HTMLElement>();
  for (const def of tabDefs) {
    const btn = tabButton(def.id, def.label);
    tabButtons.set(def.id, btn);
    tabsBar.append(btn);
    const panel = h('div', {
      class: 'qw-inspect-panel',
      attrs: { role: 'tabpanel', id: `qw-inspect-panel-${def.id}`, 'aria-labelledby': `qw-inspect-tab-${def.id}`, tabindex: '0' },
    });
    panel.hidden = true;
    panels.set(def.id, panel);
  }

  const sectionViewer = createSectionViewer();
  const tensorInspector = createTensorInspector();
  const graphInspector = createGraphInspector();

  const sectionsPanel = panels.get('sections')!;
  sectionsPanel.append(
    h('p', { class: 'qw-section-note', text: 'Sections are validated against the directory: alignment, bounds, overlap, payload_version, CRC32C and CRC32. Select a row to preview its payload bytes.' }),
    sectionViewer.element,
  );
  panels.get('tensors')!.append(tensorInspector.element);
  panels.get('graph')!.append(graphInspector.element);

  // Strings + metadata panel (built fresh on each render to reflect search).
  const stringsPanel = panels.get('strings')!;
  const stringsSearch = h('input', {
    class: 'qw-input',
    attrs: { type: 'search', placeholder: 'Filter strings…', 'aria-label': 'Filter strings', spellcheck: 'false' },
  });
  const stringsCount = h('span', { class: 'qw-badge qw-badge-neutral', text: '0' });
  const stringsTableWrap = h('div', { class: 'qw-table-scroll qw-string-table-wrap' });
  const stringsCard = h('section', { class: 'qw-card' },
    h('div', { class: 'qw-card-head' },
      h('div', { class: 'qw-card-headline' }, h('h3', { class: 'qw-card-title', text: 'String pool' }), stringsCount),
      h('div', { class: 'qw-strings-tools' }, stringsSearch),
    ),
    stringsTableWrap,
  );
  const metaCard = h('section', { class: 'qw-card', attrs: { 'aria-label': 'Metadata records' } });
  const stringsLayout = h('div', { class: 'qw-strings-layout' }, stringsCard, metaCard);
  stringsPanel.append(stringsLayout);

  let stringsQuery = '';
  const renderStrings = (): void => {
    const bank = currentBank;
    if (!bank) {
      stringsCount.textContent = '0';
      stringsTableWrap.innerHTML = '<div class="qw-empty qw-empty-sm">No strings.</div>';
      metaCard.innerHTML = '';
      return;
    }
    const filtered = bank.strings.filter((s) => stringMatches(s, stringsQuery));
    stringsCount.textContent = `${filtered.length} / ${bank.strings.length}`;
    if (bank.strings.length === 0) {
      stringsTableWrap.innerHTML = '<div class="qw-empty qw-empty-sm"><p>No string pool entries could be decoded.</p><p class="qw-muted">The Strings section may be absent or use an unrecognized table header.</p></div>';
    } else if (filtered.length === 0) {
      stringsTableWrap.innerHTML = '<div class="qw-empty qw-empty-sm">No strings match the filter.</div>';
    } else {
      const rows = filtered
        .map((s) => {
          const shown = s.text.length > 300 ? `${s.text.slice(0, 300)}…` : s.text;
          const hashBadge = s.hashOk === null ? '<span class="qw-muted">—</span>' : s.hashOk ? '<span class="qw-crc-badge is-ok">hash ok</span>' : '<span class="qw-crc-badge is-mismatch">hash mismatch</span>';
          return `<tr>
            <td class="qw-mono">${s.index}</td>
            <td class="qw-mono">0x${s.offset.toString(16)}</td>
            <td class="qw-mono">${fmtInt(s.length)}</td>
            <td><span class="qw-string-text">${escapeHtml(shown)}</span></td>
            <td>${hashBadge}</td>
          </tr>`;
        })
        .join('');
      stringsTableWrap.innerHTML = `
        <table class="qw-data-table qw-string-table">
          <thead><tr><th>#</th><th>Data offset</th><th>Length</th><th>Value</th><th>Hash32</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>`;
    }
    // Metadata panel.
    if (bank.metadata.length === 0) {
      metaCard.innerHTML = `
        <div class="qw-card-head"><div class="qw-card-headline"><h3 class="qw-card-title">Metadata</h3><span class="qw-badge qw-badge-neutral">0</span></div></div>
        <div class="qw-empty qw-empty-sm"><p>No metadata records decoded.</p><p class="qw-muted">Meta section absent or unrecognized layout.</p></div>`;
    } else {
      metaCard.innerHTML = `
        <div class="qw-card-head"><div class="qw-card-headline"><h3 class="qw-card-title">Metadata</h3><span class="qw-badge qw-badge-neutral">${bank.metadata.length}</span></div></div>
        <div class="qw-table-scroll">
          <table class="qw-data-table qw-meta-table">
            <thead><tr><th>Key</th><th>Value</th></tr></thead>
            <tbody>${bank.metadata
              .map((m) => `<tr><td>${escapeHtml(m.key)}</td><td>${escapeHtml(m.value)}</td></tr>`)
              .join('')}</tbody>
          </table>
        </div>`;
    }
  };
  stringsSearch.addEventListener('input', () => {
    stringsQuery = stringsSearch.value;
    renderStrings();
  });

  const tabHost = h('div', { class: 'qw-inspect-tab-host' });
  for (const def of tabDefs) tabHost.append(panels.get(def.id)!);

  shell.append(header, dropZone, loadingEl, errorEl, warningEl, overviewEl, emptyHero, tabsBar, tabHost);

  let currentBank: QbinBankInfo | null = null;
  let activeTab: TabId = 'sections';
  let loadToken = 0;

  const activateTab = (id: TabId, focus = false): void => {
    activeTab = id;
    for (const def of tabDefs) {
      const btn = tabButtons.get(def.id)!;
      const panel = panels.get(def.id)!;
      const isActive = def.id === id;
      btn.classList.toggle('is-active', isActive);
      btn.setAttribute('aria-selected', isActive ? 'true' : 'false');
      btn.setAttribute('tabindex', isActive ? '0' : '-1');
      panel.hidden = !isActive;
    }
    if (focus) tabButtons.get(id)?.focus();
  };

  for (const def of tabDefs) {
    const btn = tabButtons.get(def.id)!;
    btn.addEventListener('click', () => activateTab(def.id));
    btn.addEventListener('keydown', (ev) => {
      const idx = tabDefs.findIndex((t) => t.id === def.id);
      let next = idx;
      if (ev.key === 'ArrowRight') next = (idx + 1) % tabDefs.length;
      else if (ev.key === 'ArrowLeft') next = (idx - 1 + tabDefs.length) % tabDefs.length;
      else if (ev.key === 'Home') next = 0;
      else if (ev.key === 'End') next = tabDefs.length - 1;
      else return;
      ev.preventDefault();
      activateTab(tabDefs[next].id, true);
    });
  }

  const setTabCounts = (bank: QbinBankInfo | null): void => {
    const counts: Record<TabId, number> = {
      sections: bank?.sections.length ?? 0,
      tensors: bank?.tensors.length ?? 0,
      graph: bank?.graph.nodes.length ?? 0,
      strings: bank?.strings.length ?? 0,
    };
    for (const def of tabDefs) {
      const countEl = tabButtons.get(def.id)?.querySelector('.qw-inspect-tab-count');
      if (countEl) countEl.textContent = String(counts[def.id]);
    }
  };

  const overviewCard = (label: string, value: string, sub: string, tone?: 'good' | 'bad' | 'warn'): HTMLElement =>
    h('div', { class: `qw-overview-card${tone ? ` is-${tone}` : ''}` },
      h('span', { class: 'qw-overview-label', text: label }),
      h('span', { class: 'qw-overview-value', text: value }),
      h('span', { class: 'qw-overview-sub', text: sub }),
    );

  const renderOverview = (bank: QbinBankInfo): void => {
    overviewGrid.replaceChildren();
    overviewPanels.replaceChildren();
    const header = bank.header;
    const footer = bank.footer;
    const validTone: 'good' | 'bad' = bank.valid ? 'good' : 'bad';
    const validLabel = bank.valid ? 'VALID' : 'INVALID';
    const validSub = bank.valid ? 'all checks passed' : `${bank.errors.length} error${bank.errors.length === 1 ? '' : 's'}`;
    overviewGrid.append(
      overviewCard('File', bank.fileName, `${fmtBytes(bank.byteLength)} · ${fmtInt(bank.byteLength)} bytes`),
      overviewCard('Validity', validLabel, validSub, validTone),
      overviewCard('Format', header ? `v${header.versionMajor}.${header.versionMinor}` : '—', header ? `header ${header.headerSize} B · flags 0x${header.flags.toString(16)}` : 'no header'),
      overviewCard('Sections', fmtInt(bank.sections.length), `${fmtBytes(bank.payloadBytes)} payload · align ≤ ${bank.maxAlignment}`),
      overviewCard('Tensors', fmtInt(bank.tensors.length), bank.tensorDataRange ? `${fmtBytes(bank.tensorDataRange.size)} TensorData` : 'no TensorData section'),
      overviewCard('Graph', `${fmtInt(bank.graph.nodes.length)} / ${fmtInt(bank.graph.edges.length)}`, `${fmtInt(bank.graph.attrs.length)} attrs · ${bank.graph.topoValid ? 'DAG' : 'cycle'}`),
      overviewCard('Strings', fmtInt(bank.strings.length), `${fmtInt(bank.metadata.length)} metadata records`),
      overviewCard('Checksums', `${bank.crcSummary.ok} ok${bank.crcSummary.mismatch ? ` · ${bank.crcSummary.mismatch} bad` : ''}`, `${bank.crcSummary.deferred} deferred · ${bank.crcSummary.unchecked} unchecked`, bank.crcSummary.mismatch ? 'bad' : bank.crcSummary.deferred || bank.crcSummary.unchecked ? 'warn' : 'good'),
    );

    // Header panel
    if (header) {
      const hItems: Array<[string, string]> = [
        ['magic', `${header.magicOk ? '✓' : '✗'} "${header.magic}"`],
        ['version', `${header.versionMajor}.${header.versionMinor}`],
        ['section_count', fmtInt(header.sectionCount)],
        ['flags', `0x${header.flags.toString(16).padStart(8, '0')}`],
        ['feature_bits', `0x${header.featureBits.toString(16)}`],
        ['header_crc32c', `${header.headerCrcOk === true ? '✓' : header.headerCrcOk === false ? '✗' : '—'} stored ${crcShort(header.headerCrc32c)}${header.computedHeaderCrc32c !== null ? ` / computed ${crcShort(header.computedHeaderCrc32c)}` : ''}`],
        ['directory', `@${header.directoryOffset} · ${fmtInt(header.directorySize)} B`],
        ['directory_crc32c', `${header.directoryCrcOk === true ? '✓' : header.directoryCrcOk === false ? '✗' : '—'} stored ${crcShort(header.directoryCrc32c)}${header.computedDirectoryCrc32c !== null ? ` / computed ${crcShort(header.computedDirectoryCrc32c)}` : ''}`],
        ['file_size', `${fmtInt(header.fileSize)} B`],
        ['footer_offset', `0x${header.footerOffset.toString(16)}`],
        ['first_section_offset', `0x${header.firstSectionOffset.toString(16)}`],
        ['created_unix', `${header.createdUnix} · ${fmtClock(header.createdUnix * 1000)}`],
      ];
      overviewPanels.append(
        h('div', { class: 'qw-card qw-overview-panel' },
          h('h3', { class: 'qw-card-title', text: 'Header' }),
          h('dl', { class: 'qw-kv-list' }, ...hItems.map(([k, v]) => h('div', { class: 'qw-kv' }, h('dt', { text: k }), h('dd', { text: v })))),
        ),
      );
    }
    // Footer panel
    if (footer) {
      const fItems: Array<[string, string]> = [
        ['magic', `${footer.magicOk ? '✓' : '✗'} "${footer.magic}"`],
        ['end_magic', `${footer.endMagicOk ? '✓' : '✗'} "${footer.endMagic}"`],
        ['footer_size', `${footer.footerSize} B`],
        ['footer_crc32c', `${footer.footerCrcOk ? '✓' : '✗'} stored ${crcShort(footer.footerCrc32c)}`],
        ['file_crc32c', footer.fileCrcOk === null ? 'deferred (large file)' : `${footer.fileCrcOk ? '✓' : '✗'} stored ${crcShort(footer.fileCrc32c)}${footer.computedFileCrc32c !== null ? ` / computed ${crcShort(footer.computedFileCrc32c)}` : ''}`],
        ['directory', `@${footer.directoryOffset} · ${fmtInt(footer.directorySize)} B`],
        ['file_size', `${fmtInt(footer.fileSize)} B`],
        ['footer_errors', footer.errors.length ? `${footer.errors.length} issue(s)` : 'none'],
      ];
      overviewPanels.append(
        h('div', { class: 'qw-card qw-overview-panel' },
          h('h3', { class: 'qw-card-title', text: 'Footer' }),
          h('dl', { class: 'qw-kv-list' }, ...fItems.map(([k, v]) => h('div', { class: 'qw-kv' }, h('dt', { text: k }), h('dd', { text: v })))),
        ),
      );
    }
    // Metadata summary panel
    if (bank.metadata.length) {
      overviewPanels.append(
        h('div', { class: 'qw-card qw-overview-panel' },
          h('h3', { class: 'qw-card-title', text: 'Metadata' }),
          h('dl', { class: 'qw-kv-list' },
            ...bank.metadata.slice(0, 8).map((m) => h('div', { class: 'qw-kv' }, h('dt', { text: m.key }), h('dd', { text: m.value }))),
          ),
        ),
      );
    }
  };

  function crcShort(value: number): string {
    return `0x${(value >>> 0).toString(16).padStart(8, '0')}`;
  }

  const renderErrors = (bank: QbinBankInfo): void => {
    if (bank.errors.length) {
      errorEl.hidden = false;
      errorEl.innerHTML = `<div class="qw-alert qw-alert-danger" role="alert">
        <div class="qw-error-title">Validation failed — ${bank.errors.length} error${bank.errors.length === 1 ? '' : 's'}</div>
        <ul class="qw-error-list">${bank.errors.slice(0, 60).map((e) => `<li>${escapeHtml(e)}</li>`).join('')}</ul>
        ${bank.errors.length > 60 ? `<div class="qw-muted">… and ${bank.errors.length - 60} more</div>` : ''}
      </div>`;
    } else {
      errorEl.hidden = true;
      errorEl.replaceChildren();
    }
    if (bank.warnings.length) {
      warningEl.hidden = false;
      warningEl.innerHTML = `<div class="qw-alert qw-alert-warning">
        <div class="qw-error-title">Warnings — ${bank.warnings.length}</div>
        <ul class="qw-error-list">${bank.warnings.slice(0, 40).map((e) => `<li>${escapeHtml(e)}</li>`).join('')}</ul>
        ${bank.warnings.length > 40 ? `<div class="qw-muted">… and ${bank.warnings.length - 40} more</div>` : ''}
      </div>`;
    } else {
      warningEl.hidden = true;
      warningEl.replaceChildren();
    }
  };

  const showBank = (bank: QbinBankInfo): void => {
    currentBank = bank;
    const statusEl = fileline.querySelector('[data-role="status"]') as HTMLElement;
    const fileEl = fileline.querySelector('[data-role="filename"]') as HTMLElement;
    fileEl.textContent = `${bank.fileName} · ${fmtBytes(bank.byteLength)}`;
    statusEl.hidden = false;
    statusEl.className = `qw-badge ${bank.valid ? 'qw-crc-badge is-ok' : 'qw-crc-badge is-mismatch'}`;
    statusEl.textContent = bank.valid ? 'VALID' : 'INVALID';

    emptyHero.hidden = true;
    tabsBar.hidden = false;
    tabHost.hidden = false;
    overviewEl.hidden = false;
    dropZone.classList.add('is-compact');
    dropText.querySelector('.qw-inspect-drop-title')!.textContent = 'Drop another .qbin to replace';
    dropText.querySelector('.qw-inspect-drop-hint')!.textContent = 'All parsing stays local in this tab.';

    renderErrors(bank);
    renderOverview(bank);
    setTabCounts(bank);
    sectionViewer.setBank(bank);
    tensorInspector.setBank(bank);
    graphInspector.setBank(bank);
    stringsQuery = '';
    stringsSearch.value = '';
    renderStrings();
    activateTab(activeTab);
  };

  const showEmpty = (): void => {
    currentBank = null;
    const statusEl = fileline.querySelector('[data-role="status"]') as HTMLElement;
    const fileEl = fileline.querySelector('[data-role="filename"]') as HTMLElement;
    statusEl.hidden = true;
    fileEl.textContent = 'No file loaded';
    emptyHero.hidden = false;
    tabsBar.hidden = true;
    tabHost.hidden = true;
    overviewEl.hidden = true;
    errorEl.hidden = true;
    warningEl.hidden = true;
    loadingEl.hidden = true;
    dropZone.classList.remove('is-compact');
    dropText.querySelector('.qw-inspect-drop-title')!.textContent = 'Drop a .qbin file here';
    dropText.querySelector('.qw-inspect-drop-hint')!.textContent = 'Parsed entirely in your browser with bounds-checked DataView reads and CRC32C verification. Nothing is uploaded.';
    sectionViewer.setBank(null);
    tensorInspector.setBank(null);
    graphInspector.setBank(null);
    setTabCounts(null);
  };

  const handleFile = async (file: File): Promise<void> => {
    const token = ++loadToken;
    loadingEl.hidden = false;
    emptyHero.hidden = true;
    try {
      if (!file.name.toLowerCase().endsWith('.qbin') && file.size < 8) {
        // Still attempt parsing; the magic check produces a precise error.
      }
      const bank = await parseQbinFile(file);
      if (token !== loadToken) return;
      loadingEl.hidden = true;
      showBank(bank);
    } catch (err) {
      if (token !== loadToken) return;
      loadingEl.hidden = true;
      const message = err instanceof Error ? err.message : String(err);
      errorEl.hidden = false;
      errorEl.innerHTML = `<div class="qw-alert qw-alert-danger" role="alert"><div class="qw-error-title">Could not open file</div>${escapeHtml(message)}</div>`;
    }
  };

  function loadDemo(): void {
    const token = ++loadToken;
    try {
      const bytes = makeDemoQbin();
      const bank = parseQbin(bytes, 'qwan-demo.qbin');
      if (token !== loadToken) return;
      loadingEl.hidden = true;
      showBank(bank);
    } catch (err) {
      const message = err instanceof Error ? err.message : String(err);
      errorEl.hidden = false;
      errorEl.innerHTML = `<div class="qw-alert qw-alert-danger" role="alert"><div class="qw-error-title">Demo generation failed</div>${escapeHtml(message)}</div>`;
    }
  }

  openBtn.addEventListener('click', () => fileInput.click());
  dropBtn.addEventListener('click', () => fileInput.click());
  demoBtn.addEventListener('click', () => loadDemo());
  fileInput.addEventListener('change', () => {
    const file = fileInput.files && fileInput.files[0];
    if (file) void handleFile(file);
    fileInput.value = '';
  });

  // Drag/drop wiring on shell + window-level prevention.
  let dragDepth = 0;
  const onDragEnter = (ev: DragEvent): void => {
    ev.preventDefault();
    dragDepth += 1;
    dropZone.classList.add('is-dragover');
  };
  const onDragOver = (ev: DragEvent): void => {
    ev.preventDefault();
    if (ev.dataTransfer) ev.dataTransfer.dropEffect = 'copy';
  };
  const onDragLeave = (ev: DragEvent): void => {
    ev.preventDefault();
    dragDepth = Math.max(0, dragDepth - 1);
    if (dragDepth === 0) dropZone.classList.remove('is-dragover');
  };
  const onDrop = (ev: DragEvent): void => {
    ev.preventDefault();
    dragDepth = 0;
    dropZone.classList.remove('is-dragover');
    const file = ev.dataTransfer?.files?.[0];
    if (file) {
      void handleFile(file);
    } else {
      errorEl.hidden = false;
      errorEl.innerHTML = '<div class="qw-alert qw-alert-warning" role="status">Dropped item was not a file.</div>';
    }
  };
  shell.addEventListener('dragenter', onDragEnter);
  shell.addEventListener('dragover', onDragOver);
  shell.addEventListener('dragleave', onDragLeave);
  shell.addEventListener('drop', onDrop);

  // Optional shell integration: announce open/valid events when the context exposes a bus.
  const notifyShell = (event: string, detail: Record<string, unknown>): void => {
    if (!ctx || typeof ctx !== 'object') return;
    try {
      const c = ctx as Record<string, unknown>;
      const candidates: Array<{ target: unknown; fn: unknown }> = [
        { target: ctx, fn: c.emit },
        { target: c.events, fn: (c.events as Record<string, unknown> | undefined)?.emit },
        { target: c.bus, fn: (c.bus as Record<string, unknown> | undefined)?.emit },
      ];
      for (const { target, fn } of candidates) {
        if (typeof fn === 'function') {
          (fn as (name: string, payload?: unknown) => void).call(target, event, detail);
          return;
        }
      }
    } catch {
      // Shell context is optional; ignore incompatible shapes.
    }
  };

  // Restore active tab and initial empty state.
  activateTab('sections');
  showEmpty();
  notifyShell('view:mounted', { view: 'inspect' });

  let destroyed = false;
  return {
    element: shell,
    refresh(): void {
      if (!destroyed && currentBank) {
        renderOverview(currentBank);
      }
    },
    unmount(): void {
      if (destroyed) return;
      destroyed = true;
      shell.removeEventListener('dragenter', onDragEnter);
      shell.removeEventListener('dragover', onDragOver);
      shell.removeEventListener('dragleave', onDragLeave);
      shell.removeEventListener('drop', onDrop);
      sectionViewer.destroy();
      tensorInspector.destroy();
      graphInspector.destroy();
      shell.remove();
      notifyShell('view:unmounted', { view: 'inspect' });
    },
  };
}

export default { mount };

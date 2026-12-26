/**
 * QWAN Studio — Training dashboard view.
 *
 * Layout:
 *   header (title + demo/bridge status)
 *   notice strip
 *   grid: [run list sidebar] [run controls / KPI + charts / checkpoint browser]
 *
 * View contract: mount(root, ctx) -> ViewHandle. The shell context is treated
 * structurally (optional emit/toast hooks) so the view compiles standalone.
 * When no A19 bridge is connected the store serves deterministic demo traces;
 * every demo surface is explicitly labelled "DEMO DATA".
 */

import { createCheckpointBrowser } from './components/checkpoint_browser';
import { createMetricPanels } from './components/metric_panels';
import { createRunControls } from './components/run_controls';
import { createRunList } from './components/run_list';
import { RunStore } from './store/run_store';
import { h } from './util';

export interface ViewHandle {
  element?: HTMLElement;
  unmount(): void;
  refresh?(): void;
}

const STYLE_ID = 'qw-a18-train-styles';

const TRAIN_CSS = `
.qw-train-shell, .qw-train-shell * { box-sizing: border-box; }
.qw-train-shell [hidden] { display: none !important; }
.qw-train-shell {
  --qt-bg: var(--qw-bg-canvas, #080c12);
  --qt-surface: var(--qw-bg-surface, #0f1620);
  --qt-raised: var(--qw-bg-surface-raised, #131c28);
  --qt-inset: var(--qw-bg-inset, #0a1018);
  --qt-border: var(--qw-border, rgba(148,180,214,0.16));
  --qt-border-strong: var(--qw-border-strong, rgba(148,180,214,0.28));
  --qt-text: var(--qw-text, #e8eef6);
  --qt-muted: var(--qw-text-muted, #9aa9bd);
  --qt-subtle: var(--qw-text-subtle, #6f7f94);
  --qt-accent: var(--qw-accent, #57e3c2);
  --qt-accent-soft: var(--qw-accent-soft, rgba(87,227,194,0.12));
  --qt-info: var(--qw-info, #62b6ff);
  --qt-success: var(--qw-success, #47df9a);
  --qt-warning: var(--qw-warning, #f6be5c);
  --qt-danger: var(--qw-danger, #ff6f7f);
  --qt-mono: var(--qw-font-mono, ui-monospace, SFMono-Regular, Menlo, Consolas, monospace);
  color: var(--qt-text);
  font-family: var(--qw-font-sans, system-ui, -apple-system, 'Segoe UI', sans-serif);
  font-size: 13px;
  line-height: 1.45;
  padding: 18px 20px 28px;
  max-width: 1640px;
  margin: 0 auto;
  overflow-y: auto;
  height: 100%;
}
.qw-train-shell h1, .qw-train-shell h2, .qw-train-shell h3, .qw-train-shell h4 { color: var(--qt-text); margin: 0; font-weight: 600; letter-spacing: -0.01em; }
.qw-train-shell p { margin: 0; }
.qw-train-shell .qw-muted { color: var(--qt-muted); }
.qw-train-shell .qw-mono { font-family: var(--qt-mono); font-size: 12px; }
.qw-train-shell .qw-sr-only { position: absolute; width: 1px; height: 1px; padding: 0; margin: -1px; overflow: hidden; clip: rect(0,0,0,0); white-space: nowrap; border: 0; }
.qw-train-shell .qw-card { background: var(--qt-surface); border: 1px solid var(--qt-border); border-radius: 10px; overflow: hidden; }
.qw-train-shell .qw-card-head { display: flex; align-items: center; justify-content: space-between; gap: 12px; padding: 12px 14px; border-bottom: 1px solid var(--qt-border); flex-wrap: wrap; }
.qw-train-shell .qw-card-headline { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; min-width: 0; }
.qw-train-shell .qw-card-title { font-size: 13.5px; font-weight: 600; }
.qw-train-shell .qw-card-subtitle { color: var(--qt-muted); font-size: 11.5px; }
.qw-train-shell .qw-card-actions { display: flex; gap: 6px; align-items: center; }
.qw-train-shell .qw-btn { display: inline-flex; align-items: center; justify-content: center; gap: 6px; height: 32px; padding: 0 12px; border-radius: 7px; border: 1px solid transparent; font: inherit; font-size: 12px; font-weight: 500; cursor: pointer; background: transparent; color: var(--qt-text); transition: background .12s, border-color .12s, color .12s, opacity .12s; white-space: nowrap; }
.qw-train-shell .qw-btn:focus-visible { outline: 2px solid var(--qt-accent); outline-offset: 1px; }
.qw-train-shell .qw-btn:disabled { opacity: .42; cursor: not-allowed; }
.qw-train-shell .qw-btn-primary { background: var(--qt-accent); color: var(--qw-text-on-accent, #05201a); }
.qw-train-shell .qw-btn-primary:hover:not(:disabled) { background: var(--qw-accent-hover, #72eed1); }
.qw-train-shell .qw-btn-secondary { background: var(--qt-raised); border-color: var(--qt-border); }
.qw-train-shell .qw-btn-secondary:hover:not(:disabled) { border-color: var(--qt-border-strong); background: var(--qw-bg-hover, rgba(148,180,214,.08)); }
.qw-train-shell .qw-btn-danger { background: rgba(255,111,127,.1); border-color: rgba(255,111,127,.32); color: var(--qt-danger); }
.qw-train-shell .qw-btn-danger:hover:not(:disabled) { background: rgba(255,111,127,.18); }
.qw-train-shell .qw-btn-ghost { color: var(--qt-muted); }
.qw-train-shell .qw-btn-ghost:hover:not(:disabled) { color: var(--qt-text); background: var(--qw-bg-hover, rgba(148,180,214,.08)); }
.qw-train-shell .qw-btn-sm { height: 26px; padding: 0 9px; font-size: 11.5px; }
.qw-train-shell .qw-btn-xs { height: 23px; padding: 0 7px; font-size: 11px; }
.qw-train-shell .qw-input, .qw-train-shell .qw-select { background: var(--qt-inset); border: 1px solid var(--qt-border); color: var(--qt-text); border-radius: 7px; height: 30px; padding: 0 9px; font: inherit; font-size: 12px; min-width: 0; }
.qw-train-shell .qw-select { padding-right: 22px; cursor: pointer; }
.qw-train-shell .qw-select-sm { height: 26px; font-size: 11.5px; }
.qw-train-shell .qw-input:focus, .qw-train-shell .qw-select:focus { outline: none; border-color: var(--qt-accent); box-shadow: 0 0 0 2px var(--qt-accent-soft); }
.qw-train-shell .qw-inline-field { display: inline-flex; align-items: center; gap: 5px; color: var(--qt-muted); font-size: 11px; }
.qw-train-shell .qw-badge, .qw-train-shell .qw-status-badge, .qw-train-shell .qw-kind-badge {
  display: inline-flex; align-items: center; gap: 5px; padding: 1px 7px; border-radius: 999px; font-size: 10.5px; font-weight: 600; letter-spacing: .02em; white-space: nowrap; border: 1px solid var(--qt-border); background: var(--qt-raised); color: var(--qt-muted);
}
.qw-train-shell .qw-badge-demo { color: var(--qt-warning); border-color: rgba(246,190,92,.4); background: rgba(246,190,92,.12); }
.qw-train-shell .qw-badge-live { color: var(--qt-success); border-color: rgba(71,223,154,.4); background: rgba(71,223,154,.12); }
.qw-train-shell .qw-badge-neutral { color: var(--qt-muted); }
.qw-train-shell .qw-status-dot { width: 6px; height: 6px; border-radius: 50%; background: var(--qt-muted); display: inline-block; }
.qw-train-shell .qw-status-badge.is-running { color: var(--qt-accent); border-color: rgba(87,227,194,.4); background: rgba(87,227,194,.1); }
.qw-train-shell .qw-status-badge.is-running .qw-status-dot { background: var(--qt-accent); box-shadow: 0 0 0 3px rgba(87,227,194,.16); animation: qw-pulse 1.6s ease-in-out infinite; }
.qw-train-shell .qw-status-badge.is-completed { color: var(--qt-success); border-color: rgba(71,223,154,.4); background: rgba(71,223,154,.1); }
.qw-train-shell .qw-status-badge.is-completed .qw-status-dot { background: var(--qt-success); }
.qw-train-shell .qw-status-badge.is-paused { color: var(--qt-warning); border-color: rgba(246,190,92,.4); background: rgba(246,190,92,.1); }
.qw-train-shell .qw-status-badge.is-paused .qw-status-dot { background: var(--qt-warning); }
.qw-train-shell .qw-status-badge.is-failed { color: var(--qt-danger); border-color: rgba(255,111,127,.42); background: rgba(255,111,127,.1); }
.qw-train-shell .qw-status-badge.is-failed .qw-status-dot { background: var(--qt-danger); }
.qw-train-shell .qw-status-badge.is-queued { color: var(--qt-info); border-color: rgba(98,182,255,.4); background: rgba(98,182,255,.1); }
.qw-train-shell .qw-status-badge.is-queued .qw-status-dot { background: var(--qt-info); }
.qw-train-shell .qw-status-badge.is-stopped { color: var(--qt-muted); }
@keyframes qw-pulse { 0%, 100% { opacity: 1; } 50% { opacity: .45; } }
@media (prefers-reduced-motion: reduce) { .qw-train-shell .qw-status-badge.is-running .qw-status-dot { animation: none; } }
.qw-train-shell .qw-alert { padding: 9px 12px; border-radius: 8px; font-size: 12px; border: 1px solid var(--qt-border); line-height: 1.45; }
.qw-train-shell .qw-alert-danger { background: rgba(255,111,127,.1); border-color: rgba(255,111,127,.36); color: #ffd7dc; }
.qw-train-shell .qw-alert-info { background: rgba(98,182,255,.08); border-color: rgba(98,182,255,.3); color: #d3e9ff; }
.qw-train-shell .qw-empty { display: flex; flex-direction: column; align-items: center; justify-content: center; gap: 6px; padding: 30px 18px; text-align: center; color: var(--qt-muted); }
.qw-train-shell .qw-empty-sm { padding: 16px 10px; font-size: 12px; }
.qw-train-shell .qw-empty h3 { font-size: 14px; color: var(--qt-text); }
.qw-train-shell .qw-empty-icon { color: var(--qt-accent); opacity: .75; margin-bottom: 2px; }

/* Header / notice / layout */
.qw-train-header { display: flex; align-items: flex-start; justify-content: space-between; gap: 14px; flex-wrap: wrap; margin-bottom: 12px; }
.qw-train-title-block { display: flex; flex-direction: column; gap: 3px; min-width: 0; }
.qw-train-eyebrow { font-size: 10.5px; letter-spacing: .12em; text-transform: uppercase; color: var(--qt-accent); font-weight: 600; }
.qw-train-title-block h1 { font-size: 21px; }
.qw-train-subtitle { color: var(--qt-muted); font-size: 12px; }
.qw-train-header-badges { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; padding-top: 4px; }
.qw-train-notice { display: flex; align-items: center; gap: 8px; flex-wrap: wrap; padding: 8px 12px; border-radius: 8px; border: 1px solid var(--qt-border); background: var(--qt-surface); color: var(--qt-muted); font-size: 12px; margin-bottom: 14px; }
.qw-train-notice .qw-notice-dot { width: 7px; height: 7px; border-radius: 50%; background: var(--qt-warning); flex: none; }
.qw-train-notice.is-live .qw-notice-dot { background: var(--qt-success); }
.qw-train-notice strong { color: var(--qt-text); font-weight: 600; }
.qw-train-grid { display: grid; grid-template-columns: minmax(250px, 300px) minmax(0, 1fr); gap: 14px; align-items: start; }
.qw-train-sidebar { position: sticky; top: 0; display: flex; flex-direction: column; gap: 12px; min-width: 0; }
.qw-train-main { display: flex; flex-direction: column; gap: 14px; min-width: 0; }
.qw-train-footer { margin-top: 14px; display: flex; justify-content: space-between; gap: 10px; flex-wrap: wrap; color: var(--qt-subtle); font-size: 11px; }

/* Run list */
.qw-run-list { display: flex; flex-direction: column; }
.qw-run-count { font-family: var(--qt-mono); font-size: 10.5px; color: var(--qt-muted); }
.qw-run-filters { display: flex; gap: 6px; padding: 10px 12px; border-bottom: 1px solid var(--qt-border); }
.qw-run-search { flex: 1 1 auto; min-width: 0; height: 28px; font-size: 11.5px; }
.qw-run-status-filter { height: 28px; font-size: 11.5px; max-width: 112px; }
.qw-run-items { display: flex; flex-direction: column; gap: 3px; padding: 8px; max-height: min(640px, calc(100vh - 280px)); overflow-y: auto; }
.qw-run-group-label { font-size: 9.5px; letter-spacing: .1em; text-transform: uppercase; color: var(--qt-subtle); font-weight: 600; padding: 6px 5px 2px; }
.qw-run-item { display: flex; flex-direction: column; gap: 6px; width: 100%; text-align: left; background: transparent; border: 1px solid transparent; border-radius: 8px; padding: 8px 9px; color: var(--qt-text); font: inherit; cursor: pointer; transition: background .12s, border-color .12s; }
.qw-run-item:hover { background: var(--qw-bg-hover, rgba(148,180,214,.07)); }
.qw-run-item:focus-visible { outline: 2px solid var(--qt-accent); outline-offset: -1px; }
.qw-run-item.is-selected { background: var(--qt-accent-soft); border-color: var(--qw-accent-border, rgba(87,227,194,.32)); }
.qw-run-item.is-failed:not(.is-selected) { border-color: rgba(255,111,127,.18); }
.qw-run-item-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 6px; }
.qw-run-name { font-weight: 600; font-size: 12px; line-height: 1.3; word-break: break-word; }
.qw-run-item .qw-status-badge { padding: 0 5px; font-size: 9.5px; flex: none; }
.qw-run-item-meta { display: flex; justify-content: space-between; gap: 8px; flex-wrap: wrap; font-size: 10.5px; color: var(--qt-muted); font-family: var(--qt-mono); }
.qw-progress { height: 4px; background: var(--qt-inset); border-radius: 999px; overflow: hidden; border: 1px solid var(--qt-border); }
.qw-progress-fill { display: block; height: 100%; border-radius: 999px; background: var(--qt-accent); transition: width .3s ease; }
.qw-progress-fill.is-completed { background: var(--qt-success); }
.qw-progress-fill.is-failed { background: var(--qt-danger); }
.qw-progress-fill.is-paused { background: var(--qt-warning); }
.qw-progress-fill.is-queued { background: var(--qt-info); }
.qw-run-item-bottom { display: flex; align-items: center; justify-content: space-between; gap: 8px; }
.qw-run-metrics { display: flex; gap: 9px; flex-wrap: wrap; }
.qw-run-metric { display: flex; flex-direction: column; gap: 0; line-height: 1.2; }
.qw-run-metric-label { font-size: 9px; text-transform: uppercase; letter-spacing: .05em; color: var(--qt-subtle); }
.qw-run-metric-value { font-family: var(--qt-mono); font-size: 10.5px; color: var(--qt-text); }
.qw-run-spark { flex: none; display: inline-flex; align-items: center; }
.qw-sparkline { display: block; }

/* Run controls */
.qw-run-controls { padding: 12px 14px; display: flex; flex-direction: column; gap: 10px; }
.qw-controls-top { display: flex; align-items: flex-start; justify-content: space-between; gap: 12px; flex-wrap: wrap; }
.qw-controls-identity { display: flex; flex-direction: column; gap: 4px; min-width: 0; flex: 1 1 260px; }
.qw-controls-title-row { display: flex; align-items: center; gap: 7px; flex-wrap: wrap; }
.qw-controls-name { font-size: 15px; font-weight: 600; word-break: break-word; }
.qw-controls-desc { color: var(--qt-muted); font-size: 11.5px; }
.qw-controls-progress { font-family: var(--qt-mono); font-size: 11px; color: var(--qt-muted); }
.qw-controls-actions { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.qw-fact-chips { display: flex; flex-wrap: wrap; gap: 6px; }
.qw-fact-chip { display: inline-flex; align-items: baseline; gap: 5px; background: var(--qt-inset); border: 1px solid var(--qt-border); border-radius: 6px; padding: 2px 7px; font-size: 11px; }
.qw-fact-key { color: var(--qt-subtle); text-transform: uppercase; font-size: 9.5px; letter-spacing: .05em; font-weight: 600; }
.qw-fact-val { font-family: var(--qt-mono); font-size: 10.5px; color: var(--qt-text); }

/* KPI + charts */
.qw-metric-panels { display: flex; flex-direction: column; gap: 14px; }
.qw-kpi-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(138px, 1fr)); gap: 10px; }
.qw-kpi-card { background: var(--qt-surface); border: 1px solid var(--qt-border); border-radius: 10px; padding: 9px 11px; display: flex; flex-direction: column; gap: 2px; min-width: 0; }
.qw-kpi-card.is-good { border-color: rgba(71,223,154,.28); }
.qw-kpi-card.is-warn { border-color: rgba(246,190,92,.4); }
.qw-kpi-card.is-bad { border-color: rgba(255,111,127,.45); background: rgba(255,111,127,.05); }
.qw-kpi-label { font-size: 10px; text-transform: uppercase; letter-spacing: .06em; color: var(--qt-subtle); font-weight: 600; white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.qw-kpi-value { font-family: var(--qt-mono); font-size: 16px; font-weight: 600; color: var(--qt-text); line-height: 1.25; word-break: break-word; }
.qw-kpi-card.is-bad .qw-kpi-value { color: var(--qt-danger); }
.qw-kpi-sub { font-family: var(--qt-mono); font-size: 10.5px; color: var(--qt-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.qw-metric-empty { border-style: dashed; }
.qw-chart-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(340px, 1fr)); gap: 14px; }
.qw-chart-card { display: flex; flex-direction: column; min-width: 0; }
.qw-chart-head { align-items: flex-start; }
.qw-chart-toolbar { display: flex; align-items: center; gap: 6px; flex-wrap: wrap; }
.qw-chart-mount { padding: 8px 10px 10px; min-width: 0; }
.qw-chart-diagnostic { margin: 0 10px 10px; padding: 7px 9px; border-radius: 7px; font-size: 11.5px; background: rgba(255,111,127,.1); border: 1px solid rgba(255,111,127,.35); color: #ffd7dc; word-break: break-word; }

/* Line chart */
.qw-linechart { position: relative; width: 100%; min-width: 0; }
.qw-linechart-meta { font-size: 11px; color: var(--qt-muted); }
.qw-linechart-meta:empty { display: none; }
.qw-linechart-legend { display: flex; flex-wrap: wrap; gap: 4px; margin-bottom: 4px; }
.qw-linechart-legend-item { display: inline-flex; align-items: center; gap: 5px; background: transparent; border: 1px solid transparent; border-radius: 999px; padding: 2px 7px 2px 5px; font: inherit; font-size: 10.5px; color: var(--qt-muted); cursor: pointer; }
.qw-linechart-legend-item:hover { background: var(--qw-bg-hover, rgba(148,180,214,.07)); color: var(--qt-text); }
.qw-linechart-legend-item:focus-visible { outline: 2px solid var(--qt-accent); outline-offset: 1px; }
.qw-linechart-legend-item.is-off { opacity: .4; text-decoration: line-through; }
.qw-linechart-swatch { width: 9px; height: 3px; border-radius: 2px; display: inline-block; flex: none; }
.qw-linechart-canvas-wrap { position: relative; width: 100%; }
.qw-linechart-canvas { display: block; width: 100%; touch-action: none; }
.qw-linechart-tooltip { position: absolute; z-index: 5; pointer-events: none; min-width: 120px; max-width: 260px; background: var(--qw-bg-elevated, #182331); border: 1px solid var(--qt-border-strong); border-radius: 8px; padding: 6px 8px; box-shadow: 0 8px 22px rgba(0,0,0,.4); font-size: 11px; color: var(--qt-text); }
.qw-tooltip-head { font-family: var(--qt-mono); font-size: 10.5px; color: var(--qt-muted); margin-bottom: 3px; padding-bottom: 3px; border-bottom: 1px solid var(--qt-border); }
.qw-tooltip-row { display: flex; align-items: center; gap: 6px; line-height: 1.5; }
.qw-tooltip-dot { width: 6px; height: 6px; border-radius: 50%; flex: none; }
.qw-tooltip-label { flex: 1 1 auto; color: var(--qt-muted); white-space: nowrap; overflow: hidden; text-overflow: ellipsis; }
.qw-tooltip-value { font-family: var(--qt-mono); color: var(--qt-text); white-space: nowrap; }
.qw-linechart-details { margin-top: 6px; font-size: 11px; color: var(--qt-muted); }
.qw-linechart-details summary { cursor: pointer; user-select: none; }
.qw-linechart-details summary:focus-visible { outline: 2px solid var(--qt-accent); outline-offset: 1px; }
.qw-linechart-table-wrap { max-height: 180px; overflow: auto; margin-top: 5px; border: 1px solid var(--qt-border); border-radius: 6px; }
.qw-linechart-empty { font-size: 11.5px; color: var(--qt-muted); }
.qw-linechart-fallback .qw-data-table { width: 100%; border-collapse: collapse; font-size: 11px; }
.qw-linechart-fallback .qw-data-table th, .qw-linechart-fallback .qw-data-table td { padding: 3px 6px; border-bottom: 1px solid var(--qt-border); text-align: left; }

/* Checkpoints */
.qw-checkpoint-browser { display: flex; flex-direction: column; }
.qw-checkpoint-browser .qw-card-head { align-items: flex-start; }
.qw-checkpoint-table-wrap { max-height: 340px; }
.qw-data-table { width: 100%; border-collapse: collapse; font-size: 12px; }
.qw-data-table th { text-align: left; font-size: 10.5px; text-transform: uppercase; letter-spacing: .05em; color: var(--qt-subtle); font-weight: 600; padding: 7px 10px; border-bottom: 1px solid var(--qt-border); white-space: nowrap; position: sticky; top: 0; background: var(--qt-surface); z-index: 1; }
.qw-data-table td { padding: 6px 10px; border-bottom: 1px solid var(--qt-border); vertical-align: middle; }
.qw-data-table tbody tr:last-child td { border-bottom: none; }
.qw-ckpt-row { cursor: pointer; }
.qw-ckpt-row:hover td { background: var(--qw-bg-hover, rgba(148,180,214,.06)); }
.qw-ckpt-row:focus-visible { outline: 2px solid var(--qt-accent); outline-offset: -2px; }
.qw-ckpt-row.is-selected td { background: var(--qt-accent-soft); }
.qw-ckpt-row.is-compared td { box-shadow: inset 0 -1px 0 rgba(98,182,255,.3); }
.qw-radio-dot { display: inline-block; width: 11px; height: 11px; border-radius: 50%; border: 2px solid var(--qt-border-strong); vertical-align: middle; }
.qw-radio-dot.is-on { border-color: var(--qt-accent); background: radial-gradient(circle, var(--qt-accent) 0 45%, transparent 50%); }
.qw-kind-badge.is-best { color: var(--qt-warning); border-color: rgba(246,190,92,.4); background: rgba(246,190,92,.1); }
.qw-kind-badge.is-final { color: var(--qt-success); border-color: rgba(71,223,154,.35); background: rgba(71,223,154,.1); }
.qw-kind-badge.is-epoch { color: var(--qt-info); border-color: rgba(98,182,255,.3); background: rgba(98,182,255,.08); }
.qw-ckpt-actions { white-space: nowrap; display: flex; align-items: center; gap: 4px; flex-wrap: wrap; }
.qw-compare-toggle { display: inline-flex; align-items: center; gap: 3px; font-size: 10.5px; color: var(--qt-muted); cursor: pointer; }
.qw-compare-toggle input { accent-color: var(--qt-accent); width: 12px; height: 12px; cursor: pointer; }
.qw-compare-panel { border-top: 1px solid var(--qt-border); padding: 10px 14px 12px; background: var(--qw-bg-canvas-2, rgba(148,180,214,.03)); }
.qw-compare-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; flex-wrap: wrap; margin-bottom: 6px; font-size: 11.5px; }
.qw-checkpoint-detail { border-top: 1px solid var(--qt-border); padding: 10px 14px 12px; }
.qw-checkpoint-detail-head { display: flex; align-items: baseline; justify-content: space-between; gap: 8px; flex-wrap: wrap; margin-bottom: 8px; }
.qw-meta-grid { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 7px 14px; }
.qw-meta-item { display: flex; flex-direction: column; gap: 1px; min-width: 0; }
.qw-meta-item dt { font-size: 10px; text-transform: uppercase; letter-spacing: .05em; color: var(--qt-subtle); font-weight: 600; }
.qw-meta-item dd { margin: 0; font-size: 11.5px; color: var(--qt-text); min-width: 0; }
.qw-table-scroll { overflow: auto; max-width: 100%; }
.qw-nowrap { white-space: nowrap; }
.is-good { color: var(--qt-success); }
.is-bad { color: var(--qt-danger); }

@media (max-width: 1040px) {
  .qw-train-grid { grid-template-columns: 1fr; }
  .qw-train-sidebar { position: static; }
  .qw-run-items { max-height: 300px; }
  .qw-chart-grid { grid-template-columns: 1fr; }
}
@media (max-width: 640px) {
  .qw-train-shell { padding: 12px 10px 22px; }
  .qw-controls-actions { width: 100%; }
  .qw-kpi-grid { grid-template-columns: repeat(auto-fit, minmax(120px, 1fr)); }
  .qw-ckpt-actions { white-space: normal; }
}
`;

function injectStyles(): void {
  if (document.getElementById(STYLE_ID)) return;
  const style = document.createElement('style');
  style.id = STYLE_ID;
  style.textContent = TRAIN_CSS;
  document.head.append(style);
}

function notifyShell(ctx: unknown, event: string, detail: Record<string, unknown>): void {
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
}

/** Mount the training dashboard view into `root`. */
export function mount(root: HTMLElement, ctx?: unknown): ViewHandle {
  injectStyles();

  const store = new RunStore({ seedDemo: true, listenBridge: true });

  const shell = h('div', { class: 'qw-train-shell', attrs: { 'data-view': 'train' } });

  // -- Header ---------------------------------------------------------------
  const demoBadge = h('span', { class: 'qw-badge qw-badge-demo', text: 'DEMO DATA' });
  const bridgeBadge = h('span', { class: 'qw-badge qw-badge-neutral', text: 'NO BRIDGE' });
  const tickerBadge = h('span', { class: 'qw-badge qw-badge-neutral', text: 'IDLE' });
  const header = h('header', { class: 'qw-train-header' },
    h('div', { class: 'qw-train-title-block' },
      h('span', { class: 'qw-train-eyebrow', text: 'TRAINING · RUN MONITOR' }),
      h('h1', { text: 'Training dashboard' }),
      h('p', { class: 'qw-train-subtitle', text: 'Track loss, learning rate, gradient norms, and checkpoints across local or bridge-backed runs.' }),
    ),
    h('div', { class: 'qw-train-header-badges' }, demoBadge, bridgeBadge, tickerBadge),
  );

  const noticeText = h('span', { class: 'qw-notice-text' });
  const noticeEl = h('div', { class: 'qw-train-notice', attrs: { role: 'status', 'aria-live': 'polite' } },
    h('span', { class: 'qw-notice-dot', attrs: { 'aria-hidden': 'true' } }),
    noticeText,
  );

  // -- Components -----------------------------------------------------------
  const runList = createRunList(store);
  const controls = createRunControls(store);
  const metricPanels = createMetricPanels(store);
  const checkpointBrowser = createCheckpointBrowser(store);

  const sidebar = h('aside', { class: 'qw-train-sidebar' }, runList.element);
  const main = h('div', { class: 'qw-train-main' }, controls.element, metricPanels.element, checkpointBrowser.element);
  const grid = h('div', { class: 'qw-train-grid' }, sidebar, main);

  const footerLeft = h('span', { text: 'Demo traces are deterministic and generated locally; no training process runs on a server.' });
  const footerRight = h('span', { class: 'qw-mono', text: 'A18 · Train view · zero dependencies' });
  const footer = h('footer', { class: 'qw-train-footer' }, footerLeft, footerRight);

  shell.append(header, noticeEl, grid, footer);
  root.append(shell);

  const renderHeader = (): void => {
    const state = store.getState();
    demoBadge.hidden = !state.demoMode;
    bridgeBadge.textContent = state.bridgeConnected ? 'BRIDGE CONNECTED' : 'NO BRIDGE';
    bridgeBadge.className = `qw-badge ${state.bridgeConnected ? 'qw-badge-live' : 'qw-badge-neutral'}`;
    const anyRunningDemo = state.runs.some((r) => r.isDemo && r.status === 'running');
    tickerBadge.textContent = anyRunningDemo ? 'SIMULATING' : state.demoMode ? 'DEMO PAUSED' : 'LIVE';
    tickerBadge.className = `qw-badge ${anyRunningDemo ? 'qw-badge-live' : 'qw-badge-neutral'}`;
    noticeEl.classList.toggle('is-live', !!state.bridgeConnected);
    const parts: string[] = [];
    if (state.bridgeConnected) {
      parts.push('Bridge connected — live run events are being ingested.');
    } else if (state.demoMode) {
      parts.push('Showing deterministic DEMO DATA — no training bridge detected.');
      parts.push('Start / Pause / Resume / Stop drive a local simulation; connect the compiler bridge to control real runs.');
    }
    if (state.notice && !parts.includes(state.notice)) parts.push(state.notice);
    noticeText.innerHTML = parts
      .map((p, i) => (i === 0 ? `<strong>${escapeText(p.split(' — ')[0])}</strong>${p.includes(' — ') ? escapeText(` — ${p.split(' — ').slice(1).join(' — ')}`) : ''}` : escapeText(p)))
      .join(' · ');
    footerLeft.textContent = state.bridgeConnected
      ? 'Bridge events augment or replace the local demo traces. Checkpoint downloads require a payload from the bridge.'
      : 'Demo traces are deterministic and generated locally; no training process runs on a server.';
  };

  const unsubscribe = store.subscribe(() => renderHeader());
  renderHeader();

  // Auto-start the local demo simulation when a running demo run is present.
  if (store.getState().runs.some((r) => r.isDemo && r.status === 'running')) {
    store.startTicker();
  }

  notifyShell(ctx, 'view:mounted', { view: 'train' });

  let destroyed = false;
  return {
    element: shell,
    refresh(): void {
      if (!destroyed) {
        metricPanels.refresh();
        renderHeader();
      }
    },
    unmount(): void {
      if (destroyed) return;
      destroyed = true;
      unsubscribe();
      store.dispose();
      runList.destroy();
      controls.destroy();
      metricPanels.destroy();
      checkpointBrowser.destroy();
      shell.remove();
      notifyShell(ctx, 'view:unmounted', { view: 'train' });
    },
  };
}

function escapeText(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

export default { mount };

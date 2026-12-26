/**
 * Metric overview panels: KPI cards plus loss / LR / grad-norm charts.
 * Charts are created once and updated in place so hover state survives ticks.
 */

import { ChartInterpolation, ChartScale, ChartSeries, LineChart } from '../charts/line_chart';
import { RunStore } from '../store/run_store';
import { TrainRunState } from '../types';
import { fmtBytes, fmtDuration, fmtInt, fmtNumber, fmtPercent, h } from '../util';

export interface MetricPanelsHandle {
  element: HTMLElement;
  destroy(): void;
  /** Force a chart re-render (e.g. after theme change or layout). */
  refresh(): void;
}

interface KpiDef {
  key: string;
  label: string;
  hint?: string;
  tone?: 'accent' | 'good' | 'warn' | 'bad';
}

const KPI_DEFS: KpiDef[] = [
  { key: 'loss', label: 'Train loss', hint: 'Latest training cross-entropy loss' },
  { key: 'bestLoss', label: 'Best val loss', hint: 'Lowest validation loss observed', tone: 'good' },
  { key: 'step', label: 'Progress', hint: 'Current step / total steps' },
  { key: 'lr', label: 'Learning rate', hint: 'Current optimizer learning rate' },
  { key: 'gradNorm', label: 'Grad norm', hint: 'Global gradient L2 norm before clipping' },
  { key: 'tokensPerSec', label: 'Throughput', hint: 'Training tokens per second' },
  { key: 'tokensSeen', label: 'Tokens seen', hint: 'Cumulative training tokens' },
  { key: 'time', label: 'Elapsed / ETA', hint: 'Wall-clock elapsed and estimated remaining time' },
];

function fmtLr(v: number | null): string {
  if (v === null || !Number.isFinite(v)) return '—';
  return v.toExponential(2);
}

function kpiValue(key: string, run: TrainRunState): { value: string; sub: string; tone?: KpiDef['tone'] } {
  const s = run.summary;
  switch (key) {
    case 'loss':
      return {
        value: fmtNumber(s.loss, 4),
        sub: run.status === 'failed' && s.loss === null ? 'diverged' : `epoch ${s.epoch} / ${s.totalEpochs}`,
        tone: run.status === 'failed' && s.loss === null ? 'bad' : undefined,
      };
    case 'bestLoss':
      return {
        value: fmtNumber(s.bestLoss, 4),
        sub: s.bestStep !== null ? `@ step ${fmtInt(s.bestStep)}` : 'no eval yet',
      };
    case 'step':
      return {
        value: `${fmtInt(s.currentStep)} / ${fmtInt(s.totalSteps || run.config.totalSteps)}`,
        sub: `${fmtPercent(s.progress, 1)} complete`,
      };
    case 'lr':
      return { value: fmtLr(s.learningRate), sub: `peak ${fmtLr(run.config.learningRate)}` };
    case 'gradNorm':
      return {
        value: fmtNumber(s.gradNorm, 3),
        sub: s.gradNorm !== null && s.gradNorm > run.config.gradClip ? `clip ${run.config.gradClip}` : `clip ${run.config.gradClip}`,
        tone: s.gradNorm !== null && s.gradNorm > run.config.gradClip * 4 ? 'warn' : undefined,
      };
    case 'tokensPerSec':
      return {
        value: s.tokensPerSec !== null ? fmtInt(s.tokensPerSec) : '—',
        sub: s.tokensPerSec !== null ? 'tok/s' : 'waiting for metrics',
      };
    case 'tokensSeen':
      return {
        value: s.tokensSeen >= 1e6 ? `${(s.tokensSeen / 1e6).toFixed(2)}M` : fmtInt(s.tokensSeen),
        sub: `batch ${run.config.batchSize} × seq ${run.config.seqLen}`,
      };
    case 'time':
      return {
        value: fmtDuration(s.elapsedMs),
        sub: s.etaMs !== null ? `ETA ${fmtDuration(s.etaMs)}` : 'ETA —',
      };
    default:
      return { value: '—', sub: '' };
  }
}

export function createMetricPanels(store: RunStore): MetricPanelsHandle {
  const root = h('div', { class: 'qw-metric-panels' });

  // -- KPI grid -------------------------------------------------------------
  const kpiGrid = h('div', { class: 'qw-kpi-grid', attrs: { role: 'list', 'aria-label': 'Run metrics overview' } });
  const kpiEls = new Map<string, { card: HTMLElement; value: HTMLElement; sub: HTMLElement }>();
  for (const def of KPI_DEFS) {
    const value = h('div', { class: 'qw-kpi-value', text: '—' });
    const sub = h('div', { class: 'qw-kpi-sub', text: ' ' });
    const card = h('div', {
      class: `qw-kpi-card${def.tone ? ` is-${def.tone}` : ''}`,
      attrs: { role: 'listitem' },
      title: def.hint ?? def.label,
    },
      h('div', { class: 'qw-kpi-label', text: def.label }),
      value,
      sub,
    );
    kpiEls.set(def.key, { card, value, sub });
    kpiGrid.append(card);
  }

  // -- Empty state ----------------------------------------------------------
  const emptyEl = h('div', { class: 'qw-card qw-empty qw-metric-empty' },
    h('div', { class: 'qw-empty-icon', attrs: { 'aria-hidden': 'true' }, html: '<svg width="40" height="40" viewBox="0 0 40 40" fill="none"><path d="M4 30 L12 22 L18 26 L26 12 L36 8" stroke="currentColor" stroke-width="2" stroke-linecap="round" stroke-linejoin="round"/><path d="M4 36 H36" stroke="currentColor" stroke-width="1.5" stroke-linecap="round" opacity="0.5"/></svg>' }),
    h('h3', { text: 'No run selected' }),
    h('p', { class: 'qw-muted', text: 'Pick a run from the left or create a demo run to explore loss, learning-rate, and gradient curves.' }),
  );

  // -- Chart factory --------------------------------------------------------
  interface ChartSlot {
    key: 'loss' | 'lr' | 'grad';
    card: HTMLElement;
    chart: LineChart;
    scaleSelect: HTMLSelectElement;
    interpSelect: HTMLSelectElement;
    diagnostic: HTMLElement;
    defaultScale: ChartScale;
    defaultInterp: ChartInterpolation;
  }
  const charts: ChartSlot[] = [];

  const makeChartCard = (
    key: ChartSlot['key'],
    title: string,
    subtitle: string,
    defaultScale: ChartScale,
    defaultInterp: ChartInterpolation,
    yLabel: string,
  ): ChartSlot => {
    const scaleSelect = h('select', { class: 'qw-select qw-select-sm', attrs: { 'aria-label': `${title} scale` } },
      h('option', { text: 'Linear', attrs: { value: 'linear' } }),
      h('option', { text: 'Log', attrs: { value: 'log' } }),
    );
    scaleSelect.value = defaultScale;
    const interpSelect = h('select', { class: 'qw-select qw-select-sm', attrs: { 'aria-label': `${title} interpolation` } },
      h('option', { text: 'Linear', attrs: { value: 'linear' } }),
      h('option', { text: 'Smooth', attrs: { value: 'smooth' } }),
      h('option', { text: 'Step', attrs: { value: 'step' } }),
    );
    interpSelect.value = defaultInterp;
    const exportBtn = h('button', {
      class: 'qw-btn qw-btn-ghost qw-btn-xs',
      text: 'CSV',
      title: `Download ${title} as CSV`,
      attrs: { type: 'button' },
    });
    const chartMount = h('div', { class: 'qw-chart-mount' });
    const diagnostic = h('div', { class: 'qw-chart-diagnostic', hidden: true });
    const card = h('section', { class: 'qw-card qw-chart-card', attrs: { 'aria-label': title } },
      h('div', { class: 'qw-card-head qw-chart-head' },
        h('div', {},
          h('h3', { class: 'qw-card-title', text: title }),
          h('p', { class: 'qw-card-subtitle', text: subtitle }),
        ),
        h('div', { class: 'qw-chart-toolbar' },
          h('label', { class: 'qw-inline-field' }, h('span', { text: 'Scale' }), scaleSelect),
          h('label', { class: 'qw-inline-field' }, h('span', { text: 'Curve' }), interpSelect),
          exportBtn,
        ),
      ),
      chartMount,
      diagnostic,
    );
    const chart = new LineChart(chartMount, {
      title: '',
      ariaLabel: title,
      height: 224,
      scale: defaultScale,
      interpolation: defaultInterp,
      showLegend: true,
      xLabel: 'step',
      yLabel,
      valueFormatter: (v) => (key === 'lr' ? fmtLr(v) : fmtNumber(v, 4)),
    });
    scaleSelect.addEventListener('change', () => {
      chart.setOptions({ scale: scaleSelect.value as ChartScale });
      diagnostic.hidden = true;
    });
    interpSelect.addEventListener('change', () => {
      chart.setOptions({ interpolation: interpSelect.value as ChartInterpolation });
    });
    exportBtn.addEventListener('click', () => {
      const blob = new Blob([chart.toCsv()], { type: 'text/csv' });
      const url = URL.createObjectURL(blob);
      const a = document.createElement('a');
      a.href = url;
      const run = store.getSelectedRun();
      a.download = `${run?.id ?? 'run'}-${key}.csv`;
      document.body.append(a);
      a.click();
      a.remove();
      setTimeout(() => URL.revokeObjectURL(url), 1000);
    });
    return { key, card, chart, scaleSelect, interpSelect, diagnostic, defaultScale, defaultInterp };
  };

  const lossSlot = makeChartCard('loss', 'Loss', 'Train vs validation cross-entropy loss per step', 'linear', 'smooth', 'loss');
  const lrSlot = makeChartCard('lr', 'Learning rate', 'Scheduled optimizer learning rate', 'log', 'step', 'lr');
  const gradSlot = makeChartCard('grad', 'Gradient norm', 'Global gradient norm (spikes may trigger clipping)', 'linear', 'linear', '‖g‖₂');
  charts.push(lossSlot, lrSlot, gradSlot);

  const chartGrid = h('div', { class: 'qw-chart-grid' }, lossSlot.card, lrSlot.card, gradSlot.card);

  root.append(kpiGrid, emptyEl, chartGrid);

  const seriesToChart = (run: TrainRunState): ChartSeries[] => {
    const out: ChartSeries[] = [];
    for (const s of run.series) {
      out.push({
        id: s.id,
        label: s.label,
        color: s.color ?? '#57e3c2',
        points: s.points.filter((p) => Number.isFinite(p.step)).map((p) => ({ x: p.step, y: p.value })),
        dashed: s.split === 'val',
      });
    }
    return out;
  };

  let lastRevision = -1;
  let lastRunId: string | null = null;

  const update = (): void => {
    const state = store.getState();
    const run = store.getSelectedRun();
    if (!run) {
      emptyEl.hidden = false;
      kpiGrid.hidden = true;
      chartGrid.hidden = true;
      lastRevision = state.revision;
      lastRunId = null;
      return;
    }
    emptyEl.hidden = true;
    kpiGrid.hidden = false;
    chartGrid.hidden = false;

    for (const def of KPI_DEFS) {
      const entry = kpiEls.get(def.key);
      if (!entry) continue;
      const { value, sub, tone } = kpiValue(def.key, run);
      entry.value.textContent = value;
      entry.sub.textContent = sub;
      entry.card.classList.toggle('is-bad', tone === 'bad');
      entry.card.classList.toggle('is-warn', tone === 'warn');
    }

    // Update only when state changed to avoid redundant canvas repaints.
    if (state.revision === lastRevision && run.id === lastRunId) return;
    lastRevision = state.revision;
    lastRunId = run.id;

    const all = seriesToChart(run);
    lossSlot.chart.setSeries(all.filter((s) => {
      const orig = run.series.find((r) => r.id === s.id);
      return orig?.kind === 'loss';
    }));
    lrSlot.chart.setSeries(all.filter((s) => run.series.find((r) => r.id === s.id)?.kind === 'lr'));
    gradSlot.chart.setSeries(all.filter((s) => run.series.find((r) => r.id === s.id)?.kind === 'grad_norm'));

    // Show divergence diagnostics on the loss chart for failed runs.
    const diagnostic = lossSlot.diagnostic;
    if (run.status === 'failed' && run.error) {
      diagnostic.hidden = false;
      diagnostic.textContent = `⚠ ${run.error}`;
    } else if (run.status === 'stopped') {
      diagnostic.hidden = false;
      diagnostic.textContent = `Run stopped at step ${fmtInt(run.summary.currentStep)} — curve is truncated.`;
    } else {
      diagnostic.hidden = true;
      diagnostic.textContent = '';
    }

    // Stop demo ticker warning if a paused run etc. is handled by store.
  };

  function refresh(): void {
    for (const slot of charts) slot.chart.setOptions({});
  }

  const unsubscribe = store.subscribe(() => update());
  const onTheme = (): void => refresh();
  const observer = typeof MutationObserver !== 'undefined' ? new MutationObserver(onTheme) : null;
  observer?.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class', 'style'] });

  update();

  return {
    element: root,
    destroy(): void {
      unsubscribe();
      observer?.disconnect();
      for (const slot of charts) slot.chart.destroy();
      root.remove();
    },
    refresh,
  };
}

/** Small helper used by index for the status strip: compact run facts. */
export function runFactChips(run: TrainRunState): HTMLElement[] {
  const cfg = run.config;
  const facts: Array<[string, string]> = [
    ['model', cfg.model],
    ['dataset', cfg.dataset],
    ['optimizer', cfg.optimizer],
    ['lr', cfg.learningRate.toExponential(1)],
    ['batch', `${cfg.batchSize}×${cfg.seqLen}`],
    ['precision', cfg.precision],
    ['steps', fmtInt(cfg.totalSteps)],
    ['params', run.checkpoints.length ? fmtBytes(Math.max(...run.checkpoints.map((c) => c.sizeBytes))) : '—'],
  ];
  return facts.map(([k, v]) =>
    h('span', { class: 'qw-fact-chip' },
      h('span', { class: 'qw-fact-key', text: k }),
      h('span', { class: 'qw-fact-val', text: v }),
    ),
  );
}

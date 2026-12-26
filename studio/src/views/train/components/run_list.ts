/** Sidebar run list: filterable, keyboard-navigable list of training runs. */

import { RunStatus, TrainRunState } from '../types';
import { RunStore } from '../store/run_store';
import { h, fmtNumber, fmtInt, fmtPercent, escapeHtml } from '../util';

const STATUS_LABEL: Record<RunStatus, string> = {
  queued: 'Queued',
  running: 'Running',
  paused: 'Paused',
  completed: 'Completed',
  failed: 'Failed',
  stopped: 'Stopped',
};

function sparklineSvg(values: number[], color: string): string {
  const clean = values.filter((v) => Number.isFinite(v));
  if (clean.length < 2) return '';
  const w = 96;
  const hgt = 24;
  let min = Infinity;
  let max = -Infinity;
  for (const v of clean) {
    if (v < min) min = v;
    if (v > max) max = v;
  }
  if (min === max) {
    min -= 1;
    max += 1;
  }
  const steps = clean.length - 1;
  const pts = clean
    .map((v, i) => {
      const x = (i / steps) * (w - 2) + 1;
      const y = hgt - 2 - ((v - min) / (max - min)) * (hgt - 4);
      return `${x.toFixed(1)},${y.toFixed(1)}`;
    })
    .join(' ');
  return `<svg class="qw-sparkline" viewBox="0 0 ${w} ${hgt}" width="${w}" height="${hgt}" aria-hidden="true" focusable="false"><polyline fill="none" stroke="${escapeHtml(color)}" stroke-width="1.6" stroke-linejoin="round" stroke-linecap="round" points="${pts}"/></svg>`;
}

function statusColor(status: RunStatus): string {
  switch (status) {
    case 'running':
      return 'var(--qw-accent)';
    case 'completed':
      return 'var(--qw-success)';
    case 'paused':
      return 'var(--qw-warning)';
    case 'failed':
      return 'var(--qw-danger)';
    case 'queued':
      return 'var(--qw-info)';
    default:
      return 'var(--qw-text-muted)';
  }
}

export interface RunListHandle {
  element: HTMLElement;
  destroy(): void;
  focusSelected(): void;
}

export function createRunList(store: RunStore): RunListHandle {
  const root = h('section', { class: 'qw-card qw-run-list', attrs: { 'aria-label': 'Training runs' } });
  const header = h('div', { class: 'qw-card-head' },
    h('div', {},
      h('h2', { class: 'qw-card-title', text: 'Runs' }),
      h('span', { class: 'qw-run-count', attrs: { 'data-role': 'count' } }),
    ),
  );
  const filterRow = h('div', { class: 'qw-run-filters' });
  const searchInput = h('input', {
    class: 'qw-input qw-run-search',
    attrs: { type: 'search', placeholder: 'Filter runs…', 'aria-label': 'Filter runs' },
  });
  const statusSelect = h('select', { class: 'qw-select qw-run-status-filter', attrs: { 'aria-label': 'Filter by status' } });
  for (const st of ['all', 'running', 'paused', 'completed', 'failed', 'queued', 'stopped'] as const) {
    statusSelect.append(h('option', { text: st === 'all' ? 'All statuses' : STATUS_LABEL[st], attrs: { value: st } }));
  }
  filterRow.append(searchInput, statusSelect);

  const listEl = h('div', { class: 'qw-run-items', attrs: { role: 'listbox', 'aria-label': 'Runs', tabindex: '-1' } });
  root.append(header, filterRow, listEl);

  let query = '';
  let statusFilter: RunStatus | 'all' = 'all';

  const render = (): void => {
    const state = store.getState();
    const q = query.trim().toLowerCase();
    const filtered = state.runs.filter((r) => {
      if (statusFilter !== 'all' && r.status !== statusFilter) return false;
      if (!q) return true;
      return (
        r.name.toLowerCase().includes(q) ||
        r.description.toLowerCase().includes(q) ||
        r.config.model.toLowerCase().includes(q) ||
        r.id.toLowerCase().includes(q) ||
        r.status.includes(q)
      );
    });
    const countEl = header.querySelector('[data-role="count"]');
    if (countEl) countEl.textContent = `${filtered.length} / ${state.runs.length}`;

    listEl.replaceChildren();
    if (state.runs.length === 0) {
      listEl.append(
        h('div', { class: 'qw-empty qw-empty-sm' },
          h('p', { text: 'No training runs yet.' }),
          h('p', { class: 'qw-muted', text: 'Start a demo run or connect the compiler bridge.' }),
        ),
      );
      return;
    }
    if (filtered.length === 0) {
      listEl.append(h('div', { class: 'qw-empty qw-empty-sm', text: 'No runs match the current filter.' }));
      return;
    }

    let lastGroup = '';
    for (const run of filtered) {
      const group = run.isDemo ? 'demo' : 'bridge';
      if (group !== lastGroup) {
        lastGroup = group;
        const divider = h('div', { class: 'qw-run-group-label' },
          group === 'demo' ? 'DEMO RUNS' : 'BRIDGE RUNS',
        );
        listEl.append(divider);
      }
      listEl.append(buildRunItem(run, run.id === state.selectedRunId));
    }
  };

  const buildRunItem = (run: TrainRunState, selected: boolean): HTMLElement => {
    const color = statusColor(run.status);
    const layout = (run.config.model.includes('small') ? 'qwan-small' : 'qwan-tiny') as string;
    const item = h('button', {
      class: `qw-run-item${selected ? ' is-selected' : ''}${run.status === 'failed' ? ' is-failed' : ''}`,
      attrs: {
        type: 'button',
        role: 'option',
        'aria-selected': selected ? 'true' : 'false',
        'data-run-id': run.id,
        tabindex: selected ? '0' : '-1',
      },
    });
    const top = h('div', { class: 'qw-run-item-top' },
      h('span', { class: 'qw-run-name', text: run.name, title: run.name }),
      h('span', { class: `qw-status-badge is-${run.status}`, attrs: { 'data-status': run.status } },
        h('span', { class: 'qw-status-dot', attrs: { style: `background:${color}` } }),
        STATUS_LABEL[run.status],
      ),
    );
    const meta = h('div', { class: 'qw-run-item-meta' },
      h('span', { text: `${run.config.model} · ${layout === 'qwan-small' ? 'dense' : 'ternary'}` }),
      h('span', { text: `step ${fmtInt(run.summary.currentStep)} / ${fmtInt(run.summary.totalSteps || run.config.totalSteps)}` }),
    );
    const progress = h('div', { class: 'qw-progress', attrs: { role: 'progressbar', 'aria-valuemin': '0', 'aria-valuemax': '100', 'aria-valuenow': run.summary.progress.toFixed(0), 'aria-label': `${run.name} progress` } },
      h('span', { class: `qw-progress-fill is-${run.status}`, attrs: { style: `width:${Math.max(0, Math.min(100, run.summary.progress)).toFixed(1)}%` } }),
    );
    const bottom = h('div', { class: 'qw-run-item-bottom' },
      h('div', { class: 'qw-run-metrics' },
        h('span', { class: 'qw-run-metric' },
          h('span', { class: 'qw-run-metric-label', text: 'loss' }),
          h('span', { class: 'qw-run-metric-value', text: fmtNumber(run.summary.loss, 4) }),
        ),
        h('span', { class: 'qw-run-metric' },
          h('span', { class: 'qw-run-metric-label', text: 'val' }),
          h('span', { class: 'qw-run-metric-value', text: fmtNumber(run.summary.bestLoss, 4) }),
        ),
        h('span', { class: 'qw-run-metric' },
          h('span', { class: 'qw-run-metric-label', text: 'prog' }),
          h('span', { class: 'qw-run-metric-value', text: fmtPercent(run.summary.progress, 0) }),
        ),
      ),
      h('span', { class: 'qw-run-spark', html: sparklineSvg(run.sparkline.length ? run.sparkline : run.series[0]?.points.slice(-24).map((p) => p.value) ?? [], '#57e3c2') }),
    );
    item.append(top, meta, progress, bottom);
    item.addEventListener('click', () => {
      store.selectRun(run.id);
      if (run.isDemo && run.status === 'queued') {
        // Selecting a queued demo run does not auto-start; controls handle that.
      }
    });
    item.addEventListener('keydown', (ev) => {
      if (ev.key === 'ArrowDown' || ev.key === 'ArrowUp' || ev.key === 'Home' || ev.key === 'End') {
        ev.preventDefault();
        const items = Array.from(listEl.querySelectorAll<HTMLButtonElement>('.qw-run-item'));
        const idx = items.indexOf(item);
        if (idx < 0) return;
        let next = idx;
        if (ev.key === 'ArrowDown') next = Math.min(items.length - 1, idx + 1);
        else if (ev.key === 'ArrowUp') next = Math.max(0, idx - 1);
        else if (ev.key === 'Home') next = 0;
        else if (ev.key === 'End') next = items.length - 1;
        items[next]?.focus();
      }
    });
    return item;
  };

  searchInput.addEventListener('input', () => {
    query = searchInput.value;
    render();
  });
  statusSelect.addEventListener('change', () => {
    statusFilter = statusSelect.value as RunStatus | 'all';
    render();
  });

  const unsubscribe = store.subscribe(() => render());
  render();

  return {
    element: root,
    destroy(): void {
      unsubscribe();
      root.remove();
    },
    focusSelected(): void {
      const sel = listEl.querySelector<HTMLButtonElement>('.qw-run-item.is-selected');
      sel?.focus();
    },
  };
}

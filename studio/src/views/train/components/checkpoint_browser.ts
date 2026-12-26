/**
 * Checkpoint browser: select, compare (2–4 checkpoints), download, and request
 * a load via the store/bridge. All metadata is shown without touching disk.
 */

import { RunStore } from '../store/run_store';
import { CheckpointInfo, TrainRunState } from '../types';
import { escapeHtml, fmtBytes, fmtClock, fmtInt, fmtNumber, h } from '../util';

export interface CheckpointBrowserHandle {
  element: HTMLElement;
  destroy(): void;
}

const KIND_LABEL: Record<CheckpointInfo['kind'], string> = {
  step: 'Step',
  epoch: 'Epoch',
  best: 'Best val',
  final: 'Final',
};

function downloadCheckpoint(run: TrainRunState, cp: CheckpointInfo, store: RunStore): boolean {
  const blob = store.buildCheckpointBlob(run.id, cp.id);
  if (!blob) return false;
  const url = URL.createObjectURL(blob);
  const a = document.createElement('a');
  const base = cp.path.split('/').pop() || `${cp.id}.qbin`;
  a.href = url;
  a.download = run.isDemo ? `${cp.id}.manifest.json` : base;
  document.body.append(a);
  a.click();
  a.remove();
  setTimeout(() => URL.revokeObjectURL(url), 1000);
  return true;
}

export function createCheckpointBrowser(store: RunStore): CheckpointBrowserHandle {
  const root = h('section', { class: 'qw-card qw-checkpoint-browser', attrs: { 'aria-label': 'Checkpoints' } });

  const countEl = h('span', { class: 'qw-badge qw-badge-neutral', text: '0' });
  const clearCompareBtn = h('button', {
    class: 'qw-btn qw-btn-ghost qw-btn-sm',
    text: 'Clear compare',
    attrs: { type: 'button' },
  });
  clearCompareBtn.addEventListener('click', () => {
    const run = store.getSelectedRun();
    if (run) store.clearCompare(run.id);
  });

  const head = h('div', { class: 'qw-card-head' },
    h('div', { class: 'qw-card-headline' },
      h('h2', { class: 'qw-card-title', text: 'Checkpoints' }),
      countEl,
      h('span', { class: 'qw-card-subtitle', text: 'Select, compare, download, or load a saved state' }),
    ),
    h('div', { class: 'qw-card-actions' }, clearCompareBtn),
  );

  const emptyEl = h('div', { class: 'qw-empty qw-empty-sm' },
    h('p', { text: 'No checkpoints for this run yet.' }),
    h('p', { class: 'qw-muted', text: 'Checkpoints appear after the first evaluation interval.' }),
  );
  const tableWrap = h('div', { class: 'qw-table-scroll' });
  const tableEl = h('table', { class: 'qw-data-table qw-checkpoint-table' });
  tableWrap.append(tableEl);

  const compareEl = h('div', { class: 'qw-compare-panel', hidden: true });
  const detailEl = h('div', { class: 'qw-checkpoint-detail', hidden: true });

  root.append(head, emptyEl, tableWrap, compareEl, detailEl);

  const renderCompare = (run: TrainRunState): void => {
    const selected = run.compareCheckpointIds
      .map((id) => run.checkpoints.find((c) => c.id === id))
      .filter((c): c is CheckpointInfo => !!c)
      .sort((a, b) => a.step - b.step);
    if (selected.length === 0) {
      compareEl.hidden = true;
      compareEl.replaceChildren();
      return;
    }
    compareEl.hidden = false;
    const base = selected[0];
    const rows = selected
      .map((cp) => {
        const valDelta = cp.valLoss !== null && base.valLoss !== null && cp.id !== base.id ? cp.valLoss - base.valLoss : null;
        const sizeDelta = cp.id !== base.id ? cp.sizeBytes - base.sizeBytes : null;
        const deltaClass = valDelta === null ? '' : valDelta < 0 ? 'is-good' : valDelta > 0 ? 'is-bad' : '';
        const valText = valDelta === null ? '—' : `${valDelta > 0 ? '+' : ''}${fmtNumber(valDelta, 4)}`;
        const sizeText = sizeDelta === null ? '—' : `${sizeDelta > 0 ? '+' : ''}${fmtBytes(sizeDelta)}`;
        return `<tr>
          <td><button type="button" class="qw-btn qw-btn-ghost qw-btn-xs" data-load="${escapeHtml(cp.id)}">Load</button></td>
          <td class="qw-mono">${fmtInt(cp.step)}</td>
          <td><span class="qw-kind-badge is-${cp.kind}">${KIND_LABEL[cp.kind]}</span></td>
          <td class="qw-mono">${fmtNumber(cp.trainLoss, 4)}</td>
          <td class="qw-mono">${fmtNumber(cp.valLoss, 4)}</td>
          <td class="qw-mono ${deltaClass}">${valText}</td>
          <td class="qw-mono">${fmtBytes(cp.sizeBytes)}</td>
          <td class="qw-mono">${sizeText}</td>
        </tr>`;
      })
      .join('');
    compareEl.innerHTML = `
      <div class="qw-compare-head">
        <h3 class="qw-card-title">Compare checkpoints</h3>
        <span class="qw-muted">Deltas relative to step ${fmtInt(base.step)}</span>
      </div>
      <div class="qw-table-scroll">
        <table class="qw-data-table">
          <thead><tr><th>Action</th><th>Step</th><th>Kind</th><th>Train loss</th><th>Val loss</th><th>Δ val</th><th>Size</th><th>Δ size</th></tr></thead>
          <tbody>${rows}</tbody>
        </table>
      </div>`;
    compareEl.querySelectorAll<HTMLButtonElement>('[data-load]').forEach((btn) => {
      btn.addEventListener('click', () => {
        const id = btn.getAttribute('data-load');
        if (id) {
          store.selectCheckpoint(run.id, id);
          store.loadCheckpoint(run.id, id);
        }
      });
    });
  };

  const renderDetail = (run: TrainRunState, cp: CheckpointInfo | null): void => {
    if (!cp) {
      detailEl.hidden = true;
      detailEl.replaceChildren();
      return;
    }
    detailEl.hidden = false;
    const entries: Array<[string, string]> = [
      ['Checkpoint ID', cp.id],
      ['Path', cp.path],
      ['Run', run.name],
      ['Kind', KIND_LABEL[cp.kind]],
      ['Step / epoch', `${fmtInt(cp.step)} / ${fmtInt(cp.epoch)}`],
      ['Learning rate', cp.learningRate !== null ? cp.learningRate.toExponential(2) : '—'],
      ['Tokens seen', fmtInt(cp.tokensSeen)],
      ['Size', `${fmtBytes(cp.sizeBytes)} (${fmtInt(cp.sizeBytes)} bytes)`],
      ['Created', fmtClock(cp.createdAt)],
      ['Tags', cp.tags?.length ? cp.tags.join(', ') : '—'],
      ['Handle', cp.handle ?? '—'],
      ['Payload', cp.blob ? `${cp.blob.type || 'application/octet-stream'} blob` : run.isDemo ? 'demo manifest (not a loadable binary)' : 'bridge-managed'],
      ['Model config', `${run.config.model} · ${run.config.optimizer} · lr ${run.config.learningRate.toExponential(1)} · ${run.config.precision}`],
    ];
    detailEl.innerHTML = `
      <div class="qw-checkpoint-detail-head">
        <h3 class="qw-card-title">Checkpoint metadata</h3>
        <span class="qw-mono qw-muted">${escapeHtml(cp.id)}</span>
      </div>
      <dl class="qw-meta-grid">
        ${entries
          .map(
            ([k, v]) =>
              `<div class="qw-meta-item"><dt>${escapeHtml(k)}</dt><dd class="${k === 'Path' || k === 'Checkpoint ID' ? 'qw-mono qw-break' : ''}">${escapeHtml(v)}</dd></div>`,
          )
          .join('')}
      </dl>`;
  };

  const render = (): void => {
    const state = store.getState();
    const run = store.getSelectedRun();
    clearCompareBtn.disabled = !run || run.compareCheckpointIds.length === 0;

    if (!run) {
      countEl.textContent = '0';
      emptyEl.hidden = false;
      emptyEl.querySelector('p')!.textContent = 'No run selected.';
      tableWrap.hidden = true;
      compareEl.hidden = true;
      detailEl.hidden = true;
      return;
    }
    const checkpoints = run.checkpoints;
    countEl.textContent = String(checkpoints.length);
    if (checkpoints.length === 0) {
      emptyEl.hidden = false;
      emptyEl.querySelector('p')!.textContent = 'No checkpoints for this run yet.';
      tableWrap.hidden = true;
      renderCompare(run);
      renderDetail(run, null);
      return;
    }
    emptyEl.hidden = true;
    tableWrap.hidden = false;

    const rows = checkpoints
      .slice()
      .sort((a, b) => a.step - b.step)
      .map((cp) => {
        const selected = cp.id === run.selectedCheckpointId;
        const compared = run.compareCheckpointIds.includes(cp.id);
        const bestVal = run.summary.bestStep === cp.step;
        return `<tr class="qw-ckpt-row${selected ? ' is-selected' : ''}${compared ? ' is-compared' : ''}" data-id="${escapeHtml(cp.id)}" tabindex="0" aria-selected="${selected ? 'true' : 'false'}">
          <td class="qw-ckpt-select-cell">
            <span class="qw-radio-dot${selected ? ' is-on' : ''}" aria-hidden="true"></span>
          </td>
          <td class="qw-mono">${fmtInt(cp.step)}</td>
          <td>
            <span class="qw-kind-badge is-${cp.kind}">${KIND_LABEL[cp.kind]}</span>
            ${bestVal ? '<span class="qw-kind-badge is-best" title="Lowest validation loss">★ best</span>' : ''}
          </td>
          <td class="qw-mono">${fmtInt(cp.epoch)}</td>
          <td class="qw-mono">${fmtNumber(cp.trainLoss, 4)}</td>
          <td class="qw-mono">${fmtNumber(cp.valLoss, 4)}</td>
          <td class="qw-mono">${cp.learningRate !== null ? cp.learningRate.toExponential(1) : '—'}</td>
          <td class="qw-mono">${fmtBytes(cp.sizeBytes)}</td>
          <td class="qw-mono qw-nowrap">${fmtClock(cp.createdAt)}</td>
          <td class="qw-ckpt-actions">
            <button type="button" class="qw-btn qw-btn-secondary qw-btn-xs" data-action="load" data-id="${escapeHtml(cp.id)}">Load</button>
            <button type="button" class="qw-btn qw-btn-ghost qw-btn-xs" data-action="download" data-id="${escapeHtml(cp.id)}" title="${run.isDemo ? 'Download demo manifest (JSON)' : 'Download checkpoint'}">Download</button>
            <label class="qw-compare-toggle" title="Add to comparison">
              <input type="checkbox" data-action="compare" data-id="${escapeHtml(cp.id)}"${compared ? ' checked' : ''} aria-label="Compare checkpoint at step ${fmtInt(cp.step)}" />
              <span>Compare</span>
            </label>
          </td>
        </tr>`;
      })
      .join('');

    tableEl.innerHTML = `
      <thead>
        <tr>
          <th scope="col"><span class="qw-sr-only">Selected</span></th>
          <th scope="col">Step</th>
          <th scope="col">Kind</th>
          <th scope="col">Epoch</th>
          <th scope="col">Train loss</th>
          <th scope="col">Val loss</th>
          <th scope="col">LR</th>
          <th scope="col">Size</th>
          <th scope="col">Created</th>
          <th scope="col">Actions</th>
        </tr>
      </thead>
      <tbody>${rows}</tbody>`;

    tableEl.querySelectorAll<HTMLTableRowElement>('.qw-ckpt-row').forEach((row) => {
      const id = row.getAttribute('data-id');
      if (!id) return;
      row.addEventListener('click', (ev) => {
        const target = ev.target as HTMLElement;
        if (target.closest('[data-action]')) return;
        store.selectCheckpoint(run.id, id);
      });
      row.addEventListener('keydown', (ev) => {
        if (ev.target !== row) return;
        if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          store.selectCheckpoint(run.id, id);
        }
      });
    });

    tableEl.querySelectorAll<HTMLButtonElement>('button[data-action]').forEach((btn) => {
      const id = btn.getAttribute('data-id');
      const action = btn.getAttribute('data-action');
      if (!id) return;
      btn.addEventListener('click', (ev) => {
        ev.stopPropagation();
        const cp = run.checkpoints.find((c) => c.id === id);
        if (!cp) return;
        if (action === 'load') {
          store.selectCheckpoint(run.id, id);
          store.loadCheckpoint(run.id, id);
        } else if (action === 'download') {
          const ok = downloadCheckpoint(run, cp, store);
          if (!ok) store.setNotice(`Checkpoint ${cp.id} has no downloadable payload; the bridge manages its files.`);
        }
      });
    });

    tableEl.querySelectorAll<HTMLInputElement>('input[data-action="compare"]').forEach((input) => {
      input.addEventListener('click', (ev) => ev.stopPropagation());
      input.addEventListener('change', () => {
        const id = input.getAttribute('data-id');
        if (id) store.toggleCompareCheckpoint(run.id, id);
      });
    });

    const selected = run.checkpoints.find((c) => c.id === run.selectedCheckpointId) ?? null;
    renderCompare(run);
    renderDetail(run, selected);
  };

  const unsubscribe = store.subscribe(() => render());
  render();

  return {
    element: root,
    destroy(): void {
      unsubscribe();
      root.remove();
    },
  };
}

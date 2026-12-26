/**
 * Run controls: start / pause / resume / stop / new demo run, plus run identity,
 * status badge, error line, and hyperparameter fact chips.
 */

import { RunStore } from '../store/run_store';
import { RunStatus } from '../types';
import { fmtInt, fmtPercent, h } from '../util';

export interface RunControlsHandle {
  element: HTMLElement;
  destroy(): void;
}

const STATUS_LABEL: Record<RunStatus, string> = {
  queued: 'Queued',
  running: 'Running',
  paused: 'Paused',
  completed: 'Completed',
  failed: 'Failed',
  stopped: 'Stopped',
};

const ICONS = {
  play: '<svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true"><path d="M4 2.5v11l9-5.5z" fill="currentColor"/></svg>',
  pause: '<svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true"><rect x="3.5" y="2.5" width="3" height="11" rx="0.6" fill="currentColor"/><rect x="9.5" y="2.5" width="3" height="11" rx="0.6" fill="currentColor"/></svg>',
  stop: '<svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true"><rect x="3" y="3" width="10" height="10" rx="1.4" fill="currentColor"/></svg>',
  plus: '<svg width="13" height="13" viewBox="0 0 16 16" aria-hidden="true"><path d="M8 2.5v11M2.5 8h11" stroke="currentColor" stroke-width="1.8" stroke-linecap="round"/></svg>',
};

export function createRunControls(store: RunStore): RunControlsHandle {
  const root = h('section', { class: 'qw-card qw-run-controls', attrs: { 'aria-label': 'Run controls' } });

  const nameEl = h('h2', { class: 'qw-controls-name', text: 'No run selected' });
  const descEl = h('p', { class: 'qw-controls-desc' });
  const statusBadge = h('span', { class: 'qw-status-badge', attrs: { 'data-role': 'status' } });
  const sourceBadge = h('span', { class: 'qw-badge qw-badge-demo', text: 'DEMO' });
  const progressText = h('span', { class: 'qw-controls-progress', attrs: { 'data-role': 'progress' } });
  const errorEl = h('div', { class: 'qw-alert qw-alert-danger', hidden: true, attrs: { role: 'alert' } });
  const chipsEl = h('div', { class: 'qw-fact-chips' });

  const btnStart = h('button', { class: 'qw-btn qw-btn-primary', attrs: { type: 'button' }, html: `${ICONS.play}<span>Start</span>` });
  const btnPause = h('button', { class: 'qw-btn qw-btn-secondary', attrs: { type: 'button' }, html: `${ICONS.pause}<span>Pause</span>` });
  const btnResume = h('button', { class: 'qw-btn qw-btn-secondary', attrs: { type: 'button' }, html: `${ICONS.play}<span>Resume</span>` });
  const btnStop = h('button', { class: 'qw-btn qw-btn-danger', attrs: { type: 'button' }, html: `${ICONS.stop}<span>Stop</span>` });
  const btnNew = h('button', { class: 'qw-btn qw-btn-ghost', attrs: { type: 'button' }, html: `${ICONS.plus}<span>New demo run</span>` });

  const actionRow = h('div', { class: 'qw-controls-actions', attrs: { role: 'group', 'aria-label': 'Training controls' } },
    btnStart, btnPause, btnResume, btnStop, btnNew,
  );

  const identity = h('div', { class: 'qw-controls-identity' },
    h('div', { class: 'qw-controls-title-row' }, nameEl, statusBadge, sourceBadge, progressText),
    descEl,
  );

  const top = h('div', { class: 'qw-controls-top' }, identity, actionRow);
  root.append(top, errorEl, chipsEl);

  btnStart.addEventListener('click', () => {
    const run = store.getSelectedRun();
    if (run) store.startRun(run.id);
  });
  btnPause.addEventListener('click', () => {
    const run = store.getSelectedRun();
    if (run) store.pauseRun(run.id);
  });
  btnResume.addEventListener('click', () => {
    const run = store.getSelectedRun();
    if (run) store.resumeRun(run.id);
  });
  btnStop.addEventListener('click', () => {
    const run = store.getSelectedRun();
    if (run) store.stopRun(run.id);
  });
  btnNew.addEventListener('click', () => {
    store.createDemoRun();
  });

  const render = (): void => {
    const run = store.getSelectedRun();
    if (!run) {
      nameEl.textContent = 'No run selected';
      descEl.textContent = 'Select a run or create a demo run to begin.';
      statusBadge.hidden = true;
      sourceBadge.hidden = true;
      progressText.textContent = '';
      errorEl.hidden = true;
      chipsEl.replaceChildren();
      for (const b of [btnStart, btnPause, btnResume, btnStop]) b.disabled = true;
      return;
    }
    nameEl.textContent = run.name;
    descEl.textContent = run.description;
    statusBadge.hidden = false;
    statusBadge.className = `qw-status-badge is-${run.status}`;
    statusBadge.innerHTML = `<span class="qw-status-dot"></span>${STATUS_LABEL[run.status]}`;
    sourceBadge.hidden = false;
    sourceBadge.textContent = run.isDemo ? 'DEMO DATA' : 'BRIDGE';
    sourceBadge.className = `qw-badge ${run.isDemo ? 'qw-badge-demo' : 'qw-badge-live'}`;
    progressText.textContent = `step ${fmtInt(run.summary.currentStep)} / ${fmtInt(run.summary.totalSteps || run.config.totalSteps)} · ${fmtPercent(run.summary.progress, 1)}`;

    if (run.status === 'failed' && run.error) {
      errorEl.hidden = false;
      errorEl.textContent = run.error;
    } else {
      errorEl.hidden = true;
      errorEl.textContent = '';
    }

    const canStart = run.status === 'queued' || run.status === 'stopped' || run.status === 'failed';
    const canPause = run.status === 'running';
    const canResume = run.status === 'paused';
    const canStop = run.status === 'running' || run.status === 'paused' || run.status === 'queued';
    btnStart.disabled = !canStart;
    btnPause.disabled = !canPause;
    btnResume.disabled = !canResume;
    btnStop.disabled = !canStop;
    const startLabel = btnStart.querySelector('span');
    if (startLabel) startLabel.textContent = run.status === 'failed' ? 'Restart' : 'Start';
    btnStart.title = run.isDemo ? 'Start or restart the deterministic demo simulation' : 'Send start command to bridge';
    btnPause.title = 'Pause training';
    btnResume.title = 'Resume training';
    btnStop.title = 'Stop training at the current step';
    btnNew.title = 'Create a new deterministic demo run';

    const cfg = run.config;
    const facts: Array<[string, string]> = [
      ['model', cfg.model],
      ['dataset', cfg.dataset],
      ['optimizer', cfg.optimizer],
      ['lr', cfg.learningRate.toExponential(1)],
      ['batch', `${cfg.batchSize}×${cfg.seqLen}`],
      ['precision', cfg.precision],
      ['warmup', fmtInt(cfg.warmupSteps)],
      ['grad clip', String(cfg.gradClip)],
    ];
    chipsEl.replaceChildren(
      ...facts.map(([k, v]) =>
        h('span', { class: 'qw-fact-chip' },
          h('span', { class: 'qw-fact-key', text: k }),
          h('span', { class: 'qw-fact-val', text: v }),
        ),
      ),
    );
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

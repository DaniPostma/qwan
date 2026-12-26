/**
 * Built-in "Session" content for the right-hand context panel.
 * Views can replace it with ctx.setRightPanel(content); passing null restores this.
 */

import { h } from '../design/dom.js';
import { formatBytes, formatClock, formatInteger, formatRelativeTime, truncateMiddle } from '../design/format.js';
import { icon } from '../design/icons.js';
import { Badge, Button, EmptyState, Kbd, StatusDot } from '../design/primitives.js';
import type { Tone } from '../design/tokens.js';
import { getRoute } from './router.js';
import type { AppState, BankInfo, RouteId } from './state.js';

export interface DefaultContextPanelOptions {
  state: Readonly<AppState>;
  displayRouteId: RouteId | null;
  shortcut(key: string): string;
  navigate(target: string | RouteId, options?: { replace?: boolean; force?: boolean }): void;
}

function bankTone(bank: BankInfo): Tone {
  switch ((bank.status ?? '').toLowerCase()) {
    case 'error':
    case 'failed':
      return 'danger';
    case 'loading':
    case 'indexing':
    case 'compiling':
      return 'info';
    case 'missing':
    case 'stale':
      return 'warning';
    case 'idle':
      return 'neutral';
    default:
      return 'success';
  }
}

function bankStatusLabel(bank: BankInfo): string {
  const status = (bank.status ?? '').trim();
  return status ? status.replace(/[_-]+/g, ' ') : 'ready';
}

function section(title: string, action: Node | null, ...children: Array<Node | string | null>): HTMLElement {
  return h(
    'section',
    { class: 'context-section' },
    h('div', { class: 'context-section__head' }, h('h3', { class: 'context-section__title' }, title), action ? h('span', { class: 'context-section__action' }, action) : null),
    ...children,
  );
}

function stat(label: string, value: string, mono = false): HTMLElement {
  return h('div', { class: 'context-stat' }, h('span', { class: 'context-stat__label' }, label), h('span', { class: ['context-stat__value', mono ? 'qw-mono' : ''].filter(Boolean).join(' ') }, value));
}

function renderBank(state: Readonly<AppState>, options: DefaultContextPanelOptions): HTMLElement {
  const bank = state.activeBank;
  if (!bank) {
    return EmptyState({
      icon: 'folder',
      title: 'No bank loaded',
      description: 'Compile a model or open a qbin v2 bank in Inspect to pin it here.',
      size: 'sm',
      actions: Button({ label: 'Open Inspect', icon: 'inspect', size: 'sm', variant: 'secondary', onClick: () => options.navigate('inspect') }),
    });
  }
  const tone = bankTone(bank);
  const card = h(
    'div',
    { class: 'context-card' },
    h(
      'div',
      { class: 'context-card__top' },
      h('span', { class: 'context-card__icon', 'aria-hidden': 'true' }, icon('layers', { size: 18 })),
      h(
        'div',
        { class: 'context-card__heading' },
        h('p', { class: 'context-card__name' }, bank.name),
        bank.path ? h('p', { class: 'context-card__path qw-mono', title: bank.path }, truncateMiddle(bank.path, 38)) : null,
      ),
      h('span', { class: 'context-card__status' }, StatusDot({ tone, label: bankStatusLabel(bank) })),
    ),
    h(
      'div',
      { class: 'context-stats' },
      stat('Tensors', formatInteger(bank.tensorCount)),
      stat('Nodes', formatInteger(bank.nodeCount)),
      stat('Size', formatBytes(bank.sizeBytes)),
    ),
    bank.detail ? h('p', { class: 'context-card__detail' }, bank.detail) : null,
    Button({ label: 'Inspect bank', icon: 'inspect', size: 'sm', variant: 'secondary', block: true, onClick: () => options.navigate('inspect') }),
  );
  return card;
}

function renderSpec(state: Readonly<AppState>, options: DefaultContextPanelOptions): HTMLElement {
  const spec = state.modelSpec;
  if (!spec) {
    return EmptyState({
      icon: 'file',
      title: 'No model spec attached',
      description: 'Write or load a declarative model spec in the compiler bridge.',
      size: 'sm',
      actions: Button({ label: 'Open Compiler', icon: 'compiler', size: 'sm', variant: 'secondary', onClick: () => options.navigate('compiler') }),
    });
  }
  const metaParts = [spec.target, spec.source].filter((value): value is string => typeof value === 'string' && value.length > 0);
  return h(
    'div',
    { class: 'context-card' },
    h(
      'div',
      { class: 'context-card__top' },
      h('span', { class: 'context-card__icon', 'aria-hidden': 'true' }, icon('file', { size: 18 })),
      h(
        'div',
        { class: 'context-card__heading' },
        h('p', { class: 'context-card__name' }, spec.name),
        spec.path ? h('p', { class: 'context-card__path qw-mono', title: spec.path }, truncateMiddle(spec.path, 38)) : null,
      ),
      spec.dirty ? Badge({ label: 'unsaved', tone: 'warning' }) : Badge({ label: 'synced', tone: 'success' }),
    ),
    spec.summary ? h('p', { class: 'context-card__detail' }, spec.summary) : null,
    metaParts.length > 0 || spec.updatedAt
      ? h(
          'div',
          { class: 'context-card__meta' },
          metaParts.length > 0 ? h('span', {}, metaParts.join(' · ')) : null,
          spec.updatedAt ? h('span', {}, `Updated ${formatRelativeTime(spec.updatedAt)}`) : null,
        )
      : null,
    Button({ label: 'Open Compiler', icon: 'compiler', size: 'sm', variant: 'secondary', block: true, onClick: () => options.navigate('compiler') }),
  );
}

function renderCurrentView(options: DefaultContextPanelOptions): HTMLElement {
  const route = options.displayRouteId ? getRoute(options.displayRouteId) : undefined;
  if (!route) {
    return h('p', { class: 'context-empty-line' }, 'No Studio view is mounted for this path.');
  }
  return h(
    'div',
    { class: 'context-view' },
    h('span', { class: 'context-view__icon', 'aria-hidden': 'true' }, icon(route.icon, { size: 18 })),
    h('div', { class: 'context-view__copy' }, h('p', { class: 'context-view__label' }, route.label), h('p', { class: 'context-view__desc' }, route.description)),
    route.shortcut ? Kbd(`Alt ${route.shortcut}`) : null,
  );
}

function renderActivity(state: Readonly<AppState>): HTMLElement {
  const messages = state.statusMessages.slice(0, 4);
  if (messages.length === 0) return h('p', { class: 'context-empty-line' }, 'No activity yet. Compiler, trainer and inspector events will land here.');
  return h(
    'ul',
    { class: 'context-activity' },
    messages.map((message) =>
      h(
        'li',
        { class: 'context-activity__item' },
        StatusDot({ tone: message.tone }),
        h('div', { class: 'context-activity__body' }, h('p', { class: 'context-activity__text' }, message.text), h('span', { class: 'context-activity__time' }, formatClock(message.timestamp))),
      ),
    ),
  );
}

/** Render the default Session panel into `host` (clearing previous content). */
export function renderDefaultContextPanel(host: HTMLElement, options: DefaultContextPanelOptions): void {
  const state = options.state;
  const bankBadge = state.activeBank ? Badge({ label: state.activeBank.format ?? 'qbin v2', tone: 'accent' }) : null;
  const specBadge = state.modelSpec ? Badge({ label: 'spec', tone: 'neutral', icon: 'file' }) : null;

  host.replaceChildren(
    h(
      'div',
      { class: 'context-default' },
      section('Active bank', bankBadge, renderBank(state, options)),
      section('Model spec', specBadge, renderSpec(state, options)),
      section('Current view', null, renderCurrentView(options)),
      section('Recent activity', state.statusMessages.length > 0 ? Badge({ label: String(state.statusMessages.length), tone: 'neutral' }) : null, renderActivity(state)),
      h(
        'div',
        { class: 'context-hint' },
        Kbd(options.shortcut('K')),
        h('span', {}, 'opens the command palette from anywhere in the Studio.'),
      ),
    ),
  );
}

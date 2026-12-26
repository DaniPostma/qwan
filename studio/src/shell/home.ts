/**
 * Built-in Home view for QWAN Studio.
 * Zero external calls: architecture cards, pipeline board, quick links and a
 * live workspace snapshot derived from ShellContext state.
 */

import { setChildren, h, clear } from '../design/dom.js';
import { formatBytes, formatInteger, formatRelativeTime } from '../design/format.js';
import { icon, type IconName } from '../design/icons.js';
import { Badge, Button, Kbd, StatusDot } from '../design/primitives.js';
import type { ShellContext, ViewHandle } from './context.js';
import type { AppState } from './state.js';

interface ArchCardSpec {
  href: string;
  icon: IconName;
  kicker: string;
  title: string;
  description: string;
  tags: string[];
  shortcut: string;
  cta: string;
  feature?: boolean;
}

const ARCH_CARDS: ArchCardSpec[] = [
  {
    href: '#/inspect',
    icon: 'layers',
    kicker: 'Artifact · qbin v2',
    title: 'qbin v2 operator bank',
    description:
      'Open a compiled bank and audit its sections, ternary tensors, operator graphs, indexes and provenance from one inspector.',
    tags: ['sections', 'tensors', 'provenance'],
    shortcut: 'Alt 5',
    cta: 'Inspect a bank',
    feature: true,
  },
  {
    href: '#/compiler',
    icon: 'compiler',
    kicker: 'Declarative spec · compiler bridge',
    title: 'Model-spec compiler',
    description:
      'Author a declarative model spec, then lower it through the frontend, IR passes and backend into qbin v2 artifacts.',
    tags: ['frontend', 'IR passes', 'backend'],
    shortcut: 'Alt 3',
    cta: 'Open compiler',
  },
  {
    href: '#/graph',
    icon: 'graph',
    kicker: 'Architecture · neural graph',
    title: 'Neural graph editor',
    description:
      'Compose layers and operators on a structured canvas, validate shapes and inspect the lowered graph before compiling.',
    tags: ['layers', 'shape checks', 'lowering'],
    shortcut: 'Alt 2',
    cta: 'Edit model graph',
  },
  {
    href: '#/train',
    icon: 'train',
    kicker: 'Runs · telemetry',
    title: 'Training dashboard',
    description:
      'Launch training runs, follow loss and accuracy curves in real time, and compare checkpoints before exporting a bank.',
    tags: ['runs', 'metrics', 'checkpoints'],
    shortcut: 'Alt 4',
    cta: 'Watch training',
  },
];

const PIPELINE: Array<{ step: string; icon: IconName; title: string; detail: string; badge: string }> = [
  { step: '01', icon: 'file', title: 'Model spec', detail: 'Architecture + training intent in a declarative source.', badge: 'source' },
  { step: '02', icon: 'graph', title: 'Neural graph', detail: 'Typed layers, shapes and edges ready for lowering.', badge: 'IR' },
  { step: '03', icon: 'compiler', title: 'Compiler', detail: 'Frontend, passes and backend emit versioned artifacts.', badge: 'qbin v2' },
  { step: '04', icon: 'inspect', title: 'Train + inspect', detail: 'Telemetry, checkpoints, tensors and proof-carrying metadata.', badge: 'verify' },
];

function isMac(): boolean {
  return typeof navigator !== 'undefined' && /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent);
}

function modShortcut(key: string): string {
  return isMac() ? `⌘${key}` : `Ctrl ${key}`;
}

function createPipeline(): HTMLElement {
  return h(
    'ol',
    { class: 'home-pipeline', 'aria-label': 'QWAN Studio pipeline' },
    PIPELINE.map((item) =>
      h(
        'li',
        { class: 'home-pipeline__step' },
        h('span', { class: 'home-pipeline__num' }, item.step),
        h('span', { class: 'home-pipeline__icon', 'aria-hidden': 'true' }, icon(item.icon, { size: 18 })),
        h('span', { class: 'home-pipeline__copy' }, h('strong', { class: 'home-pipeline__title' }, item.title), h('small', { class: 'home-pipeline__detail' }, item.detail)),
        h('span', { class: 'home-pipeline__badge' }, item.badge),
      ),
    ),
  );
}

function createHero(ctx: ShellContext): HTMLElement {
  return h(
    'section',
    { class: 'home-hero', 'aria-labelledby': 'home-hero-title' },
    h(
      'div',
      { class: 'home-hero__copy' },
      h(
        'div',
        { class: 'home-hero__eyebrow' },
        h('span', { class: 'home-hero__signal', 'aria-hidden': 'true' }),
        h('span', {}, 'QWAN Studio'),
        h('span', { class: 'home-hero__sep', 'aria-hidden': 'true' }, '/'),
        h('span', { class: 'home-hero__eyebrow-muted' }, 'Neural lab'),
      ),
      h('h1', { class: 'home-hero__title', id: 'home-hero-title' }, 'From corpus to ', h('em', {}, 'certified'), ' operator bank.'),
      h(
        'p',
        { class: 'home-hero__lede' },
        'One local workspace for the QWAN pipeline: shape the neural graph, compile a declarative model spec, watch training, and audit every tensor in a qbin v2 bank.',
      ),
      h(
        'div',
        { class: 'home-hero__actions' },
        Button({
          label: 'Open Model Graph',
          icon: 'graph',
          iconAfter: 'arrow-right',
          variant: 'primary',
          size: 'lg',
          onClick: () => ctx.navigate('graph'),
        }),
        Button({
          label: 'Compile a spec',
          icon: 'compiler',
          variant: 'secondary',
          size: 'lg',
          onClick: () => ctx.navigate('compiler'),
        }),
        Button({
          label: h('span', { class: 'home-hero__cmd-label' }, 'Quick actions', Kbd(modShortcut('K'))),
          icon: 'command',
          variant: 'ghost',
          size: 'lg',
          ariaLabel: `Quick actions (${modShortcut('K')})`,
          onClick: () => ctx.openCommandPalette(),
        }),
      ),
      h(
        'div',
        { class: 'home-hero__meta' },
        h('span', { class: 'home-hero__meta-item' }, StatusDot({ tone: 'live', label: 'Local session' })),
        h('span', { class: 'home-hero__meta-divider', 'aria-hidden': 'true' }),
        h('span', { class: 'home-hero__meta-item' }, icon('layers', { size: 14 }), 'qbin v2'),
        h('span', { class: 'home-hero__meta-item' }, icon('cpu', { size: 14 }), 'Zero-dependency studio'),
      ),
    ),
    h(
      'aside',
      { class: 'home-board', 'aria-label': 'Compilation pipeline overview' },
      h(
        'div',
        { class: 'home-board__header' },
        h('div', {}, h('p', { class: 'qw-eyebrow' }, 'Compilation pipeline'), h('h2', { class: 'home-board__title' }, 'Spec → graph → bank')),
        Badge({ label: 'local', tone: 'accent', dot: true, variant: 'soft' }),
      ),
      createPipeline(),
      h(
        'div',
        { class: 'home-board__footer' },
        h('div', { class: 'home-board__stat' }, h('span', { class: 'home-board__stat-label' }, 'Bank format'), h('strong', {}, 'qbin v2')),
        h('div', { class: 'home-board__stat' }, h('span', { class: 'home-board__stat-label' }, 'Tensors'), h('strong', {}, 'ternary')),
        h('div', { class: 'home-board__stat' }, h('span', { class: 'home-board__stat-label' }, 'Verification'), h('strong', {}, 'by construction')),
      ),
    ),
  );
}

function createArchCard(spec: ArchCardSpec): HTMLElement {
  return h(
    'a',
    {
      href: spec.href,
      class: `qw-card home-arch${spec.feature ? ' home-arch--feature' : ''}`,
      'aria-label': `${spec.title} — ${spec.cta}`,
    },
    h(
      'div',
      { class: 'home-arch__top' },
      h('span', { class: 'home-arch__icon', 'aria-hidden': 'true' }, icon(spec.icon, { size: 22 })),
      h('span', { class: 'home-arch__kbd' }, Kbd(spec.shortcut)),
    ),
    h('p', { class: 'home-arch__kicker' }, spec.kicker),
    h('h3', { class: 'home-arch__title' }, spec.title),
    h('p', { class: 'home-arch__desc' }, spec.description),
    h('div', { class: 'home-arch__tags' }, spec.tags.map((tag) => h('span', { class: 'home-arch__tag' }, tag))),
    h('span', { class: 'home-arch__cta' }, spec.cta, icon('arrow-up-right', { size: 15 })),
  );
}

function createArchitecture(): HTMLElement {
  return h(
    'section',
    { class: 'home-section', 'aria-labelledby': 'home-arch-title' },
    h(
      'div',
      { class: 'home-section__head' },
      h('div', {}, h('p', { class: 'qw-eyebrow' }, 'Architecture'), h('h2', { class: 'home-section__title', id: 'home-arch-title' }, 'Four surfaces, one operator bank.')),
      h('p', { class: 'home-section__hint' }, 'Each surface shares the same workspace state, theme and command palette.'),
    ),
    h('div', { class: 'home-arch-grid' }, ARCH_CARDS.map(createArchCard)),
  );
}

function createQuickLinks(ctx: ShellContext): HTMLElement {
  const links: Array<{ label: string; detail: string; icon: IconName; shortcut?: string; run: () => void; kbd?: string }> = [
    {
      label: 'Open command palette',
      detail: 'Jump to views, toggle panels, switch theme.',
      icon: 'command',
      kbd: modShortcut('K'),
      run: () => ctx.openCommandPalette(),
    },
    {
      label: 'Toggle lab theme',
      detail: 'Switch between the dark and light lab palettes.',
      icon: ctx.getState().theme === 'dark' ? 'sun' : 'moon',
      kbd: isMac() ? '⌘⇧L' : 'Ctrl Shift L',
      run: () => ctx.toggleTheme(),
    },
    {
      label: 'Inspect a qbin v2 bank',
      detail: 'Sections, tensors, operator graphs and provenance.',
      icon: 'inspect',
      kbd: 'Alt 5',
      run: () => ctx.navigate('inspect'),
    },
    {
      label: 'Open the compiler bridge',
      detail: 'Write a declarative spec and lower it.',
      icon: 'compiler',
      kbd: 'Alt 3',
      run: () => ctx.navigate('compiler'),
    },
  ];
  return h(
    'section',
    { class: 'qw-card home-links', 'aria-labelledby': 'home-links-title' },
    h('div', { class: 'home-links__head' }, h('p', { class: 'qw-eyebrow' }, 'Quick links'), h('h2', { class: 'home-links__title', id: 'home-links-title' }, 'Start from anywhere')),
    h(
      'div',
      { class: 'home-links__list' },
      links.map((link) =>
        h(
          'button',
          { type: 'button', class: 'home-link', onClick: link.run },
          h('span', { class: 'home-link__icon', 'aria-hidden': 'true' }, icon(link.icon, { size: 17 })),
          h('span', { class: 'home-link__copy' }, h('span', { class: 'home-link__label' }, link.label), h('span', { class: 'home-link__detail' }, link.detail)),
          link.kbd ? Kbd(link.kbd) : null,
          h('span', { class: 'home-link__arrow', 'aria-hidden': 'true' }, icon('chevron-right', { size: 15 })),
        ),
      ),
    ),
  );
}

function snapshotRow(label: string, value: Node | string, meta?: string): HTMLElement {
  return h(
    'div',
    { class: 'home-snapshot__row' },
    h('span', { class: 'home-snapshot__label' }, label),
    h('span', { class: 'home-snapshot__value' }, value),
    meta ? h('span', { class: 'home-snapshot__meta' }, meta) : null,
  );
}

function renderSnapshot(host: HTMLElement, state: Readonly<AppState>): void {
  clear(host);
  const bank = state.activeBank;
  const spec = state.modelSpec;
  const latest = state.statusMessages[0];
  host.appendChild(
    snapshotRow(
      'Active bank',
      bank ? h('span', { class: 'home-snapshot__strong' }, bank.name) : h('span', { class: 'home-snapshot__empty' }, 'No bank loaded'),
      bank ? [bank.format ?? 'qbin v2', bank.tensorCount !== undefined ? `${formatInteger(bank.tensorCount)} tensors` : '', bank.sizeBytes !== undefined ? formatBytes(bank.sizeBytes) : ''].filter(Boolean).join(' · ') : 'Set from Inspect',
    ),
  );
  host.appendChild(
    snapshotRow(
      'Model spec',
      spec ? h('span', { class: 'home-snapshot__strong' }, spec.name) : h('span', { class: 'home-snapshot__empty' }, 'No spec attached'),
      spec ? (spec.updatedAt ? formatRelativeTime(spec.updatedAt) : (spec.target ?? spec.source ?? 'Declarative')) : 'Open Compiler to attach one',
    ),
  );
  host.appendChild(
    snapshotRow('Theme', h('span', { class: 'home-snapshot__strong' }, state.theme === 'dark' ? 'Dark lab' : 'Light lab'), 'Persisted locally'),
  );
  host.appendChild(
    snapshotRow(
      'Last status',
      latest ? h('span', { class: 'home-snapshot__strong' }, latest.text) : h('span', { class: 'home-snapshot__empty' }, 'Idle'),
      latest ? `${latest.tone} · ${formatRelativeTime(latest.timestamp)}` : 'No activity yet',
    ),
  );
}

function createSnapshot(ctx: ShellContext): { element: HTMLElement; body: HTMLElement } {
  const body = h('div', { class: 'home-snapshot__body', 'aria-live': 'polite' });
  const element = h(
    'section',
    { class: 'qw-card home-snapshot', 'aria-labelledby': 'home-snapshot-title' },
    h(
      'div',
      { class: 'home-snapshot__head' },
      h('div', {}, h('p', { class: 'qw-eyebrow' }, 'Workspace'), h('h2', { class: 'home-snapshot__title', id: 'home-snapshot-title' }, 'Live session')),
      Badge({ label: 'local', tone: 'neutral', icon: 'cpu' }),
    ),
    body,
  );
  renderSnapshot(body, ctx.getState());
  return { element, body };
}

export function mountHomeView(root: HTMLElement, ctx: ShellContext): ViewHandle {
  root.classList.add('home-view');
  const snapshot = createSnapshot(ctx);
  root.appendChild(
    h(
      'div',
      { class: 'home' },
      createHero(ctx),
      createArchitecture(),
      h('div', { class: 'home-lower' }, createQuickLinks(ctx), snapshot.element),
    ),
  );

  const unsubscribe = ctx.subscribe((state) => {
    renderSnapshot(snapshot.body, state);
  });

  return {
    unmount(): void {
      unsubscribe();
      setChildren(root);
    },
  };
}

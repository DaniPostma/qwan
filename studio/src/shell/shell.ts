/**
 * QWAN Studio application shell.
 *
 * Composes the top bar, collapsible navigation, routed content outlet,
 * right context panel, status bar, toasts, command palette, keyboard
 * shortcuts and the shared ShellContext handed to every view.
 */

import { clear, h, isEditableTarget, setChildren } from '../design/dom.js';
import { formatBytes, formatClock, formatInteger } from '../design/format.js';
import { icon } from '../design/icons.js';
import {
  Button,
  EmptyState,
  IconButton,
  Kbd,
  Modal,
  Toast,
  Tooltip,
  type ModalHandle,
  type ToastHandle,
  type TooltipHandle,
} from '../design/primitives.js';
import { applyThemeAttribute, type ThemeName, type Tone } from '../design/tokens.js';
import type {
  CommandDefinition,
  ContextPanelContent,
  NavigateOptions,
  NotifyOptions,
  ShellContext,
} from './context.js';
import { renderDefaultContextPanel } from './context-panel.js';
import { CommandPalette } from './palette.js';
import {
  getRoute,
  HashRouter,
  ROUTES,
  ROUTE_GROUPS,
  routeHref,
  type RouteDefinition,
} from './router.js';
import {
  appendStatusMessage,
  createStatusMessage,
  EventBus,
  StateStore,
  type AppState,
  type BankInfo,
  type CommandRunSource,
  type ModelSpecInfo,
  type RouteId,
  type ShellEventMap,
  type StatusMessage,
} from './state.js';

const NAV_HINTS: Record<RouteId, string> = {
  home: 'Workspace overview',
  graph: 'Neural graph editor',
  compiler: 'Model-spec bridge',
  train: 'Runs & telemetry',
  inspect: 'qbin + tensors',
};

const MAX_TOASTS = 4;

function isMacPlatform(): boolean {
  if (typeof navigator === 'undefined') return false;
  return /Mac|iPhone|iPad|iPod/.test(navigator.platform || navigator.userAgent);
}

function allStateKeys(): Array<keyof AppState> {
  return ['theme', 'activeBank', 'modelSpec', 'sidebarCollapsed', 'rightPanelOpen', 'statusMessages'];
}

function errorMessage(error: unknown): string {
  return error instanceof Error ? error.message : String(error);
}

export interface ShellInstance {
  readonly element: HTMLElement;
  readonly ctx: ShellContext;
  readonly state: StateStore;
  readonly events: EventBus<ShellEventMap>;
  readonly router: HashRouter;
  navigate(target: string | RouteId, options?: NavigateOptions): void;
  destroy(): void;
}

class ShellController {
  private readonly root: HTMLElement;
  private readonly store: StateStore;
  private readonly events = new EventBus<ShellEventMap>();
  private readonly ctx: ShellContext;
  private readonly globalCommands: CommandDefinition[];
  private readonly palette: CommandPalette;
  private readonly unsubscribe: () => void;
  private readonly router: HashRouter;
  private readonly isMac = isMacPlatform();

  element!: HTMLElement;
  private outlet!: HTMLElement;
  private mainEl!: HTMLElement;
  private bankPill!: HTMLButtonElement;
  private panelToggle!: HTMLButtonElement;
  private themeButton!: HTMLButtonElement;
  private themeTip!: TooltipHandle;
  private sidebarCollapseButton!: HTMLButtonElement;
  private sidebarCollapseIcon!: HTMLElement;
  private sidebarCollapseLabel!: HTMLElement;
  private sidebarTip!: TooltipHandle;
  private menuButton!: HTMLButtonElement;
  private scrim!: HTMLElement;
  private contextAside!: HTMLElement;
  private contextIcon!: HTMLElement;
  private contextEyebrow!: HTMLElement;
  private contextTitle!: HTMLElement;
  private contextSubtitle!: HTMLElement;
  private contextActions!: HTMLElement;
  private contextBody!: HTMLElement;
  private statusDot!: HTMLElement;
  private statusText!: HTMLElement;
  private statusTime!: HTMLElement;
  private statusRoute!: HTMLElement;
  private toastRegion!: HTMLElement;
  private readonly navLinks = new Map<RouteId, HTMLAnchorElement>();
  private readonly navTooltips: TooltipHandle[] = [];

  private customPanel: ContextPanelContent | null = null;
  private contextCleanup: (() => void) | null = null;
  private shortcutsModal: ModalHandle | null = null;
  private toasts: Array<{ dismiss: () => void }> = [];
  private mobileNavOpen = false;
  private lastTheme: ThemeName | null = null;
  private lastBank: BankInfo | null = null;
  private lastSpec: ModelSpecInfo | null = null;
  private pageTitleOverride: string | null = null;
  private activeRouteId: RouteId = 'home';
  private displayRouteId: RouteId | null = 'home';
  private documentRouteLabel = 'Home';
  private destroyed = false;

  constructor(root: HTMLElement) {
    this.root = root;
    this.store = new StateStore();
    this.ctx = this.createContext();
    this.buildDom();

    this.globalCommands = this.createGlobalCommands();
    this.palette = new CommandPalette({
      ctx: this.ctx,
      getCommands: () => [...this.globalCommands, ...this.viewCommands.values()],
      onRun: (command) => this.runCommand(command, 'palette'),
    });

    const initial = this.store.getState();
    this.lastBank = initial.activeBank;
    this.lastSpec = initial.modelSpec;
    this.applyState(initial, allStateKeys(), true);

    this.unsubscribe = this.store.subscribe((state, changed) => this.onStateChanged(state, changed));

    this.router = new HashRouter({
      outlet: this.outlet,
      ctx: this.ctx,
      onRouteStart: (route, path) => this.handleRouteStart(route, path),
      onRouteReady: (route) => this.handleRouteReady(route),
      onRouteError: (route, path, error) => this.handleRouteError(route, path, error),
    });

    window.addEventListener('keydown', this.handleKeyDown);
    window.addEventListener('resize', this.handleResize);

    this.root.replaceChildren(this.element);
    void this.router.start();
  }

  private readonly viewCommands = new Map<string, CommandDefinition>();

  /* ---------------------------------------------------------------- */
  /* Context                                                           */
  /* ---------------------------------------------------------------- */

  private createContext(): ShellContext {
    const controller = this;
    return {
      get route(): RouteId {
        return controller.activeRouteId;
      },
      events: this.events,
      state: this.store,
      getState: () => this.store.getState(),
      setState: (patch) => this.store.setState(patch),
      subscribe: (listener) => this.store.subscribe(listener),
      navigate: (target, options) => this.navigate(target, options),
      setTheme: (theme) => this.setTheme(theme),
      toggleTheme: () => this.toggleTheme(),
      setStatus: (text, tone) => this.recordStatus(text, tone),
      notify: (text, options) => this.notify(text, options),
      toast: (text, options) => {
        this.showToast(text, options);
      },
      openCommandPalette: (prefill) => this.openPalette(prefill),
      registerCommand: (command) => this.registerCommand(command),
      setRightPanel: (content) => this.setRightPanel(content),
      toggleRightPanel: (force) => this.toggleRightPanel(force),
      setPageTitle: (title) => this.setPageTitle(title),
    };
  }

  /* ---------------------------------------------------------------- */
  /* DOM construction                                                  */
  /* ---------------------------------------------------------------- */

  private buildDom(): void {
    const skip = h('button', { type: 'button', class: 'app-skip', onClick: () => this.mainEl?.focus() }, 'Skip to main content');

    const brandMark = h('span', { class: 'brand-mark', 'aria-hidden': 'true' }, icon('layers', { size: 18, strokeWidth: 2 }));
    const brand = h(
      'a',
      { class: 'brand', href: routeHref('home'), 'aria-label': 'QWAN Studio — Home' },
      brandMark,
      h('span', { class: 'brand__text' }, h('span', { class: 'brand__name' }, 'QWAN'), h('span', { class: 'brand__sub' }, 'Studio')),
      h('span', { class: 'brand__ver' }, 'v2'),
    );

    const menuButton = h(
      'button',
      {
        type: 'button',
        class: 'qw-icon-btn qw-icon-btn--ghost qw-icon-btn--md topbar__menu',
        'aria-label': 'Open navigation',
        'aria-expanded': 'false',
        'aria-controls': 'qw-sidebar',
      },
      icon('menu', { size: 19 }),
    ) as HTMLButtonElement;
    menuButton.addEventListener('click', () => this.toggleMobileNav());
    this.menuButton = menuButton;

    const bankPill = h('button', {
      type: 'button',
      class: 'bank-pill',
      'aria-label': 'Active bank details',
      'aria-controls': 'qw-context',
      onClick: () => this.openBankDetails(),
    }) as HTMLButtonElement;
    this.bankPill = bankPill;

    const cmdTrigger = h(
      'button',
      {
        type: 'button',
        class: 'topbar__cmd',
        'aria-label': `Open command palette (${this.shortcut('K')})`,
        'aria-keyshortcuts': 'Meta+K Control+K',
        onClick: () => this.openPalette(),
      },
      h('span', { class: 'topbar__cmd-icon', 'aria-hidden': 'true' }, icon('search', { size: 16 })),
      h('span', { class: 'topbar__cmd-text' }, 'Jump to…'),
      Kbd(this.shortcut('K'), 'topbar__cmd-kbd'),
    );

    const panelToggle = IconButton({
      icon: 'panel-right',
      label: 'Toggle context panel',
      variant: 'ghost',
      size: 'md',
      pressed: this.store.getState().rightPanelOpen,
      tooltip: `Toggle context panel (${this.shortcut('.')})`,
      tooltipPlacement: 'bottom',
      className: 'topbar__panel-toggle',
      onClick: () => this.toggleRightPanel(),
    });
    this.panelToggle = panelToggle;

    const themeButton = h('button', {
      type: 'button',
      class: 'qw-icon-btn qw-icon-btn--ghost qw-icon-btn--md topbar__theme',
    }) as HTMLButtonElement;
    themeButton.addEventListener('click', () => this.toggleTheme());
    this.themeButton = themeButton;
    this.themeTip = Tooltip(themeButton, { content: 'Toggle theme', placement: 'bottom' });

    const topbar = h(
      'header',
      { class: 'app-topbar' },
      h('div', { class: 'topbar__left' }, menuButton, brand),
      h('div', { class: 'topbar__context' }, bankPill),
      h('div', { class: 'topbar__actions' }, cmdTrigger, h('span', { class: 'topbar__divider', 'aria-hidden': 'true' }), panelToggle, themeButton),
    );

    // Sidebar ------------------------------------------------------
    const sidebarScroll = h('div', { class: 'sidebar__scroll' });
    for (const group of ROUTE_GROUPS) {
      const groupEl = h('div', { class: 'sidebar__group' }, h('p', { class: 'sidebar__eyebrow' }, group.label));
      const list = h('ul', { class: 'nav-list' });
      for (const route of group.routes) {
        const hint = NAV_HINTS[route.id];
        const link = h(
          'a',
          {
            class: 'nav-link',
            href: route.path,
            'data-route': route.id,
            'aria-label': `${route.label} — ${hint}`,
            'aria-current': 'false',
          },
          h('span', { class: 'nav-link__icon', 'aria-hidden': 'true' }, icon(route.icon, { size: 19 })),
          h(
            'span',
            { class: 'nav-link__body' },
            h('span', { class: 'nav-link__label' }, route.label),
            h('span', { class: 'nav-link__desc' }, hint),
          ),
          h('span', { class: 'nav-link__shortcut', 'aria-hidden': 'true' }, `Alt ${route.shortcut ?? ''}`),
        ) as HTMLAnchorElement;
        link.addEventListener('click', () => this.closeMobileNav());
        this.navLinks.set(route.id, link);
        this.navTooltips.push(
          Tooltip(link, {
            content: `${route.label} — ${hint}`,
            placement: 'right',
            enabled: () => this.store.getState().sidebarCollapsed && window.innerWidth > 820,
          }),
        );
        list.appendChild(h('li', null, link));
      }
      groupEl.appendChild(list);
      sidebarScroll.appendChild(groupEl);
    }

    const collapseIcon = h('span', { class: 'sidebar__collapse-icon', 'aria-hidden': 'true' }, icon('chevron-left', { size: 16 }));
    const collapseLabel = h('span', { class: 'sidebar__collapse-label' }, 'Collapse sidebar');
    const collapseButton = h(
      'button',
      { type: 'button', class: 'sidebar__collapse', 'aria-label': 'Collapse sidebar', 'aria-expanded': 'true' },
      collapseIcon,
      collapseLabel,
      Kbd(this.shortcut('B'), 'sidebar__collapse-kbd'),
    ) as HTMLButtonElement;
    collapseButton.addEventListener('click', () => this.toggleSidebar());
    this.sidebarCollapseButton = collapseButton;
    this.sidebarCollapseIcon = collapseIcon;
    this.sidebarCollapseLabel = collapseLabel;
    this.sidebarTip = Tooltip(collapseButton, {
      content: 'Expand sidebar',
      placement: 'right',
      enabled: () => this.store.getState().sidebarCollapsed && window.innerWidth > 820,
    });

    const sidebar = h(
      'nav',
      { class: 'app-sidebar', id: 'qw-sidebar', 'aria-label': 'Primary navigation' },
      sidebarScroll,
      h('div', { class: 'sidebar__footer' }, collapseButton),
    );

    // Main outlet --------------------------------------------------
    const outlet = h('div', { class: 'app-outlet', id: 'qw-outlet' });
    const mainEl = h('main', { class: 'app-main', id: 'qw-main', tabindex: -1 }, outlet);
    this.outlet = outlet;
    this.mainEl = mainEl;

    // Context panel ------------------------------------------------
    this.contextIcon = h('span', { class: 'context__icon', 'aria-hidden': 'true', hidden: true });
    this.contextEyebrow = h('p', { class: 'context__eyebrow' }, 'Context');
    this.contextTitle = h('h2', { class: 'context__title', id: 'qw-context-title' }, 'Session');
    this.contextSubtitle = h('p', { class: 'context__subtitle' }, 'Workspace at a glance');
    this.contextActions = h('div', { class: 'context__actions' });
    this.contextBody = h('div', { class: 'context__body', id: 'qw-context-body' });
    const contextClose = IconButton({
      icon: 'close',
      label: 'Close context panel',
      size: 'sm',
      variant: 'ghost',
      tooltip: false,
      className: 'context__close',
      onClick: () => this.toggleRightPanel(false),
    });
    this.contextAside = h(
      'aside',
      { class: 'app-context', id: 'qw-context', 'aria-labelledby': 'qw-context-title' },
      h(
        'header',
        { class: 'context__header' },
        this.contextIcon,
        h('div', { class: 'context__heading' }, this.contextEyebrow, this.contextTitle, this.contextSubtitle),
        h('div', { class: 'context__tools' }, this.contextActions, contextClose),
      ),
      this.contextBody,
    );

    const appBody = h('div', { class: 'app-body' }, sidebar, mainEl, this.contextAside);

    // Status bar ---------------------------------------------------
    this.statusDot = h('span', { class: 'statusbar__dot' });
    this.statusText = h('span', { class: 'statusbar__text', id: 'qw-status-text', 'aria-live': 'polite' }, 'Ready');
    this.statusTime = h('span', { class: 'statusbar__time' });
    this.statusRoute = h('span', { class: 'statusbar__item statusbar__route' });
    const statusbar = h(
      'footer',
      { class: 'app-statusbar' },
      h('div', { class: 'statusbar__left' }, this.statusDot, this.statusText, this.statusTime),
      h(
        'div',
        { class: 'statusbar__right' },
        this.statusRoute,
        h('span', { class: 'statusbar__sep', 'aria-hidden': 'true' }),
        h('span', { class: 'statusbar__item statusbar__item--format' }, icon('layers', { size: 12 }), 'qbin v2'),
        h('span', { class: 'statusbar__sep', 'aria-hidden': 'true' }),
        h('span', { class: 'statusbar__item statusbar__item--local' }, icon('cpu', { size: 12 }), 'Local'),
      ),
    );

    this.scrim = h('div', { class: 'app-scrim', 'aria-hidden': 'true' });
    this.scrim.addEventListener('click', () => this.closeMobileNav());

    this.toastRegion = h('div', { class: 'toast-region', id: 'qw-toasts', role: 'region', 'aria-label': 'Notifications' });

    this.element = h(
      'div',
      {
        class: 'app-shell',
        'data-sidebar': 'expanded',
        'data-panel': 'open',
        'data-mobile-nav': 'closed',
        'data-route': 'home',
      },
      skip,
      topbar,
      appBody,
      statusbar,
      this.scrim,
      this.toastRegion,
    );
  }

  /* ---------------------------------------------------------------- */
  /* Shortcut labels                                                   */
  /* ---------------------------------------------------------------- */

  private shortcut(key: string): string {
    return this.isMac ? `⌘${key}` : `Ctrl+${key}`;
  }

  private themeShortcut(): string {
    return this.isMac ? '⌘⇧L' : 'Ctrl+Shift+L';
  }

  /* ---------------------------------------------------------------- */
  /* State application                                                 */
  /* ---------------------------------------------------------------- */

  private onStateChanged(state: Readonly<AppState>, changed: ReadonlyArray<keyof AppState>): void {
    this.applyState(state, changed, false);
  }

  private applyState(state: Readonly<AppState>, changed: ReadonlyArray<keyof AppState>, initial: boolean): void {
    const has = (key: keyof AppState): boolean => initial || changed.includes(key);

    if (has('theme')) this.applyTheme(state.theme, initial);

    if (!initial && changed.includes('activeBank') && this.lastBank !== state.activeBank) {
      this.events.emit('bank:change', { bank: state.activeBank });
    }
    this.lastBank = state.activeBank;

    if (!initial && changed.includes('modelSpec') && this.lastSpec !== state.modelSpec) {
      this.events.emit('model-spec:change', { spec: state.modelSpec });
    }
    this.lastSpec = state.modelSpec;

    if (has('activeBank')) this.updateBankPill(state.activeBank);
    if (has('sidebarCollapsed')) this.applySidebar(state.sidebarCollapsed);

    if (has('rightPanelOpen')) {
      this.applyPanel(state.rightPanelOpen);
      if (!initial) {
        this.events.emit('panel:change', { open: state.rightPanelOpen, custom: this.customPanel !== null });
      }
    }

    if (has('statusMessages')) this.updateStatusBar(state);

    const panelDataChanged = changed.includes('activeBank') || changed.includes('modelSpec') || changed.includes('statusMessages');
    const customIsStatic = this.customPanel !== null && typeof this.customPanel.content !== 'function';
    if (initial || changed.includes('rightPanelOpen') || (panelDataChanged && !customIsStatic)) {
      this.renderContextPanel(state);
    }

    if (!initial) this.events.emit('state:change', { state, changed });
  }

  private applyTheme(theme: ThemeName, initial: boolean): void {
    applyThemeAttribute(theme);
    this.updateThemeButton(theme);
    if (!initial && this.lastTheme !== null && this.lastTheme !== theme) {
      this.events.emit('theme:change', { theme });
    }
    this.lastTheme = theme;
  }

  private updateThemeButton(theme: ThemeName): void {
    const dark = theme !== 'light';
    const label = dark ? 'Switch to light theme' : 'Switch to dark theme';
    setChildren(this.themeButton, icon(dark ? 'sun' : 'moon', { size: 18 }));
    this.themeButton.setAttribute('aria-label', label);
    this.themeButton.setAttribute('aria-pressed', dark ? 'false' : 'true');
    this.themeTip.setContent(`${label} (${this.themeShortcut()})`);
  }

  private updateBankPill(bank: BankInfo | null): void {
    if (bank) {
      const meta: string[] = [];
      if (bank.format) meta.push(bank.format);
      if (typeof bank.tensorCount === 'number') meta.push(`${formatInteger(bank.tensorCount)} tensors`);
      if (typeof bank.sizeBytes === 'number') meta.push(formatBytes(bank.sizeBytes));
      if (meta.length === 0) meta.push(bank.status ?? 'ready');
      setChildren(
        this.bankPill,
        h('span', { class: 'bank-pill__icon', 'aria-hidden': 'true' }, icon('layers', { size: 16 })),
        h(
          'span',
          { class: 'bank-pill__text' },
          h('span', { class: 'bank-pill__name' }, bank.name),
          h('span', { class: 'bank-pill__meta' }, meta.join(' · ')),
        ),
        h('span', { class: 'bank-pill__chevron', 'aria-hidden': 'true' }, icon('chevron-right', { size: 15 })),
      );
      this.bankPill.classList.remove('is-empty');
      this.bankPill.setAttribute('aria-label', `Active bank: ${bank.name}. Open details`);
    } else {
      setChildren(
        this.bankPill,
        h('span', { class: 'bank-pill__icon', 'aria-hidden': 'true' }, icon('layers', { size: 16 })),
        h(
          'span',
          { class: 'bank-pill__text' },
          h('span', { class: 'bank-pill__name' }, 'No active bank'),
          h('span', { class: 'bank-pill__meta' }, 'Open Inspect to load one'),
        ),
        h('span', { class: 'bank-pill__chevron', 'aria-hidden': 'true' }, icon('chevron-right', { size: 15 })),
      );
      this.bankPill.classList.add('is-empty');
      this.bankPill.setAttribute('aria-label', 'No active bank. Open details');
    }
  }

  private applySidebar(collapsed: boolean): void {
    this.element.dataset.sidebar = collapsed ? 'collapsed' : 'expanded';
    const label = collapsed ? 'Expand sidebar' : 'Collapse sidebar';
    this.sidebarCollapseButton.setAttribute('aria-label', label);
    this.sidebarCollapseButton.setAttribute('aria-expanded', collapsed ? 'false' : 'true');
    this.sidebarCollapseIcon.replaceChildren(icon(collapsed ? 'chevron-right' : 'chevron-left', { size: 16 }));
    this.sidebarCollapseLabel.textContent = label;
    this.sidebarTip.setContent(label);
  }

  private applyPanel(open: boolean): void {
    this.element.dataset.panel = open ? 'open' : 'closed';
    this.contextAside.toggleAttribute('inert', !open);
    this.contextAside.setAttribute('aria-hidden', open ? 'false' : 'true');
    this.panelToggle.setAttribute('aria-pressed', open ? 'true' : 'false');
    this.panelToggle.classList.toggle('is-active', open);
  }

  private updateStatusBar(state: Readonly<AppState>): void {
    const latest = state.statusMessages[0];
    const tone: Tone = latest ? latest.tone : 'success';
    this.statusDot.className = `statusbar__dot statusbar__dot--${tone}`;
    this.statusDot.setAttribute('data-tone', tone);
    const text = latest ? latest.text : 'Ready';
    this.statusText.textContent = text;
    this.statusText.title = text;
    this.statusTime.textContent = latest ? formatClock(latest.timestamp) : '';
    this.statusTime.hidden = !latest;
  }

  /* ---------------------------------------------------------------- */
  /* Navigation & commands                                             */
  /* ---------------------------------------------------------------- */

  private navigate(target: string | RouteId, options?: NavigateOptions): void {
    if (this.destroyed) return;
    this.router.navigate(String(target), options);
  }

  private setTheme(theme: ThemeName): void {
    this.store.setState({ theme });
  }

  private toggleTheme(): void {
    const next: ThemeName = this.store.getState().theme === 'dark' ? 'light' : 'dark';
    this.setTheme(next);
  }

  private toggleSidebar(force?: boolean): void {
    const state = this.store.getState();
    const next = typeof force === 'boolean' ? force : !state.sidebarCollapsed;
    if (next === state.sidebarCollapsed) return;
    this.store.setState({ sidebarCollapsed: next });
  }

  private toggleRightPanel(force?: boolean): void {
    const state = this.store.getState();
    const next = typeof force === 'boolean' ? force : !state.rightPanelOpen;
    if (next === state.rightPanelOpen) return;
    this.store.setState({ rightPanelOpen: next });
  }

  private openBankDetails(): void {
    this.customPanel = null;
    this.disposeContextCleanup();
    const wasOpen = this.store.getState().rightPanelOpen;
    if (!wasOpen) {
      this.store.setState({ rightPanelOpen: true });
    } else {
      this.renderContextPanel();
      this.events.emit('panel:change', { open: true, custom: false });
    }
    this.contextBody.scrollTop = 0;
  }

  private openPalette(prefill?: string): void {
    if (this.destroyed) return;
    this.palette.open(prefill ?? '');
  }

  private registerCommand(command: CommandDefinition): () => void {
    if (!command || typeof command.id !== 'string' || command.id.length === 0) return () => {};
    this.viewCommands.set(command.id, command);
    this.events.emit('command:register', { id: command.id });
    return () => {
      if (this.viewCommands.get(command.id) === command) this.viewCommands.delete(command.id);
    };
  }

  private clearViewCommands(): void {
    this.viewCommands.clear();
  }

  private runCommand(command: CommandDefinition, source: CommandRunSource): void {
    if (this.destroyed) return;
    this.events.emit('command:run', { id: command.id, source });
    const reportFailure = (error: unknown): void => {
      console.error(`[QWAN Studio] command "${command.id}" failed`, error);
      this.notify(`Command failed: ${errorMessage(error)}`, {
        tone: 'danger',
        title: command.title,
      });
    };
    try {
      const result = command.run(this.ctx);
      if (result instanceof Promise) void result.catch(reportFailure);
    } catch (error) {
      reportFailure(error);
    }
  }

  private createGlobalCommands(): CommandDefinition[] {
    const commands: CommandDefinition[] = ROUTES.map((route) => ({
      id: `nav.${route.id}`,
      title: `Go to ${route.label}`,
      subtitle: route.description,
      icon: route.icon,
      category: 'Navigate',
      keywords: [route.id, 'open', 'view', route.label, route.group],
      shortcut: route.shortcut ? `Alt ${route.shortcut}` : undefined,
      run: (ctx) => ctx.navigate(route.id),
    }));
    commands.push(
      {
        id: 'appearance.theme',
        title: this.store.getState().theme === 'dark' ? 'Switch to light theme' : 'Switch to dark theme',
        subtitle: 'Toggle between the dark and light lab palettes',
        icon: this.store.getState().theme === 'dark' ? 'sun' : 'moon',
        category: 'Appearance',
        keywords: ['theme', 'dark', 'light', 'appearance', 'color'],
        shortcut: this.themeShortcut(),
        run: (ctx) => ctx.toggleTheme(),
      },
      {
        id: 'view.sidebar',
        title: 'Toggle sidebar',
        subtitle: 'Collapse or expand the primary navigation',
        icon: 'panel-left',
        category: 'Workspace',
        keywords: ['sidebar', 'navigation', 'collapse', 'expand', 'panel'],
        shortcut: this.shortcut('B'),
        run: () => this.toggleSidebar(),
      },
      {
        id: 'view.context',
        title: 'Toggle context panel',
        subtitle: 'Show or hide the right-hand Session panel',
        icon: 'panel-right',
        category: 'Workspace',
        keywords: ['context', 'panel', 'inspector', 'session', 'right'],
        shortcut: this.shortcut('.'),
        run: (ctx) => ctx.toggleRightPanel(),
      },
      {
        id: 'workspace.bank',
        title: 'Open active bank details',
        subtitle: 'Show the default Session panel with bank and spec',
        icon: 'layers',
        category: 'Workspace',
        keywords: ['bank', 'qbin', 'session', 'details', 'context'],
        run: (ctx) => {
          this.openBankDetails();
          void ctx;
        },
      },
      {
        id: 'help.shortcuts',
        title: 'Keyboard shortcuts',
        subtitle: 'Browse every Studio keyboard shortcut',
        icon: 'command',
        category: 'Help',
        keywords: ['keyboard', 'shortcuts', 'keys', 'help', 'hotkeys'],
        shortcut: '?',
        run: () => this.openShortcuts(),
      },
    );
    return commands;
  }

  private openShortcuts(): void {
    if (this.shortcutsModal?.isOpen()) return;
    const mod = this.isMac ? '⌘' : 'Ctrl';
    const shift = this.isMac ? '⇧' : 'Shift';
    const groups: Array<{ title: string; items: Array<{ label: string; keys: string[] }> }> = [
      {
        title: 'Navigate',
        items: [
          { label: 'Home', keys: ['Alt', '1'] },
          { label: 'Model Graph', keys: ['Alt', '2'] },
          { label: 'Compiler', keys: ['Alt', '3'] },
          { label: 'Training', keys: ['Alt', '4'] },
          { label: 'Inspect', keys: ['Alt', '5'] },
        ],
      },
      {
        title: 'Workspace',
        items: [
          { label: 'Open command palette', keys: [mod, 'K'] },
          { label: 'Toggle sidebar', keys: [mod, 'B'] },
          { label: 'Toggle context panel', keys: [mod, '.'] },
          { label: 'Toggle light / dark theme', keys: [mod, shift, 'L'] },
          { label: 'Keyboard shortcuts', keys: ['?'] },
        ],
      },
      {
        title: 'Dialogs',
        items: [{ label: 'Close palette, dialog or mobile navigation', keys: ['Esc'] }],
      },
    ];

    const content = h(
      'div',
      { class: 'qw-shortcuts' },
      groups.map((group) =>
        h(
          'section',
          { class: 'shortcuts-group' },
          h('h3', { class: 'shortcuts-group__title' }, group.title),
          h(
            'ul',
            { class: 'shortcuts-list' },
            group.items.map((item) =>
              h(
                'li',
                { class: 'shortcut-row' },
                h('span', { class: 'shortcut-row__label' }, item.label),
                h('span', { class: 'shortcut-row__keys' }, item.keys.map((key) => Kbd(key))),
              ),
            ),
          ),
        ),
      ),
    );

    let modal: ModalHandle | null = null;
    modal = Modal({
      title: 'Keyboard shortcuts',
      subtitle: 'Move around QWAN Studio without leaving the keyboard.',
      size: 'lg',
      className: 'qw-shortcuts-modal',
      content,
      actions: Button({ label: 'Close', variant: 'secondary', onClick: () => modal?.close() }),
      onClose: () => {
        if (this.shortcutsModal === modal) this.shortcutsModal = null;
      },
    });
    this.shortcutsModal = modal;
  }

  /* ---------------------------------------------------------------- */
  /* Context panel                                                     */
  /* ---------------------------------------------------------------- */

  private disposeContextCleanup(): void {
    const cleanup = this.contextCleanup;
    this.contextCleanup = null;
    if (!cleanup) return;
    try {
      cleanup();
    } catch (error) {
      console.error('[QWAN Studio] context panel cleanup failed', error);
    }
  }

  private setRightPanel(content: ContextPanelContent | null): void {
    const wasOpen = this.store.getState().rightPanelOpen;
    this.disposeContextCleanup();
    this.customPanel = content;

    if (content && !wasOpen) {
      this.store.setState({ rightPanelOpen: true });
      return;
    }
    this.renderContextPanel();
    if (wasOpen) {
      this.events.emit('panel:change', { open: true, custom: content !== null });
    }
  }

  private renderContextPanel(state?: Readonly<AppState>): void {
    const current = state ?? this.store.getState();
    const panel = this.customPanel;

    if (!panel) {
      this.disposeContextCleanup();
      this.contextIcon.hidden = true;
      clear(this.contextIcon);
      this.contextEyebrow.textContent = 'Session';
      this.contextTitle.textContent = 'Context';
      this.contextSubtitle.hidden = false;
      this.contextSubtitle.textContent = 'Active bank, model spec and recent activity';
      clear(this.contextActions);
      renderDefaultContextPanel(this.contextBody, {
        state: current,
        displayRouteId: this.displayRouteId,
        shortcut: (key) => this.shortcut(key),
        navigate: (target, options) => this.navigate(target, options),
      });
      return;
    }

    this.contextEyebrow.textContent = panel.eyebrow ?? 'Context';
    this.contextTitle.textContent = panel.title ?? 'Details';
    this.contextSubtitle.hidden = !panel.subtitle;
    this.contextSubtitle.textContent = panel.subtitle ?? '';
    if (panel.icon) {
      setChildren(this.contextIcon, icon(panel.icon, { size: 18 }));
      this.contextIcon.hidden = false;
    } else {
      clear(this.contextIcon);
      this.contextIcon.hidden = true;
    }
    clear(this.contextActions);
    if (panel.actions !== undefined && panel.actions !== null) {
      setChildren(this.contextActions, panel.actions);
    }

    this.disposeContextCleanup();
    try {
      if (typeof panel.content === 'function') {
        clear(this.contextBody);
        const cleanup = panel.content(this.contextBody);
        this.contextCleanup = typeof cleanup === 'function' ? cleanup : null;
      } else {
        setChildren(this.contextBody, panel.content);
      }
    } catch (error) {
      console.error('[QWAN Studio] context panel render failed', error);
      setChildren(
        this.contextBody,
        EmptyState({
          icon: 'warning',
          title: 'Panel failed to render',
          description: errorMessage(error),
          size: 'sm',
        }),
      );
    }
  }

  /* ---------------------------------------------------------------- */
  /* Status, notifications and toasts                                  */
  /* ---------------------------------------------------------------- */

  private recordStatus(text: string, tone: Tone = 'info'): StatusMessage {
    const message = createStatusMessage(text, tone);
    this.store.setState((state) => ({
      statusMessages: appendStatusMessage(state.statusMessages, message),
    }));
    this.events.emit('status:message', { message });
    return message;
  }

  private notify(text: string, options: NotifyOptions = {}): StatusMessage {
    const { tone = 'info', title, duration = 4200, toast = true, record = true, action } = options;
    let message: StatusMessage;
    if (record) {
      message = this.recordStatus(text, tone);
    } else {
      message = createStatusMessage(text, tone);
    }
    if (toast) {
      this.showToast(text, { tone, title, duration, action });
    }
    return message;
  }

  private showToast(text: string, options: Omit<NotifyOptions, 'record'> = {}): void {
    if (this.destroyed) return;
    const { tone = 'info', title, duration = 4200, action } = options;
    while (this.toasts.length >= MAX_TOASTS) {
      const oldest = this.toasts.shift();
      oldest?.dismiss();
    }
    let handle!: ToastHandle;
    const entry = { dismiss: () => handle.dismiss() };
    handle = Toast({
      title,
      message: text,
      tone,
      duration,
      action,
      onDismiss: () => {
        const index = this.toasts.indexOf(entry);
        if (index >= 0) this.toasts.splice(index, 1);
      },
    });
    this.toasts.push(entry);
    this.toastRegion.appendChild(handle.element);
  }

  /* ---------------------------------------------------------------- */
  /* Document title & route chrome                                     */
  /* ---------------------------------------------------------------- */

  private setPageTitle(title?: string): void {
    const next = typeof title === 'string' ? title.trim() : '';
    this.pageTitleOverride = next.length > 0 ? next : null;
    this.applyDocumentTitle();
  }

  private applyDocumentTitle(): void {
    if (this.pageTitleOverride) {
      document.title = `${this.pageTitleOverride} — QWAN Studio`;
    } else {
      document.title = `${this.documentRouteLabel} — QWAN Studio`;
    }
  }

  private updateRouteChrome(routeId: RouteId | null, documentLabel?: string): void {
    this.element.dataset.route = routeId ?? 'unknown';
    for (const [id, link] of this.navLinks) {
      if (id === routeId) link.setAttribute('aria-current', 'page');
      else link.removeAttribute('aria-current');
    }
    const route = routeId ? getRoute(routeId) : undefined;
    if (route) {
      setChildren(this.statusRoute, icon(route.icon, { size: 12 }), h('span', {}, route.label));
    } else {
      setChildren(this.statusRoute, icon('warning', { size: 12 }), h('span', {}, 'Unknown route'));
    }
    this.documentRouteLabel = documentLabel ?? route?.label ?? 'Studio';
    this.applyDocumentTitle();
  }

  private handleRouteStart(route: RouteDefinition | null, _path: string): void {
    void _path;
    this.closeMobileNav();
    this.displayRouteId = route?.id ?? null;
    this.pageTitleOverride = null;
    this.clearViewCommands();
    this.disposeContextCleanup();
    this.customPanel = null;
    this.updateRouteChrome(route?.id ?? null);
    this.renderContextPanel();
  }

  private handleRouteReady(route: RouteDefinition): void {
    this.activeRouteId = route.id;
    this.displayRouteId = route.id;
    this.updateRouteChrome(route.id);
    this.renderContextPanel();
  }

  private handleRouteError(route: RouteDefinition | null, path: string, error: Error): void {
    void path;
    this.displayRouteId = route?.id ?? null;
    this.updateRouteChrome(route?.id ?? null, route ? `${route.label} — load error` : 'Route not found');
    this.renderContextPanel();
    this.recordStatus(
      route ? `Could not open ${route.label}: ${error.message}` : `Unknown route: ${error.message}`,
      'danger',
    );
  }

  /* ---------------------------------------------------------------- */
  /* Mobile navigation                                                 */
  /* ---------------------------------------------------------------- */

  private toggleMobileNav(): void {
    if (this.mobileNavOpen) this.closeMobileNav();
    else this.openMobileNav();
  }

  private openMobileNav(): void {
    if (window.innerWidth > 820) return;
    this.mobileNavOpen = true;
    this.element.dataset.mobileNav = 'open';
    this.menuButton.setAttribute('aria-expanded', 'true');
    this.menuButton.setAttribute('aria-label', 'Close navigation');
    setChildren(this.menuButton, icon('close', { size: 19 }));
    this.scrim.setAttribute('aria-hidden', 'false');
  }

  private closeMobileNav(): void {
    if (!this.mobileNavOpen && this.element.dataset.mobileNav === 'closed') return;
    this.mobileNavOpen = false;
    this.element.dataset.mobileNav = 'closed';
    this.menuButton.setAttribute('aria-expanded', 'false');
    this.menuButton.setAttribute('aria-label', 'Open navigation');
    setChildren(this.menuButton, icon('menu', { size: 19 }));
    this.scrim.setAttribute('aria-hidden', 'true');
  }

  private readonly handleResize = (): void => {
    if (this.destroyed) return;
    if (window.innerWidth > 820 && this.mobileNavOpen) this.closeMobileNav();
  };

  /* ---------------------------------------------------------------- */
  /* Keyboard shortcuts                                                */
  /* ---------------------------------------------------------------- */

  private readonly handleKeyDown = (event: KeyboardEvent): void => {
    if (this.destroyed) return;
    if (document.documentElement.classList.contains('qw-modal-open')) return;
    const mod = event.metaKey || event.ctrlKey;
    const key = event.key.toLowerCase();

    if (mod && !event.altKey && !event.shiftKey && key === 'k') {
      event.preventDefault();
      this.openPalette();
      return;
    }

    if (event.key === 'Escape' && !mod && !event.altKey && this.mobileNavOpen) {
      event.preventDefault();
      this.closeMobileNav();
      return;
    }

    if (isEditableTarget(event.target)) return;

    if (mod && !event.altKey && !event.shiftKey && key === 'b') {
      event.preventDefault();
      this.toggleSidebar();
      return;
    }

    if (mod && !event.altKey && !event.shiftKey && (key === '.' || event.code === 'Period')) {
      event.preventDefault();
      this.toggleRightPanel();
      return;
    }

    if (mod && event.shiftKey && !event.altKey && key === 'l') {
      event.preventDefault();
      this.toggleTheme();
      return;
    }

    if (event.altKey && !mod && !event.shiftKey && /^[1-5]$/.test(event.key)) {
      const route = ROUTES[Number(event.key) - 1];
      if (route) {
        event.preventDefault();
        this.navigate(route.id);
      }
      return;
    }

    if (!mod && !event.altKey && (event.key === '?' || (event.shiftKey && event.key === '/'))) {
      event.preventDefault();
      this.openShortcuts();
    }
  };

  /* ---------------------------------------------------------------- */
  /* Teardown                                                          */
  /* ---------------------------------------------------------------- */

  private destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    window.removeEventListener('keydown', this.handleKeyDown);
    window.removeEventListener('resize', this.handleResize);
    this.unsubscribe();
    this.clearViewCommands();
    this.disposeContextCleanup();
    this.palette.close();
    if (this.shortcutsModal?.isOpen()) this.shortcutsModal.close();
    this.shortcutsModal = null;
    const activeToasts = [...this.toasts];
    this.toasts = [];
    for (const toast of activeToasts) toast.dismiss();
    for (const tip of this.navTooltips) tip.destroy();
    this.navTooltips.length = 0;
    this.sidebarTip?.destroy();
    this.themeTip?.destroy();
    this.router.stop();
    this.events.clear();
    this.root.replaceChildren();
  }

  /** Public handle handed to the host application. */
  createInstance(): ShellInstance {
    const controller = this;
    return {
      get element() {
        return controller.element;
      },
      get ctx() {
        return controller.ctx;
      },
      get state() {
        return controller.store;
      },
      get events() {
        return controller.events;
      },
      get router() {
        return controller.router;
      },
      navigate: (target, options) => controller.navigate(target, options),
      destroy: () => controller.destroy(),
    };
  }
}

export function mountShell(root: HTMLElement): ShellInstance {
  if (!(root instanceof HTMLElement)) throw new Error('mountShell(root): root must be an HTMLElement');
  const controller = new ShellController(root);
  return controller.createInstance();
}

/**
 * Hash router + view lifecycle for QWAN Studio.
 *
 * View modules export `mount(root, ctx): ViewHandle | void | Promise<...>`
 * (optionally as default export) and may return `{ unmount() }`; a module-level
 * `unmount()` is used as a fallback when the handle has none.
 */

import { h } from '../design/dom.js';
import { Button, CodeBlock, Spinner } from '../design/primitives.js';
import { icon, type IconName } from '../design/icons.js';
import type { ViewHandle, ViewModule, ViewMount, ShellContext, NavigateOptions } from './context.js';
import { mountHomeView } from './home.js';
import type { RouteId } from './state.js';

export type RouteGroup = 'Workspace' | 'Build' | 'Runtime';

export interface RouteDefinition {
  id: RouteId;
  path: string;
  label: string;
  description: string;
  icon: IconName;
  group: RouteGroup;
  /** Optional shortcut digit (Alt+digit navigates). */
  shortcut?: string;
  /** Dynamic import used by non-built-in routes. */
  load?: () => Promise<ViewModule>;
}

export const ROUTES: readonly RouteDefinition[] = [
  {
    id: 'home',
    path: '#/home',
    label: 'Home',
    description: 'Workspace overview, architecture cards and quick links',
    icon: 'home',
    group: 'Workspace',
    shortcut: '1',
  },
  {
    id: 'graph',
    path: '#/graph',
    label: 'Model Graph',
    description: 'Compose and inspect the neural graph',
    icon: 'graph',
    group: 'Build',
    shortcut: '2',
    load: () => import('../views/graph/index.js') as unknown as Promise<ViewModule>,
  },
  {
    id: 'compiler',
    path: '#/compiler',
    label: 'Compiler',
    description: 'Declarative model-spec editor and compiler bridge',
    icon: 'compiler',
    group: 'Build',
    shortcut: '3',
    load: () => import('../compiler-bridge/ui.js') as unknown as Promise<ViewModule>,
  },
  {
    id: 'train',
    path: '#/train',
    label: 'Training',
    description: 'Launch runs and monitor training telemetry',
    icon: 'train',
    group: 'Runtime',
    shortcut: '4',
    load: () => import('../views/train/index.js') as unknown as Promise<ViewModule>,
  },
  {
    id: 'inspect',
    path: '#/inspect',
    label: 'Inspect',
    description: 'Tensor, graph and qbin v2 bank inspector',
    icon: 'inspect',
    group: 'Runtime',
    shortcut: '5',
    load: () => import('../views/inspect/index.js') as unknown as Promise<ViewModule>,
  },
];

export const ROUTE_GROUPS: ReadonlyArray<{ label: RouteGroup; routes: readonly RouteDefinition[] }> = [
  { label: 'Workspace', routes: ROUTES.filter((route) => route.group === 'Workspace') },
  { label: 'Build', routes: ROUTES.filter((route) => route.group === 'Build') },
  { label: 'Runtime', routes: ROUTES.filter((route) => route.group === 'Runtime') },
];

export const ROUTE_IDS: readonly RouteId[] = ROUTES.map((route) => route.id);

/** Static specifier table used for cache-busted retries after a failed import. */
const VIEW_SPECIFIERS: Partial<Record<RouteId, string>> = {
  graph: '../views/graph/index.js',
  compiler: '../compiler-bridge/ui.js',
  train: '../views/train/index.js',
  inspect: '../views/inspect/index.js',
};

export function isRouteId(value: unknown): value is RouteId {
  return typeof value === 'string' && ROUTES.some((route) => route.id === value);
}

export function routeHref(id: RouteId, subpath?: string): string {
  return subpath ? `#/${id}/${subpath.replace(/^\/+/, '')}` : `#/${id}`;
}

export function getRoute(id: string): RouteDefinition | undefined {
  return ROUTES.find((route) => route.id === id);
}

/** Normalize any hash/target to a canonical `#/<path>` form (`#/home` for empty). */
export function normalizePath(hash: string): string {
  let raw = (hash ?? '').trim();
  if (raw.startsWith('#')) raw = raw.slice(1);
  if (raw.startsWith('/')) raw = raw.replace(/^\/+/, '');
  const queryIndex = raw.indexOf('?');
  if (queryIndex >= 0) raw = raw.slice(0, queryIndex);
  raw = raw.replace(/\/+$/, '');
  return raw.length === 0 ? '#/home' : `#/${raw}`;
}

/** Convert a route id or loose path ("graph", "#/graph", "/graph") to a hash target. */
export function toHash(target: string): string {
  const raw = (target ?? '').trim();
  if (!raw) return '#/home';
  if (raw.startsWith('#')) return normalizePath(raw);
  return normalizePath(`/${raw}`);
}

export function routeFromPath(path: string): RouteDefinition | null {
  const normalized = normalizePath(path);
  return (
    ROUTES.find((route) => route.path === normalized) ??
    ROUTES.find((route) => normalized.startsWith(`${route.path}/`)) ??
    null
  );
}

export interface RouterOptions {
  outlet: HTMLElement;
  ctx: ShellContext;
  /** Fired after the previous view unmounts and before the next module loads. */
  onRouteStart?: (route: RouteDefinition | null, path: string) => void;
  /** Fired after the new view mounted successfully. */
  onRouteReady?: (route: RouteDefinition, path: string) => void;
  /** Fired for unknown routes and load/mount failures. */
  onRouteError?: (route: RouteDefinition | null, path: string, error: Error) => void;
}

function toError(value: unknown): Error {
  return value instanceof Error ? value : new Error(String(value));
}

async function loadViewModule(route: RouteDefinition, attempt: number): Promise<ViewModule> {
  if (!route.load) {
    throw new Error(`Route "${route.id}" has no view loader.`);
  }
  if (attempt <= 1) return route.load();
  const specifier = VIEW_SPECIFIERS[route.id];
  if (!specifier) return route.load();
  // A failed dynamic import is cached by the browser; bust it on retries.
  const url = `${specifier}?retry=${attempt}`;
  return (await import(/* @vite-ignore */ url)) as ViewModule;
}

function resolveMount(module: ViewModule): { mount: ViewMount; unmount?: () => void | Promise<void> } {
  const candidate = typeof module.mount === 'function' ? module : module.default;
  if (!candidate || typeof candidate.mount !== 'function') {
    throw new Error('View module must export mount(root, ctx) (named or default export).');
  }
  return { mount: candidate.mount, unmount: typeof candidate.unmount === 'function' ? candidate.unmount : undefined };
}

export class HashRouter {
  private readonly outlet: HTMLElement;
  private readonly ctx: ShellContext;
  private readonly options: RouterOptions;
  private token = 0;
  private handle: ViewHandle | null = null;
  private moduleUnmount: (() => void | Promise<void>) | null = null;
  private current: RouteDefinition | null = null;
  private lastPath = '#/home';
  private listening = false;
  private readonly attempts = new Map<RouteId, number>();

  constructor(options: RouterOptions) {
    this.options = options;
    this.outlet = options.outlet;
    this.ctx = options.ctx;
  }

  get currentRoute(): RouteDefinition | null {
    return this.current;
  }

  get path(): string {
    return this.lastPath;
  }

  private readonly onHashChange = (): void => {
    void this.render(window.location.hash);
  };

  /** Begin hash routing and render the initial route. */
  async start(): Promise<void> {
    if (this.listening) return;
    this.listening = true;
    const normalized = normalizePath(window.location.hash);
    if (window.location.hash !== normalized) {
      const base = `${window.location.pathname}${window.location.search}`;
      try {
        window.history.replaceState(null, '', `${base}${normalized}`);
      } catch {
        window.location.hash = normalized;
      }
    }
    window.addEventListener('hashchange', this.onHashChange);
    await this.render(normalized);
  }

  /** Stop listening and unmount the active view. */
  stop(): void {
    if (this.listening) {
      window.removeEventListener('hashchange', this.onHashChange);
      this.listening = false;
    }
    this.token += 1;
    const handle = this.handle;
    const moduleUnmount = this.moduleUnmount;
    const route = this.current;
    this.handle = null;
    this.moduleUnmount = null;
    this.current = null;
    if (handle || moduleUnmount) void this.dispose(handle, moduleUnmount, route, false);
  }

  /** Navigate to a route id or hash target. Triggers a hashchange unless replacing. */
  navigate(target: string, options: NavigateOptions = {}): void {
    const next = toHash(target);
    const replace = options.replace === true;
    if (replace) {
      const base = `${window.location.pathname}${window.location.search}`;
      try {
        window.history.replaceState(null, '', `${base}${next}`);
      } catch {
        window.location.hash = next;
        return;
      }
      void this.render(next, { force: options.force === true });
      return;
    }
    if (window.location.hash === next) {
      if (options.force || !this.current) void this.render(next, { force: options.force === true });
      return;
    }
    window.location.hash = next;
  }

  /** Retry the current (failed or not-yet-mounted) route with a cache-busted import. */
  async retry(): Promise<void> {
    await this.render(this.lastPath || window.location.hash || '#/home', { force: true });
  }

  private async dispose(
    handle: ViewHandle | null,
    moduleUnmount: (() => void | Promise<void>) | null,
    route: RouteDefinition | null,
    emit: boolean,
  ): Promise<void> {
    try {
      if (handle && typeof handle.unmount === 'function') {
        await handle.unmount();
      } else if (moduleUnmount) {
        await moduleUnmount();
      }
    } catch (error) {
      console.error(`[QWAN Studio] failed to unmount ${route?.id ?? 'view'}`, error);
    }
    if (emit && route) this.ctx.events.emit('view:unmounted', { route: route.id });
  }

  private setBusy(busy: boolean): void {
    this.outlet.setAttribute('aria-busy', busy ? 'true' : 'false');
  }

  private async render(hash: string, options: { force?: boolean } = {}): Promise<void> {
    void options;
    const token = ++this.token;
    const path = normalizePath(hash);
    this.lastPath = path;
    const route = routeFromPath(path);
    const previousId = this.current?.id ?? null;

    // Tear down the old view before showing any transition state.
    const oldHandle = this.handle;
    const oldModuleUnmount = this.moduleUnmount;
    const oldRoute = this.current;
    this.handle = null;
    this.moduleUnmount = null;
    this.current = null;
    if (oldHandle || oldModuleUnmount) await this.dispose(oldHandle, oldModuleUnmount, oldRoute, true);
    if (token !== this.token) return;

    this.options.onRouteStart?.(route, path);
    this.outlet.scrollTop = 0;

    if (!route) {
      const error = new Error(`No Studio view is registered for "${path}".`);
      this.renderNotFound(path);
      this.ctx.events.emit('route:error', { path, route: null, error });
      this.options.onRouteError?.(null, path, error);
      return;
    }

    this.setBusy(true);
    this.renderLoading(route);

    const attempt = (this.attempts.get(route.id) ?? 0) + 1;
    try {
      let mountFn: ViewMount;
      let moduleUnmount: (() => void | Promise<void>) | null = null;
      if (route.id === 'home') {
        mountFn = mountHomeView;
      } else {
        const module = await loadViewModule(route, attempt);
        const resolved = resolveMount(module);
        mountFn = resolved.mount;
        moduleUnmount = resolved.unmount ?? null;
      }
      if (token !== this.token) return;

      const root = h('div', { class: 'qw-view-root', 'data-route': route.id });
      this.setBusy(false);
      this.outlet.replaceChildren(root);
      const result = await mountFn(root, this.ctx);
      if (token !== this.token) {
        await this.dispose(result ?? null, moduleUnmount, route, false);
        return;
      }
      this.handle = result ?? null;
      this.moduleUnmount = moduleUnmount;
      this.current = route;
      this.attempts.set(route.id, 0);
      this.ctx.events.emit('route:change', { from: previousId, to: route.id, path });
      this.ctx.events.emit('view:ready', { route: route.id });
      this.options.onRouteReady?.(route, path);
    } catch (error) {
      if (token !== this.token) return;
      const err = toError(error);
      this.attempts.set(route.id, attempt);
      this.setBusy(false);
      this.renderError(route, path, err, attempt);
      this.ctx.events.emit('route:error', { path, route: route.id, error: err });
      this.options.onRouteError?.(route, path, err);
    }
  }

  private renderLoading(route: RouteDefinition): void {
    const loading = h(
      'div',
      { class: 'qw-route-state qw-route-state--loading', role: 'status', 'aria-live': 'polite' },
      h('div', { class: 'qw-route-state__loader' }, Spinner({ size: 'lg', label: `Loading ${route.label}` })),
      h('p', { class: 'qw-eyebrow' }, 'Opening module'),
      h('h1', { class: 'qw-route-state__title' }, route.label),
      h('p', { class: 'qw-route-state__copy' }, route.description),
      h('div', { class: 'qw-route-loading-bar', 'aria-hidden': 'true' }, h('span')),
    );
    this.outlet.replaceChildren(loading);
  }

  private renderNotFound(path: string): void {
    this.setBusy(false);
    const panel = h(
      'div',
      { class: 'qw-route-state qw-route-state--error', role: 'alert' },
      h('div', { class: 'qw-route-state__badge', 'aria-hidden': 'true' }, icon('search', { size: 22 })),
      h('p', { class: 'qw-eyebrow' }, '404 · Unknown route'),
      h('h1', { class: 'qw-route-state__title' }, 'Route not found'),
      h('p', { class: 'qw-route-state__copy' }, 'No Studio view matches ', h('code', { class: 'qw-inline-code' }, path), '. Pick a destination from the sidebar or jump back to the workspace home.'),
      h(
        'div',
        { class: 'qw-route-state__actions' },
        Button({ label: 'Go home', icon: 'home', variant: 'primary', onClick: () => this.navigate('home') }),
      ),
    );
    this.outlet.replaceChildren(panel);
  }

  private renderError(route: RouteDefinition, path: string, error: Error, attempt: number): void {
    const specifier = VIEW_SPECIFIERS[route.id] ?? 'built-in';
    const details = [
      `${error.name}: ${error.message}`,
      '',
      `route: ${route.id} (${path})`,
      `module: ${specifier}`,
      `attempt: ${attempt}`,
      error.stack ? `\n${error.stack}` : '',
    ].join('\n');

    const panel = h(
      'div',
      { class: 'qw-route-state qw-route-state--error', role: 'alert' },
      h('div', { class: 'qw-route-state__badge qw-route-state__badge--danger', 'aria-hidden': 'true' }, icon('warning', { size: 22 })),
      h('p', { class: 'qw-eyebrow' }, 'View failed to load'),
      h('h1', { class: 'qw-route-state__title' }, `Could not open ${route.label}`),
      h(
        'p',
        { class: 'qw-route-state__copy' },
        'The view module did not load or failed while mounting. Make sure the Studio server exposes the view bundle, then retry.',
      ),
      h(
        'div',
        { class: 'qw-route-state__actions' },
        Button({ label: 'Retry', icon: 'refresh', variant: 'primary', onClick: () => void this.retry() }),
        Button({ label: 'Go home', icon: 'home', variant: 'secondary', onClick: () => this.navigate('home') }),
      ),
      h(
        'details',
        { class: 'qw-route-state__details' },
        h('summary', {}, 'Technical details'),
        CodeBlock({ code: details, language: 'text', copyable: true, lineNumbers: false }),
      ),
    );
    this.outlet.replaceChildren(panel);
  }
}

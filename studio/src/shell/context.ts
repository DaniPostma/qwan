/**
 * Public contracts between the Studio shell and view modules.
 * View agents should import these types from `../shell/index.js`
 * (or `../../shell/context.js` when inside `studio/src/views/*`).
 */

import type { Child } from '../design/dom.js';
import type { IconName } from '../design/icons.js';
import type { ToastAction } from '../design/primitives.js';
import type { ThemeName, Tone } from '../design/tokens.js';
import type {
  AppState,
  EventBus,
  RouteId,
  ShellEventMap,
  StateListener,
  StatePatch,
  StateStore,
  StatusMessage,
} from './state.js';

export interface NavigateOptions {
  /** Replace the current history entry instead of pushing a new one. */
  replace?: boolean;
  /** Re-mount the view even when the hash is unchanged. */
  force?: boolean;
}

export interface NotifyOptions {
  tone?: Tone;
  title?: string;
  /** Auto-dismiss delay for the toast in ms (0 = persistent). Default 4200. */
  duration?: number;
  /** Show a toast (default true). */
  toast?: boolean;
  /** Record in the status bar / activity trail (default true). */
  record?: boolean;
  action?: ToastAction;
}

export type ContextPanelRenderer = (host: HTMLElement) => void | (() => void);

/**
 * Content for the right-hand context panel. Pass to `ctx.setRightPanel(content)`.
 * `content` may be DOM/string content or a renderer that returns an optional cleanup.
 */
export interface ContextPanelContent {
  eyebrow?: string;
  title?: string;
  subtitle?: string;
  icon?: IconName;
  actions?: Child;
  content: Child | ContextPanelRenderer;
}

/** A command shown in the command palette (Ctrl/Cmd+K). */
export interface CommandDefinition {
  id: string;
  title: string;
  subtitle?: string;
  icon?: IconName;
  /** Palette group, e.g. 'Navigate', 'Appearance', 'View'. */
  category?: string;
  keywords?: string[];
  /** Display-only shortcut label, e.g. '⌘K'. */
  shortcut?: string;
  run: (ctx: ShellContext) => void | Promise<void>;
}

/** Handle returned from a view's mount(). */
export interface ViewHandle {
  unmount?: () => void | Promise<void>;
}

export type ViewMount = (root: HTMLElement, ctx: ShellContext) => ViewHandle | void | Promise<ViewHandle | void>;

export interface ViewModule {
  mount?: ViewMount;
  /** Optional module-level cleanup, used when the handle has no unmount(). */
  unmount?: () => void | Promise<void>;
  default?: {
    mount?: ViewMount;
    unmount?: () => void | Promise<void>;
  };
}

/**
 * Context passed to every view's `mount(root, ctx)`.
 *
 * - `state` is the live store (`ctx.state.getState()` / `ctx.subscribe`).
 * - `getState()`, `setState()`, `subscribe()` are convenience delegates.
 * - `route` is a getter resolving to the currently mounted route id.
 */
export interface ShellContext {
  readonly route: RouteId;
  readonly events: EventBus<ShellEventMap>;
  readonly state: StateStore;

  getState(): Readonly<AppState>;
  setState(patch: StatePatch): void;
  subscribe(listener: StateListener): () => void;

  /** Navigate to a route id or hash target ('graph', '#/graph', '/graph'). */
  navigate(target: string | RouteId, options?: NavigateOptions): void;

  setTheme(theme: ThemeName): void;
  toggleTheme(): void;

  /** Record a status-bar message and activity entry without showing a toast. */
  setStatus(text: string, tone?: Tone): StatusMessage;
  /** Show a toast and (by default) record the message in app state. */
  notify(text: string, options?: NotifyOptions): StatusMessage;
  /** Show a transient toast without recording it in the activity trail. */
  toast(text: string, options?: Omit<NotifyOptions, 'record'>): void;

  openCommandPalette(prefill?: string): void;
  /** Register a palette command. Auto-removed when the current route unmounts. */
  registerCommand(command: CommandDefinition): () => void;

  /** Set custom context-panel content (opens the panel). Pass null to restore the default Session panel. */
  setRightPanel(content: ContextPanelContent | null): void;
  /** Toggle the right panel, or force it open/closed. */
  toggleRightPanel(force?: boolean): void;

  /** Override document.title; pass undefined/empty to restore the route title. */
  setPageTitle(title?: string): void;
}

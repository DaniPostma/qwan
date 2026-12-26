/**
 * QWAN Studio shell public surface.
 *
 * View agents should import types from here (or from `../shell/context.js`
 * when the file lives under `studio/src/views/*`).
 */

export { mountShell, type ShellInstance } from './shell.js';
export type {
  CommandDefinition,
  ContextPanelContent,
  ContextPanelRenderer,
  NavigateOptions,
  NotifyOptions,
  ShellContext,
  ViewHandle,
  ViewModule,
  ViewMount,
} from './context.js';
export {
  EventBus,
  StateStore,
  MAX_STATUS_MESSAGES,
  appendStatusMessage,
  createDefaultState,
  createStatusMessage,
  loadInitialState,
  type AppState,
  type BankInfo,
  type CommandRunSource,
  type ModelSpecInfo,
  type RouteId,
  type ShellEventMap,
  type StateListener,
  type StatePatch,
  type StatusMessage,
  type ThemeName,
  type Tone,
} from './state.js';
export {
  ROUTES,
  ROUTE_GROUPS,
  ROUTE_IDS,
  HashRouter,
  getRoute,
  isRouteId,
  normalizePath,
  routeFromPath,
  routeHref,
  toHash,
  type RouteDefinition,
  type RouteGroup,
  type RouterOptions,
} from './router.js';
export { renderDefaultContextPanel, type DefaultContextPanelOptions } from './context-panel.js';
export { mountHomeView } from './home.js';

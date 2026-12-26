# A16 — QWAN Studio design system + application shell

Status: **complete by implementation** (written without running any compiler, build, test, lint, or git command, per A16 rules).

This report is the usage reference for view agents and integrators. `studio/README.md` is intentionally untouched (not owned by A16).

## What shipped

### Design system — `studio/src/design/`

| File | Purpose |
| --- | --- |
| `tokens.css` | Runtime source of truth: dark lab default + `[data-theme="light"]`, semantic colors, code colors, graph/canvas tokens, typography, spacing, radii, shadows, z-index, motion, shell metrics, reduced-motion handling. |
| `tokens.ts` | Typed mirror of the scales plus helpers: `THEMES`, `TONES`, `palette`, `semanticColors`, `typography`, `spacing`, `spacePx`, `radii`, `shadows`, `zIndex`, `motion`, `layout`, `getSemanticColors(theme)`, `colorVar(name)`, `graphNodeVars`, `GraphNodeKind`, `applyThemeAttribute(theme, root?)`, `systemTheme()`, `isThemeName(value)`. |
| `storage.ts` | Defensive `localStorage` wrapper with in-memory fallback: `storageGet`, `storageSet`, `storageRemove`, `storageGetJSON`, `storageSetJSON`, `STORAGE_KEYS`. |
| `dom.ts` | Framework-free DOM factories: `h` / `el`, `svg`, `frag`, `appendChildren`, `clear`, `setChildren`, `uid`, `cx`, `listen`, `isEditableTarget`, `clamp`, `isPlainLeftClick`. `h` supports `class`, `style`, `dataset`/`data`, `on*`, `on: { event }`, `ref`, and attributes. No `innerHTML`. |
| `icons.ts` | 48 inline 24×24 SVG line icons, `icon(name, { size, strokeWidth, className, label })`, `Icon`, `iconNames`, `isIconName`. Required icons include `home`, `graph`, `compiler`, `train`, `inspect`, `run`, `layers`, `cpu`, `command`, `panel-left`, `panel-right`, `sun`, `moon`, `menu`, `close`, etc. |
| `primitives.ts` | `Tooltip`, `Button`, `setButtonLoading`, `IconButton`, `Input`, `Select`, `setSelectOptions`, `Tabs`, `Badge`, `Card`, `Panel`, `SplitPane`, `Toast`, `Modal`, `Table`, `StatusDot`, `ProgressBar`, `EmptyState`, `Spinner`, `Kbd`, `CodeBlock`, `FormField`, `Switch`, `Slider`. |
| `format.ts` | `formatBytes`, `formatNumber`, `formatInteger`, `formatClock`, `formatRelativeTime`, `truncateMiddle`, `basename`. |
| `index.ts` | Barrel exporting all of the above (`export *`). |
| `base.css` | Reset, typography defaults, focus-visible ring, scrollbars, utilities (`.qw-eyebrow`, `.qw-mono`, `.qw-stack`, …), shared keyframes, modal/resizing scroll locks, reduced-motion override. |
| `components.css` | Styling for every primitive and overlay, including `.qw-modal__body--bare > .qw-modal__content` layout used by the command palette. |

### Application shell — `studio/src/shell/`

| File | Purpose |
| --- | --- |
| `state.ts` | `AppState`, `BankInfo`, `ModelSpecInfo`, `StatusMessage`, `StateStore`, `EventBus`, `ShellEventMap`, `loadInitialState`, `createDefaultState`, `createStatusMessage`, `appendStatusMessage`, `MAX_STATUS_MESSAGES`. Persists durable fields to `qwan.studio.state.v2`. |
| `context.ts` | Public contracts handed to views: `ShellContext`, `ViewHandle`, `ViewModule`, `ViewMount`, `CommandDefinition`, `ContextPanelContent`, `ContextPanelRenderer`, `NotifyOptions`, `NavigateOptions`. |
| `router.ts` | `HashRouter`, `ROUTES`, `ROUTE_GROUPS`, `ROUTE_IDS`, `routeHref`, `normalizePath`, `toHash`, `routeFromPath`, `getRoute`, `isRouteId`. Dynamic import and lifecycle handling, race-safe token checks, cache-busted retry (`?retry=N`), styled loading/not-found/error panels (with **Retry** and **Go home**). |
| `home.ts` | Built-in Home view (`mountHomeView`): hero, compilation pipeline board, four architecture cards, quick links and a live session snapshot subscribed to state. |
| `palette.ts` | `CommandPalette`: bare modal, combobox input, token filtering + scoring, grouped options, ↑/↓/Enter/Esc, pointer selection, empty state, footer hints. |
| `context-panel.ts` | `renderDefaultContextPanel(host, options)`: default **Session** content (active bank, model spec, current view, recent activity, palette hint). |
| `shell.ts` | `ShellController`, `mountShell(root)`, `ShellInstance`: topbar, sidebar, outlet, context panel, status bar, mobile nav, theme sync, command registry, keyboard shortcuts, toasts/notifications, title management, teardown. |
| `shell.css` | Complete app-shell, navigation, context panel, status bar, route-state, palette, shortcuts dialog, Home view, boot/error fallback and responsive styling. |
| `index.ts` | Barrel: exports `mountShell`, `ShellInstance`, shell/state/router types, helpers and `mountHomeView`. |

### Entry points

- `studio/index.html` — inline no-flash theme boot script reading `qwan.studio.state.v2` (theme `dark`/`light`), falling back to `prefers-color-scheme` (dark default). Links `tokens.css`, `base.css`, `components.css`, `shell.css`. Includes a lightweight `#app` boot placeholder and a `<noscript>` message; loads `./src/main.ts` as a module.
- `studio/src/main.ts` — mounts the shell into `#app`; on failure renders a styled `.app-boot-failure` card with error detail and a **Reload Studio** button.
- All internal TypeScript imports use `.js` specifiers (e.g. `../design/dom.js`). CSS is linked from `index.html`, not imported from TypeScript.

## View agent contract

Import contracts from `studio/src/shell/index.ts` (or `../shell/context.js` from under `studio/src/views/*`):

```ts
import type { ShellContext, ViewHandle, ViewModule } from '../../shell/index.js';

export function mount(root: HTMLElement, ctx: ShellContext): ViewHandle {
  // build DOM into root using design/dom + design/primitives
  return {
    unmount() {
      // unsubscribe, clear timers/listeners
    },
  };
}
```

The router accepts either a named `mount` export or `default: { mount, unmount? }`. Unmount cleanup order: handle `unmount()` if present, otherwise module-level `unmount()`. `root` is a `.qw-view-root` element with `data-route="<id>"`; the main scroll container is `.app-main`.

### Required dynamic import targets

| Route | Hash | Module imported |
| --- | --- | --- |
| `home` | `#/home` | built-in (`shell/home.ts`) |
| `graph` | `#/graph` | `../views/graph/index.js` |
| `compiler` | `#/compiler` | `../compiler-bridge/ui.js` |
| `train` | `#/train` | `../views/train/index.js` |
| `inspect` | `#/inspect` | `../views/inspect/index.js` |

Subpaths such as `#/graph/foo` resolve to the `graph` route (`routeFromPath` matches the first path segment); views can inspect `window.location.hash` for their own sub-route. Unknown hashes render a styled 404 panel.

### `ShellContext`

```ts
interface ShellContext {
  readonly route: RouteId;                 // currently mounted/preparing route id
  readonly events: EventBus<ShellEventMap>;
  readonly state: StateStore;

  getState(): Readonly<AppState>;
  setState(patch: StatePatch): void;
  subscribe(listener: StateListener): () => void;

  navigate(target: string | RouteId, options?: { replace?: boolean; force?: boolean }): void;

  setTheme(theme: 'dark' | 'light'): void;
  toggleTheme(): void;

  setStatus(text: string, tone?: Tone): StatusMessage; // status bar + recent activity, no toast
  notify(text: string, options?: NotifyOptions): StatusMessage;
  toast(text: string, options?: Omit<NotifyOptions, 'record'>): void; // toast only

  openCommandPalette(prefill?: string): void;
  registerCommand(command: CommandDefinition): () => void; // auto-cleared on route start/unmount

  setRightPanel(content: ContextPanelContent | null): void; // null restores default Session panel
  toggleRightPanel(force?: boolean): void;

  setPageTitle(title?: string): void; // undefined/'' restores '<route label> — QWAN Studio'
}
```

`NotifyOptions`: `{ tone?: Tone; title?: string; duration?: number; toast?: boolean; record?: boolean; action?: ToastAction }` (`tone` defaults to `info`, `duration` to 4200ms, `toast`/`record` to `true`). Toasts are capped at 4; the oldest is dismissed when a fifth arrives.

`ContextPanelContent`: `{ eyebrow?, title?, subtitle?, icon?: IconName, actions?: Child, content: Child | ((host: HTMLElement) => void | (() => void)) }`. When `content` is a renderer, return a cleanup function if you attach subscriptions or listeners; the shell invokes cleanup on re-render, replacement, and unmount.

### `CommandDefinition`

```ts
interface CommandDefinition {
  id: string;
  title: string;
  subtitle?: string;
  icon?: IconName;
  category?: string;      // palette group; built-ins use Navigate / Appearance / Workspace / Help
  keywords?: string[];
  shortcut?: string;      // display-only label
  run: (ctx: ShellContext) => void | Promise<void>;
}
```

Built-in command ids: `nav.home`, `nav.graph`, `nav.compiler`, `nav.train`, `nav.inspect`, `appearance.theme`, `view.sidebar`, `view.context`, `workspace.bank`, `help.shortcuts`. View commands registered with `ctx.registerCommand` are appended to `viewCommands` and cleared when the next route starts. Do not register duplicate ids of global commands unless intentionally overriding palette visibility.

### Route/state events (`ShellEventMap`)

| Event | Payload | When |
| --- | --- | --- |
| `state:change` | `{ state, changed }` | After any non-initial state update (shell listener emits after applying visuals). |
| `theme:change` | `{ theme }` | Theme actually changed (not on boot). |
| `bank:change` | `{ bank }` | `activeBank` reference changed. |
| `model-spec:change` | `{ spec }` | `modelSpec` reference changed. |
| `status:message` | `{ message }` | After `setStatus` / recorded `notify`. |
| `route:change` | `{ from, to, path }` | New view mounted successfully. |
| `view:ready` | `{ route }` | New view mounted successfully. |
| `view:unmounted` | `{ route }` | Previous view disposed during navigation. |
| `route:error` | `{ path, route, error }` | Unknown route or import/mount failure. |
| `panel:change` | `{ open, custom }` | Context panel open/closed or custom/default content switched. |
| `command:run` | `{ id, source }` | Palette, shortcut, API or button command invoked (`source`: `palette`/`shortcut`/`api`/`button`). |
| `command:register` | `{ id }` | View command registered via `ctx.registerCommand`. |

### App state & persistence

```ts
interface AppState {
  theme: 'dark' | 'light';
  activeBank: BankInfo | null;        // id, name, path?, format?, sizeBytes?, tensorCount?, nodeCount?, status?, detail?
  modelSpec: ModelSpecInfo | null;    // name, path?, source?, summary?, target?, updatedAt?, dirty?
  sidebarCollapsed: boolean;
  rightPanelOpen: boolean;
  statusMessages: StatusMessage[];    // newest first, capped at 50, not persisted
}
```

Persisted localStorage key: `qwan.studio.state.v2` (version 2 JSON). Persisted fields: `theme`, `activeBank`, `modelSpec`, `sidebarCollapsed`, `rightPanelOpen`. `statusMessages` are session-only. Malformed/legacy payloads are sanitized; localStorage failures fall back to an in-memory map (`design/storage.ts`). Initial `rightPanelOpen` defaults to `window.innerWidth >= 1100`; theme defaults to system preference (dark default).

Durable updates persist immediately inside `StateStore.setState`; consumers can subscribe via `ctx.subscribe(listener)` (receives `(state, changedKeys)`) or the store directly via `ctx.state.subscribe`.

## Keyboard shortcuts

Handled globally in `shell.ts`; ignored while any modal is open (`html.qw-modal-open`) and, except for the palette shortcut, when focus is in an editable target.

| Shortcut | Action |
| --- | --- |
| `Ctrl/Cmd + K` | Open command palette |
| `Ctrl/Cmd + B` | Toggle sidebar (collapsed/expanded on desktop) |
| `Ctrl/Cmd + .` | Toggle right context panel |
| `Ctrl/Cmd + Shift + L` | Toggle dark/light theme |
| `Alt + 1…5` | Navigate Home / Model Graph / Compiler / Training / Inspect |
| `?` | Open Keyboard shortcuts dialog |
| `Esc` | Close mobile navigation drawer (dialogs/palette handle their own Esc) |

The topbar exposes the palette trigger, context-panel toggle, and theme button; the sidebar has a collapse button (desktop) and a slide-in drawer with scrim on mobile. Active nav links carry `aria-current="page"`.

## Design tokens & styling reference for views

- Theme attribute: `document.documentElement.dataset.theme` (`dark` | `light`). Always consume colors through CSS custom properties, not hardcoded theme colors. Runtime helpers: `getSemanticColors(theme)` and `graphNodeVars` in `design/tokens.ts`; CSS variables in `tokens.css`.
- Key palette variables: `--qw-bg-canvas`, `--qw-bg-canvas-2`, `--qw-bg-surface`, `--qw-bg-surface-raised`, `--qw-bg-elevated`, `--qw-bg-inset`, `--qw-bg-hover`, `--qw-bg-active`, `--qw-bg-overlay`, `--qw-border-subtle`, `--qw-border`, `--qw-border-strong`, `--qw-border-accent`, `--qw-text`, `--qw-text-muted`, `--qw-text-subtle`, `--qw-accent`, `--qw-accent-hover`, `--qw-accent-pressed`, `--qw-accent-contrast`, `--qw-accent-soft`, `--qw-info`, `--qw-success`, `--qw-warning`, `--qw-danger`, `--qw-focus-ring`, `--qw-code-*`.
- Graph canvas/node tokens: `--qw-graph-canvas`, `--qw-graph-grid`, `--qw-graph-edge`, `--qw-graph-edge-active`, `--qw-graph-selection`, `--qw-graph-node-input`, `--qw-graph-node-op`, `--qw-graph-node-weights`, `--qw-graph-node-attention`, `--qw-graph-node-activation`, `--qw-graph-node-output`, `--qw-graph-node-control`, `--qw-graph-node-const` (mirrored by `graphNodeVars`).
- Scales: `--qw-font-sans`, `--qw-font-mono`, `--qw-text-2xs`…`--qw-text-4xl`, `--qw-space-1`…`--qw-space-20`, `--qw-radius-xs`…`--qw-radius-pill`, `--qw-shadow-*`, `--qw-dur-*`, `--qw-ease-*`, `--qw-z-*`, shell metrics `--qw-topbar-h`, `--qw-statusbar-h`, `--qw-sidebar-w`, `--qw-sidebar-w-collapsed`, `--qw-context-w`.
- View content lives inside `.app-main` (scroll container) → `.app-outlet` → `.qw-view-root[data-route]`. Fill height with `min-height: 100%`/`flex: 1`; avoid nested scroll traps where possible. The shell’s context panel is `.app-context` (default body `.context__body`); views should use `ctx.setRightPanel(...)` instead of manipulating the aside directly.
- Component classes come from `design/components.css` (`.qw-btn`, `.qw-card`, `.qw-panel`, `.qw-tabs`, `.qw-badge`, `.qw-table`, `.qw-input`, `.qw-modal`, `.qw-toast`, etc.); Home-specific classes live in `shell.css` (`.home*`). Use the primitives rather than duplicating markup.

### Shell layout classes

`.app-shell[data-sidebar="expanded|collapsed"][data-panel="open|closed"][data-mobile-nav="open|closed"][data-route]`, `.app-skip`, `.app-topbar`, `.topbar__left/context/actions/menu/cmd/panel-toggle/theme`, `.brand*`, `.bank-pill*`, `.app-body`, `.app-sidebar`, `.sidebar__scroll/group/eyebrow/footer/collapse*`, `.nav-list`, `.nav-link*`, `.app-main`, `.app-outlet`, `.qw-view-root`, `.app-context`, `.context__header/icon/heading/eyebrow/title/subtitle/tools/actions/close/body`, `.context-default`, `.context-section*`, `.context-card*`, `.context-stats/stat*`, `.context-view*`, `.context-activity*`, `.context-hint`, `.context-empty-line`, `.app-statusbar`, `.statusbar__left/right/dot*/text/time/item/route/sep`, `.app-scrim`, `.toast-region`, `.qw-route-state*`, `.qw-route-loading-bar`, `.qw-inline-code`, `.qw-palette*`, `.qw-shortcuts`, `.shortcut-row*`, `.home*`.

## Responsive behavior

- `> 1100px`: sidebar + main + context panel are three columns; panel open/closed animates width.
- `≤ 1100px`: context panel becomes a right-side overlay slide-over anchored between topbar and status bar; open/closed still persists.
- `≤ 820px`: sidebar becomes a fixed slide-in drawer with `.app-scrim`; a topbar menu button appears; `sidebarCollapsed` is ignored visually for the drawer and collapse control is hidden. Sidebar closes on nav link selection, scrim click, `Esc`, or route start.
- `≤ 640px`: compact topbar (palette trigger collapses to icon, bank pill hides meta/chevron), toasts stretch full width, Home hero/actions stack, link details wrap.
- `≤ 460px`: brand text and statusbar right cluster hide; Home board stats stack.

## Integrator notes

- The shell entry is `studio/index.html` → `studio/src/main.ts`. `index.html` links CSS directly; all JS/TS imports use `.js` specifiers so emitted/mapped modules resolve predictably under any static server or TS-aware dev server.
- Other agents’ view modules must exist at the exact paths listed above. Until they do, navigating to those routes shows the styled load-error panel with **Retry** (cache-busted re-import) and **Go home** instead of failing silently.
- `studio/README.md` was not modified. Usage documentation is consolidated in this report.
- No external fonts, CDN assets, runtime libraries or build tooling were added. The design system and shell are zero-dependency and browser-native.
- Accessibility baseline: skip link to `#qw-main`, landmark roles (`header`, `nav`, `main`, `aside`, `footer`), `aria-current` nav state, modal focus trap/restore via `design/primitives.ts`, visible `:focus-visible` ring, tooltips with `aria-describedby`, live-region status/toasts, reduced-motion support in CSS and tokens.

## Open items / handoff

1. View implementations for `graph`, `compiler`, `train`, and `inspect` are owned by other agents and are only referenced dynamically here.
2. No compile/typecheck/test command was run under A16 rules; integrator should run the project’s normal verification when permitted.
3. `format.ts` `formatClock` renders a locale time without seconds; statuses older than a minute still show only clock time in the status bar (activity panel lists latest four messages).
4. The command palette filters title/subtitle/category/keywords; if a view needs extra search terms, include them in `keywords`.
5. `ctx.setRightPanel` content is reset to the default Session panel on every route start; views should re-register their panel in `mount` or when their selection changes.

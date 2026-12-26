/**
 * QWAN Studio design tokens.
 *
 * `tokens.css` is the runtime source of truth (CSS custom properties).
 * This module mirrors the scales for TypeScript consumers that need numeric
 * values (canvas drawing, layout math, generated inline styles) and exposes
 * the token names for tooling. Keep both files in sync when editing.
 */

export type ThemeName = 'dark' | 'light';
export type Tone = 'neutral' | 'accent' | 'success' | 'warning' | 'danger' | 'info';
export type ControlSize = 'sm' | 'md' | 'lg';

export const THEMES: readonly ThemeName[] = ['dark', 'light'] as const;
export const TONES: readonly Tone[] = [
  'neutral',
  'accent',
  'success',
  'warning',
  'danger',
  'info',
] as const;

export const palette = {
  ink: {
    950: '#080c12',
    900: '#0b111a',
    850: '#0f1620',
    800: '#131c28',
    700: '#182331',
    600: '#223044',
  },
  paper: {
    50: '#ffffff',
    100: '#f7f9fc',
    150: '#eef2f6',
    200: '#e7edf3',
  },
  mint: {
    300: '#7cefd6',
    400: '#57e3c2',
    500: '#2ec9aa',
    600: '#078672',
  },
  sky: '#62b6ff',
  violet: '#b49cff',
  amber: '#f6be5c',
  rose: '#ff8fab',
  coral: '#ff6f7f',
  orange: '#ff9e64',
  emerald: '#47df9a',
  slate: '#94a3b8',
} as const;

/** Semantic color tokens for each supported theme. Mirrors tokens.css. */
export const semanticColors = {
  dark: {
    bgCanvas: palette.ink[950],
    bgCanvasAlt: palette.ink[900],
    bgSurface: palette.ink[850],
    bgSurfaceRaised: palette.ink[800],
    bgElevated: palette.ink[700],
    bgInset: '#0a1018',
    bgHover: 'rgba(148, 180, 214, 0.08)',
    bgActive: 'rgba(87, 227, 194, 0.1)',
    bgOverlay: 'rgba(3, 6, 10, 0.74)',
    borderSubtle: 'rgba(148, 180, 214, 0.1)',
    border: 'rgba(148, 180, 214, 0.16)',
    borderStrong: 'rgba(148, 180, 214, 0.28)',
    text: '#e8eef6',
    textMuted: '#9aa9bd',
    textSubtle: '#6f7f94',
    textInverse: '#06110f',
    accent: '#57e3c2',
    accentHover: '#72eed1',
    accentPressed: '#3cc9a9',
    accentContrast: '#05201a',
    accentSoft: 'rgba(87, 227, 194, 0.12)',
    info: '#62b6ff',
    success: '#47df9a',
    warning: '#f6be5c',
    danger: '#ff6f7f',
    codeBg: '#070c12',
    codeText: '#c9d5e4',
    focusRing: '#7cefd6',
    graphCanvas: '#090f17',
    graphEdge: 'rgba(148, 180, 214, 0.34)',
    graphEdgeActive: '#57e3c2',
    graphGrid: 'rgba(148, 180, 214, 0.075)',
    graphNodeInput: '#5eb8ff',
    graphNodeOp: '#b49cff',
    graphNodeWeights: '#f7c15c',
    graphNodeAttention: '#ff8fab',
    graphNodeActivation: '#57e3c2',
    graphNodeOutput: '#ff9e64',
    graphNodeControl: '#94a3b8',
    graphNodeConst: '#4dd4c6',
  },
  light: {
    bgCanvas: palette.paper[150],
    bgCanvasAlt: palette.paper[200],
    bgSurface: palette.paper[50],
    bgSurfaceRaised: palette.paper[100],
    bgElevated: palette.paper[50],
    bgInset: '#eef2f7',
    bgHover: 'rgba(15, 42, 66, 0.06)',
    bgActive: 'rgba(7, 134, 114, 0.1)',
    bgOverlay: 'rgba(16, 30, 46, 0.42)',
    borderSubtle: 'rgba(20, 45, 70, 0.08)',
    border: 'rgba(20, 45, 70, 0.14)',
    borderStrong: 'rgba(20, 45, 70, 0.25)',
    text: '#12202f',
    textMuted: '#4f6176',
    textSubtle: '#718197',
    textInverse: '#ffffff',
    accent: '#078672',
    accentHover: '#0a9a83',
    accentPressed: '#066c5c',
    accentContrast: '#ffffff',
    accentSoft: 'rgba(7, 134, 114, 0.1)',
    info: '#1668c7',
    success: '#0f8a5f',
    warning: '#a8620a',
    danger: '#c72f45',
    codeBg: '#0c1420',
    codeText: '#d5e0ee',
    focusRing: '#078672',
    graphCanvas: '#f7f9fc',
    graphEdge: 'rgba(20, 45, 70, 0.3)',
    graphEdgeActive: '#078672',
    graphGrid: 'rgba(20, 45, 70, 0.06)',
    graphNodeInput: '#1b7fd0',
    graphNodeOp: '#6b4fd8',
    graphNodeWeights: '#a86b08',
    graphNodeAttention: '#c73b74',
    graphNodeActivation: '#078672',
    graphNodeOutput: '#c2521a',
    graphNodeControl: '#52657a',
    graphNodeConst: '#0f766e',
  },
} as const;

export const typography = {
  fontSans: '"Inter", "SF Pro Text", ui-sans-serif, system-ui, -apple-system, BlinkMacSystemFont, "Segoe UI", Roboto, sans-serif',
  fontMono: '"JetBrains Mono", "SF Mono", ui-monospace, SFMono-Regular, Menlo, Consolas, monospace',
  size: {
    '2xs': '0.6875rem',
    xs: '0.75rem',
    sm: '0.8125rem',
    base: '0.875rem',
    md: '0.9375rem',
    lg: '1.0625rem',
    xl: '1.25rem',
    '2xl': '1.5rem',
    '3xl': '2rem',
    '4xl': 'clamp(2.25rem, 4vw, 3.25rem)',
  },
  weight: { regular: 400, medium: 500, semibold: 600, bold: 700 },
  leading: { tight: 1.2, snug: 1.4, normal: 1.6 },
} as const;

/** Spacing scale in rem (4px base). */
export const spacing = {
  0: '0',
  1: '0.25rem',
  2: '0.5rem',
  3: '0.75rem',
  4: '1rem',
  5: '1.25rem',
  6: '1.5rem',
  7: '1.75rem',
  8: '2rem',
  10: '2.5rem',
  12: '3rem',
  16: '4rem',
  20: '5rem',
} as const;

/** Spacing scale in CSS pixels. */
export const spacePx = {
  0: 0,
  1: 4,
  2: 8,
  3: 12,
  4: 16,
  5: 20,
  6: 24,
  7: 28,
  8: 32,
  10: 40,
  12: 48,
  16: 64,
  20: 80,
} as const;

export const radii = {
  xs: 4,
  sm: 6,
  md: 8,
  lg: 12,
  xl: 16,
  '2xl': 22,
  pill: 999,
} as const;

export const shadows = {
  xs: '0 1px 2px rgb(var(--qw-shadow-rgb) / 0.35)',
  sm: '0 2px 8px rgb(var(--qw-shadow-rgb) / 0.35)',
  md: '0 10px 28px rgb(var(--qw-shadow-rgb) / 0.42)',
  lg: '0 24px 64px rgb(var(--qw-shadow-rgb) / 0.55)',
  glow: '0 0 0 1px rgba(87, 227, 194, 0.18), 0 0 28px rgba(87, 227, 194, 0.14)',
} as const;

export const zIndex = {
  base: 0,
  sticky: 100,
  sidebar: 200,
  panel: 250,
  topbar: 300,
  popover: 600,
  palette: 800,
  modal: 900,
  toast: 1000,
  tooltip: 1100,
} as const;

export const motion = {
  duration: {
    instant: 60,
    fast: 120,
    base: 180,
    slow: 280,
    slower: 450,
  },
  easing: {
    standard: 'cubic-bezier(0.2, 0.7, 0.2, 1)',
    out: 'cubic-bezier(0.16, 1, 0.3, 1)',
    in: 'cubic-bezier(0.5, 0, 0.75, 0)',
    spring: 'cubic-bezier(0.34, 1.56, 0.64, 1)',
  },
} as const;

export const layout = {
  topbarHeight: 56,
  statusbarHeight: 28,
  sidebarWidth: 244,
  sidebarCollapsedWidth: 68,
  contextPanelWidth: 332,
  controlHeight: { sm: 30, md: 36, lg: 42 },
  breakpoints: { mobile: 820, panelOverlay: 1100 },
} as const;

/** Theme-aware palette that graph/canvas views can consume directly. */
export function getSemanticColors(theme: ThemeName): (typeof semanticColors)[ThemeName] {
  return semanticColors[theme === 'light' ? 'light' : 'dark'];
}

/** CSS custom property name for a semantic color, e.g. `colorVar('accent')`. */
export function colorVar(name: keyof (typeof semanticColors)['dark']): string {
  const kebab = name.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);
  return `var(--qw-${kebab.replace(/^bg-/, 'bg-')})`;
}

/** Graph node category colors as CSS variable references. */
export const graphNodeVars = {
  input: 'var(--qw-graph-node-input)',
  op: 'var(--qw-graph-node-op)',
  weights: 'var(--qw-graph-node-weights)',
  attention: 'var(--qw-graph-node-attention)',
  activation: 'var(--qw-graph-node-activation)',
  output: 'var(--qw-graph-node-output)',
  control: 'var(--qw-graph-node-control)',
  const: 'var(--qw-graph-node-const)',
} as const;

export type GraphNodeKind = keyof typeof graphNodeVars;

/** Apply a theme to a root element (defaults to <html>). */
export function applyThemeAttribute(theme: ThemeName, root?: HTMLElement): void {
  const target = root ?? (typeof document !== 'undefined' ? document.documentElement : null);
  if (!target) return;
  target.dataset.theme = theme === 'light' ? 'light' : 'dark';
  target.style.colorScheme = target.dataset.theme;
}

/** Resolve the system color preference, defaulting to the dark lab theme. */
export function systemTheme(): ThemeName {
  if (typeof window === 'undefined' || typeof window.matchMedia !== 'function') return 'dark';
  try {
    return window.matchMedia('(prefers-color-scheme: light)').matches ? 'light' : 'dark';
  } catch {
    return 'dark';
  }
}

export function isThemeName(value: unknown): value is ThemeName {
  return value === 'dark' || value === 'light';
}

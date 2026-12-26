/**
 * QWAN Studio icon set — 24x24 inline SVGs built with DOM APIs (no innerHTML).
 * Stroke icons inherit `currentColor`, so they follow theme and button state.
 */

import { svg } from './dom.js';

export type IconName =
  | 'home'
  | 'graph'
  | 'compiler'
  | 'train'
  | 'inspect'
  | 'run'
  | 'play'
  | 'stop'
  | 'plus'
  | 'trash'
  | 'save'
  | 'folder'
  | 'file'
  | 'search'
  | 'settings'
  | 'sun'
  | 'moon'
  | 'chevron'
  | 'chevron-up'
  | 'chevron-down'
  | 'chevron-left'
  | 'chevron-right'
  | 'close'
  | 'check'
  | 'error'
  | 'warning'
  | 'info'
  | 'refresh'
  | 'download'
  | 'upload'
  | 'zoom-in'
  | 'zoom-out'
  | 'fit'
  | 'undo'
  | 'redo'
  | 'link'
  | 'layers'
  | 'cpu'
  | 'terminal'
  | 'menu'
  | 'panel-left'
  | 'panel-right'
  | 'command'
  | 'copy'
  | 'external'
  | 'arrow-right'
  | 'arrow-up-right';

interface IconPrimitive {
  tag: 'path' | 'circle' | 'rect' | 'line' | 'polyline' | 'polygon';
  attrs: Record<string, string | number>;
}

const iconDefs: Record<IconName, IconPrimitive[]> = {
  home: [
    { tag: 'path', attrs: { d: 'M3 10.5 12 3l9 7.5' } },
    { tag: 'path', attrs: { d: 'M5 9.5V20h14V9.5' } },
    { tag: 'path', attrs: { d: 'M9.5 20v-6h5v6' } },
  ],
  graph: [
    { tag: 'circle', attrs: { cx: 5, cy: 6, r: 2.2 } },
    { tag: 'circle', attrs: { cx: 19, cy: 6, r: 2.2 } },
    { tag: 'circle', attrs: { cx: 12, cy: 18, r: 2.2 } },
    { tag: 'path', attrs: { d: 'M6.8 7.7 10.6 16M17.2 7.7 13.4 16M7.2 6h9.6' } },
  ],
  compiler: [
    { tag: 'path', attrs: { d: 'm8 7-5 5 5 5M16 7l5 5-5 5M13.5 5l-3 14' } },
  ],
  train: [
    { tag: 'path', attrs: { d: 'M3 4v16h18' } },
    { tag: 'path', attrs: { d: 'm6.5 15 4-4.5 3.2 2.5 5-6 3 2' } },
    { tag: 'circle', attrs: { cx: 10.5, cy: 10.5, r: 0.9, fill: 'currentColor', stroke: 'none' } },
  ],
  inspect: [
    { tag: 'circle', attrs: { cx: 10.5, cy: 10.5, r: 6.5 } },
    { tag: 'path', attrs: { d: 'm15.5 15.5 5.5 5.5M8 12.5v-1.5M10.5 12.5V9M13 12.5V8.5' } },
  ],
  run: [
    { tag: 'path', attrs: { d: 'M13.2 2.5 4.5 13.5h6.3l-1 8 8.7-11h-6.3z' } },
  ],
  play: [{ tag: 'path', attrs: { d: 'M7.5 5.2v13.6L19 12z' } }],
  stop: [{ tag: 'rect', attrs: { x: 6, y: 6, width: 12, height: 12, rx: 2 } }],
  plus: [{ tag: 'path', attrs: { d: 'M12 5v14M5 12h14' } }],
  trash: [
    { tag: 'path', attrs: { d: 'M4 7h16M9 7V4h6v3M6.2 7l1 13h9.6l1-13M10 11v5.5M14 11v5.5' } },
  ],
  save: [
    { tag: 'path', attrs: { d: 'M5 3.5h11l3 3V21H5z' } },
    { tag: 'path', attrs: { d: 'M8 3.5V9h7.5V3.5M8 21v-7h8v7' } },
  ],
  folder: [
    { tag: 'path', attrs: { d: 'M3 7a2 2 0 0 1 2-2h5l2 2h7a2 2 0 0 1 2 2v8a2 2 0 0 1-2 2H5a2 2 0 0 1-2-2z' } },
  ],
  file: [
    { tag: 'path', attrs: { d: 'M6 3h8l4 4v14H6z' } },
    { tag: 'path', attrs: { d: 'M14 3v4h4M9 12h6M9 16h6' } },
  ],
  search: [
    { tag: 'circle', attrs: { cx: 11, cy: 11, r: 7 } },
    { tag: 'path', attrs: { d: 'm16.5 16.5 4.5 4.5' } },
  ],
  settings: [
    { tag: 'path', attrs: { d: 'M4 6h8M17 6h3M4 12h2M11 12h9M4 18h6M15 18h5' } },
    { tag: 'circle', attrs: { cx: 15, cy: 6, r: 2 } },
    { tag: 'circle', attrs: { cx: 8.5, cy: 12, r: 2 } },
    { tag: 'circle', attrs: { cx: 13.5, cy: 18, r: 2 } },
  ],
  sun: [
    { tag: 'circle', attrs: { cx: 12, cy: 12, r: 4 } },
    { tag: 'path', attrs: { d: 'M12 2v2M12 20v2M4.93 4.93l1.42 1.42M17.65 17.65l1.42 1.42M2 12h2M20 12h2M4.93 19.07l1.42-1.42M17.65 6.35l1.42-1.42' } },
  ],
  moon: [
    { tag: 'path', attrs: { d: 'M20.2 14.6A8.6 8.6 0 0 1 9.4 3.8a8.6 8.6 0 1 0 10.8 10.8z' } },
  ],
  chevron: [{ tag: 'path', attrs: { d: 'm6 9 6 6 6-6' } }],
  'chevron-up': [{ tag: 'path', attrs: { d: 'm6 15 6-6 6 6' } }],
  'chevron-down': [{ tag: 'path', attrs: { d: 'm6 9 6 6 6-6' } }],
  'chevron-left': [{ tag: 'path', attrs: { d: 'm15 6-6 6 6 6' } }],
  'chevron-right': [{ tag: 'path', attrs: { d: 'm9 6 6 6-6 6' } }],
  close: [{ tag: 'path', attrs: { d: 'M6 6l12 12M18 6 6 18' } }],
  check: [{ tag: 'path', attrs: { d: 'm5 12.5 5 5 9-10' } }],
  error: [
    { tag: 'circle', attrs: { cx: 12, cy: 12, r: 9 } },
    { tag: 'path', attrs: { d: 'm9 9 6 6M15 9l-6 6' } },
  ],
  warning: [
    { tag: 'path', attrs: { d: 'M12 3 2.8 19a1.4 1.4 0 0 0 1.2 2h16a1.4 1.4 0 0 0 1.2-2z' } },
    { tag: 'path', attrs: { d: 'M12 9v5' } },
    { tag: 'circle', attrs: { cx: 12, cy: 17.4, r: 1, fill: 'currentColor', stroke: 'none' } },
  ],
  info: [
    { tag: 'circle', attrs: { cx: 12, cy: 12, r: 9 } },
    { tag: 'path', attrs: { d: 'M12 11v6M12 7.5h.01' } },
  ],
  refresh: [
    { tag: 'path', attrs: { d: 'M20 12a8 8 0 1 1-2.34-5.66M20 4v5h-5' } },
  ],
  download: [
    { tag: 'path', attrs: { d: 'M12 3v12M7 10l5 5 5-5M4 20h16' } },
  ],
  upload: [
    { tag: 'path', attrs: { d: 'M12 16V4M7 9l5-5 5 5M4 20h16' } },
  ],
  'zoom-in': [
    { tag: 'circle', attrs: { cx: 11, cy: 11, r: 7 } },
    { tag: 'path', attrs: { d: 'm16.5 16.5 4.5 4.5M8 11h6M11 8v6' } },
  ],
  'zoom-out': [
    { tag: 'circle', attrs: { cx: 11, cy: 11, r: 7 } },
    { tag: 'path', attrs: { d: 'm16.5 16.5 4.5 4.5M8 11h6' } },
  ],
  fit: [
    { tag: 'path', attrs: { d: 'M4 9V4h5M15 4h5v5M20 15v5h-5M9 20H4v-5' } },
    { tag: 'rect', attrs: { x: 8, y: 8, width: 8, height: 8, rx: 1.5 } },
  ],
  undo: [
    { tag: 'path', attrs: { d: 'M9 14 4 9l5-5M4 9h9a7 7 0 0 1 7 7v3' } },
  ],
  redo: [
    { tag: 'path', attrs: { d: 'm15 14 5-5-5-5M20 9h-9a7 7 0 0 0-7 7v3' } },
  ],
  link: [
    { tag: 'path', attrs: { d: 'M10 13a5 5 0 0 0 7.54.54l3-3a5 5 0 0 0-7.07-7.07l-1.72 1.71' } },
    { tag: 'path', attrs: { d: 'M14 11a5 5 0 0 0-7.54-.54l-3 3a5 5 0 0 0 7.07 7.07l1.71-1.71' } },
  ],
  layers: [
    { tag: 'path', attrs: { d: 'm12 3 9 5-9 5-9-5z' } },
    { tag: 'path', attrs: { d: 'm3 12 9 5 9-5M3 16l9 5 9-5' } },
  ],
  cpu: [
    { tag: 'rect', attrs: { x: 6, y: 6, width: 12, height: 12, rx: 2 } },
    { tag: 'rect', attrs: { x: 9.5, y: 9.5, width: 5, height: 5, rx: 1 } },
    { tag: 'path', attrs: { d: 'M9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4' } },
  ],
  terminal: [
    { tag: 'path', attrs: { d: 'm4 7 5 5-5 5M12 17h8' } },
  ],
  menu: [{ tag: 'path', attrs: { d: 'M4 7h16M4 12h16M4 17h16' } }],
  'panel-left': [
    { tag: 'rect', attrs: { x: 3, y: 4, width: 18, height: 16, rx: 2.5 } },
    { tag: 'path', attrs: { d: 'M9 4v16' } },
  ],
  'panel-right': [
    { tag: 'rect', attrs: { x: 3, y: 4, width: 18, height: 16, rx: 2.5 } },
    { tag: 'path', attrs: { d: 'M15 4v16' } },
  ],
  command: [
    { tag: 'path', attrs: { d: 'M9 6a3 3 0 1 0-3 3h12a3 3 0 1 0-3-3v12a3 3 0 1 0 3-3H6a3 3 0 1 0 3 3z' } },
  ],
  copy: [
    { tag: 'rect', attrs: { x: 9, y: 9, width: 11, height: 11, rx: 2 } },
    { tag: 'path', attrs: { d: 'M5 15H4a1 1 0 0 1-1-1V4a1 1 0 0 1 1-1h10a1 1 0 0 1 1 1v1' } },
  ],
  external: [
    { tag: 'path', attrs: { d: 'M14 4h6v6M20 4l-9 9M18 14v5a1 1 0 0 1-1 1H5a1 1 0 0 1-1-1V7a1 1 0 0 1 1-1h5' } },
  ],
  'arrow-right': [{ tag: 'path', attrs: { d: 'M5 12h14M13 6l6 6-6 6' } }],
  'arrow-up-right': [{ tag: 'path', attrs: { d: 'M7 17 17 7M8 7h9v9' } }],
};

export const iconNames = Object.keys(iconDefs) as IconName[];

export interface IconOptions {
  /** Rendered size in px (default 20). */
  size?: number | string;
  className?: string;
  strokeWidth?: number;
  /** Accessible label. When omitted the icon is decorative (aria-hidden). */
  label?: string;
}

export function isIconName(value: unknown): value is IconName {
  return typeof value === 'string' && Object.prototype.hasOwnProperty.call(iconDefs, value);
}

/** Build an inline SVG icon. */
export function icon(name: IconName, options: IconOptions = {}): SVGSVGElement {
  const { size = 20, className, strokeWidth = 1.75, label } = options;
  const classes = className ? `qw-icon ${className}` : 'qw-icon';
  const root = svg('svg', {
    xmlns: 'http://www.w3.org/2000/svg',
    viewBox: '0 0 24 24',
    width: size,
    height: size,
    fill: 'none',
    stroke: 'currentColor',
    'stroke-width': strokeWidth,
    'stroke-linecap': 'round',
    'stroke-linejoin': 'round',
    class: classes,
    focusable: 'false',
    'data-icon': name,
    ...(label ? { role: 'img', 'aria-label': label } : { 'aria-hidden': 'true' }),
  });

  if (label) {
    root.appendChild(svg('title', null, label));
  }

  for (const primitive of iconDefs[name]) {
    const attrs: Record<string, string | number> = { ...primitive.attrs };
    // Numeric coordinates on the 24 grid stay unitless.
    root.appendChild(svg(primitive.tag, attrs));
  }
  return root;
}

/** Convenience alias. */
export const Icon = icon;

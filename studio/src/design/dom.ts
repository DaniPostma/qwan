/**
 * Tiny typed DOM builder used across QWAN Studio.
 * No innerHTML, no runtime dependencies: elements are created with
 * createElement / createElementNS and text is always inserted as text nodes.
 */

export type Child = Node | string | number | boolean | null | undefined | Child[];
export type Props = Record<string, unknown> | null | undefined;
export type EventCallback = (event: Event) => void;

const HTML_NS = 'http://www.w3.org/1999/xhtml';
const SVG_NS = 'http://www.w3.org/2000/svg';

let idCounter = 0;

/** Collision-free id for aria wiring inside a page session. */
export function uid(prefix = 'qw'): string {
  idCounter += 1;
  return `${prefix}-${idCounter.toString(36)}`;
}

/** Join conditional class names. */
export function cx(...parts: Array<string | false | null | undefined | Record<string, boolean>>): string {
  const out: string[] = [];
  for (const part of parts) {
    if (!part) continue;
    if (typeof part === 'string') {
      out.push(part);
    } else {
      for (const [name, enabled] of Object.entries(part)) {
        if (enabled) out.push(name);
      }
    }
  }
  return out.join(' ');
}

/** Append text, nodes, or arbitrarily nested arrays; skips nullish and booleans. */
export function appendChildren(parent: Node, ...children: Child[]): void {
  for (const child of children) {
    if (child === null || child === undefined || typeof child === 'boolean') continue;
    if (Array.isArray(child)) {
      appendChildren(parent, ...child);
    } else if (child instanceof Node) {
      parent.appendChild(child);
    } else {
      parent.appendChild(parent.ownerDocument.createTextNode(String(child)));
    }
  }
}

/** Remove all children of a node. */
export function clear(node: Element | DocumentFragment): void {
  while (node.firstChild) node.removeChild(node.firstChild);
}

/** Replace a node's children with new content. */
export function setChildren(node: Element | DocumentFragment, ...children: Child[]): void {
  clear(node);
  appendChildren(node, ...children);
}

function isPlainObject(value: unknown): value is Record<string, unknown> {
  return typeof value === 'object' && value !== null && !Array.isArray(value);
}

function applyStyle(node: Element, value: unknown): void {
  if (value === null || value === undefined || value === false) {
    node.removeAttribute('style');
    return;
  }
  if (typeof value === 'string') {
    node.setAttribute('style', value);
    return;
  }
  if (!isPlainObject(value)) return;
  for (const [key, raw] of Object.entries(value)) {
    if (raw === null || raw === undefined) continue;
    const cssKey = key.startsWith('--') ? key : key.replace(/[A-Z]/g, (m) => `-${m.toLowerCase()}`);
    try {
      (node as HTMLElement).style.setProperty(cssKey, String(raw));
    } catch {
      // ignore invalid style property
    }
  }
}

function applyDataset(node: Element, value: unknown): void {
  if (!isPlainObject(value)) return;
  const dataset = (node as HTMLElement).dataset;
  for (const [key, raw] of Object.entries(value)) {
    if (raw === null || raw === undefined || raw === false) {
      delete dataset[key];
    } else if (raw === true) {
      dataset[key] = '';
    } else {
      dataset[key] = String(raw);
    }
  }
}

function eventNameFromProp(key: string): string {
  // onClick -> click, onDblClick -> dblclick, onKeyDown -> keydown
  return key.slice(2).toLowerCase();
}

function applyProps(node: Element, props: Props, namespace: 'html' | 'svg', refs: Array<(el: Element) => void>): void {
  if (!props) return;
  for (const [key, value] of Object.entries(props)) {
    if (value === undefined) continue;

    if (key === 'ref') {
      if (typeof value === 'function') refs.push(value as (el: Element) => void);
      continue;
    }
    if (key === 'class' || key === 'className') {
      const className = value === null || value === false ? '' : String(value);
      if (namespace === 'svg') node.setAttribute('class', className);
      else (node as HTMLElement).className = className;
      continue;
    }
    if (key === 'style') {
      applyStyle(node, value);
      continue;
    }
    if (key === 'dataset' || key === 'data') {
      applyDataset(node, value);
      continue;
    }
    if (key === 'text') {
      node.textContent = value === null || value === false ? '' : String(value);
      continue;
    }
    if (key === 'on' && isPlainObject(value)) {
      for (const [event, handler] of Object.entries(value)) {
        if (typeof handler === 'function') node.addEventListener(event, handler as EventListener);
      }
      continue;
    }
    if (key.length > 2 && key.startsWith('on') && typeof value === 'function') {
      // Guard against props like "only": require an uppercase third character (onClick, onInput, ...).
      const third = key.charAt(2);
      if (third >= 'A' && third <= 'Z') {
        node.addEventListener(eventNameFromProp(key), value as EventListener);
        continue;
      }
    }

    const isAttributeOnly =
      key.includes('-') ||
      key.startsWith('aria') ||
      key.startsWith('data') ||
      key === 'role' ||
      key === 'for' ||
      key === 'htmlFor' ||
      key === 'tabindex' ||
      key === 'viewBox' ||
      key === 'xmlns' ||
      key === 'colspan' ||
      key === 'rowspan' ||
      key === 'readonly' ||
      key === 'maxlength' ||
      key === 'minlength' ||
      key === 'autocomplete' ||
      key === 'autofocus' ||
      key === 'spellcheck' ||
      key === 'contenteditable' ||
      key === 'draggable' ||
      key === 'fill' ||
      key === 'stroke' ||
      key === 'd' ||
      key === 'cx' ||
      key === 'cy' ||
      key === 'r' ||
      key === 'rx' ||
      key === 'ry' ||
      key === 'x' ||
      key === 'y' ||
      key === 'x1' ||
      key === 'x2' ||
      key === 'y1' ||
      key === 'y2' ||
      key === 'points' ||
      key === 'width' ||
      key === 'height' ||
      key === 'transform';

    const attributeName = key === 'htmlFor' ? 'for' : key;

    if (value === null || value === false) {
      if (namespace === 'svg' || isAttributeOnly || !(attributeName in node)) {
        node.removeAttribute(attributeName);
      } else {
        try {
          (node as unknown as Record<string, unknown>)[attributeName] = value;
        } catch {
          node.removeAttribute(attributeName);
        }
      }
      continue;
    }

    if (namespace === 'svg' || isAttributeOnly) {
      node.setAttribute(attributeName, value === true ? '' : String(value));
      continue;
    }

    if (attributeName in node) {
      try {
        (node as unknown as Record<string, unknown>)[attributeName] = value;
        continue;
      } catch {
        // fall through to attribute
      }
    }
    node.setAttribute(attributeName, value === true ? '' : String(value));
  }
}

/**
 * Create an HTML element.
 *
 *   h('button', { class: 'qw-btn', onClick: () => {} }, 'Run')
 *   h('div', { class: 'row' }, [h('span', null, 'a'), 'b'])
 *
 * Supported props: class/className, style (string or object), dataset, text,
 * on* event handlers, on: { event: handler }, ref, plus any attribute/property.
 * Boolean false / null removes attributes. `innerHTML` is intentionally unsupported.
 */
export function h<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  props?: Props,
  ...children: Child[]
): HTMLElementTagNameMap[K];
export function h(tag: string, props?: Props, ...children: Child[]): HTMLElement;
export function h(tag: string, props?: Props, ...children: Child[]): HTMLElement {
  const doc = document;
  const node = doc.createElementNS(HTML_NS, tag) as HTMLElement;
  const refs: Array<(el: Element) => void> = [];
  applyProps(node, props, 'html', refs);
  appendChildren(node, ...children);
  for (const ref of refs) ref(node);
  return node;
}

/** Alias for {@link h}. */
export const el = h;

/** Create an SVG element in the SVG namespace. Attribute names are preserved as given. */
export function svg<K extends keyof SVGElementTagNameMap>(
  tag: K,
  props?: Props,
  ...children: Child[]
): SVGElementTagNameMap[K];
export function svg(tag: string, props?: Props, ...children: Child[]): SVGElement;
export function svg(tag: string, props?: Props, ...children: Child[]): SVGElement {
  const node = document.createElementNS(SVG_NS, tag);
  const refs: Array<(el: Element) => void> = [];
  applyProps(node, props, 'svg', refs);
  appendChildren(node, ...children);
  for (const ref of refs) ref(node);
  return node;
}

/** Create a DocumentFragment from children. */
export function frag(...children: Child[]): DocumentFragment {
  const fragment = document.createDocumentFragment();
  appendChildren(fragment, ...children);
  return fragment;
}

/** Add an event listener and return its disposer. */
export function listen<E extends Event = Event>(
  target: EventTarget,
  type: string,
  handler: (event: E) => void,
  options?: boolean | AddEventListenerOptions,
): () => void {
  const listener = handler as EventListener;
  target.addEventListener(type, listener, options);
  return () => target.removeEventListener(type, listener, options);
}

export function isPlainLeftClick(event: MouseEvent): boolean {
  return event.button === 0 && !event.metaKey && !event.ctrlKey && !event.shiftKey && !event.altKey;
}

/** True when keyboard input is currently targeting a typing surface. */
export function isEditableTarget(target: EventTarget | null): boolean {
  if (!(target instanceof Element)) return false;
  if (target instanceof HTMLInputElement) {
    const type = (target.type || 'text').toLowerCase();
    return !['button', 'checkbox', 'radio', 'range', 'color', 'file', 'image', 'reset', 'submit'].includes(type);
  }
  if (target instanceof HTMLTextAreaElement || target instanceof HTMLSelectElement) return true;
  if (target instanceof HTMLElement && target.isContentEditable) return true;
  return target.closest('[contenteditable="true"]') !== null;
}

/** Clamp a number to [min, max]. */
export function clamp(value: number, min: number, max: number): number {
  return Math.min(max, Math.max(min, value));
}

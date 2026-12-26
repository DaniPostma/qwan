/**
 * QWAN Studio primitives — typed DOM factories with no framework and no innerHTML.
 * Styling lives in design/components.css; every interactive primitive is
 * keyboard accessible and exposes appropriate ARIA semantics.
 */

import {
  appendChildren,
  clamp,
  clear,
  cx,
  h,
  setChildren,
  uid,
  type Child,
} from './dom.js';
import { icon as renderIcon, type IconName } from './icons.js';
import { storageGet, storageSet } from './storage.js';
import type { ControlSize, Tone } from './tokens.js';

export type { Child } from './dom.js';
export type { Tone, ControlSize } from './tokens.js';

export type ButtonVariant = 'primary' | 'secondary' | 'ghost' | 'danger' | 'outline';
export type TooltipPlacement = 'top' | 'bottom' | 'left' | 'right';

const TONE_ICON: Record<Tone, IconName> = {
  neutral: 'info',
  accent: 'info',
  success: 'check',
  warning: 'warning',
  danger: 'error',
  info: 'info',
};

function iconSize(size: ControlSize = 'md'): number {
  return size === 'sm' ? 15 : size === 'lg' ? 19 : 17;
}

function iconNode(spec: IconName | Node | undefined, size: ControlSize = 'md'): Node | null {
  if (!spec) return null;
  if (typeof spec === 'string') return renderIcon(spec, { size: iconSize(size) });
  return spec;
}

function toError(error: unknown): Error {
  return error instanceof Error ? error : new Error(String(error));
}

/* ------------------------------------------------------------------ */
/* Tooltip                                                             */
/* ------------------------------------------------------------------ */

export interface TooltipOptions {
  content: string;
  placement?: TooltipPlacement;
  /** Delay in ms before showing on hover (default 350). Focus shows immediately. */
  delay?: number;
  /** Boolean or predicate; when false the tooltip is suppressed. */
  enabled?: boolean | (() => boolean);
}

export interface TooltipHandle {
  setContent(content: string): void;
  setPlacement(placement: TooltipPlacement): void;
  setEnabled(enabled: boolean | (() => boolean)): void;
  destroy(): void;
}

let globalTooltip: HTMLDivElement | null = null;
let activeTooltip: { target: HTMLElement; id: string; previous: string | null } | null = null;

function ensureTooltipElement(): HTMLDivElement {
  if (globalTooltip && globalTooltip.isConnected) return globalTooltip;
  globalTooltip = h('div', {
    class: 'qw-tooltip',
    id: uid('qw-tip'),
    role: 'tooltip',
    hidden: true,
  });
  document.body.appendChild(globalTooltip);
  return globalTooltip;
}

function placeTooltip(target: HTMLElement, tooltip: HTMLDivElement, placement: TooltipPlacement): void {
  const gap = 8;
  const pad = 8;
  const rect = target.getBoundingClientRect();
  tooltip.style.left = '0px';
  tooltip.style.top = '0px';
  const tip = tooltip.getBoundingClientRect();
  let x = rect.left + rect.width / 2 - tip.width / 2;
  let y = rect.top - tip.height - gap;
  if (placement === 'bottom') {
    y = rect.bottom + gap;
  } else if (placement === 'left') {
    x = rect.left - tip.width - gap;
    y = rect.top + rect.height / 2 - tip.height / 2;
  } else if (placement === 'right') {
    x = rect.right + gap;
    y = rect.top + rect.height / 2 - tip.height / 2;
  }
  const maxX = Math.max(pad, window.innerWidth - tip.width - pad);
  const maxY = Math.max(pad, window.innerHeight - tip.height - pad);
  tooltip.style.left = `${Math.round(clamp(x, pad, maxX))}px`;
  tooltip.style.top = `${Math.round(clamp(y, pad, maxY))}px`;
}

/** Immediately dismiss any visible tooltip. */
export function hideTooltip(): void {
  if (activeTooltip) {
    const { target, id, previous } = activeTooltip;
    if (previous === null) target.removeAttribute('aria-describedby');
    else target.setAttribute('aria-describedby', previous);
    activeTooltip = null;
  }
  if (globalTooltip) {
    globalTooltip.classList.remove('is-visible');
    globalTooltip.hidden = true;
  }
}

function showTooltip(target: HTMLElement, content: string, placement: TooltipPlacement): void {
  if (!target.isConnected) return;
  const tooltip = ensureTooltipElement();
  if (activeTooltip && activeTooltip.target !== target) hideTooltip();
  if (!activeTooltip) {
    const previous = target.getAttribute('aria-describedby');
    const ids = previous ? previous.split(/\s+/).filter((v) => v && v !== tooltip.id) : [];
    ids.push(tooltip.id);
    target.setAttribute('aria-describedby', ids.join(' '));
    activeTooltip = { target, id: tooltip.id, previous };
  }
  tooltip.textContent = content;
  tooltip.hidden = false;
  tooltip.classList.remove('is-visible');
  placeTooltip(target, tooltip, placement);
  requestAnimationFrame(() => {
    if (activeTooltip && activeTooltip.target === target && !tooltip.hidden) {
      tooltip.classList.add('is-visible');
    }
  });
}

/**
 * Attach a floating tooltip to an existing element. Returns a handle so
 * dynamic labels can be updated without re-attaching listeners.
 */
export function Tooltip(target: HTMLElement, options: TooltipOptions): TooltipHandle {
  let content = options.content;
  let placement: TooltipPlacement = options.placement ?? 'top';
  let delay = options.delay ?? 350;
  let enabled: boolean | (() => boolean) = options.enabled ?? true;
  let timer: ReturnType<typeof setTimeout> | null = null;

  const isEnabled = (): boolean => (typeof enabled === 'function' ? enabled() : enabled);
  const cancel = (): void => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };
  const show = (immediate = false): void => {
    if (!isEnabled() || !content) return;
    cancel();
    const run = (): void => showTooltip(target, content, placement);
    if (immediate || delay <= 0) run();
    else timer = setTimeout(run, delay);
  };
  const hide = (): void => {
    cancel();
    if (activeTooltip && activeTooltip.target === target) hideTooltip();
  };

  const onEnter = (): void => show(false);
  const onLeave = (): void => hide();
  const onFocus = (): void => show(true);
  const onBlur = (): void => hide();
  const onPointerDown = (): void => hide();
  const onKeyDown = (event: KeyboardEvent): void => {
    if (event.key === 'Escape') hide();
  };
  const onViewportChange = (): void => hide();

  target.addEventListener('mouseenter', onEnter);
  target.addEventListener('mouseleave', onLeave);
  target.addEventListener('focus', onFocus);
  target.addEventListener('blur', onBlur);
  target.addEventListener('pointerdown', onPointerDown);
  target.addEventListener('keydown', onKeyDown);
  window.addEventListener('scroll', onViewportChange, true);
  window.addEventListener('resize', onViewportChange);

  return {
    setContent(next: string): void {
      content = next;
      if (activeTooltip && activeTooltip.target === target) {
        if (next) showTooltip(target, next, placement);
        else hideTooltip();
      }
    },
    setPlacement(next: TooltipPlacement): void {
      placement = next;
      if (activeTooltip && activeTooltip.target === target) showTooltip(target, content, placement);
    },
    setEnabled(next: boolean | (() => boolean)): void {
      enabled = next;
      if (!isEnabled()) hide();
    },
    destroy(): void {
      hide();
      cancel();
      target.removeEventListener('mouseenter', onEnter);
      target.removeEventListener('mouseleave', onLeave);
      target.removeEventListener('focus', onFocus);
      target.removeEventListener('blur', onBlur);
      target.removeEventListener('pointerdown', onPointerDown);
      target.removeEventListener('keydown', onKeyDown);
      window.removeEventListener('scroll', onViewportChange, true);
      window.removeEventListener('resize', onViewportChange);
    },
  };
}

/* ------------------------------------------------------------------ */
/* Button + IconButton                                                 */
/* ------------------------------------------------------------------ */

export interface ButtonOptions {
  label?: Child;
  /** Alias for label. */
  children?: Child;
  variant?: ButtonVariant;
  size?: ControlSize;
  icon?: IconName | Node;
  iconAfter?: IconName | Node;
  loading?: boolean;
  disabled?: boolean;
  block?: boolean;
  type?: 'button' | 'submit' | 'reset';
  title?: string;
  ariaLabel?: string;
  className?: string;
  id?: string;
  onClick?: (event: MouseEvent, button: HTMLButtonElement) => void;
}

export function setButtonLoading(button: HTMLButtonElement, loading: boolean): void {
  const originallyDisabled = button.dataset.qwDisabled === 'true';
  button.dataset.loading = loading ? 'true' : 'false';
  button.disabled = loading || originallyDisabled;
  button.setAttribute('aria-busy', loading ? 'true' : 'false');
  const spinner = button.querySelector<HTMLElement>('.qw-btn__spinner');
  if (spinner) spinner.hidden = !loading;
}

export function Button(options: ButtonOptions = {}): HTMLButtonElement {
  const {
    label,
    children,
    variant = 'secondary',
    size = 'md',
    icon,
    iconAfter,
    loading = false,
    disabled = false,
    block = false,
    type = 'button',
    title,
    ariaLabel,
    className,
    id,
    onClick,
  } = options;

  const content = label !== undefined ? label : children;
  const button = h('button', {
    type,
    id,
    title,
    class: cx('qw-btn', `qw-btn--${variant}`, `qw-btn--${size}`, block && 'qw-btn--block', loading && 'is-loading', className),
    disabled: disabled || loading,
    'aria-label': ariaLabel,
    'aria-busy': loading ? 'true' : 'false',
    'data-loading': loading ? 'true' : 'false',
    'data-qw-disabled': disabled ? 'true' : 'false',
    onClick: (event: Event) => onClick?.(event as MouseEvent, button),
  }) as HTMLButtonElement;

  const before = iconNode(icon, size);
  if (before) button.appendChild(h('span', { class: 'qw-btn__icon', 'aria-hidden': 'true' }, before));
  button.appendChild(h('span', { class: 'qw-btn__spinner', 'aria-hidden': 'true', hidden: !loading }));
  if (content !== undefined && content !== null) {
    button.appendChild(h('span', { class: 'qw-btn__label' }, content));
  }
  const after = iconNode(iconAfter, size);
  if (after) button.appendChild(h('span', { class: 'qw-btn__icon qw-btn__icon--after', 'aria-hidden': 'true' }, after));
  button.disabled = disabled || loading;
  return button;
}

export interface IconButtonOptions {
  icon: IconName;
  /** Required accessible name; also used as the default tooltip. */
  label: string;
  variant?: ButtonVariant;
  size?: ControlSize;
  active?: boolean;
  /** When provided, sets aria-pressed (use for toggle buttons). */
  pressed?: boolean;
  disabled?: boolean;
  loading?: boolean;
  className?: string;
  id?: string;
  tooltip?: string | false;
  tooltipPlacement?: TooltipPlacement;
  onClick?: (event: MouseEvent, button: HTMLButtonElement) => void;
}

export function IconButton(options: IconButtonOptions): HTMLButtonElement {
  const {
    icon,
    label,
    variant = 'ghost',
    size = 'md',
    active = false,
    pressed,
    disabled = false,
    loading = false,
    className,
    id,
    tooltip = label,
    tooltipPlacement = 'top',
    onClick,
  } = options;

  const button = h('button', {
    type: 'button',
    id,
    class: cx('qw-icon-btn', `qw-icon-btn--${variant}`, `qw-icon-btn--${size}`, (active || pressed === true) && 'is-active', className),
    disabled: disabled || loading,
    'aria-label': label,
    'aria-pressed': pressed === undefined ? undefined : pressed ? 'true' : 'false',
    'aria-busy': loading ? 'true' : 'false',
    onClick: (event: Event) => onClick?.(event as MouseEvent, button),
  }) as HTMLButtonElement;

  if (loading) {
    button.appendChild(Spinner({ size: size === 'lg' ? 'md' : 'sm', label: label }));
  } else {
    button.appendChild(renderIcon(icon, { size: size === 'sm' ? 16 : size === 'lg' ? 21 : 18 }));
  }
  if (tooltip !== false) Tooltip(button, { content: tooltip, placement: tooltipPlacement });
  return button;
}

/* ------------------------------------------------------------------ */
/* Input + Select                                                      */
/* ------------------------------------------------------------------ */

export interface InputOptions {
  id?: string;
  name?: string;
  type?: 'text' | 'search' | 'number' | 'password' | 'email' | 'url' | 'tel';
  value?: string | number;
  placeholder?: string;
  disabled?: boolean;
  readOnly?: boolean;
  required?: boolean;
  size?: ControlSize;
  mono?: boolean;
  className?: string;
  ariaLabel?: string;
  autocomplete?: string;
  spellcheck?: boolean;
  min?: number | string;
  max?: number | string;
  step?: number | string;
  maxLength?: number;
  onInput?: (value: string, event: Event) => void;
  onChange?: (value: string, event: Event) => void;
  onKeyDown?: (event: KeyboardEvent) => void;
}

export function Input(options: InputOptions = {}): HTMLInputElement {
  const {
    id,
    name,
    type = 'text',
    value,
    placeholder,
    disabled = false,
    readOnly = false,
    required = false,
    size = 'md',
    mono = false,
    className,
    ariaLabel,
    autocomplete,
    spellcheck,
    min,
    max,
    step,
    maxLength,
    onInput,
    onChange,
    onKeyDown,
  } = options;

  const input = h('input', {
    id,
    name,
    type,
    class: cx('qw-input', `qw-input--${size}`, mono && 'qw-input--mono', className),
    placeholder,
    disabled,
    readOnly,
    required,
    'aria-label': ariaLabel,
    autocomplete,
    spellcheck,
    min,
    max,
    step,
    maxlength: maxLength,
    value: value === undefined ? undefined : String(value),
    onInput: (event: Event) => onInput?.((event.currentTarget as HTMLInputElement).value, event),
    onChange: (event: Event) => onChange?.((event.currentTarget as HTMLInputElement).value, event),
    onKeyDown: (event: Event) => onKeyDown?.(event as KeyboardEvent),
  }) as HTMLInputElement;
  return input;
}

export interface SelectOption {
  value: string;
  label: string;
  disabled?: boolean;
}

export interface SelectOptions {
  options: SelectOption[];
  value?: string;
  placeholder?: string;
  disabled?: boolean;
  size?: ControlSize;
  className?: string;
  id?: string;
  name?: string;
  ariaLabel?: string;
  required?: boolean;
  onChange?: (value: string, event: Event) => void;
}

export function Select(options: SelectOptions): HTMLSelectElement {
  const { options: items, value, placeholder, disabled = false, size = 'md', className, id, name, ariaLabel, required = false, onChange } = options;
  const select = h('select', {
    id,
    name,
    class: cx('qw-select', `qw-select--${size}`, className),
    disabled,
    'aria-label': ariaLabel,
    required,
    onChange: (event: Event) => onChange?.((event.currentTarget as HTMLSelectElement).value, event),
  }) as HTMLSelectElement;

  if (placeholder !== undefined) {
    select.appendChild(h('option', { value: '', disabled: true, hidden: true }, placeholder));
  }
  for (const item of items) {
    select.appendChild(h('option', { value: item.value, disabled: !!item.disabled }, item.label));
  }
  if (value !== undefined) select.value = value;
  else if (placeholder !== undefined) select.value = '';
  else if (items.length > 0) select.value = items[0].value;
  return select;
}

/** Replace the options of an existing Select and preserve/set its value. */
export function setSelectOptions(select: HTMLSelectElement, options: SelectOption[], value?: string): void {
  clear(select);
  for (const item of options) {
    select.appendChild(h('option', { value: item.value, disabled: !!item.disabled }, item.label));
  }
  if (value !== undefined) select.value = value;
  else if (options.some((item) => item.value === select.value)) select.value = select.value;
  else if (options.length > 0) select.value = options[0].value;
}

/* ------------------------------------------------------------------ */
/* Tabs                                                                */
/* ------------------------------------------------------------------ */

export interface TabItem {
  id: string;
  label: string;
  icon?: IconName;
  badge?: string | number;
  disabled?: boolean;
}

export interface TabsOptions {
  items: TabItem[];
  active?: string;
  ariaLabel?: string;
  variant?: 'underline' | 'pills';
  size?: 'sm' | 'md';
  className?: string;
  id?: string;
  onChange?: (id: string, tab: TabItem) => void;
}

export type TabsElement = HTMLDivElement & {
  setActive(id: string): void;
  getActive(): string;
};

export function Tabs(options: TabsOptions): TabsElement {
  const { items, active, ariaLabel = 'Tabs', variant = 'underline', size = 'md', className, id, onChange } = options;
  const baseId = id ?? uid('qw-tabs');
  const enabled = (): TabItem[] => items.filter((item) => !item.disabled);
  let activeId = active && items.some((t) => t.id === active && !t.disabled) ? active : (enabled()[0]?.id ?? '');

  const root = h('div', {
    id: baseId,
    role: 'tablist',
    'aria-label': ariaLabel,
    class: cx('qw-tabs', `qw-tabs--${variant}`, `qw-tabs--${size}`, className),
  }) as TabsElement;

  const buttons = new Map<string, HTMLButtonElement>();

  const setActive = (nextId: string, focus = false): void => {
    const next = items.find((item) => item.id === nextId && !item.disabled);
    if (!next) return;
    const changed = nextId !== activeId;
    activeId = nextId;
    for (const [itemId, button] of buttons) {
      const selected = itemId === activeId;
      button.setAttribute('aria-selected', selected ? 'true' : 'false');
      button.tabIndex = selected ? 0 : -1;
      button.classList.toggle('is-active', selected);
    }
    if (focus) buttons.get(nextId)?.focus();
    if (changed) onChange?.(nextId, next);
  };

  for (const item of items) {
    const button = h(
      'button',
      {
        type: 'button',
        role: 'tab',
        id: `${baseId}-tab-${item.id}`,
        class: cx('qw-tab', item.id === activeId && 'is-active'),
        disabled: !!item.disabled,
        'aria-selected': item.id === activeId ? 'true' : 'false',
        tabindex: item.id === activeId ? 0 : -1,
        'data-tab-id': item.id,
        onClick: () => setActive(item.id),
      },
      item.icon ? h('span', { class: 'qw-tab__icon', 'aria-hidden': 'true' }, renderIcon(item.icon, { size: 15 })) : null,
      h('span', { class: 'qw-tab__label' }, item.label),
      item.badge !== undefined ? h('span', { class: 'qw-tab__badge' }, item.badge) : null,
    ) as HTMLButtonElement;
    buttons.set(item.id, button);
    root.appendChild(button);
  }

  root.addEventListener('keydown', (event: KeyboardEvent) => {
    const order = enabled();
    if (order.length === 0) return;
    const current = order.findIndex((item) => item.id === activeId);
    let nextIndex = -1;
    if (event.key === 'ArrowRight' || event.key === 'ArrowDown') nextIndex = (current + 1) % order.length;
    else if (event.key === 'ArrowLeft' || event.key === 'ArrowUp') nextIndex = (current - 1 + order.length) % order.length;
    else if (event.key === 'Home') nextIndex = 0;
    else if (event.key === 'End') nextIndex = order.length - 1;
    if (nextIndex >= 0) {
      event.preventDefault();
      setActive(order[nextIndex].id, true);
    }
  });

  Object.assign(root, {
    setActive: (nextId: string) => setActive(nextId),
    getActive: () => activeId,
  });
  setActive(activeId);
  return root;
}

/* ------------------------------------------------------------------ */
/* Badge                                                               */
/* ------------------------------------------------------------------ */

export interface BadgeOptions {
  label?: Child;
  children?: Child;
  tone?: Tone;
  variant?: 'soft' | 'solid' | 'outline';
  size?: 'sm' | 'md';
  dot?: boolean;
  icon?: IconName;
  className?: string;
  title?: string;
}

export function Badge(options: BadgeOptions = {}): HTMLSpanElement {
  const { label, children, tone = 'neutral', variant = 'soft', size = 'sm', dot = false, icon, className, title } = options;
  const content = label !== undefined ? label : children;
  return h(
    'span',
    { class: cx('qw-badge', `qw-badge--${tone}`, `qw-badge--${variant}`, `qw-badge--${size}`, className), title },
    dot ? h('span', { class: 'qw-badge__dot', 'aria-hidden': 'true' }) : null,
    icon ? h('span', { class: 'qw-badge__icon', 'aria-hidden': 'true' }, renderIcon(icon, { size: 12, strokeWidth: 2 })) : null,
    content !== undefined && content !== null ? h('span', { class: 'qw-badge__label' }, content) : null,
  );
}

/* ------------------------------------------------------------------ */
/* Card                                                                */
/* ------------------------------------------------------------------ */

export interface CardOptions {
  title?: Child;
  subtitle?: Child;
  icon?: IconName;
  media?: Child;
  actions?: Child;
  children?: Child;
  footer?: Child;
  padding?: 'none' | 'sm' | 'md' | 'lg';
  tone?: 'default' | 'accent' | 'success' | 'warning' | 'danger';
  interactive?: boolean;
  selected?: boolean;
  className?: string;
  id?: string;
  ariaLabel?: string;
  onClick?: (event: MouseEvent | KeyboardEvent, card: HTMLElement) => void;
}

export function Card(options: CardOptions = {}): HTMLElement {
  const {
    title,
    subtitle,
    icon,
    media,
    actions,
    children,
    footer,
    padding = 'md',
    tone = 'default',
    interactive = false,
    selected = false,
    className,
    id,
    ariaLabel,
    onClick,
  } = options;
  const hasHeader = title !== undefined || subtitle !== undefined || icon !== undefined || actions !== undefined;
  const card = h('div', {
    id,
    class: cx('qw-card', `qw-card--${tone}`, `qw-card--pad-${padding}`, interactive && 'qw-card--interactive', selected && 'is-selected', className),
    role: interactive ? 'button' : undefined,
    tabindex: interactive ? 0 : undefined,
    'aria-label': ariaLabel,
    'aria-pressed': interactive ? (selected ? 'true' : 'false') : undefined,
    'data-selected': selected ? 'true' : undefined,
  });

  if (interactive) {
    card.addEventListener('click', (event) => onClick?.(event, card));
    card.addEventListener('keydown', (event) => {
      if (event.key === 'Enter' || event.key === ' ') {
        event.preventDefault();
        onClick?.(event, card);
      }
    });
  }

  if (media !== undefined && media !== null) card.appendChild(h('div', { class: 'qw-card__media' }, media));
  if (hasHeader) {
    card.appendChild(
      h(
        'div',
        { class: 'qw-card__header' },
        icon ? h('span', { class: 'qw-card__icon', 'aria-hidden': 'true' }, renderIcon(icon, { size: 18 })) : null,
        h(
          'div',
          { class: 'qw-card__heading' },
          title !== undefined && title !== null ? h('h3', { class: 'qw-card__title' }, title) : null,
          subtitle !== undefined && subtitle !== null ? h('p', { class: 'qw-card__subtitle' }, subtitle) : null,
        ),
        actions !== undefined && actions !== null ? h('div', { class: 'qw-card__actions' }, actions) : null,
      ),
    );
  }
  if (children !== undefined && children !== null) card.appendChild(h('div', { class: 'qw-card__body' }, children));
  if (footer !== undefined && footer !== null) card.appendChild(h('div', { class: 'qw-card__footer' }, footer));
  return card;
}

/* ------------------------------------------------------------------ */
/* Panel                                                               */
/* ------------------------------------------------------------------ */

export interface PanelOptions {
  title?: Child;
  subtitle?: Child;
  eyebrow?: string;
  icon?: IconName;
  actions?: Child;
  toolbar?: Child;
  children?: Child;
  footer?: Child;
  padding?: 'none' | 'sm' | 'md' | 'lg';
  className?: string;
  id?: string;
  ariaLabel?: string;
}

export type PanelElement = HTMLElement & {
  body: HTMLElement;
  header: HTMLElement | null;
  toolbar: HTMLElement | null;
  footer: HTMLElement | null;
};

export function Panel(options: PanelOptions = {}): PanelElement {
  const {
    title,
    subtitle,
    eyebrow,
    icon,
    actions,
    toolbar,
    children,
    footer,
    padding = 'md',
    className,
    id,
    ariaLabel,
  } = options;
  const root = h('section', { id, class: cx('qw-panel', className), 'aria-label': ariaLabel }) as PanelElement;
  let header: HTMLElement | null = null;
  let toolbarEl: HTMLElement | null = null;
  let footerEl: HTMLElement | null = null;

  if (title !== undefined || subtitle !== undefined || eyebrow !== undefined || icon !== undefined || actions !== undefined) {
    header = h(
      'header',
      { class: 'qw-panel__header' },
      icon ? h('span', { class: 'qw-panel__icon', 'aria-hidden': 'true' }, renderIcon(icon, { size: 18 })) : null,
      h(
        'div',
        { class: 'qw-panel__heading' },
        eyebrow ? h('p', { class: 'qw-panel__eyebrow' }, eyebrow) : null,
        title !== undefined && title !== null ? h('h2', { class: 'qw-panel__title' }, title) : null,
        subtitle !== undefined && subtitle !== null ? h('p', { class: 'qw-panel__subtitle' }, subtitle) : null,
      ),
      actions !== undefined && actions !== null ? h('div', { class: 'qw-panel__actions' }, actions) : null,
    );
    root.appendChild(header);
  }
  if (toolbar !== undefined && toolbar !== null) {
    toolbarEl = h('div', { class: 'qw-panel__toolbar' }, toolbar);
    root.appendChild(toolbarEl);
  }
  const body = h('div', { class: cx('qw-panel__body', `qw-panel__body--pad-${padding}`) });
  if (children !== undefined && children !== null) body.appendChild(h('div', { class: 'qw-panel__content' }, children));
  root.appendChild(body);
  if (footer !== undefined && footer !== null) {
    footerEl = h('footer', { class: 'qw-panel__footer' }, footer);
    root.appendChild(footerEl);
  }

  root.body = body;
  root.header = header;
  root.toolbar = toolbarEl;
  root.footer = footerEl;
  return root;
}

/* ------------------------------------------------------------------ */
/* SplitPane                                                           */
/* ------------------------------------------------------------------ */

export interface SplitPaneOptions {
  primary: Child;
  secondary: Child;
  /** horizontal = side by side panes; vertical = stacked panes. */
  direction?: 'horizontal' | 'vertical';
  /** Primary pane size as a percentage (default 55). */
  initialPercent?: number;
  min?: number;
  max?: number;
  /** When set, the ratio is persisted in localStorage under this key. */
  storageKey?: string;
  className?: string;
  ariaLabel?: string;
}

export type SplitPaneElement = HTMLDivElement & {
  setRatio(percent: number): void;
  getRatio(): number;
};

function readStoredRatio(key: string | undefined): number | null {
  if (!key) return null;
  const raw = storageGet(key);
  if (raw === null) return null;
  const value = Number(raw);
  return Number.isFinite(value) ? value : null;
}

export function SplitPane(options: SplitPaneOptions): SplitPaneElement {
  const { primary, secondary, direction = 'horizontal', initialPercent = 55, min = 20, max = 80, storageKey, className, ariaLabel = 'Resize panes' } = options;
  const clampedMin = clamp(min, 0, 90);
  const clampedMax = clamp(max, clampedMin + 5, 100);
  const base = clamp(initialPercent, clampedMin, clampedMax);
  const restored = readStoredRatio(storageKey);
  let ratio = clamp(restored === null ? base : restored, clampedMin, clampedMax);

  const first = h('div', { class: 'qw-split__pane qw-split__pane--primary' });
  appendChildren(first, primary);
  const second = h('div', { class: 'qw-split__pane qw-split__pane--secondary' });
  appendChildren(second, secondary);

  const divider = h('div', {
    class: 'qw-split__divider',
    role: 'separator',
    tabindex: 0,
    'aria-label': ariaLabel,
    'aria-orientation': direction === 'horizontal' ? 'vertical' : 'horizontal',
  }) as HTMLDivElement;
  const grip = h('span', { class: 'qw-split__grip', 'aria-hidden': 'true' });
  divider.appendChild(grip);

  const root = h('div', {
    class: cx('qw-split', `qw-split--${direction}`, className),
    'data-direction': direction,
  }) as SplitPaneElement;
  root.append(first, divider, second);

  const applyGrid = (): void => {
    const rem = 100 - ratio;
    if (direction === 'horizontal') {
      root.style.gridTemplateColumns = `minmax(0, ${ratio}fr) 10px minmax(0, ${rem}fr)`;
      root.style.gridTemplateRows = '';
    } else {
      root.style.gridTemplateRows = `minmax(0, ${ratio}fr) 10px minmax(0, ${rem}fr)`;
      root.style.gridTemplateColumns = '';
    }
    divider.setAttribute('aria-valuenow', String(Math.round(ratio)));
    divider.setAttribute('aria-valuemin', String(clampedMin));
    divider.setAttribute('aria-valuemax', String(clampedMax));
  };

  const setRatio = (next: number, persist = true): void => {
    ratio = clamp(Number.isFinite(next) ? next : base, clampedMin, clampedMax);
    applyGrid();
    if (persist && storageKey) storageSet(storageKey, String(Math.round(ratio * 10) / 10));
  };

  let dragging = false;
  const updateFromPointer = (event: PointerEvent): void => {
    const rect = root.getBoundingClientRect();
    const raw =
      direction === 'horizontal'
        ? ((event.clientX - rect.left) / Math.max(1, rect.width)) * 100
        : ((event.clientY - rect.top) / Math.max(1, rect.height)) * 100;
    setRatio(raw, false);
  };
  const endDrag = (event: PointerEvent): void => {
    if (!dragging) return;
    dragging = false;
    root.classList.remove('is-dragging');
    document.documentElement.classList.remove('qw-resizing');
    try {
      if (divider.hasPointerCapture(event.pointerId)) divider.releasePointerCapture(event.pointerId);
    } catch {
      // pointer capture already released
    }
    if (storageKey) storageSet(storageKey, String(Math.round(ratio * 10) / 10));
  };

  divider.addEventListener('pointerdown', (event: PointerEvent) => {
    if (event.button !== 0) return;
    event.preventDefault();
    dragging = true;
    root.classList.add('is-dragging');
    document.documentElement.classList.add('qw-resizing');
    try {
      divider.setPointerCapture(event.pointerId);
    } catch {
      // capture is an enhancement; pointer events still bubble
    }
    divider.focus();
  });
  divider.addEventListener('pointermove', (event: PointerEvent) => {
    if (dragging) updateFromPointer(event);
  });
  divider.addEventListener('pointerup', endDrag);
  divider.addEventListener('pointercancel', endDrag);
  divider.addEventListener('lostpointercapture', (event: PointerEvent) => {
    if (dragging) {
      dragging = false;
      root.classList.remove('is-dragging');
      document.documentElement.classList.remove('qw-resizing');
      if (storageKey) storageSet(storageKey, String(Math.round(ratio * 10) / 10));
      void event;
    }
  });
  divider.addEventListener('dblclick', () => setRatio(base));
  divider.addEventListener('keydown', (event: KeyboardEvent) => {
    const step = event.shiftKey ? 10 : 2;
    const decreaseKey = direction === 'horizontal' ? 'ArrowLeft' : 'ArrowUp';
    const increaseKey = direction === 'horizontal' ? 'ArrowRight' : 'ArrowDown';
    if (event.key === decreaseKey) setRatio(ratio - step);
    else if (event.key === increaseKey) setRatio(ratio + step);
    else if (event.key === 'Home') setRatio(clampedMin);
    else if (event.key === 'End') setRatio(clampedMax);
    else if (event.key === 'Enter') setRatio(base);
    else return;
    event.preventDefault();
  });

  Object.assign(root, {
    setRatio: (next: number) => setRatio(next),
    getRatio: () => ratio,
  });
  applyGrid();
  return root;
}

/* ------------------------------------------------------------------ */
/* Toast                                                               */
/* ------------------------------------------------------------------ */

export interface ToastAction {
  label: string;
  onClick: () => void;
}

export interface ToastOptions {
  title?: string;
  message: Child;
  tone?: Tone;
  /** Milliseconds before auto-dismiss; 0 keeps the toast until dismissed. Default 4200. */
  duration?: number;
  dismissible?: boolean;
  action?: ToastAction;
  icon?: IconName;
  className?: string;
  onDismiss?: () => void;
}

export interface ToastHandle {
  element: HTMLDivElement;
  dismiss(): void;
}

export function Toast(input: ToastOptions | string): ToastHandle {
  const options: ToastOptions = typeof input === 'string' ? { message: input } : input;
  const { title, message, tone = 'neutral', duration = 4200, dismissible = true, action, icon, className, onDismiss } = options;
  const role = tone === 'danger' || tone === 'warning' ? 'alert' : 'status';

  const element = h(
    'div',
    {
      class: cx('qw-toast', `qw-toast--${tone}`, className),
      role,
      'aria-live': tone === 'danger' || tone === 'warning' ? 'assertive' : 'polite',
      'aria-atomic': 'true',
      'data-tone': tone,
    },
    h('span', { class: 'qw-toast__icon', 'aria-hidden': 'true' }, renderIcon(icon ?? TONE_ICON[tone], { size: 18 })),
    h(
      'div',
      { class: 'qw-toast__content' },
      title ? h('p', { class: 'qw-toast__title' }, title) : null,
      h('div', { class: 'qw-toast__message' }, message),
    ),
    action
      ? Button({
          label: action.label,
          variant: 'ghost',
          size: 'sm',
          className: 'qw-toast__action',
          onClick: () => {
            action.onClick();
            dismiss();
          },
        })
      : null,
    dismissible
      ? IconButton({
          icon: 'close',
          label: 'Dismiss notification',
          size: 'sm',
          variant: 'ghost',
          tooltip: false,
          className: 'qw-toast__close',
          onClick: () => dismiss(),
        })
      : null,
  ) as HTMLDivElement;

  let dismissed = false;
  let timer: ReturnType<typeof setTimeout> | null = null;
  let remaining = duration;
  let startedAt = 0;

  const clearTimer = (): void => {
    if (timer !== null) {
      clearTimeout(timer);
      timer = null;
    }
  };
  const arm = (): void => {
    if (duration <= 0 || dismissed || remaining <= 0) return;
    startedAt = Date.now();
    timer = setTimeout(() => dismiss(), remaining);
  };
  const pause = (): void => {
    if (timer === null) return;
    clearTimeout(timer);
    timer = null;
    remaining = Math.max(0, remaining - (Date.now() - startedAt));
  };
  const resume = (): void => {
    if (timer === null && !dismissed) arm();
  };

  function dismiss(): void {
    if (dismissed) return;
    dismissed = true;
    clearTimer();
    element.classList.add('is-leaving');
    onDismiss?.();
    window.setTimeout(() => element.remove(), 160);
  }

  element.addEventListener('mouseenter', pause);
  element.addEventListener('mouseleave', resume);
  element.addEventListener('focusin', pause);
  element.addEventListener('focusout', (event: FocusEvent) => {
    if (!(event.relatedTarget instanceof Node) || !element.contains(event.relatedTarget)) resume();
  });

  arm();
  return { element, dismiss };
}

/* ------------------------------------------------------------------ */
/* Modal                                                               */
/* ------------------------------------------------------------------ */

export interface ModalOptions {
  title?: Child;
  subtitle?: Child;
  content?: Child;
  actions?: Child;
  size?: 'sm' | 'md' | 'lg' | 'xl';
  dismissible?: boolean;
  className?: string;
  ariaLabel?: string;
  /** Render only the body (no header/footer chrome). */
  bare?: boolean;
  /** HTMLElement, or a CSS selector resolved within the dialog. */
  initialFocus?: HTMLElement | string;
  onClose?: () => void;
}

export interface ModalHandle {
  overlay: HTMLElement;
  dialog: HTMLElement;
  close(): void;
  setContent(content: Child): void;
  setTitle(title: Child, subtitle?: Child): void;
  isOpen(): boolean;
}

interface ModalStackEntry {
  dialog: HTMLElement;
  dismissible: boolean;
  close: () => void;
}

const modalStack: ModalStackEntry[] = [];
let modalOpenCount = 0;

function focusableIn(container: HTMLElement): HTMLElement[] {
  const selector = [
    'a[href]',
    'button:not([disabled])',
    'input:not([disabled]):not([type="hidden"])',
    'select:not([disabled])',
    'textarea:not([disabled])',
    '[tabindex]:not([tabindex="-1"])',
  ].join(',');
  return Array.from(container.querySelectorAll<HTMLElement>(selector)).filter(
    (el) => el.getAttribute('aria-hidden') !== 'true' && el.getClientRects().length > 0,
  );
}

function onGlobalModalKeydown(event: KeyboardEvent): void {
  const top = modalStack[modalStack.length - 1];
  if (!top) return;
  if (event.key === 'Escape') {
    event.preventDefault();
    event.stopPropagation();
    if (top.dismissible) top.close();
    return;
  }
  if (event.key !== 'Tab') return;
  const focusable = focusableIn(top.dialog);
  event.preventDefault();
  if (focusable.length === 0) {
    top.dialog.focus();
    return;
  }
  const first = focusable[0];
  const last = focusable[focusable.length - 1];
  const active = document.activeElement instanceof HTMLElement ? document.activeElement : null;
  const index = active ? focusable.indexOf(active) : -1;
  if (event.shiftKey) {
    if (index <= 0) last.focus();
    else focusable[index - 1].focus();
  } else if (index === -1 || index === focusable.length - 1) {
    first.focus();
  } else {
    focusable[index + 1].focus();
  }
}

function lockScroll(): void {
  modalOpenCount += 1;
  document.documentElement.classList.add('qw-modal-open');
}

function unlockScroll(): void {
  modalOpenCount = Math.max(0, modalOpenCount - 1);
  if (modalOpenCount === 0) document.documentElement.classList.remove('qw-modal-open');
}

function pushModal(entry: ModalStackEntry): void {
  if (modalStack.length === 0) document.addEventListener('keydown', onGlobalModalKeydown, true);
  modalStack.push(entry);
  lockScroll();
}

function removeModal(entry: ModalStackEntry): void {
  const index = modalStack.indexOf(entry);
  if (index >= 0) {
    modalStack.splice(index, 1);
    unlockScroll();
  }
  if (modalStack.length === 0) document.removeEventListener('keydown', onGlobalModalKeydown, true);
}

function focusInitially(dialog: HTMLElement, initialFocus: HTMLElement | string | undefined): void {
  let target: HTMLElement | null = null;
  if (initialFocus instanceof HTMLElement && initialFocus.isConnected) target = initialFocus;
  else if (typeof initialFocus === 'string') target = dialog.querySelector<HTMLElement>(initialFocus);
  if (!target) target = dialog.querySelector<HTMLElement>('[data-autofocus]');
  if (!target) target = focusableIn(dialog)[0] ?? null;
  (target ?? dialog).focus({ preventScroll: true });
}

/**
 * Open a modal dialog attached to <body>. Handles focus trap, Escape,
 * backdrop dismissal, scroll locking, and focus restoration.
 */
export function Modal(options: ModalOptions): ModalHandle {
  const {
    title,
    subtitle,
    content,
    actions,
    size = 'md',
    dismissible = true,
    className,
    ariaLabel,
    bare = false,
    initialFocus,
    onClose,
  } = options;
  const titleId = uid('qw-modal-title');
  const previousFocus = document.activeElement instanceof HTMLElement ? document.activeElement : null;

  const dialog = h('div', {
    class: cx('qw-modal', `qw-modal--${size}`, bare && 'qw-modal--bare', className),
    role: 'dialog',
    'aria-modal': 'true',
    'aria-labelledby': title !== undefined && title !== null && !bare ? titleId : undefined,
    'aria-label': title === undefined || bare ? (ariaLabel ?? 'Dialog') : undefined,
    tabindex: -1,
  }) as HTMLElement;

  let titleEl: HTMLElement | null = null;
  let subtitleEl: HTMLElement | null = null;
  const body = h('div', { class: cx('qw-modal__body', bare && 'qw-modal__body--bare') });

  if (!bare) {
    const closeButton = dismissible
      ? IconButton({ icon: 'close', label: 'Close dialog', size: 'sm', variant: 'ghost', tooltip: false, onClick: () => close() })
      : null;
    const header = h(
      'header',
      { class: 'qw-modal__header' },
      h(
        'div',
        { class: 'qw-modal__heading' },
        h('h2', { class: 'qw-modal__title', id: titleId }, title ?? ''),
        subtitle !== undefined && subtitle !== null ? h('p', { class: 'qw-modal__subtitle' }, subtitle) : null,
      ),
      closeButton,
    );
    titleEl = header.querySelector<HTMLElement>('.qw-modal__title');
    subtitleEl = header.querySelector<HTMLElement>('.qw-modal__subtitle');
    dialog.appendChild(header);
  }

  if (content !== undefined && content !== null) body.appendChild(h('div', { class: 'qw-modal__content' }, content));
  dialog.appendChild(body);
  if (!bare && actions !== undefined && actions !== null) {
    dialog.appendChild(h('footer', { class: 'qw-modal__footer' }, actions));
  }

  const overlay = h('div', { class: 'qw-modal-overlay', 'data-size': size }, dialog) as HTMLElement;
  const entry: ModalStackEntry = { dialog, dismissible, close: () => close() };
  let open = true;

  function close(): void {
    if (!open) return;
    open = false;
    removeModal(entry);
    overlay.remove();
    if (previousFocus && previousFocus.isConnected) {
      previousFocus.focus({ preventScroll: true });
    }
    onClose?.();
  }

  overlay.addEventListener('mousedown', (event: MouseEvent) => {
    if (event.target === overlay && dismissible) close();
  });

  document.body.appendChild(overlay);
  pushModal(entry);
  focusInitially(dialog, initialFocus);
  requestAnimationFrame(() => {
    if (open && !dialog.contains(document.activeElement)) focusInitially(dialog, initialFocus);
  });

  return {
    overlay,
    dialog,
    close,
    setContent(next: Child): void {
      setChildren(body, h('div', { class: 'qw-modal__content' }, next));
    },
    setTitle(next: Child, nextSubtitle?: Child): void {
      if (titleEl) setChildren(titleEl, next);
      if (subtitleEl) {
        if (nextSubtitle !== undefined) setChildren(subtitleEl, nextSubtitle);
      }
    },
    isOpen: () => open,
  };
}

/* ------------------------------------------------------------------ */
/* Table                                                               */
/* ------------------------------------------------------------------ */

export interface TableColumn<T> {
  key: string;
  header: Child;
  render?: (row: T, value: unknown, index: number) => Child;
  align?: 'left' | 'center' | 'right';
  width?: string;
  mono?: boolean;
  sortable?: boolean;
  sort?: (a: T, b: T) => number;
}

export interface TableOptions<T> {
  columns: TableColumn<T>[];
  rows: T[];
  rowKey?: (row: T, index: number) => string;
  empty?: Child;
  caption?: string;
  striped?: boolean;
  dense?: boolean;
  hover?: boolean;
  stickyHeader?: boolean;
  className?: string;
  ariaLabel?: string;
  onRowClick?: (row: T, index: number, event: MouseEvent | KeyboardEvent) => void;
}

function readPath(source: unknown, path: string): unknown {
  if (source === null || source === undefined) return undefined;
  if (!path.includes('.')) return (source as Record<string, unknown>)[path];
  let current: unknown = source;
  for (const part of path.split('.')) {
    if (current === null || current === undefined) return undefined;
    current = (current as Record<string, unknown>)[part];
  }
  return current;
}

function compareValues(a: unknown, b: unknown): number {
  if (a === b) return 0;
  if (a === null || a === undefined) return 1;
  if (b === null || b === undefined) return -1;
  if (typeof a === 'number' && typeof b === 'number') return a - b;
  if (typeof a === 'boolean' && typeof b === 'boolean') return Number(a) - Number(b);
  if (a instanceof Date && b instanceof Date) return a.getTime() - b.getTime();
  return String(a).localeCompare(String(b), undefined, { numeric: true, sensitivity: 'base' });
}

function renderCellValue(value: unknown): Child {
  if (value === null || value === undefined) return h('span', { class: 'qw-table__null' }, '—');
  if (value instanceof Node) return value;
  if (Array.isArray(value)) return value.map((entry) => renderCellValue(entry));
  return String(value);
}

export function Table<T extends object = Record<string, unknown>>(options: TableOptions<T>): HTMLDivElement {
  const {
    columns,
    rows,
    rowKey,
    empty,
    caption,
    striped = false,
    dense = false,
    hover = true,
    stickyHeader = false,
    className,
    ariaLabel,
    onRowClick,
  } = options;

  let sortKey: string | null = null;
  let sortDir: 'asc' | 'desc' = 'asc';

  const table = h('table', {
    class: cx('qw-table', striped && 'qw-table--striped', dense && 'qw-table--dense', hover && 'qw-table--hover', stickyHeader && 'qw-table--sticky'),
    'aria-label': ariaLabel,
  }) as HTMLTableElement;
  if (caption) table.appendChild(h('caption', { class: 'qw-table__caption' }, caption));

  const thead = h('thead');
  const headRow = h('tr');
  const sortButtons = new Map<string, HTMLButtonElement>();
  for (const col of columns) {
    const align = col.align ?? 'left';
    const th = h('th', {
      scope: 'col',
      class: cx(`qw-table__th--${align}`, col.mono && 'qw-table__cell--mono'),
      style: col.width ? { width: col.width } : undefined,
      'aria-sort': col.sortable ? 'none' : undefined,
    });
    if (col.sortable) {
      const button = h(
        'button',
        { type: 'button', class: 'qw-table__sort' },
        h('span', {}, col.header),
        h('span', { class: 'qw-table__sort-icon', 'aria-hidden': 'true' }, renderIcon('chevron', { size: 13, strokeWidth: 2 })),
      ) as HTMLButtonElement;
      button.addEventListener('click', () => {
        if (sortKey === col.key) sortDir = sortDir === 'asc' ? 'desc' : 'asc';
        else {
          sortKey = col.key;
          sortDir = 'asc';
        }
        updateSortIndicators();
        renderRows();
      });
      sortButtons.set(col.key, button);
      th.appendChild(button);
    } else {
      th.appendChild(h('span', { class: 'qw-table__th-label' }, col.header));
    }
    headRow.appendChild(th);
  }
  thead.appendChild(headRow);
  table.appendChild(thead);
  const tbody = h('tbody');
  table.appendChild(tbody);

  function updateSortIndicators(): void {
    for (const th of Array.from(thead.querySelectorAll<HTMLTableCellElement>('th'))) {
      const button = th.querySelector<HTMLButtonElement>('.qw-table__sort');
      if (!button) continue;
      const col = columns.find((entry) => entry.sortable && sortButtons.get(entry.key) === button);
      if (!col) continue;
      const active = sortKey === col.key;
      th.setAttribute('aria-sort', active ? (sortDir === 'asc' ? 'ascending' : 'descending') : 'none');
      button.classList.toggle('is-sorted', active);
      button.dataset.direction = active ? sortDir : '';
    }
  }

  function sortedRows(): T[] {
    const copy = [...rows];
    if (!sortKey) return copy;
    const col = columns.find((entry) => entry.key === sortKey && entry.sortable);
    if (!col) return copy;
    const key = sortKey;
    copy.sort((a, b) => {
      const result = col.sort ? col.sort(a, b) : compareValues(readPath(a, key), readPath(b, key));
      return sortDir === 'asc' ? result : -result;
    });
    return copy;
  }

  function renderRows(): void {
    clear(tbody);
    const current = sortedRows();
    if (current.length === 0) {
      const cell = h('td', { colspan: Math.max(1, columns.length), class: 'qw-table__empty-cell' });
      if (empty === undefined) {
        cell.appendChild(EmptyState({ icon: 'file', title: 'Nothing to show', description: 'Rows will appear here once data is available.', size: 'sm' }));
      } else {
        appendChildren(cell, empty);
      }
      tbody.appendChild(h('tr', { class: 'qw-table__empty-row' }, cell));
      return;
    }
    current.forEach((row, index) => {
      const tr = h('tr', {
        class: cx(onRowClick && 'qw-table__row--clickable'),
        tabindex: onRowClick ? 0 : undefined,
        'data-row-key': rowKey ? rowKey(row, index) : undefined,
      });
      if (onRowClick) {
        tr.addEventListener('click', (event) => onRowClick(row, index, event));
        tr.addEventListener('keydown', (event) => {
          if (event.key === 'Enter' || event.key === ' ') {
            event.preventDefault();
            onRowClick(row, index, event);
          }
        });
      }
      for (const col of columns) {
        const value = readPath(row, col.key);
        const align = col.align ?? 'left';
        const cell = h('td', { class: cx(`qw-table__td--${align}`, col.mono && 'qw-table__cell--mono') });
        appendChildren(cell, col.render ? col.render(row, value, index) : renderCellValue(value));
        tr.appendChild(cell);
      }
      tbody.appendChild(tr);
    });
  }

  renderRows();
  return h('div', {
    class: cx('qw-table-wrap', stickyHeader && 'qw-table-wrap--sticky', className),
    'data-sticky': stickyHeader ? 'true' : undefined,
  }, table) as HTMLDivElement;
}

/* ------------------------------------------------------------------ */
/* StatusDot                                                           */
/* ------------------------------------------------------------------ */

export interface StatusDotOptions {
  tone?: Tone | 'live';
  pulse?: boolean;
  label?: string;
  className?: string;
}

export function StatusDot(options: StatusDotOptions = {}): HTMLSpanElement {
  const { tone = 'neutral', pulse = false, label, className } = options;
  const resolvedTone: Tone = tone === 'live' ? 'accent' : tone;
  const shouldPulse = pulse || tone === 'live';
  const dot = h('span', { class: 'qw-status__dot', 'aria-hidden': 'true' });
  return h(
    'span',
    {
      class: cx('qw-status', `qw-status--${resolvedTone}`, shouldPulse && 'qw-status--pulse', className),
      ...(label ? {} : { 'aria-hidden': 'true' }),
    },
    dot,
    label ? h('span', { class: 'qw-status__label' }, label) : null,
  );
}

/* ------------------------------------------------------------------ */
/* ProgressBar                                                         */
/* ------------------------------------------------------------------ */

export interface ProgressBarOptions {
  value?: number;
  max?: number;
  indeterminate?: boolean;
  label?: string;
  showValue?: boolean;
  tone?: Tone;
  size?: 'sm' | 'md' | 'lg';
  className?: string;
}

export type ProgressBarElement = HTMLDivElement & {
  setValue(value: number, max?: number): void;
};

export function ProgressBar(options: ProgressBarOptions = {}): ProgressBarElement {
  const { value = 0, max = 100, indeterminate = false, label, showValue = false, tone = 'accent', size = 'md', className } = options;
  let currentMax = max > 0 ? max : 100;
  let currentValue = clamp(value, 0, currentMax);
  let isIndeterminate = indeterminate;

  const valueEl = h('span', { class: 'qw-progress__value' });
  const track = h('div', {
    class: 'qw-progress__track',
    role: 'progressbar',
    'aria-label': label ?? 'Progress',
    'aria-valuemin': '0',
    'aria-valuemax': String(currentMax),
  }) as HTMLDivElement;
  const fill = h('div', { class: 'qw-progress__fill' });
  track.appendChild(fill);
  const meta = label || showValue ? h('div', { class: 'qw-progress__meta' }, label ? h('span', { class: 'qw-progress__label' }, label) : null, showValue ? valueEl : null) : null;
  const root = h('div', {
    class: cx('qw-progress', `qw-progress--${tone}`, `qw-progress--${size}`, isIndeterminate && 'is-indeterminate', className),
  }, meta, track) as ProgressBarElement;

  const paint = (): void => {
    root.classList.toggle('is-indeterminate', isIndeterminate);
    if (isIndeterminate) {
      fill.style.width = '';
      track.removeAttribute('aria-valuenow');
      track.setAttribute('aria-valuetext', 'In progress');
      if (showValue) valueEl.textContent = '…';
      return;
    }
    const pct = clamp((currentValue / currentMax) * 100, 0, 100);
    fill.style.width = `${pct}%`;
    track.setAttribute('aria-valuenow', String(Math.round(currentValue * 100) / 100));
    track.setAttribute('aria-valuemax', String(currentMax));
    track.removeAttribute('aria-valuetext');
    if (showValue) valueEl.textContent = `${Math.round(pct)}%`;
  };

  Object.assign(root, {
    setValue(nextValue: number, nextMax?: number): void {
      if (nextMax !== undefined && nextMax > 0) currentMax = nextMax;
      currentValue = clamp(Number.isFinite(nextValue) ? nextValue : 0, 0, currentMax);
      isIndeterminate = false;
      paint();
    },
  });
  paint();
  return root;
}

/* ------------------------------------------------------------------ */
/* EmptyState                                                          */
/* ------------------------------------------------------------------ */

export interface EmptyStateOptions {
  icon?: IconName;
  title: Child;
  description?: Child;
  actions?: Child;
  size?: 'sm' | 'md';
  className?: string;
}

export function EmptyState(options: EmptyStateOptions): HTMLDivElement {
  const { icon = 'layers', title, description, actions, size = 'md', className } = options;
  return h(
    'div',
    { class: cx('qw-empty', `qw-empty--${size}`, className) },
    h('span', { class: 'qw-empty__icon', 'aria-hidden': 'true' }, renderIcon(icon, { size: size === 'sm' ? 20 : 26, strokeWidth: 1.6 })),
    h('div', { class: 'qw-empty__copy' }, h('p', { class: 'qw-empty__title' }, title), description !== undefined && description !== null ? h('p', { class: 'qw-empty__description' }, description) : null),
    actions !== undefined && actions !== null ? h('div', { class: 'qw-empty__actions' }, actions) : null,
  );
}

/* ------------------------------------------------------------------ */
/* Spinner                                                             */
/* ------------------------------------------------------------------ */

export interface SpinnerOptions {
  size?: 'sm' | 'md' | 'lg';
  label?: string;
  className?: string;
}

export function Spinner(options: SpinnerOptions = {}): HTMLSpanElement {
  const { size = 'md', label = 'Loading', className } = options;
  return h('span', {
    class: cx('qw-spinner', `qw-spinner--${size}`, className),
    role: 'status',
    'aria-label': label,
  });
}

/* ------------------------------------------------------------------ */
/* Kbd                                                                 */
/* ------------------------------------------------------------------ */

export function Kbd(label: string, className?: string): HTMLElement {
  return h('kbd', { class: cx('qw-kbd', className) }, label);
}

/* ------------------------------------------------------------------ */
/* CodeBlock                                                           */
/* ------------------------------------------------------------------ */

export interface CodeBlockOptions {
  code: string;
  language?: string;
  filename?: string;
  lineNumbers?: boolean;
  copyable?: boolean;
  maxHeight?: string | number;
  className?: string;
  ariaLabel?: string;
}

async function copyText(text: string): Promise<boolean> {
  try {
    if (navigator.clipboard && typeof navigator.clipboard.writeText === 'function') {
      await navigator.clipboard.writeText(text);
      return true;
    }
  } catch {
    // fall back to execCommand below
  }
  try {
    const area = h('textarea', {
      value: text,
      readonly: true,
      style: { position: 'fixed', left: '-9999px', top: '0', opacity: '0' },
      'aria-hidden': 'true',
    }) as HTMLTextAreaElement;
    document.body.appendChild(area);
    area.select();
    const ok = typeof document.execCommand === 'function' ? document.execCommand('copy') : false;
    area.remove();
    return ok;
  } catch {
    return false;
  }
}

export function CodeBlock(options: CodeBlockOptions): HTMLElement {
  const { code, language, filename, lineNumbers = false, copyable = true, maxHeight, className, ariaLabel } = options;
  const root = h('div', { class: cx('qw-code', lineNumbers && 'qw-code--numbered', className) });

  const hasToolbar = !!(filename || language || copyable);
  if (hasToolbar) {
    const heading = h('div', { class: 'qw-code__heading' });
    if (filename) {
      heading.appendChild(h('span', { class: 'qw-code__file' }, renderIcon('file', { size: 14 }), h('span', { class: 'qw-code__filename' }, filename)));
    }
    if (language) heading.appendChild(h('span', { class: 'qw-code__lang' }, language.toUpperCase()));
    const copyButton = copyable
      ? (h('button', {
          type: 'button',
          class: 'qw-icon-btn qw-icon-btn--ghost qw-icon-btn--sm qw-code__copy',
          'aria-label': 'Copy code',
          'data-autofocus': undefined,
        }, renderIcon('copy', { size: 15 })) as HTMLButtonElement)
      : null;
    if (copyButton) {
      let resetTimer: ReturnType<typeof setTimeout> | null = null;
      copyButton.addEventListener('click', () => {
        void copyText(code).then((ok) => {
          setChildren(copyButton, renderIcon(ok ? 'check' : 'error', { size: 15 }));
          copyButton.classList.toggle('is-copied', ok);
          copyButton.setAttribute('aria-label', ok ? 'Copied' : 'Copy failed');
          if (resetTimer !== null) clearTimeout(resetTimer);
          resetTimer = setTimeout(() => {
            setChildren(copyButton, renderIcon('copy', { size: 15 }));
            copyButton.classList.remove('is-copied');
            copyButton.setAttribute('aria-label', 'Copy code');
          }, 1600);
        });
      });
    }
    root.appendChild(h('div', { class: 'qw-code__header' }, heading, copyButton));
  }

  const pre = h('pre', {
    class: 'qw-code__pre',
    tabindex: 0,
    style: maxHeight !== undefined ? { maxHeight: typeof maxHeight === 'number' ? `${maxHeight}px` : maxHeight } : undefined,
  });
  const codeEl = h('code', { class: 'qw-code__code', 'aria-label': ariaLabel });
  const lines = code.replace(/\r\n?/g, '\n').split('\n');
  lines.forEach((line, index) => {
    codeEl.appendChild(h('span', { class: 'qw-code__line', 'data-line': String(index + 1) }, line.length > 0 ? line : '\u200b'));
  });
  pre.appendChild(codeEl);
  root.appendChild(pre);
  return root;
}

/* ------------------------------------------------------------------ */
/* FormField                                                           */
/* ------------------------------------------------------------------ */

export interface FormFieldOptions {
  label?: Child;
  htmlFor?: string;
  hint?: Child;
  error?: Child;
  required?: boolean;
  optional?: boolean;
  className?: string;
  children?: Child;
}

export function FormField(options: FormFieldOptions): HTMLDivElement {
  const { label, htmlFor, hint, error, required = false, optional = false, className, children } = options;
  const labelEl = label !== undefined ? (h('label', { class: 'qw-field__label' }) as HTMLLabelElement) : null;
  if (labelEl) {
    appendChildren(labelEl, label as Child);
    if (required) labelEl.appendChild(h('span', { class: 'qw-field__required', 'aria-hidden': 'true' }, '*'));
    if (optional) labelEl.appendChild(h('span', { class: 'qw-field__optional' }, 'optional'));
  }
  if (htmlFor && labelEl) labelEl.htmlFor = htmlFor;

  const control = h('div', { class: 'qw-field__control' });
  appendChildren(control, children);

  const hintId = hint !== undefined && hint !== null ? uid('qw-hint') : null;
  const errorId = error !== undefined && error !== null ? uid('qw-error') : null;
  const describedBy = errorId ?? hintId;

  if (control.childElementCount > 0 || control.firstChild) {
    const focusable = control.querySelector<HTMLElement>('input:not([type="hidden"]), select, textarea, button, [tabindex]');
    if (focusable) {
      if (labelEl && !labelEl.htmlFor) {
        if (!focusable.id) focusable.id = uid('qw-field');
        labelEl.htmlFor = focusable.id;
      }
      if (describedBy) {
        const existing = focusable.getAttribute('aria-describedby');
        const ids = existing ? existing.split(/\s+/).filter((id) => id && id !== describedBy) : [];
        ids.push(describedBy);
        focusable.setAttribute('aria-describedby', ids.join(' '));
      }
      if (error) focusable.setAttribute('aria-invalid', 'true');
    }
  }

  const root = h('div', { class: cx('qw-field', error ? 'is-invalid' : null, className) });
  if (labelEl) root.appendChild(labelEl);
  root.appendChild(control);
  if (errorId) root.appendChild(h('p', { class: 'qw-field__error', id: errorId, role: 'alert' }, error as Child));
  else if (hintId) root.appendChild(h('p', { class: 'qw-field__hint', id: hintId }, hint as Child));
  return root;
}

/* ------------------------------------------------------------------ */
/* Switch                                                              */
/* ------------------------------------------------------------------ */

export interface SwitchOptions {
  checked?: boolean;
  disabled?: boolean;
  label?: Child;
  description?: Child;
  id?: string;
  name?: string;
  value?: string;
  size?: 'sm' | 'md';
  className?: string;
  ariaLabel?: string;
  onChange?: (checked: boolean, event: Event) => void;
}

export type SwitchElement = HTMLLabelElement & {
  input: HTMLInputElement;
  setChecked(checked: boolean): void;
  isChecked(): boolean;
};

export function Switch(options: SwitchOptions = {}): SwitchElement {
  const { checked = false, disabled = false, label, description, id, name, value, size = 'md', className, ariaLabel, onChange } = options;
  const input = h('input', {
    type: 'checkbox',
    role: 'switch',
    id: id ?? (label === undefined ? uid('qw-switch') : undefined),
    name,
    value,
    class: 'qw-switch__input',
    checked,
    disabled,
    'aria-checked': checked ? 'true' : 'false',
    'aria-label': label === undefined ? ariaLabel : undefined,
  }) as HTMLInputElement;
  input.addEventListener('change', (event) => {
    input.setAttribute('aria-checked', input.checked ? 'true' : 'false');
    onChange?.(input.checked, event);
  });
  const text = label !== undefined || description !== undefined
    ? h('span', { class: 'qw-switch__text' }, label !== undefined ? h('span', { class: 'qw-switch__label' }, label) : null, description !== undefined ? h('span', { class: 'qw-switch__description' }, description) : null)
    : null;
  const root = h(
    'label',
    { class: cx('qw-switch', `qw-switch--${size}`, disabled && 'is-disabled', className) },
    input,
    h('span', { class: 'qw-switch__track', 'aria-hidden': 'true' }, h('span', { class: 'qw-switch__thumb' })),
    text,
  ) as SwitchElement;
  root.input = input;
  root.setChecked = (next: boolean): void => {
    input.checked = next;
    input.setAttribute('aria-checked', next ? 'true' : 'false');
  };
  root.isChecked = (): boolean => input.checked;
  return root;
}

/* ------------------------------------------------------------------ */
/* Slider                                                              */
/* ------------------------------------------------------------------ */

export interface SliderOptions {
  id?: string;
  name?: string;
  value?: number;
  min?: number;
  max?: number;
  step?: number;
  label?: string;
  hideLabel?: boolean;
  showValue?: boolean;
  unit?: string;
  disabled?: boolean;
  size?: 'sm' | 'md';
  className?: string;
  formatValue?: (value: number) => string;
  onInput?: (value: number, event: Event) => void;
  onChange?: (value: number, event: Event) => void;
}

export type SliderElement = HTMLDivElement & {
  input: HTMLInputElement;
  setValue(value: number): void;
  getValue(): number;
};

function defaultNumberFormat(value: number): string {
  return Number.isInteger(value) ? String(value) : String(Number(value.toFixed(2)));
}

export function Slider(options: SliderOptions = {}): SliderElement {
  const {
    id,
    name,
    value = 0,
    min = 0,
    max = 100,
    step = 1,
    label,
    hideLabel = false,
    showValue = false,
    unit = '',
    disabled = false,
    size = 'md',
    className,
    formatValue,
    onInput,
    onChange,
  } = options;
  const safeMax = max > min ? max : min + 1;
  const inputId = id ?? uid('qw-slider');
  const format = formatValue ?? ((v: number) => `${defaultNumberFormat(v)}${unit}`);
  const valueEl = h('output', { class: 'qw-slider__value', for: inputId });
  const input = h('input', {
    type: 'range',
    id: inputId,
    name,
    class: 'qw-slider__input',
    min: String(min),
    max: String(safeMax),
    step: String(step > 0 ? step : 1),
    value: String(clamp(value, min, safeMax)),
    disabled,
  }) as HTMLInputElement;

  const paint = (): void => {
    const current = Number(input.value);
    const pct = clamp(((current - min) / (safeMax - min)) * 100, 0, 100);
    input.style.setProperty('--qw-slider-fill', `${pct}%`);
    input.setAttribute('aria-valuetext', format(current));
    valueEl.textContent = format(current);
  };

  input.addEventListener('input', (event) => {
    paint();
    onInput?.(Number(input.value), event);
  });
  input.addEventListener('change', (event) => onChange?.(Number(input.value), event));

  const root = h('div', { class: cx('qw-slider', `qw-slider--${size}`, disabled && 'is-disabled', className) }) as SliderElement;
  if (label !== undefined || showValue) {
    root.appendChild(
      h(
        'div',
        { class: 'qw-slider__header' },
        label !== undefined ? h('label', { class: cx('qw-slider__label', hideLabel && 'qw-sr-only'), for: inputId }, label) : null,
        showValue ? valueEl : null,
      ),
    );
  }
  root.appendChild(input);
  Object.assign(root, {
    input,
    setValue(next: number): void {
      input.value = String(clamp(Number.isFinite(next) ? next : min, min, safeMax));
      paint();
    },
    getValue: (): number => Number(input.value),
  });
  paint();
  return root;
}

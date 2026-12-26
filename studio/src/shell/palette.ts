/**
 * Command palette UI (Ctrl/Cmd+K). Commands come from the shell registry and
 * any view that called ctx.registerCommand(); filtering is token-based and
 * keyboard-first (↑/↓/Enter/Esc), with mouse support.
 */

import { clear, h, uid } from '../design/dom.js';
import { icon } from '../design/icons.js';
import { Kbd, Modal, type ModalHandle } from '../design/primitives.js';
import type { CommandDefinition, ShellContext } from './context.js';

export interface CommandPaletteOptions {
  ctx: ShellContext;
  getCommands: () => CommandDefinition[];
  onRun: (command: CommandDefinition) => void;
  onOpenChange?: (open: boolean) => void;
}

interface ScoredCommand {
  command: CommandDefinition;
  order: number;
  score: number;
}

export class CommandPalette {
  private readonly options: CommandPaletteOptions;
  private modal: ModalHandle | null = null;
  private input: HTMLInputElement | null = null;
  private resultsEl: HTMLElement | null = null;
  private countEl: HTMLElement | null = null;
  private filtered: CommandDefinition[] = [];
  private optionEls: HTMLElement[] = [];
  private activeIndex = 0;
  private query = '';
  private baseId = uid('qw-palette');

  constructor(options: CommandPaletteOptions) {
    this.options = options;
  }

  get isOpen(): boolean {
    return this.modal !== null && this.modal.isOpen();
  }

  open(prefill = ''): void {
    if (this.isOpen) {
      if (this.input) {
        this.input.value = prefill;
        this.query = prefill.trim();
        this.input.focus();
        this.input.select();
        this.refresh();
      }
      return;
    }
    this.query = prefill.trim();
    this.baseId = uid('qw-palette');
    const content = this.build();
    this.modal = Modal({
      bare: true,
      size: 'lg',
      className: 'qw-palette-modal',
      ariaLabel: 'Command palette',
      dismissible: true,
      initialFocus: '[data-autofocus]',
      content,
      onClose: () => this.handleClosed(),
    });
    this.refresh();
    this.options.onOpenChange?.(true);
  }

  close(): void {
    this.modal?.close();
  }

  private handleClosed(): void {
    this.modal = null;
    this.input = null;
    this.resultsEl = null;
    this.countEl = null;
    this.optionEls = [];
    this.filtered = [];
    this.activeIndex = 0;
    this.options.onOpenChange?.(false);
  }

  private build(): HTMLElement {
    const listId = `${this.baseId}-list`;
    const input = h('input', {
      type: 'text',
      class: 'qw-palette__input',
      placeholder: 'Search views, commands and actions…',
      role: 'combobox',
      'aria-label': 'Search commands',
      'aria-expanded': 'true',
      'aria-controls': listId,
      'aria-autocomplete': 'list',
      'aria-activedescendant': undefined,
      autocomplete: 'off',
      spellcheck: false,
      'data-autofocus': '',
    }) as HTMLInputElement;
    input.value = this.query;

    const results = h('div', {
      class: 'qw-palette__results',
      id: listId,
      role: 'listbox',
      'aria-label': 'Commands',
    });
    const count = h('span', { class: 'qw-palette__count', 'aria-live': 'polite' });

    const root = h(
      'div',
      { class: 'qw-palette' },
      h('div', { class: 'qw-palette__search' }, h('span', { class: 'qw-palette__search-icon', 'aria-hidden': 'true' }, icon('search', { size: 19 })), input, Kbd('Esc')),
      results,
      h(
        'div',
        { class: 'qw-palette__footer' },
        h(
          'div',
          { class: 'qw-palette__hints' },
          h('span', { class: 'qw-palette__hint' }, h('span', { class: 'qw-palette__arrows', 'aria-hidden': 'true' }, '↑↓'), ' navigate'),
          h('span', { class: 'qw-palette__hint' }, Kbd('↵'), ' run'),
          h('span', { class: 'qw-palette__hint qw-palette__hint--wide' }, Kbd('Esc'), ' close'),
        ),
        count,
      ),
    );

    input.addEventListener('input', () => {
      this.query = input.value.trim();
      this.refresh();
    });
    input.addEventListener('keydown', (event: KeyboardEvent) => {
      if (event.key === 'ArrowDown') {
        event.preventDefault();
        this.move(1);
      } else if (event.key === 'ArrowUp') {
        event.preventDefault();
        this.move(-1);
      } else if (event.key === 'Enter') {
        event.preventDefault();
        const command = this.filtered[this.activeIndex];
        if (command) this.run(command);
      }
    });

    this.input = input;
    this.resultsEl = results;
    this.countEl = count;
    root.dataset.paletteId = this.baseId;
    return root;
  }

  private refresh(): void {
    // The modal body is built immediately after build(), so the root lives in the
    // document by the time refresh() is first called. Keep a handle via the input.
    if (!this.resultsEl) return;
    const all = this.options.getCommands();
    const query = this.query.toLowerCase();
    const tokens = query.split(/\s+/).filter(Boolean);

    const scored: ScoredCommand[] = [];
    all.forEach((command, order) => {
      const title = command.title.toLowerCase();
      const haystack = [command.title, command.subtitle ?? '', command.category ?? '', ...(command.keywords ?? [])]
        .join(' ')
        .toLowerCase();
      if (!tokens.every((token) => haystack.includes(token))) return;
      let score = 0;
      if (query) {
        if (title === query) score += 200;
        else if (title.startsWith(query)) score += 120;
        else if (title.includes(query)) score += 60;
        for (const token of tokens) {
          if (title.startsWith(token)) score += 24;
          else if (title.includes(token)) score += 10;
        }
        if ((command.category ?? '').toLowerCase().includes(query)) score += 12;
      }
      scored.push({ command, order, score });
    });
    scored.sort((a, b) => b.score - a.score || a.order - b.order);
    this.filtered = scored.map((entry) => entry.command);
    this.activeIndex = 0;
    this.renderResults();
  }

  private renderResults(): void {
    if (!this.resultsEl) return;
    clear(this.resultsEl);
    this.optionEls = [];
    const groups = new Map<string, CommandDefinition[]>();
    for (const command of this.filtered) {
      const category = command.category ?? 'Commands';
      const bucket = groups.get(category);
      if (bucket) bucket.push(command);
      else groups.set(category, [command]);
    }

    // Flatten in DOM (grouped) order so the active index and option elements match.
    const ordered: CommandDefinition[] = [];
    for (const [category, commands] of groups) {
      const groupEl = h('div', { class: 'qw-palette__group', role: 'group', 'aria-label': category });
      groupEl.appendChild(h('p', { class: 'qw-palette__category', 'aria-hidden': 'true' }, category));
      for (const command of commands) {
        const index = ordered.length;
        ordered.push(command);
        const optionId = `${this.baseId}-opt-${index}`;
        const optionEl = h(
          'div',
          {
            id: optionId,
            class: 'qw-palette__item',
            role: 'option',
            'aria-selected': 'false',
            'data-command-id': command.id,
            'data-index': String(index),
          },
          h('span', { class: 'qw-palette__item-icon', 'aria-hidden': 'true' }, icon(command.icon ?? 'arrow-right', { size: 17 })),
          h(
            'span',
            { class: 'qw-palette__item-copy' },
            h('span', { class: 'qw-palette__item-title' }, command.title),
            command.subtitle ? h('span', { class: 'qw-palette__item-subtitle' }, command.subtitle) : null,
          ),
          command.shortcut ? h('span', { class: 'qw-palette__item-shortcut' }, Kbd(command.shortcut)) : null,
          h('span', { class: 'qw-palette__item-enter', 'aria-hidden': 'true' }, icon('arrow-right', { size: 15 })),
        );
        optionEl.addEventListener('click', () => this.run(command));
        optionEl.addEventListener('pointermove', () => {
          if (this.activeIndex !== index) this.setActive(index, false);
        });
        this.optionEls.push(optionEl);
        groupEl.appendChild(optionEl);
      }
      this.resultsEl.appendChild(groupEl);
    }
    this.filtered = ordered;

    if (this.countEl) {
      this.countEl.textContent = this.filtered.length === 1 ? '1 command' : `${this.filtered.length} commands`;
    }

    if (this.filtered.length === 0) {
      this.resultsEl.appendChild(
        h(
          'div',
          { class: 'qw-palette__empty' },
          h('span', { class: 'qw-palette__empty-icon', 'aria-hidden': 'true' }, icon('search', { size: 22 })),
          h('p', { class: 'qw-palette__empty-title' }, this.query ? `No commands match “${this.query}”` : 'No commands available'),
          h('p', { class: 'qw-palette__empty-hint' }, 'Try a route name, “theme”, “sidebar”, “panel” or “shortcuts”.'),
        ),
      );
      this.activeIndex = -1;
      this.input?.removeAttribute('aria-activedescendant');
      return;
    }

    this.activeIndex = Math.min(Math.max(0, this.activeIndex), this.filtered.length - 1);
    this.syncActive(true);
  }

  private setActive(index: number, scroll = true): void {
    if (index < 0 || index >= this.optionEls.length) return;
    this.activeIndex = index;
    this.syncActive(scroll);
  }

  private syncActive(scroll: boolean): void {
    this.optionEls.forEach((el, index) => {
      const selected = index === this.activeIndex;
      el.setAttribute('aria-selected', selected ? 'true' : 'false');
      el.classList.toggle('is-active', selected);
    });
    const activeEl = this.optionEls[this.activeIndex];
    if (activeEl) {
      if (this.input) this.input.setAttribute('aria-activedescendant', activeEl.id);
      if (scroll) activeEl.scrollIntoView({ block: 'nearest' });
    } else {
      this.input?.removeAttribute('aria-activedescendant');
    }
  }

  private move(delta: number): void {
    if (this.optionEls.length === 0) return;
    const next = (this.activeIndex + delta + this.optionEls.length) % this.optionEls.length;
    this.setActive(next, true);
  }

  private run(command: CommandDefinition): void {
    if (!this.modal) return;
    this.modal.close();
    this.options.onRun(command);
  }
}

/**
 * QWAN Studio — Graph / Model view: operator palette.
 *
 * Grouped by category with live search. Operators can be clicked (added at
 * the canvas viewport center) or dragged onto the canvas (HTML5 drag & drop,
 * payload `application/x-qwan-op`).
 */

import {
  type OpCategory,
  type OpDef,
  CATEGORY_COLOR_VARS,
  CATEGORY_FALLBACK_COLORS,
  CATEGORY_LABELS,
  categoryColorVar,
  opsByCategory,
} from '../model/graph_types.js';

export interface OpPaletteOptions {
  /** Called when an operator is clicked (or Enter is pressed in search). */
  onAddOp: (opName: string) => void;
  onStatus?: (message: string, kind?: 'info' | 'error' | 'success') => void;
}

export interface OpPaletteHandle {
  element: HTMLElement;
  focusSearch: () => void;
  clearSearch: () => void;
  destroy: () => void;
}

export const OP_DRAG_MIME = 'application/x-qwan-op';

const CSS = {
  panel: [
    'display:flex',
    'flex-direction:column',
    'min-height:0',
    'height:100%',
    'background:var(--qw-bg-surface,#0f1620)',
    'color:var(--qw-text,#e8eef6)',
    "font-family:var(--qw-font-sans,'Inter',system-ui,sans-serif)",
    'font-size:12px',
  ].join(';'),
  header: [
    'display:flex',
    'align-items:center',
    'justify-content:space-between',
    'padding:10px 12px 6px',
    'flex:0 0 auto',
  ].join(';'),
  title: [
    'font-size:11px',
    'font-weight:700',
    'letter-spacing:0.08em',
    'text-transform:uppercase',
    'color:var(--qw-text-muted,#9aa9bd)',
  ].join(';'),
  searchWrap: 'padding:0 10px 8px;flex:0 0 auto;position:relative',
  search: [
    'width:100%',
    'box-sizing:border-box',
    'height:30px',
    'padding:0 26px 0 10px',
    'border-radius:7px',
    'border:1px solid var(--qw-border,rgba(148,180,214,0.16))',
    'background:var(--qw-bg-inset,#0a1018)',
    'color:var(--qw-text,#e8eef6)',
    'font:inherit',
    'font-size:12px',
    'outline:none',
  ].join(';'),
  clear: [
    'position:absolute',
    'right:16px',
    'top:50%',
    'transform:translateY(-50%)',
    'border:0',
    'background:transparent',
    'color:var(--qw-text-subtle,#6f7f94)',
    'cursor:pointer',
    'font-size:14px',
    'line-height:1',
    'padding:2px 4px',
    'display:none',
  ].join(';'),
  list: [
    'flex:1 1 auto',
    'min-height:0',
    'overflow-y:auto',
    'padding:0 8px 12px',
    'scrollbar-width:thin',
  ].join(';'),
  section: 'margin-bottom:8px',
  sectionHead: [
    'display:flex',
    'align-items:center',
    'gap:6px',
    'padding:8px 6px 4px',
    'font-size:10px',
    'font-weight:700',
    'letter-spacing:0.07em',
    'text-transform:uppercase',
    'color:var(--qw-text-subtle,#6f7f94)',
    'position:sticky',
    'top:0',
    'background:var(--qw-bg-surface,#0f1620)',
    'z-index:1',
  ].join(';'),
  item: [
    'display:flex',
    'align-items:center',
    'gap:8px',
    'width:100%',
    'box-sizing:border-box',
    'padding:5px 7px',
    'margin:1px 0',
    'border:1px solid transparent',
    'border-radius:6px',
    'background:transparent',
    'color:var(--qw-text,#e8eef6)',
    'cursor:grab',
    'text-align:left',
    'font:inherit',
    'font-size:12px',
    'transition:background 100ms ease,border-color 100ms ease',
  ].join(';'),
  dot: 'width:8px;height:8px;border-radius:50%;flex:0 0 auto;box-shadow:0 0 0 2px rgba(255,255,255,0.04)',
  itemLabel: 'flex:1 1 auto;min-width:0;overflow:hidden;text-overflow:ellipsis;white-space:nowrap',
  itemCat: 'font-size:9.5px;color:var(--qw-text-subtle,#6f7f94);font-family:var(--qw-font-mono,monospace);flex:0 0 auto',
  empty: 'padding:22px 12px;text-align:center;color:var(--qw-text-muted,#9aa9bd);font-size:12px;line-height:1.5',
  footer: [
    'flex:0 0 auto',
    'padding:7px 12px',
    'border-top:1px solid var(--qw-border-subtle,rgba(148,180,214,0.1))',
    'font-size:10.5px',
    'color:var(--qw-text-subtle,#6f7f94)',
    'line-height:1.45',
  ].join(';'),
};

export function createPalette(store: unknown, options: OpPaletteOptions): OpPaletteHandle {
  void store;
  const element = document.createElement('div');
  element.className = 'qw-op-palette';
  element.style.cssText = CSS.panel;
  element.setAttribute('aria-label', 'Operator palette');

  const header = document.createElement('div');
  header.style.cssText = CSS.header;
  const title = document.createElement('div');
  title.style.cssText = CSS.title;
  title.textContent = 'Operators';
  const count = document.createElement('div');
  count.style.cssText = 'font-size:10px;color:var(--qw-text-subtle,#6f7f94);font-family:var(--qw-font-mono,monospace)';
  header.append(title, count);

  const searchWrap = document.createElement('div');
  searchWrap.style.cssText = CSS.searchWrap;
  const search = document.createElement('input');
  search.type = 'search';
  search.className = 'qw-op-search';
  search.placeholder = 'Search operators…';
  search.setAttribute('aria-label', 'Search operators');
  search.style.cssText = CSS.search;
  const clearBtn = document.createElement('button');
  clearBtn.type = 'button';
  clearBtn.setAttribute('aria-label', 'Clear search');
  clearBtn.textContent = '×';
  clearBtn.style.cssText = CSS.clear;
  searchWrap.append(search, clearBtn);

  const list = document.createElement('div');
  list.style.cssText = CSS.list;
  const footer = document.createElement('div');
  footer.style.cssText = CSS.footer;
  footer.textContent = 'Click to add at center · drag onto canvas to place · double-click canvas to fit';

  const groups = opsByCategory();
  const allDefs: OpDef[] = [];
  const itemButtons: { def: OpDef; button: HTMLButtonElement; section: HTMLElement }[] = [];
  const sections = new Map<OpCategory, { section: HTMLElement; countEl: HTMLElement }>();

  for (const group of groups) {
    const section = document.createElement('div');
    section.style.cssText = CSS.section;
    section.dataset.category = group.category;

    const head = document.createElement('div');
    head.style.cssText = CSS.sectionHead;
    const dot = document.createElement('span');
    dot.style.cssText = `width:6px;height:6px;border-radius:50%;background:var(${categoryColorVar(group.category)},${CATEGORY_FALLBACK_COLORS[group.category]})`;
    const label = document.createElement('span');
    label.textContent = group.label;
    const cnt = document.createElement('span');
    cnt.style.cssText = 'margin-left:auto;font-family:var(--qw-font-mono,monospace);font-weight:500;color:var(--qw-text-subtle,#6f7f94)';
    cnt.textContent = String(group.ops.length);
    head.append(dot, label, cnt);
    section.appendChild(head);
    sections.set(group.category, { section, countEl: cnt });

    for (const def of group.ops) {
      allDefs.push(def);
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = 'qw-op-item';
      btn.draggable = true;
      btn.dataset.op = def.op;
      btn.dataset.category = def.category;
      btn.title = `${def.label} (${def.op}) — ${def.description}`;
      btn.style.cssText = CSS.item;

      const swatch = document.createElement('span');
      swatch.style.cssText = `${CSS.dot};background:var(${CATEGORY_COLOR_VARS[def.category]},${CATEGORY_FALLBACK_COLORS[def.category]})`;
      const text = document.createElement('span');
      text.style.cssText = CSS.itemLabel;
      text.textContent = def.label;
      const mono = document.createElement('span');
      mono.style.cssText = CSS.itemCat;
      mono.textContent = def.op;
      btn.append(swatch, text, mono);

      btn.addEventListener('mouseenter', () => {
        btn.style.background = 'var(--qw-bg-hover, rgba(148,180,214,0.08))';
        btn.style.borderColor = 'var(--qw-border, rgba(148,180,214,0.16))';
      });
      btn.addEventListener('mouseleave', () => {
        btn.style.background = 'transparent';
        btn.style.borderColor = 'transparent';
      });
      btn.addEventListener('click', () => {
        options.onAddOp(def.op);
      });
      btn.addEventListener('dragstart', (e) => {
        const dt = (e as DragEvent).dataTransfer;
        if (!dt) return;
        dt.setData(OP_DRAG_MIME, def.op);
        dt.setData('text/plain', def.op);
        dt.effectAllowed = 'copy';
        btn.style.cursor = 'grabbing';
      });
      btn.addEventListener('dragend', () => {
        btn.style.cursor = 'grab';
      });

      section.appendChild(btn);
      itemButtons.push({ def, button: btn, section });
    }
    list.appendChild(section);
  }

  const empty = document.createElement('div');
  empty.style.cssText = CSS.empty;
  empty.textContent = 'No operators match your search.';
  empty.style.display = 'none';
  list.appendChild(empty);

  element.append(header, searchWrap, list, footer);

  const applyFilter = (): void => {
    const query = search.value.trim().toLowerCase();
    clearBtn.style.display = query ? 'block' : 'none';
    const perCategory = new Map<OpCategory, number>();
    let total = 0;
    for (const item of itemButtons) {
      const hay = `${item.def.op} ${item.def.label} ${item.def.category} ${CATEGORY_LABELS[item.def.category]} ${item.def.description}`.toLowerCase();
      const tokens = query.split(/\s+/).filter(Boolean);
      const match = tokens.every((tok) => hay.includes(tok));
      item.button.style.display = match ? 'flex' : 'none';
      if (match) {
        total++;
        perCategory.set(item.def.category, (perCategory.get(item.def.category) ?? 0) + 1);
      }
    }
    for (const [cat, entry] of sections) {
      const n = perCategory.get(cat) ?? 0;
      entry.section.style.display = n > 0 ? 'block' : 'none';
      entry.countEl.textContent = String(n);
    }
    empty.style.display = total === 0 ? 'block' : 'none';
    count.textContent = query ? `${total} / ${allDefs.length}` : String(allDefs.length);
  };

  search.addEventListener('input', applyFilter);
  search.addEventListener('keydown', (e) => {
    if (e.key === 'Enter') {
      e.preventDefault();
      const first = itemButtons.find((it) => it.button.style.display !== 'none');
      if (first) {
        options.onAddOp(first.def.op);
        options.onStatus?.(`Added ${first.def.label}.`, 'success');
      }
    } else if (e.key === 'Escape') {
      search.value = '';
      applyFilter();
      search.blur();
      e.stopPropagation();
    }
  });
  clearBtn.addEventListener('click', () => {
    search.value = '';
    applyFilter();
    search.focus();
  });

  applyFilter();

  return {
    element,
    focusSearch: () => {
      search.focus();
      search.select();
    },
    clearSearch: () => {
      search.value = '';
      applyFilter();
    },
    destroy: () => {
      if (element.parentElement) element.parentElement.removeChild(element);
    },
  };
}

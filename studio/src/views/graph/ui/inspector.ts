/**
 * QWAN Studio — Graph / Model view: inspector panel.
 *
 * Shows editable details for the selected node (name, operator, ports, typed
 * attributes), the selected edge, bulk-selection actions, and the live
 * validation issue list. Rebuilds only when a relevant signature changes and
 * restores keyboard focus/caret across rebuilds.
 */

import {
  type AttrDef,
  type AttrKind,
  type AttrValue,
  type GraphDocument,
  type ModelEdge,
  type ModelNode,
  type NodePorts,
  type OpCategory,
  type PortSpec,
  CATEGORY_COLOR_VARS,
  CATEGORY_FALLBACK_COLORS,
  OP_CATEGORIES,
  OP_LIST,
  TENSOR_TYPES,
  categoryColorVar,
  getNodePorts,
  getOpCategory,
  getOpDef,
  getOpLabel,
  isKnownOp,
  sanitizeAttrKey,
  validateAttrValue,
} from '../model/graph_types.js';
import type { GraphStore, GraphStoreState } from '../state/graph_store.js';

export interface InspectorOptions {
  onStatus?: (message: string, kind?: 'info' | 'error' | 'success') => void;
  /** Jump the spec editor to a spec line for an issue. */
  onRevealLine?: (line: number) => void;
}

export interface InspectorHandle {
  element: HTMLElement;
  refresh: () => void;
  destroy: () => void;
}

const S = {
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
  scroll: 'flex:1 1 auto;min-height:0;overflow-y:auto;padding:4px 12px 14px;scrollbar-width:thin',
  section: 'margin-top:12px;padding-top:12px;border-top:1px solid var(--qw-border-subtle,rgba(148,180,214,0.1))',
  sectionTitle: [
    'display:flex',
    'align-items:center',
    'justify-content:space-between',
    'gap:8px',
    'margin:0 0 8px',
    'font-size:10px',
    'font-weight:700',
    'letter-spacing:0.08em',
    'text-transform:uppercase',
    'color:var(--qw-text-subtle,#6f7f94)',
  ].join(';'),
  field: 'display:flex;flex-direction:column;gap:4px;margin-bottom:9px',
  label: 'font-size:10.5px;font-weight:600;color:var(--qw-text-muted,#9aa9bd);display:flex;align-items:center;gap:5px',
  hint: 'font-size:10px;color:var(--qw-text-subtle,#6f7f94);line-height:1.35',
  input: [
    'width:100%',
    'box-sizing:border-box',
    'height:28px',
    'padding:0 8px',
    'border-radius:6px',
    'border:1px solid var(--qw-border,rgba(148,180,214,0.16))',
    'background:var(--qw-bg-inset,#0a1018)',
    'color:var(--qw-text,#e8eef6)',
    'font:inherit',
    'font-size:12px',
    'outline:none',
  ].join(';'),
  mono: "font-family:var(--qw-font-mono,'JetBrains Mono',ui-monospace,monospace)",
  row: 'display:flex;align-items:center;gap:6px',
  btn: [
    'height:28px',
    'padding:0 9px',
    'border-radius:6px',
    'border:1px solid var(--qw-border,rgba(148,180,214,0.16))',
    'background:var(--qw-bg-surface-raised,#131c28)',
    'color:var(--qw-text,#e8eef6)',
    'font:inherit',
    'font-size:11.5px',
    'font-weight:600',
    'cursor:pointer',
    'white-space:nowrap',
  ].join(';'),
  btnGhost: [
    'height:24px',
    'padding:0 6px',
    'border-radius:5px',
    'border:1px solid transparent',
    'background:transparent',
    'color:var(--qw-text-muted,#9aa9bd)',
    'font:inherit',
    'font-size:11px',
    'cursor:pointer',
  ].join(';'),
  btnDanger: [
    'height:30px',
    'padding:0 10px',
    'border-radius:6px',
    'border:1px solid var(--qw-danger,#ff6f7f)',
    'background:var(--qw-danger-soft,rgba(255,111,127,0.12))',
    'color:var(--qw-danger,#ff6f7f)',
    'font:inherit',
    'font-size:11.5px',
    'font-weight:600',
    'cursor:pointer',
  ].join(';'),
};

function el<K extends keyof HTMLElementTagNameMap>(
  tag: K,
  style?: string,
  text?: string,
  className?: string,
): HTMLElementTagNameMap[K] {
  const node = document.createElement(tag);
  if (style) node.style.cssText = style;
  if (text !== undefined) node.textContent = text;
  if (className) node.className = className;
  return node;
}

function focusKey(node: HTMLElement, key: string): void {
  node.dataset.focusKey = key;
}

function defaultForKind(kind: AttrKind): AttrValue {
  switch (kind) {
    case 'int':
      return 0;
    case 'float':
      return 0;
    case 'bool':
      return false;
    case 'enum':
      return '';
    case 'int[]':
    case 'float[]':
      return [];
    case 'json':
      return {};
    default:
      return '';
  }
}

function parseNumberList(text: string, integer: boolean): number[] | null {
  const trimmed = text.trim();
  if (!trimmed) return [];
  let parts: string[];
  if (trimmed.startsWith('[')) {
    try {
      const parsed = JSON.parse(trimmed) as unknown;
      if (!Array.isArray(parsed)) return null;
      parts = parsed.map((v) => String(v));
    } catch {
      return null;
    }
  } else {
    parts = trimmed.split(/[,\s]+/).filter(Boolean);
  }
  const out: number[] = [];
  for (const part of parts) {
    const n = Number(part);
    if (!Number.isFinite(n)) return null;
    if (integer && !Number.isInteger(n)) return null;
    out.push(n);
  }
  return out;
}

function formatAttrForInput(value: AttrValue, kind: AttrKind): string {
  if (kind === 'int[]' || kind === 'float[]') {
    return Array.isArray(value) ? `[${value.join(', ')}]` : '[]';
  }
  if (kind === 'json') {
    try {
      return JSON.stringify(value);
    } catch {
      return 'null';
    }
  }
  if (value === null || value === undefined) return '';
  return String(value);
}

function attrTypeSummary(def: AttrDef): string {
  if (def.kind === 'enum' && def.options) return def.options.join(' | ');
  if (def.min !== undefined || def.max !== undefined) {
    const lo = def.min !== undefined ? def.min : '−∞';
    const hi = def.max !== undefined ? def.max : '∞';
    return `${def.kind} ∈ [${lo}, ${hi}]`;
  }
  return def.kind;
}

export function createInspector(store: GraphStore, options: InspectorOptions = {}): InspectorHandle {
  const element = el('div', S.panel, undefined, 'qw-graph-inspector');
  element.setAttribute('aria-label', 'Inspector');
  const scroll = el('div', S.scroll);
  element.appendChild(scroll);

  let lastSignature = '';
  let unsubscribe: (() => void) | null = null;
  let destroyed = false;

  const commitInvalid = (input: HTMLElement, message: string): void => {
    input.style.borderColor = 'var(--qw-danger,#ff6f7f)';
    input.title = message;
    options.onStatus?.(message, 'error');
  };

  const renderAttrEditor = (node: ModelNode, key: string, def: AttrDef | null, value: AttrValue): HTMLElement => {
    const wrap = el('div', S.field);
    const labelRow = el('div', 'display:flex;align-items:center;justify-content:space-between;gap:6px');
    const label = el('label', S.label);
    const dot = el('span', `width:5px;height:5px;border-radius:50%;flex:0 0 auto;background:${def ? 'var(--qw-accent,#57e3c2)' : 'var(--qw-warning,#f6be5c)'}`);
    label.append(dot, document.createTextNode(key));
    const kindTag = el('span', `${S.mono};font-size:9.5px;color:var(--qw-text-subtle,#6f7f94)`, def ? attrTypeSummary(def) : 'custom · inferred');
    labelRow.append(label, kindTag);
    wrap.appendChild(labelRow);

    const kind: AttrKind = def ? def.kind : inferKind(value);
    let control: HTMLInputElement | HTMLSelectElement | HTMLTextAreaElement;

    if (kind === 'enum' && def?.options) {
      const select = el('select', S.input);
      focusKey(select, `attr:${key}`);
      for (const opt of def.options) {
        const o = el('option');
        o.value = opt;
        o.textContent = opt;
        select.appendChild(o);
      }
      select.value = typeof value === 'string' ? value : String(def.default ?? '');
      select.addEventListener('change', () => {
        store.setNodeAttr(node.id, key, select.value);
      });
      control = select;
    } else if (kind === 'bool') {
      const row = el('label', `${S.row};height:28px;cursor:pointer;color:var(--qw-text,#e8eef6);font-size:12px`);
      const cb = el('input');
      cb.type = 'checkbox';
      cb.checked = Boolean(value);
      cb.style.cssText = 'accent-color:var(--qw-accent,#57e3c2);width:14px;height:14px;margin:0;cursor:pointer';
      focusKey(cb, `attr:${key}`);
      cb.addEventListener('change', () => {
        store.setNodeAttr(node.id, key, cb.checked);
      });
      row.append(cb, document.createTextNode(value ? 'true' : 'false'));
      cb.addEventListener('change', () => {
        const txt = row.lastChild;
        if (txt && txt.nodeType === Node.TEXT_NODE) txt.textContent = cb.checked ? 'true' : 'false';
      });
      wrap.appendChild(row);
      return wrap;
    } else if (kind === 'string') {
      const input = el('input', S.input);
      input.type = 'text';
      input.value = value === null || value === undefined ? '' : String(value);
      input.spellcheck = false;
      focusKey(input, `attr:${key}`);
      input.addEventListener('change', () => {
        store.setNodeAttr(node.id, key, input.value);
      });
      control = input;
    } else if (kind === 'json') {
      const input = el('input', `${S.input};${S.mono};font-size:11px`);
      input.type = 'text';
      input.value = formatAttrForInput(value, 'json');
      input.spellcheck = false;
      focusKey(input, `attr:${key}`);
      input.addEventListener('change', () => {
        try {
          const parsed = JSON.parse(input.value) as AttrValue;
          store.setNodeAttr(node.id, key, parsed);
        } catch {
          commitInvalid(input, `${key}: invalid JSON.`);
        }
      });
      control = input;
    } else if (kind === 'int[]' || kind === 'float[]') {
      const input = el('input', `${S.input};${S.mono};font-size:11px`);
      input.type = 'text';
      input.value = formatAttrForInput(value, kind);
      input.placeholder = kind === 'int[]' ? '[1, 128]' : '[0.1, 0.2]';
      input.spellcheck = false;
      focusKey(input, `attr:${key}`);
      input.addEventListener('change', () => {
        const list = parseNumberList(input.value, kind === 'int[]');
        if (!list) {
          commitInvalid(input, `${key}: expected a list of ${kind === 'int[]' ? 'integers' : 'numbers'}.`);
          return;
        }
        if (def) {
          const err = validateAttrValue(def, list);
          if (err) {
            commitInvalid(input, err);
            return;
          }
        }
        input.style.borderColor = '';
        input.title = '';
        store.setNodeAttr(node.id, key, list);
      });
      control = input;
    } else {
      // int / float
      const input = el('input', S.input);
      input.type = 'number';
      input.step = kind === 'int' ? '1' : 'any';
      if (def?.min !== undefined) input.min = String(def.min);
      if (def?.max !== undefined) input.max = String(def.max);
      input.value = typeof value === 'number' ? String(value) : String(def?.default ?? 0);
      focusKey(input, `attr:${key}`);
      input.addEventListener('change', () => {
        if (input.value.trim() === '') {
          commitInvalid(input, `${key}: a number is required.`);
          return;
        }
        const num = Number(input.value);
        if (!Number.isFinite(num)) {
          commitInvalid(input, `${key}: not a valid number.`);
          return;
        }
        if (kind === 'int' && !Number.isInteger(num)) {
          commitInvalid(input, `${key}: must be an integer.`);
          return;
        }
        if (def) {
          const err = validateAttrValue(def, num);
          if (err) {
            commitInvalid(input, err);
            return;
          }
        }
        input.style.borderColor = '';
        input.title = '';
        store.setNodeAttr(node.id, key, num);
      });
      control = input;
    }

    if (def?.description) {
      control.title = def.description;
    }
    wrap.appendChild(control);

    if (def?.description) {
      wrap.appendChild(el('div', S.hint, def.description));
    }
    return wrap;
  };

  const inferKind = (value: AttrValue): AttrKind => {
    if (typeof value === 'boolean') return 'bool';
    if (typeof value === 'number') return Number.isInteger(value) ? 'int' : 'float';
    if (Array.isArray(value)) return value.every((v) => typeof v === 'number' && Number.isInteger(v)) ? 'int[]' : 'float[]';
    if (value !== null && typeof value === 'object') return 'json';
    return 'string';
  };

  const renderModelSection = (doc: GraphDocument): HTMLElement => {
    const section = el('div', 'padding-top:10px');
    const title = el('div', S.sectionTitle, 'Model');
    section.appendChild(title);
    const field = el('div', S.field);
    const label = el('label', S.label, 'Name');
    const input = el('input', `${S.input};${S.mono};font-size:11.5px`);
    input.type = 'text';
    input.value = doc.name;
    input.spellcheck = false;
    focusKey(input, 'model:name');
    input.addEventListener('change', () => {
      store.setModelName(input.value);
    });
    field.append(label, input);
    section.appendChild(field);
    const stats = el('div', `${S.hint};display:flex;gap:12px`);
    stats.append(
      el('span', '', `${doc.nodes.length} node${doc.nodes.length === 1 ? '' : 's'}`),
      el('span', '', `${doc.edges.length} edge${doc.edges.length === 1 ? '' : 's'}`),
    );
    section.appendChild(stats);
    return section;
  };

  const renderPortRow = (node: ModelNode, dir: 'in' | 'out', port: PortSpec, index: number, total: number): HTMLElement => {
    const row = el('div', `${S.row};margin-bottom:4px`);
    const nameInput = el('input', `${S.input};height:26px;flex:1 1 70px;min-width:0;font-size:11.5px`);
    nameInput.type = 'text';
    nameInput.value = port.name;
    nameInput.spellcheck = false;
    nameInput.title = `Port name (${dir === 'in' ? 'input' : 'output'})`;
    focusKey(nameInput, `port:${dir}:${index}:name`);
    nameInput.addEventListener('change', () => {
      const clean = nameInput.value.trim();
      if (!clean) {
        commitInvalid(nameInput, 'Port name cannot be empty.');
        return;
      }
      if (clean === port.name) return;
      if (getNodePorts(node)[dir === 'in' ? 'inputs' : 'outputs'].some((p) => p.name === clean)) {
        commitInvalid(nameInput, `Port "${clean}" already exists.`);
        return;
      }
      store.renameNodePort(node.id, dir, port.name, clean);
    });

    const typeSelect = el('select', `${S.input};height:26px;width:82px;flex:0 0 auto;font-size:11px;${S.mono}`);
    typeSelect.title = 'Port tensor type';
    focusKey(typeSelect, `port:${dir}:${index}:type`);
    const types = TENSOR_TYPES.includes(port.type as (typeof TENSOR_TYPES)[number])
      ? [...TENSOR_TYPES]
      : [...TENSOR_TYPES, port.type];
    for (const tt of types) {
      const o = el('option');
      o.value = tt;
      o.textContent = tt;
      typeSelect.appendChild(o);
    }
    typeSelect.value = port.type || 'any';
    typeSelect.addEventListener('change', () => {
      store.setNodePortType(node.id, dir, port.name, typeSelect.value);
    });

    const removeBtn = el('button', `${S.btnGhost};flex:0 0 auto;font-size:14px;line-height:1`, '×');
    removeBtn.type = 'button';
    removeBtn.title = `Remove ${dir === 'in' ? 'input' : 'output'} port "${port.name}"`;
    removeBtn.setAttribute('aria-label', `Remove port ${port.name}`);
    removeBtn.disabled = total <= 0;
    removeBtn.addEventListener('click', () => {
      const edges = dir === 'in' ? 'incoming edges are removed' : 'outgoing edges are removed';
      void edges;
      store.removeNodePort(node.id, dir, port.name);
    });

    row.append(nameInput, typeSelect);
    if (dir === 'in') {
      const optLabel = el('label', 'display:flex;align-items:center;gap:3px;font-size:10px;color:var(--qw-text-subtle,#6f7f94);cursor:pointer;flex:0 0 auto');
      const cb = el('input');
      cb.type = 'checkbox';
      cb.checked = Boolean(port.optional);
      cb.title = 'Optional input';
      cb.style.cssText = 'margin:0;accent-color:var(--qw-accent,#57e3c2);width:12px;height:12px;cursor:pointer';
      focusKey(cb, `port:${dir}:${index}:opt`);
      cb.addEventListener('change', () => {
        store.setNodePortOptional(node.id, dir, port.name, cb.checked);
      });
      optLabel.title = 'Optional input';
      optLabel.append(cb, document.createTextNode('opt'));
      row.append(optLabel);
    }
    row.append(removeBtn);
    return row;
  };

  const renderPortsSection = (node: ModelNode): HTMLElement => {
    const ports: NodePorts = getNodePorts(node);
    const section = el('div', S.section);
    const title = el('div', S.sectionTitle);
    title.append(el('span', '', 'Ports'));
    if (node.ports) {
      const reset = el('button', `${S.btnGhost};font-size:10px;height:20px`, 'Reset to op defaults');
      reset.type = 'button';
      reset.title = 'Remove explicit port overrides and use the operator defaults';
      reset.addEventListener('click', () => store.setNodePorts(node.id, undefined));
      title.append(reset);
    }
    section.appendChild(title);

    const makeGroup = (dir: 'in' | 'out', label: string, list: PortSpec[]): void => {
      const head = el('div', `${S.label};margin:6px 0 4px`);
      head.textContent = `${label} (${list.length})`;
      section.appendChild(head);
      if (list.length === 0) {
        section.appendChild(el('div', `${S.hint};margin-bottom:4px`, dir === 'in' ? 'No inputs.' : 'No outputs.'));
      }
      list.forEach((port, i) => section.appendChild(renderPortRow(node, dir, port, i, list.length)));
      const add = el('button', `${S.btnGhost};font-size:10.5px;margin-top:1px`, `+ Add ${dir === 'in' ? 'input' : 'output'} port`);
      add.type = 'button';
      add.addEventListener('click', () => {
        const existing = new Set(list.map((p) => p.name));
        let n = 1;
        let name = `${dir === 'in' ? 'in' : 'out'}_${n}`;
        while (existing.has(name)) {
          n++;
          name = `${dir === 'in' ? 'in' : 'out'}_${n}`;
        }
        store.addNodePort(node.id, dir, { name, type: 'any' });
      });
      section.appendChild(add);
    };

    makeGroup('in', 'Inputs', ports.inputs);
    makeGroup('out', 'Outputs', ports.outputs);
    return section;
  };

  const renderAttrsSection = (node: ModelNode): HTMLElement => {
    const section = el('div', S.section);
    const title = el('div', S.sectionTitle, 'Attributes');
    section.appendChild(title);
    const def = getOpDef(node.op);
    const known = new Map(def.attrs.map((a) => [a.name, a]));
    const ordered: string[] = [];
    for (const a of def.attrs) if (a.name in node.attrs) ordered.push(a.name);
    for (const key of Object.keys(node.attrs).sort()) if (!ordered.includes(key)) ordered.push(key);

    if (ordered.length === 0) {
      section.appendChild(el('div', `${S.hint};margin-bottom:6px`, 'This operator has no attributes.'));
    }

    for (const key of ordered) {
      const attrDef = known.get(key) ?? null;
      const fieldWrap = el('div', 'position:relative');
      fieldWrap.appendChild(renderAttrEditor(node, key, attrDef, node.attrs[key]));
      if (!attrDef) {
        const remove = el(
          'button',
          `${S.btnGhost};position:absolute;right:0;top:-2px;font-size:13px;line-height:1;padding:0 4px;height:18px`,
          '×',
        );
        remove.type = 'button';
        remove.title = `Remove custom attribute "${key}"`;
        remove.addEventListener('click', () => store.removeNodeAttr(node.id, key));
        fieldWrap.appendChild(remove);
      }
      section.appendChild(fieldWrap);
    }

    // Add custom attribute.
    const adder = el('div', `${S.row};margin-top:8px;padding-top:8px;border-top:1px dashed var(--qw-border-subtle,rgba(148,180,214,0.1))`);
    const keyInput = el('input', `${S.input};height:26px;flex:1 1 auto;min-width:0;font-size:11px;${S.mono}`);
    keyInput.type = 'text';
    keyInput.placeholder = 'new_attr';
    keyInput.spellcheck = false;
    keyInput.setAttribute('aria-label', 'New attribute name');
    focusKey(keyInput, 'attr:new:key');
    let selectedKind: AttrKind = 'string';
    const kindSelect = el('select', `${S.input};height:26px;width:64px;flex:0 0 auto;font-size:10.5px;${S.mono}`);
    kindSelect.setAttribute('aria-label', 'New attribute type');
    focusKey(kindSelect, 'attr:new:kind');
    for (const k of ['string', 'int', 'float', 'bool', 'int[]', 'float[]', 'json'] as AttrKind[]) {
      const o = el('option');
      o.value = k;
      o.textContent = k;
      kindSelect.appendChild(o);
    }
    kindSelect.addEventListener('change', () => {
      selectedKind = kindSelect.value as AttrKind;
    });
    const addBtn = el('button', `${S.btn};height:26px;padding:0 8px;font-size:11px`, 'Add');
    addBtn.type = 'button';
    addBtn.addEventListener('click', () => {
      const raw = keyInput.value.trim();
      const key = sanitizeAttrKey(raw);
      if (!raw || !key) {
        commitInvalid(keyInput, 'Enter a valid attribute name.');
        return;
      }
      if (key in node.attrs) {
        commitInvalid(keyInput, `Attribute "${key}" already exists.`);
        return;
      }
      store.addNodeAttr(node.id, key, defaultForKind(selectedKind));
      keyInput.value = '';
    });
    adder.append(keyInput, kindSelect, addBtn);
    section.appendChild(adder);
    const note = el('div', `${S.hint};margin-top:6px`, 'Custom attributes are preserved in the spec as warnings until the operator schema knows them.');
    section.appendChild(note);
    return section;
  };

  const renderNodeInspector = (doc: GraphDocument, node: ModelNode): HTMLElement[] => {
    const out: HTMLElement[] = [];

    const header = el('div', 'padding-top:10px');
    const hTitle = el('div', S.sectionTitle);
    const nameWrap = el('span', 'display:flex;align-items:center;gap:6px');
    const dot = el('span', `width:8px;height:8px;border-radius:50%;background:var(${categoryColorVar(getOpCategory(node.op))},${CATEGORY_FALLBACK_COLORS[getOpCategory(node.op)]})`);
    nameWrap.append(dot, document.createTextNode('Node'));
    hTitle.append(nameWrap, el('span', `${S.mono};font-size:9.5px;color:var(--qw-text-subtle,#6f7f94);text-transform:none;letter-spacing:0`, node.id));
    header.appendChild(hTitle);

    const nameField = el('div', S.field);
    nameField.appendChild(el('label', S.label, 'Name'));
    const nameInput = el('input', S.input);
    nameInput.type = 'text';
    nameInput.value = node.name;
    nameInput.spellcheck = false;
    focusKey(nameInput, 'node:name');
    nameInput.addEventListener('change', () => {
      const clean = nameInput.value.trim();
      if (!clean) {
        commitInvalid(nameInput, 'Node name cannot be empty.');
        return;
      }
      store.setNodeName(node.id, clean);
    });
    nameField.appendChild(nameInput);
    header.appendChild(nameField);

    const opField = el('div', S.field);
    opField.appendChild(el('label', S.label, 'Operator'));
    const opSelect = el('select', `${S.input};${S.mono};font-size:11.5px`);
    focusKey(opSelect, 'node:op');
    for (const cat of OP_CATEGORIES) {
      const group = el('optgroup');
      group.label = cat;
      for (const def of OP_LIST) {
        if (def.category !== cat) continue;
        const o = el('option');
        o.value = def.op;
        o.textContent = `${def.label} · ${def.op}`;
        group.appendChild(o);
      }
      opSelect.appendChild(group);
    }
    if (!isKnownOp(node.op)) {
      const o = el('option');
      o.value = node.op;
      o.textContent = `${node.op} (unknown)`;
      opSelect.insertBefore(o, opSelect.firstChild);
    }
    opSelect.value = node.op;
    opSelect.addEventListener('change', () => {
      if (opSelect.value === node.op) return;
      store.setNodeOp(node.id, opSelect.value);
      options.onStatus?.(`Changed operator to ${getOpLabel(opSelect.value)}.`, 'info');
    });
    opField.appendChild(opSelect);
    const def = getOpDef(node.op);
    opField.appendChild(el('div', S.hint, def.description));
    header.appendChild(opField);

    // Position row.
    const posRow = el('div', `${S.row};margin-bottom:9px`);
    const makePosInput = (axis: 'x' | 'y'): HTMLElement => {
      const f = el('div', `${S.field};flex:1 1 0;margin-bottom:0`);
      f.appendChild(el('label', S.label, axis.toUpperCase()));
      const inp = el('input', `${S.input};${S.mono};font-size:11px`);
      inp.type = 'number';
      inp.step = '10';
      inp.value = String(Math.round(node[axis]));
      focusKey(inp, `node:pos:${axis}`);
      inp.addEventListener('change', () => {
        const v = Number(inp.value);
        if (!Number.isFinite(v)) {
          commitInvalid(inp, 'Position must be a number.');
          return;
        }
        if (axis === 'x') store.setNodePosition(node.id, v, node.y);
        else store.setNodePosition(node.id, node.x, v);
      });
      f.appendChild(inp);
      return f;
    };
    posRow.append(makePosInput('x'), makePosInput('y'));
    header.appendChild(posRow);

    // Actions.
    const actions = el('div', `${S.row};margin-bottom:2px`);
    const dup = el('button', S.btn, 'Duplicate');
    dup.type = 'button';
    dup.title = 'Duplicate selected node (Ctrl/Cmd+D)';
    dup.addEventListener('click', () => store.duplicateSelected());
    const del = el('button', S.btnDanger, 'Delete');
    del.type = 'button';
    del.style.flex = '1 1 auto';
    del.title = 'Delete selected node (Delete)';
    del.addEventListener('click', () => store.removeSelected());
    actions.append(dup, del);
    header.appendChild(actions);
    out.push(header);

    out.push(renderPortsSection(node));
    out.push(renderAttrsSection(node));
    return out;
  };

  const renderEdgeInspector = (doc: GraphDocument, edge: ModelEdge): HTMLElement => {
    const section = el('div', 'padding-top:10px');
    const title = el('div', S.sectionTitle);
    title.append(el('span', '', 'Edge'), el('span', `${S.mono};font-size:9.5px;color:var(--qw-text-subtle,#6f7f94);text-transform:none;letter-spacing:0`, edge.id));
    section.appendChild(title);

    const fromNode = doc.nodes.find((n) => n.id === edge.from.node);
    const toNode = doc.nodes.find((n) => n.id === edge.to.node);
    const box = el(
      'div',
      `padding:9px 10px;border-radius:7px;border:1px solid var(--qw-border-subtle,rgba(148,180,214,0.1));background:var(--qw-bg-inset,#0a1018);margin-bottom:9px;${S.mono};font-size:11px;line-height:1.7`,
    );
    const line = (label: string, value: string): void => {
      const r = el('div', 'display:flex;gap:8px');
      r.append(el('span', 'color:var(--qw-text-subtle,#6f7f94);flex:0 0 34px', label), el('span', 'overflow-wrap:anywhere', value));
      box.appendChild(r);
    };
    line('from', `${fromNode?.name ?? edge.from.node}.${edge.from.port}`);
    line('to', `${toNode?.name ?? edge.to.node}.${edge.to.port}`);
    line('id', edge.id);
    section.appendChild(box);

    if (!fromNode || !toNode) {
      section.appendChild(el('div', `${S.hint};color:var(--qw-danger,#ff6f7f);margin-bottom:8px`, 'This edge references a missing node.'));
    }

    const actions = el('div', S.row);
    const del = el('button', `${S.btnDanger};flex:1 1 auto`, 'Disconnect edge');
    del.type = 'button';
    del.addEventListener('click', () => store.disconnect(edge.id));
    actions.appendChild(del);
    section.appendChild(actions);
    if (fromNode) {
      const selectFrom = el('button', `${S.btnGhost};font-size:10.5px;margin-top:8px`, `Select source node "${fromNode.name}"`);
      selectFrom.type = 'button';
      selectFrom.addEventListener('click', () => store.selectNodes([fromNode.id]));
      section.appendChild(selectFrom);
    }
    return section;
  };

  const renderMultiInspector = (doc: GraphDocument, state: GraphStoreState): HTMLElement => {
    const section = el('div', 'padding-top:10px');
    const sel = state.selection;
    const title = el('div', S.sectionTitle, `${sel.nodeIds.length} nodes · ${sel.edgeIds.length} edges selected`);
    section.appendChild(title);
    const actions = el('div', `${S.row};margin-bottom:9px`);
    const dup = el('button', S.btn, 'Duplicate');
    dup.type = 'button';
    dup.addEventListener('click', () => store.duplicateSelected());
    const del = el('button', `${S.btnDanger};flex:1 1 auto`, 'Delete selection');
    del.type = 'button';
    del.addEventListener('click', () => store.removeSelected());
    actions.append(dup, del);
    section.appendChild(actions);

    if (sel.nodeIds.length > 0) {
      const list = el('div', `display:flex;flex-direction:column;gap:2px;max-height:190px;overflow-y:auto;border-top:1px solid var(--qw-border-subtle,rgba(148,180,214,0.1));padding-top:7px`);
      for (const id of sel.nodeIds) {
        const node = doc.nodes.find((n) => n.id === id);
        if (!node) continue;
        const row = el('button', `${S.btnGhost};display:flex;align-items:center;gap:6px;width:100%;text-align:left;height:24px;font-size:11px`);
        row.type = 'button';
        row.title = `Select only "${node.name}"`;
        const d = el('span', `width:6px;height:6px;border-radius:50%;flex:0 0 auto;background:var(${categoryColorVar(getOpCategory(node.op))},${CATEGORY_FALLBACK_COLORS[getOpCategory(node.op)]})`);
        row.append(d, el('span', 'overflow:hidden;text-overflow:ellipsis;white-space:nowrap;flex:1 1 auto', node.name), el('span', `${S.mono};font-size:9.5px;color:var(--qw-text-subtle,#6f7f94)`, node.op));
        row.addEventListener('click', () => store.selectNodes([node.id]));
        list.appendChild(row);
      }
      section.appendChild(list);
    }
    return section;
  };

  const renderIssues = (state: GraphStoreState): HTMLElement => {
    const section = el('div', S.section);
    const title = el('div', S.sectionTitle);
    const v = state.validation;
    title.append(
      el('span', '', `Validation · ${v.errorCount} error${v.errorCount === 1 ? '' : 's'} · ${v.warningCount} warning${v.warningCount === 1 ? '' : 's'}`),
    );
    section.appendChild(title);

    if (state.issues.length === 0) {
      const ok = el('div', `${S.hint};color:var(--qw-success,#47df9a)`, '✓ Graph is valid — no issues.');
      section.appendChild(ok);
      return section;
    }

    const list = el('div', 'display:flex;flex-direction:column;gap:4px');
    const sorted = [...state.issues].sort((a, b) => {
      if (a.severity !== b.severity) return a.severity === 'error' ? -1 : 1;
      return (a.line ?? 1e9) - (b.line ?? 1e9);
    });
    for (const issue of sorted) {
      const isError = issue.severity === 'error';
      const color = isError ? 'var(--qw-danger,#ff6f7f)' : 'var(--qw-warning,#f6be5c)';
      const item = el(
        'button',
        [
          'display:flex',
          'align-items:flex-start',
          'gap:7px',
          'width:100%',
          'text-align:left',
          'padding:6px 7px',
          'border-radius:6px',
          'border:1px solid transparent',
          'background:transparent',
          'color:var(--qw-text,#e8eef6)',
          'font:inherit',
          'font-size:11px',
          'line-height:1.4',
          'cursor:pointer',
        ].join(';'),
      );
      item.type = 'button';
      const dot = el('span', `width:7px;height:7px;border-radius:50%;flex:0 0 auto;margin-top:4px;background:${color}`);
      const body = el('span', 'flex:1 1 auto;min-width:0');
      body.appendChild(el('span', 'display:block;overflow-wrap:anywhere', issue.message));
      const meta: string[] = [];
      if (issue.line !== undefined) meta.push(`line ${issue.line}`);
      meta.push(issue.code);
      body.appendChild(el('span', `${S.mono};display:block;margin-top:2px;font-size:9.5px;color:var(--qw-text-subtle,#6f7f94)`, meta.join(' · ')));
      item.append(dot, body);
      item.title = isError ? 'Error — click to locate' : 'Warning — click to locate';
      item.addEventListener('mouseenter', () => {
        item.style.background = 'var(--qw-bg-hover, rgba(148,180,214,0.08))';
      });
      item.addEventListener('mouseleave', () => {
        item.style.background = 'transparent';
      });
      item.addEventListener('click', () => {
        if (issue.nodeId) {
          store.selectNodes([issue.nodeId]);
        } else if (issue.edgeId) {
          store.selectEdge(issue.edgeId);
        }
        if (issue.line !== undefined) options.onRevealLine?.(issue.line);
      });
      list.appendChild(item);
    }
    section.appendChild(list);
    return section;
  };

  const render = (state: GraphStoreState): void => {
    const doc = state.document;
    const sel = state.selection;
    const sig = JSON.stringify([
      doc.name,
      sel.nodeIds,
      sel.edgeIds,
      doc.nodes.map((n) => [n.id, n.name, n.op, n.x, n.y, n.attrs, n.ports ?? null]),
      doc.edges.map((e) => [e.id, e.from, e.to]),
      state.issues.map((i) => [i.severity, i.code, i.message, i.nodeId ?? null, i.edgeId ?? null, i.line ?? null]),
      getNodePortsSignature(doc),
    ]);
    if (sig === lastSignature) return;
    lastSignature = sig;

    // Capture focus + caret.
    const active = document.activeElement as HTMLElement | null;
    const activeKey = active && element.contains(active) ? active.dataset.focusKey ?? null : null;
    let selStart: number | null = null;
    let selEnd: number | null = null;
    if (activeKey && (active instanceof HTMLInputElement || active instanceof HTMLTextAreaElement)) {
      try {
        selStart = active.selectionStart;
        selEnd = active.selectionEnd;
      } catch {
        // number inputs throw on selection access
      }
    }

    scroll.textContent = '';
    scroll.appendChild(renderModelSection(doc));

    if (sel.nodeIds.length === 1 && sel.edgeIds.length === 0) {
      const node = doc.nodes.find((n) => n.id === sel.nodeIds[0]);
      if (node) {
        for (const sec of renderNodeInspector(doc, node)) scroll.appendChild(sec);
      }
    } else if (sel.edgeIds.length === 1 && sel.nodeIds.length === 0) {
      const edge = doc.edges.find((e) => e.id === sel.edgeIds[0]);
      if (edge) scroll.appendChild(renderEdgeInspector(doc, edge));
    } else if (sel.nodeIds.length + sel.edgeIds.length > 0) {
      scroll.appendChild(renderMultiInspector(doc, state));
    } else {
      const hint = el('div', 'padding:14px 2px 2px');
      hint.appendChild(el('div', `${S.hint};font-size:11.5px`, 'Select a node to edit its operator, ports and attributes, or select an edge to inspect the connection.'));
      scroll.appendChild(hint);
    }

    scroll.appendChild(renderIssues(state));

    // Restore focus + caret.
    if (activeKey) {
      const next = scroll.querySelector<HTMLElement>(`[data-focus-key="${activeKey.replace(/"/g, '\\"')}"]`);
      if (next) {
        next.focus({ preventScroll: true });
        if (selStart !== null && selEnd !== null && (next instanceof HTMLInputElement || next instanceof HTMLTextAreaElement)) {
          try {
            next.setSelectionRange(selStart, selEnd);
          } catch {
            // ignore unsupported input types
          }
        }
      }
    }
  };

  unsubscribe = store.subscribe((state) => {
    if (!destroyed) render(state);
  });
  render(store.getState());

  return {
    element,
    refresh: () => render(store.getState()),
    destroy: () => {
      destroyed = true;
      if (unsubscribe) unsubscribe();
      if (element.parentElement) element.parentElement.removeChild(element);
    },
  };
}

function getNodePortsSignature(doc: GraphDocument): unknown {
  return doc.nodes.map((n) => {
    const p = getNodePorts(n);
    return [n.id, p.inputs.map((x) => [x.name, x.type, x.optional ?? false]), p.outputs.map((x) => [x.name, x.type])];
  });
}

/** Re-exported for tests / callers that want to inspect operator metadata. */
export function opCategoriesForLegend(): { category: OpCategory; colorVar: string; fallback: string }[] {
  return OP_CATEGORIES.map((c) => ({ category: c, colorVar: CATEGORY_COLOR_VARS[c], fallback: CATEGORY_FALLBACK_COLORS[c] }));
}

/** Unused type anchor kept for consumers that import it alongside. */
export type InspectorAttrKind = AttrKind;

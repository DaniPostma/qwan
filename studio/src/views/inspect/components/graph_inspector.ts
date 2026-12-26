/**
 * Graph inspector: node/edge tables, op counts, topological order, and an
 * attribute viewer with node-level filtering.
 */

import { QbinBankInfo } from '../types';
import { fmtInt, h } from '../../train/util';

export interface GraphInspectorHandle {
  element: HTMLElement;
  setBank(info: QbinBankInfo | null): void;
  destroy(): void;
}

function escapeText(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}
function escapeAttr(text: string): string {
  return escapeText(text).replace(/"/g, '&quot;');
}

export function createGraphInspector(): GraphInspectorHandle {
  const root = h('div', { class: 'qw-graph-inspector' });
  const content = h('div', { class: 'qw-graph-content' });
  const emptyEl = h('div', { class: 'qw-card qw-empty' },
    h('p', { text: 'No graph sections found.' }),
    h('p', { class: 'qw-muted', text: 'This qbin does not contain GraphMeta / GraphNodes / GraphEdges / GraphAttrs sections.' }),
  );
  root.append(content, emptyEl);

  let bank: QbinBankInfo | null = null;
  let selectedNodeId: number | null = null;
  let opFilter: string | null = null;
  let nodeQuery = '';

  const render = (): void => {
    content.replaceChildren();
    const graph = bank?.graph;
    if (!bank || !graph || !graph.present) {
      content.hidden = true;
      emptyEl.hidden = false;
      return;
    }
    content.hidden = false;
    emptyEl.hidden = true;

    const nodeById = new Map(graph.nodes.map((n) => [n.id, n]));
    const nameOf = (id: number): string => nodeById.get(id)?.name ?? `#${id}`;
    const opOf = (id: number): string => nodeById.get(id)?.op ?? '?';

    // -- Overview stats -----------------------------------------------------
    const stats: Array<[string, string, string?]> = [
      ['Nodes', fmtInt(graph.nodes.length)],
      ['Edges', fmtInt(graph.edges.length)],
      ['Attributes', fmtInt(graph.attrs.length)],
      ['Inputs', fmtInt(graph.inputs.length)],
      ['Outputs', fmtInt(graph.outputs.length)],
      ['Topological order', graph.topoValid ? 'valid DAG' : `${graph.cycleNodes.length} in cycle`, graph.topoValid ? 'is-good' : 'is-bad'],
    ];
    const statGrid = h('div', { class: 'qw-stat-grid qw-graph-stats' });
    for (const [label, value, cls] of stats) {
      statGrid.append(
        h('div', { class: `qw-stat-card${cls ? ` ${cls}` : ''}` },
          h('span', { class: 'qw-stat-label', text: label }),
          h('span', { class: 'qw-stat-value qw-mono', text: value }),
        ),
      );
    }

    // -- Warnings -----------------------------------------------------------
    const warnEl = h('div', { class: 'qw-graph-warnings' });
    for (const w of graph.warnings.slice(0, 8)) {
      warnEl.append(h('div', { class: 'qw-alert qw-alert-warning', text: w }));
    }

    // -- Op counts ----------------------------------------------------------
    const maxOp = Math.max(1, ...graph.opCounts.map((o) => o.count));
    const opCard = h('section', { class: 'qw-card qw-op-counts', attrs: { 'aria-label': 'Operation counts' } });
    opCard.append(
      h('div', { class: 'qw-card-head' },
        h('div', { class: 'qw-card-headline' },
          h('h3', { class: 'qw-card-title', text: 'Operation counts' }),
          h('span', { class: 'qw-card-subtitle', text: graph.opCounts.length ? 'Click an op to filter nodes' : '' }),
        ),
        opFilter ? h('button', { class: 'qw-btn qw-btn-ghost qw-btn-xs', text: 'Clear op filter', attrs: { type: 'button' }, on: { click: () => { opFilter = null; render(); } } }) : null,
      ),
    );
    if (graph.opCounts.length === 0) {
      opCard.append(h('div', { class: 'qw-empty qw-empty-sm', text: 'No nodes to summarize.' }));
    } else {
      const opList = h('div', { class: 'qw-op-list' });
      for (const { op, count } of graph.opCounts) {
        const active = opFilter === op;
        const btn = h('button', {
          class: `qw-op-row${active ? ' is-active' : ''}`,
          attrs: { type: 'button', 'aria-pressed': active ? 'true' : 'false', title: `Filter nodes by op "${op}"` },
        });
        btn.innerHTML = `
          <span class="qw-op-name qw-mono">${escapeText(op)}</span>
          <span class="qw-op-bar"><span class="qw-op-bar-fill" style="width:${((count / maxOp) * 100).toFixed(1)}%"></span></span>
          <span class="qw-op-count qw-mono">${count}</span>`;
        btn.addEventListener('click', () => {
          opFilter = opFilter === op ? null : op;
          render();
        });
        opList.append(btn);
      }
      opCard.append(opList);
    }

    // -- Topological order --------------------------------------------------
    const topoCard = h('section', { class: 'qw-card qw-topo-card', attrs: { 'aria-label': 'Topological order' } });
    const topoHead = h('div', { class: 'qw-card-head' },
      h('div', { class: 'qw-card-headline' },
        h('h3', { class: 'qw-card-title', text: 'Topological order' }),
        h('span', { class: 'qw-card-subtitle', text: graph.topoValid ? 'Kahn ordering, deterministic tie-break by node id' : `Cycle detected — ${graph.cycleNodes.length} node(s) not ordered` }),
      ),
    );
    topoCard.append(topoHead);
    if (graph.topoOrder.length === 0) {
      topoCard.append(h('div', { class: 'qw-empty qw-empty-sm', text: 'No ordered nodes.' }));
    } else {
      const strip = h('ol', { class: 'qw-topo-strip', attrs: { 'aria-label': 'Topological node order' } });
      graph.topoOrder.forEach((id, rank) => {
        const n = nodeById.get(id);
        const active = selectedNodeId === id;
        const li = h('li', { class: 'qw-topo-item' });
        const btn = h('button', {
          class: `qw-topo-chip${active ? ' is-selected' : ''}`,
          attrs: { type: 'button', title: `${n?.name ?? id} (${n?.op ?? '?'})` },
        });
        btn.innerHTML = `<span class="qw-topo-rank">${rank}</span><span class="qw-topo-name">${escapeText(n?.name ?? `#${id}`)}</span>`;
        btn.addEventListener('click', () => {
          selectedNodeId = selectedNodeId === id ? null : id;
          render();
        });
        li.append(btn);
        strip.append(li);
      });
      topoCard.append(strip);
    }
    if (!graph.topoValid && graph.cycleNodes.length) {
      topoCard.append(
        h('div', { class: 'qw-alert qw-alert-warning', text: `Cycle nodes: ${graph.cycleNodes.map((id) => nameOf(id)).join(', ')}` }),
      );
    }
    const ioEl = h('div', { class: 'qw-graph-io' });
    ioEl.append(
      h('span', { class: 'qw-fact-chip' }, h('span', { class: 'qw-fact-key', text: 'inputs' }), h('span', { class: 'qw-fact-val qw-mono', text: graph.inputs.length ? graph.inputs.map((id) => nameOf(id)).join(', ') : '—' })),
      h('span', { class: 'qw-fact-chip' }, h('span', { class: 'qw-fact-key', text: 'outputs' }), h('span', { class: 'qw-fact-val qw-mono', text: graph.outputs.length ? graph.outputs.map((id) => nameOf(id)).join(', ') : '—' })),
    );
    topoCard.append(ioEl);

    // -- Nodes table --------------------------------------------------------
    const nodeCard = h('section', { class: 'qw-card qw-graph-nodes-card', attrs: { 'aria-label': 'Graph nodes' } });
    const nodeSearch = h('input', {
      class: 'qw-input qw-input-sm',
      attrs: { type: 'search', placeholder: 'Filter nodes…', value: nodeQuery, 'aria-label': 'Filter nodes', spellcheck: 'false' },
    });
    nodeSearch.addEventListener('input', () => {
      nodeQuery = nodeSearch.value;
      renderNodeTable();
    });
    nodeCard.append(
      h('div', { class: 'qw-card-head' },
        h('div', { class: 'qw-card-headline' },
          h('h3', { class: 'qw-card-title', text: 'Nodes' }),
          h('span', { class: 'qw-node-count qw-muted' }),
        ),
        h('div', { class: 'qw-graph-node-tools' }, nodeSearch),
      ),
    );
    const nodeTableWrap = h('div', { class: 'qw-table-scroll qw-graph-table-wrap' });
    const nodeTable = h('table', { class: 'qw-data-table qw-graph-node-table' });
    nodeTableWrap.append(nodeTable);
    nodeCard.append(nodeTableWrap);

    const renderNodeTable = (): void => {
      const q = nodeQuery.trim().toLowerCase();
      const nodes = graph.nodes.filter((n) => {
        if (opFilter !== null && n.op !== opFilter) return false;
        if (!q) return true;
        return (
          n.name.toLowerCase().includes(q) ||
          n.op.toLowerCase().includes(q) ||
          String(n.id).includes(q) ||
          n.attrKeys.some((k) => k.toLowerCase().includes(q)) ||
          n.inputs.some((id) => nameOf(id).toLowerCase().includes(q)) ||
          n.outputs.some((id) => nameOf(id).toLowerCase().includes(q))
        );
      });
      const countEl = nodeCard.querySelector('.qw-node-count');
      if (countEl) countEl.textContent = `${nodes.length} / ${graph.nodes.length} shown`;
      if (nodes.length === 0) {
        nodeTable.innerHTML = '<tbody><tr><td class="qw-muted">No nodes match the current filter.</td></tr></tbody>';
        return;
      }
      const rows = nodes
        .map((n) => {
          const active = n.id === selectedNodeId;
          return `<tr class="qw-graph-node-row${active ? ' is-selected' : ''}" data-node-id="${n.id}" tabindex="0" aria-selected="${active ? 'true' : 'false'}">
            <td class="qw-mono">${n.id}</td>
            <td class="qw-mono qw-break">${escapeText(n.name)}</td>
            <td><span class="qw-op-badge">${escapeText(n.op)}</span></td>
            <td class="qw-mono qw-graph-refs">${n.inputs.length ? n.inputs.map((id) => `<span class="qw-ref-chip" title="${escapeAttr(nameOf(id))}">${escapeText(nameOf(id))}</span>`).join(' ') : '<span class="qw-muted">—</span>'}</td>
            <td class="qw-mono qw-graph-refs">${n.outputs.length ? n.outputs.map((id) => `<span class="qw-ref-chip" title="${escapeAttr(nameOf(id))}">${escapeText(nameOf(id))}</span>`).join(' ') : '<span class="qw-muted">—</span>'}</td>
            <td class="qw-mono">${n.attrKeys.length ? escapeText(n.attrKeys.join(', ')) : '<span class="qw-muted">—</span>'}</td>
          </tr>`;
        })
        .join('');
      nodeTable.innerHTML = `
        <thead><tr><th>ID</th><th>Name</th><th>Op</th><th>Inputs</th><th>Outputs</th><th>Attrs</th></tr></thead>
        <tbody>${rows}</tbody>`;
      nodeTable.querySelectorAll<HTMLTableRowElement>('.qw-graph-node-row').forEach((row) => {
        const raw = row.getAttribute('data-node-id');
        const id = raw === null ? null : Number(raw);
        if (id === null || Number.isNaN(id)) return;
        const toggle = (): void => {
          selectedNodeId = selectedNodeId === id ? null : id;
          render();
        };
        row.addEventListener('click', toggle);
        row.addEventListener('keydown', (ev) => {
          if (ev.target !== row) return;
          if (ev.key === 'Enter' || ev.key === ' ') {
            ev.preventDefault();
            toggle();
          }
        });
      });
    };
    renderNodeTable();

    // -- Edges table --------------------------------------------------------
    const edges = selectedNodeId === null ? graph.edges : graph.edges.filter((e) => e.from === selectedNodeId || e.to === selectedNodeId);
    const edgeCard = h('section', { class: 'qw-card qw-graph-edges-card', attrs: { 'aria-label': 'Graph edges' } });
    edgeCard.append(
      h('div', { class: 'qw-card-head' },
        h('div', { class: 'qw-card-headline' },
          h('h3', { class: 'qw-card-title', text: 'Edges' }),
          h('span', { class: 'qw-card-subtitle', text: selectedNodeId === null ? `${edges.length} total` : `${edges.length} touching ${nameOf(selectedNodeId)}` }),
        ),
        selectedNodeId !== null ? h('button', { class: 'qw-btn qw-btn-ghost qw-btn-xs', text: 'Show all', attrs: { type: 'button' }, on: { click: () => { selectedNodeId = null; render(); } } }) : null,
      ),
    );
    const edgeWrap = h('div', { class: 'qw-table-scroll qw-graph-table-wrap' });
    const edgeTable = h('table', { class: 'qw-data-table qw-graph-edge-table' });
    if (edges.length === 0) {
      edgeTable.innerHTML = '<tbody><tr><td class="qw-muted">No edges.</td></tr></tbody>';
    } else {
      edgeTable.innerHTML = `
        <thead><tr><th>From</th><th>To</th><th>Ports</th></tr></thead>
        <tbody>${edges
          .map(
            (e) => `<tr class="qw-graph-edge-row${selectedNodeId !== null ? ' is-highlighted' : ''}">
              <td><span class="qw-mono">${escapeText(nameOf(e.from))}</span><span class="qw-op-tag">${escapeText(opOf(e.from))}</span></td>
              <td><span class="qw-mono">${escapeText(nameOf(e.to))}</span><span class="qw-op-tag">${escapeText(opOf(e.to))}</span></td>
              <td class="qw-mono qw-muted">${e.fromPort} → ${e.toPort}</td>
            </tr>`,
          )
          .join('')}</tbody>`;
    }
    edgeWrap.append(edgeTable);
    edgeCard.append(edgeWrap);

    // -- Attributes viewer --------------------------------------------------
    const attrs = selectedNodeId === null ? graph.attrs : graph.attrs.filter((a) => a.node === selectedNodeId);
    const attrCard = h('section', { class: 'qw-card qw-graph-attrs-card', attrs: { 'aria-label': 'Graph attributes' } });
    attrCard.append(
      h('div', { class: 'qw-card-head' },
        h('div', { class: 'qw-card-headline' },
          h('h3', { class: 'qw-card-title', text: 'Attribute viewer' }),
          h('span', { class: 'qw-card-subtitle', text: selectedNodeId === null ? `${attrs.length} attributes` : `${attrs.length} on ${nameOf(selectedNodeId)}` }),
        ),
      ),
    );
    if (attrs.length === 0) {
      attrCard.append(h('div', { class: 'qw-empty qw-empty-sm', text: selectedNodeId === null ? 'No graph attributes.' : 'This node has no attributes.' }));
    } else {
      const list = h('div', { class: 'qw-attr-list' });
      for (const a of attrs) {
        const item = h('div', { class: 'qw-attr-item' },
          h('div', { class: 'qw-attr-head' },
            h('span', { class: 'qw-attr-key qw-mono', text: a.key }),
            h('span', { class: 'qw-kind-badge', text: a.dtype }),
            h('span', { class: 'qw-muted qw-mono', text: `node ${a.node} · ${a.nodeName}` }),
            h('span', { class: 'qw-muted qw-mono', text: `[${a.count}]` }),
          ),
          h('pre', { class: 'qw-attr-value qw-mono', text: a.valueText }),
        );
        list.append(item);
      }
      attrCard.append(list);
    }

    content.append(statGrid, warnEl, opCard, topoCard, nodeCard, h('div', { class: 'qw-graph-lower' }, edgeCard, attrCard));
  };

  return {
    element: root,
    setBank(info: QbinBankInfo | null): void {
      bank = info;
      selectedNodeId = null;
      opFilter = null;
      nodeQuery = '';
      render();
    },
    destroy(): void {
      root.remove();
    },
  };
}

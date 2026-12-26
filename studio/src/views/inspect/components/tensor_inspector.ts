/**
 * Tensor inspector: searchable list + descriptor metadata, stats, histogram,
 * dequantized value preview, and raw hex / float payload views.
 */

import { computeTensorStats, crcHex, sampleTensor, tensorMatches } from '../qbin_model';
import { QbinBankInfo, TensorInfo, TensorStats } from '../types';
import { fmtBytes, fmtInt, fmtNumber, h } from '../../train/util';

export interface TensorInspectorHandle {
  element: HTMLElement;
  setBank(info: QbinBankInfo | null): void;
  selectTensor(index: number | null): void;
  destroy(): void;
}

type ViewMode = 'samples' | 'hex' | 'floats';

const PREVIEW_ROWS = 32;

function escapeText(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}

function histogramSvg(stats: TensorStats): string {
  const bins = stats.histogram.bins;
  const width = 360;
  const height = 128;
  const padL = 8;
  const padR = 8;
  const padT = 10;
  const padB = 22;
  const plotW = width - padL - padR;
  const plotH = height - padT - padB;
  if (!bins.length || !stats.fromPayload || !Number.isFinite(stats.min)) {
    return `<div class="qw-empty qw-empty-sm">No histogram available for this payload.</div>`;
  }
  const maxBin = Math.max(1, ...bins);
  const gap = 1.5;
  const barW = Math.max(1, plotW / bins.length - gap);
  const bars: string[] = [];
  bins.forEach((count, i) => {
    const bh = count > 0 ? Math.max(1, (count / maxBin) * plotH) : 0;
    const x = padL + i * (plotW / bins.length) + gap / 2;
    const y = padT + plotH - bh;
    const edgeLo = stats.histogram.minEdge + ((stats.histogram.maxEdge - stats.histogram.minEdge) * i) / bins.length;
    const edgeHi = stats.histogram.minEdge + ((stats.histogram.maxEdge - stats.histogram.minEdge) * (i + 1)) / bins.length;
    bars.push(
      `<rect x="${x.toFixed(2)}" y="${y.toFixed(2)}" width="${barW.toFixed(2)}" height="${bh.toFixed(2)}" rx="1" fill="var(--qw-accent)" opacity="${count > 0 ? '0.85' : '0.25'}"><title>${fmtNumber(edgeLo, 4)} … ${fmtNumber(edgeHi, 4)}: ${fmtInt(count)}</title></rect>`,
    );
  });
  const midLabel = fmtNumber((stats.histogram.minEdge + stats.histogram.maxEdge) / 2, 4);
  const labelStyle = 'fill:var(--qw-text-muted);font-size:10px;font-family:var(--qw-font-mono,ui-monospace,monospace)';
  return `<svg class="qw-histogram" viewBox="0 0 ${width} ${height}" width="100%" height="${height}" role="img" aria-label="Value histogram with ${bins.length} bins, min ${fmtNumber(stats.min, 4)}, max ${fmtNumber(stats.max, 4)}">
    <line x1="${padL}" y1="${padT + plotH + 0.5}" x2="${width - padR}" y2="${padT + plotH + 0.5}" stroke="var(--qw-border)" stroke-width="1"/>
    ${bars.join('')}
    <text x="${padL}" y="${height - 6}" style="${labelStyle}">${escapeText(fmtNumber(stats.histogram.minEdge, 4))}</text>
    <text x="${width / 2}" y="${height - 6}" text-anchor="middle" style="${labelStyle}">${escapeText(midLabel)}</text>
    <text x="${width - padR}" y="${height - 6}" text-anchor="end" style="${labelStyle}">${escapeText(fmtNumber(stats.histogram.maxEdge, 4))}</text>
  </svg>`;
}

function hexDump(bytes: Uint8Array, start: number, length: number, maxBytes = 512): string {
  const end = Math.min(bytes.length, start + Math.min(length, maxBytes));
  const rows: string[] = [];
  for (let off = start; off < end; off += 16) {
    const rowEnd = Math.min(end, off + 16);
    const hexParts: string[] = [];
    let ascii = '';
    for (let i = 0; i < 16; i += 1) {
      const abs = off + i;
      if (abs < rowEnd) {
        const b = bytes[abs];
        hexParts.push(b.toString(16).padStart(2, '0'));
        ascii += b >= 32 && b < 127 ? (b === 60 || b === 62 || b === 38 ? '.' : String.fromCharCode(b)) : '.';
      } else {
        hexParts.push('  ');
      }
      if (i === 7) hexParts.push(' ');
    }
    rows.push(
      `<div class="qw-hex-row"><span class="qw-hex-off">${off.toString(16).padStart(8, '0')}</span><span class="qw-hex-bytes">${hexParts.join(' ').trimEnd()}</span><span class="qw-hex-ascii">${escapeText(ascii)}</span></div>`,
    );
  }
  if (length > maxBytes) {
    rows.push(`<div class="qw-hex-more">… showing first ${fmtInt(maxBytes)} of ${fmtInt(length)} bytes</div>`);
  }
  if (!rows.length) rows.push('<div class="qw-hex-more">No payload bytes.</div>');
  return rows.join('');
}

export function createTensorInspector(): TensorInspectorHandle {
  const root = h('div', { class: 'qw-tensor-inspector' });

  // -- Left list ------------------------------------------------------------
  const searchInput = h('input', {
    class: 'qw-input',
    attrs: { type: 'search', placeholder: 'Search tensors, dtype, shape…', 'aria-label': 'Search tensors', spellcheck: 'false' },
  });
  const dtypeSelect = h('select', { class: 'qw-select', attrs: { 'aria-label': 'Filter by dtype' } });
  const listCount = h('span', { class: 'qw-badge qw-badge-neutral', text: '0' });
  const listEl = h('div', { class: 'qw-tensor-list', attrs: { role: 'listbox', 'aria-label': 'Tensors' } });
  const listPane = h('aside', { class: 'qw-card qw-tensor-list-pane' },
    h('div', { class: 'qw-card-head' },
      h('div', { class: 'qw-card-headline' }, h('h3', { class: 'qw-card-title', text: 'Tensors' }), listCount),
    ),
    h('div', { class: 'qw-tensor-filters' }, searchInput, dtypeSelect),
    listEl,
  );

  // -- Right detail ---------------------------------------------------------
  const detailPane = h('section', { class: 'qw-card qw-tensor-detail', attrs: { 'aria-live': 'polite' } });
  const detailEmpty = h('div', { class: 'qw-empty' },
    h('p', { text: 'No tensor selected.' }),
    h('p', { class: 'qw-muted', text: 'Load a qbin with a TensorDirectory section, or pick a tensor from the list.' }),
  );
  detailPane.append(detailEmpty);

  root.append(listPane, detailPane);

  let bank: QbinBankInfo | null = null;
  let selectedIndex: number | null = null;
  let query = '';
  let dtypeFilter = 'all';
  let viewMode: ViewMode = 'samples';

  const filteredTensors = (): TensorInfo[] => {
    if (!bank) return [];
    return bank.tensors.filter((t) => (dtypeFilter === 'all' || t.dtype === dtypeFilter) && tensorMatches(t, query));
  };

  const renderList = (): void => {
    const tensors = filteredTensors();
    listCount.textContent = bank ? `${tensors.length} / ${bank.tensors.length}` : '0';
    listEl.replaceChildren();
    if (!bank || bank.tensors.length === 0) {
      listEl.append(h('div', { class: 'qw-empty qw-empty-sm', text: bank ? 'No tensors in this file.' : 'Load a qbin file to inspect tensors.' }));
      return;
    }
    if (tensors.length === 0) {
      listEl.append(h('div', { class: 'qw-empty qw-empty-sm', text: 'No tensors match the filter.' }));
      return;
    }
    for (const t of tensors) {
      const active = t.index === selectedIndex;
      const item = h('button', {
        class: `qw-tensor-item${active ? ' is-selected' : ''}${!t.boundsOk ? ' is-error' : ''}`,
        attrs: { type: 'button', role: 'option', 'aria-selected': active ? 'true' : 'false', 'data-index': t.index, title: `${t.name} · ${t.dtype} ${t.shape.join('×')}` },
      });
      item.innerHTML = `
        <span class="qw-tensor-item-top">
          <span class="qw-tensor-item-name">${escapeText(t.name)}</span>
          <span class="qw-dtype-badge is-${t.dtype}">${escapeText(t.dtype)}</span>
        </span>
        <span class="qw-tensor-item-meta">
          <span class="qw-mono">[${escapeText(t.shape.join(' × ') || 'scalar')}]</span>
          <span class="qw-mono qw-muted">${fmtBytes(t.dataSize)}</span>
        </span>`;
      item.addEventListener('click', () => selectTensor(t.index));
      listEl.append(item);
    }
  };

  const renderDetail = (): void => {
    if (!bank || selectedIndex === null) {
      detailPane.replaceChildren(detailEmpty);
      return;
    }
    const tensor = bank.tensors.find((t) => t.index === selectedIndex) ?? null;
    if (!tensor) {
      detailPane.replaceChildren(detailEmpty);
      return;
    }
    const stats = computeTensorStats(bank.bytes, tensor);
    const samples = sampleTensor(bank.bytes, tensor, PREVIEW_ROWS);
    const bytes = bank.bytes;

    const shapeStr = tensor.shape.length ? `[${tensor.shape.join(', ')}]` : 'scalar';
    const metaItems: Array<[string, string]> = [
      ['Name', tensor.name],
      ['Dtype', `${tensor.dtype} (code ${tensor.dtypeCode})`],
      ['Shape', `${shapeStr} · rank ${tensor.rank}`],
      ['Elements', fmtInt(tensor.elementCount)],
      ['Data offset', `0x${tensor.dataOffset.toString(16).padStart(8, '0')} · ${fmtInt(tensor.dataSize)} bytes`],
      ['Quantization', tensor.quantScheme],
      ['Scale', tensor.scaleOffset !== null ? `0x${tensor.scaleOffset.toString(16)} · ${fmtInt(tensor.scaleCount)} × f32` : 'none'],
      ['Zero point', tensor.zeroPointOffset !== null ? `0x${tensor.zeroPointOffset.toString(16)} · ${fmtInt(tensor.zeroPointCount)} values` : 'none'],
      ['Group size', tensor.groupSize > 0 ? fmtInt(tensor.groupSize) : '—'],
      ['Data CRC32C', tensor.storedDataCrc32c !== null && tensor.storedDataCrc32c !== 0 ? `${crcHex(tensor.storedDataCrc32c)} ${tensor.dataCrcOk === true ? '✓' : tensor.dataCrcOk === false ? '✗ mismatch' : '(not verified)'}` : '—'],
    ];

    const statCards: Array<[string, string, string?]> = [
      ['Count', fmtInt(stats.count)],
      ['Finite', fmtInt(stats.finiteCount)],
      ['Min', fmtNumber(stats.min, 5)],
      ['Max', fmtNumber(stats.max, 5)],
      ['Mean', fmtNumber(stats.mean, 5)],
      ['Std dev', fmtNumber(stats.stdDev, 5)],
      ['RMS', fmtNumber(stats.rms, 5)],
      ['Zeros', fmtInt(stats.zeros)],
      ['NaN', fmtInt(stats.nanCount), stats.nanCount > 0 ? 'is-bad' : ''],
      ['±Inf', fmtInt(stats.infCount), stats.infCount > 0 ? 'is-warn' : ''],
    ];

    const modeBtn = (mode: ViewMode, label: string): string =>
      `<button type="button" class="qw-seg-btn${viewMode === mode ? ' is-active' : ''}" data-mode="${mode}" aria-pressed="${viewMode === mode ? 'true' : 'false'}">${label}</button>`;

    let previewHtml = '';
    if (viewMode === 'samples') {
      const rows = samples
        .map(
          (s) =>
            `<tr><td class="qw-mono">${s.index}</td><td class="qw-mono">${fmtNumber(s.raw, tensor.dtype === 'f32' || tensor.dtype === 'f16' || tensor.dtype === 'bf16' ? 6 : 0)}</td><td class="qw-mono">${fmtNumber(s.dequantized, 6)}</td></tr>`,
        )
        .join('');
      previewHtml = `
        <div class="qw-table-scroll qw-tensor-sample-wrap">
          <table class="qw-data-table qw-tensor-sample-table">
            <thead><tr><th>Index</th><th>Raw (${escapeText(tensor.dtype)})</th><th>Dequantized / value</th></tr></thead>
            <tbody>${rows || '<tr><td colspan="3" class="qw-muted">No readable elements in payload bounds.</td></tr>'}</tbody>
          </table>
        </div>
        <p class="qw-muted qw-tensor-preview-note">Showing first ${samples.length} of ${fmtInt(tensor.elementCount)} elements${tensor.scaleCount > 0 ? ' — values dequantized using stored f32 scales' : ''}.</p>`;
    } else if (viewMode === 'hex') {
      previewHtml = `<div class="qw-tensor-hex qw-mono">${tensor.boundsOk ? hexDump(bytes, tensor.dataOffset, tensor.dataSize, 512) : '<div class="qw-empty qw-empty-sm">Payload is outside TensorData bounds.</div>'}</div>`;
    } else {
      const floatCount = Math.min(256, Math.floor(tensor.dataSize / 4));
      const view = new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength);
      const vals: string[] = [];
      if (tensor.boundsOk) {
        for (let i = 0; i < floatCount; i += 1) {
          const off = tensor.dataOffset + i * 4;
          if (off + 4 > bytes.length) break;
          const v = view.getFloat32(off, true);
          vals.push(
            `<div class="qw-float-cell${Number.isNaN(v) ? ' is-bad' : !Number.isFinite(v) ? ' is-warn' : ''}"><span class="qw-float-idx">${i}</span><span class="qw-float-val">${escapeText(Number.isFinite(v) ? Number(v.toPrecision(7)).toString() : String(v))}</span></div>`,
          );
        }
      }
      previewHtml = vals.length
        ? `<div class="qw-float-grid">${vals.join('')}</div><p class="qw-muted qw-tensor-preview-note">Raw little-endian f32 view of the first ${vals.length} words (interpretation is dtype-independent).</p>`
        : '<div class="qw-empty qw-empty-sm">Payload is outside TensorData bounds.</div>';
    }

    detailPane.innerHTML = `
      <div class="qw-tensor-detail-head">
        <div class="qw-tensor-title-row">
          <h3 class="qw-card-title qw-mono qw-break">${escapeText(tensor.name)}</h3>
          <span class="qw-dtype-badge is-${tensor.dtype}">${escapeText(tensor.dtype)}</span>
          <span class="qw-kind-badge">${escapeText(tensor.quantScheme)}</span>
          ${!tensor.boundsOk ? '<span class="qw-crc-badge is-mismatch">Payload out of bounds</span>' : ''}
        </div>
        <span class="qw-muted qw-mono">tensor #${tensor.index}</span>
      </div>

      <dl class="qw-meta-grid qw-tensor-meta">
        ${metaItems
          .map(([k, v]) => `<div class="qw-meta-item"><dt>${escapeText(k)}</dt><dd class="qw-mono qw-break">${escapeText(v)}</dd></div>`)
          .join('')}
      </dl>

      <div class="qw-tensor-section">
        <div class="qw-tensor-section-head">
          <h4 class="qw-subtitle">Value statistics</h4>
          <span class="qw-muted">${stats.fromPayload ? `computed from ${fmtInt(stats.count)} sampled element${stats.count === 1 ? '' : 's'}` : 'no payload stats'}</span>
        </div>
        <div class="qw-stat-grid">
          ${statCards
            .map(
              ([label, value, cls]) =>
                `<div class="qw-stat-card${cls ? ` ${cls}` : ''}"><span class="qw-stat-label">${escapeText(label)}</span><span class="qw-stat-value qw-mono">${escapeText(value)}</span></div>`,
            )
            .join('')}
        </div>
        <div class="qw-histogram-wrap">
          ${histogramSvg(stats)}
        </div>
      </div>

      <div class="qw-tensor-section">
        <div class="qw-tensor-section-head">
          <h4 class="qw-subtitle">Payload preview</h4>
          <div class="qw-segmented" role="group" aria-label="Payload preview mode">
            ${modeBtn('samples', 'Samples')}${modeBtn('hex', 'Raw hex')}${modeBtn('floats', 'f32 view')}
          </div>
        </div>
        ${previewHtml}
      </div>`;

    detailPane.querySelectorAll<HTMLButtonElement>('.qw-seg-btn').forEach((btn) => {
      btn.addEventListener('click', () => {
        const mode = btn.getAttribute('data-mode') as ViewMode | null;
        if (!mode) return;
        viewMode = mode;
        renderDetail();
      });
    });
  };

  const selectTensor = (index: number | null): void => {
    if (index !== null && bank && !bank.tensors.some((t) => t.index === index)) return;
    selectedIndex = index;
    viewMode = 'samples';
    renderList();
    renderDetail();
  };

  searchInput.addEventListener('input', () => {
    query = searchInput.value;
    renderList();
  });
  dtypeSelect.addEventListener('change', () => {
    dtypeFilter = dtypeSelect.value;
    renderList();
  });

  const populateDtypeOptions = (): void => {
    const current = dtypeFilter;
    const dtypes = bank ? [...new Set(bank.tensors.map((t) => t.dtype))] : [];
    dtypeSelect.replaceChildren();
    dtypeSelect.append(h('option', { text: 'All dtypes', attrs: { value: 'all' } }));
    for (const dt of dtypes) dtypeSelect.append(h('option', { text: dt, attrs: { value: dt } }));
    dtypeFilter = dtypes.includes(current) ? current : 'all';
    dtypeSelect.value = dtypeFilter;
  };

  const setBank = (info: QbinBankInfo | null): void => {
    bank = info;
    selectedIndex = null;
    viewMode = 'samples';
    query = '';
    searchInput.value = '';
    dtypeFilter = 'all';
    populateDtypeOptions();
    if (bank && bank.tensors.length) {
      selectedIndex = bank.tensors[0].index;
    }
    renderList();
    renderDetail();
  };

  return {
    element: root,
    setBank,
    selectTensor,
    destroy(): void {
      root.remove();
    },
  };
}

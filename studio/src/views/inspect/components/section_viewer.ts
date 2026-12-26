/**
 * Section directory viewer + virtualized hex preview with offset jump.
 *
 * The hex pane only renders the visible rows (plus overscan) inside a fixed
 * height scroll area, so even multi-megabyte sections stay responsive. The
 * preview window is capped at 1 MiB from the chosen base offset.
 */

import { crcHex } from '../qbin_model';
import { QbinBankInfo, QbinSectionInfo } from '../types';
import { fmtBytes, fmtInt, h } from '../../train/util';

export interface SectionViewerHandle {
  element: HTMLElement;
  setBank(info: QbinBankInfo | null): void;
  selectSection(id: number | null): void;
  destroy(): void;
}

const BYTES_PER_ROW = 16;
const ROW_HEIGHT = 22;
const MAX_PREVIEW_BYTES = 1024 * 1024;
const MAX_PREVIEW_ROWS = MAX_PREVIEW_BYTES / BYTES_PER_ROW;
const CRC_LABEL: Record<QbinSectionInfo['crcStatus'], string> = {
  ok: 'CRC OK',
  mismatch: 'CRC MISMATCH',
  deferred: 'CRC deferred',
  unchecked: 'CRC unchecked',
};

function hexByte(b: number): string {
  return b.toString(16).padStart(2, '0');
}

function parseOffsetInput(text: string): number | null {
  const t = text.trim().toLowerCase();
  if (!t) return null;
  let value: number;
  if (t.startsWith('0x')) value = parseInt(t.slice(2), 16);
  else if (/^[0-9a-f]+$/.test(t) && /[a-f]/.test(t)) value = parseInt(t, 16);
  else value = parseInt(t, 10);
  return Number.isFinite(value) && value >= 0 ? Math.floor(value) : null;
}

export function createSectionViewer(): SectionViewerHandle {
  const root = h('div', { class: 'qw-inspect-sections' });

  // -- Section table --------------------------------------------------------
  const tableBody = h('tbody');
  const table = h('table', { class: 'qw-data-table qw-section-table' },
    h('thead', {},
      h('tr', {},
        h('th', { text: 'ID' }),
        h('th', { text: 'Section' }),
        h('th', { text: 'Kind' }),
        h('th', { text: 'Offset' }),
        h('th', { text: 'Size' }),
        h('th', { text: 'Count' }),
        h('th', { text: 'Align' }),
        h('th', { text: 'CRC32C' }),
        h('th', { text: 'Status' }),
      ),
    ),
    tableBody,
  );
  const tableWrap = h('div', { class: 'qw-table-scroll qw-section-table-wrap' }, table);
  const emptyEl = h('div', { class: 'qw-empty qw-empty-sm' }, h('p', { text: 'No qbin loaded.' }));

  // -- Detail strip ---------------------------------------------------------
  const detailEl = h('div', { class: 'qw-section-detail', hidden: true });

  // -- Hex preview ----------------------------------------------------------
  const hexTitle = h('h3', { class: 'qw-card-title', text: 'Hex preview' });
  const hexRange = h('span', { class: 'qw-mono qw-muted', attrs: { 'data-role': 'range' } });
  const jumpInput = h('input', {
    class: 'qw-input qw-input-mono qw-hex-jump',
    attrs: { type: 'text', placeholder: '0x00000000', 'aria-label': 'Jump to file offset (hex or decimal)', spellcheck: 'false', autocomplete: 'off' },
  });
  const jumpBtn = h('button', { class: 'qw-btn qw-btn-secondary qw-btn-sm', text: 'Jump', attrs: { type: 'button' } });
  const sectionStartBtn = h('button', { class: 'qw-btn qw-btn-ghost qw-btn-sm', text: 'Section start', attrs: { type: 'button' } });
  const hexNote = h('div', { class: 'qw-hex-note' });

  const hexScroller = h('div', {
    class: 'qw-hex-scroll',
    attrs: { tabindex: '0', role: 'region', 'aria-label': 'Hex preview of section payload' },
  });
  const hexSpacer = h('div', { class: 'qw-hex-spacer' });
  const hexRows = h('div', { class: 'qw-hex-rows' });
  hexSpacer.append(hexRows);
  hexScroller.append(hexSpacer);

  const hexPane = h('section', { class: 'qw-card qw-hex-pane' },
    h('div', { class: 'qw-card-head qw-hex-head' },
      h('div', { class: 'qw-card-headline' }, hexTitle, hexRange),
      h('div', { class: 'qw-hex-tools' },
        h('label', { class: 'qw-inline-field' }, h('span', { text: 'Offset' }), jumpInput),
        jumpBtn,
        sectionStartBtn,
      ),
    ),
    hexNote,
    hexScroller,
  );

  root.append(tableWrap, emptyEl, detailEl, hexPane);

  let bank: QbinBankInfo | null = null;
  let selectedId: number | null = null;
  let previewBase = 0;
  let previewLength = 0;
  let virtualRows = 0;
  let lastRangeKey = '';

  const visibleRowCount = (): number => {
    const height = hexScroller.clientHeight || 396;
    return Math.ceil(height / ROW_HEIGHT) + 6;
  };

  const renderHexWindow = (): void => {
    if (!bank || previewLength <= 0) {
      hexRows.replaceChildren();
      hexNote.textContent = bank ? 'Select a section or jump to an offset to preview bytes.' : '';
      return;
    }
    const bytes = bank.bytes;
    const startRow = Math.max(0, Math.floor(hexScroller.scrollTop / ROW_HEIGHT) - 2);
    const endRow = Math.min(virtualRows, startRow + visibleRowCount());
    const fragments: string[] = [];
    for (let row = startRow; row < endRow; row += 1) {
      const rowOff = previewBase + row * BYTES_PER_ROW;
      const rowEnd = Math.min(previewBase + previewLength, rowOff + BYTES_PER_ROW);
      let hex = '';
      let ascii = '';
      for (let i = 0; i < BYTES_PER_ROW; i += 1) {
        const abs = rowOff + i;
        if (abs < rowEnd) {
          const b = bytes[abs];
          hex += hexByte(b) + (i === 7 ? '  ' : ' ');
          ascii += b >= 32 && b < 127 ? (b === 60 || b === 62 || b === 38 ? '.' : String.fromCharCode(b)) : '.';
        } else {
          hex += '   ' + (i === 7 ? '  ' : ' ');
          ascii += ' ';
        }
      }
      const offLabel = rowOff.toString(16).padStart(8, '0');
      fragments.push(
        `<div class="qw-hex-row" style="height:${ROW_HEIGHT}px"><span class="qw-hex-off">${offLabel}</span><span class="qw-hex-bytes">${hex.trimEnd()}</span><span class="qw-hex-ascii">${ascii.replace(/&/g, '&amp;').replace(/</g, '&lt;')}</span></div>`,
      );
    }
    // Top/bottom spacers implemented via padding on the rows container.
    hexRows.style.paddingTop = `${startRow * ROW_HEIGHT}px`;
    hexRows.style.paddingBottom = `${Math.max(0, virtualRows - endRow) * ROW_HEIGHT}px`;
    hexRows.innerHTML = fragments.join('');
  };

  const setPreviewRange = (base: number, requestedLength?: number): void => {
    if (!bank) return;
    const total = bank.bytes.length;
    const clampedBase = Math.max(0, Math.min(total, Math.floor(base)));
    const remaining = total - clampedBase;
    const len = Math.max(0, Math.min(remaining, requestedLength ?? remaining, MAX_PREVIEW_BYTES));
    previewBase = clampedBase;
    previewLength = len;
    virtualRows = Math.ceil(len / BYTES_PER_ROW);
    const wasClamped = (requestedLength ?? remaining) > MAX_PREVIEW_BYTES || remaining > MAX_PREVIEW_BYTES && requestedLength === undefined;
    hexRange.textContent = len > 0 ? `[0x${clampedBase.toString(16)} – 0x${(clampedBase + len).toString(16)}) · ${fmtInt(len)} bytes (${fmtBytes(len)})` : 'empty range';
    hexNote.textContent = len > 0
      ? wasClamped
        ? `Virtualized preview capped at ${fmtBytes(MAX_PREVIEW_BYTES)}. Jump to another offset to inspect further.`
        : 'Virtualized hex + ASCII preview. Scroll to page through rows.'
      : 'No bytes in this range.';
    hexSpacer.style.height = `${virtualRows * ROW_HEIGHT}px`;
    hexScroller.scrollTop = 0;
    lastRangeKey = `${clampedBase}:${len}`;
    renderHexWindow();
  };

  const renderDetail = (sec: QbinSectionInfo | null): void => {
    if (!sec || !bank) {
      detailEl.hidden = true;
      detailEl.replaceChildren();
      return;
    }
    detailEl.hidden = false;
    const flagBits: string[] = [];
    if (sec.required) flagBits.push('REQUIRED');
    if (sec.blob) flagBits.push('BLOB');
    if (sec.compressed) flagBits.push('COMPRESSED');
    if (!flagBits.length) flagBits.push('none');
    const computed =
      sec.crcStatus === 'deferred'
        ? 'deferred (payload exceeds eager limit)'
        : `${crcHex(sec.computedCrc32c)} / ${crcHex(sec.computedCrc32)}`;
    const items: Array<[string, string, boolean?]> = [
      ['Name', `${sec.name} (#${sec.id})`],
      ['Group', `${sec.kindLabel} · kind ${sec.kind}`],
      ['Payload', `${fmtInt(sec.size)} bytes · ${fmtInt(sec.count)} records`],
      ['Alignment', `${fmtInt(sec.alignment)} B ${sec.offsetAligned ? '✓ aligned' : '✗ misaligned'} · payload_version ${sec.payloadVersion}`],
      ['Flags', flagBits.join(' | ')],
      ['Stored CRC', `${crcHex(sec.crc32c)} / ${crcHex(sec.crc32)}`],
      ['Computed CRC', computed],
      ['Bounds', sec.boundsOk ? 'inside section area' : 'OUT OF BOUNDS'],
    ];
    const errorHtml = sec.errors.length
      ? `<ul class="qw-error-list">${sec.errors.map((e) => `<li>${escapeText(e)}</li>`).join('')}</ul>`
      : '';
    detailEl.innerHTML = `
      <div class="qw-section-detail-head">
        <h3 class="qw-card-title">${escapeText(sec.name)}</h3>
        <span class="qw-crc-badge is-${sec.crcStatus}">${CRC_LABEL[sec.crcStatus]}</span>
        <code class="qw-mono qw-muted">${escapeText(sec.description)}</code>
      </div>
      <dl class="qw-meta-grid">
        ${items
          .map(([k, v, mono]) => `<div class="qw-meta-item"><dt>${escapeText(k)}</dt><dd class="${mono ? 'qw-mono' : ''}">${escapeHtmlText(v)}</dd></div>`)
          .join('')}
      </dl>
      ${errorHtml}`;
  };

  const selectSection = (id: number | null): void => {
    selectedId = id;
    if (!bank) return;
    for (const row of tableBody.querySelectorAll<HTMLTableRowElement>('tr[data-section-id]')) {
      const active = row.getAttribute('data-section-id') === String(id);
      row.classList.toggle('is-selected', active);
      row.setAttribute('aria-selected', active ? 'true' : 'false');
    }
    const sec = id === null ? null : bank.sections.find((s) => s.id === id) ?? null;
    renderDetail(sec);
    if (sec && sec.boundsOk) {
      jumpInput.value = `0x${sec.offset.toString(16).padStart(8, '0')}`;
      setPreviewRange(sec.offset, sec.size);
    }
  };

  const renderTable = (): void => {
    tableBody.replaceChildren();
    if (!bank || bank.sections.length === 0) {
      tableWrap.hidden = true;
      emptyEl.hidden = false;
      emptyEl.querySelector('p')!.textContent = bank ? 'No sections in this file.' : 'No qbin loaded.';
      return;
    }
    emptyEl.hidden = true;
    tableWrap.hidden = false;
    const sorted = bank.sections.slice().sort((a, b) => a.offset - b.offset);
    for (const sec of sorted) {
      const row = h('tr', {
        class: `qw-section-row${sec.id === selectedId ? ' is-selected' : ''}${sec.errors.length ? ' is-error' : ''}`,
        attrs: { 'data-section-id': sec.id, tabindex: '0', 'aria-selected': sec.id === selectedId ? 'true' : 'false' },
      });
      row.innerHTML = `
        <td class="qw-mono">${sec.id}</td>
        <td><span class="qw-section-name">${escapeText(sec.name)}</span><span class="qw-section-desc">${escapeText(sec.description)}</span></td>
        <td><span class="qw-kind-badge">${escapeText(sec.kindLabel)}</span></td>
        <td class="qw-mono">0x${sec.offset.toString(16).padStart(8, '0')}</td>
        <td class="qw-mono">${fmtBytes(sec.size)}</td>
        <td class="qw-mono">${fmtInt(sec.count)}</td>
        <td class="qw-mono">${fmtInt(sec.alignment)}</td>
        <td class="qw-mono qw-crc-cell">${crcHex(sec.crc32c)}</td>
        <td><span class="qw-crc-badge is-${sec.crcStatus}">${CRC_LABEL[sec.crcStatus]}</span></td>`;
      row.addEventListener('click', () => selectSection(sec.id));
      row.addEventListener('keydown', (ev) => {
        if (ev.key === 'Enter' || ev.key === ' ') {
          ev.preventDefault();
          selectSection(sec.id);
        }
      });
      tableBody.append(row);
    }
  };

  // Hex scrolling + jump events.
  let scrollRaf = 0;
  hexScroller.addEventListener('scroll', () => {
    if (scrollRaf) return;
    const raf = typeof requestAnimationFrame !== 'undefined' ? requestAnimationFrame : (cb: FrameRequestCallback) => setTimeout(() => cb(Date.now()), 16) as unknown as number;
    scrollRaf = raf(() => {
      scrollRaf = 0;
      renderHexWindow();
    }) as unknown as number;
  });

  const doJump = (): void => {
    if (!bank) return;
    const parsed = parseOffsetInput(jumpInput.value);
    if (parsed === null) {
      hexNote.textContent = 'Invalid offset. Enter hex (0x…) or decimal.';
      return;
    }
    // Deselect section if the jump leaves its range so title/range stay coherent.
    const sec = selectedId === null ? null : bank.sections.find((s) => s.id === selectedId) ?? null;
    let length: number | undefined;
    if (sec && parsed >= sec.offset && parsed < sec.offset + sec.size) {
      length = sec.offset + sec.size - parsed;
    } else {
      selectedId = null;
      for (const row of tableBody.querySelectorAll<HTMLTableRowElement>('tr[data-section-id]')) {
        row.classList.remove('is-selected');
        row.setAttribute('aria-selected', 'false');
      }
      renderDetail(null);
    }
    setPreviewRange(parsed, length);
    hexTitle.textContent = sec ? `Hex preview — ${sec.name}` : 'Hex preview';
  };
  jumpBtn.addEventListener('click', doJump);
  jumpInput.addEventListener('keydown', (ev) => {
    if (ev.key === 'Enter') {
      ev.preventDefault();
      doJump();
    }
  });
  sectionStartBtn.addEventListener('click', () => {
    if (!bank) return;
    const sec = selectedId === null ? null : bank.sections.find((s) => s.id === selectedId) ?? null;
    if (sec) setPreviewRange(sec.offset, sec.size);
    else setPreviewRange(0);
  });

  // Re-render visible rows when the scroll viewport changes size.
  let ro: ResizeObserver | null = null;
  if (typeof ResizeObserver !== 'undefined') {
    ro = new ResizeObserver(() => {
      if (bank && previewLength > 0) renderHexWindow();
    });
    ro.observe(hexScroller);
  }

  const setBank = (info: QbinBankInfo | null): void => {
    bank = info;
    selectedId = null;
    previewBase = 0;
    previewLength = 0;
    virtualRows = 0;
    lastRangeKey = '';
    hexRows.replaceChildren();
    hexScroller.scrollTop = 0;
    hexTitle.textContent = 'Hex preview';
    hexRange.textContent = '';
    hexNote.textContent = '';
    jumpInput.value = '';
    hexSpacer.style.height = '0px';
    renderDetail(null);
    renderTable();
    if (bank) {
      const first = bank.sections.find((s) => s.boundsOk && s.size > 0) ?? bank.sections[0];
      if (first) selectSection(first.id);
    }
  };

  return {
    element: root,
    setBank,
    selectSection(id: number | null): void {
      if (!bank) return;
      if (id === null) {
        selectSection(null);
        setPreviewRange(0);
        hexTitle.textContent = 'Hex preview';
        return;
      }
      selectSection(id);
    },
    destroy(): void {
      ro?.disconnect();
      root.remove();
    },
  };
}

function escapeText(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}
function escapeHtmlText(text: string): string {
  return escapeText(text);
}

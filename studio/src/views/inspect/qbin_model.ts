/**
 * Pure TypeScript qbin v2 binary inspector (zero dependencies).
 *
 * Parses the normative header/directory/footer/CRC layout from
 * `docs/spec/qbin-v2.md` and defensively decodes the higher-level payload
 * sections used by the inspector:
 *
 *   - Meta (1): MetaRec[32] = {keyOff, keyLen, valOff, valLen, valueType, ...}
 *     with UTF-8 key/value bytes relative to the section payload.
 *   - Strings (2): header {count, entryOff, dataOff, dataSize} + entries
 *     {off, len, hash32, flags} where off is relative to the data region.
 *   - TensorDirectory (32): 64-byte header {count, descOff, descSize, ...} +
 *     TensorDesc[128]: nameRef/nameLen, dtype, rank, shape[8], dataOff,
 *     dataSize, scaleOff, scaleCount, zeroPointOff/Count, groupSize,
 *     quantScheme, dataCrc32c.
 *   - TensorData (33): packed payloads addressed relative to the section.
 *   - GraphMeta (48, 32 B), GraphNodes (49), GraphEdges (50 = 16 B),
 *     GraphAttrs (51 = 24 B), GraphAttrData (52).
 *
 * Where a writer uses a slightly different table header, the parser tries a
 * conservative fallback (fixed header 64 + derived record stride) and records
 * a warning instead of failing the whole file. All offsets go through explicit
 * bounds checks; malformed input produces structured errors, never throws.
 */

import {
  dtypeBytes,
  dtypeName,
  EMPTY_GRAPH,
  GraphAttrInfo,
  GraphEdgeInfo,
  GraphInspectInfo,
  GraphNodeInfo,
  HistogramData,
  QbinBankInfo,
  QbinDtype,
  QbinFooterInfo,
  QbinHeaderInfo,
  QbinMetaEntry,
  QbinSectionInfo,
  SECTION_KIND_LABELS,
  sectionIdInfo,
  StringPoolEntryInfo,
  TensorInfo,
  TensorSample,
  TensorStats,
} from './types';

// ---------------------------------------------------------------------------
// CRC implementations (table-driven, reflected)
// ---------------------------------------------------------------------------

function makeCrcTable(poly: number): Uint32Array {
  const table = new Uint32Array(256);
  for (let i = 0; i < 256; i += 1) {
    let c = i;
    for (let k = 0; k < 8; k += 1) {
      c = (c & 1) !== 0 ? (c >>> 1) ^ poly : c >>> 1;
    }
    table[i] = c >>> 0;
  }
  return table;
}

const CRC32C_TABLE = makeCrcTable(0x82f63b78);
const CRC32_TABLE = makeCrcTable(0xedb88320);

function crcWithTable(table: Uint32Array, bytes: Uint8Array, start = 0, end = bytes.length): number {
  let crc = 0xffffffff;
  const from = Math.max(0, Math.min(bytes.length, start));
  const to = Math.max(from, Math.min(bytes.length, end));
  for (let i = from; i < to; i += 1) {
    crc = (crc >>> 8) ^ table[(crc ^ bytes[i]) & 0xff];
  }
  return (crc ^ 0xffffffff) >>> 0;
}

/** CRC32C (Castagnoli, reflected 0x82F63B78). CRC32C("123456789") = 0xE3069283. */
export function crc32c(bytes: Uint8Array, start = 0, end = bytes.length): number {
  return crcWithTable(CRC32C_TABLE, bytes, start, end);
}

/** CRC32 (IEEE 802.3, reflected 0xEDB88320). CRC32("123456789") = 0xCBF43926. */
export function crc32(bytes: Uint8Array, start = 0, end = bytes.length): number {
  return crcWithTable(CRC32_TABLE, bytes, start, end);
}

export function crcHex(value: number | null | undefined): string {
  if (value === null || value === undefined) return '—';
  return `0x${(value >>> 0).toString(16).padStart(8, '0')}`;
}

// ---------------------------------------------------------------------------
// Bounds-checked DataView helpers
// ---------------------------------------------------------------------------

interface Ctx {
  bytes: Uint8Array;
  view: DataView;
  errors: string[];
  warnings: string[];
}

function inBounds(ctx: Ctx, off: number, len: number): boolean {
  return Number.isSafeInteger(off) && Number.isSafeInteger(len) && off >= 0 && len >= 0 && off + len <= ctx.bytes.length;
}

function u8At(ctx: Ctx, off: number): number {
  if (!inBounds(ctx, off, 1)) return 0;
  return ctx.view.getUint8(off);
}

function u16At(ctx: Ctx, off: number): number {
  if (!inBounds(ctx, off, 2)) return 0;
  return ctx.view.getUint16(off, true);
}

function u32At(ctx: Ctx, off: number): number {
  if (!inBounds(ctx, off, 4)) return 0;
  return ctx.view.getUint32(off, true);
}

function i32At(ctx: Ctx, off: number): number {
  if (!inBounds(ctx, off, 4)) return 0;
  return ctx.view.getInt32(off, true);
}

function f32At(ctx: Ctx, off: number): number {
  if (!inBounds(ctx, off, 4)) return NaN;
  return ctx.view.getFloat32(off, true);
}

/** Read unsigned 64-bit little-endian as a JS number; returns -1 on overflow. */
function u64At(ctx: Ctx, off: number): number {
  if (!inBounds(ctx, off, 8)) return 0;
  const lo = ctx.view.getUint32(off, true);
  const hi = ctx.view.getUint32(off + 4, true);
  if (hi > 0x1fffff) return -1;
  return hi * 0x100000000 + lo;
}

function ascii(bytes: Uint8Array, start: number, len: number): string {
  let out = '';
  for (let i = 0; i < len; i += 1) {
    const b = bytes[start + i];
    out += b >= 32 && b < 127 ? String.fromCharCode(b) : '.';
  }
  return out;
}

function decodeUtf8(bytes: Uint8Array, start: number, len: number, maxLen = 4096): string {
  if (!Number.isFinite(start) || !Number.isFinite(len) || start < 0 || len < 0 || start >= bytes.length) return '';
  const end = Math.min(bytes.length, start + Math.min(len, maxLen));
  const slice = bytes.subarray(start, end);
  try {
    if (typeof TextDecoder !== 'undefined') {
      return new TextDecoder('utf-8', { fatal: false }).decode(slice);
    }
  } catch {
    // fall through to manual decoder
  }
  let out = '';
  for (let i = 0; i < slice.length; i += 1) out += String.fromCharCode(slice[i]);
  return out;
}

function isPrintable(text: string): boolean {
  if (!text) return false;
  let bad = 0;
  for (let i = 0; i < text.length; i += 1) {
    const c = text.charCodeAt(i);
    if (c < 32 && c !== 9 && c !== 10 && c !== 13) bad += 1;
  }
  return bad / text.length < 0.1;
}

function align64(n: number): number {
  return Math.ceil(n / 64) * 64;
}

function isPowerOfTwo(n: number): boolean {
  return n > 0 && (n & (n - 1)) === 0;
}

function product(values: number[], max = Number.MAX_SAFE_INTEGER): number {
  let out = 1;
  for (const v of values) {
    if (!Number.isFinite(v) || v < 0) return 0;
    out *= v;
    if (out > max) return max;
  }
  return out;
}

// ---------------------------------------------------------------------------
// Main parser
// ---------------------------------------------------------------------------

const MAX_EAGER_CRC_BYTES = 48 * 1024 * 1024;
const MAX_SECTION_CRC_BYTES = 32 * 1024 * 1024;
const MAX_STAT_ELEMENTS = 262144;

interface RawSection {
  info: QbinSectionInfo;
  payloadStart: number;
  payloadSize: number;
}

interface ParseState {
  ctx: Ctx;
  header: QbinHeaderInfo | null;
  footer: QbinFooterInfo | null;
  sections: RawSection[];
  sectionById: Map<number, RawSection>;
  strings: StringPoolEntryInfo[];
  stringDataStart: number;
  stringDataEnd: number;
  stringDataSize: number;
  metadata: QbinMetaEntry[];
  tensors: TensorInfo[];
  tensorDataRange: { offset: number; size: number } | null;
  graph: GraphInspectInfo;
}

function emptyStats(): TensorStats {
  return {
    count: 0,
    finiteCount: 0,
    min: NaN,
    max: NaN,
    mean: NaN,
    stdDev: NaN,
    rms: NaN,
    sumSquares: 0,
    sum: 0,
    zeros: 0,
    nanCount: 0,
    infCount: 0,
    histogram: { bins: [], minEdge: 0, maxEdge: 0, overflows: 0 },
    samples: [],
    fromPayload: false,
  };
}

function newState(bytes: Uint8Array): ParseState {
  const ctx: Ctx = { bytes, view: new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength), errors: [], warnings: [] };
  return {
    ctx,
    header: null,
    footer: null,
    sections: [],
    sectionById: new Map(),
    strings: [],
    stringDataStart: 0,
    stringDataEnd: 0,
    stringDataSize: 0,
    metadata: [],
    tensors: [],
    tensorDataRange: null,
    graph: { ...EMPTY_GRAPH, nodes: [], edges: [], attrs: [], opCounts: [], topoOrder: [], cycleNodes: [], inputs: [], outputs: [], warnings: [], meta: { ...EMPTY_GRAPH.meta } },
  };
}

function parseHeader(st: ParseState): void {
  const { ctx, bytes } = st;
  if (bytes.length < 128) {
    ctx.errors.push(`File too small for qbin v2 header: ${bytes.length} bytes (need at least 128).`);
    return;
  }
  const magic = ascii(bytes, 0, 8);
  const magicBytesOk =
    bytes[0] === 0x51 && bytes[1] === 0x57 && bytes[2] === 0x42 && bytes[3] === 0x49 && bytes[4] === 0x4e && bytes[5] === 0x32 && bytes[6] === 0 && bytes[7] === 0;
  const versionMajor = u16At(ctx, 8);
  const versionMinor = u16At(ctx, 10);
  const headerSize = u32At(ctx, 12);
  const sectionCount = u32At(ctx, 16);
  const flags = u32At(ctx, 20);
  const checksumAlg = u32At(ctx, 24);
  const headerCrc32c = u32At(ctx, 28);
  const directoryOffset = u64At(ctx, 32);
  const directorySize = u64At(ctx, 40);
  const directoryCrc32c = u32At(ctx, 48);
  const fileSize = u64At(ctx, 56);
  const footerOffset = u64At(ctx, 64);
  const createdUnix = u64At(ctx, 72);
  const featureBits = u64At(ctx, 80);
  const firstSectionOffset = u64At(ctx, 88);

  if (!magicBytesOk) {
    ctx.errors.push(`Invalid magic "${magic}" — expected "QWBIN2\\0\\0". Not a qbin v2 file.`);
  }
  if (versionMajor !== 2) ctx.errors.push(`Unsupported major version ${versionMajor} (expected 2).`);
  if (versionMinor !== 0) ctx.warnings.push(`Minor version ${versionMinor} is newer than 2.0; unknown fields are ignored.`);
  if (headerSize !== 128) ctx.errors.push(`header_size=${headerSize} (expected 128).`);
  if (sectionCount > 4096) ctx.errors.push(`section_count=${sectionCount} exceeds limit 4096.`);
  if ((flags & 1) === 0) ctx.errors.push('Header flag LE (bit 0) is not set.');
  if ((flags & 2) === 0) ctx.warnings.push('Header flag ZERO_COPY_CLEAN (bit 1) is not set.');
  if ((flags & ~0x0f) !== 0) ctx.errors.push(`Unknown header flag bits set: 0x${(flags & ~0x0f).toString(16)}.`);
  if (checksumAlg !== 1) ctx.errors.push(`checksum_alg=${checksumAlg} (expected 1 = CRC32C).`);
  if (directoryOffset !== 128) ctx.errors.push(`directory_offset=${directoryOffset} (expected 128).`);
  if (directorySize !== sectionCount * 64) ctx.errors.push(`directory_size=${directorySize} (expected ${sectionCount * 64}).`);
  if (fileSize !== bytes.length) {
    ctx.errors.push(`Header file_size=${fileSize} does not match actual byte length ${bytes.length}.`);
  }
  if (footerOffset !== fileSize - 64 && fileSize >= 64) {
    ctx.errors.push(`footer_offset=${footerOffset} (expected file_size - 64 = ${fileSize - 64}).`);
  }
  if (firstSectionOffset !== align64(128 + directorySize)) {
    ctx.errors.push(`first_section_offset=${firstSectionOffset} (expected ${align64(128 + directorySize)}).`);
  }
  if ((featureBits >>> 8) !== 0 && featureBits >= 0) {
    // feature_bits is 64-bit; only check when representable.
    if ((featureBits & ~0xff) !== 0) ctx.warnings.push(`Reserved feature_bits set: 0x${featureBits.toString(16)}.`);
  }

  // Verify header CRC with bytes 28..31 zeroed.
  let computedHeader: number | null = null;
  let headerCrcOk: boolean | null = null;
  if (inBounds(ctx, 0, 128)) {
    const copy = bytes.slice(0, 128);
    copy[28] = 0;
    copy[29] = 0;
    copy[30] = 0;
    copy[31] = 0;
    computedHeader = crc32c(copy);
    headerCrcOk = computedHeader === headerCrc32c;
    if (!headerCrcOk) ctx.errors.push(`Header CRC32C mismatch: stored ${crcHex(headerCrc32c)}, computed ${crcHex(computedHeader)}.`);
  }

  // Directory CRC.
  let computedDir: number | null = null;
  let dirCrcOk: boolean | null = null;
  if (directoryOffset >= 0 && directorySize >= 0 && directoryOffset + directorySize <= bytes.length) {
    computedDir = crc32c(bytes, directoryOffset, directoryOffset + directorySize);
    dirCrcOk = computedDir === directoryCrc32c;
    if (!dirCrcOk) ctx.errors.push(`Directory CRC32C mismatch: stored ${crcHex(directoryCrc32c)}, computed ${crcHex(computedDir)}.`);
  } else {
    ctx.errors.push('Directory lies outside the file bounds.');
  }

  st.header = {
    magic,
    magicOk: magicBytesOk,
    versionMajor,
    versionMinor,
    headerSize,
    sectionCount,
    flags,
    checksumAlg,
    headerCrc32c,
    computedHeaderCrc32c: computedHeader,
    headerCrcOk,
    directoryOffset,
    directorySize,
    directoryCrc32c,
    computedDirectoryCrc32c: computedDir,
    directoryCrcOk,
    fileSize,
    footerOffset,
    createdUnix,
    featureBits,
    firstSectionOffset,
  };
}

function parseDirectory(st: ParseState): void {
  const { ctx } = st;
  const header = st.header;
  if (!header) return;
  if (header.directoryOffset < 0 || header.directoryOffset + header.directorySize > ctx.bytes.length) {
    ctx.errors.push('Section directory is out of bounds; cannot enumerate sections.');
    return;
  }
  const count = Math.min(header.sectionCount, Math.floor(header.directorySize / 64), 4096);
  const seenIds = new Set<number>();
  const knownKinds = new Set([1, 2, 3, 4, 5, 6, 7, 8]);
  for (let i = 0; i < count; i += 1) {
    const base = header.directoryOffset + i * 64;
    const id = u32At(ctx, base);
    const kind = u16At(ctx, base + 4);
    const flags = u16At(ctx, base + 6);
    const offset = u64At(ctx, base + 8);
    const size = u64At(ctx, base + 16);
    const countField = u64At(ctx, base + 24);
    const crc32cField = u32At(ctx, base + 32);
    const crc32Field = u32At(ctx, base + 36);
    const alignment = u32At(ctx, base + 40);
    const payloadVersion = u32At(ctx, base + 44);
    const reserved0 = u64At(ctx, base + 48);
    const reserved1 = u64At(ctx, base + 56);

    const idInfo = sectionIdInfo(id);
    const kindLabel = SECTION_KIND_LABELS[kind] ?? 'Unknown';
    const errors: string[] = [];
    if (seenIds.has(id)) errors.push(`Duplicate section id ${id}.`);
    seenIds.add(id);
    if (!knownKinds.has(kind)) errors.push(`Unknown section kind ${kind}.`);
    if ((flags & ~0x03) !== 0) errors.push(`Reserved section flag bits set: 0x${(flags & ~0x03).toString(16)}.`);
    if ((flags & 0x04) !== 0) errors.push('COMPRESSED flag is reserved and must be 0 in v2.0.');
    if (!isPowerOfTwo(alignment) || alignment < 64) errors.push(`Invalid alignment ${alignment} (must be power of two >= 64).`);
    const required = (flags & 1) !== 0;
    if (required && idInfo.kind === 0 && kindLabel === 'Unknown') {
      errors.push(`Unknown section id ${id} is marked REQUIRED.`);
    }
    if (idInfo.kind !== 0 && kindLabel !== 'Unknown' && kindLabel !== idInfo.group) {
      errors.push(`Section ${id} (${idInfo.name}) has kind ${kind} (${kindLabel}); expected kind group ${idInfo.group}.`);
    }
    if (offset < 0 || size < 0) {
      errors.push('Section offset/size overflow 64-bit bounds.');
    }
    const footerLimit = st.header && st.header.footerOffset >= 0 ? st.header.footerOffset : ctx.bytes.length;
    const boundsOk = offset >= 0 && size >= 0 && offset + size <= footerLimit && offset + size <= ctx.bytes.length;
    if (!boundsOk) errors.push(`Payload [${offset}, ${offset + size}) lies outside section area (limit ${footerLimit}).`);
    const alignReq = isPowerOfTwo(alignment) && alignment >= 64 ? Math.max(64, alignment) : 64;
    const offsetAligned = offset >= 0 && offset % alignReq === 0;
    if (!offsetAligned) errors.push(`Payload offset ${offset} is not aligned to ${alignReq}.`);
    if (reserved0 !== 0 || reserved1 !== 0) ctx.warnings.push(`Section ${id} has nonzero reserved fields.`);
    if (payloadVersion > 1 && idInfo.kind !== 0) errors.push(`Section ${id} payload_version=${payloadVersion} exceeds supported version 1.`);

    // Checksums (deferred for very large payloads to keep file opening snappy).
    let computedCrc32c: number | null = null;
    let computedCrc32: number | null = null;
    let crcStatus: QbinSectionInfo['crcStatus'] = 'unchecked';
    if (boundsOk && size > 0) {
      if (size > MAX_SECTION_CRC_BYTES) {
        crcStatus = 'deferred';
      } else {
        computedCrc32c = crc32c(ctx.bytes, offset, offset + size);
        computedCrc32 = crc32(ctx.bytes, offset, offset + size);
        crcStatus = computedCrc32c === crc32cField && computedCrc32 === crc32Field ? 'ok' : 'mismatch';
        if (crcStatus === 'mismatch') {
          if (computedCrc32c !== crc32cField) errors.push(`CRC32C mismatch: stored ${crcHex(crc32cField)}, computed ${crcHex(computedCrc32c)}.`);
          if (computedCrc32 !== crc32Field) errors.push(`CRC32 mismatch: stored ${crcHex(crc32Field)}, computed ${crcHex(computedCrc32)}.`);
        }
      }
    } else if (boundsOk) {
      // Empty payload: CRC32C/CRC32 of empty input is 0.
      computedCrc32c = 0;
      computedCrc32 = 0;
      crcStatus = crc32cField === 0 && crc32Field === 0 ? 'ok' : 'mismatch';
      if (crcStatus === 'mismatch') errors.push('Empty section has nonzero checksum.');
    }

    const info: QbinSectionInfo = {
      id,
      kind,
      kindLabel,
      kindName: idInfo.name,
      name: idInfo.name,
      description: idInfo.description,
      offset,
      size,
      count: countField < 0 ? 0 : countField,
      crc32c: crc32cField,
      crc32: crc32Field,
      computedCrc32c,
      computedCrc32: computedCrc32,
      crcStatus,
      payloadVersion,
      alignment,
      flags,
      required,
      blob: (flags & 2) !== 0,
      compressed: (flags & 4) !== 0,
      offsetAligned,
      boundsOk,
      errors,
    };
    st.sections.push({ info, payloadStart: offset >= 0 && boundsOk ? offset : 0, payloadSize: boundsOk ? size : 0 });
    if (!st.sectionById.has(id)) st.sectionById.set(id, { info, payloadStart: info.payloadStart, payloadSize: info.payloadSize });
  }

  // Overlap + ordering checks.
  const sorted = st.sections.slice().sort((a, b) => a.info.offset - b.info.offset);
  for (let i = 1; i < sorted.length; i += 1) {
    const prev = sorted[i - 1].info;
    const cur = sorted[i].info;
    if (prev.boundsOk && cur.boundsOk && cur.offset < prev.offset + prev.size) {
      const msg = `Sections ${prev.id} and ${cur.id} overlap.`;
      ctx.errors.push(msg);
      cur.errors.push(msg);
    }
  }
  for (const s of st.sections) {
    if (s.info.offset < (st.header?.firstSectionOffset ?? 0) && s.info.boundsOk && s.info.size > 0) {
      const msg = `Section ${s.info.id} starts at ${s.info.offset}, below first_section_offset ${st.header?.firstSectionOffset}.`;
      ctx.warnings.push(msg);
    }
  }
}

function parseFooter(st: ParseState): void {
  const { ctx, bytes } = st;
  const header = st.header;
  const footerOffset = header ? header.footerOffset : bytes.length - 64;
  if (footerOffset < 0 || footerOffset + 64 > bytes.length) {
    ctx.errors.push('Footer lies outside file bounds.');
    return;
  }
  const magic = ascii(bytes, footerOffset, 8);
  const magicOk = bytes[footerOffset] === 0x51 && bytes[footerOffset + 1] === 0x57 && bytes[footerOffset + 2] === 0x46 && bytes[footerOffset + 3] === 0x54 && bytes[footerOffset + 4] === 0x52 && bytes[footerOffset + 5] === 0x32 && bytes[footerOffset + 6] === 0 && bytes[footerOffset + 7] === 0;
  const footerSize = u32At(ctx, footerOffset + 8);
  const checksumAlg = u32At(ctx, footerOffset + 12);
  const directoryOffset = u64At(ctx, footerOffset + 16);
  const directorySize = u64At(ctx, footerOffset + 24);
  const directoryCrc32c = u32At(ctx, footerOffset + 32);
  const footerCrc32c = u32At(ctx, footerOffset + 36);
  const fileSize = u64At(ctx, footerOffset + 40);
  const fileCrc32c = u32At(ctx, footerOffset + 48);
  const endMagicBytes = bytes.subarray(footerOffset + 56, footerOffset + 64);
  const endMagic = ascii(bytes, footerOffset + 56, 8);
  const endMagicOk =
    endMagicBytes.length === 8 &&
    endMagicBytes[0] === 0x51 &&
    endMagicBytes[1] === 0x45 &&
    endMagicBytes[2] === 0x4e &&
    endMagicBytes[3] === 0x44 &&
    endMagicBytes[4] === 0x32 &&
    endMagicBytes[5] === 0 &&
    endMagicBytes[6] === 0 &&
    endMagicBytes[7] === 0;

  const errors: string[] = [];
  if (!magicOk) errors.push(`Invalid footer magic "${magic}" — expected "QWFTR2\\0\\0".`);
  if (footerSize !== 64) errors.push(`footer_size=${footerSize} (expected 64).`);
  if (checksumAlg !== 1) errors.push(`Footer checksum_alg=${checksumAlg} (expected 1).`);
  if (!endMagicOk) errors.push(`Invalid end magic "${endMagic}" — expected "QEND2\\0\\0\\0".`);
  if (fileSize !== bytes.length) errors.push(`Footer file_size=${fileSize} does not match actual ${bytes.length}.`);
  if (header) {
    if (directoryOffset !== header.directoryOffset) errors.push('Footer directory_offset differs from header.');
    if (directorySize !== header.directorySize) errors.push('Footer directory_size differs from header.');
    if (directoryCrc32c !== header.directoryCrc32c) errors.push('Footer directory_crc32c differs from header.');
    if (fileSize !== header.fileSize) errors.push('Footer file_size differs from header.');
    if (footerOffset + 64 !== header.fileSize) errors.push('Footer position inconsistent with header file_size.');
  }

  // Footer CRC with bytes 36..39 zeroed.
  const copy = bytes.slice(footerOffset, footerOffset + 64);
  copy[36] = 0;
  copy[37] = 0;
  copy[38] = 0;
  copy[39] = 0;
  const computedFooter = crc32c(copy);
  const footerCrcOk = computedFooter === footerCrc32c;
  if (!footerCrcOk) errors.push(`Footer CRC32C mismatch: stored ${crcHex(footerCrc32c)}, computed ${crcHex(computedFooter)}.`);

  let computedFile: number | null = null;
  let fileCrcOk: boolean | null = null;
  if (footerOffset <= MAX_EAGER_CRC_BYTES) {
    computedFile = crc32c(bytes, 0, footerOffset);
    fileCrcOk = computedFile === fileCrc32c;
    if (!fileCrcOk) errors.push(`File CRC32C mismatch: stored ${crcHex(fileCrc32c)}, computed ${crcHex(computedFile)}.`);
  }

  const footer: QbinFooterInfo = {
    present: true,
    magic,
    magicOk,
    footerSize,
    checksumAlg,
    directoryOffset,
    directorySize,
    directoryCrc32c,
    footerCrc32c,
    footerCrcOk,
    fileSize,
    fileCrc32c,
    computedFileCrc32c: computedFile,
    fileCrcOk,
    endMagicOk,
    endMagic,
    errors,
  };
  st.footer = footer;
  ctx.errors.push(...errors);
}

// ---------------------------------------------------------------------------
// String pool
// ---------------------------------------------------------------------------

function parseStrings(st: ParseState): void {
  const { ctx } = st;
  const raw = st.sectionById.get(2);
  if (!raw || !raw.info.boundsOk) return;
  const start = raw.payloadStart;
  const size = raw.payloadSize;
  const bytes = ctx.bytes;
  if (size < 8) {
    ctx.warnings.push('Strings section too small to contain a header.');
    return;
  }
  // Header (32 B assumed): u32 count, u32 entryOff, u32 dataOff, u32 dataSize, then reserved.
  let count = u32At(ctx, start);
  let entryOff = u32At(ctx, start + 4);
  let dataOff = u32At(ctx, start + 8);
  let dataSize = u32At(ctx, start + 12);
  const headerSize = 32;

  const plausible = (c: number, eo: number, doff: number, dsize: number, entrySize: number): boolean => {
    if (c < 0 || c > 2_000_000) return false;
    if (eo < 16 || eo + c * entrySize > size) return false;
    if (doff < 0 || doff > size) return false;
    if (dsize < 0 || doff + dsize > size) return false;
    if (eo > doff) return false;
    return true;
  };

  // Try a few candidate header conventions, preferring the documented contract.
  let entrySize = 16;
  let ok = plausible(count, entryOff, dataOff, dataSize, 16);
  if (!ok) ok = plausible(count, entryOff, dataOff, dataSize, 24);
  if (ok && entryOff + count * 24 <= size && entryOff + count * 16 > size) entrySize = 24;
  if (!ok) {
    // Fallback: header has only count at 0; entries at 32, data after entries.
    const c2 = u32At(ctx, start);
    const eo2 = headerSize;
    const doff2 = headerSize + c2 * 16;
    const dsize2 = size - doff2;
    if (plausible(c2, eo2, doff2, dsize2, 16)) {
      count = c2;
      entryOff = eo2;
      dataOff = doff2;
      dataSize = dsize2;
      entrySize = 16;
      ok = true;
    }
  }
  if (!ok) {
    ctx.warnings.push('Strings section header did not match the expected layout; string pool skipped.');
    return;
  }
  if (entryOff < headerSize) {
    // Entry table may start right after an 8- or 16-byte header.
    entryOff = Math.max(entryOff, 8);
  }
  const dataRegionStart = start + dataOff;
  const dataRegionSize = Math.min(dataSize, size - dataOff);
  st.stringDataStart = dataRegionStart;
  st.stringDataEnd = dataRegionStart + dataRegionSize;
  st.stringDataSize = dataRegionSize;

  const maxEntries = Math.min(count, Math.floor((size - entryOff) / entrySize), 200_000);
  for (let i = 0; i < maxEntries; i += 1) {
    const ebase = start + entryOff + i * entrySize;
    let off: number;
    let len: number;
    let hash32: number;
    if (entrySize >= 24) {
      off = u64At(ctx, ebase);
      len = u32At(ctx, ebase + 8);
      hash32 = u32At(ctx, ebase + 12);
    } else {
      off = u32At(ctx, ebase);
      len = u32At(ctx, ebase + 4);
      hash32 = u32At(ctx, ebase + 8);
    }
    if (off < 0 || len < 0 || off + len > dataRegionSize) {
      ctx.warnings.push(`String entry ${i} out of data bounds (off ${off}, len ${len}).`);
      continue;
    }
    const abs = dataRegionStart + off;
    const text = decodeUtf8(bytes, abs, len);
    let hashOk: boolean | null = null;
    if (hash32 !== 0) {
      const computed = crc32c(bytes, abs, abs + len);
      hashOk = computed === hash32;
      if (!hashOk) ctx.warnings.push(`String ${i} hash32 mismatch.`);
    }
    st.strings.push({ index: i, offset: off, length: len, text, hash32, hashOk });
  }
}

/** Resolve a string reference: pool index first, then absolute data offset. */
function resolveStringRef(st: ParseState, ref: number, fallback: string): string {
  if (ref < 0 || ref === 0xffffffff || ref === 0xffffffffffffffff) return fallback;
  if (st.strings.length) {
    if (ref < st.strings.length) return st.strings[ref].text;
  }
  // Some writers store a data-region-relative byte offset instead of an index.
  if (st.stringDataSize > 0 && ref >= 0 && ref < st.stringDataSize) {
    for (const s of st.strings) {
      if (s.offset === ref) return s.text;
    }
    const text = decodeUtf8(st.ctx.bytes, st.stringDataStart + ref, Math.min(64, st.stringDataSize - ref));
    if (text && isPrintable(text)) return text.split('\u0000')[0];
  }
  return fallback;
}

// ---------------------------------------------------------------------------
// Metadata
// ---------------------------------------------------------------------------

function parseMetadata(st: ParseState): void {
  const { ctx } = st;
  const raw = st.sectionById.get(1);
  if (!raw || !raw.info.boundsOk) return;
  const start = raw.payloadStart;
  const size = raw.payloadSize;
  const bytes = ctx.bytes;
  // First try the 32-byte MetaRec layout: keyOff, keyLen, valOff, valLen, valueType, ...
  let parsed = false;
  if (size >= 32) {
    const recSize = 32;
    const count = Math.min(Math.floor(size / recSize), 4096);
    const candidate: QbinMetaEntry[] = [];
    let good = 0;
    for (let i = 0; i < count; i += 1) {
      const base = start + i * recSize;
      const keyOff = u32At(ctx, base);
      const keyLen = u32At(ctx, base + 4);
      const valOff = u32At(ctx, base + 8);
      const valLen = u32At(ctx, base + 12);
      const valueType = u32At(ctx, base + 16);
      if (keyOff + keyLen > size || valOff + valLen > size || !Number.isFinite(keyLen) || !Number.isFinite(valLen)) continue;
      if (keyLen > 512 || valLen > 8192) continue;
      const key = decodeUtf8(bytes, start + keyOff, keyLen, 512);
      const val = decodeUtf8(bytes, start + valOff, valLen, 8192);
      if (!key || !isPrintable(key)) continue;
      good += 1;
      candidate.push({ index: i, key, value: isPrintable(val) ? val : `[${valLen} bytes]`, source: valueType === 1 ? 'uint64' : 'string' });
    }
    if (good > 0 && good >= Math.floor(count * 0.5)) {
      st.metadata.push(...candidate);
      parsed = true;
    }
  }
  if (!parsed && size >= 32) {
    // Fallback: perhaps UTF-8 "key=value\n" text or JSON; expose printable text.
    const text = decodeUtf8(bytes, start, Math.min(size, 16384));
    if (isPrintable(text) && text.trim().length > 0) {
      const lines = text.split(/[\n\r;]+/).filter((l) => l.trim());
      for (const line of lines.slice(0, 128)) {
        const eq = line.indexOf('=');
        if (eq > 0) {
          st.metadata.push({ index: st.metadata.length, key: line.slice(0, eq).trim(), value: line.slice(eq + 1).trim(), source: 'text' });
        } else if (line.includes(':')) {
          const idx = line.indexOf(':');
          st.metadata.push({ index: st.metadata.length, key: line.slice(0, idx).trim(), value: line.slice(idx + 1).trim(), source: 'text' });
        }
      }
    }
  }
  if (!parsed && st.metadata.length === 0) {
    ctx.warnings.push('Meta section could not be decoded as key/value records; raw bytes remain inspectable.');
  }
}

// ---------------------------------------------------------------------------
// Tensors
// ---------------------------------------------------------------------------

const U64_NONE = 0xffffffffffffffff;

function parseTensorDirectory(st: ParseState): void {
  const { ctx } = st;
  const raw = st.sectionById.get(32);
  if (!raw || !raw.info.boundsOk) return;
  const dataRaw = st.sectionById.get(33);
  if (dataRaw && dataRaw.info.boundsOk) {
    st.tensorDataRange = { offset: dataRaw.payloadStart, size: dataRaw.payloadSize };
  }
  const start = raw.payloadStart;
  const size = raw.payloadSize;
  if (size < 64) {
    ctx.warnings.push('TensorDirectory section is smaller than the 64-byte header.');
    return;
  }
  let count = u32At(ctx, start);
  let descOff = u32At(ctx, start + 4);
  let descSize = u32At(ctx, start + 8);
  const countField = raw.info.count;
  const validLayout = (c: number, off: number, stride: number): boolean => {
    if (c <= 0 && c !== 0) return false;
    if (c > 2_000_000) return false;
    if (off < 32 || off > size) return false;
    if (stride < 64 || stride > 4096) return false;
    if (off + c * stride > size) return false;
    return true;
  };
  let layoutOk = validLayout(count, descOff, descSize);
  if (!layoutOk && countField > 0 && countField <= 2_000_000) {
    // Try: header count at 0 only, descriptors start at 64 with derived stride.
    const derived = Math.floor((size - 64) / countField);
    if (derived >= 64 && 64 + countField * derived <= size) {
      count = countField;
      descOff = 64;
      descSize = derived;
      layoutOk = true;
      ctx.warnings.push(`TensorDirectory used fallback stride ${derived} bytes (header fields at +4/+8 were not a descriptor table).`);
    } else {
      // Alternate header: count at +4 (magic at 0).
      const altCount = u32At(ctx, start + 4);
      const altOff = u32At(ctx, start + 8);
      const altStride = u32At(ctx, start + 12);
      if (altCount <= 2_000_000 && size >= 64) {
        const derivedAlt = Math.floor((size - 64) / altCount);
        if (altCount > 0 && derivedAlt >= 64 && 64 + altCount * derivedAlt <= size) {
          count = altCount;
          descOff = 64;
          descSize = derivedAlt;
          layoutOk = true;
          ctx.warnings.push('TensorDirectory header decoded via alternate count offset +4.');
        } else if (validLayout(altCount, altOff, altStride)) {
          count = altCount;
          descOff = altOff;
          descSize = altStride;
          layoutOk = true;
        }
      }
    }
  }
  if (!layoutOk) {
    ctx.warnings.push('TensorDirectory header did not match the expected layout; tensor list skipped.');
    return;
  }
  if (countField > 0 && countField !== count) {
    ctx.warnings.push(`TensorDirectory header count ${count} differs from section count ${countField}.`);
  }
  const maxCount = Math.min(count, Math.floor((size - descOff) / descSize), 200_000);
  for (let i = 0; i < maxCount; i += 1) {
    const base = start + descOff + i * descSize;
    const nameRef = u32At(ctx, base);
    const nameLen = u32At(ctx, base + 4);
    const dtypeCode = u16At(ctx, base + 8);
    const rankRaw = u16At(ctx, base + 10);
    const rank = Math.min(rankRaw, 8);
    const shape: number[] = [];
    for (let r = 0; r < rank; r += 1) shape.push(u32At(ctx, base + 16 + r * 4));
    const dataOffRel = u64At(ctx, base + 48);
    const dataSize = u64At(ctx, base + 56);
    const scaleOffRel = u64At(ctx, base + 64);
    const scaleCount = u32At(ctx, base + 72);
    const zpCount = u32At(ctx, base + 76);
    const zpOffRel = u64At(ctx, base + 80);
    const groupSize = descSize >= 92 ? u32At(ctx, base + 88) : 0;
    const quantSchemeCode = descSize >= 96 ? u32At(ctx, base + 92) : 0;
    const storedDataCrc = descSize >= 100 ? u32At(ctx, base + 96) : null;

    const dtype = dtypeName(dtypeCode);
    let name = resolveStringRef(st, nameRef, '');
    if (!name) {
      // nameRef might be a direct offset into the directory section payload.
      if (nameRef > 0 && nameRef + Math.min(Math.max(nameLen, 1), 256) <= size) {
        const candidate = decodeUtf8(ctx.bytes, start + nameRef, Math.min(Math.max(nameLen, 1), 256));
        if (isPrintable(candidate) && /^[\w.\-/:[\] ]+$/.test(candidate)) name = candidate;
      }
    }
    if (!name) name = `tensor_${i}`;

    let elementCount = rank > 0 ? product(shape) : 0;
    if (!elementCount && dataSize > 0 && dtypeBytes(dtype) > 0) elementCount = Math.floor(dataSize / dtypeBytes(dtype));
    if (!elementCount && dtype === 'f32' && dataSize >= 4) elementCount = Math.floor(dataSize / 4);

    let dataOffset = 0;
    let boundsOk = false;
    if (dataOffRel >= 0 && dataSize >= 0 && st.tensorDataRange) {
      dataOffset = st.tensorDataRange.offset + dataOffRel;
      boundsOk = dataOffRel + dataSize <= st.tensorDataRange.size;
    } else if (dataOffRel >= 0 && dataSize >= 0) {
      // No TensorData section: treat offsets as absolute file offsets only if in bounds.
      dataOffset = dataOffRel;
      boundsOk = dataOffRel + dataSize <= ctx.bytes.length;
    }

    const hasScale = scaleCount > 0 && scaleOffRel !== U64_NONE && scaleOffRel !== 0xffffffff && scaleOffRel >= 0 && !!st.tensorDataRange;
    const scaleOffset = hasScale && st.tensorDataRange ? st.tensorDataRange.offset + scaleOffRel : null;
    const hasZp = zpCount > 0 && zpOffRel !== U64_NONE && zpOffRel !== 0xffffffff && zpOffRel >= 0 && !!st.tensorDataRange;
    const zeroPointOffset = hasZp && st.tensorDataRange ? st.tensorDataRange.offset + zpOffRel : null;

    let computedDataCrc: number | null = null;
    let dataCrcOk: boolean | null = null;
    if (boundsOk && dataSize > 0 && storedDataCrc !== null && storedDataCrc !== 0 && dataSize <= MAX_SECTION_CRC_BYTES) {
      computedDataCrc = crc32c(ctx.bytes, dataOffset, dataOffset + dataSize);
      dataCrcOk = computedDataCrc === storedDataCrc;
      if (!dataCrcOk) ctx.warnings.push(`Tensor ${name} data CRC32C mismatch.`);
    }

    let quantScheme = 'none';
    if (scaleCount > 0) {
      if (groupSize > 0) quantScheme = `group-${groupSize}`;
      else if (quantSchemeCode === 1 || scaleCount === 1) quantScheme = 'per-tensor';
      else if (quantSchemeCode === 2 || scaleCount === elementCount) quantScheme = 'per-channel';
      else quantScheme = `scales×${scaleCount}`;
    }

    st.tensors.push({
      index: i,
      name,
      dtype,
      dtypeCode,
      rank,
      shape,
      dataOffset,
      dataSize,
      scaleOffset,
      scaleCount,
      zeroPointOffset,
      zeroPointCount: zpCount,
      groupSize,
      quantScheme,
      elementCount,
      storedDataCrc32c: storedDataCrc,
      computedDataCrc32c: computedDataCrc,
      dataCrcOk,
      boundsOk,
    });
  }
}

function readScale(ctx: Ctx, tensor: TensorInfo, groupIndex: number): number {
  if (!tensor.scaleOffset || tensor.scaleCount <= 0) return 1;
  let idx = groupIndex;
  if (idx >= tensor.scaleCount) {
    if (tensor.quantScheme === 'per-tensor' || tensor.scaleCount === 1) idx = 0;
    else idx = tensor.scaleCount - 1;
  }
  const off = tensor.scaleOffset + idx * 4;
  if (!inBounds(ctx, off, 4)) return 1;
  const v = ctx.view.getFloat32(off, true);
  return Number.isFinite(v) ? v : 1;
}

function readZeroPoint(ctx: Ctx, tensor: TensorInfo, groupIndex: number): number {
  if (!tensor.zeroPointOffset || tensor.zeroPointCount <= 0) return 0;
  let idx = groupIndex;
  if (idx >= tensor.zeroPointCount) idx = tensor.zeroPointCount === 1 ? 0 : tensor.zeroPointCount - 1;
  const off = tensor.zeroPointOffset + idx * 4;
  if (!inBounds(ctx, off, 4)) return 0;
  return ctx.view.getInt32(off, true);
}

function decodeHalf(h: number): number {
  const sign = (h & 0x8000) !== 0 ? -1 : 1;
  const exp = (h >> 10) & 0x1f;
  const frac = h & 0x03ff;
  if (exp === 0) return sign * Math.pow(2, -14) * (frac / 1024);
  if (exp === 31) return frac === 0 ? sign * Infinity : NaN;
  return sign * Math.pow(2, exp - 15) * (1 + frac / 1024);
}

/** Decode one element from the tensor payload (dequantizing if scales exist). */
function decodeElement(ctx: Ctx, tensor: TensorInfo, index: number): number {
  if (!tensor.boundsOk || index < 0 || index >= tensor.elementCount) return NaN;
  const bytes = ctx.bytes;
  const base = tensor.dataOffset;
  const dtype: QbinDtype = tensor.dtype;
  let raw = NaN;
  let q = 0;
  let quantized = false;
  switch (dtype) {
    case 'f32':
      return f32At(ctx, base + index * 4);
    case 'f16': {
      const off = base + index * 2;
      if (!inBounds(ctx, off, 2)) return NaN;
      return decodeHalf(ctx.view.getUint16(off, true));
    }
    case 'bf16': {
      const off = base + index * 2;
      if (!inBounds(ctx, off, 2)) return NaN;
      const bits = ctx.view.getUint16(off, true) << 16;
      const buf = new DataView(new ArrayBuffer(4));
      buf.setUint32(0, bits >>> 0, true);
      return buf.getFloat32(0, true);
    }
    case 'i32':
      return i32At(ctx, base + index * 4);
    case 'u32':
      return u32At(ctx, base + index * 4);
    case 'i8': {
      const off = base + index;
      if (!inBounds(ctx, off, 1)) return NaN;
      q = ctx.view.getInt8(off);
      quantized = true;
      break;
    }
    case 'u8': {
      const off = base + index;
      if (!inBounds(ctx, off, 1)) return NaN;
      q = ctx.view.getUint8(off);
      quantized = true;
      break;
    }
    case 'i4': {
      const off = base + (index >> 1);
      if (!inBounds(ctx, off, 1)) return NaN;
      const byte = bytes[off];
      const nib = (index & 1) === 0 ? byte & 0x0f : (byte >> 4) & 0x0f;
      q = nib >= 8 ? nib - 16 : nib;
      quantized = true;
      break;
    }
    case 'u4': {
      const off = base + (index >> 1);
      if (!inBounds(ctx, off, 1)) return NaN;
      const byte = bytes[off];
      q = (index & 1) === 0 ? byte & 0x0f : (byte >> 4) & 0x0f;
      quantized = true;
      break;
    }
    case 'ternary': {
      const off = base + (index >> 2);
      if (!inBounds(ctx, off, 1)) return NaN;
      const shift = (index & 3) * 2;
      const code = (bytes[off] >> shift) & 0x03;
      q = code === 0 ? -1 : code === 2 ? 1 : 0;
      quantized = true;
      break;
    }
    default:
      return NaN;
  }
  if (!quantized) return raw;
  const group = tensor.groupSize > 0 ? Math.floor(index / tensor.groupSize) : 0;
  const scale = readScale(ctx, tensor, group);
  const zp = readZeroPoint(ctx, tensor, group);
  const value = (q - zp) * scale;
  return value;
}

/** Sample up to `limit` elements with raw (quantized integer) and dequantized values. */
export function sampleTensor(bytes: Uint8Array, tensor: TensorInfo, limit = 64): TensorSample[] {
  const ctx: Ctx = { bytes, view: new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength), errors: [], warnings: [] };
  const total = Math.min(tensor.elementCount, limit);
  const out: TensorSample[] = [];
  if (!tensor.boundsOk) return out;
  for (let i = 0; i < total; i += 1) {
    const dq = decodeElement(ctx, tensor, i);
    let raw = dq;
    if (tensor.dtype === 'i8' || tensor.dtype === 'u8' || tensor.dtype === 'i4' || tensor.dtype === 'u4' || tensor.dtype === 'ternary') {
      const base = tensor.dataOffset;
      if (tensor.dtype === 'i8') raw = inBounds(ctx, base + i, 1) ? ctx.view.getInt8(base + i) : NaN;
      else if (tensor.dtype === 'u8') raw = inBounds(ctx, base + i, 1) ? ctx.view.getUint8(base + i) : NaN;
      else if (tensor.dtype === 'i4' || tensor.dtype === 'u4') {
        const off = base + (i >> 1);
        if (inBounds(ctx, off, 1)) {
          const b = bytes[off];
          const nib = (i & 1) === 0 ? b & 0x0f : (b >> 4) & 0x0f;
          raw = tensor.dtype === 'i4' && nib >= 8 ? nib - 16 : nib;
        } else raw = NaN;
      } else if (tensor.dtype === 'ternary') {
        const off = base + (i >> 2);
        if (inBounds(ctx, off, 1)) {
          const code = (bytes[off] >> ((i & 3) * 2)) & 0x03;
          raw = code === 0 ? -1 : code === 2 ? 1 : 0;
        } else raw = NaN;
      }
    }
    out.push({ index: i, raw, dequantized: dq });
  }
  return out;
}

/** Compute min/max/mean/rms/zeros/NaN + histogram. Uses real payload elements. */
export function computeTensorStats(bytes: Uint8Array, tensor: TensorInfo, maxElements = MAX_STAT_ELEMENTS): TensorStats {
  const stats = emptyStats();
  if (!tensor.boundsOk || tensor.elementCount <= 0 || tensor.dataSize <= 0) return stats;
  const supportDtype = tensor.dtype === 'f32' || tensor.dtype === 'f16' || tensor.dtype === 'bf16' || tensor.dtype === 'i8' || tensor.dtype === 'u8' || tensor.dtype === 'i4' || tensor.dtype === 'u4' || tensor.dtype === 'ternary' || tensor.dtype === 'i32' || tensor.dtype === 'u32';
  if (!supportDtype) return stats;
  const ctx: Ctx = { bytes, view: new DataView(bytes.buffer, bytes.byteOffset, bytes.byteLength), errors: [], warnings: [] };
  const total = tensor.elementCount;
  const stride = total > maxElements ? Math.ceil(total / maxElements) : 1;
  const sampleCount = Math.min(total, Math.ceil(total / stride));
  const values: number[] = [];
  let min = Infinity;
  let max = -Infinity;
  let sum = 0;
  let sumSquares = 0;
  let zeros = 0;
  let nanCount = 0;
  let infCount = 0;
  let finiteCount = 0;

  for (let i = 0; i < total; i += stride) {
    const v = decodeElement(ctx, tensor, i);
    if (values.length < 64) values.push(v);
    if (Number.isNaN(v)) {
      nanCount += 1;
      continue;
    }
    if (!Number.isFinite(v)) {
      infCount += 1;
      continue;
    }
    finiteCount += 1;
    if (v < min) min = v;
    if (v > max) max = v;
    sum += v;
    sumSquares += v * v;
    if (v === 0) zeros += 1;
  }

  stats.count = sampleCount;
  stats.finiteCount = finiteCount;
  stats.nanCount = nanCount;
  stats.infCount = infCount;
  stats.zeros = zeros;
  stats.sum = sum;
  stats.sumSquares = sumSquares;
  stats.samples = values;
  stats.fromPayload = sampleCount > 0;

  if (finiteCount > 0) {
    const mean = sum / finiteCount;
    stats.min = min;
    stats.max = max;
    stats.mean = mean;
    stats.rms = Math.sqrt(sumSquares / finiteCount);
    const variance = Math.max(0, sumSquares / finiteCount - mean * mean);
    stats.stdDev = Math.sqrt(variance);
    stats.histogram = buildHistogram(ctx, tensor, total, stride, min, max);
  }
  return stats;
}

function buildHistogram(ctx: Ctx, tensor: TensorInfo, total: number, stride: number, min: number, max: number, binCount = 32): HistogramData {
  const bins = new Array<number>(binCount).fill(0);
  if (!Number.isFinite(min) || !Number.isFinite(max) || total <= 0) return { bins, minEdge: min, maxEdge: max, overflows: 0 };
  const span = max - min;
  let overflows = 0;
  for (let i = 0; i < total; i += stride) {
    const v = decodeElement(ctx, tensor, i);
    if (!Number.isFinite(v)) continue;
    if (span === 0) {
      bins[Math.floor(binCount / 2)] += 1;
      continue;
    }
    const idx = Math.floor(((v - min) / span) * (binCount - 1e-9));
    if (idx < 0) bins[0] += 1;
    else if (idx >= binCount) {
      bins[binCount - 1] += 1;
      if (v > max) overflows += 1;
    } else bins[idx] += 1;
  }
  return { bins, minEdge: min, maxEdge: max, overflows };
}

// ---------------------------------------------------------------------------
// Graph
// ---------------------------------------------------------------------------

function parseGraph(st: ParseState): void {
  const { ctx } = st;
  const metaRaw = st.sectionById.get(48);
  const nodesRaw = st.sectionById.get(49);
  const edgesRaw = st.sectionById.get(50);
  const attrsRaw = st.sectionById.get(51);
  const attrDataRaw = st.sectionById.get(52);
  if (!metaRaw && !nodesRaw && !edgesRaw && !attrsRaw) {
    st.graph = { ...EMPTY_GRAPH, nodes: [], edges: [], attrs: [], opCounts: [], topoOrder: [], cycleNodes: [], inputs: [], outputs: [], warnings: [], meta: { ...EMPTY_GRAPH.meta } };
    return;
  }
  const warnings: string[] = [];
  let nodeCount = 0;
  let edgeCount = 0;
  let attrCount = 0;
  let inputCount = 0;
  let outputCount = 0;
  if (metaRaw && metaRaw.info.boundsOk && metaRaw.payloadSize >= 32) {
    const base = metaRaw.payloadStart;
    nodeCount = u32At(ctx, base);
    edgeCount = u32At(ctx, base + 4);
    attrCount = u32At(ctx, base + 8);
    inputCount = u32At(ctx, base + 12);
    outputCount = u32At(ctx, base + 16);
  }
  if (nodesRaw && nodesRaw.info.count > 0) nodeCount = nodeCount || nodesRaw.info.count;
  if (edgesRaw && edgesRaw.info.count > 0) edgeCount = edgeCount || edgesRaw.info.count;
  if (attrsRaw && attrsRaw.info.count > 0) attrCount = attrCount || attrsRaw.info.count;

  // -- Attributes (parse first so nodes can reference their keys) -----------
  const attrs: GraphAttrInfo[] = [];
  const attrDataStart = attrDataRaw && attrDataRaw.info.boundsOk ? attrDataRaw.payloadStart : 0;
  const attrDataSize = attrDataRaw && attrDataRaw.info.boundsOk ? attrDataRaw.payloadSize : 0;
  if (attrsRaw && attrsRaw.info.boundsOk && attrsRaw.payloadSize >= 20) {
    const start = attrsRaw.payloadStart;
    const size = attrsRaw.payloadSize;
    let recSize = 24;
    if (attrsRaw.info.count > 0) {
      const derived = Math.floor(size / attrsRaw.info.count);
      if (derived >= 20 && derived <= 128) recSize = derived;
    }
    const count = Math.min(Math.floor(size / recSize), attrsRaw.info.count > 0 ? attrsRaw.info.count : Math.floor(size / recSize), 100_000);
    for (let i = 0; i < count; i += 1) {
      const base = start + i * recSize;
      const nodeId = u32At(ctx, base);
      const keyRef = u32At(ctx, base + 4);
      const dataType = u32At(ctx, base + 8);
      const dataOff = u32At(ctx, base + 12);
      const elemCount = u32At(ctx, base + 16);
      const key = resolveStringRef(st, keyRef, `attr_${i}`);
      let dtypeLabel = 'bytes';
      let valueText = '';
      const dataAbs = attrDataStart + dataOff;
      if (attrDataSize > 0 && dataOff <= attrDataSize) {
        const avail = attrDataSize - dataOff;
        const maxElems = Math.min(elemCount, 64);
        if (dataType === 0) {
          dtypeLabel = 'u8';
          const vals: number[] = [];
          for (let j = 0; j < Math.min(maxElems, avail); j += 1) vals.push(u8At(ctx, dataAbs + j));
          valueText = vals.length ? vals.join(', ') : '[]';
        } else if (dataType === 1) {
          dtypeLabel = 'i32';
          const vals: number[] = [];
          for (let j = 0; j < Math.min(maxElems, Math.floor(avail / 4)); j += 1) vals.push(i32At(ctx, dataAbs + j * 4));
          valueText = vals.length ? vals.join(', ') : '[]';
        } else if (dataType === 2) {
          dtypeLabel = 'f32';
          const vals: number[] = [];
          for (let j = 0; j < Math.min(maxElems, Math.floor(avail / 4)); j += 1) vals.push(f32At(ctx, dataAbs + j * 4));
          valueText = vals.length ? vals.map((v) => (Number.isFinite(v) ? Number(v.toPrecision(6)).toString() : String(v))).join(', ') : '[]';
        } else if (dataType === 3) {
          dtypeLabel = 'string';
          valueText = decodeUtf8(ctx.bytes, dataAbs, Math.min(elemCount || avail, avail), 512);
        } else {
          dtypeLabel = `type${dataType}`;
          const hex: string[] = [];
          for (let j = 0; j < Math.min(32, avail); j += 1) hex.push(u8At(ctx, dataAbs + j).toString(16).padStart(2, '0'));
          valueText = hex.join(' ') + (avail > 32 ? ' …' : '');
        }
      } else {
        valueText = '(attribute data unavailable)';
      }
      attrs.push({ index: i, node: nodeId, nodeName: '', key, dtype: dtypeLabel, count: elemCount, valueText });
    }
  }
  const attrKeysByNode = new Map<number, string[]>();
  for (const a of attrs) {
    const list = attrKeysByNode.get(a.node) ?? [];
    list.push(a.key);
    attrKeysByNode.set(a.node, list);
  }

  // -- Nodes ---------------------------------------------------------------
  const nodes: GraphNodeInfo[] = [];
  if (nodesRaw && nodesRaw.info.boundsOk && nodesRaw.payloadSize >= 8) {
    const start = nodesRaw.payloadStart;
    const size = nodesRaw.payloadSize;
    let recSize = 48;
    if (nodesRaw.info.count > 0) {
      const derived = Math.floor(size / nodesRaw.info.count);
      if (derived >= 12 && derived <= 256) recSize = derived;
    } else if (nodeCount > 0) {
      const derived = Math.floor(size / nodeCount);
      if (derived >= 12 && derived <= 256) recSize = derived;
    }
    const count = Math.min(Math.floor(size / recSize), 200_000);
    for (let i = 0; i < count; i += 1) {
      const base = start + i * recSize;
      const id = u32At(ctx, base);
      const opRef = u32At(ctx, base + 4);
      const nameRef = recSize >= 12 ? u32At(ctx, base + 8) : 0xffffffff;
      const op = resolveStringRef(st, opRef, `op_${opRef}`);
      const name = resolveStringRef(st, nameRef, op);
      nodes.push({
        index: i,
        id,
        name: name || `${op}_${id}`,
        op,
        inputs: [],
        outputs: [],
        attrKeys: attrKeysByNode.get(id) ?? [],
      });
    }
  }
  const nodeIds = new Set(nodes.map((n) => n.id));
  const nodeName = new Map<number, string>();
  for (const n of nodes) nodeName.set(n.id, n.name);
  for (const a of attrs) a.nodeName = nodeName.get(a.node) ?? `node ${a.node}`;

  // -- Edges ---------------------------------------------------------------
  const edges: GraphEdgeInfo[] = [];
  if (edgesRaw && edgesRaw.info.boundsOk && edgesRaw.payloadSize >= 8) {
    const start = edgesRaw.payloadStart;
    const size = edgesRaw.payloadSize;
    let recSize = 16;
    if (edgesRaw.info.count > 0) {
      const derived = Math.floor(size / edgesRaw.info.count);
      if (derived >= 8 && derived <= 64) recSize = derived;
    } else if (edgeCount > 0) {
      const derived = Math.floor(size / edgeCount);
      if (derived >= 8 && derived <= 64) recSize = derived;
    }
    const count = Math.min(Math.floor(size / recSize), 400_000);
    for (let i = 0; i < count; i += 1) {
      const base = start + i * recSize;
      const from = u32At(ctx, base);
      const to = u32At(ctx, base + 4);
      const fromPort = recSize >= 12 ? u32At(ctx, base + 8) : 0;
      const toPort = recSize >= 16 ? u32At(ctx, base + 12) : 0;
      if (!nodeIds.has(from) || !nodeIds.has(to)) {
        warnings.push(`Edge ${i} references missing node(s): ${from} → ${to}.`);
      }
      edges.push({
        index: i,
        from,
        to,
        fromPort,
        toPort,
        label: `${nodeName.get(from) ?? `#${from}`} → ${nodeName.get(to) ?? `#${to}`}`,
      });
    }
    for (const e of edges) {
      const src = nodes.find((n) => n.id === e.from);
      const dst = nodes.find((n) => n.id === e.to);
      if (src && !src.outputs.includes(e.to)) src.outputs.push(e.to);
      if (dst && !dst.inputs.includes(e.from)) dst.inputs.push(e.from);
    }
  }

  // -- Op counts -----------------------------------------------------------
  const opMap = new Map<string, number>();
  for (const n of nodes) opMap.set(n.op, (opMap.get(n.op) ?? 0) + 1);
  const opCounts = [...opMap.entries()].map(([op, count]) => ({ op, count })).sort((a, b) => b.count - a.count || a.op.localeCompare(b.op));

  // -- Topological order (Kahn, stable by id) ------------------------------
  const adj = new Map<number, number[]>();
  const indeg = new Map<number, number>();
  for (const n of nodes) {
    adj.set(n.id, []);
    indeg.set(n.id, 0);
  }
  for (const e of edges) {
    if (!nodeIds.has(e.from) || !nodeIds.has(e.to)) continue;
    if (e.from === e.to) continue;
    adj.get(e.from)!.push(e.to);
    indeg.set(e.to, (indeg.get(e.to) ?? 0) + 1);
  }
  const ready = nodes.filter((n) => (indeg.get(n.id) ?? 0) === 0).map((n) => n.id).sort((a, b) => a - b);
  const topoOrder: number[] = [];
  while (ready.length) {
    const cur = ready.shift() as number;
    topoOrder.push(cur);
    for (const next of adj.get(cur) ?? []) {
      const d = (indeg.get(next) ?? 0) - 1;
      indeg.set(next, d);
      if (d === 0) {
        // Insert sorted to keep deterministic order.
        let lo = 0;
        let hi = ready.length;
        while (lo < hi) {
          const mid = (lo + hi) >> 1;
          if (ready[mid] < next) lo = mid + 1;
          else hi = mid;
        }
        ready.splice(lo, 0, next);
      }
    }
  }
  const topoValid = topoOrder.length === nodes.length;
  const cycleNodes = nodes.filter((n) => !topoOrder.includes(n.id)).map((n) => n.id);
  if (!topoValid && nodes.length) warnings.push(`Graph contains a cycle involving ${cycleNodes.length} node(s).`);

  // Inputs/outputs: prefer nodes explicitly named/typed as input/output; else graph sources/sinks.
  let inputs = nodes.filter((n) => /^(input|placeholder|source)/i.test(n.op) || /^input/i.test(n.name)).map((n) => n.id);
  let outputs = nodes.filter((n) => /^(output|sink)/i.test(n.op) || /^output/i.test(n.name)).map((n) => n.id);
  if (inputs.length === 0 && nodes.length) {
    inputs = nodes.filter((n) => (n.inputs?.length ?? 0) === 0).slice(0, Math.max(1, inputCount)).map((n) => n.id);
  }
  if (outputs.length === 0 && nodes.length) {
    outputs = nodes.filter((n) => (n.outputs?.length ?? 0) === 0).slice(0, Math.max(1, outputCount)).map((n) => n.id);
  }

  const graph: GraphInspectInfo = {
    present: nodes.length > 0 || edges.length > 0 || attrs.length > 0,
    nodes,
    edges,
    attrs,
    opCounts,
    topoOrder,
    topoValid,
    cycleNodes,
    inputs,
    outputs,
    meta: {
      nodeCount: nodeCount || nodes.length,
      edgeCount: edgeCount || edges.length,
      attrCount: attrCount || attrs.length,
      inputCount: inputCount || inputs.length,
      outputCount: outputCount || outputs.length,
    },
    warnings,
  };
  st.graph = graph;
  ctx.warnings.push(...warnings);
}

// ---------------------------------------------------------------------------
// Public entry points
// ---------------------------------------------------------------------------

function assemble(st: ParseState, fileName: string): QbinBankInfo {
  const infoSections = st.sections.map((s) => s.info);
  const crcSummary = { ok: 0, mismatch: 0, deferred: 0, unchecked: 0 };
  for (const s of infoSections) crcSummary[s.crcStatus] += 1;
  const errors = [...st.ctx.errors];
  const warnings = [...st.ctx.warnings];
  // Deduplicate identical messages (footer repeats header errors by design).
  const uniq = (arr: string[]): string[] => {
    const seen = new Set<string>();
    return arr.filter((m) => {
      if (seen.has(m)) return false;
      seen.add(m);
      return true;
    });
  };
  const finalErrors = uniq(errors);
  const finalWarnings = uniq(warnings).filter((w) => !finalErrors.includes(w));
  const header = st.header;
  const footer = st.footer;
  const valid =
    finalErrors.length === 0 &&
    !!header &&
    header.magicOk &&
    header.headerCrcOk !== false &&
    header.directoryCrcOk !== false &&
    crcSummary.mismatch === 0 &&
    (!footer || footer.errors.length === 0);
  let payloadBytes = 0;
  let maxAlignment = 64;
  for (const s of infoSections) {
    payloadBytes += s.size;
    if (s.alignment > maxAlignment) maxAlignment = s.alignment;
  }
  return {
    fileName,
    byteLength: st.ctx.bytes.length,
    valid,
    header,
    footer,
    sections: infoSections,
    tensors: st.tensors,
    graph: st.graph,
    strings: st.strings,
    metadata: st.metadata,
    errors: finalErrors,
    warnings: finalWarnings,
    crcSummary,
    bytes: st.ctx.bytes,
    tensorDataRange: st.tensorDataRange,
    maxAlignment,
    payloadBytes,
  };
}

/**
 * Parse a qbin v2 byte buffer. Never throws; structural problems are returned
 * in `errors` and `valid` is false when the file cannot be trusted.
 */
export function parseQbin(buffer: ArrayBuffer | ArrayBufferView | Uint8Array, fileName = 'model.qbin'): QbinBankInfo {
  let bytes: Uint8Array;
  if (buffer instanceof Uint8Array) bytes = buffer;
  else if (ArrayBuffer.isView(buffer)) bytes = new Uint8Array(buffer.buffer, buffer.byteOffset, buffer.byteLength);
  else bytes = new Uint8Array(buffer);

  const st = newState(bytes);
  if (bytes.length === 0) {
    st.ctx.errors.push('File is empty.');
    return assemble(st, fileName);
  }
  try {
    parseHeader(st);
    if (st.header) {
      parseDirectory(st);
      parseFooter(st);
      parseStrings(st);
      parseMetadata(st);
      parseTensorDirectory(st);
      parseGraph(st);
    }
  } catch (err) {
    st.ctx.errors.push(`Unexpected parser failure: ${err instanceof Error ? err.message : String(err)}`);
  }
  return assemble(st, fileName);
}

/** Read a user-selected File and parse it. */
export async function parseQbinFile(file: File): Promise<QbinBankInfo> {
  try {
    const buffer = await file.arrayBuffer();
    return parseQbin(buffer, file.name || 'model.qbin');
  } catch (err) {
    // Return a structured failure rather than throwing into the UI.
    const empty = new Uint8Array(0);
    const st = newState(empty);
    st.ctx.errors.push(`Could not read "${file.name}": ${err instanceof Error ? err.message : String(err)}`);
    return assemble(st, file.name || 'model.qbin');
  }
}

/** Validate the CRC32C/CRC32 test vectors (useful for self-checks/debug UI). */
export function crcSelfTest(): { crc32cOk: boolean; crc32Ok: boolean } {
  const enc = (s: string): Uint8Array => {
    const out = new Uint8Array(s.length);
    for (let i = 0; i < s.length; i += 1) out[i] = s.charCodeAt(i) & 0xff;
    return out;
  };
  return {
    crc32cOk: crc32c(enc('123456789')) === 0xe3069283 && crc32c(enc('')) === 0,
    crc32Ok: crc32(enc('123456789')) === 0xcbf43926 && crc32(enc('')) === 0,
  };
}

/** Search helper for tensors: matches name, dtype, shape string, quant scheme. */
export function tensorMatches(tensor: TensorInfo, query: string): boolean {
  const q = query.trim().toLowerCase();
  if (!q) return true;
  const hay = [tensor.name, tensor.dtype, tensor.quantScheme, tensor.shape.join('×'), `#${tensor.index}`].join(' ').toLowerCase();
  return q.split(/\s+/).every((tok) => hay.includes(tok));
}

// ---------------------------------------------------------------------------
// Deterministic demo qbin generator (valid QBN2, synthetic contents)
// ---------------------------------------------------------------------------

interface DemoSectionDraft {
  id: number;
  kind: number;
  flags: number;
  count: number;
  payload: Uint8Array;
  alignment: number;
}

function writeU32(view: DataView, off: number, value: number): void {
  view.setUint32(off, value >>> 0, true);
}

function writeU16(view: DataView, off: number, value: number): void {
  view.setUint16(off, value & 0xffff, true);
}

function writeU64(view: DataView, off: number, value: number): void {
  const lo = value >>> 0;
  const hi = Math.floor(value / 0x100000000) >>> 0;
  view.setUint32(off, lo, true);
  view.setUint32(off + 4, hi, true);
}

function utf8Bytes(text: string): Uint8Array {
  if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(text);
  const out = new Uint8Array(text.length);
  for (let i = 0; i < text.length; i += 1) out[i] = text.charCodeAt(i) & 0x7f;
  return out;
}

function concatBytes(parts: Uint8Array[]): Uint8Array {
  let total = 0;
  for (const p of parts) total += p.length;
  const out = new Uint8Array(total);
  let off = 0;
  for (const p of parts) {
    out.set(p, off);
    off += p.length;
  }
  return out;
}

/**
 * Create a small, deterministic, structurally valid qbin v2 file for the
 * inspector demo: metadata, string pool, 4 tensors (f32 + per-tensor i8),
 * and a 12-node graph with attributes.
 */
export function makeDemoQbin(): Uint8Array {
  const now = 1_764_100_000;

  // -- String pool ---------------------------------------------------------
  const stringList = [
    'model.name', 'qwan-demo-tiny', 'model.family', 'ternary-transformer', 'train.lr', '0.003',
    'train.steps', '1200', 'quantization', 'mixed', 'embed.tokens', 'blk.0.q_proj.weight',
    'blk.0.k_proj.weight', 'blk.0.v_proj.weight', 'lm_head.weight', 'input', 'embed', 'rmsnorm',
    'q_proj', 'k_proj', 'v_proj', 'attention', 'o_proj', 'ffn_gate', 'ffn_up', 'ffn_down',
    'output', 'num_heads', 'hidden', 'vocab_size', 'name', 'scale_eps',
  ];
  const stringIndex = new Map<string, number>();
  stringList.forEach((s, i) => stringIndex.set(s, i));
  const stringEntryBytes: Uint8Array[] = [];
  const stringDataParts: Uint8Array[] = [];
  let strOff = 0;
  for (const s of stringList) {
    const b = utf8Bytes(s);
    stringEntryBytes.push(b);
    stringDataParts.push(b);
    strOff += b.length;
  }
  const stringData = concatBytes(stringDataParts);
  // Header (32 B) + entries (16 B each) + data.
  const strHeaderSize = 32;
  const strEntriesSize = stringList.length * 16;
  const strDataOff = strHeaderSize + strEntriesSize;
  const stringsPayload = new Uint8Array(strDataOff + stringData.length);
  const stringsView = new DataView(stringsPayload.buffer);
  writeU32(stringsView, 0, stringList.length);
  writeU32(stringsView, 4, strHeaderSize);
  writeU32(stringsView, 8, strDataOff);
  writeU32(stringsView, 12, stringData.length);
  let curOff = 0;
  stringList.forEach((s, i) => {
    const b = stringEntryBytes[i];
    const base = strHeaderSize + i * 16;
    writeU32(stringsView, base, curOff);
    writeU32(stringsView, base + 4, b.length);
    writeU32(stringsView, base + 8, crc32c(b));
    writeU32(stringsView, base + 12, 0);
    curOff += b.length;
  });
  stringsPayload.set(stringData, strDataOff);

  // -- Metadata ------------------------------------------------------------
  const metaPairs: Array<[string, string]> = [
    ['model.name', 'qwan-demo-tiny'],
    ['model.family', 'ternary-transformer'],
    ['created_by', 'qwan-studio demo generator'],
    ['note', 'Synthetic demo qbin — not a trained model.'],
  ];
  const metaRecSize = 32;
  const metaHeaderBytesLen = metaPairs.length * metaRecSize;
  const metaStrings: Uint8Array[] = [];
  let metaOff = metaHeaderBytesLen;
  const metaRecords: Array<{ keyOff: number; keyLen: number; valOff: number; valLen: number }> = [];
  for (const [k, v] of metaPairs) {
    const kb = utf8Bytes(k);
    const vb = utf8Bytes(v);
    const rec = { keyOff: metaOff, keyLen: kb.length, valOff: metaOff + kb.length, valLen: vb.length };
    metaOff += kb.length + vb.length;
    metaRecords.push(rec);
    metaStrings.push(kb, vb);
  }
  const metaPayload = new Uint8Array(metaOff);
  const metaView = new DataView(metaPayload.buffer);
  metaRecords.forEach((r, i) => {
    const base = i * metaRecSize;
    writeU32(metaView, base, r.keyOff);
    writeU32(metaView, base + 4, r.keyLen);
    writeU32(metaView, base + 8, r.valOff);
    writeU32(metaView, base + 12, r.valLen);
    writeU32(metaView, base + 16, 0);
  });
  let metaWrite = metaHeaderBytesLen;
  for (const part of metaStrings) {
    metaPayload.set(part, metaWrite);
    metaWrite += part.length;
  }

  // -- Tensors -------------------------------------------------------------
  // Layout: TensorData payload holds each tensor's data aligned to 64 bytes.
  interface DraftTensor {
    name: string;
    dtypeCode: number;
    shape: number[];
    data: Uint8Array;
    scale?: Uint8Array;
    groupSize?: number;
    quantScheme?: number;
    elementCount: number;
  }
  const makeF32 = (count: number, fn: (i: number) => number): Uint8Array => {
    const out = new Uint8Array(count * 4);
    const v = new DataView(out.buffer);
    for (let i = 0; i < count; i += 1) v.setFloat32(i * 4, fn(i), true);
    return out;
  };
  const tensors: DraftTensor[] = [
    {
      name: 'embed.tokens',
      dtypeCode: 1,
      shape: [64, 32],
      elementCount: 2048,
      data: makeF32(2048, (i) => Math.sin(i * 0.017) * 0.42 + Math.cos((i % 32) * 0.25) * 0.18),
    },
    {
      name: 'blk.0.q_proj.weight',
      dtypeCode: 4,
      shape: [32, 32],
      elementCount: 1024,
      data: (() => {
        const out = new Uint8Array(1024);
        for (let i = 0; i < 1024; i += 1) {
          const wave = Math.round(Math.sin(i * 0.11) * 4 + Math.cos(i * 0.031) * 2);
          out[i] = wave & 0xff;
        }
        return out;
      })(),
      scale: (() => {
        const out = new Uint8Array(4);
        new DataView(out.buffer).setFloat32(0, 0.021, true);
        return out;
      })(),
      groupSize: 1024,
      quantScheme: 1,
    },
    {
      name: 'blk.0.k_proj.weight',
      dtypeCode: 1,
      shape: [32, 32],
      elementCount: 1024,
      data: makeF32(1024, (i) => Math.cos(i * 0.043) * 0.17 - 0.05),
    },
    {
      name: 'lm_head.weight',
      dtypeCode: 1,
      shape: [64, 32],
      elementCount: 2048,
      data: makeF32(2048, (i) => Math.sin((i % 64) * 0.2) * 0.11 + (i % 7) * 0.005),
    },
  ];

  const tensorDataParts: Uint8Array[] = [];
  const tensorDataOffsets: number[] = [];
  let tdCursor = 0;
  for (const t of tensors) {
    const pad = (64 - (tdCursor % 64)) % 64;
    if (pad) {
      tensorDataParts.push(new Uint8Array(pad));
      tdCursor += pad;
    }
    tensorDataOffsets.push(tdCursor);
    tensorDataParts.push(t.data);
    tdCursor += t.data.length;
    if (t.scale) {
      const spad = (64 - (tdCursor % 64)) % 64;
      if (spad) {
        tensorDataParts.push(new Uint8Array(spad));
        tdCursor += spad;
      }
      (t as DraftTensor & { scaleOff?: number }).scaleOff = tdCursor;
      tensorDataParts.push(t.scale);
      tdCursor += t.scale.length;
    }
  }
  const tensorDataPayload = concatBytes(tensorDataParts);

  // TensorDirectory: 64 B header + 128 B per descriptor.
  const descSize = 128;
  const descOff = 64;
  const tensorDirPayload = new Uint8Array(descOff + tensors.length * descSize);
  const tensorDirView = new DataView(tensorDirPayload.buffer);
  writeU32(tensorDirView, 0, tensors.length);
  writeU32(tensorDirView, 4, descOff);
  writeU32(tensorDirView, 8, descSize);
  writeU32(tensorDirView, 12, 33);
  tensors.forEach((t, i) => {
    const base = descOff + i * descSize;
    writeU32(tensorDirView, base, stringIndex.get(t.name) ?? 0);
    writeU32(tensorDirView, base + 4, t.name.length);
    writeU16(tensorDirView, base + 8, t.dtypeCode);
    writeU16(tensorDirView, base + 10, t.shape.length);
    t.shape.forEach((dim, r) => writeU32(tensorDirView, base + 16 + r * 4, dim));
    writeU64(tensorDirView, base + 48, tensorDataOffsets[i]);
    writeU64(tensorDirView, base + 56, t.data.length);
    if (t.scale) {
      const scaleOff = (t as DraftTensor & { scaleOff?: number }).scaleOff ?? 0;
      writeU64(tensorDirView, base + 64, scaleOff);
      writeU32(tensorDirView, base + 72, Math.floor(t.scale.length / 4));
      writeU32(tensorDirView, base + 76, 0);
      writeU64(tensorDirView, base + 80, U64_NONE);
      writeU32(tensorDirView, base + 88, t.groupSize ?? 0);
      writeU32(tensorDirView, base + 92, t.quantScheme ?? 0);
    } else {
      writeU64(tensorDirView, base + 64, U64_NONE);
      writeU32(tensorDirView, base + 72, 0);
      writeU32(tensorDirView, base + 76, 0);
      writeU64(tensorDirView, base + 80, U64_NONE);
      writeU32(tensorDirView, base + 88, 0);
      writeU32(tensorDirView, base + 92, 0);
    }
    writeU32(tensorDirView, base + 96, crc32c(t.data));
  });

  // -- Graph ---------------------------------------------------------------
  const graphNodes: Array<{ id: number; op: string; name: string }> = [
    { id: 0, op: 'input', name: 'input' },
    { id: 1, op: 'embed', name: 'embed.tokens' },
    { id: 2, op: 'rmsnorm', name: 'blk.0.attn_norm' },
    { id: 3, op: 'q_proj', name: 'blk.0.q_proj' },
    { id: 4, op: 'k_proj', name: 'blk.0.k_proj' },
    { id: 5, op: 'v_proj', name: 'blk.0.v_proj' },
    { id: 6, op: 'attention', name: 'blk.0.attention' },
    { id: 7, op: 'o_proj', name: 'blk.0.o_proj' },
    { id: 8, op: 'ffn_gate', name: 'blk.0.ffn_gate' },
    { id: 9, op: 'ffn_up', name: 'blk.0.ffn_up' },
    { id: 10, op: 'ffn_down', name: 'blk.0.ffn_down' },
    { id: 11, op: 'output', name: 'output' },
  ];
  const graphEdges: Array<[number, number]> = [
    [0, 1], [1, 2], [2, 3], [2, 4], [2, 5], [3, 6], [4, 6], [5, 6], [6, 7], [7, 8], [7, 9], [8, 10], [9, 10], [10, 11],
  ];
  const nodeRecSize = 48;
  const nodesPayload = new Uint8Array(graphNodes.length * nodeRecSize);
  const nodesView = new DataView(nodesPayload.buffer);
  graphNodes.forEach((n, i) => {
    const base = i * nodeRecSize;
    writeU32(nodesView, base, n.id);
    writeU32(nodesView, base + 4, stringIndex.get(n.op) ?? 0);
    writeU32(nodesView, base + 8, stringIndex.get(n.name) ?? 0);
  });
  const edgeRecSize = 16;
  const edgesPayload = new Uint8Array(graphEdges.length * edgeRecSize);
  const edgesView = new DataView(edgesPayload.buffer);
  graphEdges.forEach(([from, to], i) => {
    const base = i * edgeRecSize;
    writeU32(edgesView, base, from);
    writeU32(edgesView, base + 4, to);
    writeU32(edgesView, base + 8, 0);
    writeU32(edgesView, base + 12, 0);
  });

  // Attribute blobs: i32 num_heads=4, string name='q_proj', f32 scale_eps=1e-5.
  const attrBlobParts: Uint8Array[] = [];
  const pushAttrBlob = (b: Uint8Array): number => {
    const pad = (4 - (attrBlobParts.reduce((n, p) => n + p.length, 0) % 4)) % 4;
    let offset = 0;
    for (const p of attrBlobParts) offset += p.length;
    offset += pad;
    if (pad) attrBlobParts.push(new Uint8Array(pad));
    attrBlobParts.push(b);
    return offset;
  };
  const i32Blob = new Uint8Array(4);
  writeU32(new DataView(i32Blob.buffer), 0, 4);
  const numHeadsOff = pushAttrBlob(i32Blob);
  const nameStr = utf8Bytes('blk.0.q_proj');
  const nameAttrOff = pushAttrBlob(nameStr);
  const epsBlob = new Uint8Array(4);
  new DataView(epsBlob.buffer).setFloat32(0, 1e-5, true);
  const epsOff = pushAttrBlob(epsBlob);
  const attrDataPayload = concatBytes(attrBlobParts);

  const attrDrafts: Array<{ node: number; key: string; dtype: number; off: number; count: number }> = [
    { node: 3, key: 'num_heads', dtype: 1, off: numHeadsOff, count: 1 },
    { node: 3, key: 'name', dtype: 3, off: nameAttrOff, count: nameStr.length },
    { node: 6, key: 'scale_eps', dtype: 2, off: epsOff, count: 1 },
  ];
  const attrRecSize = 24;
  const attrsPayload = new Uint8Array(attrDrafts.length * attrRecSize);
  const attrsView = new DataView(attrsPayload.buffer);
  attrDrafts.forEach((a, i) => {
    const base = i * attrRecSize;
    writeU32(attrsView, base, a.node);
    writeU32(attrsView, base + 4, stringIndex.get(a.key) ?? 0);
    writeU32(attrsView, base + 8, a.dtype);
    writeU32(attrsView, base + 12, a.off);
    writeU32(attrsView, base + 16, a.count);
    writeU32(attrsView, base + 20, 0);
  });

  const graphMetaPayload = new Uint8Array(32);
  const gmView = new DataView(graphMetaPayload.buffer);
  writeU32(gmView, 0, graphNodes.length);
  writeU32(gmView, 4, graphEdges.length);
  writeU32(gmView, 8, attrDrafts.length);
  writeU32(gmView, 12, 1);
  writeU32(gmView, 16, 1);

  const drafts: DemoSectionDraft[] = [
    { id: 1, kind: 1, flags: 1, count: metaPairs.length, payload: metaPayload, alignment: 64 },
    { id: 2, kind: 2, flags: 1 | 2, count: 0, payload: stringsPayload, alignment: 64 },
    { id: 32, kind: 4, flags: 1, count: tensors.length, payload: tensorDirPayload, alignment: 64 },
    { id: 33, kind: 4, flags: 1 | 2, count: 0, payload: tensorDataPayload, alignment: 64 },
    { id: 48, kind: 5, flags: 1, count: 1, payload: graphMetaPayload, alignment: 64 },
    { id: 49, kind: 5, flags: 1, count: graphNodes.length, payload: nodesPayload, alignment: 64 },
    { id: 50, kind: 5, flags: 1, count: graphEdges.length, payload: edgesPayload, alignment: 64 },
    { id: 51, kind: 5, flags: 1, count: attrDrafts.length, payload: attrsPayload, alignment: 64 },
    { id: 52, kind: 5, flags: 1 | 2, count: 0, payload: attrDataPayload, alignment: 64 },
  ];

  // -- File assembly -------------------------------------------------------
  const sectionCount = drafts.length;
  const directoryOffset = 128;
  const directorySize = sectionCount * 64;
  const firstSectionOffset = align64(directoryOffset + directorySize);
  let cursor = firstSectionOffset;
  const offsets: number[] = [];
  for (const d of drafts) {
    const align = Math.max(64, d.alignment);
    cursor = Math.ceil(cursor / align) * align;
    offsets.push(cursor);
    cursor += d.payload.length;
  }
  const footerOffset = align64(cursor);
  const fileSize = footerOffset + 64;
  const file = new Uint8Array(fileSize);
  const fv = new DataView(file.buffer);
  const enc = utf8Bytes('QWBIN2\0\0');
  file.set(enc, 0);
  writeU16(fv, 8, 2);
  writeU16(fv, 10, 0);
  writeU32(fv, 12, 128);
  writeU32(fv, 16, sectionCount);
  writeU32(fv, 20, 0x0f);
  writeU32(fv, 24, 1);
  writeU32(fv, 28, 0); // header crc placeholder
  writeU64(fv, 32, directoryOffset);
  writeU64(fv, 40, directorySize);
  writeU64(fv, 56, fileSize);
  writeU64(fv, 64, footerOffset);
  writeU64(fv, 72, now);
  writeU64(fv, 80, 0b11111); // meta|strings|tensors|graph|index-ish informational bits
  writeU64(fv, 88, firstSectionOffset);

  // Directory entries + payload copy.
  drafts.forEach((d, i) => {
    const base = directoryOffset + i * 64;
    writeU32(fv, base, d.id);
    writeU16(fv, base + 4, d.kind);
    writeU16(fv, base + 6, d.flags);
    writeU64(fv, base + 8, offsets[i]);
    writeU64(fv, base + 16, d.payload.length);
    writeU64(fv, base + 24, d.count);
    writeU32(fv, base + 32, crc32c(d.payload));
    writeU32(fv, base + 36, crc32(d.payload));
    writeU32(fv, base + 40, d.alignment);
    writeU32(fv, base + 44, 1);
    writeU64(fv, base + 48, 0);
    writeU64(fv, base + 56, 0);
    file.set(d.payload, offsets[i]);
  });
  writeU32(fv, 48, crc32c(file, directoryOffset, directoryOffset + directorySize));

  // Header CRC with field zeroed.
  const headerForCrc = file.slice(0, 128);
  const headerCrc = crc32c(headerForCrc);
  writeU32(fv, 28, headerCrc);

  // Footer.
  const fcur = footerOffset;
  file.set(utf8Bytes('QWFTR2\0\0'), fcur);
  writeU32(fv, fcur + 8, 64);
  writeU32(fv, fcur + 12, 1);
  writeU64(fv, fcur + 16, directoryOffset);
  writeU64(fv, fcur + 24, directorySize);
  writeU32(fv, fcur + 32, crc32c(file, directoryOffset, directoryOffset + directorySize));
  writeU32(fv, fcur + 36, 0);
  writeU64(fv, fcur + 40, fileSize);
  writeU32(fv, fcur + 48, crc32c(file, 0, footerOffset));
  writeU32(fv, fcur + 52, 0);
  file.set(utf8Bytes('QEND2\0\0\0'), fcur + 56);
  const footerForCrc = file.slice(fcur, fcur + 64);
  writeU32(fv, fcur + 36, crc32c(footerForCrc));
  return file;
}

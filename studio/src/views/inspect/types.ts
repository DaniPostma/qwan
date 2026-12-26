/**
 * QWAN Studio — qbin inspector types.
 *
 * Pure data contracts emitted by the qbin v2 parser (`qbin_model.ts`) and
 * consumed by the section/tensor/graph inspector components.
 */

export type CrcStatus = 'ok' | 'mismatch' | 'deferred' | 'unchecked';

export type QbinDtype =
  | 'f32'
  | 'f16'
  | 'bf16'
  | 'i8'
  | 'u8'
  | 'i4'
  | 'u4'
  | 'ternary'
  | 'i32'
  | 'u32'
  | 'unknown';

/** Numeric dtype codes as encoded in TensorDesc.dtype (v2.0 working mapping). */
export const DTYPE_CODE_TO_NAME: Readonly<Record<number, QbinDtype>> = {
  1: 'f32',
  2: 'f16',
  3: 'bf16',
  4: 'i8',
  5: 'u8',
  6: 'i4',
  7: 'u4',
  8: 'ternary',
  9: 'i32',
  10: 'u32',
};

export const DTYPE_NAMES_TO_CODE: Readonly<Record<QbinDtype, number>> = {
  f32: 1,
  f16: 2,
  bf16: 3,
  i8: 4,
  u8: 5,
  i4: 6,
  u4: 7,
  ternary: 8,
  i32: 9,
  u32: 10,
  unknown: 0,
};

export function dtypeName(code: number): QbinDtype {
  return DTYPE_CODE_TO_NAME[code] ?? 'unknown';
}

export function dtypeBytes(dtype: QbinDtype): number {
  switch (dtype) {
    case 'f32':
    case 'i32':
    case 'u32':
      return 4;
    case 'f16':
    case 'bf16':
      return 2;
    case 'i8':
    case 'u8':
      return 1;
    case 'i4':
    case 'u4':
      return 0.5;
    case 'ternary':
      return 0.25;
    default:
      return 0;
  }
}

export type SectionKindGroup =
  | 'Metadata'
  | 'Strings'
  | 'Tokenizer'
  | 'Tensors'
  | 'Graph'
  | 'Index'
  | 'Patterns'
  | 'Symbols'
  | 'Unknown';

export const SECTION_KIND_LABELS: Readonly<Record<number, SectionKindGroup>> = {
  1: 'Metadata',
  2: 'Strings',
  3: 'Tokenizer',
  4: 'Tensors',
  5: 'Graph',
  6: 'Index',
  7: 'Patterns',
  8: 'Symbols',
};

/** Resolved metadata for a known section ID. */
export interface SectionIdInfo {
  name: string;
  kind: number;
  group: SectionKindGroup;
  /** Human description of the payload. */
  description: string;
}

export const SECTION_ID_TABLE: Readonly<Record<number, SectionIdInfo>> = {
  1: { name: 'Meta', kind: 1, group: 'Metadata', description: 'MetaRec[] key/value records' },
  2: { name: 'Strings', kind: 2, group: 'Strings', description: 'StringPoolHeader + entries + UTF-8 data' },
  16: { name: 'TokenizerConfig', kind: 3, group: 'Tokenizer', description: 'TokenizerConfig (64 B)' },
  17: { name: 'TokenizerVocab', kind: 3, group: 'Tokenizer', description: 'TokenizerVocabRec[]' },
  18: { name: 'TokenizerMerges', kind: 3, group: 'Tokenizer', description: 'TokenizerMergeRec[]' },
  19: { name: 'TokenizerScores', kind: 3, group: 'Tokenizer', description: 'TokenizerScoreRec[]' },
  32: { name: 'TensorDirectory', kind: 4, group: 'Tensors', description: 'TensorDirHeader + TensorDesc[]' },
  33: { name: 'TensorData', kind: 4, group: 'Tensors', description: 'Packed tensor payloads' },
  48: { name: 'GraphMeta', kind: 5, group: 'Graph', description: 'GraphMeta (32 B)' },
  49: { name: 'GraphNodes', kind: 5, group: 'Graph', description: 'GraphNode[]' },
  50: { name: 'GraphEdges', kind: 5, group: 'Graph', description: 'GraphEdge[]' },
  51: { name: 'GraphAttrs', kind: 5, group: 'Graph', description: 'GraphAttrRec[]' },
  52: { name: 'GraphAttrData', kind: 5, group: 'Graph', description: 'Attribute array blob' },
  64: { name: 'IndexConfig', kind: 6, group: 'Index', description: 'IndexConfig (64 B)' },
  65: { name: 'IndexDocs', kind: 6, group: 'Index', description: 'DocRec[]' },
  66: { name: 'IndexDocContent', kind: 6, group: 'Index', description: 'Concatenated document bytes' },
  67: { name: 'IndexTerms', kind: 6, group: 'Index', description: 'TermRec[]' },
  68: { name: 'IndexPostings', kind: 6, group: 'Index', description: 'Block-encoded posting lists' },
  69: { name: 'IndexSkip', kind: 6, group: 'Index', description: 'SkipRec[]' },
  70: { name: 'IndexDocMap', kind: 6, group: 'Index', description: 'DocIdMapHeader + DocIdEntry[]' },
  80: { name: 'PatternTable', kind: 7, group: 'Patterns', description: 'PatternTableHeader + PatternRec[]' },
  82: { name: 'Aliases', kind: 7, group: 'Patterns', description: 'AliasRec[]' },
  83: { name: 'Pins', kind: 7, group: 'Patterns', description: 'Pins[]' },
  84: { name: 'Cues', kind: 7, group: 'Patterns', description: 'CueRec[]' },
  96: { name: 'Symbols', kind: 8, group: 'Symbols', description: 'SymbolRec[]' },
  97: { name: 'SymbolEdgeOff', kind: 8, group: 'Symbols', description: 'u32[sym_count+1]' },
  98: { name: 'SymbolEdges', kind: 8, group: 'Symbols', description: 'SymbolEdgeRec[]' },
  99: { name: 'Rules', kind: 8, group: 'Symbols', description: 'RuleRec[]' },
  100: { name: 'RuleConds', kind: 8, group: 'Symbols', description: 'u32[]' },
  101: { name: 'EvidenceLinks', kind: 8, group: 'Symbols', description: 'EvidenceLinkRec[]' },
  102: { name: 'TypeSchema', kind: 8, group: 'Symbols', description: 'TypeSchemaRec[]' },
  103: { name: 'IntentSeeds', kind: 8, group: 'Symbols', description: 'IntentSeedRec[]' },
};

export function sectionIdInfo(id: number): SectionIdInfo {
  return (
    SECTION_ID_TABLE[id] ?? {
      name: `Unknown-${id}`,
      kind: 0,
      group: 'Unknown',
      description: id >= 256 ? 'Experimental extension section' : 'Reserved / unrecognized section ID',
    }
  );
}

/** One validated section directory entry plus checksum verification state. */
export interface QbinSectionInfo {
  id: number;
  kind: number;
  kindLabel: SectionKindGroup;
  kindName: string;
  name: string;
  description: string;
  offset: number;
  size: number;
  count: number;
  crc32c: number;
  crc32: number;
  /** Recomputed payload CRCs (null when deferred due to size). */
  computedCrc32c: number | null;
  computedCrc32: number | null;
  crcStatus: CrcStatus;
  payloadVersion: number;
  alignment: number;
  flags: number;
  required: boolean;
  blob: boolean;
  compressed: boolean;
  offsetAligned: boolean;
  boundsOk: boolean;
  errors: string[];
}

/** Parsed string pool entry. */
export interface StringPoolEntryInfo {
  index: number;
  offset: number;
  length: number;
  text: string;
  hash32: number;
  hashOk: boolean | null;
}

export interface TensorInfo {
  index: number;
  name: string;
  dtype: QbinDtype;
  dtypeCode: number;
  rank: number;
  shape: number[];
  /** Absolute file offset of element payload (0 if unknown). */
  dataOffset: number;
  /** Byte size of element payload. */
  dataSize: number;
  /** Absolute file offset of scale array, if present. */
  scaleOffset: number | null;
  scaleCount: number;
  /** Absolute file offset of zero-point array, if present. */
  zeroPointOffset: number | null;
  zeroPointCount: number;
  /** Quantization group size (elements per scale), 0 if unquantized. */
  groupSize: number;
  quantScheme: string;
  elementCount: number;
  storedDataCrc32c: number | null;
  computedDataCrc32c: number | null;
  dataCrcOk: boolean | null;
  /** Guard: whether payload lies inside TensorData bounds. */
  boundsOk: boolean;
}

export interface HistogramData {
  bins: number[];
  minEdge: number;
  maxEdge: number;
  overflows: number;
}

export interface TensorStats {
  /** Number of elements inspected. */
  count: number;
  finiteCount: number;
  min: number;
  max: number;
  mean: number;
  stdDev: number;
  /** Root mean square (sqrt(mean(x^2))). */
  rms: number;
  /** Sum of squares. */
  sumSquares: number;
  sum: number;
  zeros: number;
  nanCount: number;
  infCount: number;
  histogram: HistogramData;
  /** First few dequantized / raw float samples for preview. */
  samples: number[];
  /** True when stats came from real f32 payload (not synthetic metadata). */
  fromPayload: boolean;
}

export interface TensorSample {
  index: number;
  raw: number;
  dequantized: number;
}

export interface GraphNodeInfo {
  index: number;
  id: number;
  name: string;
  op: string;
  inputs: number[];
  outputs: number[];
  attrKeys: string[];
}

export interface GraphEdgeInfo {
  index: number;
  from: number;
  to: number;
  fromPort: number;
  toPort: number;
  label: string;
}

export interface GraphAttrInfo {
  index: number;
  node: number;
  nodeName: string;
  key: string;
  dtype: string;
  count: number;
  valueText: string;
}

export interface GraphInspectInfo {
  present: boolean;
  nodes: GraphNodeInfo[];
  edges: GraphEdgeInfo[];
  attrs: GraphAttrInfo[];
  opCounts: Array<{ op: string; count: number }>;
  topoOrder: number[];
  topoValid: boolean;
  cycleNodes: number[];
  inputs: number[];
  outputs: number[];
  meta: {
    nodeCount: number;
    edgeCount: number;
    attrCount: number;
    inputCount: number;
    outputCount: number;
  };
  warnings: string[];
}

export interface QbinMetaEntry {
  index: number;
  key: string;
  value: string;
  source: string;
}

export interface QbinFooterInfo {
  present: boolean;
  magic: string;
  magicOk: boolean;
  footerSize: number;
  checksumAlg: number;
  directoryOffset: number;
  directorySize: number;
  directoryCrc32c: number;
  footerCrc32c: number;
  footerCrcOk: boolean;
  fileSize: number;
  fileCrc32c: number;
  computedFileCrc32c: number | null;
  fileCrcOk: boolean | null;
  endMagicOk: boolean;
  endMagic: string;
  errors: string[];
}

export interface QbinHeaderInfo {
  magic: string;
  magicOk: boolean;
  versionMajor: number;
  versionMinor: number;
  headerSize: number;
  sectionCount: number;
  flags: number;
  checksumAlg: number;
  headerCrc32c: number;
  computedHeaderCrc32c: number | null;
  headerCrcOk: boolean | null;
  directoryOffset: number;
  directorySize: number;
  directoryCrc32c: number;
  computedDirectoryCrc32c: number | null;
  directoryCrcOk: boolean | null;
  fileSize: number;
  footerOffset: number;
  createdUnix: number;
  featureBits: number;
  firstSectionOffset: number;
}

export interface QbinBankInfo {
  fileName: string;
  byteLength: number;
  valid: boolean;
  header: QbinHeaderInfo | null;
  footer: QbinFooterInfo | null;
  sections: QbinSectionInfo[];
  tensors: TensorInfo[];
  graph: GraphInspectInfo;
  strings: StringPoolEntryInfo[];
  metadata: QbinMetaEntry[];
  errors: string[];
  warnings: string[];
  crcSummary: { ok: number; mismatch: number; deferred: number; unchecked: number };
  /** Backing bytes (kept for hex preview / tensor sampling). */
  bytes: Uint8Array;
  /** Byte range of the TensorData payload, when present. */
  tensorDataRange: { offset: number; size: number } | null;
  /** Peak alignment across sections. */
  maxAlignment: number;
  /** Total payload bytes / file size. */
  payloadBytes: number;
}

export const EMPTY_GRAPH: GraphInspectInfo = {
  present: false,
  nodes: [],
  edges: [],
  attrs: [],
  opCounts: [],
  topoOrder: [],
  topoValid: true,
  cycleNodes: [],
  inputs: [],
  outputs: [],
  meta: { nodeCount: 0, edgeCount: 0, attrCount: 0, inputCount: 0, outputCount: 0 },
  warnings: [],
};

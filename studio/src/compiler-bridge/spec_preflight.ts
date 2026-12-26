/**
 * Lightweight client-side preflight checks for the QWAN model spec language.
 *
 * This is NOT the compiler frontend. It is a fast, dependency-free sanity
 * checker used by the studio editor and by the in-process preview transport to
 * catch structural mistakes before a native compile job is dispatched:
 *
 *  - `version` directive presence and format
 *  - known model / tensor / graph / train blocks and other declarations
 *  - balanced (), [], {} delimiters and strings / block comments
 *  - duplicate declared names
 *  - obvious unresolved references (`ref(x)`, `@x`, `input = a`,
 *    `uses = [a, b]`, `a -> b`, ...)
 *
 * Checks are intentionally conservative: unrecognized constructs produce
 * warnings (never false hard errors) so the authoritative native frontend
 * remains the final word.
 */

import type { Diagnostic, DiagnosticSeverity } from './protocol.js';

export interface PreflightOptions {
  /** Logical source file name attached to diagnostics. */
  file?: string;
}

export interface SymbolDeclaration {
  name: string;
  kind: string;
  line: number;
  column: number;
}

export interface ReferenceUse {
  name: string;
  line: number;
  column: number;
  form: string;
  resolved: boolean;
}

export interface PreflightSummary {
  version: string | null;
  blockCounts: Record<string, number>;
  hasModel: boolean;
  hasTensors: boolean;
  hasGraph: boolean;
  hasTrain: boolean;
  symbols: SymbolDeclaration[];
  references: ReferenceUse[];
  unresolvedReferences: string[];
  lineCount: number;
  byteLength: number;
}

export interface PreflightResult {
  ok: boolean;
  diagnostics: Diagnostic[];
  summary: PreflightSummary;
}

const KNOWN_TOP_HEADS = new Set([
  'version',
  'model',
  'tensor',
  'graph',
  'train',
  'block',
  'op',
  'layer',
  'param',
  'node',
  'edge',
  'pattern',
  'alias',
  'pin',
  'cue',
  'symbol',
  'rule',
  'tokenizer',
  'index',
  'dataset',
  'include',
  'import',
  'let',
  'def',
  'input',
  'output',
  'use',
]);

const DECL_HEADS = new Set([
  'model',
  'tensor',
  'graph',
  'train',
  'node',
  'param',
  'pattern',
  'symbol',
  'rule',
  'input',
  'output',
  'let',
  'def',
]);

const TRACKED_HEADS = ['model', 'tensor', 'graph', 'train', 'pattern', 'tokenizer', 'index', 'node', 'param', 'rule', 'symbol'];

const REF_KEYS = new Set([
  'input',
  'inputs',
  'source',
  'src',
  'from',
  'to',
  'uses',
  'use',
  'tensor',
  'tensors',
  'weight',
  'weights',
  'bias',
  'biases',
  'ref',
  'refs',
  'left',
  'right',
  'operand',
  'operands',
  'out',
  'output',
  'outputs',
  'parent',
  'parents',
  'children',
  'reads',
  'depends',
  'depends_on',
]);

const BUILTINS = new Set([
  'true',
  'false',
  'null',
  'none',
  'nil',
  'auto',
  'self',
  'this',
  'default',
  'all',
  'any',
  'void',
  'nan',
  'inf',
  'fp32',
  'fp16',
  'bf16',
  'int8',
  'int4',
  'relu',
  'gelu',
  'silu',
  'softmax',
  'sigmoid',
  'tanh',
  'matmul',
  'add',
  'sub',
  'mul',
  'div',
  'concat',
  'reshape',
  'transpose',
  'norm',
  'layernorm',
  'rmsnorm',
  'embedding',
  'attention',
  'ffn',
  'linear',
  'mean',
  'sum',
  'max',
]);

type TokenKind = 'ident' | 'number' | 'string' | 'punct' | 'newline' | 'eof';

interface Token {
  kind: TokenKind;
  value: string;
  line: number;
  column: number;
}

interface RawDiagnostic {
  severity: DiagnosticSeverity;
  code: string;
  message: string;
  line?: number;
  column?: number;
}

class Scanner {
  readonly tokens: Token[] = [];
  readonly diagnostics: RawDiagnostic[] = [];
  private index = 0;
  private line = 1;
  private column = 1;
  private readonly source: string;

  constructor(source: string) {
    this.source = source;
  }

  scan(): void {
    const src = this.source;
    while (this.index < src.length) {
      const ch = src[this.index];
      if (ch === '\r') {
        this.index += 1;
        if (src[this.index] === '\n') this.index += 1;
        this.advanceLine();
        this.push('newline', '\n', this.line - 1, 1);
        continue;
      }
      if (ch === '\n') {
        this.index += 1;
        this.advanceLine();
        this.push('newline', '\n', this.line - 1, 1);
        continue;
      }
      if (ch === ' ' || ch === '\t' || ch === '\f' || ch === '\v') {
        this.index += 1;
        this.column += 1;
        continue;
      }
      if (ch === '#' || (ch === '/' && src[this.index + 1] === '/')) {
        while (this.index < src.length && src[this.index] !== '\n' && src[this.index] !== '\r') {
          this.index += 1;
          this.column += 1;
        }
        continue;
      }
      if (ch === '/' && src[this.index + 1] === '*') {
        const startLine = this.line;
        const startColumn = this.column;
        this.index += 2;
        this.column += 2;
        let closed = false;
        while (this.index < src.length) {
          if (src[this.index] === '*' && src[this.index + 1] === '/') {
            this.index += 2;
            this.column += 2;
            closed = true;
            break;
          }
          if (src[this.index] === '\r') {
            this.index += 1;
            if (src[this.index] === '\n') this.index += 1;
            this.advanceLine();
          } else if (src[this.index] === '\n') {
            this.index += 1;
            this.advanceLine();
          } else {
            this.index += 1;
            this.column += 1;
          }
        }
        if (!closed) {
          this.report('error', 'SPEC003', 'Unterminated block comment.', startLine, startColumn);
        }
        continue;
      }
      if (ch === '"' || ch === "'") {
        this.scanString(ch);
        continue;
      }
      if (/[A-Za-z_]/.test(ch)) {
        const startLine = this.line;
        const startColumn = this.column;
        let value = '';
        while (this.index < src.length) {
          const c = src[this.index];
          if (/[A-Za-z0-9_.]/.test(c)) {
            value += c;
            this.index += 1;
            this.column += 1;
          } else if (c === '-' && /[A-Za-z0-9_]/.test(src[this.index + 1] ?? '')) {
            // Allow hyphenated identifiers (e.g. node ids) without eating `->`.
            value += c;
            this.index += 1;
            this.column += 1;
          } else {
            break;
          }
        }
        this.push('ident', value, startLine, startColumn);
        continue;
      }
      if (/[0-9]/.test(ch)) {
        this.scanNumber();
        continue;
      }
      if (ch === '-' && src[this.index + 1] === '>') {
        this.push('punct', '->', this.line, this.column);
        this.index += 2;
        this.column += 2;
        continue;
      }
      if (ch === '<' && src[this.index + 1] === '-') {
        this.push('punct', '<-', this.line, this.column);
        this.index += 2;
        this.column += 2;
        continue;
      }
      if (ch === '=' && src[this.index + 1] === '>') {
        this.push('punct', '=>', this.line, this.column);
        this.index += 2;
        this.column += 2;
        continue;
      }
      this.push('punct', ch, this.line, this.column);
      this.index += 1;
      this.column += 1;
    }
    this.push('eof', '', this.line, this.column);
  }

  private scanString(quote: string): void {
    const startLine = this.line;
    const startColumn = this.column;
    this.index += 1;
    this.column += 1;
    let value = '';
    let closed = false;
    while (this.index < this.source.length) {
      const ch = this.source[this.index];
      if (ch === '\n' || ch === '\r') break;
      if (ch === '\\') {
        const escaped = this.source[this.index + 1];
        if (escaped !== undefined) {
          value += escaped;
          this.index += 2;
          this.column += 2;
          continue;
        }
        break;
      }
      if (ch === quote) {
        this.index += 1;
        this.column += 1;
        closed = true;
        break;
      }
      value += ch;
      this.index += 1;
      this.column += 1;
    }
    if (!closed) {
      this.report('error', 'SPEC003', 'Unterminated string literal.', startLine, startColumn);
    }
    this.push('string', value, startLine, startColumn);
  }

  private scanNumber(): void {
    const startLine = this.line;
    const startColumn = this.column;
    const src = this.source;
    let value = '';
    if (src[this.index] === '0' && (src[this.index + 1] === 'x' || src[this.index + 1] === 'X')) {
      value += src[this.index] + src[this.index + 1];
      this.index += 2;
      this.column += 2;
      while (this.index < src.length && /[0-9a-fA-F_]/.test(src[this.index])) {
        value += src[this.index];
        this.index += 1;
        this.column += 1;
      }
      this.push('number', value, startLine, startColumn);
      return;
    }
    while (this.index < src.length && /[0-9_]/.test(src[this.index])) {
      value += src[this.index];
      this.index += 1;
      this.column += 1;
    }
    if (src[this.index] === '.' && /[0-9]/.test(src[this.index + 1] ?? '')) {
      value += '.';
      this.index += 1;
      this.column += 1;
      while (this.index < src.length && /[0-9_]/.test(src[this.index])) {
        value += src[this.index];
        this.index += 1;
        this.column += 1;
      }
    }
    if (src[this.index] === 'e' || src[this.index] === 'E') {
      value += src[this.index];
      this.index += 1;
      this.column += 1;
      if (src[this.index] === '+' || src[this.index] === '-') {
        value += src[this.index];
        this.index += 1;
        this.column += 1;
      }
      while (this.index < src.length && /[0-9]/.test(src[this.index])) {
        value += src[this.index];
        this.index += 1;
        this.column += 1;
      }
    }
    this.push('number', value, startLine, startColumn);
  }

  private advanceLine(): void {
    this.line += 1;
    this.column = 1;
  }

  private push(kind: TokenKind, value: string, line: number, column: number): void {
    this.tokens.push({ kind, value, line, column });
  }

  private report(severity: DiagnosticSeverity, code: string, message: string, line?: number, column?: number): void {
    this.diagnostics.push({ severity, code, message, line, column });
  }
}

function tokenIs(token: Token | undefined, kind: TokenKind, value?: string): boolean {
  if (!token) return false;
  if (token.kind !== kind) return false;
  return value === undefined || token.value === value;
}

function hasDeclarationName(tokens: Token[], startIndex: number): boolean {
  const head = tokens[startIndex];
  const next = tokens[startIndex + 1];
  if (!head || head.kind !== 'ident' || !DECL_HEADS.has(head.value.toLowerCase())) return false;
  if (!tokenIs(next, 'ident')) return false;
  const after = tokens[startIndex + 2];
  if (tokenIs(after, 'punct', '=')) return false;
  return true;
}

function formatVersion(raw: string): string {
  return raw.replace(/^v/i, '');
}

function parseVersion(raw: string): { valid: boolean; major: number | null; normalized: string } {
  const normalized = formatVersion(raw);
  if (!/^\d+(\.\d+){0,3}$/.test(normalized)) {
    return { valid: false, major: null, normalized };
  }
  const major = Number.parseInt(normalized.split('.')[0], 10);
  return { valid: true, major, normalized };
}

/**
 * Run the lightweight preflight validator against a model spec source.
 * Pure and deterministic: same source always yields the same diagnostics.
 */
export function preflightSpec(source: string, options: PreflightOptions = {}): PreflightResult {
  const file = options.file ?? 'model.qspec';
  const scanner = new Scanner(source);
  scanner.scan();
  const tokens = scanner.tokens;
  const raw: RawDiagnostic[] = [...scanner.diagnostics];

  const lineCount = source.length === 0 ? 0 : source.split(/\r\n|\r|\n/).length;

  const empty = tokens.every((token) => token.kind === 'eof' || token.kind === 'newline' || (token.kind === 'punct' && token.value === ';'));
  if (empty) {
    raw.push({
      severity: 'error',
      code: 'SPEC050',
      message: 'Model spec is empty. Add a `version` directive and a `model` block.',
      line: 1,
      column: 1,
    });
    return finalize(raw, file, {
      version: null,
      blockCounts: {},
      hasModel: false,
      hasTensors: false,
      hasGraph: false,
      hasTrain: false,
      symbols: [],
      references: [],
      unresolvedReferences: [],
      lineCount,
      byteLength: source.length,
    });
  }

  // --- Delimiter balance pass ---------------------------------------------
  const delimStack: Array<{ char: string; line: number; column: number }> = [];
  const matching: Record<string, string> = { '}': '{', ')': '(', ']': '[' };
  for (const token of tokens) {
    if (token.kind !== 'punct') continue;
    if (token.value === '{' || token.value === '(' || token.value === '[') {
      delimStack.push({ char: token.value, line: token.line, column: token.column });
    } else if (token.value === '}' || token.value === ')' || token.value === ']') {
      const expected = matching[token.value];
      const top = delimStack[delimStack.length - 1];
      if (!top) {
        raw.push({
          severity: 'error',
          code: 'SPEC040',
          message: `Unexpected closing delimiter '${token.value}'.`,
          line: token.line,
          column: token.column,
        });
      } else if (top.char !== expected) {
        raw.push({
          severity: 'error',
          code: 'SPEC040',
          message: `Mismatched delimiter: expected '${top.char === '{' ? '}' : top.char === '(' ? ')' : ']'}' to close '${top.char}' opened at line ${top.line}, column ${top.column}, found '${token.value}'.`,
          line: token.line,
          column: token.column,
        });
        delimStack.pop();
      } else {
        delimStack.pop();
      }
    }
  }
  for (const open of delimStack) {
    raw.push({
      severity: 'error',
      code: 'SPEC041',
      message: `Unclosed delimiter '${open.char}' (opened at line ${open.line}, column ${open.column}).`,
      line: open.line,
      column: open.column,
    });
  }

  // --- Statement / block walk ---------------------------------------------
  const versionState = { value: null as string | null, seen: false };
  const blockCounts: Record<string, number> = {};
  const symbols = new Map<string, SymbolDeclaration>();
  const symbolList: SymbolDeclaration[] = [];
  let index = 0;

  const skipSeparators = (): void => {
    while (index < tokens.length) {
      const t = tokens[index];
      if (t.kind === 'newline' || t.kind === 'eof' || (t.kind === 'punct' && t.value === ';')) {
        index += 1;
      } else {
        break;
      }
    }
  };

  const recordBlockCount = (head: string): void => {
    if (TRACKED_HEADS.includes(head)) {
      blockCounts[head] = (blockCounts[head] ?? 0) + 1;
    }
  };

  const declareSymbol = (name: string, kind: string, token: Token): void => {
    const existing = symbols.get(name);
    if (existing) {
      raw.push({
        severity: 'error',
        code: 'SPEC020',
        message: `Duplicate name '${name}' declared as ${kind}; it was already declared as ${existing.kind} at line ${existing.line}, column ${existing.column}.`,
        line: token.line,
        column: token.column,
      });
      return;
    }
    const decl: SymbolDeclaration = { name, kind, line: token.line, column: token.column };
    symbols.set(name, decl);
    symbolList.push(decl);
  };

  const processStatement = (stmt: Token[], context: string[], sawBrace: boolean): void => {
    if (stmt.length === 0) return;
    const headToken = stmt[0];
    if (headToken.kind !== 'ident') return; // attribute-style line, e.g. dim = 128
    const head = headToken.value.toLowerCase();
    const topLevel = context.length === 0;
    recordBlockCount(head);
    if (head === 'version' && topLevel) {
      if (versionState.seen) {
        raw.push({
          severity: 'warning',
          code: 'SPEC021',
          message: 'Duplicate `version` directive; the first version wins.',
          line: headToken.line,
          column: headToken.column,
        });
      } else {
        const valueToken = stmt[1];
        if (!valueToken || (valueToken.kind !== 'number' && valueToken.kind !== 'string')) {
          raw.push({
            severity: 'error',
            code: 'SPEC002',
            message: '`version` directive requires a version value, e.g. `version 1`.',
            line: headToken.line,
            column: headToken.column,
          });
          versionState.seen = true;
          versionState.value = '';
        } else {
          versionState.seen = true;
          const parsed = parseVersion(valueToken.value);
          versionState.value = parsed.normalized;
          if (!parsed.valid) {
            raw.push({
              severity: 'error',
              code: 'SPEC002',
              message: `Malformed version '${valueToken.value}'. Expected a numeric version such as 1 or 1.0.`,
              line: valueToken.line,
              column: valueToken.column,
            });
          } else if (parsed.major !== 1 && parsed.major !== 2) {
            raw.push({
              severity: 'warning',
              code: 'SPEC002',
              message: `Spec version '${parsed.normalized}' is outside the preview validator's known range (1.x or 2.x).`,
              line: valueToken.line,
              column: valueToken.column,
            });
          }
        }
      }
      return;
    }
    if (topLevel && !KNOWN_TOP_HEADS.has(head)) {
      raw.push({
        severity: 'warning',
        code: 'SPEC010',
        message: `Unknown top-level directive '${headToken.value}'.`,
        line: headToken.line,
        column: headToken.column,
      });
    }
    if (DECL_HEADS.has(head) && hasDeclarationName(stmt, 0)) {
      const nameToken = stmt[1];
      declareSymbol(nameToken.value, head, nameToken);
    } else if (topLevel && sawBrace && (head === 'op' || head === 'layer' || head === 'block')) {
      // Generic blocks are tracked but do not require unique names.
    }
  };

  const parseOneStatement = (context: string[], topLevel: boolean): void => {
    const stmt: Token[] = [];
    let parenDepth = 0;
    let sawBrace = false;
    while (index < tokens.length) {
      const t = tokens[index];
      if (t.kind === 'eof') break;
      if (t.kind === 'newline') {
        index += 1;
        if (parenDepth === 0) break;
        continue;
      }
      if (t.kind === 'punct' && t.value === ';' && parenDepth === 0) {
        index += 1;
        break;
      }
      if (t.kind === 'punct' && t.value === '{' && parenDepth === 0) {
        index += 1;
        sawBrace = true;
        break;
      }
      if (t.kind === 'punct' && t.value === '}' && parenDepth === 0) {
        if (topLevel) {
          index += 1; // stray close; already reported by delimiter pass
          break;
        }
        break; // enclosing block loop consumes it
      }
      if (t.kind === 'punct' && (t.value === '(' || t.value === '[')) parenDepth += 1;
      if (t.kind === 'punct' && (t.value === ')' || t.value === ']')) parenDepth = Math.max(0, parenDepth - 1);
      stmt.push(t);
      index += 1;
    }
    processStatement(stmt, context, sawBrace);
    if (sawBrace) {
      const head = stmt.length > 0 && stmt[0].kind === 'ident' ? stmt[0].value : '';
      parseBlockBody(head ? [...context, head] : context, false);
    }
  };

  const parseBlockBody = (context: string[], topLevel: boolean): void => {
    while (index < tokens.length) {
      skipSeparators();
      const t = tokens[index];
      if (!t || t.kind === 'eof') return;
      if (t.kind === 'punct' && t.value === '}') {
        index += 1;
        if (topLevel) continue;
        return;
      }
      parseOneStatement(context, topLevel);
    }
  };

  parseBlockBody([], true);

  if (!versionState.seen) {
    raw.push({
      severity: 'error',
      code: 'SPEC001',
      message: 'Missing `version` directive at the top of the spec.',
      line: 1,
      column: 1,
    });
  }
  if (!(blockCounts.model > 0)) {
    raw.push({
      severity: 'warning',
      code: 'SPEC011',
      message: 'No `model` block declared in the spec.',
      line: 1,
      column: 1,
    });
  }
  if (!(blockCounts.tensor > 0)) {
    raw.push({
      severity: 'warning',
      code: 'SPEC012',
      message: 'No `tensor` declaration found in the spec.',
      line: 1,
      column: 1,
    });
  }
  if (!(blockCounts.graph > 0)) {
    raw.push({
      severity: 'info',
      code: 'SPEC013',
      message: 'No `graph` block declared; the manifest will contain only core tensor sections.',
      line: 1,
      column: 1,
    });
  }
  if (!(blockCounts.train > 0)) {
    raw.push({
      severity: 'info',
      code: 'SPEC014',
      message: 'No `train` block declared.',
      line: 1,
      column: 1,
    });
  }

  // --- Reference pass ------------------------------------------------------
  // Find statement-start token indexes (after newline, ;, {, }) so declaration
  // heads such as `tensor x` are not mistaken for reference keys.
  const isStatementStart: boolean[] = new Array(tokens.length).fill(false);
  let atStart = true;
  for (let i = 0; i < tokens.length; i += 1) {
    const t = tokens[i];
    if (t.kind === 'newline' || (t.kind === 'punct' && (t.value === ';' || t.value === '{' || t.value === '}'))) {
      atStart = true;
      continue;
    }
    if (t.kind === 'eof') {
      atStart = false;
      continue;
    }
    if (atStart) {
      isStatementStart[i] = true;
      atStart = false;
    }
  }

  const references: ReferenceUse[] = [];
  const isResolvedReference = (name: string): boolean => {
    if (symbols.has(name)) return true;
    // Qualified references such as `nodeId.port` resolve via their owner.
    const dot = name.indexOf('.');
    if (dot > 0 && symbols.has(name.slice(0, dot))) return true;
    return false;
  };
  const addReference = (token: Token, form: string): void => {
    const lower = token.value.toLowerCase();
    if (BUILTINS.has(lower)) return;
    // Numeric-looking identifiers are values, never references.
    if (/^\d/.test(token.value)) return;
    references.push({
      name: token.value,
      line: token.line,
      column: token.column,
      form,
      resolved: isResolvedReference(token.value),
    });
  };

  const nextNonNewline = (start: number): number => {
    let i = start;
    while (i < tokens.length && tokens[i].kind === 'newline') i += 1;
    return i;
  };

  /**
   * Collect identifier references from the value expression starting at
   * `startIndex`. Handles bracket/paren lists and comma/arrow-separated names.
   */
  const collectValueReferences = (startIndex: number, formPrefix: string): number => {
    let i = nextNonNewline(startIndex);
    if (tokenIs(tokens[i], 'punct', '=')) i = nextNonNewline(i + 1);
    if (i >= tokens.length) return i;
    const first = tokens[i];
    if (first.kind === 'punct' && (first.value === '(' || first.value === '[')) {
      const open = first.value;
      const close = open === '(' ? ')' : ']';
      let depth = 0;
      let j = i;
      while (j < tokens.length) {
        const t = tokens[j];
        if (t.kind === 'newline') {
          j += 1;
          continue;
        }
        if (t.kind === 'punct' && t.value === open) depth += 1;
        else if (t.kind === 'punct' && t.value === close) {
          depth -= 1;
          if (depth === 0) {
            j += 1;
            break;
          }
        }
        if (t.kind === 'ident' && depth >= 1) {
          addReference(t, `${formPrefix}[]`);
        }
        j += 1;
      }
      return j;
    }
    if (first.kind === 'ident') {
      addReference(first, formPrefix);
      let j = i + 1;
      // Consume chained names: `a, b`, `a -> b`, `a / b`.
      while (j < tokens.length) {
        const sep = tokens[j];
        if (sep.kind === 'punct' && (sep.value === ',' || sep.value === '->' || sep.value === '/')) {
          const next = nextNonNewline(j + 1);
          if (tokens[next] && tokens[next].kind === 'ident') {
            addReference(tokens[next], formPrefix);
            j = next + 1;
            continue;
          }
          j += 1;
          break;
        }
        break;
      }
      return j;
    }
    return i + 1;
  };

  for (let i = 0; i < tokens.length; i += 1) {
    const t = tokens[i];
    if (t.kind === 'punct' && t.value === '@') {
      const next = tokens[i + 1];
      if (next && next.kind === 'ident') {
        addReference(next, '@ref');
      }
      continue;
    }
    if (t.kind === 'punct' && t.value === '->') {
      const prev = tokens[i - 1];
      if (prev && prev.kind === 'ident' && !(isStatementStart[i - 1] && hasDeclarationName(tokens, i - 1))) {
        addReference(prev, 'edge->');
      }
      const next = tokens[i + 1];
      if (next && next.kind === 'ident') {
        addReference(next, '->edge');
      }
      continue;
    }
    if (t.kind !== 'ident') continue;
    const lower = t.value.toLowerCase();
    const declHeadHere = isStatementStart[i] && hasDeclarationName(tokens, i);
    if (declHeadHere) {
      // `input x` / `tensor x` / ... introduce a new symbol; skip the head.
      continue;
    }
    if (
      isStatementStart[i] &&
      (lower === 'in' || lower === 'out') &&
      tokens[i + 1] &&
      tokens[i + 1].kind === 'ident'
    ) {
      // Graph-view port declarations: `in x : fp32` / `out y : fp32`.
      continue;
    }
    if (lower === 'ref') {
      const nextIdx = nextNonNewline(i + 1);
      const next = tokens[nextIdx];
      if (next && next.kind === 'punct' && next.value === '(') {
        let depth = 0;
        let j = nextIdx;
        while (j < tokens.length) {
          const u = tokens[j];
          if (u.kind === 'punct' && u.value === '(') depth += 1;
          else if (u.kind === 'punct' && u.value === ')') {
            depth -= 1;
            if (depth === 0) break;
          } else if (u.kind === 'ident' && depth >= 1) {
            addReference(u, 'ref()');
          }
          j += 1;
        }
        i = j;
        continue;
      }
      if (next && (next.kind === 'punct' && next.value === '=' || next.kind === 'ident')) {
        i = collectValueReferences(i + 1, 'ref') - 1;
        continue;
      }
    }
    if (REF_KEYS.has(lower)) {
      const nextIdx = nextNonNewline(i + 1);
      const next = tokens[nextIdx];
      if (!next) continue;
      const isKeyValue =
        (next.kind === 'punct' && (next.value === '=' || next.value === ':')) || next.kind === 'ident';
      if (!isKeyValue) continue;
      i = collectValueReferences(i + 1, `${lower}`) - 1;
    }
  }

  // Report unique unresolved references at their first occurrence.
  const unresolvedCounts = new Map<string, { first: ReferenceUse; count: number }>();
  for (const ref of references) {
    if (ref.resolved) continue;
    const existing = unresolvedCounts.get(ref.name);
    if (existing) existing.count += 1;
    else unresolvedCounts.set(ref.name, { first: ref, count: 1 });
  }
  for (const [name, info] of unresolvedCounts) {
    const suffix = info.count > 1 ? ` (${info.count} occurrences)` : '';
    raw.push({
      severity: 'error',
      code: 'SPEC030',
      message: `Unresolved reference '${name}'${suffix}. Declare it with a model/tensor/graph/param/node block or directive first.`,
      line: info.first.line,
      column: info.first.column,
    });
  }

  const unresolvedReferences = Array.from(unresolvedCounts.keys());
  return finalize(raw, file, {
    version: versionState.value,
    blockCounts,
    hasModel: (blockCounts.model ?? 0) > 0,
    hasTensors: (blockCounts.tensor ?? 0) > 0,
    hasGraph: (blockCounts.graph ?? 0) > 0,
    hasTrain: (blockCounts.train ?? 0) > 0,
    symbols: symbolList,
    references,
    unresolvedReferences,
    lineCount,
    byteLength: source.length,
  });
}

function finalize(raw: RawDiagnostic[], file: string, summary: PreflightSummary): PreflightResult {
  const ordered = raw
    .map((diag, order) => ({ diag, order }))
    .sort((a, b) => {
      const al = a.diag.line ?? 0;
      const bl = b.diag.line ?? 0;
      if (al !== bl) return al - bl;
      const ac = a.diag.column ?? 0;
      const bc = b.diag.column ?? 0;
      if (ac !== bc) return ac - bc;
      if (a.diag.code !== b.diag.code) return a.diag.code < b.diag.code ? -1 : 1;
      return a.order - b.order;
    });
  const diagnostics: Diagnostic[] = ordered.map(({ diag }) => {
    const out: Diagnostic = {
      severity: diag.severity,
      code: diag.code,
      message: diag.message,
      file,
    };
    if (diag.line !== undefined) out.line = diag.line;
    if (diag.column !== undefined) out.column = diag.column;
    return out;
  });
  return {
    ok: !diagnostics.some((diag) => diag.severity === 'error'),
    diagnostics,
    summary,
  };
}

/** Format a diagnostic location as `file:line:col` for display. */
export function formatDiagnosticLocation(diag: Pick<Diagnostic, 'file' | 'line' | 'column'>): string {
  const file = diag.file ?? 'model.qspec';
  if (diag.line === undefined) return file;
  if (diag.column === undefined) return `${file}:${diag.line}`;
  return `${file}:${diag.line}:${diag.column}`;
}

/** Count diagnostics by severity for compact UI summaries. */
export function countDiagnostics(diagnostics: readonly Diagnostic[]): { errors: number; warnings: number; infos: number } {
  let errors = 0;
  let warnings = 0;
  let infos = 0;
  for (const diag of diagnostics) {
    if (diag.severity === 'error') errors += 1;
    else if (diag.severity === 'warning') warnings += 1;
    else infos += 1;
  }
  return { errors, warnings, infos };
}

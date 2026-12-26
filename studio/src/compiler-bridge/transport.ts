/**
 * QWAN Studio compiler bridge — transports.
 *
 * Three transports implement the same CompileTransport interface:
 *
 *  - LocalHttpTransport: POST /api/compile and stream NDJSON or SSE progress
 *    frames over fetch(). Handles HTTP errors, network failures, inactivity
 *    timeouts, request cancellation (AbortController + best-effort cancel POST).
 *  - StdioBridgeTransport: NDJSON framing over a WebSocket to a local stdio
 *    bridge daemon (which owns the qwan-run/qwan-compile child process).
 *  - InProcessPreviewTransport: deterministic client-side preflight + manifest
 *    preview. It NEVER claims to run the native compiler; every emitted result
 *    is explicitly marked `preview: true` with a preview label.
 *
 * Zero runtime dependencies; DOM/WHATWG APIs only (fetch, ReadableStream,
 * TextDecoder, WebSocket). All transports are injectable for tests.
 */

import {
  PROTOCOL_VERSION,
  validateCompileRequest,
  parseServerMessageJson,
  type BuildChecksums,
  type BuildManifest,
  type CompileErrorPayload,
  type CompileOptions,
  type CompileRequestMessage,
  type Diagnostic,
  type ProgressMessage,
  type ResultMessage,
  type SectionSummary,
  type ServerMessage,
} from './protocol.js';
import { preflightSpec, type PreflightResult } from './spec_preflight.js';

export type TransportId = 'preview' | 'http' | 'stdio';

export interface TransportLogEntry {
  level: 'debug' | 'info' | 'warning' | 'error';
  message: string;
  timestamp?: number;
}

export interface TransportHandlers {
  onProgress(event: ProgressMessage): void;
  onDiagnostic(diagnostic: Diagnostic): void;
  onLog?(entry: TransportLogEntry): void;
}

export type CompileOutcome =
  | { kind: 'result'; result: ResultMessage }
  | { kind: 'error'; error: CompileErrorPayload }
  | { kind: 'canceled'; reason?: string };

export interface CompileOperation {
  /** Resolves to exactly one terminal outcome (result / error / canceled). */
  readonly promise: Promise<CompileOutcome>;
  /** Request cancellation. Idempotent; safe to call after completion. */
  cancel(reason?: string): void;
}

export interface CompileTransport {
  readonly id: TransportId;
  readonly label: string;
  /** True only for transports that do not run the native compiler. */
  readonly preview: boolean;
  compile(request: CompileRequestMessage, handlers: TransportHandlers): CompileOperation;
}

// ---------------------------------------------------------------------------
// Checksums (bitwise reference implementations, deterministic)
// ---------------------------------------------------------------------------

export function utf8Bytes(text: string): Uint8Array {
  if (typeof TextEncoder !== 'undefined') return new TextEncoder().encode(text);
  // Minimal manual UTF-8 fallback for exotic environments.
  const out: number[] = [];
  for (let i = 0; i < text.length; i += 1) {
    let code = text.charCodeAt(i);
    if (code >= 0xd800 && code <= 0xdbff && i + 1 < text.length) {
      const next = text.charCodeAt(i + 1);
      if (next >= 0xdc00 && next <= 0xdfff) {
        code = ((code - 0xd800) << 10) + (next - 0xdc00) + 0x10000;
        i += 1;
      }
    }
    if (code < 0x80) out.push(code);
    else if (code < 0x800) out.push(0xc0 | (code >> 6), 0x80 | (code & 0x3f));
    else if (code < 0x10000) out.push(0xe0 | (code >> 12), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f));
    else out.push(0xf0 | (code >> 18), 0x80 | ((code >> 12) & 0x3f), 0x80 | ((code >> 6) & 0x3f), 0x80 | (code & 0x3f));
  }
  return Uint8Array.from(out);
}

export function crc32cBytes(bytes: Uint8Array): number {
  let crc = 0xffffffff;
  for (let i = 0; i < bytes.length; i += 1) {
    crc ^= bytes[i];
    for (let bit = 0; bit < 8; bit += 1) {
      crc = (crc >>> 1) ^ (0x82f63b78 & -(crc & 1));
    }
  }
  return (crc ^ 0xffffffff) >>> 0;
}

export function crc32Bytes(bytes: Uint8Array): number {
  let crc = 0xffffffff;
  for (let i = 0; i < bytes.length; i += 1) {
    crc ^= bytes[i];
    for (let bit = 0; bit < 8; bit += 1) {
      crc = (crc >>> 1) ^ (0xedb88320 & -(crc & 1));
    }
  }
  return (crc ^ 0xffffffff) >>> 0;
}

export function hex8(value: number): string {
  return (value >>> 0).toString(16).padStart(8, '0');
}

export function crc32cHex(text: string): string {
  return hex8(crc32cBytes(utf8Bytes(text)));
}

export function crc32Hex(text: string): string {
  return hex8(crc32Bytes(utf8Bytes(text)));
}

// ---------------------------------------------------------------------------
// Shared protocol frame dispatcher
// ---------------------------------------------------------------------------

function safeCall(fn: () => void): void {
  try {
    fn();
  } catch {
    // A broken listener must not break transport shutdown/settlement.
  }
}

function createDispatcher(
  request: CompileRequestMessage,
  handlers: TransportHandlers,
  settle: (outcome: CompileOutcome) => void,
): { handleFrame(text: string): boolean; handleMessage(message: ServerMessage): boolean; isDone(): boolean } {
  let done = false;
  const finish = (outcome: CompileOutcome): boolean => {
    if (done) return true;
    done = true;
    settle(outcome);
    return true;
  };
  const warn = (code: string, message: string): void => {
    safeCall(() =>
      handlers.onDiagnostic({
        severity: 'warning',
        code,
        message,
        file: 'bridge',
      }),
    );
  };
  const handleMessage = (message: ServerMessage): boolean => {
    if (done) return true;
    if (message.jobId !== request.jobId) {
      warn('PROTOCOL_JOB_ID', `Ignored frame for job '${message.jobId}' while running '${request.jobId}'.`);
      return false;
    }
    switch (message.type) {
      case 'progress':
        safeCall(() => handlers.onProgress(message));
        return false;
      case 'diagnostic':
        safeCall(() => handlers.onDiagnostic(message.diagnostic));
        return false;
      case 'log':
        safeCall(() =>
          handlers.onLog?.({
            level: message.level,
            message: message.message,
            ...(message.timestamp !== undefined ? { timestamp: message.timestamp } : {}),
          }),
        );
        return false;
      case 'result':
        return finish({ kind: 'result', result: message });
      case 'error':
        return finish({ kind: 'error', error: message.error });
      case 'canceled':
        return finish({ kind: 'canceled', ...(message.reason !== undefined ? { reason: message.reason } : {}) });
      default:
        return false;
    }
  };
  const handleFrame = (text: string): boolean => {
    if (done) return true;
    const trimmed = text.trim();
    if (trimmed.length === 0) return false;
    const parsed = parseServerMessageJson(trimmed);
    if (!parsed.ok) {
      const preview = trimmed.length > 160 ? `${trimmed.slice(0, 160)}…` : trimmed;
      warn('PROTOCOL_FRAME', `Ignored malformed bridge frame: ${parsed.errors.join('; ')} [${preview}]`);
      return false;
    }
    return handleMessage(parsed.value);
  };
  return {
    handleFrame,
    handleMessage,
    isDone: () => done,
  };
}

// ---------------------------------------------------------------------------
// Streaming frame decoders (NDJSON + SSE)
// ---------------------------------------------------------------------------

/** Incremental newline-delimited JSON frame decoder. */
export class NdjsonFrameDecoder {
  private buffer = '';
  private readonly maxFrameChars: number;

  constructor(maxFrameChars = 2 * 1024 * 1024) {
    this.maxFrameChars = maxFrameChars;
  }

  push(chunk: string): string[] {
    this.buffer += chunk;
    if (this.buffer.length > this.maxFrameChars) {
      throw new Error(`NDJSON frame buffer exceeded ${this.maxFrameChars} characters`);
    }
    const frames: string[] = [];
    let newlineIndex = this.buffer.indexOf('\n');
    while (newlineIndex !== -1) {
      let line = this.buffer.slice(0, newlineIndex);
      this.buffer = this.buffer.slice(newlineIndex + 1);
      if (line.endsWith('\r')) line = line.slice(0, -1);
      if (line.trim().length > 0) frames.push(line);
      newlineIndex = this.buffer.indexOf('\n');
    }
    return frames;
  }

  flush(): string[] {
    const rest = this.buffer;
    this.buffer = '';
    const trimmed = rest.trim();
    return trimmed.length > 0 ? [trimmed] : [];
  }
}

/** Incremental server-sent-events frame decoder; returns raw `data` payloads. */
export class SseFrameDecoder {
  private buffer = '';
  private dataLines: string[] = [];
  private readonly maxFrameChars: number;

  constructor(maxFrameChars = 2 * 1024 * 1024) {
    this.maxFrameChars = maxFrameChars;
  }

  push(chunk: string): string[] {
    this.buffer += chunk;
    if (this.buffer.length > this.maxFrameChars) {
      throw new Error(`SSE frame buffer exceeded ${this.maxFrameChars} characters`);
    }
    const frames: string[] = [];
    let lineEnd = this.findLineEnd();
    while (lineEnd !== -1) {
      const rawLine = this.buffer.slice(0, lineEnd.index);
      this.buffer = this.buffer.slice(lineEnd.index + lineEnd.length);
      this.processLine(rawLine, frames);
      lineEnd = this.findLineEnd();
    }
    return frames;
  }

  flush(): string[] {
    const frames: string[] = [];
    if (this.buffer.length > 0) {
      const rawLine = this.buffer;
      this.buffer = '';
      this.processLine(rawLine, frames);
    }
    this.dispatch(frames);
    return frames;
  }

  private findLineEnd(): { index: number; length: number } | -1 {
    const lf = this.buffer.indexOf('\n');
    if (lf !== -1) return { index: lf, length: 1 };
    return -1;
  }

  private processLine(rawLine: string, frames: string[]): void {
    const line = rawLine.endsWith('\r') ? rawLine.slice(0, -1) : rawLine;
    if (line === '') {
      this.dispatch(frames);
      return;
    }
    if (line.startsWith(':')) return; // comment / heartbeat
    const colon = line.indexOf(':');
    const field = colon === -1 ? line : line.slice(0, colon);
    let value = colon === -1 ? '' : line.slice(colon + 1);
    if (value.startsWith(' ')) value = value.slice(1);
    if (field === 'data') {
      this.dataLines.push(value);
    }
    // `event`, `id`, `retry` are ignored: every frame's JSON `type` matters.
  }

  private dispatch(frames: string[]): void {
    if (this.dataLines.length === 0) return;
    const payload = this.dataLines.join('\n');
    this.dataLines = [];
    if (payload.trim().length > 0) frames.push(payload);
  }
}

// ---------------------------------------------------------------------------
// LocalHttpTransport
// ---------------------------------------------------------------------------

export interface LocalHttpTransportOptions {
  /** Compile endpoint. Default: `/api/compile`. */
  endpoint?: string;
  /** Extra request headers (merged over defaults). */
  headers?: Record<string, string>;
  /**
   * Inactivity timeout in milliseconds (resets on every received chunk).
   * Default 120000. Set to 0 to disable.
   */
  timeoutMs?: number;
  /**
   * Best-effort cancellation endpoint. Defaults to `${endpoint}/cancel`.
   * Set to null to disable the cancel POST (local abort still happens).
   */
  cancelEndpoint?: string | null;
  /** Injectable fetch implementation (defaults to globalThis.fetch). */
  fetchImpl?: typeof fetch;
}

type FetchLike = (input: string, init?: RequestInit) => Promise<Response>;

export class LocalHttpTransport implements CompileTransport {
  readonly id: TransportId = 'http';
  readonly label = 'Local HTTP bridge';
  readonly preview = false;
  private readonly endpoint: string;
  private readonly headers: Record<string, string>;
  private readonly timeoutMs: number;
  private readonly cancelEndpoint: string | null;
  private readonly fetchImpl: FetchLike | null;

  constructor(options: LocalHttpTransportOptions = {}) {
    this.endpoint = options.endpoint ?? '/api/compile';
    this.headers = { ...(options.headers ?? {}) };
    this.timeoutMs = options.timeoutMs === undefined ? 120000 : Math.max(0, options.timeoutMs);
    this.cancelEndpoint =
      options.cancelEndpoint === null
        ? null
        : options.cancelEndpoint ?? `${this.endpoint.replace(/\/+$/, '')}/cancel`;
    const injected = options.fetchImpl as FetchLike | undefined;
    if (injected) {
      this.fetchImpl = injected;
    } else if (typeof fetch === 'function') {
      this.fetchImpl = ((input: string, init?: RequestInit) => fetch(input, init)) as FetchLike;
    } else {
      this.fetchImpl = null;
    }
  }

  compile(request: CompileRequestMessage, handlers: TransportHandlers): CompileOperation {
    const controller = new AbortController();
    let settled = false;
    let resolveOutcome!: (outcome: CompileOutcome) => void;
    const promise = new Promise<CompileOutcome>((resolve) => {
      resolveOutcome = resolve;
    });
    let cancelReason: string | undefined;
    let timedOut = false;
    let timer: ReturnType<typeof setTimeout> | null = null;

    const settle = (outcome: CompileOutcome): void => {
      if (settled) return;
      settled = true;
      resolveOutcome(outcome);
    };
    const clearTimer = (): void => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
    };
    const armTimer = (): void => {
      clearTimer();
      if (this.timeoutMs <= 0 || settled) return;
      timer = setTimeout(() => {
        if (settled) return;
        timedOut = true;
        controller.abort();
      }, this.timeoutMs);
    };

    const dispatcher = createDispatcher(request, handlers, (outcome) => {
      clearTimer();
      settle(outcome);
    });

    const cancel = (reason = 'Canceled by user'): void => {
      if (settled) return;
      cancelReason = reason;
      controller.abort();
      this.sendCancel(request, reason);
      clearTimer();
      settle({ kind: 'canceled', reason });
    };

    const run = async (): Promise<void> => {
      const validation = validateCompileRequest(request);
      if (!validation.ok) {
        settle({
          kind: 'error',
          error: {
            code: 'INVALID_REQUEST',
            message: 'Compile request failed protocol validation.',
            diagnostics: [
              {
                severity: 'error',
                code: 'PROTOCOL_REQUEST',
                message: validation.errors.join('; '),
                file: 'bridge',
              },
            ],
            retryable: false,
            detail: validation.errors.join('\n'),
          },
        });
        return;
      }
      if (!this.fetchImpl) {
        settle({
          kind: 'error',
          error: {
            code: 'UNAVAILABLE',
            message: 'fetch() is not available in this environment.',
            retryable: false,
          },
        });
        return;
      }

      const fetchImpl = this.fetchImpl;
      armTimer();
      let response: Response;
      try {
        response = await fetchImpl(this.endpoint, {
          method: 'POST',
          headers: {
            'Content-Type': 'application/json',
            Accept: 'application/x-ndjson, text/event-stream, application/json',
            ...this.headers,
          },
          body: JSON.stringify(request),
          signal: controller.signal,
        });
      } catch (error) {
        if (cancelReason !== undefined) {
          settle({ kind: 'canceled', reason: cancelReason });
          return;
        }
        if (timedOut) {
          settle({
            kind: 'error',
            error: {
              code: 'TIMEOUT',
              message: `Bridge request timed out after ${this.timeoutMs} ms.`,
              retryable: true,
            },
          });
          return;
        }
        settle({
          kind: 'error',
          error: {
            code: 'NETWORK_ERROR',
            message: `Could not reach compile bridge at ${this.endpoint}: ${describeError(error)}`,
            retryable: true,
            detail: describeError(error),
          },
        });
        return;
      }

      if (!response.ok) {
        let bodyText = '';
        try {
          bodyText = await response.text();
        } catch {
          bodyText = '';
        }
        const detail = bodyText.slice(0, 1000);
        settle({
          kind: 'error',
          error: {
            code: `HTTP_${response.status}`,
            message: `Compile bridge returned HTTP ${response.status}${response.statusText ? ` ${response.statusText}` : ''}.`,
            retryable: response.status >= 500 || response.status === 429 || response.status === 408,
            ...(detail.length > 0 ? { detail } : {}),
          },
        });
        return;
      }

      const contentType = (response.headers.get('content-type') ?? '').toLowerCase();
      const isSse = contentType.includes('text/event-stream');
      const isSingleJson = contentType.includes('application/json') && !contentType.includes('ndjson');

      try {
        if (isSingleJson || !response.body || typeof response.body.getReader !== 'function') {
          const text = await response.text();
          armTimer();
          if (isSingleJson) {
            dispatcher.handleFrame(text);
          } else {
            const decoder = isSse ? new SseFrameDecoder() : new NdjsonFrameDecoder();
            for (const frame of decoder.push(text)) {
              if (dispatcher.handleFrame(frame)) return;
            }
            for (const frame of decoder.flush()) {
              if (dispatcher.handleFrame(frame)) return;
            }
          }
        } else {
          const reader = response.body.getReader();
          const utf8 = new TextDecoder('utf-8');
          const decoder = isSse ? new SseFrameDecoder() : new NdjsonFrameDecoder();
          try {
            for (;;) {
              const { value, done } = await reader.read();
              if (done) break;
              armTimer();
              if (value && value.byteLength > 0) {
                const chunk = utf8.decode(value, { stream: true });
                for (const frame of decoder.push(chunk)) {
                  if (dispatcher.handleFrame(frame)) {
                    try {
                      await reader.cancel();
                    } catch {
                      // ignore stream cancel failure
                    }
                    return;
                  }
                }
              }
            }
            const tail = utf8.decode();
            if (tail.length > 0) {
              for (const frame of decoder.push(tail)) {
                if (dispatcher.handleFrame(frame)) return;
              }
            }
            for (const frame of decoder.flush()) {
              if (dispatcher.handleFrame(frame)) return;
            }
          } finally {
            try {
              reader.releaseLock();
            } catch {
              // already released
            }
          }
        }
      } catch (error) {
        if (cancelReason !== undefined) {
          settle({ kind: 'canceled', reason: cancelReason });
          return;
        }
        if (timedOut) {
          settle({
            kind: 'error',
            error: {
              code: 'TIMEOUT',
              message: `Bridge stream stalled for ${this.timeoutMs} ms.`,
              retryable: true,
            },
          });
          return;
        }
        settle({
          kind: 'error',
          error: {
            code: 'STREAM_ERROR',
            message: `Compile bridge stream failed: ${describeError(error)}`,
            retryable: true,
            detail: describeError(error),
          },
        });
        return;
      }

      if (dispatcher.isDone()) return;
      if (cancelReason !== undefined) {
        settle({ kind: 'canceled', reason: cancelReason });
      } else if (timedOut) {
        settle({
          kind: 'error',
          error: {
            code: 'TIMEOUT',
            message: `Bridge request timed out after ${this.timeoutMs} ms.`,
            retryable: true,
          },
        });
      } else {
        settle({
          kind: 'error',
          error: {
            code: 'INCOMPLETE_STREAM',
            message: 'Compile bridge closed the stream without a result, error, or cancel frame.',
            retryable: true,
          },
        });
      }
    };

    void run()
      .catch((error: unknown) => {
        clearTimer();
        if (cancelReason !== undefined) settle({ kind: 'canceled', reason: cancelReason });
        else
          settle({
            kind: 'error',
            error: {
              code: 'TRANSPORT_ERROR',
              message: describeError(error),
              retryable: true,
            },
          });
      })
      .finally(() => {
        clearTimer();
      });

    return { promise, cancel };
  }

  private sendCancel(request: CompileRequestMessage, reason: string): void {
    if (this.cancelEndpoint === null || !this.fetchImpl) return;
    const body = JSON.stringify({ type: 'cancel', jobId: request.jobId, reason });
    try {
      const result = this.fetchImpl(this.cancelEndpoint, {
        method: 'POST',
        headers: { 'Content-Type': 'application/json', ...this.headers },
        body,
        keepalive: true,
      });
      if (result && typeof result.catch === 'function') {
        result.catch(() => {
          // Best-effort only; the aborted compile stream is already closed.
        });
      }
    } catch {
      // Best-effort only.
    }
  }
}

// ---------------------------------------------------------------------------
// StdioBridgeTransport (WebSocket NDJSON framing to a local stdio daemon)
// ---------------------------------------------------------------------------

export interface StdioBridgeTransportOptions {
  /** WebSocket URL of the local stdio bridge daemon. */
  endpoint?: string;
  /** Injectable WebSocket-compatible constructor. */
  webSocketImpl?: new (url: string) => WebSocket;
  /** Inactivity timeout in ms. Default 120000; 0 disables. */
  timeoutMs?: number;
}

export class StdioBridgeTransport implements CompileTransport {
  readonly id: TransportId = 'stdio';
  readonly label = 'Local stdio bridge (WebSocket)';
  readonly preview = false;
  private readonly endpoint: string;
  private readonly webSocketImpl: (new (url: string) => WebSocket) | null;
  private readonly timeoutMs: number;

  constructor(options: StdioBridgeTransportOptions = {}) {
    if (options.endpoint) {
      this.endpoint = options.endpoint;
    } else if (typeof location !== 'undefined' && location.host) {
      const scheme = location.protocol === 'https:' ? 'wss:' : 'ws:';
      this.endpoint = `${scheme}//${location.host}/api/stdio`;
    } else {
      this.endpoint = 'ws://127.0.0.1:8765/stdio';
    }
    const injected = options.webSocketImpl;
    if (injected) this.webSocketImpl = injected;
    else if (typeof WebSocket !== 'undefined') this.webSocketImpl = WebSocket;
    else this.webSocketImpl = null;
    this.timeoutMs = options.timeoutMs === undefined ? 120000 : Math.max(0, options.timeoutMs);
  }

  compile(request: CompileRequestMessage, handlers: TransportHandlers): CompileOperation {
    let settled = false;
    let resolveOutcome!: (outcome: CompileOutcome) => void;
    const promise = new Promise<CompileOutcome>((resolve) => {
      resolveOutcome = resolve;
    });
    const settle = (outcome: CompileOutcome): void => {
      if (settled) return;
      settled = true;
      resolveOutcome(outcome);
    };

    const validation = validateCompileRequest(request);
    if (!validation.ok) {
      settle({
        kind: 'error',
        error: {
          code: 'INVALID_REQUEST',
          message: 'Compile request failed protocol validation.',
          diagnostics: [
            {
              severity: 'error',
              code: 'PROTOCOL_REQUEST',
              message: validation.errors.join('; '),
              file: 'bridge',
            },
          ],
          retryable: false,
          detail: validation.errors.join('\n'),
        },
      });
      return { promise, cancel: () => undefined };
    }
    if (!this.webSocketImpl) {
      settle({
        kind: 'error',
        error: {
          code: 'UNAVAILABLE',
          message: 'WebSocket is not available in this environment.',
          retryable: false,
        },
      });
      return { promise, cancel: () => undefined };
    }

    let socket: WebSocket | null = null;
    let cancelReason: string | undefined;
    let timedOut = false;
    let timer: ReturnType<typeof setTimeout> | null = null;
    const decoder = new NdjsonFrameDecoder();
    let chain: Promise<void> = Promise.resolve();
    let closed = false;

    const clearTimer = (): void => {
      if (timer !== null) {
        clearTimeout(timer);
        timer = null;
      }
    };
    const closeSocket = (): void => {
      if (closed || !socket) return;
      closed = true;
      try {
        socket.close(1000, 'done');
      } catch {
        // ignore close failures
      }
    };
    const armTimer = (): void => {
      clearTimer();
      if (this.timeoutMs <= 0 || settled) return;
      timer = setTimeout(() => {
        if (settled) return;
        timedOut = true;
        closeSocket();
        clearTimer();
        settle({
          kind: 'error',
          error: {
            code: 'TIMEOUT',
            message: `Stdio bridge inactivity timeout after ${this.timeoutMs} ms.`,
            retryable: true,
          },
        });
      }, this.timeoutMs);
    };

    const dispatcher = createDispatcher(request, handlers, (outcome) => {
      clearTimer();
      settle(outcome);
      closeSocket();
    });

    const sendCancelLine = (reason: string): void => {
      if (!socket || closed) return;
      try {
        if (socket.readyState === 1) {
          socket.send(`${JSON.stringify({ type: 'cancel', jobId: request.jobId, reason })}\n`);
        }
      } catch {
        // best-effort
      }
    };

    const cancel = (reason = 'Canceled by user'): void => {
      if (settled) return;
      cancelReason = reason;
      sendCancelLine(reason);
      clearTimer();
      settle({ kind: 'canceled', reason });
      closeSocket();
    };

    try {
      socket = new this.webSocketImpl(this.endpoint);
    } catch (error) {
      settle({
        kind: 'error',
        error: {
          code: 'NETWORK_ERROR',
          message: `Could not open stdio bridge WebSocket: ${describeError(error)}`,
          retryable: true,
          detail: describeError(error),
        },
      });
      return { promise, cancel: () => undefined };
    }

    const ws = socket;
    armTimer();

    ws.onopen = () => {
      if (settled) return;
      armTimer();
      try {
        ws.send(`${JSON.stringify(request)}\n`);
      } catch (error) {
        clearTimer();
        settle({
          kind: 'error',
          error: {
            code: 'NETWORK_ERROR',
            message: `Could not send compile request over stdio bridge: ${describeError(error)}`,
            retryable: true,
          },
        });
        closeSocket();
      }
    };

    ws.onmessage = (event: MessageEvent) => {
      if (settled) return;
      armTimer();
      const raw = event.data as unknown;
      chain = chain
        .then(async () => {
          if (settled) return;
          const text = await webSocketDataToText(raw);
          for (const frame of decoder.push(text)) {
            if (dispatcher.handleFrame(frame)) return;
          }
        })
        .catch((error: unknown) => {
          if (settled) return;
          clearTimer();
          settle({
            kind: 'error',
            error: {
              code: 'STREAM_ERROR',
              message: `Stdio bridge stream decode failed: ${describeError(error)}`,
              retryable: true,
              detail: describeError(error),
            },
          });
          closeSocket();
        });
    };

    ws.onerror = () => {
      if (settled || cancelReason !== undefined) return;
      clearTimer();
      settle({
        kind: 'error',
        error: {
          code: 'NETWORK_ERROR',
          message: `Stdio bridge connection error at ${this.endpoint}.`,
          retryable: true,
        },
      });
    };

    ws.onclose = () => {
      if (settled) return;
      chain = chain
        .then(() => {
          if (settled) return;
          for (const frame of decoder.flush()) {
            if (dispatcher.handleFrame(frame)) return;
          }
          if (settled) return;
          clearTimer();
          if (cancelReason !== undefined) {
            settle({ kind: 'canceled', reason: cancelReason });
          } else if (timedOut) {
            settle({
              kind: 'error',
              error: { code: 'TIMEOUT', message: `Stdio bridge timed out after ${this.timeoutMs} ms.`, retryable: true },
            });
          } else {
            settle({
              kind: 'error',
              error: {
                code: 'CONNECTION_CLOSED',
                message: 'Stdio bridge connection closed before a terminal frame was received.',
                retryable: true,
              },
            });
          }
        })
        .catch(() => {
          if (!settled) {
            settle({
              kind: 'error',
              error: {
                code: 'CONNECTION_CLOSED',
                message: 'Stdio bridge connection closed before a terminal frame was received.',
                retryable: true,
              },
            });
          }
        });
    };

    return {
      promise,
      cancel,
    };
  }
}

async function webSocketDataToText(data: unknown): Promise<string> {
  if (typeof data === 'string') return data;
  if (data instanceof ArrayBuffer) return new TextDecoder('utf-8').decode(new Uint8Array(data));
  if (ArrayBuffer.isView(data)) {
    return new TextDecoder('utf-8').decode(new Uint8Array(data.buffer, data.byteOffset, data.byteLength));
  }
  if (typeof Blob !== 'undefined' && data instanceof Blob) return data.text();
  return String(data);
}

// ---------------------------------------------------------------------------
// InProcessPreviewTransport
// ---------------------------------------------------------------------------

export interface InProcessPreviewOptions {
  /**
   * Artificial delay between preview stages in ms. Default 0 (microtask ticks).
   * Provided for visual pacing only; does not affect determinism.
   */
  stageDelayMs?: number;
  /** Logical spec filename used in preflight diagnostics. */
  specFile?: string;
  /** Deterministic created_unix value embedded in the preview manifest. Default 0. */
  createdUnix?: number;
}

interface PreviewSectionDef {
  id: number;
  kind: number;
  name: string;
  count: number;
  weight: number;
  blob?: boolean;
}

const FEATURE_BITS = {
  meta: 1 << 0,
  strings: 1 << 1,
  tokenizer: 1 << 2,
  tensors: 1 << 3,
  graph: 1 << 4,
  index: 1 << 5,
  patterns: 1 << 6,
} as const;

function alignUp(value: number, alignment: number): number {
  return Math.ceil(value / alignment) * alignment;
}

function defaultPreviewSections(options: CompileOptions, preflight: PreflightResult): PreviewSectionDef[] {
  const tensorCount = Math.max(
    1,
    preflight.summary.symbols.filter((symbol) => symbol.kind === 'tensor').length,
  );
  const graphNodes = Math.max(
    1,
    preflight.summary.symbols.filter((symbol) => symbol.kind === 'node').length,
  );
  const graphEdges = Math.max(0, preflight.summary.references.length);
  const sections: PreviewSectionDef[] = [
    { id: 1, kind: 1, name: 'Meta', count: 3, weight: 1 },
    { id: 2, kind: 2, name: 'Strings', count: 0, weight: 2, blob: true },
    { id: 32, kind: 4, name: 'TensorDirectory', count: tensorCount, weight: 2 },
    { id: 33, kind: 4, name: 'TensorData', count: 0, weight: 6, blob: true },
  ];
  if (options.includeTokenizer) {
    const vocab = 256 + (preflight.summary.byteLength % 1024);
    sections.push(
      { id: 16, kind: 3, name: 'TokenizerConfig', count: 1, weight: 1 },
      { id: 17, kind: 3, name: 'TokenizerVocab', count: vocab, weight: 3 },
      { id: 18, kind: 3, name: 'TokenizerMerges', count: Math.max(0, vocab - 256), weight: 2 },
      { id: 19, kind: 3, name: 'TokenizerScores', count: vocab, weight: 2 },
    );
  }
  if (preflight.summary.hasGraph) {
    sections.push(
      { id: 48, kind: 5, name: 'GraphMeta', count: 1, weight: 1 },
      { id: 49, kind: 5, name: 'GraphNodes', count: graphNodes, weight: 3 },
      { id: 50, kind: 5, name: 'GraphEdges', count: graphEdges, weight: 3 },
      { id: 51, kind: 5, name: 'GraphAttrs', count: graphNodes, weight: 1 },
      { id: 52, kind: 5, name: 'GraphAttrData', count: 0, weight: 2, blob: true },
    );
  }
  if (options.includeIndex) {
    const docCount = Math.max(1, preflight.summary.lineCount);
    sections.push(
      { id: 64, kind: 6, name: 'IndexConfig', count: 1, weight: 1 },
      { id: 65, kind: 6, name: 'IndexDocs', count: docCount, weight: 2 },
      { id: 66, kind: 6, name: 'IndexDocContent', count: 0, weight: 4, blob: true },
      { id: 67, kind: 6, name: 'IndexTerms', count: docCount * 3, weight: 3 },
      { id: 68, kind: 6, name: 'IndexPostings', count: 0, weight: 4, blob: true },
      { id: 69, kind: 6, name: 'IndexSkip', count: docCount, weight: 1 },
      { id: 70, kind: 6, name: 'IndexDocMap', count: docCount, weight: 1 },
    );
  }
  if (options.includePatterns) {
    const patternCount = Math.max(1, preflight.summary.symbols.filter((symbol) => symbol.kind === 'pattern').length);
    sections.push(
      { id: 80, kind: 7, name: 'PatternTable', count: patternCount, weight: 2 },
      { id: 82, kind: 7, name: 'Aliases', count: 0, weight: 1 },
      { id: 83, kind: 7, name: 'Pins', count: 0, weight: 1 },
      { id: 84, kind: 7, name: 'Cues', count: 0, weight: 1 },
    );
  }
  return sections;
}

function buildPreviewResult(
  request: CompileRequestMessage,
  preflight: PreflightResult,
  options: InProcessPreviewOptions,
): ResultMessage {
  const spec = request.specSource;
  const opts = request.options;
  const entryAlignment = Math.max(64, opts.alignment);
  const defs = defaultPreviewSections(opts, preflight);
  const dirSize = defs.length * 64;
  let cursor = alignUp(128 + dirSize, 64);
  const specHash = crc32cHex(spec);
  let featureBits = 0;
  const sections: SectionSummary[] = [];
  const summaryLines: string[] = [];

  for (const def of defs) {
    const align = Math.max(entryAlignment, 64);
    const offset = alignUp(cursor, align);
    // Deterministic size derived from spec content hash and section weight.
    const material = `${opts.modelName}|${opts.quantization}|${opts.alignment}|${spec.length}|${specHash}|${def.id}|${def.name}`;
    const seed = crc32cBytes(utf8Bytes(material));
    const payloadMaterial = `${material}|payload`;
    const crcC = crc32cHex(payloadMaterial);
    const crcI = crc32Hex(payloadMaterial);
    const size = align * (def.weight + (seed % 3)) + ((def.blob ? spec.length * 2 : def.count * 8) % align);
    cursor = offset + size;
    const flags = def.blob ? 2 : 1;
    const section: SectionSummary = {
      id: def.id,
      kind: def.kind,
      name: def.name,
      offset,
      size,
      count: def.count,
      alignment: align,
      crc32c: crcC,
      crc32: crcI,
      payloadVersion: 1,
      flags,
    };
    sections.push(section);
    summaryLines.push(`${def.id}\t${def.name}\t${offset}\t${size}\t${crcC}`);
  }

  let footerOffset = alignUp(cursor, 64);
  if (sections.length === 0) footerOffset = alignUp(128 + dirSize, 64);
  const fileSize = footerOffset + 64;

  const flags = 1 | 2 | 8; // LE | ZERO_COPY_CLEAN | DETERMINISTIC_BUILD
  featureBits |= FEATURE_BITS.meta | FEATURE_BITS.strings | FEATURE_BITS.tensors;
  if (opts.includeTokenizer) featureBits |= FEATURE_BITS.tokenizer;
  if (preflight.summary.hasGraph) featureBits |= FEATURE_BITS.graph;
  if (opts.includeIndex) featureBits |= FEATURE_BITS.index;
  if (opts.includePatterns) featureBits |= FEATURE_BITS.patterns;

  const directoryMaterial = sections
    .map((s) => `${s.id}:${s.kind}:${s.offset}:${s.size}:${s.count}:${s.alignment}:${s.crc32c}:${s.crc32}`)
    .join('|');
  const headerMaterial = `QWBIN2|2.0|${sections.length}|${flags}|${dirSize}|${fileSize}|${footerOffset}|${featureBits}`;
  const footerMaterial = `QWFTR2|${dirSize}|${fileSize}|QEND2|${specHash}`;
  const fileMaterial = `preview-file|${headerMaterial}|${directoryMaterial}|${summaryLines.join(';')}|${footerMaterial}|${spec}`;

  const checksums: BuildChecksums = {
    fileCrc32c: crc32cHex(fileMaterial),
    fileCrc32: crc32Hex(fileMaterial),
    headerCrc32c: crc32cHex(headerMaterial),
    directoryCrc32c: crc32cHex(directoryMaterial),
    footerCrc32c: crc32cHex(footerMaterial),
  };

  const manifest: BuildManifest = {
    format: 'qbin-v2',
    version: '2.0',
    preview: true,
    createdUnix: options.createdUnix ?? 0,
    flags,
    featureBits,
    sectionCount: sections.length,
    fileSize,
    footerOffset,
    alignment: entryAlignment,
    modelName: opts.modelName,
    quantization: opts.quantization,
    includes: {
      tokenizer: opts.includeTokenizer,
      index: opts.includeIndex,
      patterns: opts.includePatterns,
    },
    sections,
    notes: [
      'PREVIEW ONLY: generated by InProcessPreviewTransport without running the native compiler.',
      'Section sizes, offsets, and checksums are deterministic estimates derived from the spec and options.',
      'Use the Local HTTP or stdio bridge transport to produce a real qbin v2 artifact.',
    ],
  };

  const diagnostics: Diagnostic[] = [...preflight.diagnostics];
  diagnostics.push({
    severity: 'info',
    code: 'PREVIEW001',
    message:
      'Preview manifest generated in-process; no native qbin compiler was executed and no .qbin file was written.',
    file: 'bridge',
  });
  if (!opts.outputPath.toLowerCase().endsWith('.qbin')) {
    diagnostics.push({
      severity: 'warning',
      code: 'OPT001',
      message: `Output path '${opts.outputPath}' does not end in .qbin; the native backend may reject it.`,
      file: 'options',
    });
  }

  const previewLabel = 'PREVIEW ONLY — no native compiler executed; sizes and checksums are deterministic estimates.';

  return {
    type: 'result',
    jobId: request.jobId,
    status: 'ok',
    preview: true,
    backend: 'in-process-preview',
    outputPath: opts.outputPath,
    size: fileSize,
    sections,
    checksums,
    manifest,
    diagnostics,
    previewLabel,
  };
}

export class InProcessPreviewTransport implements CompileTransport {
  readonly id: TransportId = 'preview';
  readonly label = 'In-process preview (no native compile)';
  readonly preview = true;
  private readonly stageDelayMs: number;
  private readonly specFile?: string;
  private readonly createdUnix?: number;

  constructor(options: InProcessPreviewOptions = {}) {
    this.stageDelayMs = Math.max(0, options.stageDelayMs ?? 0);
    this.specFile = options.specFile;
    this.createdUnix = options.createdUnix;
  }

  compile(request: CompileRequestMessage, handlers: TransportHandlers): CompileOperation {
    let settled = false;
    let canceled = false;
    let resolveOutcome!: (outcome: CompileOutcome) => void;
    const promise = new Promise<CompileOutcome>((resolve) => {
      resolveOutcome = resolve;
    });
    const timers = new Set<ReturnType<typeof setTimeout>>();
    const pendingResolvers = new Set<() => void>();

    const settle = (outcome: CompileOutcome): void => {
      if (settled) return;
      settled = true;
      resolveOutcome(outcome);
    };
    const pause = (): Promise<void> => {
      if (this.stageDelayMs <= 0) {
        return new Promise<void>((resolve) => {
          queueMicrotask(resolve);
        });
      }
      return new Promise<void>((resolve) => {
        const wrapped = (): void => {
          pendingResolvers.delete(wrapped);
          resolve();
        };
        pendingResolvers.add(wrapped);
        const timer = setTimeout(() => {
          timers.delete(timer);
          wrapped();
        }, this.stageDelayMs);
        timers.add(timer);
      });
    };
    const cancel = (reason = 'Canceled by user'): void => {
      if (settled) return;
      canceled = true;
      for (const timer of timers) clearTimeout(timer);
      timers.clear();
      for (const resolve of Array.from(pendingResolvers)) resolve();
      pendingResolvers.clear();
      settle({ kind: 'canceled', reason });
    };

    const emitProgress = (stage: string, progress: number, message?: string): void => {
      if (settled || canceled) return;
      const event: ProgressMessage = {
        type: 'progress',
        jobId: request.jobId,
        stage,
        progress,
        ...(message !== undefined ? { message } : {}),
      };
      safeCall(() => handlers.onProgress(event));
    };
    const emitLog = (level: TransportLogEntry['level'], message: string): void => {
      if (settled || canceled) return;
      safeCall(() => handlers.onLog?.({ level, message }));
    };

    const run = async (): Promise<void> => {
      const validation = validateCompileRequest(request);
      if (!validation.ok) {
        settle({
          kind: 'error',
          error: {
            code: 'INVALID_REQUEST',
            message: 'Compile request failed protocol validation.',
            diagnostics: [
              {
                severity: 'error',
                code: 'PROTOCOL_REQUEST',
                message: validation.errors.join('; '),
                file: 'bridge',
              },
            ],
            retryable: false,
            detail: validation.errors.join('\n'),
          },
        });
        return;
      }

      if (canceled || settled) return;
      emitProgress('preflight', 0.05, 'Running client-side spec preflight (preview)');
      emitLog('info', '[preview] preflight: checking spec syntax and references');
      if (canceled || settled) return;
      await pause();
      if (canceled || settled) return;

      const file = this.specFile ?? `${request.options.modelName}.qspec`;
      const preflight = preflightSpec(request.specSource, { file });
      emitProgress('preflight', 0.15, `Preflight complete: ${preflight.diagnostics.length} diagnostic(s)`);
      if (!preflight.ok) {
        const errors = preflight.diagnostics.filter((diag) => diag.severity === 'error').length;
        emitLog('error', `[preview] preflight failed with ${errors} error(s)`);
        settle({
          kind: 'error',
          error: {
            code: 'PREFLIGHT_FAILED',
            message: `Client-side preflight found ${errors} error(s); native compile was not attempted.`,
            diagnostics: preflight.diagnostics,
            retryable: false,
          },
        });
        return;
      }

      const stages: Array<{ stage: string; progress: number; message: string }> = [
        { stage: 'parse', progress: 0.3, message: 'Preview: interpreting parsed declarations' },
        { stage: 'lower', progress: 0.48, message: 'Preview: estimating IR and section layout' },
        { stage: 'layout', progress: 0.64, message: 'Preview: computing deterministic section offsets' },
        { stage: 'checksums', progress: 0.8, message: 'Preview: synthesizing deterministic checksums' },
        { stage: 'manifest', progress: 0.94, message: 'Preview: assembling preview manifest' },
      ];
      for (const step of stages) {
        if (canceled || settled) return;
        emitProgress(step.stage, step.progress, step.message);
        emitLog('info', `[preview] ${step.stage}: ${step.message}`);
        if (canceled || settled) return;
        await pause();
        if (canceled || settled) return;
      }

      const result = buildPreviewResult(request, preflight, {
        ...(this.specFile !== undefined ? { specFile: this.specFile } : {}),
        ...(this.createdUnix !== undefined ? { createdUnix: this.createdUnix } : {}),
      });
      emitProgress('done', 1, 'Preview manifest ready (no native compile)');
      emitLog('warning', `[preview] ${result.previewLabel ?? 'PREVIEW ONLY'}`);
      settle({ kind: 'result', result });
    };

    // Start asynchronously so the queue can register the operation handle
    // before the first progress callback fires.
    void Promise.resolve()
      .then(run)
      .catch((error: unknown) => {
        settle({
          kind: 'error',
          error: {
            code: 'PREVIEW_ERROR',
            message: `Preview transport failed: ${describeError(error)}`,
            retryable: true,
            detail: describeError(error),
          },
        });
      });

    return { promise, cancel };
  }
}

function describeError(error: unknown): string {
  if (error instanceof Error) return error.message || error.name;
  if (typeof error === 'string') return error;
  try {
    return JSON.stringify(error);
  } catch {
    return String(error);
  }
}

export interface TransportBundleOptions {
  http?: LocalHttpTransportOptions;
  stdio?: StdioBridgeTransportOptions;
  preview?: InProcessPreviewOptions;
}

/** Create a transport by id using optional dependency-injection options. */
export function createTransport(kind: TransportId, options: TransportBundleOptions = {}): CompileTransport {
  if (kind === 'http') return new LocalHttpTransport(options.http);
  if (kind === 'stdio') return new StdioBridgeTransport(options.stdio);
  return new InProcessPreviewTransport(options.preview);
}

export const TRANSPORT_IDS: readonly TransportId[] = ['preview', 'http', 'stdio'] as const;

export function isTransportId(value: unknown): value is TransportId {
  return typeof value === 'string' && (TRANSPORT_IDS as readonly string[]).includes(value);
}

/** Re-export protocol version for convenience to UI consumers. */
export { PROTOCOL_VERSION };

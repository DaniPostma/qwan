/**
 * Zero-dependency responsive line chart (Canvas 2D).
 *
 * Supports multi-series curves, linear/log scales, smooth/step/linear
 * interpolation, hover tooltips with crosshair, clickable legend, DPR-aware
 * resizing via ResizeObserver, and an accessible table fallback for screen
 * readers / reduced-motion users.
 */

export interface ChartPoint {
  x: number;
  y: number;
}

export interface ChartSeries {
  id: string;
  label: string;
  color: string;
  points: ChartPoint[];
  dashed?: boolean;
  /** Optional unit suffix used by default tooltip formatting. */
  unit?: string;
}

export type ChartScale = 'linear' | 'log';
export type ChartInterpolation = 'linear' | 'smooth' | 'step';

export interface LineChartOptions {
  title?: string;
  ariaLabel?: string;
  height?: number;
  scale?: ChartScale;
  interpolation?: ChartInterpolation;
  showLegend?: boolean;
  showPoints?: boolean;
  xLabel?: string;
  yLabel?: string;
  yTickCount?: number;
  xTickCount?: number;
  valueFormatter?: (value: number, series: ChartSeries) => string;
  xFormatter?: (value: number) => string;
  /** Empty-state message when no series has drawable points. */
  emptyText?: string;
}

interface InternalSeries extends ChartSeries {
  accent: string;
}

interface HoverState {
  x: number | null;
  px: number;
  py: number;
}

const DEFAULT_COLORS = ['#57e3c2', '#f6be5c', '#62b6ff', '#b49cff', '#ff8fab', '#ff9e64', '#47df9a'];

const MAX_RENDER_POINTS = 1600;

function cssVarOr(name: string, fallback: string): string {
  try {
    const v = getComputedStyle(document.documentElement).getPropertyValue(name).trim();
    return v || fallback;
  } catch {
    return fallback;
  }
}

function isFinitePoint(p: ChartPoint): boolean {
  return Number.isFinite(p.x) && Number.isFinite(p.y);
}

function niceStep(raw: number): number {
  if (!Number.isFinite(raw) || raw <= 0) return 1;
  const exp = Math.floor(Math.log10(raw));
  const frac = raw / Math.pow(10, exp);
  let nice: number;
  if (frac <= 1) nice = 1;
  else if (frac <= 2) nice = 2;
  else if (frac <= 2.5) nice = 2.5;
  else if (frac <= 5) nice = 5;
  else nice = 10;
  return nice * Math.pow(10, exp);
}

function linearTicks(min: number, max: number, count: number): number[] {
  if (!Number.isFinite(min) || !Number.isFinite(max)) return [];
  if (min === max) {
    const pad = Math.abs(min) > 0 ? Math.abs(min) * 0.1 : 1;
    min -= pad;
    max += pad;
  }
  const step = niceStep((max - min) / Math.max(1, count));
  const start = Math.ceil(min / step - 1e-9) * step;
  const ticks: number[] = [];
  for (let v = start; v <= max + step * 1e-6; v += step) {
    ticks.push(Math.abs(v) < step * 1e-9 ? 0 : Number(v.toPrecision(12)));
    if (ticks.length > 64) break;
  }
  return ticks;
}

function defaultFormat(v: number): string {
  if (!Number.isFinite(v)) return '—';
  const abs = Math.abs(v);
  if (abs === 0) return '0';
  if (abs >= 1e6 || abs < 1e-3) return v.toExponential(1);
  if (abs >= 100) return v.toFixed(0);
  if (abs >= 10) return v.toFixed(1);
  return v.toFixed(3);
}

/** Choose a stride so at most MAX_RENDER_POINTS are drawn, keeping endpoints. */
function downsample(points: ChartPoint[]): ChartPoint[] {
  if (points.length <= MAX_RENDER_POINTS) return points;
  const stride = Math.ceil(points.length / MAX_RENDER_POINTS);
  const out: ChartPoint[] = [];
  for (let i = 0; i < points.length; i += stride) out.push(points[i]);
  const last = points[points.length - 1];
  if (out[out.length - 1] !== last) out.push(last);
  return out;
}

function nearestPointByX(points: ChartPoint[], x: number): ChartPoint | null {
  if (!points.length) return null;
  let lo = 0;
  let hi = points.length - 1;
  while (lo < hi) {
    const mid = (lo + hi) >> 1;
    if (points[mid].x < x) lo = mid + 1;
    else hi = mid;
  }
  const a = points[lo];
  const b = points[Math.max(0, lo - 1)];
  return Math.abs((b?.x ?? Infinity) - x) <= Math.abs(a.x - x) ? b ?? a : a;
}

export class LineChart {
  private readonly root: HTMLElement;
  private readonly canvas: HTMLCanvasElement;
  private readonly ctx: CanvasRenderingContext2D | null;
  private readonly tooltip: HTMLDivElement;
  private readonly canvasWrap: HTMLDivElement;
  private readonly legendEl: HTMLDivElement;
  private readonly fallbackEl: HTMLDivElement;
  private readonly metaEl: HTMLDivElement;
  private readonly options: Required<Omit<LineChartOptions, 'valueFormatter' | 'xFormatter'>> & {
    valueFormatter?: LineChartOptions['valueFormatter'];
    xFormatter?: LineChartOptions['xFormatter'];
  };
  private series: InternalSeries[] = [];
  private hidden = new Set<string>();
  private hover: HoverState = { x: null, px: 0, py: 0 };
  private resizeObserver: ResizeObserver | null = null;
  private themeObserver: MutationObserver | null = null;
  private rafId = 0;
  private destroyed = false;
  private width = 640;
  private height = 240;
  private dpr = 1;
  private pointerBound: Array<[string, EventListener]> = [];
  private lastRenderState: {
    plot: { left: number; right: number; top: number; bottom: number; width: number; height: number };
    xDomain: [number, number] | null;
    yDomain: [number, number] | null;
    visibleSeries: InternalSeries[];
  } = {
    plot: { left: 0, right: 0, top: 0, bottom: 0, width: 0, height: 0 },
    xDomain: null,
    yDomain: null,
    visibleSeries: [],
  };

  constructor(container: HTMLElement, options: LineChartOptions = {}) {
    this.root = document.createElement('div');
    this.root.className = 'qw-linechart';
    this.root.style.position = 'relative';
    this.root.style.width = '100%';

    this.metaEl = document.createElement('div');
    this.metaEl.className = 'qw-linechart-meta';

    this.legendEl = document.createElement('div');
    this.legendEl.className = 'qw-linechart-legend';
    this.legendEl.setAttribute('role', 'group');
    this.legendEl.setAttribute('aria-label', 'Chart series');

    const canvasWrap = document.createElement('div');
    canvasWrap.className = 'qw-linechart-canvas-wrap';
    canvasWrap.style.position = 'relative';
    canvasWrap.style.width = '100%';

    this.canvas = document.createElement('canvas');
    this.canvas.className = 'qw-linechart-canvas';
    this.canvas.style.display = 'block';
    this.canvas.style.width = '100%';
    this.canvas.style.height = '100%';
    this.canvas.setAttribute('role', 'img');
    canvasWrap.append(this.canvas);

    this.tooltip = document.createElement('div');
    this.tooltip.className = 'qw-linechart-tooltip';
    this.tooltip.hidden = true;
    this.tooltip.setAttribute('role', 'status');
    this.tooltip.setAttribute('aria-live', 'polite');
    canvasWrap.append(this.tooltip);
    this.canvasWrap = canvasWrap;

    this.fallbackEl = document.createElement('div');
    this.fallbackEl.className = 'qw-linechart-fallback';

    this.root.append(this.metaEl, this.legendEl, canvasWrap, this.fallbackEl);
    container.append(this.root);

    const merged = {
      title: options.title ?? '',
      ariaLabel: options.ariaLabel ?? options.title ?? 'Line chart',
      height: options.height ?? 240,
      scale: options.scale ?? 'linear',
      interpolation: options.interpolation ?? 'linear',
      showLegend: options.showLegend ?? true,
      showPoints: options.showPoints ?? false,
      xLabel: options.xLabel ?? 'step',
      yLabel: options.yLabel ?? '',
      yTickCount: options.yTickCount ?? 5,
      xTickCount: options.xTickCount ?? 6,
      valueFormatter: options.valueFormatter,
      xFormatter: options.xFormatter,
      emptyText: options.emptyText ?? 'No metric data yet.',
    };
    this.options = merged;
    this.height = merged.height;

    this.canvas.style.height = `${this.height}px`;
    this.metaEl.textContent = this.options.title;

    this.ctx = this.canvas.getContext('2d');

    this.bindPointer();
    this.setupObservers();
    this.render();
  }

  private setupObservers(): void {
    if (typeof ResizeObserver !== 'undefined') {
      this.resizeObserver = new ResizeObserver(() => this.scheduleRender());
      this.resizeObserver.observe(this.root);
    } else {
      const onResize = (): void => this.scheduleRender();
      window.addEventListener('resize', onResize);
      this.pointerBound.push(['resize', onResize]);
    }
    if (typeof MutationObserver !== 'undefined') {
      this.themeObserver = new MutationObserver(() => this.scheduleRender());
      this.themeObserver.observe(document.documentElement, { attributes: true, attributeFilter: ['data-theme', 'class', 'style'] });
    }
  }

  private scheduleRender(): void {
    if (this.destroyed) return;
    if (this.rafId) return;
    const raf = typeof requestAnimationFrame !== 'undefined' ? requestAnimationFrame : (cb: FrameRequestCallback) => setTimeout(() => cb(Date.now()), 16) as unknown as number;
    this.rafId = raf(() => {
      this.rafId = 0;
      this.render();
    }) as unknown as number;
  }

  private bindPointer(): void {
    const onMove = (ev: Event): void => {
      const e = ev as PointerEvent;
      const rect = this.canvas.getBoundingClientRect();
      const px = e.clientX - rect.left;
      const py = e.clientY - rect.top;
      this.updateHover(px, py);
    };
    const onLeave = (): void => {
      this.hover.x = null;
      this.tooltip.hidden = true;
      this.render();
    };
    const onDown = (ev: Event): void => onMove(ev);
    this.canvas.addEventListener('pointermove', onMove);
    this.canvas.addEventListener('pointerdown', onDown);
    this.canvas.addEventListener('pointerleave', onLeave);
    this.canvas.addEventListener('pointercancel', onLeave);
    this.pointerBound.push(['pointermove', onMove], ['pointerdown', onDown], ['pointerleave', onLeave], ['pointercancel', onLeave]);
  }

  setSeries(series: ChartSeries[]): void {
    const prevIds = new Set(this.series.map((s) => s.id));
    const nextIds = new Set(series.map((s) => s.id));
    for (const id of [...this.hidden]) if (!nextIds.has(id)) this.hidden.delete(id);
    this.series = series.map((s, i) => ({
      ...s,
      color: s.color || DEFAULT_COLORS[i % DEFAULT_COLORS.length],
      accent: s.color || DEFAULT_COLORS[i % DEFAULT_COLORS.length],
    }));
    if (prevIds.size !== nextIds.size) this.hover.x = null;
    this.renderLegend();
    this.render();
  }

  setOptions(patch: Partial<LineChartOptions>): void {
    Object.assign(this.options, patch);
    if (patch.height !== undefined) {
      this.height = patch.height;
      this.canvas.style.height = `${this.height}px`;
    }
    if (patch.title !== undefined) this.metaEl.textContent = patch.title;
    this.renderLegend();
    this.render();
  }

  getOptions(): Readonly<LineChartOptions> {
    return { ...this.options };
  }

  private visibleSeries(): InternalSeries[] {
    return this.series.filter((s) => !this.hidden.has(s.id));
  }

  private renderLegend(): void {
    this.legendEl.replaceChildren();
    this.legendEl.hidden = !this.options.showLegend || this.series.length === 0;
    for (const s of this.series) {
      const isHidden = this.hidden.has(s.id);
      const btn = document.createElement('button');
      btn.type = 'button';
      btn.className = `qw-linechart-legend-item${isHidden ? ' is-off' : ''}`;
      btn.setAttribute('aria-pressed', String(!isHidden));
      btn.title = isHidden ? `Show ${s.label}` : `Hide ${s.label}`;
      const swatch = document.createElement('span');
      swatch.className = 'qw-linechart-swatch';
      swatch.style.background = s.color;
      const label = document.createElement('span');
      label.textContent = s.label;
      btn.append(swatch, label);
      btn.addEventListener('click', () => {
        if (this.hidden.has(s.id)) this.hidden.delete(s.id);
        else this.hidden.add(s.id);
        this.renderLegend();
        this.render();
      });
      this.legendEl.append(btn);
    }
  }

  private computeDomains(visible: InternalSeries[]): {
    xDomain: [number, number] | null;
    yDomain: [number, number] | null;
    isLog: boolean;
  } {
    const isLog = this.options.scale === 'log';
    let minX = Infinity;
    let maxX = -Infinity;
    let minY = Infinity;
    let maxY = -Infinity;
    let count = 0;
    for (const s of visible) {
      for (const p of s.points) {
        if (!isFinitePoint(p)) continue;
        if (isLog && p.y <= 0) continue;
        if (p.x < minX) minX = p.x;
        if (p.x > maxX) maxX = p.x;
        const y = isLog ? Math.log10(p.y) : p.y;
        if (y < minY) minY = y;
        if (y > maxY) maxY = y;
        count += 1;
      }
    }
    if (count === 0) return { xDomain: null, yDomain: null, isLog };
    if (minX === maxX) {
      minX -= 1;
      maxX += 1;
    }
    if (minY === maxY) {
      const pad = Math.abs(minY) > 0 ? Math.abs(minY) * 0.08 : 1;
      minY -= pad;
      maxY += pad;
    } else {
      const pad = (maxY - minY) * 0.08;
      minY -= pad;
      maxY += pad;
    }
    return { xDomain: [minX, maxX], yDomain: [minY, maxY], isLog };
  }

  render(): void {
    if (this.destroyed) return;
    const rect = this.root.getBoundingClientRect();
    const width = Math.max(260, Math.floor(rect.width || this.root.clientWidth || 640));
    this.width = width;
    this.height = this.options.height;
    this.dpr = typeof window !== 'undefined' ? Math.min(3, window.devicePixelRatio || 1) : 1;

    const cssWidth = this.width;
    const cssHeight = this.height;
    const pixelWidth = Math.floor(cssWidth * this.dpr);
    const pixelHeight = Math.floor(cssHeight * this.dpr);
    if (this.canvas.width !== pixelWidth || this.canvas.height !== pixelHeight) {
      this.canvas.width = pixelWidth;
      this.canvas.height = pixelHeight;
    }
    this.canvas.style.height = `${cssHeight}px`;
    this.canvas.setAttribute('aria-label', this.buildAriaLabel());

    const ctx = this.ctx;
    if (!ctx) return;
    ctx.setTransform(this.dpr, 0, 0, this.dpr, 0, 0);
    ctx.clearRect(0, 0, cssWidth, cssHeight);

    const colors = {
      bg: cssVarOr('--qw-chart-bg', 'transparent'),
      grid: cssVarOr('--qw-border-subtle', 'rgba(148,180,214,0.1)'),
      axis: cssVarOr('--qw-border-strong', 'rgba(148,180,214,0.28)'),
      text: cssVarOr('--qw-text-muted', '#9aa9bd'),
      textStrong: cssVarOr('--qw-text', '#e8eef6'),
      crosshair: cssVarOr('--qw-border-accent', 'rgba(87,227,194,0.42)'),
    };

    if (colors.bg !== 'transparent') {
      ctx.fillStyle = colors.bg;
      ctx.fillRect(0, 0, cssWidth, cssHeight);
    }

    const visible = this.visibleSeries();
    const { xDomain, yDomain, isLog } = this.computeDomains(visible);
    const showYLabel = !!this.options.yLabel;
    const plot = {
      left: 56,
      right: cssWidth - 16,
      top: 14,
      bottom: cssHeight - 30,
      width: 0,
      height: 0,
    };
    plot.width = Math.max(10, plot.right - plot.left);
    plot.height = Math.max(10, plot.bottom - plot.top);

    this.lastRenderState = { plot, xDomain, yDomain, visibleSeries: visible };

    ctx.font = '11px ui-monospace, SFMono-Regular, Menlo, Consolas, monospace';
    ctx.textBaseline = 'middle';

    if (!xDomain || !yDomain) {
      ctx.fillStyle = colors.text;
      ctx.textAlign = 'center';
      ctx.fillText(this.options.emptyText, plot.left + plot.width / 2, plot.top + plot.height / 2);
      // Still draw the frame so the panel doesn't collapse visually.
      ctx.strokeStyle = colors.grid;
      ctx.lineWidth = 1;
      ctx.strokeRect(plot.left + 0.5, plot.top + 0.5, plot.width, plot.height);
      this.fallbackEl.innerHTML = `<p class="qw-linechart-empty">${escapeText(this.options.emptyText)}</p>`;
      this.tooltip.hidden = true;
      return;
    }

    const [xMin, xMax] = xDomain;
    const [yMin, yMax] = yDomain;
    const xToPx = (x: number): number => plot.left + ((x - xMin) / (xMax - xMin)) * plot.width;
    const yToPx = (y: number): number => {
      const v = isLog ? Math.log10(y) : y;
      return plot.bottom - ((v - yMin) / (yMax - yMin)) * plot.height;
    };

    // Horizontal grid + Y ticks.
    const yTicks = linearTicks(yMin, yMax, this.options.yTickCount);
    ctx.lineWidth = 1;
    ctx.textAlign = 'right';
    for (const t of yTicks) {
      if (t < yMin - 1e-9 || t > yMax + 1e-9) continue;
      const py = plot.bottom - ((t - yMin) / (yMax - yMin)) * plot.height;
      ctx.strokeStyle = colors.grid;
      ctx.beginPath();
      ctx.moveTo(plot.left, Math.round(py) + 0.5);
      ctx.lineTo(plot.right, Math.round(py) + 0.5);
      ctx.stroke();
      const labelValue = isLog ? Math.pow(10, t) : t;
      ctx.fillStyle = colors.text;
      ctx.fillText(this.formatYLabel(labelValue, isLog), plot.left - 8, py);
    }

    // Vertical grid + X ticks.
    const xTicks = linearTicks(xMin, xMax, this.options.xTickCount);
    ctx.textAlign = 'center';
    ctx.textBaseline = 'top';
    for (const t of xTicks) {
      if (t < xMin - 1e-9 || t > xMax + 1e-9) continue;
      const px = xToPx(t);
      ctx.strokeStyle = colors.grid;
      ctx.beginPath();
      ctx.moveTo(Math.round(px) + 0.5, plot.top);
      ctx.lineTo(Math.round(px) + 0.5, plot.bottom);
      ctx.stroke();
      ctx.fillStyle = colors.text;
      ctx.fillText(this.formatX(t), px, plot.bottom + 7);
    }

    // Axis lines.
    ctx.strokeStyle = colors.axis;
    ctx.beginPath();
    ctx.moveTo(plot.left + 0.5, plot.top);
    ctx.lineTo(plot.left + 0.5, plot.bottom + 0.5);
    ctx.lineTo(plot.right, plot.bottom + 0.5);
    ctx.stroke();

    // Axis captions.
    if (this.options.xLabel) {
      ctx.fillStyle = colors.text;
      ctx.textAlign = 'right';
      ctx.textBaseline = 'bottom';
      ctx.fillText(this.options.xLabel, plot.right, cssHeight - 1);
    }
    if (showYLabel) {
      ctx.save();
      ctx.fillStyle = colors.text;
      ctx.textAlign = 'left';
      ctx.textBaseline = 'top';
      ctx.translate(4, plot.top + 2);
      ctx.fillText(this.options.yLabel, 0, 0);
      ctx.restore();
    }

    // Series paths.
    for (const s of visible) {
      const filtered = isLog ? s.points.filter((p) => isFinitePoint(p) && p.y > 0) : s.points.filter(isFinitePoint);
      if (!filtered.length) continue;
      const pts = downsample(filtered);
      ctx.save();
      ctx.beginPath();
      ctx.rect(plot.left, plot.top - 2, plot.width, plot.height + 4);
      ctx.clip();
      ctx.strokeStyle = s.color;
      ctx.lineWidth = s.dashed ? 1.5 : 2;
      ctx.lineJoin = 'round';
      ctx.lineCap = 'round';
      if (s.dashed) ctx.setLineDash([5, 4]);
      else ctx.setLineDash([]);

      const toXY = (p: ChartPoint): [number, number] => [xToPx(p.x), yToPx(p.y)];
      ctx.beginPath();
      const mode = this.options.interpolation;
      if (pts.length === 1) {
        const [px, py] = toXY(pts[0]);
        ctx.arc(px, py, 3, 0, Math.PI * 2);
        ctx.fillStyle = s.color;
        ctx.fill();
      } else if (mode === 'step') {
        let prev = toXY(pts[0]);
        ctx.moveTo(prev[0], prev[1]);
        for (let i = 1; i < pts.length; i += 1) {
          const cur = toXY(pts[i]);
          ctx.lineTo(cur[0], prev[1]);
          ctx.lineTo(cur[0], cur[1]);
          prev = cur;
        }
        ctx.stroke();
      } else if (mode === 'smooth' && pts.length > 2) {
        const first = toXY(pts[0]);
        ctx.moveTo(first[0], first[1]);
        for (let i = 1; i < pts.length - 1; i += 1) {
          const cur = toXY(pts[i]);
          const next = toXY(pts[i + 1]);
          ctx.quadraticCurveTo(cur[0], cur[1], (cur[0] + next[0]) / 2, (cur[1] + next[1]) / 2);
        }
        const lastP = toXY(pts[pts.length - 1]);
        ctx.lineTo(lastP[0], lastP[1]);
        ctx.stroke();
      } else {
        const first = toXY(pts[0]);
        ctx.moveTo(first[0], first[1]);
        for (let i = 1; i < pts.length; i += 1) {
          const cur = toXY(pts[i]);
          ctx.lineTo(cur[0], cur[1]);
        }
        ctx.stroke();
      }

      if (this.options.showPoints && pts.length <= 120) {
        ctx.fillStyle = s.color;
        for (const p of pts) {
          const [px, py] = toXY(p);
          ctx.beginPath();
          ctx.arc(px, py, 2.2, 0, Math.PI * 2);
          ctx.fill();
        }
      }

      // End marker for the latest point.
      const lastPt = pts[pts.length - 1];
      const [lx, ly] = toXY(lastPt);
      ctx.fillStyle = s.color;
      ctx.beginPath();
      ctx.arc(lx, ly, 3, 0, Math.PI * 2);
      ctx.fill();
      ctx.restore();
    }

    // Hover crosshair + markers.
    if (this.hover.x !== null) {
      const hx = this.hover.x;
      if (hx >= xMin && hx <= xMax) {
        const px = xToPx(hx);
        ctx.save();
        ctx.strokeStyle = colors.crosshair;
        ctx.lineWidth = 1;
        ctx.setLineDash([3, 3]);
        ctx.beginPath();
        ctx.moveTo(Math.round(px) + 0.5, plot.top);
        ctx.lineTo(Math.round(px) + 0.5, plot.bottom);
        ctx.stroke();
        ctx.setLineDash([]);
        for (const s of visible) {
          const p = nearestPointByX(s.points.filter((q) => isFinitePoint(q) && (!isLog || q.y > 0)), hx);
          if (!p) continue;
          const [mx, my] = [xToPx(p.x), yToPx(p.y)];
          ctx.fillStyle = s.color;
          ctx.strokeStyle = cssVarOr('--qw-bg-surface', '#0f1620');
          ctx.lineWidth = 2;
          ctx.beginPath();
          ctx.arc(mx, my, 4, 0, Math.PI * 2);
          ctx.fill();
          ctx.stroke();
        }
        ctx.restore();
      }
    }

    this.renderFallback(visible, xDomain, yDomain);
  }

  private formatYLabel(value: number, isLog: boolean): string {
    if (isLog) {
      // Values are already exponentiated; show compact notation.
      if (value >= 1e4 || value < 1e-3) return value.toExponential(0).replace('e+', 'e');
      if (value >= 100) return value.toFixed(0);
      if (value >= 1) return value.toFixed(1).replace(/\.0$/, '');
      return value.toPrecision(2);
    }
    return defaultFormat(value);
  }

  private formatX(value: number): string {
    if (this.options.xFormatter) return this.options.xFormatter(value);
    if (Math.abs(value) >= 1000) return value.toLocaleString('en-US', { maximumFractionDigits: 0 });
    return Number.isInteger(value) ? String(value) : value.toFixed(1);
  }

  private formatValue(value: number, series: ChartSeries): string {
    if (this.options.valueFormatter) return this.options.valueFormatter(value, series);
    return defaultFormat(value);
  }

  private updateHover(px: number, py: number): void {
    const { plot, xDomain } = this.lastRenderState;
    if (!xDomain || plot.width <= 0) return;
    if (px < plot.left - 4 || px > plot.right + 4 || py < plot.top - 8 || py > plot.bottom + 8) {
      if (this.hover.x !== null) {
        this.hover.x = null;
        this.tooltip.hidden = true;
        this.render();
      }
      return;
    }
    const ratio = Math.max(0, Math.min(1, (px - plot.left) / plot.width));
    const x = xDomain[0] + ratio * (xDomain[1] - xDomain[0]);
    this.hover = { x, px, py };
    this.render();
    this.positionTooltip(x, px, py);
  }

  private positionTooltip(x: number, px: number, py: number): void {
    const visible = this.lastRenderState.visibleSeries;
    if (!visible.length) return;
    let nearestX = x;
    let bestDist = Infinity;
    for (const s of visible) {
      const p = nearestPointByX(s.points.filter(isFinitePoint), x);
      if (p && Math.abs(p.x - x) < bestDist) {
        bestDist = Math.abs(p.x - x);
        nearestX = p.x;
      }
    }
    const rows: string[] = [];
    for (const s of visible) {
      const p = nearestPointByX(s.points.filter(isFinitePoint), nearestX);
      if (!p) continue;
      // Only show points at (or essentially at) the nearest sampled step.
      if (Math.abs(p.x - nearestX) > Math.max(1e-9, (this.lastRenderState.xDomain ? (this.lastRenderState.xDomain[1] - this.lastRenderState.xDomain[0]) * 0.02 : 1))) continue;
      rows.push(
        `<div class="qw-tooltip-row"><span class="qw-tooltip-dot" style="background:${escapeAttr(s.color)}"></span><span class="qw-tooltip-label">${escapeText(s.label)}</span><span class="qw-tooltip-value">${escapeText(this.formatValue(p.y, s))}</span></div>`,
      );
    }
    if (!rows.length) {
      this.tooltip.hidden = true;
      return;
    }
    this.tooltip.innerHTML = `<div class="qw-tooltip-head">${escapeText(this.options.xLabel)} ${escapeText(this.formatX(nearestX))}</div>${rows.join('')}`;
    this.tooltip.hidden = false;
    const wrapRect = this.canvasWrap.getBoundingClientRect();
    const tipRect = this.tooltip.getBoundingClientRect();
    const anchorX = px;
    const anchorY = py;
    let left = anchorX + 14;
    if (left + tipRect.width > wrapRect.width - 4) left = anchorX - tipRect.width - 14;
    left = Math.max(4, left);
    let top = anchorY - tipRect.height - 10;
    if (top < 4) top = anchorY + 16;
    top = Math.max(4, Math.min(wrapRect.height - tipRect.height - 4, top));
    this.tooltip.style.left = `${left}px`;
    this.tooltip.style.top = `${top}px`;
  }

  private buildAriaLabel(): string {
    const visible = this.visibleSeries();
    let points = 0;
    for (const s of visible) points += s.points.length;
    return `${this.options.ariaLabel}. ${visible.length} series, ${points} data points. ${this.options.scale} scale.`;
  }

  private renderFallback(visible: InternalSeries[], xDomain: [number, number], yDomain: [number, number]): void {
    const parts: string[] = [];
    parts.push('<table class="qw-sr-only qw-linechart-table"><caption>' + escapeText(this.options.ariaLabel) + ' summary</caption>');
    parts.push('<thead><tr><th scope="col">Series</th><th scope="col">Points</th><th scope="col">Latest</th><th scope="col">Min</th><th scope="col">Max</th></tr></thead><tbody>');
    for (const s of visible) {
      let min = Infinity;
      let max = -Infinity;
      let latest: number | null = null;
      for (const p of s.points) {
        if (!isFinitePoint(p)) continue;
        if (p.y < min) min = p.y;
        if (p.y > max) max = p.y;
        latest = p.y;
      }
      parts.push(
        `<tr><th scope="row">${escapeText(s.label)}</th><td>${s.points.length}</td><td>${latest === null ? '—' : escapeText(defaultFormat(latest))}</td><td>${Number.isFinite(min) ? escapeText(defaultFormat(min)) : '—'}</td><td>${Number.isFinite(max) ? escapeText(defaultFormat(max)) : '—'}</td></tr>`,
      );
    }
    parts.push('</tbody></table>');
    // Sampled data rows (at most 24) inside a collapsed <details> for sighted keyboard users.
    const primary = visible[0];
    if (primary && primary.points.length) {
      const stride = Math.max(1, Math.ceil(primary.points.length / 24));
      const rows: string[] = [];
      for (let i = 0; i < primary.points.length; i += stride) {
        const p = primary.points[i];
        if (!isFinitePoint(p)) continue;
        rows.push(`<tr><td>${escapeText(this.formatX(p.x))}</td><td>${escapeText(defaultFormat(p.y))}</td></tr>`);
      }
      parts.push(
        `<details class="qw-linechart-details"><summary>Data table (${primary.label})</summary><div class="qw-linechart-table-wrap"><table class="qw-data-table"><thead><tr><th>${escapeText(this.options.xLabel)}</th><th>Value</th></tr></thead><tbody>${rows.join('')}</tbody></table></div></details>`,
      );
    }
    void xDomain;
    void yDomain;
    this.fallbackEl.innerHTML = parts.join('');
  }

  /** Export the currently visible data as CSV text. */
  toCsv(): string {
    const visible = this.visibleSeries();
    const header = ['series', 'x', 'y'];
    const lines = [header.join(',')];
    for (const s of visible) {
      for (const p of s.points) {
        if (!isFinitePoint(p)) continue;
        lines.push([JSON.stringify(s.label), p.x, p.y].join(','));
      }
    }
    return lines.join('\n');
  }

  destroy(): void {
    if (this.destroyed) return;
    this.destroyed = true;
    if (this.rafId) {
      if (typeof cancelAnimationFrame !== 'undefined') cancelAnimationFrame(this.rafId as number);
      clearTimeout(this.rafId as unknown as ReturnType<typeof setTimeout>);
    }
    this.resizeObserver?.disconnect();
    this.themeObserver?.disconnect();
    for (const [type, handler] of this.pointerBound) {
      if (type === 'resize') window.removeEventListener(type, handler);
      else this.canvas.removeEventListener(type, handler);
    }
    this.pointerBound = [];
    this.root.remove();
  }

  get element(): HTMLElement {
    return this.root;
  }
}

function escapeText(text: string): string {
  return text.replace(/&/g, '&amp;').replace(/</g, '&lt;').replace(/>/g, '&gt;');
}
function escapeAttr(text: string): string {
  return escapeText(text).replace(/"/g, '&quot;');
}

export type { LineChart as default };

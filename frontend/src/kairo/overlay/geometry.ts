// Pure geometry for the overlay renderer: arrows, charts, diagrams, text
// metrics. Text metrics and diagram node sizes mirror
// src/kairo/eyes/draw/layout.py so Python layouts and SVG agree.

import type { ChartData, DiagramData } from '../protocol/types';

export interface Box {
  x: number;
  y: number;
  w: number;
  h: number;
}

export function rectFromPoints(p: number[]): Box {
  const [x1, y1, x2, y2] = p;
  return { x: Math.min(x1, x2), y: Math.min(y1, y2), w: Math.abs(x2 - x1), h: Math.abs(y2 - y1) };
}

const NARROW = new Set("il.,:;'!|`ijtf()[]{} ");
const WIDE = new Set('mwMW@%&');

function charEm(ch: string): number {
  const code = ch.codePointAt(0) ?? 0;
  if ((code >= 0x1100 && code <= 0x115f) || (code >= 0x2e80 && code <= 0xa4cf) || (code >= 0xac00 && code <= 0xd7a3) || (code >= 0xf900 && code <= 0xfaff) || (code >= 0xff00 && code <= 0xff60)) return 1;
  if (ch === ' ') return 0.28;
  if (NARROW.has(ch)) return 0.32;
  if (WIDE.has(ch)) return 0.86;
  if (ch !== ch.toLowerCase()) return 0.66;
  if (ch >= '0' && ch <= '9') return 0.56;
  return 0.53;
}

export function textWidth(text: string, fontPx: number): number {
  let em = 0;
  for (const ch of text) em += charEm(ch);
  return em * fontPx;
}

export function nodeSize(label: string): { w: number; h: number } {
  return { w: Math.min(Math.max(textWidth(label, 14) + 28, 72), 220), h: 40 };
}

/** Arrowhead triangle at the tip of the segment (x1,y1)->(x2,y2). */
export function arrowHead(x1: number, y1: number, x2: number, y2: number, width: number): string {
  const len = Math.max(14, width * 3.6);
  const ang = Math.atan2(y2 - y1, x2 - x1);
  const spread = (28 * Math.PI) / 180;
  const p = (a: number) => `${r(x2 - len * Math.cos(a))},${r(y2 - len * Math.sin(a))}`;
  return `${r(x2)},${r(y2)} ${p(ang - spread)} ${p(ang + spread)}`;
}

/** The shaft stops inside the head so a thick stroke never pokes through the tip. */
export function shaftEnd(x1: number, y1: number, x2: number, y2: number, width: number): [number, number] {
  const len = Math.hypot(x2 - x1, y2 - y1) || 1;
  const back = Math.min(len, Math.max(14, width * 3.6) * 0.6);
  return [r(x2 - ((x2 - x1) / len) * back), r(y2 - ((y2 - y1) / len) * back)];
}

export const r = (v: number) => Math.round(v * 100) / 100;

export const SERIES_COLORS = ['#7c5cff', '#2dd4bf', '#f59e0b', '#f472b6', '#60a5fa', '#a3e635', '#fb7185', '#c084fc'];

export function seriesColor(i: number, first: string): string {
  return i === 0 ? first : SERIES_COLORS[i % SERIES_COLORS.length];
}

export interface ChartLayout {
  plot: Box;
  min: number;
  max: number;
  ticks: number[];
  y: (v: number) => number;
  bars: { x: number; y: number; w: number; h: number; series: number; label: number; value: number }[];
  lines: { series: number; points: [number, number][] }[];
  slices: { path: string; label: number; value: number; mid: [number, number] }[];
  labelX: number[];
}

/** Round tick step (1, 2, 2.5, 5 x 10^n) giving about `count` ticks. */
export function niceTicks(min: number, max: number, count = 4): number[] {
  if (min === max) max = min + 1;
  const raw = (max - min) / count;
  const mag = Math.pow(10, Math.floor(Math.log10(raw)));
  const step = [1, 2, 2.5, 5, 10].map((m) => m * mag).find((s) => s >= raw) ?? 10 * mag;
  const start = Math.floor(min / step) * step;
  const ticks: number[] = [];
  for (let v = start; v <= max + step * 1e-9; v += step) ticks.push(Math.round(v / step) * step);
  if (ticks[ticks.length - 1] < max) ticks.push(ticks[ticks.length - 1] + step);
  return ticks;
}

export function chartLayout(data: ChartData, card: Box): ChartLayout {
  const top = card.y + (data.title ? 44 : 16);
  const legend = data.series.length > 1 ? 22 : 0;
  const plot: Box = { x: card.x + 48, y: top, w: Math.max(10, card.w - 64), h: Math.max(10, card.y + card.h - top - 36 - legend) };
  const out: ChartLayout = { plot, min: 0, max: 1, ticks: [], y: () => 0, bars: [], lines: [], slices: [], labelX: [] };
  const n = data.labels.length;
  if (data.type === 'pie') {
    const vals = data.series[0]?.values ?? [];
    const total = vals.reduce((a, b) => a + b, 0) || 1;
    const cx = card.x + card.w * 0.36;
    const cy = top + (card.y + card.h - top) / 2 - 4;
    const rad = Math.max(8, Math.min(card.w * 0.3, (card.y + card.h - top) / 2 - 12));
    let a0 = -Math.PI / 2;
    vals.forEach((v, i) => {
      const a1 = a0 + (v / total) * Math.PI * 2;
      const large = a1 - a0 > Math.PI ? 1 : 0;
      const p0 = [cx + rad * Math.cos(a0), cy + rad * Math.sin(a0)];
      const p1 = [cx + rad * Math.cos(a1), cy + rad * Math.sin(a1)];
      const full = v / total >= 0.9999;
      const path = full
        ? `M ${r(cx - rad)} ${r(cy)} A ${r(rad)} ${r(rad)} 0 1 1 ${r(cx + rad)} ${r(cy)} A ${r(rad)} ${r(rad)} 0 1 1 ${r(cx - rad)} ${r(cy)} Z`
        : `M ${r(cx)} ${r(cy)} L ${r(p0[0])} ${r(p0[1])} A ${r(rad)} ${r(rad)} 0 ${large} 1 ${r(p1[0])} ${r(p1[1])} Z`;
      const am = (a0 + a1) / 2;
      if (v > 0) out.slices.push({ path, label: i, value: v, mid: [r(cx + rad * 0.62 * Math.cos(am)), r(cy + rad * 0.62 * Math.sin(am))] });
      a0 = a1;
    });
    return out;
  }
  const all = data.series.flatMap((s) => s.values);
  const lo = Math.min(0, ...all);
  const hi = Math.max(0, ...all);
  const ticks = niceTicks(lo, hi);
  out.min = ticks[0];
  out.max = ticks[ticks.length - 1];
  out.ticks = ticks;
  const span = out.max - out.min || 1;
  out.y = (v: number) => r(plot.y + plot.h - ((v - out.min) / span) * plot.h);
  const band = plot.w / Math.max(1, n);
  out.labelX = data.labels.map((_, i) => r(plot.x + band * (i + 0.5)));
  if (data.type === 'bar') {
    const groupW = band * 0.72;
    const barW = groupW / data.series.length;
    const zero = out.y(0);
    data.series.forEach((s, si) =>
      s.values.forEach((v, li) => {
        const x = plot.x + band * li + (band - groupW) / 2 + barW * si;
        const yv = out.y(v);
        out.bars.push({ x: r(x + barW * 0.06), y: Math.min(yv, zero), w: r(barW * 0.88), h: r(Math.abs(zero - yv)), series: si, label: li, value: v });
      }),
    );
  } else {
    data.series.forEach((s, si) => out.lines.push({ series: si, points: s.values.map((v, li) => [out.labelX[li], out.y(v)]) }));
  }
  return out;
}

export function fmt(v: number): string {
  const a = Math.abs(v);
  if (a >= 1e9) return `${r(v / 1e9)}B`;
  if (a >= 1e6) return `${r(v / 1e6)}M`;
  if (a >= 1e4) return `${r(v / 1e3)}k`;
  return `${Math.round(v * 100) / 100}`;
}

/** Point where the segment from a node centre towards `to` leaves the node box. */
export function nodeExit(cx: number, cy: number, w: number, h: number, tx: number, ty: number): [number, number] {
  const dx = tx - cx;
  const dy = ty - cy;
  if (!dx && !dy) return [cx, cy];
  const t = Math.min(dx ? w / 2 / Math.abs(dx) : Infinity, dy ? h / 2 / Math.abs(dy) : Infinity);
  return [r(cx + dx * t), r(cy + dy * t)];
}

export function diagramEdges(data: DiagramData): { from: string; to: string; label: string; x1: number; y1: number; x2: number; y2: number }[] {
  const byId = new Map(data.nodes.map((n) => [n.id, n]));
  const out = [];
  for (const e of data.edges) {
    const a = byId.get(e.from);
    const b = byId.get(e.to);
    if (!a || !b || a === b) continue;
    const sa = nodeSize(a.label);
    const sb = nodeSize(b.label);
    const [x1, y1] = nodeExit(a.x, a.y, sa.w + 4, sa.h + 4, b.x, b.y);
    const [x2, y2] = nodeExit(b.x, b.y, sb.w + 8, sb.h + 8, a.x, a.y);
    out.push({ from: e.from, to: e.to, label: e.label ?? '', x1, y1, x2, y2 });
  }
  return out;
}

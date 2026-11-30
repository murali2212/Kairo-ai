// DrawCommand -> animated SVG. Pure: no state, no timers; animations are CSS
// (overlay.css). All coordinates are virtual-desktop pixels: the overlay's
// <svg viewBox> maps them onto the window.

import type { CSSProperties, ReactElement } from 'react';
import type { ChartData, DiagramData, DrawCommand, StepData } from '../protocol/types';
import {
  arrowHead,
  chartLayout,
  diagramEdges,
  fmt,
  nodeSize,
  r,
  rectFromPoints,
  seriesColor,
  shaftEnd,
} from './geometry';

export interface RenderHandlers {
  onStep?: (direction: 'next' | 'back', cmd: DrawCommand) => void;
  onClose?: (cmd: DrawCommand) => void;
}

const SAFE_COLOR = /^#[0-9a-fA-F]{3,8}$/;
const color = (c: string) => (SAFE_COLOR.test(c) ? c : '#7c5cff');
const num = (v: unknown, d = 0) => (typeof v === 'number' && Number.isFinite(v) ? v : d);

export function renderCommand(cmd: DrawCommand, h: RenderHandlers = {}): ReactElement | null {
  const c = color(cmd.color);
  const w = Math.min(24, Math.max(1, num(cmd.width, 4)));
  const p = (cmd.points ?? []).map((v) => num(v));
  const common = { 'data-id': cmd.id, 'data-kind': cmd.kind } as Record<string, string>;
  switch (cmd.kind) {
    case 'arrow': {
      if (p.length < 4) return null;
      const [x1, y1, x2, y2] = p;
      const [sx, sy] = shaftEnd(x1, y1, x2, y2, w);
      const d = `M ${r(x1)} ${r(y1)} L ${sx} ${sy}`;
      return (
        <g className="k-arrow" {...common}>
          <path d={d} stroke="rgba(0,0,0,0.45)" strokeWidth={w + 4} strokeLinecap="round" fill="none" pathLength={1} className="k-draw" />
          <path d={d} stroke={c} strokeWidth={w} strokeLinecap="round" fill="none" pathLength={1} className="k-draw" />
          <polygon points={arrowHead(x1, y1, x2, y2, w)} fill={c} stroke="rgba(0,0,0,0.35)" strokeWidth={1.5} strokeLinejoin="round" className="k-head" />
          {cmd.label && <Label x={x1} y={y1 + 14} text={cmd.label} color={c} />}
        </g>
      );
    }
    case 'circle': {
      if (p.length < 4) return null;
      const b = rectFromPoints(p);
      return (
        <g className="k-circle" {...common}>
          <ellipse cx={r(b.x + b.w / 2)} cy={r(b.y + b.h / 2)} rx={r(b.w / 2)} ry={r(b.h / 2)} stroke={c} strokeWidth={w} fill="none" pathLength={1} className="k-draw" />
          {cmd.label && <Label x={b.x} y={b.y + b.h + 8} text={cmd.label} color={c} />}
        </g>
      );
    }
    case 'box': {
      if (p.length < 4) return null;
      const b = rectFromPoints(p);
      return (
        <g className="k-box" {...common}>
          <rect x={r(b.x)} y={r(b.y)} width={r(b.w)} height={r(b.h)} rx={8} stroke={c} strokeWidth={w} fill="none" pathLength={1} className="k-draw" />
          {cmd.label && <Label x={b.x} y={b.y + b.h + 8} text={cmd.label} color={c} />}
        </g>
      );
    }
    case 'highlight': {
      if (p.length < 4) return null;
      const b = rectFromPoints(p);
      return (
        <g className="k-highlight" {...common}>
          <rect x={r(b.x)} y={r(b.y)} width={r(b.w)} height={r(b.h)} rx={6} fill={c} fillOpacity={0.2} stroke={c} strokeWidth={2} className="k-pulse" />
        </g>
      );
    }
    case 'text': {
      if (p.length < 2) return null;
      const b = p.length >= 4 ? rectFromPoints(p) : null;
      return (
        <g className="k-text" {...common}>
          <Label x={b ? b.x : p[0]} y={b ? b.y : p[1]} w={b?.w} h={b?.h} text={cmd.label} color={c} />
        </g>
      );
    }
    case 'path': {
      if (p.length < 4) return null;
      const pts: string[] = [];
      for (let i = 0; i + 1 < p.length; i += 2) pts.push(`${r(p[i])},${r(p[i + 1])}`);
      return (
        <g className="k-path" {...common}>
          <polyline points={pts.join(' ')} stroke={c} strokeWidth={w} strokeLinecap="round" strokeLinejoin="round" fill="none" pathLength={1} className="k-draw" />
        </g>
      );
    }
    case 'chart':
      return p.length < 4 ? null : <Chart cmd={cmd} color={c} common={common} />;
    case 'diagram':
      return p.length < 4 ? null : <Diagram cmd={cmd} color={c} common={common} />;
    case 'step':
      return p.length < 4 ? null : <Step cmd={cmd} color={c} common={common} h={h} />;
    default:
      return null;
  }
}

function Label({ x, y, w, h, text, color: c }: { x: number; y: number; w?: number; h?: number; text: string; color: string }) {
  const width = w ?? 340;
  const height = h ?? 120;
  return (
    <foreignObject x={r(x)} y={r(y)} width={r(width)} height={r(height)} className="k-fade" style={{ overflow: 'visible' }}>
      <div className="k-label" style={{ borderColor: c, maxWidth: w ? undefined : 320 } as CSSProperties}>
        {text}
      </div>
    </foreignObject>
  );
}

function Card({ x, y, w, h, title, children }: { x: number; y: number; w: number; h: number; title?: string; children: React.ReactNode }) {
  return (
    <g className="k-card">
      <rect x={r(x)} y={r(y)} width={r(w)} height={r(h)} rx={14} className="k-card-bg" />
      {title && (
        <text x={r(x + 16)} y={r(y + 28)} className="k-card-title">
          {title}
        </text>
      )}
      {children}
    </g>
  );
}

function Chart({ cmd, color: c, common }: { cmd: DrawCommand; color: string; common: Record<string, string> }) {
  const data = cmd.data as unknown as ChartData;
  if (!data || !Array.isArray(data.labels) || !Array.isArray(data.series)) return null;
  const card = rectFromPoints(cmd.points);
  const L = chartLayout(data, card);
  const legendY = card.y + card.h - 14;
  return (
    <g className={`k-chart k-chart-${data.type}`} {...common}>
      <Card x={card.x} y={card.y} w={card.w} h={card.h} title={data.title}>
        {data.type !== 'pie' && (
          <g className="k-axis">
            {L.ticks.map((t) => (
              <g key={t}>
                <line x1={L.plot.x} x2={r(L.plot.x + L.plot.w)} y1={L.y(t)} y2={L.y(t)} className={t === 0 ? 'k-zero' : 'k-grid'} />
                <text x={r(L.plot.x - 8)} y={r(L.y(t) + 4)} textAnchor="end" className="k-tick">
                  {fmt(t)}
                </text>
              </g>
            ))}
            {data.labels.map((lb, i) => (
              <text key={i} x={L.labelX[i]} y={r(L.plot.y + L.plot.h + 18)} textAnchor="middle" className="k-tick">
                {lb.length > 12 ? `${lb.slice(0, 11)}…` : lb}
              </text>
            ))}
          </g>
        )}
        {L.bars.map((b, i) => (
          <rect key={i} x={b.x} y={b.y} width={b.w} height={b.h} rx={3} fill={seriesColor(b.series, c)} className="k-bar" style={{ animationDelay: `${b.label * 40}ms` }}>
            <title>{`${data.series[b.series].name}: ${data.labels[b.label]} = ${b.value}`}</title>
          </rect>
        ))}
        {L.lines.map((ln) => (
          <g key={ln.series}>
            <polyline points={ln.points.map(([x, y]) => `${x},${y}`).join(' ')} stroke={seriesColor(ln.series, c)} strokeWidth={3} fill="none" strokeLinejoin="round" strokeLinecap="round" pathLength={1} className="k-draw" />
            {ln.points.map(([x, y], i) => (
              <circle key={i} cx={x} cy={y} r={4} fill={seriesColor(ln.series, c)} className="k-head" />
            ))}
          </g>
        ))}
        {L.slices.map((s, i) => (
          <g key={i} className="k-slice" style={{ animationDelay: `${i * 60}ms` }}>
            <path d={s.path} fill={seriesColor(s.label, c)} stroke="rgba(16,16,28,0.9)" strokeWidth={2} />
          </g>
        ))}
        {data.type === 'pie' &&
          data.labels.map((lb, i) => (
            <g key={i}>
              <rect x={r(card.x + card.w * 0.7)} y={r(card.y + 52 + i * 22)} width={12} height={12} rx={3} fill={seriesColor(i, c)} />
              <text x={r(card.x + card.w * 0.7 + 18)} y={r(card.y + 62 + i * 22)} className="k-tick k-legend">
                {`${lb} (${fmt(data.series[0].values[i])})`}
              </text>
            </g>
          ))}
        {data.type !== 'pie' &&
          data.series.length > 1 &&
          data.series.map((s, i) => (
            <g key={i}>
              <rect x={r(card.x + 16 + i * 110)} y={r(legendY - 10)} width={12} height={12} rx={3} fill={seriesColor(i, c)} />
              <text x={r(card.x + 34 + i * 110)} y={r(legendY)} className="k-tick k-legend">
                {s.name.length > 12 ? `${s.name.slice(0, 11)}…` : s.name}
              </text>
            </g>
          ))}
      </Card>
    </g>
  );
}

function Diagram({ cmd, color: c, common }: { cmd: DrawCommand; color: string; common: Record<string, string> }) {
  const data = cmd.data as unknown as DiagramData;
  if (!data || !Array.isArray(data.nodes)) return null;
  const card = rectFromPoints(cmd.points);
  const markerId = `k-head-${cmd.id.replace(/[^A-Za-z0-9_-]/g, '_')}`;
  return (
    <g className="k-diagram" {...common}>
      <defs>
        <marker id={markerId} viewBox="0 0 10 10" refX="9" refY="5" markerWidth="7" markerHeight="7" orient="auto-start-reverse">
          <path d="M 0 0 L 10 5 L 0 10 z" fill={c} />
        </marker>
      </defs>
      <Card x={card.x} y={card.y} w={card.w} h={card.h} title={data.title}>
        {diagramEdges(data).map((e, i) => (
          <g key={i} className="k-edge" style={{ animationDelay: `${150 + i * 50}ms` }}>
            <line x1={e.x1} y1={e.y1} x2={e.x2} y2={e.y2} stroke={c} strokeWidth={2} markerEnd={`url(#${markerId})`} />
            {e.label && (
              <text x={r((e.x1 + e.x2) / 2)} y={r((e.y1 + e.y2) / 2 - 6)} textAnchor="middle" className="k-tick">
                {e.label}
              </text>
            )}
          </g>
        ))}
        {data.nodes.map((n, i) => {
          const s = nodeSize(n.label);
          return (
            <g key={n.id} className="k-node" style={{ animationDelay: `${i * 50}ms` }} data-node={n.id}>
              <rect x={r(n.x - s.w / 2)} y={r(n.y - s.h / 2)} width={r(s.w)} height={s.h} rx={10} className="k-node-bg" stroke={c} />
              <text x={r(n.x)} y={r(n.y + 5)} textAnchor="middle" className="k-node-label">
                {n.label}
              </text>
            </g>
          );
        })}
      </Card>
    </g>
  );
}

function Step({ cmd, color: c, common, h }: { cmd: DrawCommand; color: string; common: Record<string, string>; h: RenderHandlers }) {
  const data = cmd.data as unknown as StepData;
  const b = rectFromPoints(cmd.points);
  const index = num(data?.index, 1);
  const total = num(data?.total, 1);
  const last = index >= total;
  return (
    <g className="k-step" {...common}>
      <foreignObject x={r(b.x)} y={r(b.y)} width={r(b.w)} height={r(b.h)} className="k-fade">
        <div className="k-step-card" style={{ borderColor: c }}>
          <div className="k-step-head">
            <span className="k-step-badge" style={{ background: c }}>
              {index}
            </span>
            <span className="k-step-count">
              Step {index} of {total}
            </span>
            <button type="button" className="k-step-close" data-hit="close" aria-label="Close guide" onClick={() => h.onClose?.(cmd)}>
              ×
            </button>
          </div>
          {cmd.label && <div className="k-step-title">{cmd.label}</div>}
          <div className="k-step-text">{typeof data?.text === 'string' ? data.text : ''}</div>
          <div className="k-step-actions" data-hit="actions">
            <button type="button" disabled={index <= 1} onClick={() => h.onStep?.('back', cmd)}>
              Back
            </button>
            <button type="button" className="primary" style={{ background: c }} onClick={() => h.onStep?.('next', cmd)}>
              {last ? 'Done' : 'Next'}
            </button>
          </div>
        </div>
      </foreignObject>
    </g>
  );
}

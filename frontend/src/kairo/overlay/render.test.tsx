import { renderToStaticMarkup } from 'react-dom/server';
import { describe, expect, it, vi } from 'vitest';
import type { DrawCommand } from '../protocol/types';
import { arrowHead, chartLayout, diagramEdges, niceTicks, nodeExit, nodeSize, shaftEnd, textWidth } from './geometry';
import { hitRects, sameRects } from './hit';
import { renderCommand } from './render';

const base = (kind: DrawCommand['kind'], points: number[], extra: Partial<DrawCommand> = {}): DrawCommand => ({
  id: `${kind}_1`,
  kind,
  points,
  label: '',
  color: '#7c5cff',
  width: 4,
  ttl_ms: 0,
  data: {},
  ...extra,
});

const html = (cmd: DrawCommand) => renderToStaticMarkup(<svg>{renderCommand(cmd)}</svg>);
const count = (s: string, needle: string) => s.split(needle).length - 1;

const CHART: DrawCommand = base('chart', [100, 100, 620, 420], {
  data: { type: 'bar', title: 'Sales', labels: ['Q1', 'Q2', 'Q3'], series: [{ name: 'A', values: [3, 5, -2] }, { name: 'B', values: [1, 2, 3] }] },
});
const DIAGRAM: DrawCommand = base('diagram', [0, 0, 800, 300], {
  data: {
    title: 'Flow',
    nodes: [
      { id: 'a', label: 'Mic', x: 100, y: 150 },
      { id: 'b', label: 'Speech to text', x: 400, y: 150 },
      { id: 'c', label: 'Brain', x: 700, y: 150 },
    ],
    edges: [{ from: 'a', to: 'b' }, { from: 'b', to: 'c', label: 'text' }, { from: 'a', to: 'zz' }],
  },
});
const STEP: DrawCommand = base('step', [500, 300, 820, 460], { id: 'teach_x:2', label: 'Night light', data: { index: 2, total: 3, text: 'Turn it on' } });

describe('renderCommand', () => {
  it('matches snapshots for every kind', () => {
    const cmds = [
      base('arrow', [100, 400, 300, 200], { label: 'Click' }),
      base('circle', [10, 10, 110, 60], { label: 'here' }),
      base('box', [10, 10, 110, 60]),
      base('highlight', [10, 10, 110, 60]),
      base('text', [50, 50], { label: 'Hello' }),
      base('text', [50, 50, 300, 100], { label: 'Boxed' }),
      base('path', [0, 0, 10, 10, 20, 0]),
      CHART,
      base('chart', [0, 0, 400, 300], { data: { type: 'line', labels: ['a', 'b'], series: [{ name: 's', values: [1, 4] }] } }),
      base('chart', [0, 0, 400, 300], { data: { type: 'pie', labels: ['a', 'b'], series: [{ name: 's', values: [1, 3] }] } }),
      DIAGRAM,
      STEP,
    ];
    for (const c of cmds) expect(html(c)).toMatchSnapshot(`${c.kind}-${c.points.length}`);
  });

  it('draws an arrow as shaft + head pointing at the tip', () => {
    const out = html(base('arrow', [100, 400, 300, 200]));
    expect(count(out, '<path')).toBe(2);
    expect(out).toContain('d="M 100 400 L ');
    expect(out).toContain('<polygon points="300,200 ');
    expect(out).toContain('class="k-draw"');
  });

  it('renders one bar per label and series, ticks and a legend', () => {
    const out = html(CHART);
    expect(count(out, 'class="k-bar"')).toBe(6);
    expect(out).toContain('>Sales</text>');
    expect(out).toContain('>Q2</text>');
    expect(count(out, 'k-legend')).toBe(2);
  });

  it('renders diagram nodes and only valid edges', () => {
    const out = html(DIAGRAM);
    expect(count(out, 'class="k-node"')).toBe(3);
    expect(count(out, 'class="k-edge"')).toBe(2);
    expect(out).toContain('marker-end="url(#k-head-diagram_1)"');
    expect(out).toContain('>text</text>');
  });

  it('renders a step card with Back/Next/close and hit markers', () => {
    const out = html(STEP);
    expect(out).toContain('Step 2 of 3');
    expect(out).toContain('Turn it on');
    expect(out).toContain('data-hit="close"');
    expect(out).toContain('data-hit="actions"');
    expect(out).toContain('>Next</button>');
    const last = html({ ...STEP, data: { index: 3, total: 3, text: 'x' } });
    expect(last).toContain('>Done</button>');
    const first = html({ ...STEP, data: { index: 1, total: 3, text: 'x' } });
    expect(first).toMatch(/<button type="button" disabled="">Back<\/button>/);
  });

  it('step buttons call handlers', () => {
    const onStep = vi.fn();
    const onClose = vi.fn();
    const el = renderCommand(STEP, { onStep, onClose })!;
    // Walk the element tree to the buttons and invoke their onClick props.
    const buttons: { props: { onClick?: () => void; children?: unknown } }[] = [];
    const walk = (n: unknown): void => {
      if (!n || typeof n !== 'object') return;
      if (Array.isArray(n)) return n.forEach(walk);
      const node = n as { type?: unknown; props?: { children?: unknown; onClick?: () => void } };
      if (node.type === 'button') buttons.push(node as never);
      if (typeof node.type === 'function') return walk((node.type as (p: unknown) => unknown)(node.props));
      walk(node.props?.children);
    };
    walk(el);
    expect(buttons).toHaveLength(3);
    buttons.forEach((b) => b.props.onClick?.());
    expect(onClose).toHaveBeenCalledWith(STEP);
    expect(onStep.mock.calls.map((c) => c[0])).toEqual(['back', 'next']);
  });

  it('rejects malformed commands and unsafe colours', () => {
    expect(renderCommand(base('arrow', [1, 2]))).toBeNull();
    expect(renderCommand(base('clear', []))).toBeNull();
    expect(html(base('chart', [0, 0, 1, 1], { data: {} }))).toBe('<svg></svg>');
    for (const k of ['circle', 'box', 'highlight', 'path', 'diagram', 'step'] as const) expect(renderCommand(base(k, [1]))).toBeNull();
    expect(renderCommand(base('text', [1]))).toBeNull();
    const out = html(base('box', [0, 0, 5, 5], { color: 'red;" onload="x' }));
    expect(out).toContain('stroke="#7c5cff"');
    expect(out).not.toContain('onload');
  });
});

describe('overlay geometry', () => {
  it('matches the Python text metrics and node sizes', () => {
    expect(textWidth('ab', 10)).toBeCloseTo(10.6);
    expect(textWidth('漢', 16)).toBe(16);
    expect(nodeSize('A')).toEqual({ w: 72, h: 40 });
    expect(nodeSize('x'.repeat(80)).w).toBe(220);
  });

  it('builds arrow heads and shafts that stop inside the head', () => {
    expect(arrowHead(0, 0, 100, 0, 4).startsWith('100,0 ')).toBe(true);
    const [sx, sy] = shaftEnd(0, 0, 100, 0, 4);
    expect(sx).toBeLessThan(100);
    expect(sy).toBe(0);
  });

  it('computes nice ticks and chart layouts', () => {
    expect(niceTicks(0, 9)).toEqual([0, 2.5, 5, 7.5, 10]);
    expect(niceTicks(-3, 5)).toEqual([-4, -2, 0, 2, 4, 6]);
    expect(niceTicks(2, 2)[0]).toBe(2);
    const L = chartLayout({ type: 'bar', labels: ['a', 'b'], series: [{ name: 's', values: [2, -1] }] }, { x: 0, y: 0, w: 400, h: 300 });
    const zero = L.y(0);
    expect(L.bars[0].y + L.bars[0].h).toBeCloseTo(zero, 1);
    expect(L.bars[1].y).toBeCloseTo(zero, 1);
    const pie = chartLayout({ type: 'pie', labels: ['a', 'b', 'c'], series: [{ name: 's', values: [1, 0, 1] }] }, { x: 0, y: 0, w: 400, h: 300 });
    expect(pie.slices).toHaveLength(2);
    const full = chartLayout({ type: 'pie', labels: ['a'], series: [{ name: 's', values: [5] }] }, { x: 0, y: 0, w: 400, h: 300 });
    expect(full.slices[0].path).toContain(' A ');
  });

  it('routes diagram edges from box edge to box edge', () => {
    expect(nodeExit(0, 0, 100, 40, 200, 0)).toEqual([50, 0]);
    expect(nodeExit(0, 0, 100, 40, 0, 0)).toEqual([0, 0]);
    const edges = diagramEdges(DIAGRAM.data as never);
    expect(edges).toHaveLength(2);
    expect(edges[0].x1).toBeGreaterThan(100);
    expect(edges[0].x2).toBeLessThan(400);
  });

  it('collects hit rectangles with padding and compares them', () => {
    const rects = hitRects([
      { getBoundingClientRect: () => ({ left: 10, top: 20, width: 30, height: 10 }) },
      { getBoundingClientRect: () => ({ left: 0, top: 0, width: 0, height: 0 }) },
    ]);
    expect(rects).toEqual([{ x: 6, y: 16, width: 38, height: 18 }]);
    expect(sameRects(rects, [{ ...rects[0] }])).toBe(true);
    expect(sameRects(rects, [])).toBe(false);
  });
});

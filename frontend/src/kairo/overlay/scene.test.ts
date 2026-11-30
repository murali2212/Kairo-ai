import { describe, expect, it } from 'vitest';
import type { DrawCommand } from '../protocol/types';
import { OverlayScene } from './scene';

const cmd = (id: string, kind: DrawCommand['kind'] = 'box', extra: Partial<DrawCommand> = {}): DrawCommand => ({
  id,
  kind,
  points: [0, 0, 10, 10],
  label: '',
  color: '#7c5cff',
  width: 4,
  ttl_ms: 0,
  data: {},
  ...extra,
});

describe('OverlayScene', () => {
  it('adds, replaces and upserts drawings', () => {
    const s = new OverlayScene();
    s.apply({ commands: [cmd('a'), cmd('b')], replace: false }, 0);
    s.apply({ commands: [cmd('b', 'circle')], replace: false }, 1);
    expect(s.list().map((i) => [i.cmd.id, i.cmd.kind])).toEqual([
      ['a', 'box'],
      ['b', 'circle'],
    ]);
    const res = s.apply({ commands: [cmd('c')], replace: true }, 2);
    expect(res.removed).toEqual(['a', 'b']);
    expect(s.list().map((i) => i.cmd.id)).toEqual(['c']);
  });

  it('handles clear by ids and clear all, in order', () => {
    const s = new OverlayScene();
    s.apply({ commands: [cmd('a'), cmd('b'), cmd('c')] }, 0);
    expect(s.apply({ commands: [cmd('x', 'clear', { data: { ids: ['a', 'zz'] } })] }, 1).removed).toEqual(['a']);
    expect(s.apply({ commands: [cmd('x', 'clear'), cmd('d')] }, 2).removed).toEqual(['b', 'c']);
    expect(s.list().map((i) => i.cmd.id)).toEqual(['d']);
  });

  it('expires ttl drawings and reports them', () => {
    const s = new OverlayScene();
    s.apply({ commands: [cmd('t', 'box', { ttl_ms: 1000 }), cmd('k'), cmd('u', 'box', { ttl_ms: 500 })] }, 100);
    expect(s.nextExpiry()).toBe(600);
    expect(s.expire(599)).toEqual([]);
    expect(s.expire(600)).toEqual(['u']);
    expect(s.expire(5000)).toEqual(['t']);
    expect(s.nextExpiry()).toBeNull();
    expect(s.size).toBe(1);
  });

  it('removes a teach-me session by prefix and ignores junk', () => {
    const s = new OverlayScene();
    s.apply({ commands: [cmd('teach_1:1:hl'), cmd('teach_1:1'), cmd('teach_10:1'), null as unknown as DrawCommand, { id: 5 } as unknown as DrawCommand] }, 0);
    expect(s.removePrefix('teach_1')).toEqual(['teach_1:1:hl', 'teach_1:1']);
    expect(s.list().map((i) => i.cmd.id)).toEqual(['teach_10:1']);
    expect(s.remove('teach_10:1')).toBe(true);
    expect(s.remove('nope')).toBe(false);
    s.apply({ commands: 'bad' }, 0);
    expect(s.size).toBe(0);
  });
});

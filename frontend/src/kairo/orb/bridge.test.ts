import { describe, expect, it } from 'vitest';
import { BRIDGE_SCRIPT, buildSrcdoc, parseOrbMessage, updateMessage } from './bridge';
import { globeState, PALETTES, spherePoints } from './globe';

describe('orb bridge', () => {
  it('injects the bridge right after <head> or at the start', () => {
    const doc = buildSrcdoc('<html><head><title>g</title></head><body></body></html>');
    expect(doc.indexOf(BRIDGE_SCRIPT)).toBe('<html><head>'.length);
    expect(buildSrcdoc('<div>globe</div>').startsWith(BRIDGE_SCRIPT)).toBe(true);
  });

  it('accepts only known actions from the iframe', () => {
    expect(parseOrbMessage({ source: 'kairo-orb', type: 'action', action: 'listen' })).toBe('listen');
    expect(parseOrbMessage({ source: 'kairo-orb', type: 'action', action: 'open_dashboard' })).toBe('open_dashboard');
    expect(parseOrbMessage({ source: 'kairo-orb', type: 'ready' })).toBe('ready');
    expect(parseOrbMessage({ source: 'kairo-orb', type: 'action', action: 'keys.set' })).toBeNull();
    expect(parseOrbMessage({ source: 'evil', type: 'action', action: 'listen' })).toBeNull();
    expect(parseOrbMessage('listen')).toBeNull();
  });

  it('builds update messages with rounded level', () => {
    expect(updateMessage('speaking', 0.123456, true)).toEqual({ source: 'kairo-host', type: 'update', state: 'speaking', level: 0.123, connected: true });
  });

  it('runs the bridge script: update hook, onUpdate and action requests', () => {
    const posted: unknown[] = [];
    const listeners: Record<string, ((e: unknown) => void)[]> = {};
    const parent = { postMessage: (m: unknown) => posted.push(m) };
    const win: Record<string, unknown> = {
      addEventListener: (t: string, f: (e: unknown) => void) => (listeners[t] ??= []).push(f),
      dispatchEvent: () => true,
    };
    const code = BRIDGE_SCRIPT.replace(/^<script>/, '').replace(/<\/script>$/, '');
    class CE {
      constructor(public type: string, public init: unknown) {}
    }
    new Function('window', 'parent', 'CustomEvent', code)(win, parent, CE);
    const api = win.kairoOrb as { update?: (s: string, l: number) => void; request: (a: string) => void; onUpdate: (f: (d: unknown) => void) => void };
    const seen: unknown[] = [];
    api.update = (s, l) => seen.push([s, l]);
    const viaHandler: unknown[] = [];
    api.onUpdate((d) => viaHandler.push(d));
    listeners.message[0]({ source: parent, data: updateMessage('thinking', 0.5, true) });
    listeners.message[0]({ source: {}, data: updateMessage('error', 1, true) }); // not from the host
    expect(seen).toEqual([['thinking', 0.5]]);
    expect(viaHandler).toHaveLength(2); // initial snapshot + one update
    api.request('listen');
    listeners.load[0]({});
    expect(posted).toEqual([
      { source: 'kairo-orb', type: 'action', action: 'listen', params: {} },
      { source: 'kairo-orb', type: 'ready' },
    ]);
  });
});

describe('globe', () => {
  it('maps disconnected to offline and has a palette per state', () => {
    expect(globeState({ state: 'speaking', level: 0, connected: false })).toBe('offline');
    expect(globeState({ state: 'speaking', level: 0, connected: true })).toBe('speaking');
    for (const s of ['idle', 'listening', 'thinking', 'speaking', 'working', 'needs_you', 'error', 'offline'] as const) expect(PALETTES[s].spin).toBeGreaterThan(0);
  });

  it('spreads points on the unit sphere', () => {
    const pts = spherePoints(100);
    expect(pts).toHaveLength(100);
    for (const [x, y, z] of pts) expect(Math.hypot(x, y, z)).toBeCloseTo(1);
  });
});

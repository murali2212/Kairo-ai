import { describe, expect, it } from 'vitest';
import {
  answerHoldMs,
  initialOrb,
  isListening,
  orbReducer,
  shortCaption,
  smoothLevel,
  visualState,
  type OrbAction,
  type OrbModel,
} from './machine';

const run = (actions: OrbAction[], from: OrbModel = initialOrb) => actions.reduce(orbReducer, from);
const ev = (topic: string, payload: Record<string, unknown>, now = 1000): OrbAction => ({ type: 'event', topic, payload, now });
const open: OrbAction = { type: 'status', status: 'open' };

describe('orb state machine', () => {
  it('follows ui.orb_state and voice.level', () => {
    const m = run([open, ev('ui.orb_state', { state: 'speaking', level: 0.7 }), ev('voice.level', { level: 3 })]);
    expect(visualState(m)).toBe('speaking');
    expect(m.level).toBe(1);
    const bad = orbReducer(m, ev('ui.orb_state', { state: 'dancing' }));
    expect(bad).toBe(m);
    const nan = orbReducer(m, ev('voice.level', { level: Number.NaN }));
    expect(nan.level).toBe(0);
  });

  it('click toggles listening optimistically until the server answers', () => {
    let m = run([open, { type: 'welcome', state: { orb: 'idle', speaking: false, listening: false, tasks: [], models: {} } }]);
    expect(isListening(m)).toBe(false);
    m = orbReducer(m, { type: 'listen', on: true });
    expect(visualState(m)).toBe('listening');
    expect(isListening(m)).toBe(true);
    m = orbReducer(m, ev('ui.orb_state', { state: 'listening' }));
    expect(m.pendingListen).toBeNull();
    expect(isListening(m)).toBe(true);
    m = orbReducer(m, { type: 'listen', on: false });
    expect(visualState(m)).toBe('idle');
    m = orbReducer(m, { type: 'listen_failed', now: 0, message: 'Kairo core is offline' });
    expect(m.pendingListen).toBeNull();
    expect(m.caption).toMatchObject({ kind: 'notice', text: 'Kairo core is offline', until: 5000 });
  });

  it('confirm requests make the orb need you and queue cards', () => {
    let m = run([
      open,
      ev('guardian.confirm_request', { id: 'c1', prompt: 'Delete 3 files?', tool: 'files.delete', level: 2, needs_voice_or_click: true }),
      ev('guardian.confirm_request', { id: 'c1', prompt: 'dup' }),
      ev('guardian.confirm_request', { id: 'c2' }),
      ev('guardian.confirm_request', { prompt: 'no id' }),
    ]);
    expect(visualState(m)).toBe('needs_you');
    expect(m.confirms.map((c) => c.id)).toEqual(['c1', 'c2']);
    expect(m.confirms[1].prompt).toBe('Allow this action?');
    m = orbReducer(m, { type: 'confirm_done', id: 'c1' });
    expect(m.confirms.map((c) => c.id)).toEqual(['c2']);
    m = orbReducer(m, ev('guardian.panic', {}));
    expect(m.confirms).toEqual([]);
    expect(m.caption?.text).toBe('Stopped.');
  });

  it('keeps at most five confirm cards', () => {
    const actions = Array.from({ length: 7 }, (_, i) => ev('guardian.confirm_request', { id: `c${i}` }));
    expect(run(actions).confirms.map((c) => c.id)).toEqual(['c2', 'c3', 'c4', 'c5', 'c6']);
  });

  it('shows partial transcripts, then streams and holds the answer', () => {
    let m = run([open, ev('voice.partial', { text: 'what time', turn_id: 't1' }), ev('voice.partial', { text: '  ' })]);
    expect(m.caption).toEqual({ kind: 'partial', text: 'what time', turnId: 't1', until: null });
    m = orbReducer(m, ev('voice.final', { text: 'what time is it', turn_id: 't1' }, 2000));
    expect(m.caption).toMatchObject({ kind: 'final', until: 6000 });
    m = orbReducer(m, ev('brain.token', { text: 'It is ', turn_id: 't1' }, 2100));
    m = orbReducer(m, ev('brain.token', { text: '3 PM.', turn_id: 't1' }, 2200));
    expect(m.caption?.text).toBe('It is 3 PM.');
    m = orbReducer(m, ev('brain.answer', { text: 'It is 3 PM.', turn_id: 't1' }, 2300));
    expect(m.caption?.until).toBe(2300 + answerHoldMs('It is 3 PM.'));
    expect(orbReducer(m, { type: 'tick', now: 2400 })).toBe(m);
    expect(orbReducer(m, { type: 'tick', now: 99_999 }).caption).toBeNull();
    expect(orbReducer(m, ev('voice.barge_in', { heard: 'It is' })).caption).toBeNull();
    expect(orbReducer(m, ev('brain.answer', { text: '' }))).toBe(m);
  });

  it('a token from a new turn starts a new answer caption', () => {
    const m = run([ev('brain.token', { text: 'old', turn_id: 'a' }), ev('brain.token', { text: 'new', turn_id: 'b' })]);
    expect(m.caption?.text).toBe('new');
  });

  it('shows blocked actions and failed actions as notices', () => {
    expect(run([ev('guardian.blocked', { tool: 'shell.run', reason: 'formatting drives is forbidden' })]).caption?.text).toBe(
      'Blocked: formatting drives is forbidden',
    );
    expect(run([ev('action.end', { ok: false, message: 'Spotify is not installed' })]).caption?.text).toBe('Spotify is not installed');
    expect(run([ev('action.end', { ok: true, message: 'done' })]).caption).toBeNull();
    expect(run([ev('tasks.update', {})])).toEqual(initialOrb);
  });

  it('losing the connection resets transient state', () => {
    const m = run([open, { type: 'listen', on: true }, ev('guardian.confirm_request', { id: 'x' }), ev('voice.level', { level: 0.5 })]);
    const off = orbReducer(m, { type: 'status', status: 'reconnecting' });
    expect(off).toMatchObject({ connected: false, pendingListen: null, confirms: [], level: 0 });
    expect(orbReducer(off, { type: 'status', status: 'connecting' })).toBe(off);
  });
});

describe('caption helpers', () => {
  it('shortens long text at sentence or word boundaries', () => {
    expect(shortCaption('  short   text ')).toBe('short text');
    const sentences = 'This is the first sentence of a long answer that goes on. ' + 'x'.repeat(200);
    expect(shortCaption(sentences, 100)).toBe('This is the first sentence of a long answer that goes on.');
    const words = 'word '.repeat(60);
    const cut = shortCaption(words, 50);
    expect(cut.endsWith('…')).toBe(true);
    expect(cut.length).toBeLessThanOrEqual(50);
    expect(shortCaption('y'.repeat(300), 20)).toBe('y'.repeat(19) + '…');
  });

  it('holds answers 3-9 s', () => {
    expect(answerHoldMs('hi')).toBe(3000);
    expect(answerHoldMs('x'.repeat(1000))).toBe(9000);
  });

  it('smooths level with fast attack and slow release', () => {
    const up = smoothLevel(0, 1, 16);
    const down = smoothLevel(1, 0, 16);
    expect(up).toBeGreaterThan(0.3);
    expect(1 - down).toBeLessThan(0.1);
    expect(smoothLevel(0.5, 0.5, 16)).toBe(0.5);
    expect(smoothLevel(0.2, 1, -5)).toBe(0.2);
  });
});

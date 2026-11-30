import { afterEach, beforeEach, describe, expect, it, vi } from 'vitest';
import { backoffDelay, KairoCallError, KairoClient, type SocketLike } from './client';
import { endpointFromLocation } from './endpoint';
import { CLOSE_UNAUTHORIZED } from './types';

class MockSocket implements SocketLike {
  static all: MockSocket[] = [];
  readyState = 0;
  sent: Record<string, unknown>[] = [];
  closed: { code?: number } | null = null;
  onopen: ((ev: unknown) => void) | null = null;
  onclose: ((ev: { code: number }) => void) | null = null;
  onerror: ((ev: unknown) => void) | null = null;
  onmessage: ((ev: { data: unknown }) => void) | null = null;
  constructor(public url: string) {
    MockSocket.all.push(this);
  }
  send(data: string) {
    this.sent.push(JSON.parse(data));
  }
  close(code?: number) {
    this.closed = { code };
  }
  // server-side helpers
  open() {
    this.readyState = 1;
    this.onopen?.({});
  }
  push(msg: unknown) {
    this.onmessage?.({ data: JSON.stringify(msg) });
  }
  drop(code = 1006) {
    this.onclose?.({ code });
  }
  welcome(orb = 'idle') {
    this.push({ type: 'welcome', state: { orb, speaking: false, listening: false, tasks: [], models: {} } });
  }
}


function make(opts: Partial<ConstructorParameters<typeof KairoClient>[0]> = {}) {
  let n = 0;
  const resolve = vi.fn(async () => ({ url: 'ws://127.0.0.1:47821/ws', token: `tok${++n}` }));
  const client = new KairoClient({
    client: 'orb',
    resolve,
    socket: (url) => new MockSocket(url),
    random: () => 0.5,
    pingIntervalMs: 0,
    ...opts,
  });
  return { client, resolve };
}

async function flush() {
  for (let i = 0; i < 5; i++) await Promise.resolve();
}

beforeEach(() => {
  MockSocket.all = [];
  vi.useFakeTimers();
});
afterEach(() => {
  vi.useRealTimers();
});

describe('KairoClient', () => {
  it('authenticates with hello and becomes open on welcome', async () => {
    const { client } = make();
    const statuses: string[] = [];
    client.onStatus((s) => statuses.push(s));
    const welcomes: unknown[] = [];
    client.onWelcome((s) => welcomes.push(s));
    client.start();
    await flush();
    const sock = MockSocket.all[0];
    expect(sock.url).toBe('ws://127.0.0.1:47821/ws');
    sock.open();
    expect(sock.sent[0]).toEqual({ type: 'hello', token: 'tok1', client: 'orb', version: 1 });
    sock.welcome('listening');
    expect(client.status).toBe('open');
    expect(client.state?.orb).toBe('listening');
    expect(welcomes).toHaveLength(1);
    expect(statuses).toEqual(['idle', 'connecting', 'authenticating', 'open']);
  });

  it('correlates results and errors by id, including out of order', async () => {
    const { client } = make();
    client.start();
    await flush();
    const sock = MockSocket.all[0];
    sock.open();
    sock.welcome();
    const a = client.call('assistant.listen', { on: true });
    const b = client.call('assistant.send_text', { text: 'hi' });
    const c = client.call('keys.set', { provider: 'openai', key: 'sk-x' });
    expect(sock.sent.slice(1)).toEqual([
      { type: 'call', id: 1, method: 'assistant.listen', params: { on: true } },
      { type: 'call', id: 2, method: 'assistant.send_text', params: { text: 'hi' } },
      { type: 'call', id: 3, method: 'keys.set', params: { provider: 'openai', key: 'sk-x' } },
    ]);
    sock.push({ type: 'result', id: 2, result: { turn_id: 't1' } });
    sock.push({ type: 'error', id: 3, error: { code: 4003, message: 'keys can only be set from the dashboard' } });
    sock.push({ type: 'result', id: 1, result: { ok: true } });
    await expect(b).resolves.toEqual({ turn_id: 't1' });
    await expect(a).resolves.toEqual({ ok: true });
    const err = await c.catch((e) => e);
    expect(err).toBeInstanceOf(KairoCallError);
    expect(err.code).toBe(4003);
  });

  it.each([4001, 4040, 5000])('surfaces server error code %i', async (code) => {
    const { client } = make();
    client.start();
    await flush();
    const sock = MockSocket.all[0];
    sock.open();
    sock.welcome();
    const p = client.call('state.get', {});
    sock.push({ type: 'error', id: 1, error: { code, message: 'nope' } });
    await expect(p).rejects.toMatchObject({ code, message: 'nope' });
  });

  it('dispatches events to topic and wildcard handlers, and tracks orb state', async () => {
    const { client } = make();
    const orb: unknown[] = [];
    const all: string[] = [];
    const off = client.on('ui.orb_state', (p) => orb.push(p));
    client.on('*', (t) => all.push(t));
    client.on('voice.partial', () => {
      throw new Error('handler bug');
    });
    client.start();
    await flush();
    const sock = MockSocket.all[0];
    sock.open();
    sock.welcome();
    sock.push({ type: 'event', topic: 'ui.orb_state', payload: { state: 'thinking', level: 0.2 } });
    sock.push({ type: 'event', topic: 'voice.partial', payload: { text: 'he', turn_id: 'a' } });
    off();
    sock.push({ type: 'event', topic: 'ui.orb_state', payload: { state: 'idle' } });
    expect(orb).toEqual([{ state: 'thinking', level: 0.2 }]);
    expect(all).toEqual(['ui.orb_state', 'voice.partial', 'ui.orb_state']);
    expect(client.state?.orb).toBe('idle');
  });

  it('queues calls made while connecting and sends them after welcome', async () => {
    const { client } = make();
    client.start();
    const p = client.call('ui.open_dashboard', {});
    await flush();
    const sock = MockSocket.all[0];
    sock.open();
    expect(sock.sent).toHaveLength(1); // only hello
    sock.welcome();
    expect(sock.sent[1]).toMatchObject({ method: 'ui.open_dashboard', id: 1 });
    sock.push({ type: 'result', id: 1, result: { ok: true } });
    await expect(p).resolves.toEqual({ ok: true });
  });

  it('rejects calls before start and after stop', async () => {
    const { client } = make();
    await expect(client.call('state.get', {})).rejects.toMatchObject({ code: 0 });
    client.start();
    await flush();
    const p = client.call('state.get', {});
    client.stop();
    await expect(p).rejects.toMatchObject({ code: 0 });
    expect(client.status).toBe('stopped');
    expect(MockSocket.all[0].closed?.code).toBe(1000);
  });

  it('times out calls with code -1', async () => {
    const { client } = make({ callTimeoutMs: 1000 });
    client.start();
    await flush();
    MockSocket.all[0].open();
    MockSocket.all[0].welcome();
    const p = client.call('assistant.cancel', {});
    vi.advanceTimersByTime(1001);
    await expect(p).rejects.toMatchObject({ code: -1 });
  });

  it('reconnects with exponential backoff, re-resolving the token, and fails in-flight calls', async () => {
    const { client, resolve } = make();
    client.start();
    await flush();
    let sock = MockSocket.all[0];
    sock.open();
    sock.welcome();
    const inflight = client.call('assistant.listen', { on: true });
    sock.drop(1006);
    await expect(inflight).rejects.toMatchObject({ code: 0 });
    expect(client.status).toBe('reconnecting');
    // attempt 0: 250 ms (random 0.5 => no jitter)
    vi.advanceTimersByTime(249);
    await flush();
    expect(MockSocket.all).toHaveLength(1);
    vi.advanceTimersByTime(1);
    await flush();
    expect(MockSocket.all).toHaveLength(2);
    sock = MockSocket.all[1];
    sock.drop(1006); // fails before open: next delay 500 ms
    vi.advanceTimersByTime(499);
    await flush();
    expect(MockSocket.all).toHaveLength(2);
    vi.advanceTimersByTime(1);
    await flush();
    sock = MockSocket.all[2];
    sock.open();
    expect(sock.sent[0]).toMatchObject({ type: 'hello', token: 'tok3' });
    sock.welcome();
    expect(client.status).toBe('open');
    expect(resolve).toHaveBeenCalledTimes(3);
    // Backoff resets after a successful welcome.
    sock.drop(1006);
    vi.advanceTimersByTime(250);
    await flush();
    expect(MockSocket.all).toHaveLength(4);
  });

  it('marks 4401 as unauthorized and keeps retrying', async () => {
    const { client } = make();
    client.start();
    await flush();
    const sock = MockSocket.all[0];
    sock.open();
    sock.drop(CLOSE_UNAUTHORIZED);
    expect(client.status).toBe('unauthorized');
    vi.advanceTimersByTime(250);
    await flush();
    expect(MockSocket.all).toHaveLength(2);
  });

  it('closes and retries when the welcome never arrives', async () => {
    const { client } = make({ helloTimeoutMs: 100 });
    client.start();
    await flush();
    const sock = MockSocket.all[0];
    sock.open();
    vi.advanceTimersByTime(100);
    expect(sock.closed?.code).toBe(4000);
    expect(client.status).toBe('reconnecting');
  });

  it('retries when the endpoint cannot be resolved', async () => {
    const resolve = vi.fn().mockRejectedValueOnce(new Error('no token')).mockResolvedValue({ url: 'ws://x/ws', token: 't' });
    const client = new KairoClient({ client: 'overlay', resolve, socket: (u) => new MockSocket(u), random: () => 0.5, pingIntervalMs: 0 });
    client.start();
    await flush();
    expect(MockSocket.all).toHaveLength(0);
    vi.advanceTimersByTime(250);
    await flush();
    expect(MockSocket.all).toHaveLength(1);
  });

  it('pings and reconnects when pongs stop', async () => {
    const { client } = make({ pingIntervalMs: 1000 });
    client.start();
    await flush();
    const sock = MockSocket.all[0];
    sock.open();
    sock.welcome();
    vi.advanceTimersByTime(1000);
    expect(sock.sent[sock.sent.length - 1]).toEqual({ type: 'ping' });
    sock.push({ type: 'pong' });
    vi.advanceTimersByTime(1000);
    expect(client.status).toBe('open');
    vi.advanceTimersByTime(1000); // second ping unanswered
    expect(sock.closed?.code).toBe(4000);
    expect(client.status).toBe('reconnecting');
  });

  it('ignores garbage frames and unknown ids', async () => {
    const log = vi.fn();
    const { client } = make({ log });
    client.start();
    await flush();
    const sock = MockSocket.all[0];
    sock.open();
    sock.onmessage?.({ data: 'not json' });
    sock.welcome();
    sock.push({ type: 'result', id: 99, result: 1 });
    sock.push({ type: 'error', id: null, error: { code: 4001, message: 'invalid JSON' } });
    sock.push({ type: 'mystery' });
    expect(client.status).toBe('open');
    expect(log).toHaveBeenCalledWith('protocol error: 4001 invalid JSON');
  });
});

describe('backoffDelay', () => {
  const opts = { initialMs: 250, maxMs: 10_000, factor: 2, jitter: 0.2 };
  it('grows exponentially and caps', () => {
    expect([0, 1, 2, 3].map((a) => backoffDelay(a, opts, () => 0.5))).toEqual([250, 500, 1000, 2000]);
    expect(backoffDelay(20, opts, () => 0.5)).toBe(10_000);
  });
  it('applies jitter within bounds', () => {
    expect(backoffDelay(2, opts, () => 0)).toBe(800);
    expect(backoffDelay(2, opts, () => 1)).toBe(1200);
    expect(backoffDelay(30, opts, () => 1)).toBe(10_000);
  });
});

describe('endpointFromLocation', () => {
  it('prefers query parameters, then env, then the default', () => {
    expect(endpointFromLocation('?ws=ws://h:1/ws&token=abc', {})).toEqual({ url: 'ws://h:1/ws', token: 'abc' });
    expect(endpointFromLocation('', { VITE_KAIRO_UI_TOKEN: 'e' })).toEqual({ url: 'ws://127.0.0.1:47821/ws', token: 'e' });
  });
});


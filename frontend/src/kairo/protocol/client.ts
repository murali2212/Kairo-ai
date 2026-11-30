// Typed WebSocket JSON-RPC client for the Kairo UI protocol
// (docs/ui-protocol.md). Shared by the orb, the dashboard and the overlay.
//
// Lifecycle: resolve {url, token} -> open socket -> send hello -> wait for
// welcome -> "open". Any close (including 4401 unauthorized, which usually
// means the core restarted with a new token) schedules a reconnect with
// exponential backoff; the token is resolved again on every attempt.

import {
  CLOSE_UNAUTHORIZED,
  ERROR_CODES,
  PROTOCOL_VERSION,
  type ClientKind,
  type EventPayloads,
  type Method,
  type Methods,
  type ServerMessage,
  type Topic,
  type UiState,
} from './types';

export type ConnectionStatus =
  | 'idle'
  | 'connecting'
  | 'authenticating'
  | 'open'
  | 'reconnecting'
  | 'unauthorized'
  | 'stopped';

export interface Endpoint {
  url: string;
  token: string;
}

/** The subset of the DOM WebSocket the client uses (Node 22 and browsers). */
export interface SocketLike {
  readonly readyState: number;
  send(data: string): void;
  close(code?: number, reason?: string): void;
  onopen: ((ev: unknown) => void) | null;
  onclose: ((ev: { code: number; reason?: string }) => void) | null;
  onerror: ((ev: unknown) => void) | null;
  onmessage: ((ev: { data: unknown }) => void) | null;
}

export type SocketFactory = (url: string) => SocketLike;

export interface BackoffOptions {
  initialMs: number;
  maxMs: number;
  factor: number;
  /** 0..1: each delay is multiplied by a random factor in [1 - jitter, 1 + jitter]. */
  jitter: number;
}

export interface KairoClientOptions {
  client: ClientKind;
  resolve: () => Promise<Endpoint>;
  socket?: SocketFactory;
  backoff?: Partial<BackoffOptions>;
  callTimeoutMs?: number;
  helloTimeoutMs?: number;
  /** App-level ping interval; a missing pong within the interval forces a reconnect. */
  pingIntervalMs?: number;
  random?: () => number;
  log?: (message: string) => void;
}

export class KairoCallError extends Error {
  readonly code: number;
  constructor(code: number, message: string) {
    super(message);
    this.name = 'KairoCallError';
    this.code = code;
  }
}

type AnyHandler = (topic: string, payload: Record<string, unknown>) => void;

interface Pending {
  method: string;
  resolve: (value: unknown) => void;
  reject: (err: KairoCallError) => void;
  timer: ReturnType<typeof setTimeout>;
}

interface Queued {
  id: number;
  frame: string;
}

const DEFAULT_BACKOFF: BackoffOptions = { initialMs: 250, maxMs: 10_000, factor: 2, jitter: 0.2 };

export function backoffDelay(attempt: number, opts: BackoffOptions, random: () => number): number {
  const base = Math.min(opts.maxMs, opts.initialMs * Math.pow(opts.factor, Math.max(0, attempt)));
  const spread = 1 + opts.jitter * (2 * random() - 1);
  return Math.round(Math.min(opts.maxMs, base * spread));
}

const defaultSocket: SocketFactory = (url) => {
  const Ctor = (globalThis as { WebSocket?: new (u: string) => SocketLike }).WebSocket;
  if (!Ctor) throw new Error('WebSocket is not available in this environment');
  return new Ctor(url);
};

export class KairoClient {
  status: ConnectionStatus = 'idle';
  state: UiState | null = null;

  private readonly opts: Required<Omit<KairoClientOptions, 'backoff'>> & { backoff: BackoffOptions };
  private socket: SocketLike | null = null;
  private nextId = 1;
  private attempt = 0;
  private pending = new Map<number, Pending>();
  private queue: Queued[] = [];
  private topicHandlers = new Map<string, Set<AnyHandler>>();
  private statusHandlers = new Set<(s: ConnectionStatus) => void>();
  private welcomeHandlers = new Set<(s: UiState) => void>();
  private reconnectTimer: ReturnType<typeof setTimeout> | null = null;
  private helloTimer: ReturnType<typeof setTimeout> | null = null;
  private pingTimer: ReturnType<typeof setInterval> | null = null;
  private awaitingPong = false;
  private generation = 0;

  constructor(options: KairoClientOptions) {
    this.opts = {
      socket: defaultSocket,
      callTimeoutMs: 10_000,
      helloTimeoutMs: 5_000,
      pingIntervalMs: 15_000,
      random: Math.random,
      log: () => {},
      ...options,
      backoff: { ...DEFAULT_BACKOFF, ...(options.backoff ?? {}) },
    };
  }

  get kind(): ClientKind {
    return this.opts.client;
  }

  /** Start connecting (idempotent). */
  start(): void {
    if (this.status !== 'idle' && this.status !== 'stopped') return;
    this.attempt = 0;
    void this.connect();
  }

  /** Close for good: pending and queued calls are rejected. */
  stop(): void {
    this.generation++;
    this.clearTimers();
    const sock = this.socket;
    this.socket = null;
    if (sock) {
      detach(sock);
      try {
        sock.close(1000, 'client stopped');
      } catch {
        /* already closed */
      }
    }
    this.failAll('client stopped');
    this.setStatus('stopped');
  }

  /** Subscribe to one topic (or '*' for all). Returns an unsubscribe function. */
  on<T extends Topic>(topic: T, handler: (payload: EventPayloads[T]) => void): () => void;
  on(topic: '*', handler: AnyHandler): () => void;
  on(topic: string, handler: (...args: never[]) => void): () => void {
    const wrapped: AnyHandler =
      topic === '*'
        ? (handler as unknown as AnyHandler)
        : (_t, payload) => (handler as unknown as (p: unknown) => void)(payload);
    let set = this.topicHandlers.get(topic);
    if (!set) {
      set = new Set();
      this.topicHandlers.set(topic, set);
    }
    set.add(wrapped);
    return () => {
      set?.delete(wrapped);
    };
  }

  onStatus(handler: (s: ConnectionStatus) => void): () => void {
    this.statusHandlers.add(handler);
    handler(this.status);
    return () => this.statusHandlers.delete(handler);
  }

  onWelcome(handler: (s: UiState) => void): () => void {
    this.welcomeHandlers.add(handler);
    if (this.state && this.status === 'open') handler(this.state);
    return () => this.welcomeHandlers.delete(handler);
  }

  /**
   * Call a method. While (re)connecting the call is queued and sent after the
   * welcome; it fails with code 0 if the connection drops, -1 on timeout, or
   * the server's error code.
   */
  call<M extends Method>(method: M, params: Methods[M]['params']): Promise<Methods[M]['result']> {
    if (this.status === 'stopped' || this.status === 'idle') {
      return Promise.reject(new KairoCallError(ERROR_CODES.NOT_CONNECTED, 'not connected'));
    }
    const id = this.nextId++;
    const frame = JSON.stringify({ type: 'call', id, method, params: params ?? {} });
    return new Promise((resolve, reject) => {
      const timer = setTimeout(() => {
        this.pending.delete(id);
        this.queue = this.queue.filter((q) => q.id !== id);
        reject(new KairoCallError(ERROR_CODES.TIMEOUT, `${method} timed out`));
      }, this.opts.callTimeoutMs);
      this.pending.set(id, {
        method,
        resolve: resolve as (v: unknown) => void,
        reject,
        timer,
      });
      if (this.status === 'open' && this.socket) {
        this.socket.send(frame);
      } else {
        this.queue.push({ id, frame });
      }
    });
  }

  // ------------------------------------------------------------------ internals

  private setStatus(status: ConnectionStatus): void {
    if (this.status === status) return;
    this.status = status;
    for (const h of this.statusHandlers) h(status);
  }

  private async connect(): Promise<void> {
    const gen = ++this.generation;
    this.setStatus(this.attempt === 0 ? 'connecting' : 'reconnecting');
    let endpoint: Endpoint;
    try {
      endpoint = await this.opts.resolve();
    } catch (err) {
      if (gen !== this.generation) return;
      this.opts.log(`cannot resolve Kairo endpoint: ${String(err)}`);
      this.scheduleReconnect();
      return;
    }
    if (gen !== this.generation) return;
    let sock: SocketLike;
    try {
      sock = this.opts.socket(endpoint.url);
    } catch (err) {
      this.opts.log(`cannot open socket: ${String(err)}`);
      this.scheduleReconnect();
      return;
    }
    this.socket = sock;
    sock.onopen = () => {
      if (gen !== this.generation) return;
      this.setStatus('authenticating');
      sock.send(
        JSON.stringify({
          type: 'hello',
          token: endpoint.token,
          client: this.opts.client,
          version: PROTOCOL_VERSION,
        }),
      );
      this.helloTimer = setTimeout(() => {
        this.opts.log('no welcome from Kairo core');
        sock.close(4000, 'hello timeout');
        this.handleClose(gen, 4000);
      }, this.opts.helloTimeoutMs);
    };
    sock.onmessage = (ev) => {
      if (gen === this.generation) this.handleMessage(ev.data);
    };
    sock.onerror = () => {
      /* a close event always follows */
    };
    sock.onclose = (ev) => this.handleClose(gen, ev.code);
  }

  private handleClose(gen: number, code: number): void {
    if (gen !== this.generation) return;
    this.generation++;
    if (this.socket) detach(this.socket);
    this.socket = null;
    this.clearTimers();
    this.failPending('connection lost');
    if (code === CLOSE_UNAUTHORIZED) {
      this.opts.log('Kairo core rejected the UI token; retrying');
      this.setStatus('unauthorized');
    }
    this.scheduleReconnect();
  }

  private scheduleReconnect(): void {
    if (this.status === 'stopped') return;
    if (this.status !== 'unauthorized') this.setStatus('reconnecting');
    const delay = backoffDelay(this.attempt, this.opts.backoff, this.opts.random);
    this.attempt++;
    this.reconnectTimer = setTimeout(() => {
      this.reconnectTimer = null;
      void this.connect();
    }, delay);
  }

  private handleMessage(raw: unknown): void {
    let msg: ServerMessage;
    try {
      msg = JSON.parse(String(raw)) as ServerMessage;
    } catch {
      this.opts.log('ignored a non-JSON frame');
      return;
    }
    if (!msg || typeof msg !== 'object') return;
    switch (msg.type) {
      case 'welcome':
        return this.handleWelcome(msg.state);
      case 'event':
        return this.dispatch(msg.topic, msg.payload ?? {});
      case 'result': {
        const p = this.takePending(msg.id);
        p?.resolve(msg.result);
        return;
      }
      case 'error': {
        const p = msg.id === null ? undefined : this.takePending(msg.id);
        const err = new KairoCallError(msg.error?.code ?? ERROR_CODES.INTERNAL, msg.error?.message ?? 'error');
        if (p) p.reject(err);
        else this.opts.log(`protocol error: ${err.code} ${err.message}`);
        return;
      }
      case 'pong':
        this.awaitingPong = false;
        return;
      default:
        this.opts.log(`ignored message type ${(msg as { type?: string }).type}`);
    }
  }

  private handleWelcome(state: UiState): void {
    if (this.helloTimer) clearTimeout(this.helloTimer);
    this.helloTimer = null;
    this.state = state;
    this.attempt = 0;
    this.setStatus('open');
    const queued = this.queue;
    this.queue = [];
    for (const q of queued) {
      if (this.pending.has(q.id)) this.socket?.send(q.frame);
    }
    for (const h of this.welcomeHandlers) h(state);
    this.startPing();
  }

  private startPing(): void {
    if (this.opts.pingIntervalMs <= 0) return;
    this.awaitingPong = false;
    const gen = this.generation;
    this.pingTimer = setInterval(() => {
      if (!this.socket || gen !== this.generation) return;
      if (this.awaitingPong) {
        this.opts.log('Kairo core stopped answering; reconnecting');
        const sock = this.socket;
        try {
          sock.close(4000, 'ping timeout');
        } catch {
          /* ignore */
        }
        this.handleClose(gen, 4000);
        return;
      }
      this.awaitingPong = true;
      this.socket.send(JSON.stringify({ type: 'ping' }));
    }, this.opts.pingIntervalMs);
  }

  private dispatch(topic: string, payload: Record<string, unknown>): void {
    if (topic === 'ui.orb_state' && this.state && typeof payload.state === 'string') {
      this.state = { ...this.state, orb: payload.state as UiState['orb'] };
    }
    for (const key of [topic, '*']) {
      const set = this.topicHandlers.get(key);
      if (!set) continue;
      for (const h of [...set]) {
        try {
          h(topic, payload);
        } catch (err) {
          this.opts.log(`handler for ${topic} failed: ${String(err)}`);
        }
      }
    }
  }

  private takePending(id: number | string): Pending | undefined {
    const key = typeof id === 'number' ? id : Number(id);
    const p = this.pending.get(key);
    if (p) {
      clearTimeout(p.timer);
      this.pending.delete(key);
    }
    return p;
  }

  /** Reject in-flight calls; queued (not yet sent) calls wait for the next connection. */
  private failPending(reason: string): void {
    const queuedIds = new Set(this.queue.map((q) => q.id));
    for (const [id, p] of this.pending) {
      if (queuedIds.has(id)) continue;
      clearTimeout(p.timer);
      this.pending.delete(id);
      p.reject(new KairoCallError(ERROR_CODES.NOT_CONNECTED, `${p.method}: ${reason}`));
    }
  }

  private failAll(reason: string): void {
    this.queue = [];
    for (const [id, p] of this.pending) {
      clearTimeout(p.timer);
      this.pending.delete(id);
      p.reject(new KairoCallError(ERROR_CODES.NOT_CONNECTED, `${p.method}: ${reason}`));
    }
  }

  private clearTimers(): void {
    if (this.reconnectTimer) clearTimeout(this.reconnectTimer);
    if (this.helloTimer) clearTimeout(this.helloTimer);
    if (this.pingTimer) clearInterval(this.pingTimer);
    this.reconnectTimer = this.helloTimer = this.pingTimer = null;
  }
}

function detach(sock: SocketLike): void {
  sock.onopen = sock.onclose = sock.onerror = sock.onmessage = null;
}

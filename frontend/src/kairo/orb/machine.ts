// Orb state machine: a pure reducer from protocol events and local input to
// what the orb shows (globe state, audio level, caption, confirm cards).

import type { ConnectionStatus } from '../protocol/client';
import { isOrbState, type ConfirmRequest, type OrbState, type UiState } from '../protocol/types';

export type CaptionKind = 'partial' | 'final' | 'answer' | 'notice';

export interface Caption {
  kind: CaptionKind;
  text: string;
  turnId: string;
  /** Epoch ms after which the caption hides; null = while it is current. */
  until: number | null;
  /** Unshortened streamed text (brain.token accumulation). */
  raw?: string;
}

export interface OrbModel {
  connected: boolean;
  server: OrbState;
  level: number;
  /** Optimistic listening toggle from a click, until the server confirms. */
  pendingListen: boolean | null;
  listening: boolean;
  confirms: ConfirmRequest[];
  caption: Caption | null;
}

export type OrbAction =
  | { type: 'status'; status: ConnectionStatus }
  | { type: 'welcome'; state: UiState }
  | { type: 'event'; topic: string; payload: Record<string, unknown>; now: number }
  | { type: 'listen'; on: boolean }
  | { type: 'listen_failed'; now: number; message: string }
  | { type: 'confirm_done'; id: string }
  | { type: 'tick'; now: number };

export const CAPTION_MAX = 160;
export const MAX_CONFIRMS = 5;

export const initialOrb: OrbModel = {
  connected: false,
  server: 'idle',
  level: 0,
  pendingListen: null,
  listening: false,
  confirms: [],
  caption: null,
};

/** Shorten to a caption: whole sentences/words, ellipsis when cut. */
export function shortCaption(text: string, max = CAPTION_MAX): string {
  const clean = text.replace(/\s+/g, ' ').trim();
  if (clean.length <= max) return clean;
  const cut = clean.slice(0, max - 1);
  const sentence = cut.match(/^(.*[.!?])\s/);
  if (sentence && sentence[1].length >= max * 0.5) return sentence[1];
  const space = cut.lastIndexOf(' ');
  return `${(space > max * 0.5 ? cut.slice(0, space) : cut).replace(/[,;:]$/, '')}…`;
}

/** How long an answer stays under the orb: ~reading time, 3-9 s. */
export function answerHoldMs(text: string): number {
  return Math.min(9000, Math.max(3000, 2500 + 45 * text.length));
}

function clamp01(v: unknown): number {
  const n = typeof v === 'number' && Number.isFinite(v) ? v : 0;
  return Math.min(1, Math.max(0, n));
}

function str(v: unknown): string {
  return typeof v === 'string' ? v : '';
}

function notice(text: string, now: number, ms = 5000): Caption {
  return { kind: 'notice', text: shortCaption(text), turnId: '', until: now + ms };
}

export function orbReducer(m: OrbModel, a: OrbAction): OrbModel {
  switch (a.type) {
    case 'status': {
      const connected = a.status === 'open';
      if (connected === m.connected) return m;
      return connected
        ? { ...m, connected }
        : { ...m, connected, pendingListen: null, listening: false, level: 0, confirms: [] };
    }
    case 'welcome':
      return {
        ...m,
        connected: true,
        server: isOrbState(a.state.orb) ? a.state.orb : 'idle',
        listening: !!a.state.listening,
        pendingListen: null,
      };
    case 'listen':
      return { ...m, pendingListen: a.on };
    case 'listen_failed':
      return { ...m, pendingListen: null, caption: notice(a.message, a.now) };
    case 'confirm_done':
      return { ...m, confirms: m.confirms.filter((c) => c.id !== a.id) };
    case 'tick':
      if (m.caption && m.caption.until !== null && a.now >= m.caption.until) {
        return { ...m, caption: null };
      }
      return m;
    case 'event':
      return onEvent(m, a.topic, a.payload, a.now);
  }
}

function onEvent(m: OrbModel, topic: string, p: Record<string, unknown>, now: number): OrbModel {
  switch (topic) {
    case 'ui.orb_state': {
      if (!isOrbState(p.state)) return m;
      const level = p.level === undefined ? m.level : clamp01(p.level);
      return {
        ...m,
        server: p.state,
        level,
        listening: p.state === 'listening',
        pendingListen: null,
      };
    }
    case 'voice.level':
      return { ...m, level: clamp01(p.level) };
    case 'voice.partial': {
      const text = str(p.text);
      if (!text.trim()) return m;
      return { ...m, caption: { kind: 'partial', text: shortCaption(text), turnId: str(p.turn_id), until: null } };
    }
    case 'voice.final': {
      const text = str(p.text);
      if (!text.trim()) return m;
      return { ...m, caption: { kind: 'final', text: shortCaption(text), turnId: str(p.turn_id), until: now + 4000 } };
    }
    case 'brain.token': {
      const turnId = str(p.turn_id);
      const prev = m.caption?.kind === 'answer' && m.caption.turnId === turnId ? (m.caption.raw ?? m.caption.text) : '';
      const raw = (prev + str(p.text)).slice(-2000);
      const text = shortCaption(raw);
      return { ...m, caption: { kind: 'answer', text, turnId, until: now + answerHoldMs(text), raw } };
    }
    case 'brain.answer': {
      const text = shortCaption(str(p.text));
      if (!text) return m;
      return { ...m, caption: { kind: 'answer', text, turnId: str(p.turn_id), until: now + answerHoldMs(text) } };
    }
    case 'voice.barge_in':
      return m.caption?.kind === 'answer' ? { ...m, caption: null } : m;
    case 'guardian.confirm_request': {
      const id = str(p.id);
      if (!id || m.confirms.some((c) => c.id === id)) return m;
      const req: ConfirmRequest = {
        id,
        prompt: str(p.prompt) || 'Allow this action?',
        tool: str(p.tool),
        level: typeof p.level === 'number' ? p.level : 2,
        needs_voice_or_click: !!p.needs_voice_or_click,
      };
      return { ...m, confirms: [...m.confirms, req].slice(-MAX_CONFIRMS) };
    }
    case 'guardian.blocked':
      return { ...m, caption: notice(`Blocked: ${str(p.reason) || str(p.tool)}`, now) };
    case 'guardian.panic':
      return { ...m, confirms: [], pendingListen: null, caption: notice('Stopped.', now, 3000) };
    case 'action.end':
      if (p.ok === false && str(p.message)) return { ...m, caption: notice(str(p.message), now) };
      return m;
    default:
      return m;
  }
}

/** What the globe should show. */
export function visualState(m: OrbModel): OrbState {
  if (m.confirms.length > 0) return 'needs_you';
  if (m.pendingListen === true) return 'listening';
  if (m.pendingListen === false && m.server === 'listening') return 'idle';
  return m.server;
}

/** Is the mic on, from the user's point of view (for the click toggle)? */
export function isListening(m: OrbModel): boolean {
  return m.pendingListen ?? (m.listening || m.server === 'listening');
}

/** Attack/release smoothing for the audio level, frame-rate independent. */
export function smoothLevel(prev: number, target: number, dtMs: number): number {
  const tau = target > prev ? 40 : 220; // fast attack, slow release
  const k = 1 - Math.exp(-Math.max(0, dtMs) / tau);
  return prev + (target - prev) * k;
}

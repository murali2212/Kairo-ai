// Types for the Kairo UI protocol (docs/ui-protocol.md). Keep in sync with
// src/kairo/assistant/contracts.py (OrbState, Topic, DrawCommand) and
// src/kairo/assistant/ipc.py (methods, error codes).

export const PROTOCOL_VERSION = 1;
export const DEFAULT_UI_PORT = 47821;

export type ClientKind = 'orb' | 'dashboard' | 'overlay' | 'cli';

export const ORB_STATES = [
  'idle',
  'listening',
  'thinking',
  'speaking',
  'working',
  'needs_you',
  'error',
] as const;
export type OrbState = (typeof ORB_STATES)[number];

export function isOrbState(value: unknown): value is OrbState {
  return typeof value === 'string' && (ORB_STATES as readonly string[]).includes(value);
}

export interface UiState {
  orb: OrbState;
  speaking: boolean;
  listening: boolean;
  tasks: TaskUpdate[];
  models: Record<string, string[]>;
}

export type DrawKind =
  | 'arrow'
  | 'circle'
  | 'box'
  | 'highlight'
  | 'text'
  | 'path'
  | 'chart'
  | 'diagram'
  | 'step'
  | 'clear';

export interface ChartData {
  type: 'bar' | 'line' | 'pie';
  title?: string;
  labels: string[];
  series: { name: string; values: number[] }[];
}

export interface DiagramData {
  title?: string;
  nodes: { id: string; label: string; x: number; y: number }[];
  edges: { from: string; to: string; label?: string }[];
}

/** 1-based ``index`` (1..total). */
export interface StepData {
  index: number;
  total: number;
  text: string;
}

export interface DrawCommand {
  id: string;
  kind: DrawKind;
  /** Virtual-desktop pixels, flat [x1, y1, x2, y2, ...]. */
  points: number[];
  label: string;
  color: string;
  width: number;
  /** 0 = until cleared. */
  ttl_ms: number;
  data: Record<string, unknown>;
}

export interface TaskUpdate {
  id: string;
  title: string;
  status: 'queued' | 'running' | 'needs_you' | 'done' | 'failed';
  detail?: string;
}

export interface KeyRequest {
  id: string;
  provider: string;
  label: string;
  replace: boolean;
}

export interface ConfirmRequest {
  id: string;
  prompt: string;
  tool: string;
  level: number;
  needs_voice_or_click: boolean;
}

/** Server -> client event payloads, by topic. */
export interface EventPayloads {
  'voice.level': { level: number };
  'voice.barge_in': { heard: string };
  'ui.orb_state': { state: OrbState; level?: number };
  'voice.partial': { text: string; turn_id: string };
  'voice.final': { text: string; turn_id: string };
  'brain.token': { text: string; turn_id: string };
  'brain.answer': { text: string; turn_id: string };
  'action.start': { action_id: string; tool: string; args: Record<string, unknown> };
  'action.end': {
    action_id: string;
    tool: string;
    args: Record<string, unknown>;
    ok?: boolean;
    message?: string;
  };
  'guardian.confirm_request': ConfirmRequest;
  'guardian.blocked': { tool: string; reason: string };
  'guardian.panic': Record<string, never>;
  'tasks.update': TaskUpdate;
  'ui.draw': { commands: DrawCommand[]; replace: boolean };
  'ui.open_dashboard': Record<string, never>;
  /** Open the secure API-key box in the dashboard; answered with ``keys.set``. */
  'ui.key_request': KeyRequest;
  'models.changed': { roles: Record<string, string[]> };
}

export type Topic = keyof EventPayloads;

/** Client -> server calls: params and results. */
export interface Methods {
  'state.get': { params: Record<string, never>; result: UiState };
  'assistant.send_text': { params: { text: string }; result: { turn_id: string } };
  'assistant.listen': { params: { on: boolean }; result: { ok: true } };
  'assistant.cancel': { params: Record<string, never>; result: { ok: true } };
  'assistant.panic': { params: Record<string, never>; result: { ok: true } };
  'assistant.resume': { params: Record<string, never>; result: { ok: true } };
  'confirm.respond': { params: { id: string; approved: boolean }; result: { ok: true } };
  'ui.open_dashboard': { params: Record<string, never>; result: { ok: true } };
  'overlay.done': { params: { id: string }; result: { ok: true } };
  'overlay.step': { params: { direction: 'next' | 'back' }; result: { ok: true } };
  'keys.set': { params: { provider: string; key: string }; result: { ok: true; provider: string } };
}

export type Method = keyof Methods;

export const ERROR_CODES = {
  BAD_REQUEST: 4001,
  FORBIDDEN: 4003,
  UNKNOWN_METHOD: 4040,
  INTERNAL: 5000,
  /** Client-side: no connection / connection lost / timeout. */
  NOT_CONNECTED: 0,
  TIMEOUT: -1,
} as const;

export const CLOSE_UNAUTHORIZED = 4401;

export type ServerMessage =
  | { type: 'welcome'; state: UiState }
  | { type: 'event'; topic: string; payload: Record<string, unknown> }
  | { type: 'result'; id: number | string; result: unknown }
  | { type: 'error'; id: number | string | null; error: { code: number; message: string } }
  | { type: 'pong' };

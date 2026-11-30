// Where the Kairo core listens and which token to present.
//
// Desktop app: the Rust side reads `<kairo config dir>/ui_token` (written by
// the core on start) on every call, so a restarted core is picked up.
// Browser (dev, Playwright): `?ws=` / `?token=` query parameters or the
// VITE_KAIRO_UI_URL / VITE_KAIRO_UI_TOKEN build variables.

import { invokeSafe, inTauri } from '../desktop/tauri';
import type { Endpoint } from './client';
import { DEFAULT_UI_PORT } from './types';

export const DEFAULT_UI_URL = `ws://127.0.0.1:${DEFAULT_UI_PORT}/ws`;

export function endpointFromLocation(search: string, env: Record<string, string | undefined>): Endpoint {
  const q = new URLSearchParams(search);
  return {
    url: q.get('ws') || env.VITE_KAIRO_UI_URL || DEFAULT_UI_URL,
    token: q.get('token') || env.VITE_KAIRO_UI_TOKEN || '',
  };
}

export async function resolveEndpoint(): Promise<Endpoint> {
  if (inTauri()) {
    const ep = await invokeSafe<Endpoint>('kairo_ui_endpoint');
    if (!ep || !ep.token) throw new Error('Kairo core is not running (no UI token yet)');
    return ep;
  }
  const env = (import.meta as { env?: Record<string, string | undefined> }).env ?? {};
  return endpointFromLocation(typeof location === 'undefined' ? '' : location.search, env);
}

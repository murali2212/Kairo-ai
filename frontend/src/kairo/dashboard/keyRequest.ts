import type { KeyRequest } from '../protocol/types';

/** Validate a `ui.key_request` payload; null when unusable. */
export function parseKeyRequest(p: Record<string, unknown>): KeyRequest | null {
  const provider = typeof p.provider === 'string' ? p.provider.trim() : '';
  if (!provider || provider.length > 64) return null;
  return {
    id: typeof p.id === 'string' ? p.id : '',
    provider,
    label: typeof p.label === 'string' && p.label.trim() ? p.label.trim().slice(0, 80) : provider,
    replace: p.replace === true,
  };
}

/** Light sanity check before sending; never echoes the key in the message. */
export function keyProblem(key: string): string | null {
  const k = key.trim();
  if (!k) return 'Paste the API key first.';
  if (k.length < 8) return 'That key looks too short.';
  if (k.length > 512) return 'That key is too long.';
  if (/\s/.test(k)) return 'API keys cannot contain spaces or line breaks.';
  return null;
}

import { describe, expect, it } from 'vitest';
import { keyProblem, parseKeyRequest } from './keyRequest';

describe('key requests', () => {
  it('parses ui.key_request payloads', () => {
    expect(parseKeyRequest({ id: 'k1', provider: 'openai', label: 'OpenAI', replace: true })).toEqual({ id: 'k1', provider: 'openai', label: 'OpenAI', replace: true });
    expect(parseKeyRequest({ provider: ' groq ' })).toEqual({ id: '', provider: 'groq', label: 'groq', replace: false });
    expect(parseKeyRequest({ provider: '' })).toBeNull();
    expect(parseKeyRequest({ provider: 'x'.repeat(65) })).toBeNull();
    expect(parseKeyRequest({})).toBeNull();
  });

  it('checks keys without echoing them', () => {
    expect(keyProblem('')).toMatch(/Paste/);
    expect(keyProblem('short')).toMatch(/short/);
    expect(keyProblem('sk-abc def ghi')).toMatch(/spaces/);
    expect(keyProblem('x'.repeat(600))).toMatch(/long/);
    expect(keyProblem('sk-1234567890')).toBeNull();
    for (const k of ['abc12', 'sk-abc def ghi']) expect(keyProblem(k)).not.toContain(k);
  });
});

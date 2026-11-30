import { useEffect, useRef, useState } from 'react';
import { Dialog, DialogContent, DialogDescription, DialogFooter, DialogHeader, DialogTitle } from '@/components/ui/dialog';
import { Button } from '@/components/ui/button';
import { KairoCallError, type KairoClient } from '../protocol/client';
import type { KeyRequest } from '../protocol/types';
import { keyProblem } from './keyRequest';

export interface KeyEntryDialogProps {
  client: KairoClient;
  request: KeyRequest | null;
  onDone: (saved: boolean) => void;
}

/**
 * Secure API-key box. The value lives only in this input; it is sent with
 * `keys.set` and cleared immediately. Nothing ever displays it back.
 */
export function KeyEntryDialog({ client, request, onDone }: KeyEntryDialogProps) {
  const input = useRef<HTMLInputElement>(null);
  const [error, setError] = useState<string | null>(null);
  const [busy, setBusy] = useState(false);

  useEffect(() => {
    setError(null);
    setBusy(false);
    if (input.current) input.current.value = '';
  }, [request?.id, request?.provider]);

  const close = (saved: boolean) => {
    if (input.current) input.current.value = '';
    onDone(saved);
  };

  const submit = async () => {
    if (!request || !input.current) return;
    const key = input.current.value.trim();
    const problem = keyProblem(key);
    if (problem) {
      setError(problem);
      return;
    }
    setBusy(true);
    setError(null);
    try {
      await client.call('keys.set', { provider: request.provider, key });
      close(true);
    } catch (err) {
      setError(err instanceof KairoCallError && err.code === 0 ? 'Kairo core is not reachable.' : 'Could not save the key.');
    } finally {
      setBusy(false);
      if (input.current) input.current.value = '';
    }
  };

  return (
    <Dialog open={!!request} onOpenChange={(open) => !open && close(false)}>
      <DialogContent>
        <DialogHeader>
          <DialogTitle>{request?.replace ? 'Replace' : 'Add'} {request?.label} API key</DialogTitle>
          <DialogDescription>
            The key is stored in Windows Credential Manager. Kairo never shows, speaks or logs it.
          </DialogDescription>
        </DialogHeader>
        <form
          onSubmit={(e) => {
            e.preventDefault();
            void submit();
          }}
        >
          <input
            ref={input}
            type="password"
            name="kairo-api-key"
            aria-label={`${request?.label ?? ''} API key`}
            autoComplete="off"
            spellCheck={false}
            autoCorrect="off"
            autoCapitalize="off"
            autoFocus
            className="w-full rounded-md border bg-transparent px-3 py-2 text-sm"
            placeholder="Paste key"
          />
          {error && (
            <p role="alert" className="mt-2 text-sm text-red-500">
              {error}
            </p>
          )}
          <DialogFooter className="mt-4">
            <Button type="button" variant="ghost" onClick={() => close(false)}>
              Cancel
            </Button>
            <Button type="submit" disabled={busy}>
              {busy ? 'Saving…' : 'Save key'}
            </Button>
          </DialogFooter>
        </form>
      </DialogContent>
    </Dialog>
  );
}

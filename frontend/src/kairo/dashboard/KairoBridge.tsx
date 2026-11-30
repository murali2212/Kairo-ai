import { useEffect, useState } from 'react';
import { toast } from 'sonner';
import { useKairoClient } from '../protocol/useKairo';
import type { KeyRequest } from '../protocol/types';
import { KeyEntryDialog } from './KeyEntryDialog';
import { parseKeyRequest } from './keyRequest';

/** Connects the dashboard window to the Kairo core (client kind "dashboard"). */
export function KairoBridge() {
  const { client } = useKairoClient('dashboard');
  const [request, setRequest] = useState<KeyRequest | null>(null);
  useEffect(
    () =>
      client.on('ui.key_request', (payload) => {
        const req = parseKeyRequest(payload as unknown as Record<string, unknown>);
        if (req) setRequest(req);
      }),
    [client],
  );
  return (
    <KeyEntryDialog
      client={client}
      request={request}
      onDone={(saved) => {
        if (saved && request) toast.success(`${request.label} key saved.`);
        setRequest(null);
      }}
    />
  );
}

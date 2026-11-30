import { useEffect, useMemo, useState } from 'react';
import { KairoClient, type ConnectionStatus } from './client';
import { resolveEndpoint } from './endpoint';
import type { ClientKind } from './types';

/** One shared client per window, started on mount and stopped on unmount. */
export function useKairoClient(kind: ClientKind): { client: KairoClient; status: ConnectionStatus } {
  const client = useMemo(
    () => new KairoClient({ client: kind, resolve: resolveEndpoint, log: (m) => console.info(`[kairo:${kind}] ${m}`) }),
    [kind],
  );
  const [status, setStatus] = useState<ConnectionStatus>(client.status);
  useEffect(() => {
    const off = client.onStatus(setStatus);
    client.start();
    return () => {
      off();
      client.stop();
    };
  }, [client]);
  return { client, status };
}

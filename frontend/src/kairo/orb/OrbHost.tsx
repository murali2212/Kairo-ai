import { useEffect, useRef } from 'react';
import type { OrbState } from '../protocol/types';
import { buildSrcdoc, parseOrbMessage, updateMessage, type OrbHtmlAction } from './bridge';
import { GlobeRenderer } from './globe';

// The owner's globe, if present, is bundled at build time from ./custom/index.html.
const custom = import.meta.glob('./custom/index.html', { query: '?raw', import: 'default', eager: true }) as Record<string, string>;
export const CUSTOM_ORB_HTML: string | null = custom['./custom/index.html'] ?? null;

export interface OrbHostProps {
  state: OrbState;
  level: number;
  connected: boolean;
  /** Requests from the custom HTML (validated). */
  onAction?: (action: OrbHtmlAction) => void;
  /** Override for tests/previews; defaults to the bundled custom HTML. */
  html?: string | null;
}

/** Hosts the orb visual: the owner's HTML in a sandboxed iframe, or the placeholder globe. */
export function OrbHost({ state, level, connected, onAction, html = CUSTOM_ORB_HTML }: OrbHostProps) {
  return html ? (
    <CustomOrb html={html} state={state} level={level} connected={connected} onAction={onAction} />
  ) : (
    <PlaceholderGlobe state={state} level={level} connected={connected} />
  );
}

function PlaceholderGlobe({ state, level, connected }: Omit<OrbHostProps, 'onAction' | 'html'>) {
  const canvas = useRef<HTMLCanvasElement>(null);
  const renderer = useRef<GlobeRenderer | null>(null);
  useEffect(() => {
    if (!canvas.current) return;
    const r = new GlobeRenderer(canvas.current);
    renderer.current = r;
    r.start();
    return () => {
      r.stop();
      renderer.current = null;
    };
  }, []);
  useEffect(() => {
    renderer.current?.update({ state, level, connected });
  }, [state, level, connected]);
  return <canvas ref={canvas} className="orb-canvas" data-testid="orb-globe" aria-label={`Kairo is ${state}`} />;
}

function CustomOrb({ html, state, level, connected, onAction }: OrbHostProps & { html: string }) {
  const frame = useRef<HTMLIFrameElement>(null);
  const latest = useRef(updateMessage(state, level, connected));
  latest.current = updateMessage(state, level, connected);
  useEffect(() => {
    const onMessage = (e: MessageEvent) => {
      if (!frame.current || e.source !== frame.current.contentWindow) return;
      const msg = parseOrbMessage(e.data);
      if (msg === 'ready') frame.current.contentWindow?.postMessage(latest.current, '*');
      else if (msg) onAction?.(msg);
    };
    window.addEventListener('message', onMessage);
    return () => window.removeEventListener('message', onMessage);
  }, [onAction]);
  useEffect(() => {
    frame.current?.contentWindow?.postMessage(updateMessage(state, level, connected), '*');
  }, [state, level, connected]);
  return (
    <iframe
      ref={frame}
      className="orb-frame"
      title="Kairo orb"
      sandbox="allow-scripts"
      srcDoc={buildSrcdoc(html)}
      data-testid="orb-custom"
    />
  );
}

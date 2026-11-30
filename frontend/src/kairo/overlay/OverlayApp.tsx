import { useCallback, useEffect, useLayoutEffect, useMemo, useRef, useState } from 'react';
import { desktop, inTauri, type HitRect, type OverlayGeometry } from '../desktop/tauri';
import { useKairoClient } from '../protocol/useKairo';
import type { DrawCommand } from '../protocol/types';
import { hitRects, sameRects } from './hit';
import { renderCommand } from './render';
import { OverlayScene } from './scene';

/** Browser fallback (dev/Playwright): `?vx=&vy=&vw=&vh=` or the window itself at (0,0). */
function browserGeometry(): OverlayGeometry {
  const q = new URLSearchParams(location.search);
  const n = (k: string, d: number) => (q.has(k) ? Number(q.get(k)) : d);
  return { x: n('vx', 0), y: n('vy', 0), width: n('vw', window.innerWidth), height: n('vh', window.innerHeight), scale: 1 };
}

export function OverlayApp() {
  const { client } = useKairoClient('overlay');
  const scene = useMemo(() => new OverlayScene(), []);
  const [version, setVersion] = useState(0);
  const [geom, setGeom] = useState<OverlayGeometry>(() => browserGeometry());
  const shown = useRef(false);
  const svg = useRef<SVGSVGElement>(null);
  const lastHits = useRef<HitRect[]>([]);
  const bump = useCallback(() => setVersion((v) => v + 1), []);

  const sync = useCallback(async () => {
    if (scene.size > 0 && !shown.current) {
      shown.current = true;
      const g = await desktop.overlayShow();
      if (g) setGeom(g);
    } else if (scene.size === 0 && shown.current) {
      shown.current = false;
      await desktop.overlayHide();
    }
  }, [scene]);

  useEffect(() => {
    const offDraw = client.on('ui.draw', (payload) => {
      scene.apply(payload, Date.now());
      bump();
      void sync();
    });
    const offPanic = client.on('guardian.panic', () => {
      scene.apply({ commands: [], replace: true }, Date.now());
      bump();
      void sync();
    });
    return () => {
      offDraw();
      offPanic();
    };
  }, [client, scene, bump, sync]);

  // TTL expiry -> overlay.done.
  useEffect(() => {
    const next = scene.nextExpiry();
    if (next === null) return;
    const t = setTimeout(() => {
      for (const id of scene.expire(Date.now())) client.call('overlay.done', { id }).catch(() => {});
      bump();
      void sync();
    }, Math.max(0, next - Date.now()) + 5);
    return () => clearTimeout(t);
  }, [version, scene, client, bump, sync]);

  const onStep = useCallback(
    (direction: 'next' | 'back') => {
      client.call('overlay.step', { direction }).catch(() => {});
    },
    [client],
  );
  const onClose = useCallback(
    (cmd: DrawCommand) => {
      scene.removePrefix(cmd.id.split(':')[0]);
      bump();
      void sync();
      client.call('overlay.done', { id: cmd.id }).catch(() => {});
    },
    [client, scene, bump, sync],
  );

  // Only step buttons take clicks; everything else stays click-through.
  useLayoutEffect(() => {
    const els = svg.current ? Array.from(svg.current.querySelectorAll('[data-hit]')) : [];
    const rects = hitRects(els);
    if (!sameRects(rects, lastHits.current)) {
      lastHits.current = rects;
      void desktop.overlayHitRegions(rects);
    }
  });

  const items = scene.list();
  return (
    <svg
      ref={svg}
      className="overlay-svg"
      viewBox={`${geom.x} ${geom.y} ${geom.width} ${geom.height}`}
      preserveAspectRatio="xMinYMin meet"
      data-count={items.length}
      data-tauri={inTauri()}
    >
      {items.map((it) => (
        <g key={`${it.cmd.id}:${it.addedAt}`}>{renderCommand(it.cmd, { onStep, onClose })}</g>
      ))}
    </svg>
  );
}

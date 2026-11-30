import { useCallback, useEffect, useMemo, useReducer, useRef, useState } from 'react';
import { desktop, listenSafe, startWindowDrag } from '../desktop/tauri';
import { KairoCallError } from '../protocol/client';
import { useKairoClient } from '../protocol/useKairo';
import type { ConfirmRequest } from '../protocol/types';
import type { OrbHtmlAction } from './bridge';
import { ClickGesture } from './gesture';
import { initialOrb, isListening, orbReducer, visualState } from './machine';
import { OrbHost } from './OrbHost';

export const ORB_SIZE = 180;
export const EXPANDED = { width: 500, height: 280 };

function errorText(err: unknown): string {
  if (err instanceof KairoCallError && err.code === 0) return 'Kairo core is not running.';
  return err instanceof Error ? err.message : String(err);
}

export function OrbApp() {
  const { client, status } = useKairoClient('orb');
  const [model, dispatch] = useReducer(orbReducer, initialOrb);
  const [side, setSide] = useState<'right' | 'left'>('right');
  const modelRef = useRef(model);
  modelRef.current = model;

  useEffect(() => dispatch({ type: 'status', status }), [status]);
  useEffect(() => {
    const offWelcome = client.onWelcome((state) => dispatch({ type: 'welcome', state }));
    const offAll = client.on('*', (topic, payload) => dispatch({ type: 'event', topic, payload, now: Date.now() }));
    // The orb window is always alive, so it is the one that raises the dashboard.
    const offOpen = client.on('ui.open_dashboard', () => void desktop.showDashboard());
    const offKey = client.on('ui.key_request', () => void desktop.showDashboard());
    return () => {
      offWelcome();
      offAll();
      offOpen();
      offKey();
    };
  }, [client]);

  // Caption expiry.
  useEffect(() => {
    if (!model.caption || model.caption.until === null) return;
    const ms = Math.max(0, model.caption.until - Date.now());
    const t = setTimeout(() => dispatch({ type: 'tick', now: Date.now() }), ms + 10);
    return () => clearTimeout(t);
  }, [model.caption]);

  const setListening = useCallback(
    (on: boolean) => {
      dispatch({ type: 'listen', on });
      client.call('assistant.listen', { on }).catch((err) => dispatch({ type: 'listen_failed', now: Date.now(), message: errorText(err) }));
    },
    [client],
  );
  const toggleListening = useCallback(() => setListening(!isListening(modelRef.current)), [setListening]);
  const openDashboard = useCallback(() => {
    void desktop.showDashboard();
    client.call('ui.open_dashboard', {}).catch(() => {});
  }, [client]);

  // Hold-to-talk from the global shortcut (Rust emits press and release).
  useEffect(() => {
    let off = () => {};
    void listenSafe<{ pressed: boolean }>('kairo://ptt', (p) => setListening(!!p.pressed)).then((f) => (off = f));
    return () => off();
  }, [setListening]);

  const gesture = useMemo(
    () => new ClickGesture({ onSingle: toggleListening, onDouble: openDashboard, onDragStart: () => void startWindowDrag() }),
    [toggleListening, openDashboard],
  );

  const onHtmlAction = useCallback(
    (action: OrbHtmlAction) => {
      if (action === 'listen') toggleListening();
      else if (action === 'open_dashboard') openDashboard();
      else client.call('assistant.cancel', {}).catch(() => {});
    },
    [client, toggleListening, openDashboard],
  );

  const respond = useCallback(
    (req: ConfirmRequest, approved: boolean) => {
      dispatch({ type: 'confirm_done', id: req.id });
      client.call('confirm.respond', { id: req.id, approved }).catch((err) =>
        dispatch({ type: 'listen_failed', now: Date.now(), message: `Could not answer: ${errorText(err)}` }),
      );
    },
    [client],
  );

  const confirm = model.confirms[0] ?? null;
  const caption = model.caption;
  const expanded = !!confirm || !!caption;
  useEffect(() => {
    const size = expanded ? EXPANDED : { width: ORB_SIZE, height: ORB_SIZE };
    void desktop.orbLayout(size.width, size.height).then((s) => setSide(s === 'left' ? 'left' : 'right'));
  }, [expanded]);

  const state = visualState(model);
  return (
    <div className={`orb-root ${expanded ? 'expanded' : ''} side-${side}`} data-state={state} data-connected={model.connected}>
      <div
        className="orb-hit"
        role="button"
        tabIndex={0}
        aria-label={`Kairo orb (${state}). Click to talk, double-click to open the dashboard.`}
        onPointerDown={(e) => {
          e.currentTarget.setPointerCapture?.(e.pointerId);
          gesture.down(e.screenX, e.screenY, e.timeStamp);
        }}
        onPointerMove={(e) => gesture.move(e.screenX, e.screenY)}
        onPointerUp={(e) => gesture.up(e.screenX, e.screenY, e.timeStamp)}
        onPointerCancel={() => gesture.cancel()}
        onKeyDown={(e) => {
          if (e.key === 'Enter' || e.key === ' ') {
            e.preventDefault();
            toggleListening();
          }
        }}
      >
        <OrbHost state={state} level={model.level} connected={model.connected} onAction={onHtmlAction} />
      </div>
      {caption && (
        <div className={`orb-caption caption-${caption.kind}`} role="status" aria-live="polite" data-testid="orb-caption">
          {caption.text}
        </div>
      )}
      {confirm && (
        <div className="orb-card" role="alertdialog" aria-label="Kairo needs your confirmation" data-testid="orb-confirm">
          <div className="orb-card-title">
            Allow this?{model.confirms.length > 1 && <span className="orb-card-count">+{model.confirms.length - 1}</span>}
          </div>
          <div className="orb-card-prompt">{confirm.prompt}</div>
          {confirm.tool && <div className="orb-card-tool">{confirm.tool} · level {confirm.level}</div>}
          <div className="orb-card-actions">
            <button type="button" className="deny" onClick={() => respond(confirm, false)}>
              Deny
            </button>
            <button type="button" className="approve" onClick={() => respond(confirm, true)} autoFocus>
              Approve
            </button>
          </div>
        </div>
      )}
    </div>
  );
}

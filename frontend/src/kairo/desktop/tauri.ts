// Thin wrappers around the Tauri runtime that are safe in a plain browser
// (Vite dev server, Playwright): every call is a no-op outside Tauri.

export function inTauri(): boolean {
  return typeof window !== 'undefined' && !!(window as { __TAURI_INTERNALS__?: unknown }).__TAURI_INTERNALS__;
}

/** Invoke a Rust command; resolves to null outside Tauri or on failure. */
export async function invokeSafe<T>(cmd: string, args?: Record<string, unknown>): Promise<T | null> {
  if (!inTauri()) return null;
  try {
    const { invoke } = await import('@tauri-apps/api/core');
    return await invoke<T>(cmd, args);
  } catch (err) {
    console.warn(`[kairo] ${cmd} failed:`, err);
    return null;
  }
}

/** Listen to a Tauri event; returns an unlisten function (no-op outside Tauri). */
export async function listenSafe<T>(event: string, handler: (payload: T) => void): Promise<() => void> {
  if (!inTauri()) return () => {};
  const { listen } = await import('@tauri-apps/api/event');
  return listen<T>(event, (e) => handler(e.payload));
}

/** Start an OS window drag from the current pointer-down (orb window). */
export async function startWindowDrag(): Promise<void> {
  if (!inTauri()) return;
  try {
    const { getCurrentWindow } = await import('@tauri-apps/api/window');
    await getCurrentWindow().startDragging();
  } catch (err) {
    console.warn('[kairo] drag failed:', err);
  }
}

export interface OverlayGeometry {
  /** Physical virtual-desktop rect the overlay window covers. */
  x: number;
  y: number;
  width: number;
  height: number;
  scale: number;
}

export interface HitRect {
  x: number;
  y: number;
  width: number;
  height: number;
}

export const desktop = {
  showDashboard: () => invokeSafe<void>('kairo_show_dashboard'),
  showOrb: () => invokeSafe<void>('kairo_show_orb'),
  /** Resize the orb window; returns which side the card goes on ("right" | "left"). */
  orbLayout: (width: number, height: number) => invokeSafe<string>('kairo_orb_layout', { width, height }),
  overlayShow: () => invokeSafe<OverlayGeometry>('kairo_overlay_show'),
  overlayHide: () => invokeSafe<void>('kairo_overlay_hide'),
  /** Interactive regions (CSS px, relative to the overlay window); empty = fully click-through. */
  overlayHitRegions: (regions: HitRect[]) => invokeSafe<void>('kairo_overlay_hit_regions', { regions }),
};

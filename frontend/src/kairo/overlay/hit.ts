import type { HitRect } from '../desktop/tauri';

/** Interactive rectangles (CSS px in the window) for click-through toggling. */
export function hitRects(elements: Iterable<{ getBoundingClientRect(): { left: number; top: number; width: number; height: number } }>, pad = 4): HitRect[] {
  const out: HitRect[] = [];
  for (const el of elements) {
    const b = el.getBoundingClientRect();
    if (b.width <= 0 || b.height <= 0) continue;
    out.push({ x: Math.floor(b.left - pad), y: Math.floor(b.top - pad), width: Math.ceil(b.width + 2 * pad), height: Math.ceil(b.height + 2 * pad) });
  }
  return out;
}

export function sameRects(a: HitRect[], b: HitRect[]): boolean {
  return a.length === b.length && a.every((r, i) => r.x === b[i].x && r.y === b[i].y && r.width === b[i].width && r.height === b[i].height);
}

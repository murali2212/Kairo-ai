// Click / double-click / drag disambiguation for the orb.
//
// - A press that moves more than `dragPx` becomes a window drag (no click).
// - A release starts a `doubleMs` window. A second release inside it (and
//   close to the first) is a double-click; otherwise the single click fires
//   when the window expires. So a double-click never also fires a single.
// - A press held longer than `holdMs` is not a click (it is push-to-talk's
//   territory, or the user changed their mind).

export interface GestureOptions {
  onSingle: () => void;
  onDouble: () => void;
  onDragStart?: () => void;
  doubleMs?: number;
  dragPx?: number;
  holdMs?: number;
  /** Max distance between the two clicks of a double-click. */
  slopPx?: number;
  setTimer?: (fn: () => void, ms: number) => unknown;
  clearTimer?: (handle: unknown) => void;
}

interface Press {
  x: number;
  y: number;
  t: number;
  dragging: boolean;
}

export class ClickGesture {
  private readonly o: Required<GestureOptions>;
  private press: Press | null = null;
  private lastUp: { x: number; y: number } | null = null;
  private timer: unknown = null;

  constructor(options: GestureOptions) {
    this.o = {
      onDragStart: () => {},
      doubleMs: 250,
      dragPx: 4,
      holdMs: 600,
      slopPx: 10,
      setTimer: (fn, ms) => setTimeout(fn, ms),
      clearTimer: (h) => clearTimeout(h as ReturnType<typeof setTimeout>),
      ...options,
    };
  }

  down(x: number, y: number, t: number): void {
    this.press = { x, y, t, dragging: false };
  }

  /** Returns true when this move started a drag. */
  move(x: number, y: number): boolean {
    const p = this.press;
    if (!p || p.dragging) return false;
    if (Math.hypot(x - p.x, y - p.y) > this.o.dragPx) {
      p.dragging = true;
      this.cancelPending();
      this.o.onDragStart();
      return true;
    }
    return false;
  }

  up(x: number, y: number, t: number): void {
    const p = this.press;
    this.press = null;
    if (!p || p.dragging) return;
    if (t - p.t > this.o.holdMs) {
      this.cancelPending();
      return;
    }
    if (this.timer !== null && this.lastUp && Math.hypot(x - this.lastUp.x, y - this.lastUp.y) <= this.o.slopPx) {
      this.cancelPending();
      this.o.onDouble();
      return;
    }
    this.cancelPending();
    this.lastUp = { x, y };
    this.timer = this.o.setTimer(() => {
      this.timer = null;
      this.lastUp = null;
      this.o.onSingle();
    }, this.o.doubleMs);
  }

  cancel(): void {
    this.press = null;
    this.cancelPending();
  }

  private cancelPending(): void {
    if (this.timer !== null) this.o.clearTimer(this.timer);
    this.timer = null;
    this.lastUp = null;
  }
}

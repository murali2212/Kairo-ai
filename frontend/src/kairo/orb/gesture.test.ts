import { beforeEach, describe, expect, it, vi } from 'vitest';
import { ClickGesture } from './gesture';

let single: ReturnType<typeof vi.fn<() => void>>;
let double: ReturnType<typeof vi.fn<() => void>>;
let drag: ReturnType<typeof vi.fn<() => void>>;
let g: ClickGesture;

function click(x: number, y: number, t: number, hold = 60) {
  g.down(x, y, t);
  g.up(x, y, t + hold);
}

beforeEach(() => {
  vi.useFakeTimers();
  single = vi.fn<() => void>();
  double = vi.fn<() => void>();
  drag = vi.fn<() => void>();
  g = new ClickGesture({ onSingle: single, onDouble: double, onDragStart: drag });
});

describe('ClickGesture', () => {
  it('fires a single click only after the double-click window', () => {
    click(50, 50, 0);
    vi.advanceTimersByTime(249);
    expect(single).not.toHaveBeenCalled();
    vi.advanceTimersByTime(1);
    expect(single).toHaveBeenCalledTimes(1);
    expect(double).not.toHaveBeenCalled();
  });

  it('turns two quick clicks into one double-click and no single', () => {
    click(50, 50, 0);
    vi.advanceTimersByTime(150);
    click(52, 51, 150);
    vi.advanceTimersByTime(1000);
    expect(double).toHaveBeenCalledTimes(1);
    expect(single).not.toHaveBeenCalled();
  });

  it('treats two slow clicks as two singles', () => {
    click(50, 50, 0);
    vi.advanceTimersByTime(300);
    click(50, 50, 300);
    vi.advanceTimersByTime(300);
    expect(single).toHaveBeenCalledTimes(2);
    expect(double).not.toHaveBeenCalled();
  });

  it('does not pair clicks that are far apart', () => {
    click(10, 10, 0);
    vi.advanceTimersByTime(100);
    click(80, 80, 100);
    vi.advanceTimersByTime(300);
    expect(double).not.toHaveBeenCalled();
    expect(single).toHaveBeenCalledTimes(1);
  });

  it('a third quick click after a double starts a new click', () => {
    click(50, 50, 0);
    click(50, 50, 100);
    click(50, 50, 200);
    vi.advanceTimersByTime(300);
    expect(double).toHaveBeenCalledTimes(1);
    expect(single).toHaveBeenCalledTimes(1);
  });

  it('a move beyond the threshold becomes a drag, not a click', () => {
    g.down(50, 50, 0);
    expect(g.move(52, 52)).toBe(false);
    expect(g.move(60, 50)).toBe(true);
    expect(g.move(70, 50)).toBe(false); // drag only starts once
    g.up(70, 50, 100);
    vi.advanceTimersByTime(500);
    expect(drag).toHaveBeenCalledTimes(1);
    expect(single).not.toHaveBeenCalled();
  });

  it('dragging during the double-click window cancels the pending single', () => {
    click(50, 50, 0);
    g.down(50, 50, 100);
    g.move(90, 90);
    g.up(90, 90, 150);
    vi.advanceTimersByTime(500);
    expect(single).not.toHaveBeenCalled();
    expect(double).not.toHaveBeenCalled();
  });

  it('ignores long presses and cancels', () => {
    click(50, 50, 0, 800);
    g.down(1, 1, 0);
    g.cancel();
    g.up(1, 1, 10);
    vi.advanceTimersByTime(500);
    expect(single).not.toHaveBeenCalled();
    g.move(5, 5); // no press: nothing happens
    expect(drag).not.toHaveBeenCalled();
  });
});

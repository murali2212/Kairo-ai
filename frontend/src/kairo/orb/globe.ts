// Placeholder globe: a Canvas2D dot-sphere that breathes with Kairo's state
// and the audio level. Cheap enough for 60 fps on an idle laptop: ~300 dots,
// no shadows or filters, and the loop pauses while the window is hidden.
// The owner's own globe (HTML) replaces this through OrbHost.

import type { OrbState } from '../protocol/types';
import { smoothLevel } from './machine';

export type GlobeState = OrbState | 'offline';

export interface GlobeInput {
  state: OrbState;
  level: number;
  connected: boolean;
}

export interface Palette {
  /** Sphere core and rim colours (rgb triplets). */
  core: [number, number, number];
  rim: [number, number, number];
  dots: [number, number, number];
  glow: [number, number, number];
  /** Rotation in radians per second. */
  spin: number;
  /** How strongly the halo follows the audio level (0..1). */
  react: number;
}

export const PALETTES: Record<GlobeState, Palette> = {
  idle: { core: [20, 16, 48], rim: [124, 92, 255], dots: [196, 186, 255], glow: [124, 92, 255], spin: 0.25, react: 0.2 },
  listening: { core: [10, 30, 52], rim: [56, 189, 248], dots: [186, 230, 253], glow: [56, 189, 248], spin: 0.45, react: 1 },
  thinking: { core: [30, 14, 52], rim: [168, 85, 247], dots: [233, 213, 255], glow: [192, 132, 252], spin: 1.4, react: 0.3 },
  speaking: { core: [12, 34, 40], rim: [45, 212, 191], dots: [204, 251, 241], glow: [45, 212, 191], spin: 0.6, react: 1 },
  working: { core: [36, 26, 10], rim: [251, 191, 36], dots: [254, 243, 199], glow: [245, 158, 11], spin: 0.9, react: 0.3 },
  needs_you: { core: [44, 24, 6], rim: [251, 146, 60], dots: [255, 237, 213], glow: [249, 115, 22], spin: 0.35, react: 0.4 },
  error: { core: [44, 10, 14], rim: [239, 68, 68], dots: [254, 202, 202], glow: [239, 68, 68], spin: 0.15, react: 0.2 },
  offline: { core: [22, 22, 28], rim: [100, 100, 116], dots: [170, 170, 184], glow: [90, 90, 110], spin: 0.08, react: 0 },
};

export function globeState(input: GlobeInput): GlobeState {
  return input.connected ? input.state : 'offline';
}

const rgba = (c: [number, number, number], a: number) => `rgba(${c[0]},${c[1]},${c[2]},${a.toFixed(3)})`;

/** Evenly spread points on a unit sphere (Fibonacci lattice). */
export function spherePoints(n: number): [number, number, number][] {
  const pts: [number, number, number][] = [];
  const golden = Math.PI * (3 - Math.sqrt(5));
  for (let i = 0; i < n; i++) {
    const y = 1 - (2 * (i + 0.5)) / n;
    const r = Math.sqrt(1 - y * y);
    const th = golden * i;
    pts.push([Math.cos(th) * r, y, Math.sin(th) * r]);
  }
  return pts;
}

const POINTS = spherePoints(300);
const TILT = 0.38;

export class GlobeRenderer {
  private input: GlobeInput = { state: 'idle', level: 0, connected: false };
  private level = 0;
  private angle = 0;
  private mix = 0; // 0..1 cross-fade towards the current palette
  private from: Palette = PALETTES.offline;
  private to: Palette = PALETTES.offline;
  private last = 0;
  private raf = 0;
  private readonly ctx: CanvasRenderingContext2D;

  constructor(private readonly canvas: HTMLCanvasElement) {
    const ctx = canvas.getContext('2d');
    if (!ctx) throw new Error('Canvas 2D is not available');
    this.ctx = ctx;
  }

  update(input: GlobeInput): void {
    const next = PALETTES[globeState(input)];
    if (next !== this.to) {
      this.from = this.current();
      this.to = next;
      this.mix = 0;
    }
    this.input = input;
  }

  start(): void {
    if (this.raf) return;
    const loop = (t: number) => {
      this.raf = requestAnimationFrame(loop);
      if (typeof document !== 'undefined' && document.hidden) return;
      this.frame(t);
    };
    this.raf = requestAnimationFrame(loop);
  }

  stop(): void {
    cancelAnimationFrame(this.raf);
    this.raf = 0;
  }

  private current(): Palette {
    const k = this.mix;
    const lerp3 = (a: [number, number, number], b: [number, number, number]) =>
      a.map((v, i) => Math.round(v + (b[i] - v) * k)) as [number, number, number];
    return {
      core: lerp3(this.from.core, this.to.core),
      rim: lerp3(this.from.rim, this.to.rim),
      dots: lerp3(this.from.dots, this.to.dots),
      glow: lerp3(this.from.glow, this.to.glow),
      spin: this.from.spin + (this.to.spin - this.from.spin) * k,
      react: this.from.react + (this.to.react - this.from.react) * k,
    };
  }

  /** Draw one frame at time ``t`` (ms). Public for tests and screenshots. */
  frame(t: number): void {
    const dt = this.last ? Math.min(64, t - this.last) : 16;
    this.last = t;
    this.mix = Math.min(1, this.mix + dt / 350);
    this.level = smoothLevel(this.level, this.input.level, dt);
    const pal = this.current();
    this.angle += (pal.spin * dt) / 1000;

    const dpr = Math.min(2, (typeof window !== 'undefined' && window.devicePixelRatio) || 1);
    const cssW = this.canvas.clientWidth || 180;
    const cssH = this.canvas.clientHeight || 180;
    if (this.canvas.width !== Math.round(cssW * dpr)) this.canvas.width = Math.round(cssW * dpr);
    if (this.canvas.height !== Math.round(cssH * dpr)) this.canvas.height = Math.round(cssH * dpr);
    const ctx = this.ctx;
    ctx.setTransform(dpr, 0, 0, dpr, 0, 0);
    ctx.clearRect(0, 0, cssW, cssH);

    const state = globeState(this.input);
    const cx = cssW / 2;
    const cy = cssH / 2;
    const base = Math.min(cssW, cssH) * 0.3;
    const breathe = 1 + 0.025 * Math.sin(t / 900);
    const lv = this.level * pal.react;
    const r = base * breathe * (1 + 0.12 * lv);

    // Halo
    const pulse = state === 'needs_you' ? 0.5 + 0.5 * Math.sin(t / 260) : 0;
    const haloR = r * (1.55 + 0.5 * lv + 0.25 * pulse);
    const halo = ctx.createRadialGradient(cx, cy, r * 0.6, cx, cy, haloR);
    halo.addColorStop(0, rgba(pal.glow, 0.45 + 0.3 * lv + 0.2 * pulse));
    halo.addColorStop(1, rgba(pal.glow, 0));
    ctx.fillStyle = halo;
    ctx.beginPath();
    ctx.arc(cx, cy, haloR, 0, Math.PI * 2);
    ctx.fill();

    // Sphere body
    const body = ctx.createRadialGradient(cx - r * 0.35, cy - r * 0.4, r * 0.1, cx, cy, r);
    body.addColorStop(0, rgba(pal.rim, 0.55));
    body.addColorStop(0.55, rgba(pal.core, 0.95));
    body.addColorStop(1, rgba(pal.core, 1));
    ctx.fillStyle = body;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.fill();

    // Dots (rotate around Y, tilt around X, orthographic projection)
    const cosA = Math.cos(this.angle);
    const sinA = Math.sin(this.angle);
    const cosT = Math.cos(TILT);
    const sinT = Math.sin(TILT);
    const wave = state === 'speaking' || state === 'listening' ? lv : 0;
    for (let i = 0; i < POINTS.length; i++) {
      const [px, py, pz] = POINTS[i];
      const x1 = px * cosA + pz * sinA;
      const z1 = -px * sinA + pz * cosA;
      const y2 = py * cosT - z1 * sinT;
      const z2 = py * sinT + z1 * cosT;
      if (z2 < -0.15) continue;
      const ripple = 1 + wave * 0.09 * Math.sin(py * 9 + t / 110);
      const sx = cx + x1 * r * 0.92 * ripple;
      const sy = cy + y2 * r * 0.92 * ripple;
      const depth = (z2 + 0.15) / 1.15;
      ctx.fillStyle = rgba(pal.dots, 0.15 + 0.75 * depth);
      const size = 0.5 + 1.3 * depth;
      ctx.fillRect(sx - size / 2, sy - size / 2, size, size);
    }

    // Rim light
    ctx.strokeStyle = rgba(pal.rim, 0.55 + 0.35 * lv);
    ctx.lineWidth = 1.5;
    ctx.beginPath();
    ctx.arc(cx, cy, r, 0, Math.PI * 2);
    ctx.stroke();

    // State accents
    if (state === 'thinking' || state === 'working') {
      const arcs = state === 'working' ? 2 : 1;
      for (let k = 0; k < arcs; k++) {
        const a0 = t / (state === 'working' ? 520 : 330) + (k * Math.PI);
        ctx.strokeStyle = rgba(pal.glow, 0.9);
        ctx.lineWidth = 2.5;
        ctx.lineCap = 'round';
        ctx.beginPath();
        ctx.arc(cx, cy, r * 1.22, a0, a0 + Math.PI * 0.55);
        ctx.stroke();
      }
    } else if (state === 'listening' || state === 'speaking') {
      const rings = 2;
      for (let k = 0; k < rings; k++) {
        const phase = ((t / 1400 + k / rings) % 1 + 1) % 1;
        ctx.strokeStyle = rgba(pal.glow, (1 - phase) * (0.35 + 0.5 * lv));
        ctx.lineWidth = 1.5;
        ctx.beginPath();
        ctx.arc(cx, cy, r * (1.05 + phase * (0.45 + 0.4 * lv)), 0, Math.PI * 2);
        ctx.stroke();
      }
    }
  }
}

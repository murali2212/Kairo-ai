// The set of drawings currently on the overlay, with ttl/replace/clear
// semantics from docs/ui-protocol.md. Pure: time is passed in.

import type { DrawCommand } from '../protocol/types';

export interface SceneItem {
  cmd: DrawCommand;
  addedAt: number;
  expiresAt: number | null;
}

export interface ApplyResult {
  /** Ids removed by `replace` or `clear` (no overlay.done for these: the core asked). */
  removed: string[];
}

export class OverlayScene {
  private items = new Map<string, SceneItem>();

  get size(): number {
    return this.items.size;
  }

  list(): SceneItem[] {
    return [...this.items.values()];
  }

  get(id: string): SceneItem | undefined {
    return this.items.get(id);
  }

  /** Apply one `ui.draw` payload. Commands are processed in order. */
  apply(payload: { commands?: unknown; replace?: unknown }, now: number): ApplyResult {
    const removed: string[] = [];
    if (payload.replace === true) {
      removed.push(...this.items.keys());
      this.items.clear();
    }
    const commands = Array.isArray(payload.commands) ? (payload.commands as DrawCommand[]) : [];
    for (const cmd of commands) {
      if (!cmd || typeof cmd.id !== 'string' || typeof cmd.kind !== 'string') continue;
      if (cmd.kind === 'clear') {
        const ids = Array.isArray(cmd.data?.ids) ? (cmd.data.ids as string[]) : [];
        const targets = ids.length ? ids : [...this.items.keys()];
        for (const id of targets) if (this.items.delete(id)) removed.push(id);
        continue;
      }
      const ttl = typeof cmd.ttl_ms === 'number' && cmd.ttl_ms > 0 ? cmd.ttl_ms : 0;
      this.items.set(cmd.id, { cmd, addedAt: now, expiresAt: ttl ? now + ttl : null });
    }
    return { removed: [...new Set(removed)] };
  }

  /** Drop expired drawings; returns their ids (the overlay reports them with overlay.done). */
  expire(now: number): string[] {
    const gone: string[] = [];
    for (const [id, item] of this.items) {
      if (item.expiresAt !== null && item.expiresAt <= now) {
        this.items.delete(id);
        gone.push(id);
      }
    }
    return gone;
  }

  /** Remove one drawing (user closed it); true when it existed. */
  remove(id: string): boolean {
    return this.items.delete(id);
  }

  /** Remove every drawing whose id starts with `prefix` (a teach-me session). */
  removePrefix(prefix: string): string[] {
    const gone = [...this.items.keys()].filter((id) => id === prefix || id.startsWith(`${prefix}:`));
    for (const id of gone) this.items.delete(id);
    return gone;
  }

  nextExpiry(): number | null {
    let next: number | null = null;
    for (const item of this.items.values()) {
      if (item.expiresAt !== null && (next === null || item.expiresAt < next)) next = item.expiresAt;
    }
    return next;
  }
}

# Kairo orb: contract for a custom globe

The orb window (`orb.html`, 180 x 180 CSS px, transparent, frameless, always on
top) shows Kairo's globe. Until a custom design is supplied it draws a
built-in Canvas2D placeholder. To use your own design:

1. Put a **self-contained** HTML file at
   `frontend/src/kairo/orb/custom/index.html` (inline CSS and JS; images as
   `data:` URLs; no external URLs: the app's CSP blocks them).
2. Rebuild (`npm run build` / `npm run build:tauri`). The file is bundled as
   text and replaces the placeholder automatically. Delete it to go back.

## How it is hosted

- The HTML runs in `<iframe sandbox="allow-scripts" srcdoc=...>`: scripts run,
  but it has an opaque origin, no access to the app, Tauri, storage or the
  network beyond what the CSP allows.
- The iframe fills the 180 x 180 orb area. Make the background transparent
  (`html, body { background: transparent; margin: 0 }`) and centre the globe.
- **Pointer input never reaches the iframe.** A transparent layer above it
  handles single click (talk), double-click (dashboard) and drag (move the
  window), so these work the same with any design. Use `kairoOrb.request()`
  if your design needs to trigger an action itself.
- Keep it light: aim for 60 fps with low CPU (prefer CSS animations, Canvas2D
  or a small WebGL scene; pause work when `document.hidden`).

## Input: state and audio level

A bridge script is injected before your HTML. It defines `window.kairoOrb`
and delivers updates whenever the state or level changes (level updates
arrive at up to ~30 Hz). Use whichever style you prefer:

```js
// 1. A hook (you may also assign window.kairoOrb = { update(...) {...} })
window.kairoOrb.update = (state, level, detail) => { /* ... */ };

// 2. A subscription (called immediately with the last known update)
window.kairoOrb.onUpdate(({ state, level, connected }) => { /* ... */ });

// 3. A DOM event
window.addEventListener('kairo-orb', (e) => { const { state, level } = e.detail; });
```

| Field | Values |
|---|---|
| `state` | `idle`, `listening`, `thinking`, `speaking`, `working`, `needs_you`, `error` |
| `level` | `0.0` to `1.0`: mic loudness while listening, speech loudness while speaking (raw; smooth it yourself) |
| `connected` | `false` while the Kairo core is not reachable (show a dimmed globe) |

`needs_you` means a confirmation card is open next to the orb.

Raw message format (if you listen to `message` yourself; check
`event.source === parent`):
`{"source": "kairo-host", "type": "update", "state": "...", "level": 0.42, "connected": true}`.

## Output: actions

```js
window.kairoOrb.request('listen');          // toggle listening (same as a click)
window.kairoOrb.request('open_dashboard');  // same as a double-click
window.kairoOrb.request('cancel');          // stop speaking / current work
```

Other actions are ignored. The bridge posts
`{"source": "kairo-orb", "type": "action", "action": "...", "params": {}}` to
the host, and `{"source": "kairo-orb", "type": "ready"}` on load (the host
answers with the current state).

# Kairo UI protocol (core ⇄ orb / dashboard / overlay)

Transport: WebSocket at `ws://127.0.0.1:{port}/ws`. Default port **47821** (config `ui.port`).
Messages are UTF-8 JSON objects, one per WebSocket text frame.

## Authentication
- On start the core writes a random token to `<kairo config dir>/ui_token` (file mode 600 where supported).
- The client's **first** message must be:
  ```json
  {"type": "hello", "token": "<ui_token>", "client": "orb" | "dashboard" | "overlay" | "cli", "version": 1}
  ```
- The server replies with `{"type": "welcome", "state": {...}}` or closes the connection with code 4401.
- The server rejects any HTTP `Origin` header that is not absent, `null`, `tauri://localhost`, `http://tauri.localhost`,
  `https://tauri.localhost`, or `http://localhost:*` / `http://127.0.0.1:*`. This blocks web pages from talking to Kairo.

`state` = `{"orb": "<OrbState>", "speaking": bool, "listening": bool, "tasks": [...], "models": {role: [chain]}}`.

## Server → client: events
```json
{"type": "event", "topic": "<Topic value>", "payload": { ... }}
```
| Topic | Payload |
|---|---|
| `voice.level` | `{"level": 0.0-1.0}` (mic/speech loudness, at most ~30 Hz) |
| `voice.barge_in` | `{"heard": str}`: the words actually played before the interruption |
| `ui.orb_state` | `{"state": "idle\|listening\|thinking\|speaking\|working\|needs_you\|error", "level": 0.0-1.0}` (level = mic/speech loudness, at most ~30 Hz) |
| `voice.partial` / `voice.final` | `{"text": str, "turn_id": str}` |
| `brain.token` | `{"text": str, "turn_id": str}` |
| `brain.answer` | `{"text": str, "turn_id": str}` |
| `action.start` / `action.end` | `{"action_id", "tool", "args", "ok"?, "message"?}` |
| `guardian.confirm_request` | `{"id": str, "prompt": str, "tool": str, "level": int, "needs_voice_or_click": bool}` |
| `guardian.blocked` | `{"tool": str, "reason": str}` |
| `guardian.panic` | `{}` |
| `tasks.update` | `{"id", "title", "status": "queued\|running\|needs_you\|done\|failed", "detail"}` |
| `ui.draw` | `{"commands": [DrawCommand...], "replace": bool}` |
| `ui.open_dashboard` | `{}`: show and focus the dashboard window |
| `ui.key_request` | `{"id": str, "provider": str, "label": str, "replace": bool}`: open the secure API-key box in the dashboard; the dashboard answers with `keys.set` |
| `models.changed` | `{"roles": {role: [chain]}}` |

`DrawCommand` is the JSON form of `kairo.assistant.contracts.DrawCommand`:
`{"id", "kind": "arrow|circle|box|highlight|text|path|chart|diagram|step|clear", "points": [x1,y1,...], "label",
"color", "width", "ttl_ms", "data"}`. Coordinates are virtual-desktop pixels. `data` for `chart`:
`{"type": "bar|line|pie", "title", "labels": [...], "series": [{"name", "values": [...]}]}`; for `diagram`:
`{"nodes": [{"id","label","x","y"}], "edges": [{"from","to","label"}]}`; for `step`:
`{"index": int, "total": int, "text": str}`.

## Client → server: calls
```json
{"type": "call", "id": 7, "method": "<name>", "params": {...}}
```
Reply: `{"type": "result", "id": 7, "result": ...}` or `{"type": "error", "id": 7, "error": {"code": int, "message": str}}`.

| Method | Params | Notes |
|---|---|---|
| `state.get` | `{}` | Returns `state` |
| `assistant.send_text` | `{"text": str}` | Same as speaking it (origin `text`). Returns `{"turn_id"}` at once; the answer arrives as `brain.answer` |
| `assistant.listen` | `{"on": bool}` | Orb single-click / push-to-talk |
| `assistant.cancel` | `{}` | Stop current speech/generation/actions |
| `assistant.panic` | `{}` | Guardian panic |
| `assistant.resume` | `{}` | Clear a panic stop (same as saying "resume") |
| `confirm.respond` | `{"id": str, "approved": bool}` | A click counts as owner confirmation |
| `ui.open_dashboard` | `{}` | Orb double-click; core rebroadcasts `ui.open_dashboard` |
| `overlay.done` | `{"id": str}` | Overlay finished/closed a drawing or a teach-me step |
| `overlay.step` | `{"direction": "next\|back"}` | Teach-me navigation |
| `models.list` | `{}` | Current role chains and providers (for the chat box's model picker) |
| `models.switch` | `{"target": "auto" \| "local" \| model, "role": "all" \| role}` | Manual model choice; runs `models.use_cloud` / `models.use_local` / `models.switch` through Guardian |
| `keys.set` | `{"provider": str, "key": str}` | Secure key entry; **dashboard clients only** (4003 otherwise); the key is never echoed back |

Error codes: 4001 bad request, 4003 forbidden, 4040 unknown method, 5000 internal.

## Window behaviour (desktop app)
- **Orb**: the only window shown when Kairo is called. Small, frameless, transparent, always on top.
  Single click = talk (toggle listening). **Double-click = open the dashboard.**
- **Dashboard**: hidden at startup; shown only on orb double-click or a `ui.open_dashboard` event. Closing hides it.
- **Overlay**: full virtual-desktop, transparent, click-through, always on top; renders `ui.draw` commands.

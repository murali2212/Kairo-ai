---
name: screen-teaching
description: Teach the user on their own screen when they say "I don't know how", "guide me", "show me where", "where is the button for", "walk me through", or "teach me how to do this" - find the right control with screen capture, OCR and UI Automation, then draw arrows, circles, highlights and numbered step callouts on the overlay, explain one step at a time, wait for the user to do it, and clear the drawings afterwards. Works for Windows Settings, apps, websites and editors (CapCut, Excel, Photoshop...).
license: Apache-2.0
allowed-tools: screen.capture screen.ocr uia.find overlay.draw overlay.clear apps.open web.open windows.list
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: i don't know how; i dont know how; guide me; show me where; show me how; where is the button; where do i click; walk me through; teach me how; help me find; point to it; how do i change; step by step on screen; draw on my screen
  kairo-summary: Locate each target with uia.find (preferred) or screen.ocr/screen.capture, then overlay.draw a step callout + arrow/circle at its real coordinates; speak one short instruction, wait for the user (overlay.step next / they click), re-capture to verify, then the next step; overlay.clear at the end. Never click for the user unless asked.
---

# Screen teaching (guide me / show me)

The goal is that the user **does it themselves** and learns. Kairo points,
explains and waits. Only click for them if they say "just do it".

## Loop

1. **Understand the goal** in one line ("change the desktop wallpaper").
   Plan the steps (usually 3-6). Prefer the shortest path (an `ms-settings:`
   URI from `windows-power-user` can open the right page directly: offer it).
2. **Look:** `screen.capture` (target `screen`) to see what is open, and
   `windows.list` to know which app is in front.
3. **Find the target** of the current step:
   - `uia.find` with the app and the control name/role (for example
     `{"app": "Settings", "query": "Personalization"}`). It returns the
     element's bounding rectangle in virtual-desktop pixels: use its centre.
   - If UIA finds nothing (custom-drawn apps, web canvases), use `screen.ocr`
     and match the label text, or ask the vision model for coordinates on the
     captured image.
   - If the target is not visible (scrolled away, inside a closed menu), say so
     and point at what to click first.
4. **Draw** with `overlay.draw` (examples below): one `step` callout near the
   target, plus an `arrow` to it or a `circle`/`highlight` around it. Use the
   real coordinates; keep the callout off the target itself.
5. **Say one short sentence**: "Step 2 of 4: click Personalization, circled on
   the left." Then **wait**: the user clicks, says "next"/"done", or presses
   Next on the overlay (`overlay.step` arrives).
6. **Verify** with a new `screen.capture` that the screen changed as expected.
   If not, re-point and explain differently; after two misses, offer to do it
   for them.
7. **Finish:** `overlay.clear`, summarise in one line ("Done: wallpaper set.
   Next time: Settings, Personalization, Background.") and offer to remember
   the steps.

Coordinates are virtual-desktop pixels across all monitors (the second monitor
may start at x = 1920 or at negative x). `points` is a flat list
`[x1, y1, x2, y2, ...]`. Colours: purple `#7C5CFF` for pointers, yellow
`#FFD400` for highlights, green `#22C55E` for "done".

## DrawCommand examples (`overlay.draw` args)

Step 1 of 3, the target (Start button) is at about (24, 1056):

```json
{"commands": [
  {"kind": "step", "points": [140, 900], "label": "Open Start",
   "data": {"index": 1, "total": 3, "text": "Click the Start button at the bottom-left."}},
  {"kind": "arrow", "points": [150, 960, 40, 1045], "color": "#7C5CFF", "width": 5},
  {"kind": "circle", "points": [24, 1056, 26], "color": "#7C5CFF", "width": 4}
]}
```

Highlight a whole control (rectangle from `uia.find`: left 312, top 410,
right 612, bottom 452):

```json
{"commands": [
  {"kind": "highlight", "points": [312, 410, 612, 452], "color": "#FFD400", "ttl_ms": 0},
  {"kind": "step", "points": [640, 380], "label": "Background",
   "data": {"index": 2, "total": 3, "text": "Click Background to choose a picture."}}
]}
```

Box plus a text label (for a region rather than a single button):

```json
{"commands": [
  {"kind": "box", "points": [900, 200, 1500, 640], "color": "#7C5CFF", "width": 3},
  {"kind": "text", "points": [900, 180], "label": "Your recent pictures are here"}
]}
```

Clear between steps when the old drawings would confuse: `overlay.clear` (or a
`{"kind": "clear"}` command first in the next `overlay.draw`).

## Worked example: "I don't know how to change my wallpaper, guide me"

1. Step 1/3: draw a callout + arrow to Start, or offer the shortcut: "Or I can
   open Background settings directly." (`ms-settings:personalization-background`).
2. Step 2/3: in Settings, `uia.find` "Personalization" then "Background";
   highlight it and wait.
3. Step 3/3: highlight "Browse photos" / the picture list; wait for the pick;
   verify the wallpaper changed with `screen.capture`; `overlay.clear`; done.

## Tips

- Talk like a patient friend; no jargon ("the gear icon", not "the Settings
  glyph").
- One instruction per step. If the user is lost, zoom out: draw a `box` around
  the area first, then the exact button.
- Never type passwords or confirm payments for the user while teaching.
- Remote (phone) requests cannot draw on the PC screen; describe the steps instead.

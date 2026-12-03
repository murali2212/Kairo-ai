---
name: explain-with-visuals
description: Explain ideas, numbers and processes visually on the screen overlay - choose between a chart (bar, line, pie), a diagram (boxes and arrows for flows, systems, relationships) or a quick sketch with labels, then draw it step by step with overlay.draw while speaking. Use when the user says "explain this with a diagram", "draw it", "visualise this", "show me a chart", "how does X work", "compare these numbers", "make it easier to understand", or when a spoken answer would be clearer as a picture.
license: Apache-2.0
allowed-tools: overlay.draw overlay.clear screen.capture web.search
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: explain with a diagram; draw it; draw a diagram; visualise this; visualize this; show me a chart; make a graph; chart this; how does it work; explain visually; flowchart; mind map; compare these numbers; timeline
  kairo-summary: Numbers over categories -> bar chart; change over time -> line; parts of a whole (<= 5 parts) -> pie; steps/flows/systems -> diagram (nodes+edges); spatial or physical ideas -> sketch with path/arrow/text. Build overlay.draw commands (kind chart/diagram per docs/ui-protocol.md), reveal in 2-4 stages while speaking, clear when done.
---

# Explain with visuals

## Pick the form

| The idea is... | Draw | Command kind |
|---|---|---|
| Compare amounts across categories | bar chart | `chart`, `type: bar` |
| Change over time / trend | line chart | `chart`, `type: line` |
| Parts of a whole (<= 5 parts, sums to 100%) | pie chart | `chart`, `type: pie` |
| A process, pipeline or cause and effect | flow diagram, left to right | `diagram` |
| A system with parts that talk to each other | box-and-arrow diagram | `diagram` |
| A hierarchy / family tree / org chart | top-down tree | `diagram` |
| Something physical or spatial (orbit, circuit, room layout) | sketch | `path`, `circle`, `arrow`, `text` |
| One key number | big `text` label, no chart | `text` |

If the data is not given, get it first (`web-research`) and cite the source in
the chart title or spoken answer. Never invent numbers for a chart.

## Payloads (per docs/ui-protocol.md)

`chart` data: `{"type": "bar|line|pie", "title", "labels": [...], "series": [{"name", "values": [...]}]}`.
`points` = `[x, y, width, height]` of the chart area.

```json
{"commands": [
  {"kind": "chart", "points": [1200, 200, 640, 400],
   "data": {"type": "bar", "title": "Reel views last week",
            "labels": ["Mon", "Tue", "Wed", "Thu", "Fri"],
            "series": [{"name": "views", "values": [1200, 3400, 900, 5100, 2600]}]}}
]}
```

`diagram` data: `{"nodes": [{"id", "label", "x", "y"}], "edges": [{"from", "to", "label"}]}`
with node `x, y` in screen pixels (node centres).

```json
{"commands": [
  {"kind": "diagram", "points": [300, 250, 1200, 400],
   "data": {"nodes": [
       {"id": "mic", "label": "Microphone", "x": 400, "y": 450},
       {"id": "stt", "label": "Speech to text", "x": 750, "y": 450},
       {"id": "llm", "label": "Language model", "x": 1100, "y": 450},
       {"id": "tts", "label": "Text to speech", "x": 1450, "y": 450}],
     "edges": [
       {"from": "mic", "to": "stt", "label": "audio"},
       {"from": "stt", "to": "llm", "label": "words"},
       {"from": "llm", "to": "tts", "label": "answer"}]}}
]}
```

Sketch (Earth orbiting the Sun): a `circle` for the Sun (`points: [cx, cy, r]`),
a `path` polyline approximating the orbit, an `arrow` for direction and `text`
labels.

## Layout rules

- Put drawings where they do not cover what the user is working on: capture the
  screen first and use an empty area (or the right third of the main monitor).
- At most 6-7 nodes or bars; split bigger ideas into stages.
- Left to right for time and flow, top to bottom for hierarchy.
- Short labels (1-3 words); the explanation is spoken.

## Reveal step by step

Send the drawing in 2-4 `overlay.draw` calls, one per idea, each followed by
one or two spoken sentences ("First the mic hears you... then the text goes to
the model..."). Ask "Make sense?" at the end, then `overlay.clear` when the
user moves on (or set `ttl_ms` for drawings that should fade on their own).

For a permanent copy (slides, report), hand the same data to
`data-analysis-and-charts` or `presentation-builder`.

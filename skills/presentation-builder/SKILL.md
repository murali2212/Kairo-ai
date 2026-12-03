---
name: presentation-builder
description: Build slide decks and presentations - outline the story, write slide titles that state the point, add charts, images and speaker notes, and produce a .pptx with python-pptx (or a PDF carousel), or build it in PowerPoint by driving the app. Use when the user says "make a presentation", "create slides about", "build a pitch deck", "turn this report into slides", "make a PowerPoint", or "make a LinkedIn carousel PDF".
license: Apache-2.0
allowed-tools: files.search files.open files.write shell.run apps.open uia.find input.hotkey screen.capture
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: make a presentation; create slides; build a pitch deck; powerpoint; slide deck; turn this into slides; pptx; keynote; carousel pdf; presentation about
  kairo-summary: Agree audience, goal and length, write an outline of action titles (one point per slide, 10-12 slides for 10 minutes), then generate .pptx with python-pptx (title + up to 3 bullets or one visual per slide, speaker notes) via shell.run; open it and offer revisions.
---

# Presentation builder

1. **Brief:** audience, goal (inform, persuade, teach), length, brand colours or
   template file. Ask only what is missing.
2. **Outline as action titles**: each slide title is a full sentence stating
   its point ("Reels drove 70% of new followers"). Typical arc: hook, problem,
   insight, 3 supporting points, proof (data), plan/ask, summary.
3. **Slides:** one idea per slide, at most 3 short bullets or one visual,
   speaker notes carry the detail. Charts come from `data-analysis-and-charts`,
   images from `resource-gathering` (with credits on the last slide).
4. **Build** with python-pptx via `shell.run`: `Presentation(template or None)`,
   `slide_layouts[1]` for title+content, `slide.notes_slide.notes_text_frame.text`
   for notes, `add_picture` for images, 16:9 (13.333 x 7.5 in). Save
   `<topic>.pptx`, open it (`files.open`), describe it in two sentences.
5. **Carousel PDF** for LinkedIn: 1080x1350 slides rendered with
   `thumbnails-and-graphics`, combined into a PDF.
6. Revise on feedback; keep the original file and save versions.

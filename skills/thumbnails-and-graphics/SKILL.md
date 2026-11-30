---
name: thumbnails-and-graphics
description: Design YouTube thumbnails, Shorts covers, quote cards, carousel slides and simple social graphics with big readable text on images, using a tested Pillow helper (or HTML render for rich layouts). Knows thumbnail principles - 3-5 words, one face or object, high contrast, readable at phone size. Use when the user says "make a thumbnail", "design a cover", "make a quote card", "make a graphic for my post", "put text on this image", or "make carousel slides".
license: Apache-2.0
allowed-tools: files.search files.open files.open_folder shell.run screen.capture
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: make a thumbnail; youtube thumbnail; thumbnail for; design a cover; reel cover; quote card; make a graphic; put text on this image; text on image; carousel slides; poster; banner; social graphic
  kairo-summary: Use skills/thumbnails-and-graphics/scripts/thumbnail.py - 'thumb' (1280x720, 3-5 words, side text, accent word, badge, background frame from video.py thumbs) and 'quote' (1080x1080/1080x1350 cards); 'html' renders HTML via Playwright. Make 2-3 variants, show them, let the user pick.
---

# Thumbnails and graphics

Helper: `scripts/thumbnail.py` (Pillow >= 10.1). Text auto-fits: it wraps and
shrinks until it fits, with a thick outline so it reads on any background.

## Thumbnail principles

1. **3-5 words**, never the full title. The text adds to the title, it does
   not repeat it.
2. **One focal point:** a face with clear emotion or one object, on one side;
   text on the other side.
3. **Contrast:** bright text with a dark outline on a darkened or simple
   background; one accent colour for the key word.
4. **Readable at 160x90:** check by viewing the image small. If you cannot
   read it, cut words.
5. **Consistent brand:** same font, accent colour and layout across a series
   (store the user's choices in memory).

## Steps

1. Get a background: a frame from the video
   (`video.py thumbs in.mp4 frames/ --count 8`, then pick the most expressive),
   a user photo, or a licensed image from `resource-gathering`.
2. Render 2-3 variants:
   ```
   python scripts/thumbnail.py thumb v1.png --title "I quit my job" --bg frames/thumb_04.jpg --side left --accent-words quit
   python scripts/thumbnail.py thumb v2.png --title "Day 1 alone" --bg frames/thumb_02.jpg --side right --badge new
   ```
3. Open them (`files.open`), describe the differences in one line each, and let
   the user pick or tweak (shorter text, other frame, other accent colour).

Sizes: YouTube 1280x720 (< 2 MB, JPEG/PNG); Shorts/Reels cover 1080x1920 (keep
text in the middle third); Instagram feed 1080x1350; LinkedIn 1200x627.

## Quote cards and carousel slides

```
python scripts/thumbnail.py quote card.png --quote "Make it work, then make it fast." --author "Kent Beck" --size 1080x1350
```
For a carousel, render one card per slide with the same size, colours and font;
number the files `slide_01.png` ... in order.

## Rich layouts

For gradients, emoji, multiple fonts or brand templates, write a small HTML
page and render it: `python scripts/thumbnail.py html card.html card.png --size 1080x1080`
(needs Playwright with Chromium; if missing, say so and fall back to Pillow).

## Rules

- Only use images the user owns or that `resource-gathering` cleared; keep the
  attribution file with the project.
- No misleading thumbnails (fake screenshots, faces of people who are not in
  the video).

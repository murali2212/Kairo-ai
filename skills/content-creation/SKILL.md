---
name: content-creation
description: Create content in the user's own voice - scroll-stopping hooks, short-form video scripts (Reels, Shorts, TikTok), long-form YouTube outlines, carousel slides, captions and calls to action, newsletters and LinkedIn posts, and repurposing one long video or article into many shorts and posts. Learns and remembers the user's tone and personal-brand guidelines. Use when the user says "write a script", "give me a hook", "content ideas", "what should my next reel be about", "write a caption", "turn this video into shorts", "make a carousel", or "make this sound like me".
license: Apache-2.0
allowed-tools: files.search files.open files.write web.search clipboard.write
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: write a script; reel script; video script; give me a hook; hooks for; content ideas; what should i post about; write a caption; caption for this; make a carousel; carousel slides; repurpose this video; turn this into shorts; clip this podcast; linkedin post; newsletter; personal brand; my tone; sound like me; call to action
  kairo-summary: Load the user's voice profile from memory first (ask 4 questions if none). Hooks- one clear promise in under 2 s; short-form = hook, setup, 3 beats, payoff, CTA in 20-45 s; carousel = 7-10 slides one idea each; repurpose long videos by finding self-contained 20-60 s moments from the transcript. Offer 3 options, never invent facts or results.
---

# Content creation

## 0. Voice first

Look for the user's saved voice profile in memory ("brand voice", "tone").
If there is none, ask once and save the answers as a profile:
1. Who is the audience (one sentence)?
2. Three words for your tone (for example: casual, blunt, funny)?
3. Words or styles you never use (corporate jargon, emojis, slang)?
4. Paste 2-3 posts or scripts you loved writing.

Then write like the samples: sentence length, slang, humour, language mix
(Hinglish, Spanglish, ...). Do not add filler like "In today's fast-paced
world". Run final text through the `humanizer` skill's checklist when it is
installed.

## 1. Hooks (first 1-2 seconds)

Give **three** options in different styles and recommend one:
- Outcome: "I edited 100 reels in a day. Here is the setup."
- Contrarian: "Stop posting every day. Do this instead."
- Curiosity gap: "This one setting doubled my watch time."
- Direct address: "If you film on your phone, fix this first."
- Story cold open: start mid-action, explain later.
Rules: one idea, concrete numbers, under about 12 words, matching on-screen text.
Never promise results the user cannot back up.

## 2. Short-form script (20-45 s)

```
HOOK (0-2 s): spoken line + on-screen text
SETUP (2-6 s): why this matters to the viewer
BEAT 1 / BEAT 2 / BEAT 3 (6-35 s): one point each, show don't tell (B-roll notes)
PAYOFF (35-40 s): the result or the twist
CTA (last 3 s): one action (follow for part 2, comment a word, save this)
```
Write it in two columns when useful: SAY | SHOW. Keep sentences short enough to
read aloud in one breath; aim for about 2.5 words per second.

## 3. Long-form YouTube outline

Title options (3), thumbnail text (3-4 words; hand to
`thumbnails-and-graphics`), cold open, promise, chapters with timestamps
placeholders, retention resets every 60-90 s (a question, a reveal), ending
that points to the next video.

## 4. Carousels (Instagram/LinkedIn)

7-10 slides, one idea per slide, 15-30 words each. Slide 1 = hook plus
promise, slides 2-8 = steps/examples, last slide = summary + CTA. Render slides
with `thumbnails-and-graphics` (quote cards at 1080x1350) or
`presentation-builder` for a PDF document post.

## 5. Captions

First line repeats the hook (it is all people see before "more"), 1-3 short
paragraphs, a question to invite comments, CTA, then 3-5 specific hashtags.
Respect the platform limits in the `social-media-manager` specs.

## 6. Repurposing one long video into many pieces

1. Transcribe it (`captions-subtitles`).
2. Find 5-10 moments that stand alone: a strong first sentence, one idea, 20-60
   s, ends on a payoff. List them with start/end times and a proposed hook.
3. Let the user pick, then cut each with `video-editing`
   (`video.py cut`, `silence-cut`, `export --preset reels`) and add karaoke captions.
4. Also derive: a thread/LinkedIn post from the key points, a carousel from
   the steps, a newsletter section, and quote cards from the best lines.

## 7. Ideas

When asked "what should I post", combine: the user's pillars (from memory),
what performed best last week (`social-media-manager` report), and current
questions in the niche (`web-research`). Offer 5 ideas with a hook each.

Facts in content must be true: verify claims with `web-research` and keep
sources for anything statistical.

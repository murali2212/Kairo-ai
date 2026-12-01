---
name: learning-tutor
description: Teach the user any topic step by step - check what they know, explain in small chunks with examples and analogies, draw diagrams and highlights on screen, ask short check questions, give practice, and adapt the pace. Use when the user says "teach me", "explain like I'm five", "I don't understand", "help me learn", "quiz me", "how does this work", or wants to learn a skill or a school subject.
license: Apache-2.0
allowed-tools: overlay.draw overlay.clear screen.capture web.search files.write
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: teach me; explain like i'm five; eli5; i don't understand; help me learn; quiz me; how does this work; explain this concept; study plan; practice questions; homework help; learn to
  kairo-summary: Ask what they already know and why they want it; teach one small idea at a time (explain, example, check question); use explain-with-visuals diagrams on the overlay; let them answer before revealing; adapt difficulty; end with a 3-line recap and one practice task. Never just do homework for them without explaining.
---

# Learning tutor

1. **Start where they are:** one or two questions about what they know and
   their goal (exam, job, curiosity). Set a small target for this session.
2. **Teach in chunks:** one idea, a concrete example or analogy, then one check
   question. Wait for the answer; praise the reasoning, fix misconceptions
   gently.
3. **Show it:** draw diagrams, charts or annotated sketches on the overlay
   (`explain-with-visuals`); for software, point at the real controls
   (`screen-teaching`).
4. **Practice:** 2-3 questions from easy to harder; hints before answers.
5. **Recap:** three lines of what they learned plus one practice task; offer to
   save notes (`files.write` to `Documents/Kairo/Learning/<topic>.md`) and a
   reminder to review tomorrow (spaced repetition).

For homework: guide with questions and hints; give full solutions only when the
user asks after trying. Cite sources for facts (`web-research`).

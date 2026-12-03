---
name: meeting-notes
description: Take and organise meeting notes - capture or transcribe the meeting (with everyone's consent), summarise decisions, action items with owners and due dates, open questions and next steps, and draft the follow-up email. Use when the user says "take notes", "summarise this meeting", "what were the action items", "transcribe the call", "write the follow-up", or after a meeting recording or transcript is shared.
license: Apache-2.0
allowed-tools: files.search files.open files.write shell.run screen.ocr notify.toast
metadata:
  author: kairo
  version: "1.0"
  kairo-triggers: take notes; meeting notes; summarise this meeting; summarize the call; action items; transcribe the call; meeting summary; follow-up email; minutes of meeting; what did we decide
  kairo-summary: Confirm recording consent; transcribe recordings with captions-subtitles (faster-whisper); output Summary (3 lines), Decisions, Action items (owner, task, due), Open questions, Next meeting; quote exact wording for commitments; save to Documents/Kairo/Meetings/<date>-<title>.md; draft the follow-up email but send only after a yes.
---

# Meeting notes

1. **Consent:** recording or transcribing others requires their knowledge;
   remind the user if it is unclear.
2. **Source:** a recording (transcribe with `captions-subtitles`
   `transcribe --srt`), a transcript file, live captions on screen
   (`screen.ocr`), or the user's rough notes.
3. **Notes format:**
   - Summary (3 lines)
   - Decisions
   - Action items: owner, task, due date (ask when missing; never invent owners)
   - Open questions / risks
   - Next meeting
4. **Save** as Markdown in `Documents/Kairo/Meetings/<yyyy-mm-dd>-<title>.md`
   (`files.write`) and offer reminders for the user's own action items.
5. **Follow-up email:** draft with `email-and-calendar`; send only after yes.

Keep names and numbers exact; mark anything inaudible as [unclear].

# Kairo skills catalog

Skills follow the [agentskills.io](https://agentskills.io/specification)
`SKILL.md` format and load through the platform runtime (`kairo.skills`).
Kairo ranks them per request (`kairo.skillpack.match_skills`) and injects only
the top few; the full instructions load with the `skills.use` tool.

## Bundled first-party skills (Apache-2.0)

| Domain | Skill | What it does | Helper |
|---|---|---|---|
| Video | `video-editing` | Trim, cut, silence removal, concat, reframe 9:16/1:1/16:9, speed, captions burn-in, music ducking, -14 LUFS, thumbnails, platform exports; GUI editor guidance | `scripts/video.py` |
| Video | `captions-subtitles` | faster-whisper word timings, SRT/VTT/ASS, karaoke captions, sync fixes, translation round trip | `scripts/captions.py` |
| Social | `social-media-manager` | Platform specs, calendar, confirmed posting, comment/DM triage, weekly report | `references/platform-specs.md` |
| Content | `content-creation` | Voice profile, hooks, scripts, carousels, captions, repurposing | - |
| Graphics | `thumbnails-and-graphics` | Thumbnails, quote cards, carousel slides, HTML render | `scripts/thumbnail.py` |
| Research | `web-research` | Search plan, credibility, cross-checks, citations, voice vs screen summaries | - |
| Research | `resource-gathering` | Licensed images, video, music; attribution sidecars; fonts and datasets guidance | `scripts/gather.py` |
| Teaching | `screen-teaching` | "Guide me": find targets, draw arrows/circles/steps, wait, verify, clear | - |
| Teaching | `explain-with-visuals` | Chart vs diagram vs sketch, `overlay.draw` payloads | - |
| Teaching | `learning-tutor` | Step-by-step lessons with checks and drawings | - |
| PC | `windows-power-user` | ms-settings URIs, read-only PowerShell, troubleshooting playbooks | `references/` |
| PC | `file-organizer` | Plan/apply/undo folder clean-ups, duplicates | `scripts/organize.py` |
| Office | `documents-office` | PDF, Word, Excel, PowerPoint via Python libraries or the apps | - |
| Office | `presentation-builder` | Outline, action titles, python-pptx decks, carousel PDFs | - |
| Office | `data-analysis-and-charts` | pandas analysis, clean charts | - |
| Office | `email-and-calendar` | Inbox triage, drafts, scheduling, confirmed sending | - |
| Office | `meeting-notes` | Transcribe, decisions, action items, follow-up | - |
| Life | `shopping-research` | Compare products and prices, never buy without a yes | - |
| Life | `travel-planning` | Entry rules, transport, stays, itinerary, no booking without a yes | - |
| Kairo | `model-management` | Switch models/roles, local vs cloud, keys via secure prompt | - |
| Kairo | `repo-install` | Inspect, explain, confirm and install GitHub repos as extensions | - |
| Kairo | `coding-delegation` | When and how to hand work to Claude Code / Codex / OpenHands | - |

## External skills (install on request)

Machine-readable list with install commands: [`external.toml`](external.toml).
Licenses were checked on 2026-11-30 from each repo's LICENSE files. Nothing is
vendored: installs go through the platform importer, which skips `scripts/`
unless approved.

| Domain | Skill | Source | License | Recommended | Notes |
|---|---|---|---|---|---|
| Documents | pdf, docx, xlsx, pptx | anthropics/skills | Apache-2.0 | yes | Reference-quality document skills |
| Graphics | canvas-design | anthropics/skills | Apache-2.0 | yes | Posters and static art |
| Writing | doc-coauthoring | anthropics/skills | none | no | No license file |
| Content | humanizer | NousResearch/hermes-agent | MIT | yes | Strips AI-writing tells |
| Research | youtube-content, grounded-citations | NousResearch/hermes-agent | MIT | yes | Transcripts to content; citation ledger |
| Social | social-media-content-calendar | NousResearch/hermes-agent | MIT | yes | Campaign calendars |
| Productivity | meeting-action-items, email-inbox-triage | NousResearch/hermes-agent | MIT | yes | Procedure-only |
| Video | manim-video | NousResearch/hermes-agent | MIT | yes | Math explainer animations |
| Social / content | social, content-strategy, video | coreyhaines31/marketingskills | MIT | yes | Strong marketing collection |
| Video | ffmpeg-skill | kajisho5/ffmpeg-skill | MIT | yes | FFmpeg editing |
| Video | video-use | browser-use/video-use | MIT | yes | Conversational editing |
| Social | short-video-distribution | affaan-m/everything-claude-code | MIT | yes | Platform checks before posting |
| Video | video-editing (ECC) | affaan-m/everything-claude-code | MIT | no | Name clash; paid APIs |
| Video | heygen-video | heygen-com/skills | MIT | no | Paid avatar service |
| Captions | transcribe | openai/skills | Apache-2.0 | no | Cloud API; local option bundled |
| Video | remotion-best-practices | remotion-dev/skills | none | no | No license file |
| Video | OpenMontage | calesthio/OpenMontage | AGPL-3.0 | no | Copyleft |
| Directory | awesome-claude-skills | ComposioHQ | none | no | No LICENSE file |
| Directory | ClawHub registry | openclaw/clawhub | MIT-0 | no | Unvetted uploads; archive repo 404 |

Install example: `kairo skill install hermes:creative/humanizer`.

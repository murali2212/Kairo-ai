# Platform specs (checked against platform help pages, 2025-2026)

Platforms change limits often. When a number decides whether a post fails
(file size, duration), check the platform's current help page with `web.search`
before uploading and update this file if it changed.

| Platform / format | Size (px) | Ratio | Duration | Caption / text limit | Hashtags |
|---|---|---|---|---|---|
| Instagram Reel | 1080x1920 | 9:16 | up to 3 min | 2,200 chars | up to 30 (3-5 recommended) |
| Instagram feed photo | 1080x1350 (or 1080x1080) | 4:5 (1:1) | - | 2,200 chars | up to 30 |
| Instagram carousel | 1080x1350, all slides same ratio | 4:5 | up to 20 slides | 2,200 chars | up to 30 |
| Instagram Story | 1080x1920 | 9:16 | 60 s per story | stickers/text | - |
| YouTube video | 1920x1080 (or 3840x2160) | 16:9 | 15 min unverified, up to 12 h verified | title 100 chars, description 5,000 | 3 shown above title |
| YouTube Short | 1080x1920 | 9:16 or 1:1 | up to 3 min | title 100 chars | #Shorts optional |
| YouTube thumbnail | 1280x720, < 2 MB | 16:9 | - | - | - |
| TikTok | 1080x1920 | 9:16 | up to 10 min in app (60 min via web upload) | 4,000 chars | 3-5 |
| X (Twitter) post | image 1600x900; video up to 1920x1200 | 16:9 or 1:1 | 2 min 20 s (longer with Premium) | 280 chars (25,000 with Premium) | 1-2 |
| LinkedIn post | image 1200x627 or 1080x1350 | 1.91:1 / 4:5 | video up to 10 min (feed) | 3,000 chars | 3-5 |
| LinkedIn document (PDF carousel) | 1080x1350 per page | 4:5 | up to 300 pages | 3,000 chars | 3-5 |
| Facebook Reel | 1080x1920 | 9:16 | up to 90 s for Reels distribution | 63,206 chars | 1-3 |
| Threads post | image 1080x1350 | 4:5 | video up to 5 min | 500 chars | 1 topic tag |

## Safe zones (vertical video)
- Keep faces and text inside the central 1080x1420 area: avoid the top 220 px
  (account name, close button) and the bottom 380 px (caption, buttons).
- Right edge 120 px is covered by like/comment/share icons on Reels and TikTok.

## Posting times
There is no universal best time. Use the account's own analytics ("most active
times") and test two slots per week; report which performed better.

## Official APIs (need the user's own developer app or business account)
- Instagram / Facebook: Instagram Graph API via a Facebook Page linked to an
  Instagram professional account; content publishing supports images, Reels and
  carousels. Meta Business Suite schedules without code.
- YouTube: YouTube Data API v3 `videos.insert` (OAuth; daily quota).
- TikTok: Content Posting API (Direct Post requires app audit; otherwise uploads
  arrive as drafts in the user's inbox).
- X: API v2 `POST /2/tweets` (paid tiers for meaningful volume).
- LinkedIn: Posts API with `w_member_social` scope.
- Threads: Threads API (publish via media container then publish call).

# Project Rules & Guidelines (`The One Techie Tamil`)

## ⚠️ STRICT RULE: Never Modify Core Settings Without Explicit User Approval
Never change, swap, or experiment with core architecture or configuration settings without explicitly asking the user and obtaining confirmation first.

### 1. Voiceover Model & TTS Engine
- **Full Video & Companion Shorts:** MUST use **Google AI Studio Gemini Flash TTS** with the **`Enceladus`** voice (friendly conversational Tamil, natural pitch) via `GEMINI_API_KEY`, with **`Puck`** as secondary fallback.
- Edge-TTS (`ta-IN-ValluvarNeural` / `ta-SG-AnbuNeural`) is ONLY an emergency fallback when no `GEMINI_API_KEY` is present. Never switch to robotic voices.

### 2. Video Scene Generation & Masked Studio Host Workflow
- **Google Flow (Free Manual Workflow):** Retain the 100% free manual Google Flow workflow (6 cinematic photorealistic documentary B-roll `.mp4` clips uploaded per GitHub Issue). Never replace it with paid developer video APIs (such as Google Veo or paid third-party generators).
- **Signature Masked Creator, Opening Disclaimer Video & Subscribe Bumper (`$0.00` Cost, Zero Lip-Sync):**
  - Permanent `1080p` assets live in `pipeline/assets/studio_host/` (`masked_host_studio_1080p.mp4`, `masked_host_poster.jpg`, `masked_host_cutout.png`, `disclaimer_intro_1080p.mp4`) and `output/assets/subscribe_bumper.mp4`.
  - Every full `16:9` video opens with the `4.03s` **Disclaimer Video** (`disclaimer_intro_1080p.mp4`) with voiceover speech paused until `4.30s`, then dynamically interleaves **Masked Host Studio cuts** (`studio_wide` & `studio_closeup` + `IN THIS VIDEO` pill), the **Channel Subscribe Bumper** (`subscribe_bumper.mp4` triggered automatically when the host tells viewers to subscribe), and the **6 uploaded Google Flow story clips** (no infographic canvas screens).
  - Companion `9:16` Shorts/Reels open with a `3.0s` vertical Masked Host hook before cutting into the 6 story clips, and auto-generated thumbnails feature the Masked Host cutout on the right with HarfBuzz Tamil/English banners on the left.

### 3. Multi-Platform Targets & Identifiers
- **YouTube:** Public long-form video (1080p widescreen with native HarfBuzz ASS animated word-highlight subtitles) + YouTube Shorts with SEO Chapters (`📌 முக்கிய பகுதிகள் (Chapters)`) starting at `00:00` and creator discussion comment.
- **Instagram Reels:** Vertical 9:16 companion video.
- **Facebook Reels:** Page ID `1380310265175414` (Page Name: *The One Techie Tamil*) for monetization.

### 4. Subtitle Typography & Sync Engine
- **Engine:** Native FFmpeg HarfBuzz ASS (`libass` + `libharfbuzz` with `Nirmala UI` on Windows and `Noto Sans Tamil UI` on Linux) applied to BOTH 16:9 full-length YouTube videos and 9:16 companion Reels/Shorts. Never route Tamil subtitle/text drawing through Pillow.
- **Active Word Pop Highlight:** Word-by-word active pop highlight in cyan/yellow (`#00E6FF`) at 108% scale with pure white text and deep black outline.
- **Prosody Sync:** Tamil phonetic mora syllable weighting (*Nedil* = 2.0x, *Kuril* = 1.0x, *Pulli* = 0.3x, Acronyms = 1.6x) + 90ms anti-lag pre-roll sync.

### 5. Three-Job Parallel Pipeline Architecture
- Stage 2 (`/approve`) is divided into parallel rendering and fast upload jobs:
  1. `render_full_video` (~10 mins): Renders full 1080p video with Enceladus voiceover, thumbnail, metadata, and chapters. Packages `rendered-full-media-<issue>` artifact.
  2. `render_reel` (~3 mins, runs in parallel with Job 1): Renders 9:16 vertical Reel/Short with Enceladus voiceover and HarfBuzz animated subtitles. Packages `rendered-reel-media-<issue>` artifact.
  3. `upload_platforms` (needs: `[render_full_video, render_reel]`, ~30s): Downloads both pre-rendered artifacts and uploads to YouTube, YouTube Shorts, Instagram Reels, and Facebook Reels. If either job or upload fails, re-running only executes that specific piece without re-rendering everything.

# Project Rules & Guidelines (`The One Techie Tamil`)

## ⚠️ STRICT RULE: Never Modify Core Settings Without Explicit User Approval
Never change, swap, or experiment with core architecture or configuration settings without explicitly asking the user and obtaining confirmation first.

### 1. Voiceover Model & TTS Engine
- **Full Video & Companion Shorts:** MUST use **Google AI Studio Gemini Flash TTS** with the **`Knox`** voice (friendly conversational Tamil) via `GEMINI_API_KEY`.
- Edge-TTS (`ta-IN-ValluvarNeural` / `ta-SG-AnbuNeural`) is ONLY an emergency fallback when no `GEMINI_API_KEY` is present. Never switch the primary voice from `Knox`.

### 2. Video Scene Generation Workflow
- **Google Flow (Free Manual Workflow):** Retain the 100% free manual Google Flow workflow. Never replace it with paid developer video APIs (such as Google Veo or paid third-party generators).

### 3. Multi-Platform Targets & Identifiers
- **YouTube:** Public long-form video + YouTube Shorts with SEO Chapters (`📌 முக்கிய பகுதிகள் (Chapters)`) starting at `00:00` and creator discussion comment.
- **Instagram Reels:** Vertical 9:16 companion video.
- **Facebook Reels:** Page ID `1380310265175414` (Page Name: *The One Techie Tamil*) for monetization.

### 4. Subtitle Typography & Sync Engine
- **Engine:** Native FFmpeg HarfBuzz ASS (`libass` + `libharfbuzz` with `Nirmala UI` on Windows and `Noto Sans Tamil UI` on Linux). Never route Tamil subtitle/text drawing through Pillow.
- **Prosody Sync:** Tamil phonetic mora syllable weighting (*Nedil* = 2.0x, *Kuril* = 1.0x, *Pulli* = 0.3x, Acronyms = 1.6x) + 90ms anti-lag pre-roll sync.

### 5. Two-Job Pipeline Architecture
- Stage 2 (`/approve`) is strictly divided into:
  1. `render_media` (~18 mins): Renders full video + Short with Knox voiceover and packages artifacts.
  2. `upload_platforms` (needs: `render_media`, ~30s): Downloads pre-rendered artifacts and uploads to YouTube, Shorts, Instagram, and Facebook.

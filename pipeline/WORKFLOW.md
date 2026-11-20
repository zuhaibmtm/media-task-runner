# The One Techie — Reusable YouTube Automation Workflow

## Defaults & Assets
* **Voice & Style Guide:** `templates/voice.md`
* **TTS Voice:** `en-GB-RyanNeural` (`edge-tts`)
* **Channel Watermark & Promo:** `--channel "The One Techie"`
* **Background Music:** `output/assets/bg_music_ambient.wav` (`--music-vol 0.12`)
* **3D Presenter Sprites:** `output/assets/avatar_3d/` (`idle.png`, `talk_mid.png`, `talk_wide.png`, `blink.png`)
* **Green-Screen Portrait (for Hedra / HeyGen):** `output/assets/avatar_3d/presenter_greenscreen.png`

---

## Step 1: Research & Fresh B-Roll (Optional)
```powershell
# Pull transcript from a reference YouTube video for fact-checked rewrite
python pipeline/fetch_transcript.py "https://www.youtube.com/watch?v=VIDEO_ID" --out output/ref_transcript.txt

# Pull fresh HD background images/clips via free Pexels API
$env:PEXELS_API_KEY="YOUR_FREE_PEXELS_KEY"
python pipeline/fetch_broll.py "London Westminster" --type photo --out output/assets/bg_new.jpg
```

## Step 2: Score Hooks & Titles
```powershell
python skills/yt-script/hookscore.py --hook "Your opening hook line here"
python skills/yt-package/title.py --title "Your Video Title" --thumb "3 WORD THUMB"
```

## Step 3: Generate Voiceover, Subtitles & Chapters
```powershell
python -m edge_tts --voice en-GB-RyanNeural --file output/script.txt --write-media output/voiceover.mp3 --write-subtitles output/transcript.srt
python skills/yt-chapters/chapters.py output/transcript.srt
```

## Step 4: Render Video (Pick Presenter Mode)

### Option A — Zero-Cost Local Center-Stage 3D Presenter
```powershell
python pipeline/build_video.py --slides output/slides.json --audio output/voiceover.mp3 --srt output/transcript.srt --avatar --avatar-style 3d --center-stage --out output/video.mp4 --channel "The One Techie" --music output/assets/bg_music_ambient.wav --music-vol 0.12 --ticker "YOUR NEWS TICKER TEXT"
```
*(Omit `--center-stage` to place the 3D presenter on the bottom-right instead of dead-center.)*

### Option B — Full-Motion HeyGen / Hedra Center-Stage (`--presenter-center`)
**Via HeyGen / Hedra API:**
```powershell
$env:HEYGEN_API_KEY="YOUR_KEY"
python pipeline/generate_presenter.py --provider heygen --image-url "https://raw.githubusercontent.com/zuhaibmtm/youtube_Automation/main/output/assets/avatar_3d/presenter_greenscreen.png" --script output/script.txt --voice-id "YOUR_VOICE_ID" --out output/presenter.webm --transparent

python pipeline/build_video.py --slides output/slides.json --audio output/voiceover.mp3 --srt output/transcript.srt --presenter-center output/presenter.webm --chroma-key none --out output/video.mp4 --channel "The One Techie" --music output/assets/bg_music_ambient.wav --music-vol 0.12 --ticker "YOUR NEWS TICKER TEXT"
```

**Via Hedra / HeyGen Web UI (No API Key Needed):**
1. Upload `output/assets/avatar_3d/presenter_greenscreen.png` + `output/voiceover.mp3` and download `output/presenter.mp4` (on `#00FF00` green screen).
2. Composite dead-center:
```powershell
python pipeline/build_video.py --slides output/slides.json --audio output/voiceover.mp3 --srt output/transcript.srt --presenter-center output/presenter.mp4 --chroma-key 0x00FF00 --out output/video.mp4 --channel "The One Techie" --music output/assets/bg_music_ambient.wav --music-vol 0.12 --ticker "YOUR NEWS TICKER TEXT"
```

*(Add `--aspect 9:16` on `build_video.py` for Instagram Reels / YouTube Shorts.)*

## Step 5: Upload to YouTube & Auto-Clean Temporary Files
```powershell
python -u pipeline/upload_youtube.py --video output/video.mp4 --meta output/metadata.json --thumb output/branding/thumbnail.png --cleanup
```

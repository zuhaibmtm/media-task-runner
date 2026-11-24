#!/usr/bin/env python3
"""cloud_mobile_pipeline.py - Two-stage Mobile-to-YouTube Cloud Pipeline (GitHub Issues + Actions).

Stage 1 (--mode draft):
  Triggered when you create a GitHub Issue from the GitHub Mobile app with a topic or YouTube URL.
  Fetches reference transcript (if URL given), drafts the Tamil script ("The One Techie Tamil")
  + 6 storyboard scene prompts via Gemini API, and posts the script as an editable Issue comment.

Stage 2 (--mode render):
  Triggered when you reply "/approve" on the Issue from your phone (after optionally editing the script).
  Generates ta-SG-AnbuNeural MP3 + 5-word Tamil SRT, generates 6 16:9 bold-outline cartoon scenes
  + thumbnail, renders the 1080p storyboard video, uploads to YouTube as Public, and replies with the link.
"""
import argparse
import asyncio
import base64
import io
import json
import math
import os
import re
import shutil
import struct
import subprocess
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
import wave

import edge_tts
from PIL import Image, ImageDraw, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
OUT_DIR = os.path.join(ROOT, "output")


# ---------------------------------------------------------------------------
# GitHub Issue Comment Helpers
# ---------------------------------------------------------------------------
def gh_request(method: str, path: str, payload=None, accept: str = "application/vnd.github.full+json"):
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    repo = os.environ.get("GITHUB_REPOSITORY", "").strip()
    if not token or not repo:
        raise RuntimeError("Missing GITHUB_TOKEN or GITHUB_REPOSITORY environment variable.")
    url = f"https://api.github.com/repos/{repo}{path}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(
        url,
        data=data,
        method=method,
        headers={
            "Authorization": f"Bearer {token}",
            "Accept": accept,
            "Content-Type": "application/json",
            "User-Agent": "TheOneTechieTamil-Pipeline",
        },
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        return json.loads(resp.read().decode("utf-8"))


def post_issue_comment(issue_number: int, body: str):
    return gh_request("POST", f"/issues/{issue_number}/comments", {"body": body})


def list_issue_comments(issue_number: int):
    return gh_request("GET", f"/issues/{issue_number}/comments?per_page=100")


def close_issue(issue_number: int):
    return gh_request("PATCH", f"/issues/{issue_number}", {"state": "closed"})


def delete_previous_bot_drafts(issue_number: int):
    """Remove older SCRIPT_START draft comments so Issue only has the latest clean draft."""
    try:
        comments = list_issue_comments(issue_number)
        for c in comments:
            body = c.get("body", "")
            if "<!-- SCRIPT_START -->" in body and c.get("id"):
                gh_request("DELETE", f"/issues/comments/{c['id']}")
                print(f"Removed older draft comment {c['id']}")
    except Exception as e:
        print(f"Note: could not clean older draft comments: {e}")


# ---------------------------------------------------------------------------
# Reference YouTube Transcript & Grounded Context Fetcher
# ---------------------------------------------------------------------------
def extract_youtube_id(text: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", text or "")
    return m.group(1) if m else ""


def discover_gemini_text_models(api_key: str) -> list:
    preferred = [
        "gemini-3-flash-preview",
        "gemini-3.1-flash-lite-preview",
        "gemini-flash-latest",
        "gemini-2.5-flash-lite",
        "gemini-flash-lite-latest",
    ]
    excluded = ("-tts", "-image", "-embedding", "-aqa", "-live", "-robotics", "-computer-use", "gemma-3-1b", "gemma-3-4b")
    discovered = []
    if not api_key:
        return preferred
    try:
        list_url = f"https://generativelanguage.googleapis.com/v1beta/models?key={api_key}"
        with urllib.request.urlopen(list_url, timeout=15) as lresp:
            ldata = json.loads(lresp.read().decode("utf-8"))
        for m in ldata.get("models", []):
            name = m.get("name", "").split("/")[-1]
            methods = m.get("supportedGenerationMethods", [])
            if "generateContent" not in methods:
                continue
            if any(tok in name for tok in excluded):
                continue
            if name.startswith("gemini-"):
                discovered.append(name)
    except Exception as e:
        print(f"Note: Gemini model discovery returned ({e})")

    ordered = []
    for p in preferred:
        if p in discovered or not discovered:
            ordered.append(p)
    for d in discovered:
        if d not in ordered and d not in ("gemini-2.5-flash", "gemini-2.5-pro", "gemini-2.0-flash"):
            ordered.append(d)
    for fallback in ("gemini-2.5-flash", "gemini-2.0-flash"):
        if fallback not in ordered:
            ordered.append(fallback)
    return ordered


def fetch_grounded_video_summary(vid: str, video_title: str, author_name: str) -> str:
    """Use Gemini with Google Search Grounding when direct YouTube transcript is blocked on cloud IPs."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not video_title:
        return ""
    models = discover_gemini_text_models(api_key)
    query_prompt = (
        f"Search Google and summarize in detail the key points, real-world examples, and explanations covered in the YouTube video "
        f"titled '{video_title}' by '{author_name}' (https://www.youtube.com/watch?v={vid}). "
        f"Provide a thorough 400-word factual breakdown of the exact concepts and metaphors discussed."
    )
    for model in models[:4]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": query_prompt}]}],
            "tools": [{"google_search": {}}],
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=45) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            text = body["candidates"][0]["content"]["parts"][0]["text"].strip()
            if len(text) > 100:
                print(f"Fetched Google-Search-grounded topic research via {model} ({len(text)} chars)")
                return text
        except Exception as e:
            print(f"Grounded search note on {model} ({e})")
    return ""


def fetch_reference_transcript(text: str) -> str:
    vid = extract_youtube_id(text)
    if not vid:
        return ""
    parts = []
    video_title = ""
    author_name = ""
    # 1. Always fetch video title & author via noembed.com (never blocked on cloud IPs)
    try:
        oembed_url = f"https://noembed.com/embed?url=https://www.youtube.com/watch?v={vid}"
        req = urllib.request.Request(oembed_url, headers={"User-Agent": "Mozilla/5.0"})
        with urllib.request.urlopen(req, timeout=15) as resp:
            oe = json.loads(resp.read().decode("utf-8", errors="replace"))
        video_title = oe.get("title", "")
        author_name = oe.get("author_name", "")
        if video_title:
            parts.append(f"Reference YouTube Video Title: {video_title} (Channel: {author_name})")
            print(f"Fetched oEmbed metadata for {vid}: {video_title}")
    except Exception as e:
        print(f"Note: oEmbed lookup failed for {vid}: {e}")

    # 2. Try youtube_transcript_api (if not blocked by cloud IP)
    transcript_found = False
    try:
        from youtube_transcript_api import YouTubeTranscriptApi

        ytt = YouTubeTranscriptApi()
        try:
            fetched = ytt.fetch(vid, languages=["ta", "en", "en-GB", "en-US"])
        except Exception:
            tlist = ytt.list(vid)
            first_tr = next(iter(tlist))
            fetched = first_tr.fetch()
        lines = [getattr(item, "text", "") if not isinstance(item, dict) else item.get("text", "") for item in fetched]
        joined = " ".join(lines)
        if len(joined) > 100:
            print(f"Fetched reference transcript for {vid} ({len(joined)} chars)")
            parts.append(joined[:15000])
            transcript_found = True
    except Exception as e:
        print(f"Note: Direct transcript fetch skipped on cloud IP for {vid} ({e}).")

    # 3. If cloud IP blocked direct transcript, run Gemini Google Search Grounding on the video title
    if not transcript_found and video_title:
        grounded = fetch_grounded_video_summary(vid, video_title, author_name)
        if grounded:
            parts.append(f"Grounded Research Summary of Video Topic:\n{grounded}")

    return "\n\n".join(parts)


# ---------------------------------------------------------------------------
# LLM JSON Caller (Gemini 3 Flash / Flash-Latest -> Pollinations OpenAI Fallback)
# ---------------------------------------------------------------------------
def _parse_llm_json(raw_text: str) -> dict:
    raw_text = raw_text.strip()
    raw_text = re.sub(r"^```(?:json)?\s*|\s*```$", "", raw_text, flags=re.DOTALL).strip()
    m = re.search(r"\{[\s\S]*\}", raw_text)
    if m:
        raw_text = m.group(0)
    return json.loads(raw_text)


def call_gemini_json(topic_text: str, ref_transcript: str) -> dict:
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()

    system_prompt = """You are the lead scriptwriter and storyboard director for the Tamil YouTube channel 'The One Techie Tamil'.
Create a complete, deep-dive 3.5 to 4.5 minute Tamil voiceover script (MINIMUM 320 to 420 TAMIL WORDS) and a 6-scene illustrated cartoon storyboard plan.

CRITICAL LENGTH & DEPTH RULES FOR 'script_tamil' (MUST BE 320–420 WORDS, NOT A SHORT SUMMARY):
1. Write natural spoken Tamil for `ta-SG-AnbuNeural` voiceover, separated into 8 clear paragraphs with blank lines between paragraphs.
2. Keep common short English terms/acronyms in Latin letters where natural (e.g., UK, EU, ILR, CAS, AI, Nokia 1100, Flip Phone, Google, Apple, CEO) so the TTS pronounces them cleanly.
3. NEVER write 1-sentence body paragraphs! Every main section (Paragraphs 3, 4, 6, 7) MUST contain 4 to 5 full, detailed Tamil sentences (60 to 80 words per paragraph) with concrete real-world examples, comparisons, and practical takeaways.
4. Paragraph 1 (Hook - 35-45 words): Strong 2-3 sentence opening hook explaining the core topic/metaphor and what viewers will learn in this video.
5. Paragraph 2 (Channel Intro - 20-25 words): "நீங்கள் பார்த்துக்கொண்டிருப்பது The One Techie Tamil. முக்கிய செய்திகள் மற்றும் தொழில்நுட்ப தகவல்களை உடனுக்குடன் தெரிந்துகொள்ள நமது சேனலை சப்ஸ்கிரைப் செய்யுங்கள்."
6. Paragraph 3 (Point 1 - 65-80 words, 4-5 detailed sentences): "முதலில், ..." — Explain the background, core concept, or comparison in full detail with real examples.
7. Paragraph 4 (Point 2 - 65-80 words, 4-5 detailed sentences): "இரண்டாவதாக, ..." — Explain the first major real-world impact on daily life/users with concrete scenarios.
8. Paragraph 5 (Mandatory Mid-Video Subscribe Callout - 20 words): "இந்த வீடியோ உங்களுக்கு பயனுள்ளதாக இருந்தால், இப்போதே இரண்டு வினாடிகள் ஒதுக்கி The One Techie Tamil சேனலை சப்ஸ்கிரைப் செய்யுங்கள்."
9. Paragraph 6 (Point 3 - 65-80 words, 4-5 detailed sentences): "மூன்றாவதாக, ..." — Explain the second major impact (e.g., education, universities, healthcare, media, or business) with specific details.
10. Paragraph 7 (Point 4 - 65-80 words, 4-5 detailed sentences): "நான்காவதாக, ..." — Explain future outlook, jobs/skills, security/preparation, and what viewers should do.
11. Paragraph 8 (Outro - 30-40 words): Summary note + comment question + subscribe callout: "... மறக்காமல் The One Techie Tamil சேனலை சப்ஸ்கிரைப் செய்யுங்கள். நன்றி, வணக்கம்."

STRICT RULES FOR 'scenes' (EXACTLY 6 SCENES):
Each scene object must have:
- "stamp": Short uppercase English location/topic badge (e.g. "SILICON VALLEY  •  2030 AI REVOLUTION")
- "motion": One of ["drama_push", "pan_right", "zoom_in", "drama_push", "pan_left", "zoom_out"]
- "image_prompt": Detailed 16:9 vibrant colorful modern animated cartoon illustration prompt (bright daylight or warm studio lighting, expressive friendly characters, bold clean ink outlines, rich colorful background, cheerful high-contrast look, NO dark/scary horror mood, NO speech bubbles, NO long text).

Return ONLY valid JSON with keys:
{
  "title": "Concise High-CTR Tamil + English Title (MUST be under 92 characters) | The One Techie Tamil",
  "description": "YouTube description with Tamil summary, key takeaways, and Tamil/English hashtags",
  "tags": ["The One Techie Tamil", "Tamil Tech News", "Tamil Explainer", "... 12-18 Tamil script + Tanglish + English search tags ..."],
  "thumbnail_left_text": "SHORT WHITE ",
  "thumbnail_right_text": "REDWORD?",
  "thumbnail_tamil_hook": "2-3 word catchy Tamil hook (e.g. முழு உண்மை என்ன?)",
  "thumbnail_prompt": "Detailed 16:9 YouTube thumbnail illustration prompt specific to this topic: vibrant high-CTR Pixar/MrBeast style cartoon artwork, expressive surprised/curious character on the right reacting to topic visuals, bold giant 3D headline text '{SHORT 2-4 WORD ENGLISH HOOK}' on the left with thick black outline and glowing yellow/white colors, ultra-catchy composition",
  "reel_script_tamil": "Punchy 45-60 word (~35 sec) Tamil summary script for YouTube Shorts/Reel, ending with: இதன் முழு விளக்கத்தை The One Techie Tamil சேனலில் பாருங்கள், மறக்காமல் சப்ஸ்கிரைப் செய்யுங்கள்!",
  "script_tamil": "Full 8-paragraph Tamil script (320-420 words)...",
  "scenes": [ { "stamp": "...", "motion": "...", "image_prompt": "..." } ]
}"""

    user_content = f"USER TOPIC / INPUT:\n{topic_text}\n\n"
    if ref_transcript:
        user_content += f"REFERENCE VIDEO CONTEXT / TRANSCRIPT (Base your 4 points directly on these real points and examples):\n{ref_transcript}\n"

    last_err = None

    # 1. Try Gemini API using active non-TTS text models
    if api_key:
        models = discover_gemini_text_models(api_key)
        print(f"Trying Gemini text models in order: {models[:6]}")
        for model in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            payload = {
                "contents": [{"role": "user", "parts": [{"text": system_prompt + "\n\n" + user_content}]}],
                "generationConfig": {"temperature": 0.45, "responseMimeType": "application/json"},
            }
            try:
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=90) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                raw_text = body["candidates"][0]["content"]["parts"][0]["text"]
                plan = _parse_llm_json(raw_text)
                if isinstance(plan.get("script_tamil"), list):
                    plan["script_tamil"] = "\n\n".join(plan["script_tamil"])
                word_cnt = len(plan.get("script_tamil", "").split())
                print(f"Success with Gemini model {model} ({word_cnt} Tamil words)")
                return plan
            except Exception as e:
                last_err = e
                print(f"Gemini model {model} note ({e}), trying next...")

    # 2. Zero-key Cloud Fallback (Pollinations OpenAI-compatible JSON endpoint)
    for attempt in range(3):
        try:
            req = urllib.request.Request(
                "https://text.pollinations.ai/openai",
                data=json.dumps(
                    {
                        "model": "openai",
                        "messages": [
                            {"role": "system", "content": system_prompt},
                            {"role": "user", "content": user_content},
                        ],
                        "response_format": {"type": "json_object"},
                    }
                ).encode("utf-8"),
                headers={"Content-Type": "application/json", "User-Agent": "TheOneTechieTamil/1.0"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            raw_text = body["choices"][0]["message"]["content"]
            plan = _parse_llm_json(raw_text)
            if isinstance(plan.get("script_tamil"), list):
                plan["script_tamil"] = "\n\n".join(plan["script_tamil"])
            print("Generated Tamil script & 6-scene storyboard plan via cloud OpenAI fallback.")
            return plan
        except Exception as e:
            last_err = e
            print(f"Cloud LLM attempt {attempt+1} failed ({e}), retrying...")

    raise RuntimeError(f"All LLM endpoints failed: {last_err}")


# ---------------------------------------------------------------------------
# Audio & Subtitle Generation (ta-SG-AnbuNeural)
# ---------------------------------------------------------------------------
def fmt_srt_time(sec: float) -> str:
    ms = int(round(sec * 1000))
    h = ms // 3600000
    ms %= 3600000
    m = ms // 60000
    ms %= 60000
    s = ms // 1000
    ms %= 1000
    return f"{h:02d}:{m:02d}:{s:02d},{ms:03d}"


def split_balanced_subtitle_groups(words: list, max_words: int = 4, max_chars: int = 36) -> list:
    """Group words so each subtitle fits on ONE clean line (<=36 chars, <=4 words) with zero 1-word orphans."""
    if not words:
        return []
    groups = []
    cur = []
    cur_len = 0
    for w in words:
        w_len = len(w)
        if cur and (len(cur) >= max_words or (cur_len + 1 + w_len) > max_chars):
            groups.append(cur)
            cur = [w]
            cur_len = w_len
        else:
            cur.append(w)
            cur_len = w_len if not cur_len else (cur_len + 1 + w_len)
    if cur:
        groups.append(cur)

    # Rebalance if the final group in a sentence is a 1-word orphan
    if len(groups) >= 2 and len(groups[-1]) == 1:
        combined = groups[-2] + groups[-1]
        if len(" ".join(combined)) <= 42:
            groups[-2] = combined
            groups.pop()
        elif len(groups[-2]) >= 3:
            moved = groups[-2].pop()
            groups[-1].insert(0, moved)
    return groups


def fmt_ass_time(sec: float) -> str:
    cs = int(round(max(0.0, sec) * 100))
    h = cs // 360000
    cs %= 360000
    m = cs // 6000
    cs %= 6000
    s = cs // 100
    cs %= 100
    return f"{h}:{m:02d}:{s:02d}.{cs:02d}"


def write_option4_ass_from_srt(srt_path: str, ass_path: str):
    """Convert SRT to native 1920x1080 ASS using Option 4 (Dark Pill Background Box + 56px Bold White Text)."""
    raw = open(srt_path, encoding="utf-8").read().replace("\r\n", "\n")
    pattern = re.compile(
        r"(\d+)\s+(\d{2}:\d{2}:\d{2},\d{3})\s+-->\s+(\d{2}:\d{2}:\d{2},\d{3})\s+([\s\S]*?)(?=\n\n|\Z)"
    )

    def to_sec(t_str: str) -> float:
        hh, mm, rest = t_str.split(":")
        ss, mss = rest.split(",")
        return int(hh) * 3600 + int(mm) * 60 + int(ss) + int(mss) / 1000.0

    header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Option4Pill,Nirmala UI,56,&H00FFFFFF,&H000000FF,&H30080C14,&HB8080C18,-1,0,0,0,100,100,0,0,3,14.0,0.0,2,40,40,44,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    for m in pattern.finditer(raw):
        st = fmt_ass_time(to_sec(m.group(2)))
        et = fmt_ass_time(to_sec(m.group(3)))
        txt = " ".join(m.group(4).strip().split()).replace(",", " ")
        if txt:
            events.append(f"Dialogue: 0,{st},{et},Option4Pill,,0,0,0,,  {txt}  ")

    with open(ass_path, "w", encoding="utf-8") as f:
        f.write(header + "\n".join(events) + "\n")


async def generate_tamil_tts(script_text: str, mp3_path: str, srt_path: str):
    """Generate ta-SG-AnbuNeural MP3 and exact word-boundary-synced Tamil SRT subtitles."""
    communicate = edge_tts.Communicate(
        script_text.strip(),
        "ta-SG-AnbuNeural",
        boundary="WordBoundary",
    )
    word_events = []
    with open(mp3_path, "wb") as f:
        async for chunk in communicate.stream():
            if chunk["type"] == "audio":
                f.write(chunk["data"])
            elif chunk["type"] == "WordBoundary":
                st = chunk["offset"] / 10_000_000.0
                dur = chunk["duration"] / 10_000_000.0
                txt = chunk["text"].strip()
                if txt:
                    word_events.append((st, st + dur, txt))

    # Group real word-boundary events into crisp 1-line movie captions (<=4 words, <=34 chars, break on pauses >=0.22s)
    chunks = []
    cur_words = []
    cur_start = 0.0
    cur_end = 0.0
    cur_chars = 0

    for st, et, w in word_events:
        gap = st - cur_end if cur_words else 0.0
        w_len = len(w)
        if cur_words and (gap >= 0.22 or len(cur_words) >= 4 or (cur_chars + 1 + w_len) > 34):
            chunks.append((cur_start, cur_end, " ".join(cur_words)))
            cur_words = [w]
            cur_start = st
            cur_end = et
            cur_chars = w_len
        else:
            if not cur_words:
                cur_start = st
                cur_chars = w_len
            else:
                cur_chars += 1 + w_len
            cur_words.append(w)
            cur_end = et

    if cur_words:
        chunks.append((cur_start, cur_end, " ".join(cur_words)))

    # Merge any 1-word orphan into its neighbor if they have no large pause gap (<0.18s) and fit <=40 chars
    merged = []
    for st, et, txt in chunks:
        if (
            merged
            and len(txt.split()) == 1
            and (st - merged[-1][1]) < 0.18
            and len(merged[-1][2] + " " + txt) <= 40
        ):
            prev_st, _, prev_txt = merged[-1]
            merged[-1] = (prev_st, et, prev_txt + " " + txt)
        else:
            merged.append((st, et, txt))

    out_lines = [
        f"{idx}\n{fmt_srt_time(st)} --> {fmt_srt_time(et)}\n{txt}\n"
        for idx, (st, et, txt) in enumerate(merged, 1)
    ]
    with open(srt_path, "w", encoding="utf-8") as f:
        f.write("\n".join(out_lines))

    total_dur = (merged[-1][1] + 0.35) if merged else 180.0
    intro_sub_time = -1.0
    mid_sub_time = total_dur * 0.46
    for st, _, txt in merged:
        if intro_sub_time < 0 and st < 48.0 and ("பார்த்துக்கொண்டிருப்பது" in txt or "One Techie" in txt):
            intro_sub_time = max(0.0, st)
        if "பயனுள்ளதாக" in txt or "இரண்டு வினாடிகள்" in txt:
            mid_sub_time = st
            break

    return total_dur, mid_sub_time, intro_sub_time


# ---------------------------------------------------------------------------
# 16:9 Cartoon Scene Generator (Gemini Image API -> Pollinations with Retry-After Cooldown)
# ---------------------------------------------------------------------------
def generate_cartoon_scene(prompt: str, out_path: str, idx: int, stamp: str):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    full_prompt = (
        "16:9 widescreen vibrant colorful modern animated cartoon illustration, bright natural daylight or warm studio lighting, "
        "bold clean outlines, cheerful high-contrast colors, expressive characters, no dark horror shadows, no speech bubbles: " + prompt
    )

    # 1. Try Gemini Image Generation (gemini-2.5-flash-image) if enabled on the key
    if api_key:
        for img_model in ("gemini-2.5-flash-image",):
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{img_model}:generateContent?key={api_key}"
                payload = {
                    "contents": [{"parts": [{"text": full_prompt}]}],
                    "generationConfig": {"responseModalities": ["TEXT", "IMAGE"]},
                }
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=60) as resp:
                    data = json.loads(resp.read().decode("utf-8"))
                for part in data["candidates"][0]["content"]["parts"]:
                    if "inlineData" in part:
                        raw_bytes = base64.b64decode(part["inlineData"]["data"])
                        Image.open(io.BytesIO(raw_bytes)).convert("RGB").resize((1920, 1080), Image.LANCZOS).save(out_path)
                        print(f"Scene {idx} generated via Gemini ({img_model}) -> {out_path}")
                        return
            except Exception as e:
                print(f"Gemini image model ({img_model}) note for scene {idx} ({e}), using cloud cartoon generator...")

    # 2. Cloud 16:9 Cartoon Generator with automatic Retry-After cooldown (1 image / 45s per IP on free tier)
    encoded = urllib.parse.quote(full_prompt)
    url = f"https://image.pollinations.ai/prompt/{encoded}?width=1280&height=720&seed={500 + idx}&nologo=true"
    for attempt in range(1, 8):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
            with urllib.request.urlopen(req, timeout=75) as resp:
                raw_bytes = resp.read()
            if len(raw_bytes) > 4000:
                Image.open(io.BytesIO(raw_bytes)).convert("RGB").resize((1920, 1080), Image.LANCZOS).save(out_path)
                print(f"Scene {idx} generated via Pollinations Cartoon Generator (attempt {attempt}) -> {out_path}")
                return
        except urllib.error.HTTPError as e:
            err_body = ""
            try:
                err_body = e.read().decode("utf-8", "replace")
            except Exception:
                pass
            m = re.search(r"Retry after (\d+)s", err_body)
            retry_hdr = e.headers.get("Retry-After", "") if e.headers else ""
            if m:
                wait_s = int(m.group(1)) + 3
            elif retry_hdr.isdigit():
                wait_s = int(retry_hdr) + 3
            else:
                wait_s = 46
            print(f"Scene {idx} attempt {attempt} cooldown ({e.code}), sleeping {wait_s}s as requested by server...")
            time.sleep(wait_s)
        except Exception as e:
            print(f"Scene {idx} attempt {attempt} note ({e}), retrying in 15s...")
            time.sleep(15)

    # 3. Fallback bright daylight colorful modern city/tech illustration
    im = Image.new("RGB", (1920, 1080), (56, 139, 224))
    d = ImageDraw.Draw(im)
    for y in range(1080):
        t = y / 1080
        r = int(56 + 135 * t)
        g = int(145 + 75 * t)
        b = int(235 - 30 * t)
        d.line([(0, y), (1920, y)], fill=(r, g, b))
    # Stylized bright city buildings with sunlit glass windows
    palettes = [(30, 64, 125), (37, 99, 175), (20, 83, 136), (51, 65, 115)]
    for bx in range(60, 1860, 180):
        bh = 360 + ((bx * 37 + idx * 91) % 380)
        by = 1080 - bh
        col = palettes[(bx // 180 + idx) % len(palettes)]
        d.rectangle([bx, by, bx + 140, 1080], fill=col, outline=(15, 23, 42), width=4)
        for wy in range(by + 30, 1040, 55):
            for wx in range(bx + 20, bx + 115, 40):
                if (wx + wy + idx) % 3 != 0:
                    d.rectangle([wx, wy, wx + 22, wy + 30], fill=(254, 240, 138))
    im.save(out_path)


def ensure_thriller_music(wav_path: str, duration_sec: int = 210):
    if os.path.exists(wav_path):
        return
    os.makedirs(os.path.dirname(wav_path), exist_ok=True)
    sr = 24000
    n_samples = sr * duration_sec
    with wave.open(wav_path, "w") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(sr)
        buf = bytearray()
        for i in range(n_samples):
            t = i / sr
            drone = 0.35 * math.sin(2 * math.pi * 55.0 * t) + 0.20 * math.sin(2 * math.pi * 110.0 * t)
            pulse = (0.5 + 0.5 * math.sin(2 * math.pi * 1.2 * t)) ** 3
            tick = 0.15 * math.sin(2 * math.pi * 440.0 * t) * math.exp(-((t % 0.5) * 14))
            val = max(-0.95, min(0.95, (drone * (0.6 + 0.4 * pulse) + tick) * 0.35))
            buf.extend(struct.pack("<h", int(val * 32767)))
        wf.writeframes(bytes(buf))


def build_cartoon_thumbnail(scene1_path: str, left_txt: str, right_txt: str, out_path: str, tamil_hook: str = "முழு உண்மை என்ன?", title_hint: str = ""):
    from PIL import ImageEnhance
    import hashlib

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    # Generate a dedicated high-CTR expressive thumbnail background (instead of reusing Scene 1)
    thumb_bg_path = out_path + ".bg.png"
    thumb_prompt = (
        f"High-CTR YouTube thumbnail illustration for '{title_hint or (left_txt + ' ' + right_txt)}', "
        "bright vivid saturated colors, expressive surprised/excited cartoon character on the right side looking at glowing tech/money/news elements, "
        "clean vibrant gradient space on the left side for big bold headline text, cinematic rim light, Pixar-meets-MrBeast cartoon energy"
    )
    try:
        generate_cartoon_scene(thumb_prompt, thumb_bg_path, 99, "THUMBNAIL")
    except Exception:
        thumb_bg_path = scene1_path

    src_path = thumb_bg_path if os.path.exists(thumb_bg_path) else scene1_path
    th_rgb = Image.open(src_path).resize((1280, 720), Image.LANCZOS).convert("RGB")
    if thumb_bg_path != scene1_path and os.path.exists(thumb_bg_path):
        os.remove(thumb_bg_path)

    th_rgb = ImageEnhance.Brightness(th_rgb).enhance(1.08)
    th_rgb = ImageEnhance.Contrast(th_rgb).enhance(1.18)
    th_rgb = ImageEnhance.Color(th_rgb).enhance(1.28)
    th = th_rgb.convert("RGBA")
    ov = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)

    # Pick one of 4 catchy visual styles deterministically per video so thumbnails don't look identical
    style_idx = int(hashlib.md5((title_hint + left_txt + right_txt).encode("utf-8")).hexdigest(), 16) % 4
    themes = [
        {"border": (239, 68, 68, 255), "accent": (250, 204, 21, 255), "badge_bg": (220, 38, 38, 245), "hook_hex": "&H001C1CD6", "badge_hex": "&H0024BFFB"},
        {"border": (14, 165, 233, 255), "accent": (52, 211, 153, 255), "badge_bg": (2, 132, 199, 245), "hook_hex": "&H00C78402", "badge_hex": "&H0099D334"},
        {"border": (249, 115, 22, 255), "accent": (254, 240, 138, 255), "badge_bg": (234, 88, 12, 245), "hook_hex": "&H000C58EA", "badge_hex": "&H008AF0FE"},
        {"border": (168, 85, 247, 255), "accent": (250, 204, 21, 255), "badge_bg": (126, 34, 206, 245), "hook_hex": "&H00CE227E", "badge_hex": "&H0015CCFA"},
    ]
    theme = themes[style_idx]

    # Left-side or Top/Bottom readability scrim depending on layout style
    if style_idx in (1, 3):
        # Bold Left-side spotlight gradient + diagonal accent slash
        for x in range(740):
            a = int(205 * ((1.0 - x / 740) ** 1.15))
            od.line([(x, 0), (x, 720)], fill=(6, 12, 28, a))
        od.polygon([(0, 0), (34, 0), (14, 720), (0, 720)], fill=theme["accent"])
    else:
        # Top + bottom punchy contrast scrims
        for i in range(230):
            a = int(205 * ((1.0 - i / 230) ** 1.25))
            od.line([(0, i), (1280, i)], fill=(6, 10, 24, a))
        for i in range(175):
            a = int(205 * ((i / 175) ** 1.25))
            od.line([(0, 720 - 175 + i), (1280, 720 - 175 + i)], fill=(6, 10, 24, a))

    # Outer pop frame
    od.rectangle([0, 0, 1279, 719], outline=theme["border"], width=12)
    od.rectangle([12, 12, 1267, 707], outline=theme["accent"], width=3)

    th = Image.alpha_composite(th, ov)
    td = ImageDraw.Draw(th)

    font_candidates = [
        r"C:\Windows\Fonts\ariblk.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ]
    p1 = (left_txt or "NEW ").upper().strip()
    p2 = (right_txt or "UPDATE?").upper().strip()

    def pick_font(sz):
        for fp in font_candidates:
            if os.path.exists(fp):
                return ImageFont.truetype(fp, sz)
        return ImageFont.load_default()

    if style_idx in (1, 3):
        # Two-line stacked giant left-aligned headline (modern MrBeast/tech-explainer style)
        f1 = pick_font(94)
        for sz in (102, 90, 78, 68, 56):
            f1 = pick_font(sz)
            w_max = max(
                td.textbbox((0, 0), p1, font=f1, stroke_width=8)[2],
                td.textbbox((0, 0), p2, font=f1, stroke_width=8)[2],
            )
            if w_max <= 680:
                break
        td.text((54, 86), p1, font=f1, fill=(255, 255, 255, 255), stroke_width=9, stroke_fill=(0, 0, 0, 255))
        # Highlight pill behind second word
        bb2 = td.textbbox((54, 210), p2, font=f1, stroke_width=9)
        td.rounded_rectangle([bb2[0] - 16, bb2[1] - 8, bb2[2] + 18, bb2[3] + 12], radius=14, fill=theme["badge_bg"])
        td.text((54, 210), p2, font=f1, fill=theme["accent"], stroke_width=8, stroke_fill=(0, 0, 0, 255))
    else:
        # Full-width top banner headline with glowing accent word
        p1_sp = p1 + " "
        f_th = pick_font(104)
        w1, total_w = 0, 0
        for sz in (116, 102, 90, 78, 66, 56):
            f_th = pick_font(sz)
            bb_full = td.textbbox((0, 0), p1_sp + p2, font=f_th, stroke_width=9)
            total_w = bb_full[2] - bb_full[0]
            bb2 = td.textbbox((0, 0), p2, font=f_th, stroke_width=9)
            w1 = total_w - (bb2[2] - bb2[0])
            if total_w <= 1180:
                break
        x0 = max(40, (1280 - total_w) // 2)
        td.text((x0, 26), p1_sp, font=f_th, fill=(255, 255, 255, 255), stroke_width=9, stroke_fill=(0, 0, 0, 255))
        td.text((x0 + w1, 26), p2, font=f_th, fill=theme["accent"], stroke_width=9, stroke_fill=(0, 0, 0, 255))

    tmp_thumb = out_path + ".tmp.png"
    ass_thumb = out_path + ".tmp.ass"
    th.convert("RGB").save(tmp_thumb)

    # Burn crisp HarfBuzz-shaped Tamil hook pill + "தமிழில்" badge via bundled Hind Madurai Bold
    t_hook = (tamil_hook or "முழு உண்மை என்ன?").replace(",", " ").strip()
    hook_hex = theme["hook_hex"]
    badge_hex = theme["badge_hex"]
    with open(ass_thumb, "w", encoding="utf-8") as f:
        f.write(f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: TamilHook,Hind Madurai,60,&H00FFFFFF,&H000000FF,{hook_hex},{hook_hex},-1,0,0,0,100,100,0,0,3,18.0,0.0,1,42,40,36,1
Style: TamilBadge,Hind Madurai,38,&H00180C06,&H000000FF,{badge_hex},{badge_hex},-1,0,0,0,100,100,0,0,3,14.0,0.0,3,40,42,42,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:05.00,TamilHook,,0,0,0,,  {t_hook}  
Dialogue: 0,0:00:00.00,0:00:05.00,TamilBadge,,0,0,0,,  தமிழில் விளக்கம்  
""")

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        import imageio_ffmpeg
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    fonts_dir = os.path.join(OUT_DIR, "assets", "fonts")
    ass_esc = ass_thumb.replace("\\", "/").replace(":", "\\:")
    fdir_esc = fonts_dir.replace("\\", "/").replace(":", "\\:")

    png_render_out = out_path + ".render.png"
    try:
        subprocess.run(
            [
                ffmpeg_bin, "-y",
                "-i", tmp_thumb,
                "-vf", f"ass='{ass_esc}':fontsdir='{fdir_esc}'",
                "-frames:v", "1", "-update", "1",
                png_render_out,
            ],
            check=True,
            capture_output=True,
        )
    except Exception:
        shutil.copy(tmp_thumb, png_render_out)
    finally:
        for p in (tmp_thumb, ass_thumb):
            if os.path.exists(p):
                os.remove(p)

    # Save cleanly under YouTube's strict 2MB thumbnail limit
    final_im = Image.open(png_render_out).convert("RGB").resize((1280, 720), Image.LANCZOS)
    if out_path.lower().endswith((".jpg", ".jpeg")):
        final_im.save(out_path, "JPEG", quality=93, optimize=True)
    else:
        final_im.save(out_path, "PNG", optimize=True)
    if os.path.exists(png_render_out):
        os.remove(png_render_out)


# ---------------------------------------------------------------------------
# Stage 1 & Stage 2 Entrypoints
# ---------------------------------------------------------------------------
def expand_tamil_script_if_short(script_tamil: str, topic_input: str, ref_transcript: str) -> str:
    words = script_tamil.split()
    if len(words) >= 250:
        return script_tamil
    print(f"Initial script has {len(words)} words (<250); running deep-dive expansion pass...")
    expand_prompt = f"""Expand the following Tamil voiceover script for 'The One Techie Tamil' into a full 340 to 420 word deep-dive script (~3.5 to 4.5 minutes).
Keep the exact 8-paragraph structure:
1. Hook (35-45 words)
2. Channel Intro ("நீங்கள் பார்த்துக்கொண்டிருப்பது The One Techie Tamil...")
3. Point 1 ("முதலில், ..." - expand to 4-5 detailed sentences, 70-85 words, with concrete real-world examples)
4. Point 2 ("இரண்டாவதாக, ..." - expand to 4-5 detailed sentences, 70-85 words, with real scenarios)
5. Mid-video Subscribe Callout ("இந்த வீடியோ உங்களுக்கு பயனுள்ளதாக இருந்தால், இப்போதே இரண்டு வினாடிகள் ஒதுக்கி The One Techie Tamil சேனலை சப்ஸ்கிரைப் செய்யுங்கள்.")
6. Point 3 ("மூன்றாவதாக, ..." - expand to 4-5 detailed sentences, 70-85 words)
7. Point 4 ("நான்காவதாக, ..." - expand to 4-5 detailed sentences, 70-85 words)
8. Outro ("... மறக்காமல் The One Techie Tamil சேனலை சப்ஸ்கிரைப் செய்யுங்கள். நன்றி, வணக்கம்.")

TOPIC & CONTEXT:
{topic_input}
{ref_transcript[:6000]}

CURRENT SHORT DRAFT TO EXPAND:
{script_tamil}

Return ONLY valid JSON: {{"script_tamil": "expanded 8-paragraph Tamil script..."}}"""

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        for model in discover_gemini_text_models(api_key)[:4]:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
                payload = {
                    "contents": [{"role": "user", "parts": [{"text": expand_prompt}]}],
                    "generationConfig": {"temperature": 0.45, "responseMimeType": "application/json"},
                }
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=90) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                obj = _parse_llm_json(body["candidates"][0]["content"]["parts"][0]["text"])
                expanded = obj.get("script_tamil", "")
                if isinstance(expanded, list):
                    expanded = "\n\n".join(expanded)
                if len(expanded.split()) > len(words):
                    print(f"Expanded script to {len(expanded.split())} words via {model}")
                    return expanded.strip()
            except Exception as e:
                print(f"Expansion note on {model}: {e}")
    return script_tamil


def polish_tamil_literature_for_voiceover(script_tamil: str) -> str:
    """Second Gemini pass: check Tamil literature, grammar, Sandhi (வல்லினம் மிகும்/மிகா இடங்கள்), and voiceover fluency."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not script_tamil.strip():
        return script_tamil

    polish_prompt = f"""You are a senior Tamil literature editor and professional voiceover director for 'The One Techie Tamil'.
Review and polish the Tamil script below so that it has flawless Tamil grammar, natural spoken fluency, and sounds crystal-clear when spoken by the `ta-SG-AnbuNeural` voice engine.

STRICT TAMIL LITERATURE & VOICEOVER POLISH RULES:
1. Fix all Tamil grammar, Sandhi rules (வல்லினம் மிகும் மற்றும் மிகா இடங்கள்), verb endings, and awkward machine-translated sentence structures so it reads like natural, authoritative Tamil journalism (இயல்பான தமிழ் நடை).
2. REMOVE all awkward hyphenated English+Tamil case suffixes such as 'AI-ஐ', 'Flip Phone-ஐ', 'UK-வில்', 'UK-க்கு', 'CEO-வின்', 'App-ஐ'. Instead, insert the proper Tamil classifier noun so the voiceover engine never stumbles (for example: 'AI-ஐ' -> 'AI தொழில்நுட்பத்தை', 'Flip Phone-ஐ' -> 'Flip Phone கருவியை', 'UK-வில்' -> 'UK நாட்டில்', 'CEO-வின்' -> 'CEO அவர்களின்').
3. Keep short English proper nouns/acronyms in clean Latin letters (e.g., UK, EU, AI, Google, CEO, Sundar Pichai, Nokia 1100, Flip Phone, iPhone, Android, ChatGPT, Gemini, The One Techie Tamil).
4. Place commas and full stops at natural breathing points for smooth voiceover pacing.
5. Preserve the exact 8-paragraph structure (separated by blank lines), keep the 'The One Techie Tamil' intro, mid-video Subscribe callout, and closing intact, and maintain the full 320–420 word length (do NOT shorten the script).

TAMIL SCRIPT TO POLISH:
{script_tamil}

Return ONLY valid JSON: {{"script_tamil": "polished 8-paragraph Tamil script..."}}"""

    for model in discover_gemini_text_models(api_key)[:4]:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            payload = {
                "contents": [{"role": "user", "parts": [{"text": polish_prompt}]}],
                "generationConfig": {"temperature": 0.25, "responseMimeType": "application/json"},
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            obj = _parse_llm_json(body["candidates"][0]["content"]["parts"][0]["text"])
            polished = obj.get("script_tamil", "")
            if isinstance(polished, list):
                polished = "\n\n".join(polished)
            polished = polished.strip()
            if len(polished.split()) >= int(len(script_tamil.split()) * 0.82):
                print(f"Tamil literature & voiceover polish pass completed via {model} ({len(polished.split())} words)")
                return polished
        except Exception as e:
            print(f"Tamil literature polish note on {model}: {e}")
    return script_tamil


def _load_ttf(candidates, size):
    for fp in candidates:
        if os.path.exists(fp):
            return ImageFont.truetype(fp, size)
    return ImageFont.load_default()


def build_vertical_reel(
    scene_paths: list,
    reel_script: str,
    left_txt: str,
    right_txt: str,
    music_path: str,
    out_mp4: str,
) -> float:
    """Render a 1080x1920 (9:16) ~35s vertical Tamil YouTube Short / Reel reusing the full video's cartoon scenes."""
    W, H, FPS = 1080, 1920, 24
    reel_mp3 = os.path.join(OUT_DIR, "cloud_reel_voiceover.mp3")
    reel_srt = os.path.join(OUT_DIR, "cloud_reel_transcript.srt")
    reel_ass = os.path.join(OUT_DIR, "cloud_reel_transcript.ass")
    reel_raw = os.path.join(OUT_DIR, "cloud_reel_raw.mp4")

    est_dur, _, _ = asyncio.run(generate_tamil_tts(reel_script.strip(), reel_mp3, reel_srt))

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        import imageio_ffmpeg
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    # Probe exact MP3 duration via ffmpeg so we never write frames past audio EOF (prevents Linux BrokenPipeError)
    probe_mp3 = subprocess.run(
        [ffmpeg_bin, "-i", reel_mp3],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    dm = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe_mp3.stderr)
    exact_mp3_dur = (int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3))) if dm else est_dur
    # Cap Shorts cleanly under 58s and never exceed actual audio stream duration
    total_dur = min(58.0, max(1.0, exact_mp3_dur))

    # Build vertical 1080x1920 Option 4 mobile-safe ASS subtitles (above Shorts bottom UI)
    raw = open(reel_srt, encoding="utf-8").read().replace("\r\n", "\n")
    pattern = re.compile(
        r"(\d+)\s+(\d{2}:\d{2}:\d{2},\d{3})\s+-->\s+(\d{2}:\d{2}:\d{2},\d{3})\s+([\s\S]*?)(?=\n\n|\Z)"
    )

    def to_sec(t_str: str) -> float:
        hh, mm, rest = t_str.split(":")
        ss, mss = rest.split(",")
        return int(hh) * 3600 + int(mm) * 60 + int(ss) + int(mss) / 1000.0

    ass_header = """[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: ReelPill,Nirmala UI,52,&H00FFFFFF,&H000000FF,&H28080C14,&HB8080C18,-1,0,0,0,100,100,0,0,3,14.0,0.0,2,60,110,390,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""
    events = []
    for m in pattern.finditer(raw):
        st = fmt_ass_time(to_sec(m.group(2)))
        et = fmt_ass_time(to_sec(m.group(3)))
        txt = " ".join(m.group(4).strip().split()).replace(",", " ")
        words = txt.split()
        if len(txt) > 24 and len(words) >= 3:
            mid = len(words) // 2
            txt = " ".join(words[:mid]) + r"\N" + " ".join(words[mid:])
        if txt:
            events.append(f"Dialogue: 0,{st},{et},ReelPill,,0,0,0,,  {txt}  ")
    with open(reel_ass, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(events) + "\n")

    def load_vscene(path):
        im = Image.open(path).convert("RGB")
        tw, th = int(W * 1.18), int(H * 1.18)
        iw, ih = im.size
        sc = max(tw / iw, th / ih)
        im = im.resize((int(iw * sc), int(ih * sc)), Image.LANCZOS)
        x0 = (im.size[0] - tw) // 2
        y0 = (im.size[1] - th) // 2
        return im.crop((x0, y0, x0 + tw, y0 + th))

    def load_vclip_frames(ffmpeg_exe, vpath):
        cmd_v = [
            ffmpeg_exe, "-i", vpath,
            "-vf", f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS}",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ]
        res_v = subprocess.run(cmd_v, capture_output=True)
        if res_v.returncode != 0 or not res_v.stdout:
            return []
        fsize = W * H * 3
        n = len(res_v.stdout) // fsize
        return [Image.frombytes("RGB", (W, H), res_v.stdout[i * fsize : (i + 1) * fsize]) for i in range(n)]

    ffmpeg_bin_pre = shutil.which("ffmpeg")
    if not ffmpeg_bin_pre:
        import imageio_ffmpeg
        ffmpeg_bin_pre = imageio_ffmpeg.get_ffmpeg_exe()

    v_media = []
    for item in scene_paths:
        if isinstance(item, dict):
            vp = item.get("video", "")
            ip = item.get("image", "")
            vf = load_vclip_frames(ffmpeg_bin_pre, vp) if (vp and os.path.exists(vp)) else []
            if vf:
                v_media.append({"type": "video", "frames": vf})
            elif ip and os.path.exists(ip):
                v_media.append({"type": "image", "img": load_vscene(ip)})
        elif isinstance(item, str) and os.path.exists(item):
            v_media.append({"type": "image", "img": load_vscene(item)})
    motions = ["zoom_in", "pan_right", "zoom_out", "pan_left", "drama_push", "zoom_in"]

    def cam_frame(img_hi, motion, prog):
        e = 0.5 - 0.5 * math.cos(math.pi * prog)
        bw, bh = img_hi.size
        if motion == "zoom_in":
            z, px, py = 1.0 + 0.14 * e, 0.0, 0.0
        elif motion == "zoom_out":
            z, px, py = 1.14 - 0.14 * e, 0.0, 0.0
        elif motion == "pan_right":
            z, px, py = 1.08, -0.7 + 1.4 * e, 0.0
        elif motion == "pan_left":
            z, px, py = 1.08, 0.7 - 1.4 * e, 0.0
        else:
            z, px, py = 1.02 + 0.16 * (prog ** 0.8), 0.0, -0.02 * e
        cw, ch = int(bw / z), int(bh / z)
        dx, dy = max(0, (bw - cw) // 2), max(0, (bh - ch) // 2)
        x0 = max(0, min(bw - cw, (bw - cw) // 2 + int(dx * px)))
        y0 = max(0, min(bh - ch, (bh - ch) // 2 + int(dy * py)))
        return img_hi.crop((x0, y0, x0 + cw, y0 + ch)).resize((W, H), Image.BILINEAR)

    ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for i in range(420):
        a = int(225 * ((1.0 - i / 420) ** 1.3))
        od.line([(0, i), (W, i)], fill=(5, 9, 20, a))
    for i in range(480):
        a = int(210 * ((i / 480) ** 1.4))
        od.line([(0, H - 480 + i), (W, H - 480 + i)], fill=(5, 9, 20, a))

    blk_fonts = [
        r"C:\Windows\Fonts\ariblk.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ]
    ui_fonts = [
        r"C:\Windows\Fonts\segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ]
    f_ch = _load_ttf(ui_fonts, 32)
    f_cta = _load_ttf(ui_fonts, 32)

    # Top red + gold channel pill
    od.rounded_rectangle([240, 110, 840, 174], radius=32, fill=(220, 38, 38, 240), outline=(251, 191, 36, 255), width=3)
    ch_txt = "THE ONE TECHIE TAMIL"
    cw_t = od.textbbox((0, 0), ch_txt, font=f_ch)[2]
    od.text(((W - cw_t) // 2, 121), ch_txt, font=f_ch, fill=(255, 255, 255, 255))

    # Auto-fitted 2-tone top hook headline
    p1 = (left_txt or "NEW ").upper()
    if not p1.endswith(" "):
        p1 += " "
    p2 = (right_txt or "UPDATE?").upper()
    f_blk = _load_ttf(blk_fonts, 72)
    total_w, w1 = 0, 0
    for sz in (76, 66, 58, 50, 44):
        f_blk = _load_ttf(blk_fonts, sz)
        bb = od.textbbox((0, 0), p1 + p2, font=f_blk, stroke_width=6)
        total_w = bb[2] - bb[0]
        bb2 = od.textbbox((0, 0), p2, font=f_blk, stroke_width=6)
        w1 = total_w - (bb2[2] - bb2[0])
        if total_w <= 980:
            break
    x0 = max(40, (W - total_w) // 2)
    od.text((x0, 200), p1, font=f_blk, fill=(255, 255, 255, 255), stroke_width=6, stroke_fill=(0, 0, 0, 255))
    od.text((x0 + w1, 200), p2, font=f_blk, fill=(251, 191, 36, 255), stroke_width=6, stroke_fill=(0, 0, 0, 255))

    # Bottom CTA bar with drawn crisp gold play triangle (no missing glyph box)
    od.rounded_rectangle([120, 1620, 960, 1692], radius=36, fill=(10, 16, 32, 232), outline=(251, 191, 36, 235), width=3)
    cta_txt = "WATCH FULL VIDEO ON CHANNEL"
    ctaw = od.textbbox((0, 0), cta_txt, font=f_cta)[2]
    cta_x = (W - (ctaw + 36)) // 2
    od.text((cta_x, 1635), cta_txt, font=f_cta, fill=(251, 191, 36, 255))
    tx = cta_x + ctaw + 16
    od.polygon([(tx, 1642), (tx, 1670), (tx + 22, 1656)], fill=(251, 191, 36, 255))

    cmd = [
        ffmpeg_bin, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-",
        "-i", reel_mp3,
        "-stream_loop", "-1", "-i", music_path,
        "-filter_complex", "[1:a]volume=1.0[v];[2:a]volume=0.14[m];[v][m]amix=inputs=2:duration=first:dropout_transition=2[aout]",
        "-map", "0:v:0", "-map", "[aout]",
        "-t", f"{total_dur:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        reel_raw,
    ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    def v_frame(media, motion, prog, el_sec):
        if media["type"] == "video":
            frames = media["frames"]
            n = len(frames)
            if n == 1:
                return frames[0]
            cycle = 2 * (n - 1)
            pos = int(el_sec * FPS) % cycle
            idx = pos if pos < n else cycle - pos
            return frames[idx]
        return cam_frame(media["img"], motion, prog)

    n_frames = max(1, int(total_dur * FPS))
    n_sc = max(1, len(v_media))
    sc_dur = total_dur / n_sc
    for f_idx in range(n_frames):
        t = f_idx / FPS
        s_idx = min(n_sc - 1, int(t / sc_dur))
        el = t - s_idx * sc_dur
        prog = min(1.0, max(0.0, el / sc_dur))
        fr = v_frame(v_media[s_idx], motions[s_idx % len(motions)], prog, el)
        if s_idx > 0 and el < 0.35:
            prev = v_frame(v_media[s_idx - 1], motions[(s_idx - 1) % len(motions)], 1.0, sc_dur)
            fr = Image.blend(prev, fr, el / 0.35)
        rgba = Image.alpha_composite(fr.convert("RGBA"), ov).convert("RGB")
        d = ImageDraw.Draw(rgba)
        bw = int(W * min(1.0, t / max(0.1, total_dur)))
        d.rectangle([0, H - 10, bw, H], fill=(251, 191, 36))
        try:
            proc.stdin.write(rgba.tobytes())
        except (BrokenPipeError, OSError):
            break
    try:
        proc.stdin.close()
    except Exception:
        pass
    if proc.wait() != 0 and not os.path.exists(reel_raw):
        raise RuntimeError("ffmpeg raw reel render failed")

    # Burn vertical ASS subtitles (fallback to raw reel if ASS filter fails)
    try:
        subprocess.run(
            [
                ffmpeg_bin, "-y",
                "-i", reel_raw,
                "-vf", "ass=output/cloud_reel_transcript.ass:fontsdir=output/assets/fonts",
                "-c:v", "libx264", "-preset", "veryfast", "-crf", "20",
                "-c:a", "copy",
                out_mp4,
            ],
            cwd=ROOT,
            check=True,
        )
    except Exception as e:
        print(f"Note: Reel subtitle burn warning ({e}), using clean rendered reel...")
        shutil.copy(reel_raw, out_mp4)
    for tmpf in (reel_raw, reel_ass):
        if os.path.exists(tmpf):
            os.remove(tmpf)
    return total_dur


def run_draft_stage(issue_number: int):
    title = os.environ.get("ISSUE_TITLE", "").strip()
    body = os.environ.get("ISSUE_BODY", "").strip()
    topic_input = f"{title}\n{body}".strip()

    ref_transcript = fetch_reference_transcript(topic_input)
    plan = call_gemini_json(topic_input, ref_transcript)

    script_tamil = plan["script_tamil"].strip()
    script_tamil = expand_tamil_script_if_short(script_tamil, topic_input, ref_transcript)
    script_tamil = polish_tamil_literature_for_voiceover(script_tamil)
    word_count = len(script_tamil.split())
    est_sec = int(word_count * 0.72)
    est_min, est_rem = divmod(est_sec, 60)

    scenes_list = list(plan.get("scenes", []))[:6]
    while len(scenes_list) < 6:
        scenes_list.append(
            {
                "stamp": f"SCENE {len(scenes_list)+1}",
                "motion": "zoom_in",
                "image_prompt": "Modern colorful cityscape and technology workspace in daylight, vibrant animated cartoon style",
            }
        )

    left_h = (plan.get("thumbnail_left_text") or "BIG ").strip()
    right_h = (plan.get("thumbnail_right_text") or "UPDATE!").strip()
    hook_en = f"{left_h} {right_h}".strip()
    default_thumb_prompt = (
        f"16:9 YouTube thumbnail, ultra-vibrant high-CTR Pixar & MrBeast 3D/2D cartoon style for '{plan.get('title', topic_input[:70])}': "
        f"expressive surprised Indian tech narrator character on the right side pointing at glowing visual icons of the topic, "
        f"bold giant 3D yellow and white headline text \"{hook_en}\" on the left side with thick black outline, "
        f"dramatic rim lighting, vivid saturated colors, clean clickable YouTube thumbnail composition"
    )
    thumb_prompt_raw = (plan.get("thumbnail_prompt") or "").strip()
    if not thumb_prompt_raw:
        thumb_prompt_raw = default_thumb_prompt
    elif "16:9" not in thumb_prompt_raw:
        thumb_prompt_raw = f"16:9 YouTube thumbnail, ultra-vibrant high-CTR cartoon style: {thumb_prompt_raw}"

    meta_payload = {
        "title": plan.get("title", "UK & Tech Update in Tamil | The One Techie Tamil"),
        "description": plan.get("description", ""),
        "tags": plan.get("tags", ["The One Techie Tamil", "Tamil", "UK Tamil"]),
        "thumbnail_left_text": plan.get("thumbnail_left_text", "NEW "),
        "thumbnail_right_text": plan.get("thumbnail_right_text", "UPDATE?"),
        "thumbnail_tamil_hook": plan.get("thumbnail_tamil_hook", "முழு உண்மை என்ன?"),
        "thumbnail_prompt": thumb_prompt_raw,
        "reel_script_tamil": plan.get("reel_script_tamil", ""),
        "scenes": scenes_list,
    }

    delete_previous_bot_drafts(issue_number)

    prompt_blocks = []
    for i, sc in enumerate(scenes_list, start=1):
        stamp_label = sc.get("stamp", f"SCENE {i}")
        raw_p = (sc.get("image_prompt") or "").strip()
        full_scene_p = (
            "16:9 widescreen vibrant colorful modern animated cartoon illustration, bright natural daylight or warm studio lighting, "
            f"bold clean outlines, cheerful high-contrast colors, expressive characters, no speech bubbles, no text: {raw_p}"
        )
        prompt_blocks.append(f"**{i} — Scene {i} (`{stamp_label}`)**\n```text\n{full_scene_p}\n```")

    prompt_blocks.append(f"**7 — YouTube Thumbnail (`{hook_en}`)**\n```text\n{thumb_prompt_raw}\n```")
    copyable_prompts_md = "\n\n".join(prompt_blocks)

    comment_md = f"""### 📝 Tamil Script & 7 Picture Prompts Ready (`The One Techie Tamil`)

- **Proposed Title:** `{meta_payload['title']}`
- **Script Length:** `{word_count} Tamil words` (Estimated video duration: **`~{est_min}m {est_rem:02d}s`**)

---

#### ✏️ How to Generate Pictures (`1`–`7`) & Render from Mobile:
1. **Copy each prompt (`1` to `7`) below:** Tap the **Copy icon (`📋`)** on the top-right of each box below and generate the **7 `16:9` pictures** in Gemini (`1`–`6` = Storyboard Scenes, `7` = YouTube Thumbnail).
2. **Upload Pictures `1` to `7` in exact order & approve:**
   - ⚠️ **Phone Gallery Tip:** Your phone gallery shows your **newest** saved photo (`#7 Thumbnail`) first! Upload **one by one from `#1` (oldest) to `#7` (newest)** — OR type **`1`**, **`2`**, **`3`**, **`4`**, **`5`**, **`6`**, **`7`** above each picture in your comment so the pipeline locks every picture to its exact number!
   - Type **`/approve`** at the bottom of the comment and send.
3. **Optional script edit:** Tap **`⋯` → Edit** on this comment to tweak any Tamil words between `SCRIPT_START` and `SCRIPT_END` before replying `/approve`.

---

#### 🎨 7 One-Tap Copyable Picture Prompts (`1`–`6` Scenes + `7` Thumbnail)

{copyable_prompts_md}

---

<!-- SCRIPT_START -->
{script_tamil}
<!-- SCRIPT_END -->

<details>
<summary>🎬 Storyboard Scenes & YouTube Metadata (Auto-used on /approve)</summary>

```json
<!-- META_JSON_START -->
{json.dumps(meta_payload, ensure_ascii=False, indent=2)}
<!-- META_JSON_END -->
```
</details>
"""
    post_issue_comment(issue_number, comment_md)
    print(f"Posted draft Tamil script ({word_count} words) + 7 copyable prompts to Issue #{issue_number}")


def fit_cover_rgb(im: Image.Image, target_w: int, target_h: int) -> Image.Image:
    """Proportionally resize and center-crop an image to exact (target_w, target_h) without stretching."""
    im = im.convert("RGB")
    iw, ih = im.size
    if iw <= 0 or ih <= 0:
        return Image.new("RGB", (target_w, target_h), (15, 23, 42))
    scale = max(target_w / iw, target_h / ih)
    nw, nh = max(target_w, int(round(iw * scale))), max(target_h, int(round(ih * scale)))
    im = im.resize((nw, nh), Image.LANCZOS)
    x0 = (nw - target_w) // 2
    y0 = (nh - target_h) // 2
    return im.crop((x0, y0, x0 + target_w, y0 + target_h))


def extract_issue_image_urls(comments: list, latest_comment_body: str = "") -> list:
    """Extract user-uploaded image URLs (1..7) in exact order after the latest bot draft comment."""
    draft_idx = -1
    for idx, c in enumerate(comments):
        if "<!-- META_JSON_START -->" in (c.get("body") or ""):
            draft_idx = idx

    candidate_comments = comments[draft_idx + 1 :] if draft_idx >= 0 else comments
    urls = []
    seen_norm = set()

    def add_url(u: str):
        u = u.strip().rstrip(".,;:")
        if not u or "githubassets.com" in u or "avatars.githubusercontent.com" in u:
            return
        # Deduplicate ignoring query string if same underlying asset path
        base_key = u.split("?")[0]
        if base_key not in seen_norm:
            seen_norm.add(base_key)
            urls.append(u)

    img_html_pat = re.compile(r'<img\b[^>]*?\bsrc=["\'](https://[^"\']+)["\']', re.IGNORECASE)
    md_img_pat = re.compile(
        r"https://(?:"
        r"private-user-images\.githubusercontent\.com/[^\s\)\"'>]+"
        r"|user-images\.githubusercontent\.com/[^\s\)\"'>]+"
        r"|github\.com/user-attachments/assets/[A-Za-z0-9-]+"
        r"|github\.com/[^/\s]+/[^/\s]+/assets/\d+/[A-Za-z0-9-]+"
        r"|[^\s\)\"'>]+\.(?:png|jpg|jpeg|webp)(?:\?[^\s\)\"'>]*)?"
        r")",
        re.IGNORECASE,
    )

    found_in_api_comments = False
    numbered_slots = {}

    def extract_numbered_from_text(raw_text: str, resolved_urls: list):
        """If the user typed slot numbers (1..7) before each image in markdown, map each image to its explicit slot."""
        # Find image positions in raw markdown body in order
        raw_imgs = list(
            re.finditer(
                r"!\[[^\]]*\]\((https://[^\)]+)\)|<img\b[^>]*?\bsrc=[\"'](https://[^\"']+)[\"']",
                raw_text,
                re.IGNORECASE,
            )
        )
        if not raw_imgs or len(raw_imgs) != len(resolved_urls):
            return
        for idx_m, m_im in enumerate(raw_imgs):
            prev_seg = raw_text[raw_imgs[idx_m - 1].end() if idx_m > 0 else 0 : m_im.start()]
            # Look for standalone slot label 1..7 right before this image
            nums = re.findall(r"(?:^|[\s#*(-])([1-7])(?:\s*[:.)-])?\s*$", prev_seg.strip())
            if nums:
                slot = int(nums[-1])
                numbered_slots[slot] = resolved_urls[idx_m]

    for c in candidate_comments:
        body = c.get("body") or ""
        user_type = (c.get("user") or {}).get("type", "")
        if (
            user_type == "Bot"
            or "<!-- SCRIPT_START -->" in body
            or "⏳ **Confirmed!**" in body
            or "🎉 **Uploaded to YouTube" in body
        ):
            continue

        body_html = c.get("body_html") or ""
        html_matches = [
            u.strip().rstrip(".,;:")
            for u in img_html_pat.findall(body_html)
            if u and "githubassets.com" not in u and "avatars.githubusercontent.com" not in u
        ]
        # Deduplicate within this comment preserving order
        comment_urls = []
        c_seen = set()
        for u in html_matches:
            bk = u.split("?")[0]
            if bk not in c_seen:
                c_seen.add(bk)
                comment_urls.append(u)

        if comment_urls:
            found_in_api_comments = True
            extract_numbered_from_text(body, comment_urls)
            for u in comment_urls:
                add_url(u)
        else:
            md_urls = [m.group(0).strip().rstrip(".,;:") for m in md_img_pat.finditer(body)]
            if md_urls:
                found_in_api_comments = True
                extract_numbered_from_text(body, md_urls)
                for u in md_urls:
                    add_url(u)

    # Fallback to COMMENT_BODY env var if webhook comment wasn't indexed in list_issue_comments yet
    if not found_in_api_comments and latest_comment_body:
        md_urls = [m.group(0).strip().rstrip(".,;:") for m in md_img_pat.finditer(latest_comment_body)]
        extract_numbered_from_text(latest_comment_body, md_urls)
        for u in md_urls:
            add_url(u)

    # If the user explicitly numbered slots (e.g. 1..7), honor exact slot order even if uploaded out of order!
    if len(numbered_slots) >= 2:
        ordered = []
        used_keys = {u.split("?")[0] for u in numbered_slots.values()}
        unnumbered = [u for u in urls if u.split("?")[0] not in used_keys]
        for slot in range(1, 8):
            if slot in numbered_slots:
                ordered.append(numbered_slots[slot])
            elif unnumbered:
                ordered.append(unnumbered.pop(0))
        urls = ordered
        print(f"Applied explicit user numbering for {len(numbered_slots)} picture slot(s): {sorted(numbered_slots.keys())}")
    elif len(urls) > 7:
        # If user uploaded multiple batches across retries, take the latest 7
        urls = urls[-7:]
    print(f"Detected {len(urls)} user-uploaded picture URL(s) in Issue.")
    return urls


def _fetch_url_bytes_clean_redirect(url: str, token: str = "") -> tuple:
    """Download URL while stripping Authorization header on cross-domain S3/CDN redirects."""
    class StripAuthOnRedirect(urllib.request.HTTPRedirectHandler):
        def redirect_request(self, req, fp, code, msg, headers, newurl):
            new_req = super().redirect_request(req, fp, code, msg, headers, newurl)
            if new_req is not None and "github.com" not in urllib.parse.urlparse(newurl).netloc:
                new_req.remove_header("Authorization")
            return new_req

    opener = urllib.request.build_opener(StripAuthOnRedirect())
    # Unescape any HTML entities (&amp;) from body_html JWT URLs
    clean_url = url.replace("&amp;", "&")
    req = urllib.request.Request(clean_url, headers={"User-Agent": "Mozilla/5.0 TheOneTechieTamil-Pipeline"})
    netloc = urllib.parse.urlparse(clean_url).netloc
    if token and netloc == "github.com":
        req.add_header("Authorization", f"Bearer {token}")
    with opener.open(req, timeout=60) as resp:
        ctype = (resp.headers.get("Content-Type") or "").lower()
        return resp.read(), ctype


def download_issue_images(urls: list) -> list:
    """Download user-uploaded pictures from Issue comments and return opened PIL RGB Images in order."""
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    images = []
    for idx, url in enumerate(urls, start=1):
        raw = b""
        try:
            # Try without token first for signed JWT / camo URLs, then with token
            if "githubusercontent.com" in url:
                raw, _ = _fetch_url_bytes_clean_redirect(url, "")
            else:
                raw, _ = _fetch_url_bytes_clean_redirect(url, "")
                if len(raw) < 1000 and token:
                    raw, _ = _fetch_url_bytes_clean_redirect(url, token)
        except Exception as e:
            if token:
                try:
                    raw, _ = _fetch_url_bytes_clean_redirect(url, token)
                except Exception as e2:
                    print(f"Note: could not download picture {idx} ({e2})")
                    continue
            else:
                print(f"Note: could not download picture {idx} ({e})")
                continue

        try:
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            images.append(im)
            print(f"Downloaded uploaded picture #{len(images)} ({im.size[0]}x{im.size[1]}, {len(raw)//1024} KB)")
        except Exception as e:
            print(f"Note: skipped attachment #{idx} (not a valid image: {e})")
    return images


def run_render_stage(issue_number: int):
    comments = list_issue_comments(issue_number)
    script_tamil = ""
    meta_payload = None

    for c in comments:
        body = c.get("body", "")
        sm = re.search(r"<!-- SCRIPT_START -->\s*([\s\S]*?)\s*<!-- SCRIPT_END -->", body)
        mm = re.search(r"<!-- META_JSON_START -->\s*([\s\S]*?)\s*<!-- META_JSON_END -->", body)
        if sm:
            script_tamil = sm.group(1).strip()
        if mm:
            meta_payload = json.loads(mm.group(1).strip())

    # Check if the user pasted a custom script directly inside their "/approve" comment (ignoring markdown image tags/links)
    latest_comment = os.environ.get("COMMENT_BODY", "").strip()
    if latest_comment.lower().startswith("/approve"):
        extra = latest_comment[len("/approve") :].strip()
        extra_clean = re.sub(r"!\[[^\]]*\]\([^\)]+\)|<img\b[^>]*>|https?://\S+", "", extra).strip()
        if len(extra_clean) > 80:
            script_tamil = extra_clean

    if not script_tamil or not meta_payload:
        raise RuntimeError("Could not find draft Tamil script or metadata in Issue comments.")

    img_urls = extract_issue_image_urls(comments, latest_comment)
    uploaded_imgs = download_issue_images(img_urls) if img_urls else []
    n_uploaded_scenes = min(6, len(uploaded_imgs))
    has_uploaded_thumb = len(uploaded_imgs) >= 7

    post_issue_comment(
        issue_number,
        f"⏳ **Confirmed!** Found **`{n_uploaded_scenes}/6` uploaded scene picture(s)**"
        f"{' + **Custom Thumbnail (#7)**' if has_uploaded_thumb else ''}. "
        "Generating `ta-SG-AnbuNeural` MP3, rendering `1920×1080` storyboard video + YouTube Short, and uploading to **The One Techie Tamil**...",
    )

    os.makedirs(OUT_DIR, exist_ok=True)
    scenes_dir = os.path.join(OUT_DIR, "cloud_story_scenes")
    os.makedirs(scenes_dir, exist_ok=True)

    script_path = os.path.join(OUT_DIR, "cloud_script.txt")
    mp3_path = os.path.join(OUT_DIR, "cloud_voiceover.mp3")
    srt_path = os.path.join(OUT_DIR, "cloud_transcript.srt")
    scenes_json_path = os.path.join(OUT_DIR, "cloud_scenes.json")
    meta_json_path = os.path.join(OUT_DIR, "cloud_metadata.json")
    thumb_path = os.path.join(OUT_DIR, "branding", "cloud_thumbnail.jpg")
    music_path = os.path.join(OUT_DIR, "assets", "bg_music_thriller.wav")
    raw_mp4 = os.path.join(OUT_DIR, "cloud_raw.mp4")
    final_mp4 = os.path.join(OUT_DIR, "cloud.mp4")

    with open(script_path, "w", encoding="utf-8") as f:
        f.write(script_tamil)

    total_dur, mid_sub_time, intro_sub_time = asyncio.run(generate_tamil_tts(script_tamil, mp3_path, srt_path))
    print(f"Generated voiceover ({total_dur:.1f}s), intro-sub at {intro_sub_time:.1f}s, mid-sub at {mid_sub_time:.1f}s")

    raw_scenes = meta_payload.get("scenes", [])[:6]
    while len(raw_scenes) < 6:
        raw_scenes.append(
            {
                "stamp": "THE ONE TECHIE TAMIL",
                "motion": "zoom_in",
                "image_prompt": "Modern colorful cityscape and technology workspace in daylight, vibrant animated cartoon style",
            }
        )

    scene_entries = []
    n_scenes = len(raw_scenes)
    for i, sc in enumerate(raw_scenes):
        img_rel = f"output/cloud_story_scenes/scene_{i+1:02d}.png"
        img_abs = os.path.join(ROOT, img_rel)
        if i < len(uploaded_imgs):
            fit_cover_rgb(uploaded_imgs[i], 1920, 1080).save(img_abs, "PNG")
            print(f"Using user-uploaded picture #{i+1} for Scene {i+1} -> {img_abs}")
        else:
            generate_cartoon_scene(sc.get("image_prompt", ""), img_abs, i + 1, sc.get("stamp", ""))
        scene_entries.append(
            {
                "start": round((total_dur / n_scenes) * i, 1),
                "image": img_rel,
                "motion": sc.get("motion", "zoom_in"),
                "stamp": sc.get("stamp", "THE ONE TECHIE TAMIL"),
            }
        )

    with open(scenes_json_path, "w", encoding="utf-8") as f:
        json.dump(scene_entries, f, ensure_ascii=False, indent=2)

    os.makedirs(os.path.dirname(thumb_path), exist_ok=True)
    if has_uploaded_thumb:
        fit_cover_rgb(uploaded_imgs[6], 1280, 720).save(thumb_path, "JPEG", quality=93, optimize=True)
        print(f"Using user-uploaded picture #7 as Custom YouTube Thumbnail -> {thumb_path}")
    else:
        build_cartoon_thumbnail(
            os.path.join(ROOT, scene_entries[0]["image"]),
            meta_payload.get("thumbnail_left_text", "NEW "),
            meta_payload.get("thumbnail_right_text", "UPDATE?"),
            thumb_path,
            tamil_hook=meta_payload.get("thumbnail_tamil_hook", "முழு உண்மை என்ன?"),
            title_hint=meta_payload.get("title", ""),
        )

    # Auto-append accurate YouTube Chapter Timestamps & Tamil SEO footer if not present
    base_desc = meta_payload.get("description", "").strip()
    if "00:00" not in base_desc:
        ch_lines = ["\n\n🕒 வீடியோ பகுதிகள் (Chapters):"]
        for idx_s, sc_e in enumerate(scene_entries):
            mm, ss = divmod(int(sc_e["start"]), 60)
            stamp_clean = sc_e.get("stamp", f"Part {idx_s+1}").replace("•", "-")
            ch_lines.append(f"{mm:02d}:{ss:02d} {stamp_clean}")
        base_desc = (base_desc + "\n" + "\n".join(ch_lines)).strip()
    if "#TheOneTechieTamil" not in base_desc:
        base_desc += "\n\n🔔 Subscribe to The One Techie Tamil for deep-dive Tamil tech, AI, UK & global explainers!\n#TheOneTechieTamil #TamilTech #TamilNews #TamilExplainer"

    base_tags = list(meta_payload.get("tags", []))
    for default_tag in ["The One Techie Tamil", "Tamil Tech News", "Tamil Explainer", "Tamil News", "AI Tamil", "UK Tamil"]:
        if default_tag not in base_tags:
            base_tags.append(default_tag)

    yt_meta = {
        "title": meta_payload["title"],
        "description": base_desc,
        "tags": base_tags,
        "categoryId": "25",
        "privacyStatus": "public",
        "defaultLanguage": "ta",
        "defaultAudioLanguage": "ta",
    }
    with open(meta_json_path, "w", encoding="utf-8") as f:
        json.dump(yt_meta, f, ensure_ascii=False, indent=2)

    ensure_thriller_music(music_path)

    # Render storyboard video (with automatic channel Subscribe animation bumper at intro & mid-video callouts)
    bumper_path = os.path.join(OUT_DIR, "assets", "subscribe_bumper.mp4")
    b_times = []
    if intro_sub_time >= 0:
        b_times.append(f"{intro_sub_time:.1f}")
    if mid_sub_time > 0:
        b_times.append(f"{mid_sub_time:.1f}")
    story_cmd = [
        sys.executable,
        os.path.join(HERE, "build_story_video.py"),
        "--scenes", scenes_json_path,
        "--audio", mp3_path,
        "--music", music_path,
        "--music-vol", "0.14",
        "--channel", "The One Techie Tamil",
        "--mid-sub-time", f"{mid_sub_time:.1f}",
        "--out", raw_mp4,
    ]
    if os.path.exists(bumper_path) and b_times:
        story_cmd.extend(["--bumper", bumper_path, "--bumper-times", ",".join(b_times)])

    subprocess.run(story_cmd, cwd=ROOT, check=True)

    # Convert SRT to native 1920x1080 ASS with Option 4 (Dark Pill Background Box + 56px Bold White Text)
    ass_path = os.path.join(OUT_DIR, "cloud_transcript.ass")
    write_option4_ass_from_srt(srt_path, ass_path)

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        import imageio_ffmpeg
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    vf = "ass=output/cloud_transcript.ass:fontsdir=output/assets/fonts"
    subprocess.run(
        [
            ffmpeg_bin, "-y",
            "-i", raw_mp4,
            "-vf", vf,
            "-c:v", "libx264", "-preset", "veryfast", "-crf", "19",
            "-c:a", "copy",
            final_mp4,
        ],
        cwd=ROOT,
        check=True,
    )
    if os.path.exists(raw_mp4):
        os.remove(raw_mp4)
    if os.path.exists(ass_path):
        os.remove(ass_path)

    # Upload Full Video to YouTube as Public & Clean Up
    try:
        up = subprocess.run(
            [
                sys.executable,
                os.path.join(HERE, "upload_youtube.py"),
                "--video", final_mp4,
                "--meta", meta_json_path,
                "--thumb", thumb_path,
                "--cleanup",
                "--cleanup-files", scenes_json_path,
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        print(up.stdout)
    except subprocess.CalledProcessError as e:
        print("UPLOAD STDOUT:\n", e.stdout)
        print("UPLOAD STDERR:\n", e.stderr, file=sys.stderr)
        raise

    m_vid = re.search(r"Video ID:\s*([A-Za-z0-9_-]+)", up.stdout)
    vid = m_vid.group(1) if m_vid else ""
    yt_url = f"https://www.youtube.com/watch?v={vid}" if vid else "(check workflow logs)"

    # Build & Upload Companion 9:16 Summary YouTube Short / Reel (reusing generated cartoon scenes!)
    reel_url = ""
    reel_vid = ""
    reel_err = ""
    try:
        reel_script = (meta_payload.get("reel_script_tamil") or "").strip()
        if len(reel_script.split()) < 20:
            # Fallback summary from Paragraph 1 + Paragraph 3 + CTA
            paras = [p.strip() for p in script_tamil.split("\n\n") if p.strip()]
            hook_p = paras[0] if paras else script_tamil[:240]
            mid_p = paras[2] if len(paras) > 2 else ""
            reel_script = (
                f"{hook_p}\n\n"
                f"{' '.join(mid_p.split()[:25])}\n\n"
                "இதன் முழு விளக்கத்தை The One Techie Tamil சேனலில் பாருங்கள், மறக்காமல் சப்ஸ்கிரைப் செய்யுங்கள்!"
            )

        # Keep reel_script concise (<= 75 words) so voiceover finishes cleanly under 55s without cutting off CTA
        reel_words = reel_script.split()
        if len(reel_words) > 75:
            reel_script = (
                " ".join(reel_words[:58])
                + " இதன் முழு விளக்கத்தை The One Techie Tamil சேனலில் பாருங்கள், சப்ஸ்கிரைப் செய்யுங்கள்!"
            )

        reel_mp4 = os.path.join(OUT_DIR, "cloud_reel.mp4")
        reel_meta_path = os.path.join(OUT_DIR, "cloud_reel_metadata.json")
        scene_media_paths = [
            {
                "image": os.path.join(ROOT, se["image"]),
                "video": os.path.join(ROOT, se["video"]) if se.get("video") else "",
            }
            for se in scene_entries
        ]

        reel_dur = build_vertical_reel(
            scene_media_paths,
            reel_script,
            meta_payload.get("thumbnail_left_text", "NEW "),
            meta_payload.get("thumbnail_right_text", "UPDATE?"),
            music_path,
            reel_mp4,
        )
        print(f"Rendered companion YouTube Short/Reel ({reel_dur:.1f}s, 1080x1920) -> {reel_mp4}")

        # Enforce YouTube Data API v3 strict <= 100 UTF-8 byte limit on Tamil Short titles
        short_title_base = meta_payload["title"].split("|")[0].strip()
        suffix = " #Shorts"
        max_base_bytes = 98 - len(suffix.encode("utf-8"))
        base_words = short_title_base.split()
        kept_words = []
        for w in base_words:
            cand = " ".join(kept_words + [w])
            if len(cand.encode("utf-8")) > max_base_bytes:
                break
            kept_words.append(w)
        if kept_words:
            short_title_base = " ".join(kept_words).rstrip("|-:, ")
        else:
            short_title_base = short_title_base.encode("utf-8")[:max_base_bytes].decode("utf-8", errors="ignore").strip()
        short_title = f"{short_title_base}{suffix}"
        short_desc = (
            f"🎬 முழு வீடியோ (Watch Full Video): {yt_url}\n\n"
            f"{reel_script}\n\n"
            "#Shorts #TheOneTechieTamil #TamilShorts #TamilTech #TamilNews"
        )
        reel_meta = {
            "title": short_title,
            "description": short_desc,
            "tags": ["Shorts", "Tamil Shorts", "The One Techie Tamil", *base_tags[:6]],
            "categoryId": "25",
            "privacyStatus": "public",
            "defaultLanguage": "ta",
            "defaultAudioLanguage": "ta",
        }
        with open(reel_meta_path, "w", encoding="utf-8") as f:
            json.dump(reel_meta, f, ensure_ascii=False, indent=2)

        up_reel = subprocess.run(
            [
                sys.executable,
                os.path.join(HERE, "upload_youtube.py"),
                "--video", reel_mp4,
                "--meta", reel_meta_path,
                "--cleanup",
            ],
            cwd=ROOT,
            capture_output=True,
            text=True,
            check=True,
        )
        print(up_reel.stdout)
        m_rv = re.search(r"Video ID:\s*([A-Za-z0-9_-]+)", up_reel.stdout)
        reel_vid = m_rv.group(1) if m_rv else ""
        if reel_vid:
            reel_url = f"https://www.youtube.com/shorts/{reel_vid}"
    except subprocess.CalledProcessError as e:
        err_lines = [ln.strip() for ln in ((e.stderr or "") + "\n" + (e.stdout or "")).splitlines() if ln.strip()]
        reel_err = " | ".join(err_lines[-2:]) if err_lines else str(e)
        print(f"Note: Companion Short/Reel upload failed: {e.stdout}\n{e.stderr}", file=sys.stderr)
    except Exception as e:
        reel_err = str(e)
        print(f"Note: Companion Short/Reel upload skipped due to error: {e}", file=sys.stderr)

    shutil.rmtree(scenes_dir, ignore_errors=True)

    reel_md = f"\n- **YouTube Short / Reel:** {reel_url}" if reel_url else (f"\n- **YouTube Short / Reel Note:** Skipped ({reel_err})" if reel_err else "")
    pics_note = (
        f"\n- **Uploaded Pictures Used:** `{n_uploaded_scenes}/6 scenes`"
        + (" + `Custom Thumbnail (#7)`" if has_uploaded_thumb else "")
        if uploaded_imgs
        else ""
    )
    post_issue_comment(
        issue_number,
        f"🎉 **Uploaded to YouTube (Public)!**\n\n- **Watch Full Video:** {yt_url}{reel_md}{pics_note}\n- **YouTube Studio:** https://studio.youtube.com/video/{vid}/edit",
    )
    close_issue(issue_number)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["draft", "render"], required=True)
    ap.add_argument("--issue", type=int, required=True)
    args = ap.parse_args()

    if args.mode == "draft":
        run_draft_stage(args.issue)
    else:
        run_render_stage(args.issue)


if __name__ == "__main__":
    main()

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
import html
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

try:
    import edge_tts
except ImportError:
    edge_tts = None

try:
    from PIL import Image, ImageDraw, ImageFont, ImageFilter, ImageEnhance
except ImportError:
    Image = ImageDraw = ImageFont = ImageFilter = ImageEnhance = None

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)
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
# Reference YouTube Transcript, Web Article Scraper & Grounded Context Fetcher
# ---------------------------------------------------------------------------
def extract_youtube_id(text: str) -> str:
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", text or "")
    return m.group(1) if m else ""


def extract_web_urls(text: str) -> list:
    """Find all http/https URLs that are NOT YouTube video links."""
    raw_urls = re.findall(r"https?://[^\s<>\"')]+", text or "")
    web_urls = []
    for u in raw_urls:
        u = u.rstrip(".,;:!?'\"")
        if not re.search(r"(?:youtube\.com|youtu\.be)", u, re.IGNORECASE):
            web_urls.append(u)
    return web_urls


def fetch_web_article_text(url: str) -> str:
    """Universal Web Article Scraper: Fetch news articles, blog posts, live reporting feeds (BBC, Reuters, Tech blogs, etc.)."""
    try:
        req = urllib.request.Request(
            url,
            headers={
                "User-Agent": "Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/122.0.0.0 Safari/537.36",
                "Accept": "text/html,application/xhtml+xml,application/xml;q=0.9,*/*;q=0.8",
                "Accept-Language": "en-US,en;q=0.9,ta;q=0.8",
            },
        )
        with urllib.request.urlopen(req, timeout=18) as resp:
            raw_html = resp.read().decode("utf-8", errors="replace")

        # 1. Clean Title
        title = ""
        tm = re.search(r"<title[^>]*>(.*?)</title>", raw_html, re.IGNORECASE | re.DOTALL)
        if tm:
            title = html.unescape(re.sub(r"\s+", " ", tm.group(1)).strip())
            title = re.sub(
                r"\s*[-|–—]\s*(?:BBC News|BBC|Reuters|The Guardian|The Verge|TechCrunch|CNN|Sky News|Financial Times).*$",
                "",
                title,
                flags=re.IGNORECASE,
            ).strip()

        # 2. Meta description / OpenGraph summary
        desc = ""
        dm = re.search(r"<meta[^>]+(?:name|property)=[\"'](?:description|og:description)[\"'][^>]+content=[\"'](.*?)[\"']", raw_html, re.IGNORECASE)
        if not dm:
            dm = re.search(r"<meta[^>]+content=[\"'](.*?)[\"'][^>]+(?:name|property)=[\"'](?:description|og:description)[\"']", raw_html, re.IGNORECASE)
        if dm:
            desc = html.unescape(re.sub(r"\s+", " ", dm.group(1)).strip())

        # 3. Substantive content paragraphs
        raw_paras = re.findall(r"<p[^>]*>(.*?)</p>", raw_html, re.IGNORECASE | re.DOTALL)
        clean_paras = []
        for p in raw_paras:
            txt = re.sub(r"<[^>]+>", " ", p)
            txt = html.unescape(re.sub(r"\s+", " ", txt)).strip()
            txt_low = txt.lower()
            if len(txt) > 40 and not any(
                kw in txt_low
                for kw in [
                    "cookie", "privacy policy", "all rights reserved", "terms of use",
                    "javascript is disabled", "sign in to", "skip to content", "close menu",
                    "more menu", "advertisement", "share page"
                ]
            ):
                clean_paras.append(txt)

        parts = []
        if title:
            parts.append(f"Web Article Title: {title}")
        if desc:
            parts.append(f"Web Article Summary: {desc}")
        if clean_paras:
            parts.append("Full Article Content:\n" + "\n\n".join(clean_paras[:35]))

        result = "\n\n".join(parts)
        if len(result) > 80:
            print(f"Scraped web article from {url} ({len(result)} chars, title='{title[:60]}')")
            return result
    except Exception as e:
        print(f"Note: web article scrape skipped for {url}: {e}")
    return ""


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


def fetch_grounded_video_summary(vid: str, video_title: str, author_name: str, topic_text: str = "", web_context: str = "") -> str:
    """Use Gemini with Google Search Grounding to build an investigative research dossier."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        return ""
    models = discover_gemini_text_models(api_key)
    if vid:
        subject = f"YouTube video '{video_title}' by '{author_name}' (https://www.youtube.com/watch?v={vid})"
    elif web_context:
        subject = f"Current Web News / Article:\n{web_context[:1000]}"
    else:
        subject = f"Topic: {topic_text}"
    from datetime import datetime as _dt_now
    today_str = _dt_now.now().strftime("%B %d, %Y")
    query_prompt = (
        f"Current Date: {today_str}.\n"
        f"Conduct a deep investigative factual research breakdown on: {subject}.\n"
        f"Additional user context: {topic_text}\n\n"
        "Provide an exhaustive 700-word investigative research dossier covering:\n"
        f"1. EXACT TRIGGER EVENT & TIMELINE: Exact dates, official bodies (e.g., government departments, companies, regulators, committees, CURRENT CEO/minister names as of {today_str} — verify via live Google Search and NEVER use outdated 2024/2025 officeholders), and session/announcement details.\n"
        "2. EXACT NUMBERS & THRESHOLDS: Real figures, statistics, currency (£/$/₹), impacted users/records, percentages, before-vs-after comparisons.\n"
        "3. KEY QUESTIONS ASKED & ANSWERS GIVEN: What specific questions, debates, or issues were raised, official statements given, and any notable contradictions or security gaps.\n"
        "4. WHO IS AFFECTED VS. EXEMPT: Specific user cohorts, impacted public services, customers, employees, or systems, and what remains unaffected/safe.\n"
        "5. OPEN QUESTIONS & PRACTICAL ACTION STEPS: What is still unconfirmed vs. confirmed fact, and what viewers/citizens should do right now."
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
            with urllib.request.urlopen(req, timeout=60) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            text = body["candidates"][0]["content"]["parts"][0]["text"].strip()
            if len(text) > 120:
                print(f"Fetched Google-Search-grounded investigative dossier via {model} ({len(text)} chars)")
                return text
        except Exception as e:
            print(f"Grounded search note on {model} ({e})")
    return ""


def fetch_youtube_video_via_gemini_native(vid: str) -> str:
    """Analyze a YouTube video directly on Google's servers via Gemini fileData.fileUri (100% immune to GitHub Actions cloud IP blocks)."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not vid:
        return ""
    yt_url = f"https://www.youtube.com/watch?v={vid}"
    prompt = (
        "Watch/listen to this YouTube video carefully and extract a complete, detailed chronological transcript and factual breakdown: "
        "every specific point discussed, exact numbers, dates, names, rules, examples, and conclusions in chronological order."
    )
    for model in ("gemini-3-flash-preview", "gemini-2.5-flash", "gemini-2.0-flash"):
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        payload = {
            "contents": [
                {
                    "role": "user",
                    "parts": [
                        {"fileData": {"fileUri": yt_url, "mimeType": "video/*"}},
                        {"text": prompt},
                    ],
                }
            ]
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=75) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            text = body["candidates"][0]["content"]["parts"][0]["text"].strip()
            if len(text) > 150:
                print(f"[✓] Extracted full YouTube video content via Gemini Native Video Analysis ({model}, {len(text)} chars)")
                return text
        except Exception:
            continue
    return ""


def fetch_youtube_official_api_snippet(vid: str) -> dict:
    """Fetch official YouTube video title, full description, chapters, and tags via authenticated YouTube Data API v3 (never blocked on cloud IPs)."""
    token_raw = os.environ.get("YOUTUBE_TOKEN_JSON", "").strip()
    if not token_raw or not vid:
        return {}
    try:
        from google.oauth2.credentials import Credentials
        from google.auth.transport.requests import Request as GAuthRequest

        info = json.loads(token_raw)
        creds = Credentials.from_authorized_user_info(info)
        if creds and creds.expired and creds.refresh_token:
            creds.refresh(GAuthRequest())
        api_url = f"https://www.googleapis.com/youtube/v3/videos?part=snippet&id={vid}"
        req = urllib.request.Request(
            api_url,
            headers={"Authorization": f"Bearer {creds.token}", "Accept": "application/json"},
        )
        with urllib.request.urlopen(req, timeout=15) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        items = data.get("items") or []
        if items:
            snip = items[0].get("snippet") or {}
            print(f"[✓] Fetched official YouTube Data API v3 snippet for {vid}: {snip.get('title', '')[:65]}")
            return snip
    except Exception:
        pass
    return {}


def fetch_reference_transcript(text: str) -> str:
    vid = extract_youtube_id(text)
    web_urls = extract_web_urls(text)
    parts = []
    video_title = ""
    author_name = ""
    scraped_snippet = ""

    if vid:
        # 1. Try official authenticated YouTube Data API v3 first (full title, full description, chapters, tags — immune to cloud IP blocks)
        yt_snip = fetch_youtube_official_api_snippet(vid)
        if yt_snip:
            video_title = yt_snip.get("title", "")
            author_name = yt_snip.get("channelTitle", "")
            full_desc = yt_snip.get("description", "")
            tags_list = yt_snip.get("tags") or []
            parts.append(f"Reference YouTube Video Title: {video_title} (Channel: {author_name})")
            if full_desc:
                parts.append(f"Reference YouTube Video Full Description & Chapters:\n{full_desc[:8000]}")
            if tags_list:
                parts.append(f"Reference YouTube Video Tags: {', '.join(tags_list[:25])}")

        # 2. Fallback to noembed.com for title & author if YouTube Data API token was not set
        if not video_title:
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
                print(f"Note: oEmbed lookup skipped for {vid}: {type(e).__name__}")

        # 3. Try direct youtube_transcript_api, and if cloud IP is blocked by YouTube, use Gemini Native YouTube Video Analysis (fileData.fileUri)
        got_transcript = False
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
                print(f"[✓] Fetched full reference transcript for {vid} ({len(joined)} chars)")
                parts.append(f"Full Reference Video Transcript:\n{joined[:35000]}")
                got_transcript = True
        except Exception as e:
            print(f"Note: Direct transcript scrape blocked on cloud runner IP ({type(e).__name__}); switching to Gemini Native YouTube Video Analysis...")

        if not got_transcript:
            native_yt_analysis = fetch_youtube_video_via_gemini_native(vid)
            if native_yt_analysis:
                parts.append(f"Full Reference Video Content (Gemini Native YouTube Analysis):\n{native_yt_analysis}")

    elif web_urls:
        # Universal Web Article scraping (BBC, Reuters, tech blogs, government portals)
        for u in web_urls[:2]:
            article_text = fetch_web_article_text(u)
            if article_text:
                parts.append(article_text)
                if not scraped_snippet:
                    scraped_snippet = article_text[:1200]

    # 3. Always run Gemini Google Search Grounding to enrich with verified dates, numbers, and facts
    grounded = fetch_grounded_video_summary(
        vid or "",
        video_title,
        author_name,
        topic_text=text,
        web_context=scraped_snippet,
    )
    if grounded:
        parts.append(f"Deep Investigative Research Dossier (Google Search Grounded):\n{grounded}")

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

    system_prompt = """You are a witty, relatable Tamil YouTube creator and storyteller for the channel "The One Techie Tamil" — talking like a sharp, funny friend explaining important news over tea (75% real facts + 25% light humor and relatable everyday reactions, NEVER stiff BBC newsreader Tamil).

Your task is to turn ANY given topic (tech, business, finance, UK rules, geopolitics, AI, science, or crime) into an engaging, conversational spoken Tamil voiceover script (MINIMUM 950 to 1,300 TAMIL WORDS across 8–9 paragraphs separated by blank lines), structured infographic data, and an 8-scene cinematic photorealistic B-roll storyboard plan.

STRICT STRUCTURE & PACING RULES:
1. COLD OPEN HOOK — FIRST 20 SECONDS (Paragraph 1 — First 3–4 sentences, ~55–75 words):
   - 0–5s (Sentence 1): Open IMMEDIATELY with the shocking number or personal-impact answer teaser (e.g., "உங்க Visa...", "உங்க வீடு...", "£... மிச்சமாகுமா?"). Put any date AFTER the fact — NEVER open with a bare date like "டிசம்பர் 21,".
   - 5–20s (Sentences 2–4): Clearly state "இது உங்களுக்கு எப்படி பாதிக்கும்" (who is affected vs safe). Accuracy is trust: NEVER say a rule is "in force" unless it is genuinely already in force.
   - NEVER start with "வணக்கம்", "ஒரு நிமிஷம் யோசிச்சு பாருங்க", "Imagine if...", or a channel introduction.

2. 20–30s SERIES SUBSCRIBE REASON & TRANSITION (Paragraph 2 — 1 punchy casual line):
   - Bridge into the deep dive with a short series-tied subscribe reason, e.g.: "UK rules & updates Tamil-ல் வாரம் தோறும் — subscribe பண்ணிட்டு வாங்க டீடைலா பாக்கலாம்!"

3. ZERO MID-ROLL INTERRUPTIONS (Paragraphs 3–7):
   - NEVER ask viewers to subscribe, like, share, or press the bell icon anywhere in the middle paragraphs (Paragraphs 3–7). Maintain uninterrupted momentum.

4. EXPLAIN LIKE A SHARP, WITTY FRIEND (Paragraphs 3 to 7 — ~160–200 words each):
   - Tell the story chronologically with real-world impact, hidden twists, and exact numbers — **plus 2–3 natural, light sarcastic remarks or relatable everyday analogies** across the video (e.g., reacting to a rule like a normal person: "ரெண்டு நிமிஷம் லேட் ஆனா கூட நம்ம பாக்கெட்ல இருந்து £100-ஐ உருவிடுவாங்க!", "5 வருஷம் தாண்டறதுக்குள்ளயே மூச்சு வாங்குது, இதுல 10 வருஷமா?!").
   - Keep every single fact, date, and number 100% accurate from the provided topic/research dossier — NEVER invent numbers or turn into slapstick comedy.
   - BANNED FILLER & BBC PHRASES: NEVER use stiff newsreader Tamil ("அறிவிக்கப்பட்டுள்ளது", "மேற்கொள்ளப்பட்டுள்ளது", "குறிப்பிடத்தக்கது", "கவனிக்கப்பட வேண்டிய விஷயம்") or textbook filler ("இதை ஒரு சாதாரண உதாரணத்தோட பார்ப்போம்", "இப்போ நாம என்ன செய்யணும்?", "(a), (b), (c)").

5. VISUAL & AUDIO TRIGGER DENSITY (For Automated Cutouts & Charts):
   - Naturally weave concrete entities (people, companies, countries), exact figures (money, percentages, timelines), and key dates throughout every paragraph so the video pipeline can trigger background cutouts and charts on key words.

6. CLEAN OUTRO, SESSION BRIDGE & SINGLE CTA (Final Paragraph — Last 2–3 sentences, ~50–65 words):
   - End with a sharp concluding insight on what happens next, ONE engaging 2-sided debate question for the comments, ONE short subscribe line for "The One Techie Tamil", and a natural Watch-Next bridge ("இதைப் பத்தி இன்னும் டீடைலா தெரிஞ்சுக்க பக்கத்துல இருக்குற வீடியோவ கிளிக் பண்ணி பாருங்க!").

LANGUAGE & TONE:
- Write in natural, everyday spoken Tamil (பேச்சுத் தமிழ் — like talking casually to a friend: 'பண்ணிட்டாங்க', 'ஆயிடுச்சு', 'அங்கதான் ட்விஸ்ட்', 'நமக்கே ஷாக் ஆகுதுல்ல?'; NEVER stiff newsroom/textbook 'செந்தமிழ்' like 'பார்க்கப் போகிறோம்', 'என்பதால்', 'கூறுகிறார்கள்', 'செய்ய வேண்டும்', 'அறிவிக்கப்பட்டுள்ளது').
- Keep English technical/brand terms (e.g., Nvidia, AI, CEO, Airbnb, Stock Market, Home Office, DWP, Cyber Attack) in clean, readable Latin letters for natural TTS pronunciation.
- CRITICAL TTS RULE - NO HYPHENS ON NUMBERS OR YEARS: NEVER write '2026-ல்', '2026-ஆம்', '2025-2026', or trailing '2026-'. The text-to-speech engine reads '-' as 'minus'! Write '2026 இல்' or '2026ல்', '2026 ஆம் ஆண்டு', '2025 முதல் 2026 வரை'.
- SUBTLE TTS PACING: NEVER insert `<short pause>`, `<long pause>`, `<breath>`, or `[pause]` tags in the script (Gemini 3.8 TTS reads bracketed words out loud). Use natural punctuation (commas, full stops, and `...`) at hooks, twists, and dramatic reveals.
- NUMBER & DATE CONSISTENCY: Double-check all currency figures, percentages, and dates so old figures (e.g. £180) and new figures (e.g. £150) are never swapped, contradicted, or duplicated across the script or fact_callouts. NEVER guess or invent future election years (e.g. the next UK General Election is due by August 2029, NOT 2027, unless an exact early election date is explicitly stated in the reference article).

STRICT RULES FOR 'scenes' (DEFAULT TO 8 DISTINCT SCENES IN EXACT SCRIPT CHRONOLOGICAL ORDER, NEVER REPEATING THE SAME SHOT), 'video_prompt', 'thumbnail_prompt', & 'fact_callouts' (EXACTLY 8 MATCHING ITEMS):
1. ZERO AI ANIMATED / CARTOON CHARACTERS: NEVER use '3D animated', 'cartoon', 'illustrated', or 'CGI character'. Every single prompt MUST be 100% photorealistic live-action cinema footage.
1b. GOOGLE FLOW POLICY-SAFE VISUALS: NEVER name real living people or politicians (e.g., never write 'Keir Starmer', 'Vladimir Putin', 'Andy Burnham', 'Donald Trump', 'Elon Musk'—use generic descriptions like 'a senior British leader in a dark suit' or 'a city mayor at a podium'). NEVER use violence, weapon, crime, injury, hacker/attack, protest/riot, or extreme distress words (avoid 'attack', 'hack', 'hacker', 'weapon', 'blood', 'dead', 'kill', 'riot', 'protest', 'prison', 'shocked', 'crying'). Use safe documentary visuals (e.g., 'glowing red network alert screen in a modern operations room', 'concerned commuter checking a smartphone', 'quiet government building exterior').
2. EVENLY SPACED 8-SCENE CHRONOLOGICAL COVERAGE (PREVENT REPETITIVE B-ROLL):
   - Always generate **8 distinct scenes** spread evenly every ~35–45 seconds across the entire 5–6 minute script (never leave a 90+ second middle section covered by only 1 scene!).
   - Split big acts into distinct visual angles/props (e.g. instead of 1 parking clip for 100s, split into: Scene 1 = ticket on windshield, Scene 2 = pay-and-display machine, Scene 3 = car park barrier/camera; never repeat the same subject or setting across two scenes).
   - Scene 1 (VIDEO 1): Act 3 opening event / data / announcement.
   - Scenes 2–6: Dedicated distinct sub-beats across the middle investigation, rule changes, and financial impact (each with unique visual subjects and zero readable fake AI text/headlines).
   - Scene 7: Institutional response / behind-the-scenes / system angle.
   - Scene 8: Practical action plan / future outlook.
3. Each scene object in 'scenes' must have:
   - "stamp": Short uppercase English location/topic badge (e.g. "UK HOME OFFICE • VISA DATA 2024" or "POLICY CHANGE • DEPENDANT BAN")
   - "sync_keywords": Array of 4-6 EXACT Tamil and English words/numbers actually spoken in THAT scene's paragraph (e.g. ["பஸ்", "bus", "இலவசம்", "free", "Manchester"]) so the video timeline locks each B-roll clip to the exact spoken word timestamp.
   - "motion": One of ["drama_push", "pan_right", "zoom_in", "drama_push", "pan_left", "zoom_out"]
   - "image_prompt": MUST start with this EXACT prefix followed by a colon and the specific photorealistic live-action scene description:
     "16:9 widescreen cinematic live-action footage, photorealistic, <specific lighting e.g. natural daylight / warm desk lamp lighting / dramatic overcast lighting>, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Specific live-action shot description>"
4. "thumbnail_prompt": MUST be written for Google Flow using the creator's saved Unmasked Host character (NO face mask) with a DYNAMIC, TOPIC-MATCHED POSE (pointing left toward the headline, holding a topic prop like a passport/smartphone/laptop, shocked hands raised near head, skeptical arms-crossed 3/4 angle, warning stop-hand palm forward, or investigative hand-on-chin lean) in this EXACT Rimaz-style multi-line bilingual layout:
   "16:9 YouTube thumbnail, ultra-sharp photorealistic studio photography, high-CTR dramatic lighting: Use my saved Unmasked Host character (realistic expressive South Asian male creator with short dark hair, modern thin-framed glasses, neat trimmed beard, NO face mask, wearing a matte-black crew-neck t-shirt with THE ONE TECHIE TAMIL chest logo) on the right <SPECIFIC DYNAMIC POSE, BODY ANGLE, HAND GESTURE & EYE EXPRESSION>, multi-line bold giant 3D headline text \"{thumbnail_left_text + thumbnail_right_text}\" stacked on the left mixing numbers, English and Tamil with thick black outline and glowing white and yellow colors (highlight key number in a bright red badge/calendar icon), plus a bold red torn-paper banner at the bottom-left reading \"{thumbnail_tamil_hook}\" in crisp white/yellow Tamil text, realistic background featuring <topic-specific photorealistic landmarks/visuals and subtle glowing chart/icons>, high-contrast commercial thumbnail composition."
5. "fact_callouts": Array of 8 short uppercase English data/number highlights (max 34 chars each) matching each entry in 'scenes' in exact order.

Return ONLY valid JSON with keys:
{
  "title": "Personal-Impact Bilingual Title (lead with 'உங்க Visa…', 'உங்க வீடு…', or '£…'; 1 number + 1 question; concise <= 60 chars and <= 85 UTF-8 bytes so nothing truncates; ONLY say 'in force' if genuinely in force)",
  "description": "YouTube description with Tamil summary, key takeaways, and Tamil/English hashtags",
  "tags": ["The One Techie Tamil", "Tamil Tech News", "Tamil Explainer", "... 12-18 Tamil script + Tanglish + English search tags ..."],
  "thumbnail_left_text": "Compact 2-3 word mobile-readable hook mixing 1 NUMBER + ENGLISH/TAMIL with trailing space (e.g. 'உங்க Visa 10 ', '£1,200 ', '60p Train ')",
  "thumbnail_right_text": "MANDATORY 1-2 WORD CLOSING IN NATIVE TAMIL (தமிழ் எழுத்துகளில்) ending with '?' or '!' (max 3-4 words total across left+right so mobile viewers read it instantly, e.g. 'சிக்கலா?', 'சேமிப்பா?', 'மாற்றமா?')",
  "thumbnail_tamil_hook": "2-4 word punchy Tamil sub-banner for the bottom red torn-paper strip (e.g. 'யாருக்கு பாதிப்பு?', 'புதிய விதி உண்மையா?')",
  "video_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, natural daylight and crisp studio lighting, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Master visual summary of the topic>",
  "thumbnail_prompt": "16:9 YouTube thumbnail, ultra-sharp photorealistic studio photography, high-CTR dramatic lighting: Use my saved Unmasked Host character (realistic expressive South Asian male creator with short dark hair, modern thin-framed glasses, neat trimmed beard, NO face mask, wearing a matte-black crew-neck t-shirt with THE ONE TECHIE TAMIL chest logo) on the right <unique dynamic pose, hand gesture, and body angle matching the topic>, multi-line bold giant 3D headline text \"{thumbnail_left_text + thumbnail_right_text}\" stacked on the left mixing numbers, English and Tamil with thick black outline and glowing white and yellow colors, plus a bold red torn-paper banner at the bottom-left reading \"{thumbnail_tamil_hook}\" in crisp white/yellow Tamil text, realistic dramatic background featuring <topic-specific visual elements>, high-contrast commercial thumbnail composition.",
  "reel_script_tamil": "Punchy 45-60 word (~35 sec) standalone YouTube Shorts/Reel script: FIRST 2 SECONDS (first 5-7 words) MUST be a standalone shocking number or direct personal-impact hook ('உங்க Visa-ல 10 வருஷம் வெயிட் பண்ணனுமா?'), NEVER a soft recap; end pointing to the full video: இதன் முழு விளக்கத்தை The One Techie Tamil சேனலில் பாருங்கள், மறக்காம சப்ஸ்கிரைப் பண்ணுங்க!",
  "pinned_comment": "💬 உங்கள் கருத்து என்ன?\n\nA: <Clear Option A in Tamil + Tanglish>\nB: <Clear Option B in Tamil + Tanglish>\n\nகீழே A அல்லது B என்று கமெண்ட் பண்ணுங்க! 👇🔥",
  "content_type": "One of: crime | policy | tech | finance | geopolitics | science",
  "fact_callouts": ["FACT 1 (beat 1)", "FACT 2 (beat 2)", "FACT 3 (beat 3)", "FACT 4 (beat 4)", "FACT 5 (beat 5)", "FACT 6 (beat 6)", "FACT 7 (beat 7)", "FACT 8 (beat 8)"],
  "cutout_entities": [
    { "keyword_ta": "<exact Tamil or English word as spoken in script_tamil, e.g. Shabana Mahmood, ட்ரம்ப், ஆப்பிள்>", "query": "<exact English Wikipedia/Wikimedia title, e.g. Shabana Mahmood, Donald Trump, Apple Inc.>", "kind": "person (for politicians/CEOs/people) or logo (for company/brand logos ONLY — NEVER buildings or ministries)" }
  ],
  "broll_photos": [
    { "query": "<real-world Wikimedia Commons photo search query matching beat 1, e.g. Harrow Crown Court London>", "spoken_keyword": "<exact word spoken in script_tamil when this photo fits>" }
  ],
  "hyperframe_cues": [
    {
      "trigger_word": "<exact word as written in script_tamil, e.g. லண்டன், TikTok, 78, OpenAI>",
      "archetype": "One of: threejs_globe_flight | threejs_city_flythrough | anatomy_iso_system | anatomy_iso_flow | map_flight_route | split_versus_duel | evidence_phone_waveform | scale_impact_grid | visual_red_string_board | visual_orbit_3d | visual_radar_network | visual_filmstrip_3d | visual_magnify_sweep",
      "photo_query_a": "<Wikimedia Commons photo search query for subject A, e.g. London night skyline>",
      "photo_query_b": "<Wikimedia Commons photo search query for subject B, e.g. Harrow Crown Court>",
      "node_labels": ["<optional 1-3 short spoken terms for anatomy_iso_* only, empty [] otherwise>"],
      "ratio": 0.78
    }
  ],
  "host_beats": [
    { "before": "OLD STAT (ONLY if real measurable comparison exists, else empty string '')", "after": "NEW STAT", "before_pct": 0.45, "after_pct": 0.82, "trend": "up", "myth": "SHORT RUMOR CLAIM", "fact": "SHORT OFFICIAL TRUTH", "bullets": ["POINT 1", "POINT 2", "POINT 3"], "warning": "1 CRITICAL MISTAKE" }
  ],
  "tamil_card_cues": [
    {
      "style": "One of: tamil_comparison_cards | tamil_bar_compare | tamil_checklist_pills | tamil_document_stamp (emit 0-4 cards ONLY where the script genuinely has concrete comparative numbers, a sharp ratio, a 3-4 item short list, or an official policy notice; return [] if not needed)",
      "trigger_word": "<MUST be the exact unique number/figure (e.g. '41,472', '£17.5 Million', '15') or rare distinctive term spoken in that exact sentence — NEVER a generic repeated word like 'படகு', 'விசா', or 'வருகை'>",
      "title": "<short 2-4 word pure Tamil heading, max 28 chars, NO sentences>",
      "subtitle": "<optional 2-5 word Tamil subheading>",
      "left_badge": "<comparison: e.g. பழைய விதி>",
      "left_value": "<comparison/bar: e.g. £3.81B or £15>",
      "left_sub": "<comparison: 2-4 word Tamil note>",
      "right_badge": "<comparison: e.g. புதிய நிலை>",
      "right_value": "<comparison/bar: e.g. £3.73B or 15p>",
      "right_sub": "<comparison: 2-4 word Tamil note>",
      "delta": "<comparison: e.g. -£80M>",
      "delta_sub": "<comparison: e.g. சரிவு>",
      "left_label": "<bar_compare: 1-2 word Tamil label e.g. சிறியவர்>",
      "right_label": "<bar_compare: 1-2 word Tamil label e.g. பெரியவர்>",
      "left_ratio": 0.92,
      "right_ratio": 0.16,
      "impact_big": "<bar_compare: big yellow figure e.g. 100>",
      "impact_sub": "<bar_compare: e.g. மடங்கு>",
      "impact_note": "<bar_compare: short 2-4 word note>",
      "items": ["<checklist: 3-4 short 2-3 word pure Tamil labels max 22 chars each, e.g. ஆவணச் செலவு, முகவர் கட்டணம்>"],
      "doc_header": "<document: short official notice header>",
      "fields": [{"label": "<short Tamil key>", "value": "<short Tamil value max 30 chars>"}],
      "stamp": "<document: e.g. 10 வருடம்!>"
    }
  ],
  "editorial_card_cues": [
    {
      "kind": "One of: counter | list | timeline (emit 3-4 pure-English Vox/Rimaz torn-paper cards spread across the script, each anchored to the exact spoken beat)",
      "trigger_word": "<MUST be the exact unique number (e.g. '25,636', '15', '£17.5 Million') or distinctive keyword (e.g. 'Bulgaria', 'Shabana Mahmood') spoken in script_tamil at that exact moment>",
      "tag": "<short 2-3 word uppercase English red-pill label max 20 chars, whole words ONLY, e.g. '2026 HOME OFFICE', 'BORDER TECH', 'NEW ILR RULES'>",
      "title": "<list only: crisp 2-4 word 100% pure English headline max 32 chars, ZERO Tamil/emojis, e.g. 'CHANNEL BORDER CRACKDOWN'>",
      "start_val": 41472,
      "end_val": 25636,
      "prefix": "<counter only: e.g. '£' or ''>",
      "suffix": "<counter only: e.g. ' YEARS' or '%'>",
      "before_tag": "<counter optional: e.g. '2025 TOTAL'>",
      "before_value": "<counter optional: e.g. '41,472'>",
      "before_subtitle": "<counter optional: short baseline label for left card ONLY, e.g. '2025 small boat arrivals'>",
      "subtitle": "<counter only: short delta caption for right card ONLY with *keyword* highlight, e.g. 'Arrivals fell by *38%* in 2026'>",
      "items": ["<list only: 3-4 crisp 100% English bullet points with *keyword* highlight, e.g. 'AI *thermal cameras* at Bulgaria border'>"],
      "cards": [
        {"tag": "<timeline short date/phase max 14 chars e.g. '2025 PEAK'>", "title": "<short 2-3 word English title max 20 chars e.g. '41,472 ARRIVALS'>", "body": "<short 4-7 word English fact specific to THIS date>"}
      ],
      "source": "<optional short English source credit e.g. 'UK Home Office, Dec 2026'>"
    }
  ],
  "scenes": [
    { "stamp": "<SHORT STORY-SPECIFIC STAMP e.g. 'DOVER • CHANNEL DATA' (NEVER prefix with ACT 1..8; match exact geography — NEVER depict US desert border fences or American SUVs on UK/European stories)>", "motion": "drama_push", "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, natural daylight and crisp studio lighting, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles, no cinema black letterbox bars: <Distinct shot 1 matching exact country/setting>" },
    { "stamp": "<SHORT STORY-SPECIFIC STAMP e.g. 'FORENSICS • THE EVIDENCE'>", "motion": "pan_right", "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, authentic human emotion, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Distinct shot 2>" },
    { "stamp": "<SHORT STORY-SPECIFIC STAMP e.g. 'TIMELINE • THE TURNING POINT'>", "motion": "zoom_in", "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, warm desk lamp lighting, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Distinct shot 3>" },
    { "stamp": "<SHORT STORY-SPECIFIC STAMP e.g. 'THE INVESTIGATION'>", "motion": "drama_push", "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, dramatic overcast lighting, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Distinct shot 4>" },
    { "stamp": "<SHORT STORY-SPECIFIC STAMP e.g. 'THE TRIAL'>", "motion": "pan_left", "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, moody atmosphere, smooth wide tracking shot, 4K realistic film look, no text, no subtitles: <Distinct shot 5>" },
    { "stamp": "<SHORT STORY-SPECIFIC STAMP e.g. 'THE VERDICT'>", "motion": "zoom_out", "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, warm inspiring indoor lighting, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Distinct shot 6>" }
  ],
  "script_tamil": "Full 9-paragraph conversational spoken Tamil script (950-1,300 words)..."
}"""

    from datetime import datetime as _dt_cur
    _cur_date_str = _dt_cur.now().strftime("%B %d, %Y")
    user_content = f"CURRENT DATE: {_cur_date_str}\nUSER TOPIC / INPUT:\n{topic_text}\n\n"
    if ref_transcript:
        user_content += f"REFERENCE CONTEXT / SCRAPED ARTICLE / TRANSCRIPT:\n{ref_transcript}\n\nCRITICAL INSTRUCTION: You MUST anchor your entire script, title, fact callouts, and visuals strictly in the specific facts, entities, incident, and CURRENT {_cur_date_str[:4]} officeholders from USER TOPIC and REFERENCE CONTEXT above (never fall back to outdated 2024 politicians like Yvette Cooper when a newer minister such as Shabana Mahmood holds the office). Do NOT default to unrelated UK immigration or visa topics unless the input is explicitly about visas.\n"

    last_err = None

    # 1. Try Gemini API using active non-TTS text models
    if api_key:
        models = discover_gemini_text_models(api_key)
        print(f"Trying Gemini text models in order: {models[:6]}")
        for model in models:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            payload = {
                "contents": [{"role": "user", "parts": [{"text": system_prompt + "\n\n" + user_content}]}],
                "generationConfig": {"temperature": 0.45, "responseMimeType": "application/json", "maxOutputTokens": 8192},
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


def _detect_paragraph_sub_times(paragraphs: list, para_starts: list) -> tuple:
    """Return approximate (intro_sub_time, mid_sub_time) using sub-chunk word offsets."""
    intro_t = -1.0
    mid_t = -1.0
    n = len(paragraphs)
    for idx, (para, st) in enumerate(zip(paragraphs, para_starts)):
        p_low = para.lower()
        has_sub = ("சப்ஸ்கிரைப்" in para) or ("subscribe" in p_low)
        has_brand = ("one techie" in p_low) or ("பார்த்துக்கொண்டிருப்பது" in para)
        next_st = para_starts[idx + 1] if idx + 1 < len(para_starts) else (st + max(10.0, len(para.split()) * 0.48))
        est_chunk_dur = max(5.0, next_st - st - 0.20)
        p_words = para.split()
        n_w = max(1, len(p_words))

        if intro_t < 0 and idx <= 2 and (has_brand or has_sub):
            hit_idx = 0
            for wi, w in enumerate(p_words):
                wl = w.lower()
                if "பார்த்துக்கொண்டிருப்பது" in w or "techie" in wl or "சப்ஸ்கிரைப்" in w or "subscribe" in wl:
                    hit_idx = max(0, wi - 1)
                    break
            intro_t = st + est_chunk_dur * (hit_idx / float(n_w))
        elif idx >= 2 and idx < n - 1 and (has_sub or "பயனுள்ளதாக" in para or "இரண்டு வினாடிகள்" in para):
            hit_idx = 0
            for wi, w in enumerate(p_words):
                wl = w.lower()
                if "பயனுள்ளதாக" in w or "வினாடிகள்" in w or "சப்ஸ்கிரைப்" in w or "subscribe" in wl:
                    hit_idx = max(0, wi - 1)
                    break
            mid_t = st + est_chunk_dur * (hit_idx / float(n_w))
            break
    return intro_t, mid_t


def _finalize_word_events_to_srt(
    word_events: list,
    srt_path: str,
    fallback_dur: float = 180.0,
    exact_intro_time: float = -1.0,
    exact_mid_time: float = -1.0,
) -> tuple:
    """Group word-boundary events and compute exact audio duration + intro/mid subscribe timestamps."""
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

    # Subtitle (.srt) file generation deactivated

    total_dur = max(fallback_dur, (merged[-1][1] + 0.30) if merged else fallback_dur)
    intro_sub_time = exact_intro_time
    mid_sub_time = exact_mid_time

    for st, _, txt in merged:
        t_low = txt.lower()
        if intro_sub_time < 0 and st < 75.0 and ("பார்த்துக்கொண்டிருப்பது" in txt or "one techie" in t_low):
            intro_sub_time = max(0.0, st)
        if mid_sub_time < 0 and (total_dur * 0.20) <= st <= (total_dur * 0.82):
            if "பயனுள்ளதாக" in txt or "இரண்டு வினாடிகள்" in txt or "சப்ஸ்கிரைப்" in txt or "subscribe" in t_low:
                mid_sub_time = max(0.0, st - 2.0)
                break

    if mid_sub_time < 0:
        mid_sub_time = total_dur * 0.50

    return total_dur, mid_sub_time, intro_sub_time


def _alignment_chars_to_words(chars: list, starts: list, ends: list, time_offset: float = 0.0) -> list:
    """Convert ElevenLabs character alignment arrays into word-level (start_sec, end_sec, word) tuples."""
    events = []
    cur_chars = []
    w_start = None
    w_end = None
    n = min(len(chars), len(starts), len(ends))
    for i in range(n):
        ch = str(chars[i])
        st = float(starts[i]) + time_offset
        et = float(ends[i]) + time_offset
        if ch.isspace():
            if cur_chars:
                w_txt = "".join(cur_chars).strip()
                if w_txt:
                    events.append((w_start, w_end, w_txt))
                cur_chars = []
                w_start = None
                w_end = None
        else:
            if w_start is None:
                w_start = st
            w_end = max(st + 0.02, et)
            cur_chars.append(ch)
    if cur_chars:
        w_txt = "".join(cur_chars).strip()
        if w_txt:
            events.append((w_start, w_end, w_txt))
    return events


def _probe_audio_duration_sec(ffmpeg_bin: str, audio_path: str) -> float:
    res = subprocess.run(
        [ffmpeg_bin, "-i", audio_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+\.\d+)", res.stderr)
    if not m:
        return 0.0
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


DEFAULT_ELEVENLABS_VOICE_ID = "ZofX6WAg9ztroizmikb1"


def _resolve_elevenlabs_voice_id(api_key: str) -> str:
    configured = os.environ.get("ELEVENLABS_VOICE_ID", "").strip()
    if configured:
        return configured
    return DEFAULT_ELEVENLABS_VOICE_ID


def generate_elevenlabs_tts(script_text: str, mp3_path: str, srt_path: str) -> tuple:
    """Tier 1: ElevenLabs conversational Tamil voiceover via /with-timestamps + paragraph request stitching."""
    script_text = clean_script_for_tts(script_text, expand_acronyms=True)
    api_key = os.environ.get("ELEVENLABS_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("ELEVENLABS_API_KEY not set")
    voice_id = _resolve_elevenlabs_voice_id(api_key)
    model_id = os.environ.get("ELEVENLABS_MODEL_ID", "").strip() or "eleven_multilingual_v2"

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        import imageio_ffmpeg
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    paragraphs = [p.strip() for p in re.split(r"\n\s*\n", script_text.strip()) if p.strip()]
    if not paragraphs:
        paragraphs = [script_text.strip()]

    tmp_dir = mp3_path + "_el_chunks"
    os.makedirs(tmp_dir, exist_ok=True)
    chunk_files = []
    word_events = []
    para_starts = []
    cum_offset = 0.0

    try:
        for idx, para in enumerate(paragraphs):
            para_starts.append(cum_offset)
            prev_txt = paragraphs[idx - 1][-400:] if idx > 0 else ""
            next_txt = paragraphs[idx + 1][:400] if idx + 1 < len(paragraphs) else ""
            url = f"https://api.elevenlabs.io/v1/text-to-speech/{voice_id}/with-timestamps"
            payload = {
                "text": para,
                "model_id": model_id,
                "voice_settings": {
                    "stability": 0.42,
                    "similarity_boost": 0.78,
                    "style": 0.32,
                    "use_speaker_boost": True,
                },
            }
            # Request stitching supported on eleven_multilingual_v2
            if model_id != "eleven_v3":
                if prev_txt:
                    payload["previous_text"] = prev_txt
                if next_txt:
                    payload["next_text"] = next_txt

            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "xi-api-key": api_key,
                    "Content-Type": "application/json",
                    "User-Agent": "TheOneTechieTamil-Pipeline",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=120) as resp:
                data = json.loads(resp.read().decode("utf-8"))

            audio_b64 = data.get("audio_base64") or ""
            if not audio_b64:
                raise RuntimeError(f"ElevenLabs returned empty audio_base64 on paragraph {idx+1}")
            c_path = os.path.join(tmp_dir, f"chunk_{idx:03d}.mp3")
            with open(c_path, "wb") as cf:
                cf.write(base64.b64decode(audio_b64))
            chunk_files.append(c_path)

            align = data.get("alignment") or data.get("normalized_alignment") or {}
            chars = align.get("characters") or []
            c_starts = align.get("character_start_times_seconds") or []
            c_ends = align.get("character_end_times_seconds") or []
            p_dur = _probe_audio_duration_sec(ffmpeg_bin, c_path)
            if chars and c_starts and c_ends:
                p_events = _alignment_chars_to_words(chars, c_starts, c_ends, time_offset=cum_offset)
                word_events.extend(p_events)
                if p_dur <= 0 and c_ends:
                    p_dur = float(c_ends[-1])
            else:
                # Proportional word fallback for this paragraph if alignment omitted
                p_words = para.split()
                p_dur = max(1.0, p_dur or (len(p_words) * 0.48))
                total_ch = max(1, sum(len(w) for w in p_words))
                t_cur = cum_offset
                for w in p_words:
                    w_d = p_dur * (len(w) / total_ch)
                    word_events.append((t_cur, t_cur + w_d, w))
                    t_cur += w_d

            cum_offset += p_dur

        concat_list = os.path.join(tmp_dir, "concat.txt")
        with open(concat_list, "w", encoding="utf-8") as lf:
            for c_path in chunk_files:
                safe_p = c_path.replace("\\", "/")
                lf.write(f"file '{safe_p}'\n")
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-f", "concat", "-safe", "0",
                "-i", concat_list, "-c:a", "libmp3lame", "-q:a", "2", mp3_path,
            ],
            check=True,
            capture_output=True,
        )
        final_dur = _probe_audio_duration_sec(ffmpeg_bin, mp3_path) or cum_offset
        intro_t, mid_t = _detect_paragraph_sub_times(paragraphs, para_starts)
        print(f"Generated ElevenLabs conversational Tamil voiceover ({final_dur:.1f}s, {len(paragraphs)} paragraphs, model={model_id})")
        return _finalize_word_events_to_srt(
            word_events, srt_path, fallback_dur=final_dur, exact_intro_time=intro_t, exact_mid_time=mid_t
        )
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


_TTS_EXPR_TAG_RE = re.compile(r"(?:<[A-Za-z][A-Za-z0-9 _-]{1,24}>|\[[A-Za-z][A-Za-z0-9 _-]{1,24}\])")


def strip_tts_expression_tags(text: str) -> str:
    """Remove Gemini TTS inline pause/vocal tags like <short pause>, <long pause>, <breath>
    (and any legacy [tag]) so they never appear in subtitles, forced alignment, behind-host text, or Edge-TTS."""
    if not text:
        return ""
    cleaned = _TTS_EXPR_TAG_RE.sub("", text)
    cleaned = re.sub(r"[ \t]+", " ", cleaned)
    cleaned = re.sub(r" *\n *", "\n", cleaned)
    cleaned = re.sub(r"\s+([,\.!\?])", r"\1", cleaned)
    return cleaned.strip()


def clean_script_for_tts(text: str, keep_expressions: bool = False, expand_acronyms: bool = False) -> str:
    """Sanitize voiceover script to eliminate speech glitches like reading '2026-' as '2026 minus',
    markdown asterisks, bullet points, and raw hyphens that TTS engines mispronounce."""
    if not text:
        return ""
    if not keep_expressions:
        text = strip_tts_expression_tags(text)

    paras = [p.strip() for p in re.split(r"\n\s*\n", text.strip()) if p.strip()]
    cleaned_paras = []
    for p in paras:
        # 1. Remove markdown formatting (bold, italics, headers, bullets) so TTS doesn't stumble or read asterisks
        p = re.sub(r"\*{1,3}(.*?)\*{1,3}", r"\1", p)
        p = re.sub(r"(?m)^#+\s*", "", p)
        p = re.sub(r"(?m)^\s*[-–—*•]\s*", "", p)

        # 2. Year ranges: e.g. 2025-2026 -> 2025 முதல் 2026 வரை (NOT '2025 minus 2026')
        p = re.sub(r"\b(\d{4})\s*[-–—]\s*(\d{4})\b", r"\1 முதல் \2 வரை", p)
        # General number ranges: e.g. 10-20 -> 10 முதல் 20
        p = re.sub(r"\b(\d+)\s*[-–—]\s*(\d+)\b", r"\1 முதல் \2", p)

        # 3. Number + hyphen + Tamil case suffixes (e.g. 2026-ல் -> 2026 இல், 2026-ஆம் -> 2026 ஆம்)
        # The hyphen in '2026-' causes Gemini TTS / Edge-TTS to speak 'minus'!
        p = re.sub(r"\b(\d+)\s*-(?:ல்|இல்)\b", r"\1 இல்", p)
        p = re.sub(r"\b(\d+)\s*-ஆம்\b", r"\1 ஆம்", p)
        p = re.sub(r"\b(\d+)\s*-ஆவது\b", r"\1 ஆவது", p)
        p = re.sub(r"\b(\d+)\s*-வது\b", r"\1 வது", p)
        p = re.sub(r"\b(\d+)\s*-(?:க்கு|ற்கு)\b", r"\1 க்கு", p)
        p = re.sub(r"\b(\d+)\s*-ஆக\b", r"\1 ஆக", p)
        p = re.sub(r"\b(\d+)\s*-உடன்\b", r"\1 உடன்", p)
        p = re.sub(r"\b(\d+)\s*-ஐ\b", r"\1 ஐ", p)

        # Any other number directly attached to Tamil text with a hyphen: 2026-பிறகு -> 2026 பிறகு
        p = re.sub(r"(\d+)\s*-([அ-ஹ\u0B80-\u0BFF]+)", r"\1 \2", p)

        # English acronym/word + hyphen + Tamil suffix: UK-ல் -> UK இல், AI-க்கு -> AI க்கு
        p = re.sub(r"\b([A-Za-z]+)\s*-(?:ல்|இல்)\b", r"\1 இல்", p)
        p = re.sub(r"\b([A-Za-z]+)\s*-([அ-ஹ\u0B80-\u0BFF]+)", r"\1 \2", p)

        # 4. Number or word followed by standalone dash/hyphen: '2026- ' or '2026 - ' -> '2026, '
        # This completely prevents '2026-' from ever reading as '2026 minus'!
        p = re.sub(r"(\d+)\s*[-–—]+(?:\s+|$)", r"\1, ", p)

        # 5. Standalone dash / em-dash / en-dash used as clause separator: replace with comma for natural speech pause
        p = re.sub(r"\s+[-–—]+\s+", ", ", p)

        # 6. Any stray hyphen between words: 'சொல்-செயல்' -> 'சொல் செயல்'
        p = re.sub(r"([^\s\d])-([^\s\d])", r"\1 \2", p)

        # 7. Convert symbols that TTS misreads
        p = re.sub(r"~(\d+)", r"சுமார் \1", p)
        p = p.replace("~", " ")
        p = re.sub(r"\s*/\s*", " அல்லது ", p)

        # 8. Any remaining trailing or isolated hyphens: strip them
        p = re.sub(r"\s*[-–—]+\s*", " ", p)

        # 8b. Optional Tamil phonetic expansion for English acronyms (TTS audio only, preserves ASS subtitles)
        if expand_acronyms:
            _acr_map = {
                "NHS": "என் எச் எஸ்",
                "VAT": "வாட்",
                "BBC": "பி பி சி",
                "EU": "இ யூ",
                "FSB": "எஃப் எஸ் பி",
                "GAMAREDON": "கமாரெடான்",
                "NEET": "நீட்",
                "GDP": "ஜி டி பி",
                "ILR": "ஐ எல் ஆர்",
                "IHS": "ஐ எச் எஸ்",
                "ISL": "ஐ எஸ் எல்",
                "RBI": "ஆர் பி ஐ",
            }
            for _acr, _ta in _acr_map.items():
                p = re.sub(rf"\b{_acr}\b", _ta, p, flags=re.IGNORECASE if len(_acr) > 3 else 0)

        # 9. Clean up whitespace and punctuation
        p = re.sub(r"[ \t]+", " ", p)
        p = re.sub(r",\s*,+", ",", p)
        p = re.sub(r"\s+([,\.!\?])", r"\1", p)
        cleaned_paras.append(p.strip())

    return "\n\n".join(cleaned_paras)


def _clean_pcm_chunk(raw_bytes: bytes, fallback_sr: int = 24000) -> tuple:
    """Extract clean 16-bit mono PCM from either a WAV container or raw PCM, completely stripping RIFF/WAV headers."""
    # Check if raw_bytes has a RIFF/WAV container header
    if raw_bytes.startswith(b"RIFF"):
        try:
            with wave.open(io.BytesIO(raw_bytes), "rb") as wf:
                sr = wf.getframerate()
                frames = wf.readframes(wf.getnframes())
                return frames, sr
        except Exception:
            pass
        # Fallback manual strip if wave parser encounters non-standard RIFF subchunks
        data_pos = raw_bytes.find(b"data")
        if data_pos != -1 and len(raw_bytes) > data_pos + 8:
            raw_bytes = raw_bytes[data_pos + 8:]
        else:
            raw_bytes = raw_bytes[44:]

    # Ensure 16-bit sample alignment (multiple of 2 bytes)
    if len(raw_bytes) % 2 != 0:
        raw_bytes = raw_bytes[:-1]
    return raw_bytes, fallback_sr


def _apply_pcm_boundary_fades(pcm_bytes: bytes, fade_samples: int = 120) -> bytes:
    """Apply a smooth 5ms linear fade-in and fade-out to eliminate clicks, pops, and eeeek sound artifacts."""
    if len(pcm_bytes) < fade_samples * 4:
        return pcm_bytes
    num_samples = len(pcm_bytes) // 2
    samples = list(struct.unpack(f"<{num_samples}h", pcm_bytes[:num_samples * 2]))
    # Fade in first 5ms
    for i in range(min(fade_samples, num_samples)):
        samples[i] = int(samples[i] * (i / float(fade_samples)))
    # Fade out last 5ms
    for i in range(min(fade_samples, num_samples)):
        idx = num_samples - 1 - i
        samples[idx] = int(samples[idx] * (i / float(fade_samples)))
    return struct.pack(f"<{num_samples}h", *samples)


def generate_gemini_native_tts(script_text: str, mp3_path: str, srt_path: str) -> tuple:
    """Gemini Flash Conversational TTS using Google AI Studio voice (default 'Knox' - Friendly)."""
    script_text = clean_script_for_tts(script_text, keep_expressions=False, expand_acronyms=True)
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("GEMINI_API_KEY not set")

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        import imageio_ffmpeg
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    raw_paras = [p.strip() for p in re.split(r"\n\s*\n", script_text.strip()) if p.strip()]
    if not raw_paras:
        raw_paras = [script_text.strip()]

    # Group into balanced chunks (~110-150 words each) to drastically reduce total API calls (e.g. from 14 down to 5-6).
    # This prevents hitting Google Gemini 429 quota limits completely while preserving natural sentence flow.
    paragraphs = []
    curr_chunk = []
    curr_words = 0
    for p in raw_paras:
        w_cnt = len(p.split())
        if curr_words + w_cnt > 140 and curr_chunk:
            paragraphs.append("\n\n".join(curr_chunk))
            curr_chunk = [p]
            curr_words = w_cnt
        else:
            curr_chunk.append(p)
            curr_words += w_cnt
    if curr_chunk:
        paragraphs.append("\n\n".join(curr_chunk))

    all_pcm = bytearray()
    word_events = []
    para_starts = []
    chunk_timings = []  # real per-chunk audio windows, used for long-form subtitle sync
    cum_offset = 0.0
    sample_rate = 24000
    bytes_per_sec = sample_rate * 2  # 16-bit mono PCM

    VALID_GEMINI_VOICES = {"Enceladus", "Charon", "Puck", "Knox", "Aoede", "Kore", "Fenrir", "Orus"}
    CUSTOM_VOICE_ALIASES = {"zuhaib 3": "voice_aern70v5n8dv", "zuhaib3": "voice_aern70v5n8dv"}
    DEFAULT_CUSTOM_VOICE_ID = "voice_aern70v5n8dv"
    voice_env = os.environ.get("GEMINI_TTS_VOICE", "").strip()
    if voice_env.lower() in CUSTOM_VOICE_ALIASES:
        voice_name = CUSTOM_VOICE_ALIASES[voice_env.lower()]
    elif voice_env.startswith(("voice_", "voicekey_")) or voice_env in VALID_GEMINI_VOICES:
        voice_name = voice_env
    else:
        voice_name = DEFAULT_CUSTOM_VOICE_ID

    is_custom_voice = voice_name.startswith(("voice_", "voicekey_"))
    voice_cfg = {"voice": voice_name} if is_custom_voice else {"prebuiltVoiceConfig": {"voiceName": voice_name}}

    # Google AI Studio Gemini TTS models
    # Custom voices (Zuhaib 3 / voice_*) run on gemini-3.8-flash-tts; prebuilt voices can also fall back to 2.5 preview
    tts_models = (
        ["gemini-3.8-flash-tts", "gemini-3.8-flash-lite-tts"]
        if is_custom_voice
        else ["gemini-3.8-flash-lite-tts", "gemini-3.8-flash-tts"]
    )
    if not is_custom_voice and voice_name != "Knox":
        tts_models.extend(["gemini-2.5-flash-preview-tts", "gemini-2.5-pro-preview-tts"])

    active_tts_model = None

    for idx, para in enumerate(paragraphs):
        para_starts.append(cum_offset)
        if idx == 0:
            tts_style = "Friendly, warm, and energetic conversational Tamil creator tone with clear articulation on every syllable, number, and English loanword."
        elif idx == len(paragraphs) - 1 and len(paragraphs) > 2:
            tts_style = "Friendly, warm, and engaging conversational Tamil storyteller tone."
        else:
            tts_style = "Friendly, natural, and clear conversational Tamil creator tone with steady pacing and crisp articulation."

        chunk_success = False
        last_chunk_err = None
        candidate_models = (
            [active_tts_model] + [m for m in tts_models if m != active_tts_model]
            if active_tts_model
            else tts_models
        )

        for model in candidate_models:
            part_obj = {"text": para}
            if model.startswith("gemini-3.8"):
                part_obj["speechMetadata"] = {"style": tts_style}
            # TTS models require verbatim transcript in contents without developer/system instructions
            payload = {
                "contents": [{"parts": [part_obj]}],
                "generationConfig": {
                    "responseModalities": ["AUDIO"],
                    "speechConfig": {
                        "voiceConfig": voice_cfg
                    },
                },
            }
            # Retry up to 5 times per model with backoff spanning the full 60s quota reset window
            for attempt in range(5):
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                try:
                    with urllib.request.urlopen(req, timeout=120) as resp:
                        data = json.loads(resp.read().decode("utf-8"))

                    inline = data["candidates"][0]["content"]["parts"][0].get("inlineData") or {}
                    pcm_b64 = inline.get("data") or ""
                    if not pcm_b64:
                        raise RuntimeError(f"Model {model} returned empty audio")

                    raw_chunk = base64.b64decode(pcm_b64)
                    # BUG FIX: Strip WAV/RIFF headers to prevent loud 'eeeek' clicks between paragraphs
                    pcm_chunk, detected_sr = _clean_pcm_chunk(raw_chunk, sample_rate)
                    if detected_sr:
                        sample_rate = detected_sr
                        bytes_per_sec = sample_rate * 2

                    # Apply smooth 5ms boundary fades to eliminate DC offset / abrupt transition squeaks
                    pcm_chunk = _apply_pcm_boundary_fades(pcm_chunk, fade_samples=120)

                    p_dur = len(pcm_chunk) / float(bytes_per_sec)

                    # Distribute word timestamps proportionally by character weight across this chunk's duration
                    clean_para = strip_tts_expression_tags(para)
                    p_words = clean_para.split()
                    total_weight = max(1, sum(len(w) + (2 if w.endswith((".", "?", "!", ",")) else 0) for w in p_words))
                    t_cur = cum_offset
                    for w in p_words:
                        weight = len(w) + (2 if w.endswith((".", "?", "!", ",")) else 0)
                        w_dur = p_dur * (weight / total_weight)
                        word_events.append((t_cur, t_cur + max(0.05, w_dur - 0.02), w))
                        t_cur += w_dur

                    all_pcm.extend(pcm_chunk)
                    silence_bytes = int(0.12 * sample_rate) * 2
                    all_pcm.extend(b"\x00" * silence_bytes)
                    chunk_timings.append({"text": clean_para, "start": round(cum_offset, 3), "dur": round(p_dur, 3)})
                    cum_offset += p_dur + 0.12

                    active_tts_model = model
                    chunk_success = True
                    # Healthy pause between chunks to stay safely under Gemini RPM rate limits
                    time.sleep(6.0)
                    break
                except urllib.error.HTTPError as he:
                    err_body = ""
                    try:
                        err_body = he.read().decode("utf-8", "replace")
                    except Exception:
                        pass
                    if he.code == 429:
                        wait_s = min(60.0, 15.0 * (attempt + 1))
                        print(f"Gemini TTS 429 on {model} chunk {idx+1}/{len(paragraphs)} (attempt {attempt+1}/5), pausing {wait_s:.0f}s to reset quota: {err_body[:100]}...")
                        time.sleep(wait_s)
                        continue
                    print(f"Gemini TTS {model} HTTP {he.code} on chunk {idx+1}: {err_body[:200]}")
                    last_chunk_err = f"HTTP {he.code}: {err_body[:180]}"
                    # If endpoint rejected request with 400, retry without systemInstruction and with safe voice
                    if he.code == 400:
                        try:
                            payload_no_sys = {
                                "contents": [{"parts": [{"text": para}]}],
                                "generationConfig": {
                                    "responseModalities": ["AUDIO"],
                                    "speechConfig": {
                                        "voiceConfig": voice_cfg
                                    },
                                },
                            }
                            req_fb = urllib.request.Request(
                                url,
                                data=json.dumps(payload_no_sys).encode("utf-8"),
                                headers={"Content-Type": "application/json"},
                                method="POST",
                            )
                            with urllib.request.urlopen(req_fb, timeout=120) as resp_fb:
                                data_fb = json.loads(resp_fb.read().decode("utf-8"))
                            inline_fb = data_fb["candidates"][0]["content"]["parts"][0].get("inlineData") or {}
                            pcm_b64_fb = inline_fb.get("data") or ""
                            if pcm_b64_fb:
                                raw_chunk = base64.b64decode(pcm_b64_fb)
                                pcm_chunk, detected_sr = _clean_pcm_chunk(raw_chunk, sample_rate)
                                if detected_sr:
                                    sample_rate = detected_sr
                                    bytes_per_sec = sample_rate * 2
                                pcm_chunk = _apply_pcm_boundary_fades(pcm_chunk, fade_samples=120)
                                p_dur = len(pcm_chunk) / float(bytes_per_sec)
                                p_words = para.split()
                                total_weight = max(1, sum(len(w) + (2 if w.endswith((".", "?", "!", ",")) else 0) for w in p_words))
                                t_cur = cum_offset
                                for w in p_words:
                                    weight = len(w) + (2 if w.endswith((".", "?", "!", ",")) else 0)
                                    w_dur = p_dur * (weight / total_weight)
                                    word_events.append((t_cur, t_cur + max(0.05, w_dur - 0.02), w))
                                    t_cur += w_dur
                                all_pcm.extend(pcm_chunk)
                                silence_bytes = int(0.12 * sample_rate) * 2
                                all_pcm.extend(b"\x00" * silence_bytes)
                                chunk_timings.append({"text": para, "start": round(cum_offset, 3), "dur": round(p_dur, 3)})
                                cum_offset += p_dur + 0.12
                                active_tts_model = model
                                chunk_success = True
                                time.sleep(6.0)
                                break
                        except Exception as e_fb:
                            last_chunk_err = e_fb
                    break
                except Exception as e:
                    last_chunk_err = e
                    print(f"Gemini TTS {model} note for chunk {idx+1} ({e}), trying next model...")
                    break
            if chunk_success:
                break

        if not chunk_success:
            raise RuntimeError(f"All Gemini TTS models failed on paragraph {idx+1}: {last_chunk_err}")

    if not all_pcm or len(all_pcm) < bytes_per_sec * 3:
        raise RuntimeError("Gemini TTS produced empty or negligible audio (<3s)")

    try:
        tts_tempo = float(os.environ.get("GEMINI_TTS_TEMPO", "1.07") or "1.07")
    except ValueError:
        tts_tempo = 1.07
    tts_tempo = max(0.85, min(1.25, tts_tempo))

    tmp_wav = mp3_path + ".gemini_tmp.wav"
    try:
        with wave.open(tmp_wav, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sample_rate)
            wf.writeframes(bytes(all_pcm))
        ff_cmd = [ffmpeg_bin, "-y", "-i", tmp_wav]
        if abs(tts_tempo - 1.0) >= 0.01:
            ff_cmd.extend(["-af", f"atempo={tts_tempo:.3f}"])
        ff_cmd.extend(["-c:a", "libmp3lame", "-q:a", "2", mp3_path])
        subprocess.run(ff_cmd, check=True, capture_output=True)
    finally:
        if os.path.exists(tmp_wav):
            os.remove(tmp_wav)

    if not os.path.exists(mp3_path) or os.path.getsize(mp3_path) < 1000:
        raise RuntimeError(f"Failed to generate Gemini TTS MP3 ({mp3_path})")

    if abs(tts_tempo - 1.0) >= 0.01:
        scale = 1.0 / tts_tempo
        chunk_timings = [
            {"text": c["text"], "start": round(c["start"] * scale, 3), "dur": round(c["dur"] * scale, 3)}
            for c in chunk_timings
        ]
        word_events = [(st * scale, et * scale, w) for (st, et, w) in word_events]
        para_starts = [ps * scale for ps in para_starts]
        cum_offset *= scale

    final_dur = _probe_audio_duration_sec(ffmpeg_bin, mp3_path) or cum_offset
    try:
        with open(mp3_path + ".chunks.json", "w", encoding="utf-8") as cf:
            json.dump(chunk_timings, cf, ensure_ascii=False)
    except Exception as e:
        print(f"Note: could not save TTS chunk timings ({e})")
    intro_t, mid_t = _detect_paragraph_sub_times(paragraphs, para_starts)
    voice_desc = "Zuhaib 3 (Friendly)" if is_custom_voice else ("Friendly Conversational" if voice_name in ("Enceladus", "Charon", "Puck") else "Conversational")
    print(f"Generated Google AI Studio Gemini TTS '{voice_name}' ({voice_desc}, {tts_tempo:.2f}x) Tamil voiceover ({final_dur:.1f}s, {len(paragraphs)} paragraphs, model={active_tts_model})")
    return _finalize_word_events_to_srt(
        word_events, srt_path, fallback_dur=final_dur, exact_intro_time=intro_t, exact_mid_time=mid_t
    )


async def generate_tamil_tts(script_text: str, mp3_path: str, srt_path: str):
    """Multi-engine conversational Tamil TTS: Gemini Flash TTS ('Enceladus' primary: Friendly conversational Tamil / 'Puck' fallback) -> ElevenLabs -> Edge-TTS fallback."""
    script_text = clean_script_for_tts(script_text, keep_expressions=False, expand_acronyms=True)
    # Remove stale chunk timings so a fallback engine never reuses timings from an older run
    try:
        os.remove(mp3_path + ".chunks.json")
    except OSError:
        pass
    # Tier 1: Google AI Studio Gemini TTS ('Enceladus' primary - Friendly conversational Tamil)
    if os.environ.get("GEMINI_API_KEY", "").strip():
        try:
            return generate_gemini_native_tts(script_text, mp3_path, srt_path)
        except Exception as e:
            cur_v = os.environ.get("GEMINI_TTS_VOICE", "Enceladus").strip() or "Enceladus"
            alt_v = "Puck" if cur_v == "Enceladus" else "Enceladus"
            print(f"Gemini TTS initial attempt with '{cur_v}' failed ({e}); retrying with voice '{alt_v}'...")
            try:
                orig_v = os.environ.get("GEMINI_TTS_VOICE", "")
                os.environ["GEMINI_TTS_VOICE"] = alt_v
                res = generate_gemini_native_tts(script_text, mp3_path, srt_path)
                if orig_v:
                    os.environ["GEMINI_TTS_VOICE"] = orig_v
                else:
                    os.environ.pop("GEMINI_TTS_VOICE", None)
                return res
            except Exception as e2:
                print(f"Gemini TTS fallback failed ({e2}); checking secondary engines...")
                if not os.environ.get("ELEVENLABS_API_KEY", "").strip():
                    raise RuntimeError(f"Gemini TTS failed ({e2}) and ELEVENLABS_API_KEY not configured. Refusing silent fallback to robotic voice.") from e2

    # Tier 2: ElevenLabs (Conversational Tamil with specified voice ID)
    if os.environ.get("ELEVENLABS_API_KEY", "").strip():
        try:
            return generate_elevenlabs_tts(script_text, mp3_path, srt_path)
        except Exception as e:
            print(f"ElevenLabs TTS note ({e}); falling back to ta-SG-AnbuNeural (Edge-TTS)...")

    # Tier 3: Microsoft Edge-TTS ta-SG-AnbuNeural (reliable, clean, native Tamil)
    communicate = edge_tts.Communicate(
        strip_tts_expression_tags(script_text).strip(),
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

    if not os.path.exists(mp3_path) or os.path.getsize(mp3_path) < 1000:
        raise RuntimeError(f"Edge-TTS produced empty or missing MP3: {mp3_path}")

    return _finalize_word_events_to_srt(word_events, srt_path, fallback_dur=180.0)


# ---------------------------------------------------------------------------
# 16:9 Cartoon Scene Generator (Gemini Image API -> Pollinations with Retry-After Cooldown)
# ---------------------------------------------------------------------------
def generate_cartoon_scene(prompt: str, out_path: str, idx: int, stamp: str):
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    full_prompt = (
        "16:9 widescreen cinematic photorealistic 4K documentary B-roll still, realistic 35mm DSLR photography, "
        "dramatic natural and warm studio lighting, authentic environment details, zero text overlays, no speech bubbles: " + prompt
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
    """Build Rimaz VLOG-style Creator-Face Thumbnail with Masked Host cutout on right + HarfBuzz Tamil/English banners on left."""
    from PIL import ImageEnhance
    import hashlib

    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    src_path = scene1_path if (scene1_path and os.path.exists(scene1_path)) else ""
    is_poster_bg = False
    if not src_path or os.path.basename(src_path) == "masked_host_poster.jpg":
        poster_fallback = os.path.join(HERE, "assets", "studio_host", "masked_host_poster.jpg")
        src_path = poster_fallback if os.path.exists(poster_fallback) else ""
        is_poster_bg = True

    if src_path and os.path.exists(src_path):
        raw_bg = Image.open(src_path).convert("RGB")
        if is_poster_bg:
            # Use the warm bokeh studio ambient left background blurred so we never duplicate the host's face
            raw_bg = raw_bg.crop((0, 0, int(raw_bg.width * 0.36), raw_bg.height)).resize((1280, 720), Image.LANCZOS).filter(ImageFilter.GaussianBlur(radius=14))
        else:
            raw_bg = raw_bg.resize((1280, 720), Image.LANCZOS)
        th_rgb = raw_bg
    else:
        th_rgb = Image.new("RGB", (1280, 720), (10, 20, 34))

    th_rgb = ImageEnhance.Contrast(ImageEnhance.Brightness(th_rgb).enhance(0.84)).enhance(1.18)
    th = th_rgb.convert("RGBA")

    style_idx = int(hashlib.md5((title_hint + left_txt + right_txt).encode("utf-8")).hexdigest(), 16) % 3
    glow_cols = [(14, 165, 233, 82), (239, 68, 68, 76), (16, 185, 129, 78)]

    ov = Image.new("RGBA", (1280, 720), (0, 0, 0, 0))
    od = ImageDraw.Draw(ov)
    for x in range(840):
        a = int(208 * ((1.0 - x / 840.0) ** 1.18))
        od.line([(x, 0), (x, 720)], fill=(6, 12, 24, a))
    od.ellipse([730, 30, 1320, 705], fill=glow_cols[style_idx])
    th = Image.alpha_composite(th, ov)

    # Composite permanent Masked Host cutout portrait on the right side
    cutout_path = os.path.join(HERE, "assets", "studio_host", "masked_host_cutout.png")
    if os.path.exists(cutout_path):
        try:
            host_cut = Image.open(cutout_path).convert("RGBA")
            th_h = 695
            th_w = int(host_cut.width * (th_h / float(host_cut.height)))
            host_cut = host_cut.resize((th_w, th_h), Image.LANCZOS)
            th.alpha_composite(host_cut, (1280 - th_w + 95, 720 - th_h))
        except Exception as e:
            print(f"Note: could not composite masked host cutout ({e})")

    tmp_thumb = out_path + ".tmp.png"
    ass_thumb = out_path + ".tmp.ass"
    th.convert("RGB").save(tmp_thumb)

    # Render ALL thumbnail typography (English + Tamil) via native FFmpeg HarfBuzz ASS (zero Pillow Tamil rendering!)
    ass_font = "Nirmala UI" if sys.platform == "win32" else "Noto Sans Tamil UI"
    p1 = (left_txt or "NEW UPDATE").replace(",", " ").strip().upper()
    p2 = (right_txt or "உண்மையா?").replace(",", " ").strip()
    t_hook = (tamil_hook or "முழு உண்மை என்ன?").replace(",", " ").strip()

    with open(ass_thumb, "w", encoding="utf-8") as f:
        f.write(f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1280
PlayResY: 720
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: TopYellow,{ass_font},68,&H000A0F18,&H000A0F18,&H0015CCFA,&H0015CCFA,-1,0,0,0,100,100,0,2,3,16,0,7,46,40,56,1
Style: MidRed,{ass_font},74,&H00FFFFFF,&H00FFFFFF,&H002626DC,&H002626DC,-1,0,0,0,100,100,0,2,3,18,0,7,46,40,185,1
Style: SubDark,{ass_font},42,&H0024BFFB,&H00FFFFFF,&H00221810,&H00221810,-1,0,0,0,100,100,0,2,3,13,0,7,48,40,335,1
Style: BottomPill,{ass_font},32,&H00FFFFFF,&H00FFFFFF,&H001B1B99,&H001B1B99,-1,0,0,0,100,100,0,0,3,11,0,1,48,40,38,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:05.00,TopYellow,,0,0,0,,  {p1}  
Dialogue: 0,0:00:00.00,0:00:05.00,MidRed,,0,0,0,,  {p2}  
Dialogue: 0,0:00:00.00,0:00:05.00,SubDark,,0,0,0,,  {t_hook}  
Dialogue: 0,0:00:00.00,0:00:05.00,BottomPill,,0,0,0,,  THE ONE TECHIE TAMIL • தமிழில் முழு விளக்கம்  
""")

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        import imageio_ffmpeg
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    fonts_dir = os.path.join(HERE, "assets", "fonts")
    ass_esc = os.path.abspath(ass_thumb).replace("\\", "/").replace(":", "\\:")
    fdir_esc = os.path.abspath(fonts_dir).replace("\\", "/").replace(":", "\\:")

    png_render_out = out_path + ".render.png"
    try:
        subprocess.run(
            [
                ffmpeg_bin, "-y",
                "-i", tmp_thumb,
                "-vf", f"subtitles=filename='{ass_esc}':fontsdir='{fdir_esc}'",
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

    final_im = Image.open(png_render_out).convert("RGB").resize((1280, 720), Image.LANCZOS)
    if out_path.lower().endswith((".jpg", ".jpeg")):
        final_im.save(out_path, "JPEG", quality=92, optimize=True)
    else:
        final_im.save(out_path, "PNG", optimize=True)
    if os.path.exists(png_render_out):
        os.remove(png_render_out)


# ---------------------------------------------------------------------------
# Stage 1 & Stage 2 Entrypoints
# ---------------------------------------------------------------------------
def expand_tamil_script_if_short(script_tamil: str, topic_input: str, ref_transcript: str) -> str:
    words = script_tamil.split()
    if len(words) >= 820:
        return script_tamil
    print(f"Initial script has {len(words)} words (<820); running deep-dive 7-10 min expansion pass...")
    expand_prompt = f"""Expand the following Tamil documentary voiceover script for 'The One Techie Tamil' (Saravanan Decodes investigative storytelling style) into a full 950 to 1,250 word fast-paced documentary script (~7.5 to 10 minutes) in natural spoken Tamil + Tanglish ('பேச்சுத் தமிழ்').

STRICT DOCUMENTARY RULES:
1. Keep the Cold Open Hook (Paragraph 1: defining moment, date, company/person, high-stakes numbers — NO 'வணக்கம்' or channel intro) followed by the crisp 1-line transition ("இதற்குப் பின்னால் நடந்தது என்ன? வாருங்கள் டீகோட் செய்வோம்!").
2. Present the body chronologically like a gripping documentary — actions, hidden twists, exact figures, entities, dates, and real-world impact.
3. ZERO mid-roll subscribe/like/share interruptions and ZERO banned template fillers ("இதை ஒரு சாதாரண உதாரணத்தோட பார்ப்போம்", "இப்போ நாம என்ன செய்யணும்?", "(a), (b), (c)", "இந்த வீடியோ உங்களுக்கு பயனுள்ளதாக இருந்தால்...").
4. End cleanly with ONE concluding insight, ONE comment question, and ONE short subscribe line for 'The One Techie Tamil'.
5. NEVER include `<short pause>`, `<long pause>`, `<breath>`, or `[pause]` tags (Gemini 3.8 TTS reads them out loud); use natural punctuation (commas, full stops, `...`) for pacing instead.

TOPIC & RESEARCH DOSSIER:
{topic_input}
{ref_transcript[:14000]}

CURRENT DRAFT TO EXPAND DEEPLY:
{script_tamil}

Return ONLY valid JSON: {{"script_tamil": "expanded documentary spoken Tamil script (950-1,250 words)..."}}"""

    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if api_key:
        for model in discover_gemini_text_models(api_key)[:4]:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
                payload = {
                    "contents": [{"role": "user", "parts": [{"text": expand_prompt}]}],
                    "generationConfig": {"temperature": 0.45, "responseMimeType": "application/json", "maxOutputTokens": 8192},
                }
                req = urllib.request.Request(
                    url,
                    data=json.dumps(payload).encode("utf-8"),
                    headers={"Content-Type": "application/json"},
                    method="POST",
                )
                with urllib.request.urlopen(req, timeout=110) as resp:
                    body = json.loads(resp.read().decode("utf-8"))
                obj = _parse_llm_json(body["candidates"][0]["content"]["parts"][0]["text"])
                expanded = obj.get("script_tamil", "")
                if isinstance(expanded, list):
                    expanded = "\n\n".join(expanded)
                if len(expanded.split()) > len(words):
                    print(f"Expanded deep-dive script to {len(expanded.split())} words via {model}")
                    return expanded.strip()
            except Exception as e:
                print(f"Expansion note on {model}: {e}")
    return script_tamil


def polish_tamil_literature_for_voiceover(script_tamil: str) -> str:
    """Convert any stiff formal newsreader Tamil ('செந்தமிழ்') into natural everyday local spoken Tamil + Tanglish ('பேச்சுத் தமிழ்')."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not script_tamil.strip():
        return script_tamil

    polish_prompt = f"""You are the lead conversational voice director for 'The One Techie Tamil'.
Rewrite any stiff, formal newsreader Tamil ('செந்தமிழ்') in the script below into warm, natural, everyday local spoken Tamil + Tanglish ('பேச்சுத் தமிழ்'), while keeping 100% of the depth, numbers, dates, and 9-paragraph length (950–1,300 words).

STRICT COLLOQUIAL SPOKEN TAMIL ('பேச்சுத் தமிழ்') RULES:
1. Replace formal newsreader endings with natural spoken Tamil:
   - 'உள்ளது / இருக்கிறது' -> 'இருக்கு'
   - 'நடைபெற்றது / இருந்தது' -> 'நடந்துச்சு / இருந்துச்சு'
   - 'பார்க்கப் போகிறோம்' -> 'பார்க்கப் போறோம்' or 'டீடைலா பார்ப்போம்'
   - 'கூறுகிறார்கள் / வருகிறார்கள் / கேட்டார்கள்' -> 'சொல்றாங்க / வர்றாங்க / கேட்டாங்க'
   - 'என்று கூறினால் / என்பதால் / எனப்படும்' -> 'அப்படின்னு சொன்னா / அப்படிங்கறதுனால / அப்படின்ற'
   - 'செய்ய வேண்டும் / அறிந்து கொள்ள வேண்டும்' -> 'பண்ணனும் / தெரிஞ்சுக்கணும்'
   - 'சப்ஸ்கிரைப் செய்யுங்கள்' -> 'சப்ஸ்கிரைப் பண்ணுங்க' or 'சப்ஸ்கிரைப் பண்ணிக்கோங்க'
2. Keep everyday English policy, tech, cyber, company, and domain terms in clean Latin letters (e.g., Home Office, DWP, Universal Credit, Cyber Attack, Ransomware, Microsoft, Google, Apple, AI, Cloud, Update, Salary, The One Techie Tamil). Remove hyphenated suffixes like 'UK-வில்' -> 'UK-ல' or 'UK நாட்டுல', 'AI-ஐ' -> 'AI தொழில்நுட்பத்தை'.
3. Place commas and full stops at natural conversational breathing points.
4. Preserve all paragraphs (separated by blank lines), keep the cold-open hook, crisp 1-line transition, and single outro CTA intact, and DO NOT add any opening greeting, mid-roll subscribe callout, or filler phrases.
5. NEVER include `<short pause>`, `<long pause>`, `<breath>`, or `[pause]` tags (Gemini 3.8 TTS reads them out loud); strip any legacy tags and use natural punctuation (commas, full stops, `...`) for pacing instead.

SCRIPT TO MAKE CONVERSATIONAL ('பேச்சுத் தமிழ்'):
{script_tamil}

Return ONLY valid JSON: {{"script_tamil": "polished conversational spoken Tamil script..."}}"""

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


def verify_script_facts(script_tamil: str, topic_input: str = "", ref_transcript: str = "") -> str:
    """Verify dates, election years, current officeholders, and figures via Google Search + reference context."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    if not api_key or not (script_tamil or "").strip():
        return script_tamil

    from datetime import datetime as _dt_fc
    cur_date_str = _dt_fc.now().strftime("%B %d, %Y")
    fc_prompt = f"""You are a strict fact-checker for 'The One Techie Tamil' YouTube scripts.
CURRENT DATE: {cur_date_str}

TOPIC:
{(topic_input or '')[:800]}

REFERENCE CONTEXT:
{(ref_transcript or '')[:4000]}

SCRIPT TO VERIFY:
{script_tamil}

TASK:
Use Google Search and REFERENCE CONTEXT to check every factual claim in SCRIPT TO VERIFY:
1. Election years & future dates (e.g., the next UK General Election is legally due by August 2029, NOT 2027, unless an early election is officially confirmed).
2. Current officeholders, Prime Ministers, Ministers, CEOs, and organisations as of {cur_date_str}.
3. Currency figures, percentages, and laws/acts mentioned in the script.

RULES:
- Fix ONLY factual errors you find. Do NOT rewrite style, tone, paragraph structure, or word count.
- Keep natural spoken Tamil ('பேச்சுத் தமிழ்') and all English/number terms intact unless factually wrong.
- NEVER add `<short pause>`, `<long pause>`, `<breath>`, or `[pause]` tags.
- Output ONLY the full verified script wrapped strictly between `<!-- VERIFIED_SCRIPT_START -->` and `<!-- VERIFIED_SCRIPT_END -->`."""

    for model in discover_gemini_text_models(api_key)[:4]:
        try:
            url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
            payload = {
                "contents": [{"role": "user", "parts": [{"text": fc_prompt}]}],
                "tools": [{"google_search": {}}],
                "generationConfig": {"temperature": 0.1},
            }
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=90) as resp:
                body = json.loads(resp.read().decode("utf-8"))
            raw_out = body["candidates"][0]["content"]["parts"][0]["text"].strip()
            m = re.search(
                r"<!--\s*VERIFIED_SCRIPT_START\s*-->\s*([\s\S]*?)\s*<!--\s*VERIFIED_SCRIPT_END\s*-->",
                raw_out,
            )
            verified = (m.group(1) if m else raw_out).strip()
            if len(verified.split()) >= int(len(script_tamil.split()) * 0.85):
                print(f"[✓] Grounded fact-check pass completed via {model} ({len(verified.split())} words)")
                return verified
        except Exception as e:
            print(f"Fact-check pass note on {model}: {e}")
    return script_tamil


def _generate_distinct_flow_scenes(topic_input: str, script_tamil: str, ref_transcript: str) -> list:
    """Dedicated LLM pass to generate 6 distinct, photorealistic live-action Google Flow B-roll prompts strictly matching the topic and script."""
    api_key = os.environ.get("GEMINI_API_KEY", "").strip()
    topic_clean = topic_input.strip()[:600]
    script_summary = script_tamil[:1400] if script_tamil else ""

    prompt = f"""You are the visual cinematographer for 'The One Techie Tamil' YouTube channel.
Write 6 DISTINCT, PHOTOREALISTIC, LIVE-ACTION documentary B-roll video prompts for Google Flow that strictly match the topic and narrative progression below.

TOPIC:
{topic_clean}

SCRIPT CONTEXT:
{script_summary}

STRICT VISUAL RULES:
1. 100% PHOTOREALISTIC LIVE-ACTION CINEMATIC FOOTAGE: NEVER use '3D animated', 'cartoon', 'CGI', or 'illustration'. All scenes must look like high-budget documentary film footage.
2. 6 DISTINCT SCENES IN SCRIPT CHRONOLOGICAL ORDER:
   - Scene 1 (Act 3 - The Breaking Event / Data): Ultra-wide glass monitors, glowing charts, newsroom or command center showing breaking data for this topic.
   - Scene 2 (Act 4 - Core Rule Change / Affected People): Authentic human emotion shot of affected students, professionals, or individuals dealing with the situation.
   - Scene 3 (Act 4 - Financial / System Impact): Macro close-up on real documents, passports, currency/fees, or technical infrastructure.
   - Scene 4 (Act 5 - Who is Affected / High-Stakes Dilemma): Dramatic atmospheric cinematic outdoor or indoor shot of subjects facing the new challenge/threshold.
   - Scene 5 (Act 7 - Behind-the-Scenes Scrutiny / Institution): Wide shot of official institution, government ministry, university courtyard, or headquarters under dramatic moody lighting.
   - Scene 6 (Act 8 - Practical Action Plan / Solutions): Inspiring, focused shot of a subject at a modern desk analyzing alternatives, maps, digital devices, or action checklist.

Return ONLY valid JSON with format:
{{
  "scenes": [
    {{
      "stamp": "SHORT UPPERCASE LOCATION/TOPIC (e.g. UK HOME OFFICE • VISA DATA 2024)",
      "motion": "drama_push",
      "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, natural daylight and crisp studio lighting, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Specific shot description>"
    }},
    {{
      "stamp": "POLICY CHANGE • KEY RULE",
      "motion": "pan_right",
      "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, natural daylight, authentic human emotion, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Specific shot description>"
    }},
    {{
      "stamp": "FINANCIAL HURDLE • SYSTEM IMPACT",
      "motion": "zoom_in",
      "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, warm desk lamp lighting, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Specific shot description>"
    }},
    {{
      "stamp": "THRESHOLD • WHO IS AFFECTED",
      "motion": "drama_push",
      "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, dramatic overcast lighting, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Specific shot description>"
    }},
    {{
      "stamp": "INSTITUTION • DEEP SCRUTINY",
      "motion": "pan_left",
      "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, moody atmosphere, smooth wide tracking shot, 4K realistic film look, no text, no subtitles: <Specific shot description>"
    }},
    {{
      "stamp": "ACTION PLAN • ALTERNATIVES",
      "motion": "zoom_out",
      "image_prompt": "16:9 widescreen cinematic live-action footage, photorealistic, warm inspiring indoor lighting, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: <Specific shot description>"
    }}
  ]
}}"""

    if api_key:
        for model in discover_gemini_text_models(api_key)[:4]:
            try:
                url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
                payload = {
                    "contents": [{"role": "user", "parts": [{"text": prompt}]}],
                    "generationConfig": {
                        "temperature": 0.45,
                        "responseMimeType": "application/json",
                        "maxOutputTokens": 2048,
                    },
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
                scs = obj.get("scenes") or obj.get("scenes_list") or []
                if isinstance(scs, list) and len(scs) >= 6:
                    print(f"[✓] Generated {min(8, len(scs))} distinct Google Flow scene prompts via {model}.")
                    return scs[:8]
            except Exception as e:
                print(f"Scene generation note on {model}: {e}")

    try:
        req = urllib.request.Request(
            "https://text.pollinations.ai/openai",
            data=json.dumps(
                {
                    "model": "openai",
                    "messages": [{"role": "user", "content": prompt}],
                    "response_format": {"type": "json_object"},
                }
            ).encode("utf-8"),
            headers={"Content-Type": "application/json", "User-Agent": "TheOneTechieTamil/1.0"},
            method="POST",
        )
        with urllib.request.urlopen(req, timeout=60) as resp:
            body = json.loads(resp.read().decode("utf-8"))
        obj = _parse_llm_json(body["choices"][0]["message"]["content"])
        scs = obj.get("scenes") or obj.get("scenes_list") or []
        if isinstance(scs, list) and len(scs) >= 6:
            print(f"[✓] Generated {min(8, len(scs))} distinct Google Flow scene prompts via cloud LLM.")
            return scs[:8]
    except Exception as e:
        print(f"Cloud LLM scene fallback note: {e}")

    return []


def _build_topic_anchored_scenes_fallback(topic_input: str, existing_scenes: list = None) -> list:
    """Build 6 guaranteed distinct, photorealistic live-action scene prompts dynamically customized with topic keywords."""
    clean_topic = re.sub(r"[^\w\s-]", " ", topic_input.split("\n")[0]).strip() or "Global Tech & Policy"
    kw_tokens = [w for w in clean_topic.split() if len(w) > 2][:4]
    kw_label = " ".join(kw_tokens).upper() or "TECH POLICY"

    templates = [
        (
            f"{kw_label} • BREAKING DATA",
            "drama_push",
            (
                f"A close-up cinematic shot of an ultra-wide curved glass monitor inside a modern data center "
                f"displaying glowing data charts, metrics, and breaking reports for {clean_topic}, cool reflections on the glass screen, subtle camera push-in."
            ),
        ),
        (
            f"{kw_label} • CORE CHANGE",
            "pan_right",
            (
                f"Authentic human emotion shot of affected individuals and professionals standing near a large airport departures terminal window "
                f"or busy metropolitan transit hub discussing {clean_topic}, natural daylight, slow cinematic tracking pan."
            ),
        ),
        (
            f"{kw_label} • FINANCIAL IMPACT",
            "zoom_in",
            (
                f"Macro close-up of a real polished wooden desk featuring official passports, stacks of banknotes, metallic coins, "
                f"and a modern calculator displaying critical financial figures for {clean_topic}, warm moody desk lamp lighting, shallow depth of field."
            ),
        ),
        (
            f"{kw_label} • WHO IS AFFECTED",
            "drama_push",
            (
                f"A young professional or student holding document folders standing before a dramatic metropolitan skyline "
                f"or historic boulevard under overcast golden hour lighting, looking ahead with quiet resilience and determination."
            ),
        ),
        (
            f"{kw_label} • INSTITUTIONAL CRISIS",
            "pan_left",
            (
                f"A wide cinematic shot of a historic red-brick institutional building, government ministry, and stone courtyard "
                f"under dramatic moody clouds, capturing the institutional scrutiny of {clean_topic}, autumn leaves blowing across cobblestones."
            ),
        ),
        (
            f"{kw_label} • ACTION PLAN & ROADMAP",
            "zoom_out",
            (
                f"A focused subject sitting at a modern desk studying an illuminated globe, digital tablet, and notebook "
                f"outlining a strategic 3-step action roadmap for {clean_topic}, warm inspiring indoor lighting."
            ),
        ),
    ]

    fallback_scenes = []
    for stamp, motion, shot in templates:
        fallback_scenes.append(
            {
                "stamp": stamp,
                "motion": motion,
                "image_prompt": (
                    "16:9 widescreen cinematic live-action footage, photorealistic, natural daylight and crisp studio lighting, "
                    f"smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: {shot}"
                ),
            }
        )
    return fallback_scenes


def ensure_six_topic_scenes(plan: dict, topic_input: str, script_tamil: str, ref_transcript: str) -> list:
    """Ensure plan contains exactly 6 distinct, non-generic, topic-specific Google Flow live-action prompts."""
    raw_scenes = []
    for k in ("scenes", "scenes_list", "storyboard", "b_roll_scenes"):
        if isinstance(plan.get(k), list) and plan[k]:
            raw_scenes = list(plan[k])
            break

    def _is_generic(sc):
        p = str(sc.get("image_prompt", "")).lower()
        return "modern glass cityscape and high-tech newsroom" in p or len(p.strip()) < 30

    all_generic = len(raw_scenes) < 6 or all(_is_generic(s) for s in raw_scenes)
    prompts_seen = set()
    has_duplicates = False
    for s in raw_scenes:
        p_sub = str(s.get("image_prompt", "")).strip().lower()
        if p_sub in prompts_seen:
            has_duplicates = True
            break
        prompts_seen.add(p_sub)

    if not all_generic and not has_duplicates and len(raw_scenes) >= 6:
        return raw_scenes[:8]

    print("[!] Incomplete or duplicate scenes detected; generating 6-8 distinct topic-specific Google Flow scenes...")
    generated = _generate_distinct_flow_scenes(topic_input, script_tamil, ref_transcript)
    if generated and len(generated) >= 6:
        return generated[:8]

    print("[-] Using dynamic keyword-anchored 6-scene fallback for this topic...")
    return _build_topic_anchored_scenes_fallback(topic_input, raw_scenes)


def _load_ttf(candidates, size):
    for fp in candidates:
        if os.path.exists(fp):
            return ImageFont.truetype(fp, size)
    return ImageFont.load_default()


def _get_or_generate_tts(script_text: str, mp3_path: str, srt_path: str, ffmpeg_bin: str) -> tuple:
    """Reuse cached voiceover MP3 + chunks.json when script SHA-256 matches, avoiding duplicate TTS billing."""
    import hashlib
    clean_txt = script_text.strip()
    script_hash = hashlib.sha256(clean_txt.encode("utf-8")).hexdigest()
    hash_path = mp3_path + ".sha256"
    chunks_path = mp3_path + ".chunks.json"
    if (
        os.path.exists(mp3_path)
        and os.path.getsize(mp3_path) > 5000
        and os.path.exists(chunks_path)
        and os.path.exists(hash_path)
    ):
        try:
            saved_hash = open(hash_path, encoding="utf-8").read().strip()
            if saved_hash == script_hash:
                probe = subprocess.run(
                    [ffmpeg_bin, "-i", mp3_path],
                    capture_output=True, text=True, encoding="utf-8", errors="replace",
                )
                dm = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe.stderr)
                if dm:
                    dur = int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3))
                    chunks = json.loads(open(chunks_path, encoding="utf-8").read())
                    intro_t, mid_t = -1.0, -1.0
                    for ch in chunks:
                        st = float(ch.get("start", 0.0))
                        t = str(ch.get("text", ""))
                        tl = t.lower()
                        if intro_t < 0 and st < 75.0 and ("பார்த்துக்கொண்டிருப்பது" in t or "one techie" in tl or "இணைஞ்சிடுங்க" in t):
                            intro_t = max(0.0, st)
                        if mid_t < 0 and st >= 25.0 and st <= dur * 0.85 and ("சப்ஸ்கிரைப்" in t or "subscribe" in tl):
                            mid_t = max(0.0, st)
                    print(f"[✓] Reused cached voiceover artifact ({dur:.1f}s, $0.00 TTS) -> {mp3_path}")
                    return dur, mid_t, intro_t
        except Exception as e:
            print(f"Note: Cached voiceover check skipped ({e}); regenerating TTS.")

    dur, mid_t, intro_t = asyncio.run(generate_tamil_tts(clean_txt, mp3_path, srt_path))
    try:
        with open(hash_path, "w", encoding="utf-8") as hf:
            hf.write(script_hash)
    except Exception:
        pass
    return dur, mid_t, intro_t


def build_vertical_reel(
    scene_paths: list,
    reel_script: str,
    left_txt: str,
    right_txt: str,
    music_path: str,
    out_mp4: str,
) -> float:
    """Render a 1080x1920 (9:16) ~35s vertical Tamil YouTube Short / Reel with HarfBuzz ASS viral subtitles & SFX."""
    W, H, FPS = 1080, 1920, 24
    reel_mp3 = os.path.join(OUT_DIR, "cloud_reel_voiceover.mp3")
    reel_ass = os.path.join(OUT_DIR, "cloud_reel_subtitles.ass")
    reel_raw = os.path.join(OUT_DIR, "cloud_reel_raw.mp4")

    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        import imageio_ffmpeg
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    # 1. Synthesize (or reuse cached) Reel Voiceover using Enceladus
    reel_srt = os.path.join(OUT_DIR, "cloud_reel_transcript.srt")
    est_dur, _, _ = _get_or_generate_tts(reel_script.strip(), reel_mp3, reel_srt, ffmpeg_bin)
    reel_script = strip_tts_expression_tags(reel_script)

    # Probe exact MP3 duration via ffmpeg so we never write frames past audio EOF
    probe_mp3 = subprocess.run(
        [ffmpeg_bin, "-i", reel_mp3],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    dm = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", probe_mp3.stderr)
    exact_mp3_dur = (int(dm.group(1)) * 3600 + int(dm.group(2)) * 60 + float(dm.group(3))) if dm else est_dur
    total_dur = min(58.0, max(1.0, exact_mp3_dur + 0.4))

    # 2. Build Native HarfBuzz ASS Subtitle File (20ms Acoustic Forced Alignment + Mora Fallback)
    def _format_ass_time(sec):
        sec = max(0.0, sec)
        h = int(sec // 3600)
        m = int((sec % 3600) // 60)
        s = sec % 60
        return f"{h:01d}:{m:02d}:{s:05.2f}"

    ass_font = "Nirmala UI" if sys.platform == "win32" else "Noto Sans Tamil UI"

    p1 = (left_txt or "NEW ").strip().upper()
    p2 = (right_txt or "UPDATE?").strip().upper()
    dur_str = _format_ass_time(total_dur)

    ass_header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1080
PlayResY: 1920
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: ChannelPill,{ass_font},30,&H00FFFFFF,&H00FFFFFF,&H00FBBF24,&H00DC2626,-1,0,0,0,100,100,0,0,3,10,0,8,40,40,110,1
Style: TopHeadline,{ass_font},66,&H00FFFFFF,&H0000E6FF,&H00000000,&H80000000,-1,0,0,0,100,100,0,0,1,5,0,8,40,40,195,1
Style: ViralSub,{ass_font},56,&H00FFFFFF,&H0000E6FF,&H00000000,&HB0000000,-1,0,0,0,100,100,0,0,3,10,0,2,40,40,360,1
Style: BottomCTA,{ass_font},32,&H00FFFFFF,&H00FFFFFF,&H0038BDF8,&H000F172A,-1,0,0,0,100,100,0,0,3,10,0,2,40,40,100,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,{dur_str},ChannelPill,,0,0,0,,  THE ONE TECHIE TAMIL  
Dialogue: 0,0:00:00.00,{dur_str},TopHeadline,,0,0,0,,{{\\c&HFFFFFF&}}{p1} {{\\c&H0000E6FF&}}{p2}
Dialogue: 0,0:00:00.00,{dur_str},BottomCTA,,0,0,0,,  முழு விளக்கம் YouTube சேனலில் பாருங்கள்  
"""

    reel_chunks = _load_tts_chunks_or_default(reel_script.strip(), exact_mp3_dur, reel_mp3 + ".chunks.json")
    reel_aligned_words = None
    try:
        from forced_aligner import align_chunks_to_words
        reel_aligned_words = align_chunks_to_words(reel_chunks, reel_mp3, ffmpeg_bin)
    except Exception as e:
        print(f"Note: Reel forced aligner unavailable ({e}); using prosody fallback.")

    if reel_aligned_words:
        dialogue_lines = _aligned_words_to_ass_dialogues(
            reel_aligned_words,
            style_name="ViralSub",
            max_words_per_group=3,
            max_chars_per_group=26,
            lead_in_sec=0.05,
        )
    else:
        dialogue_lines = _fallback_prosody_ass_dialogues(
            reel_chunks,
            style_name="ViralSub",
            max_words_small=2,
            max_words_large=3,
            audio_path=reel_mp3,
            ffmpeg_bin=ffmpeg_bin,
        )

    with open(reel_ass, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(dialogue_lines) + "\n")

    def _probe_is_vertical(ffmpeg_exe, vpath):
        cmd = [ffmpeg_exe, "-i", vpath]
        res = subprocess.run(cmd, capture_output=True, text=True, errors="replace")
        m = re.search(r"Stream.*Video:.*,\s*(\d{3,5})x(\d{3,5})", res.stderr)
        if m:
            vw, vh = int(m.group(1)), int(m.group(2))
            return vw < vh
        return False

    def load_vscene(path):
        im = Image.open(path).convert("RGB")
        iw, ih = im.size
        if iw < ih:
            # Native vertical image (w < h) -> full-bleed vertical display
            tw, th = int(W * 1.18), int(H * 1.18)
            sc = max(tw / iw, th / ih)
            im = im.resize((int(iw * sc), int(ih * sc)), Image.LANCZOS)
            x0 = (im.size[0] - tw) // 2
            y0 = (im.size[1] - th) // 2
            return im.crop((x0, y0, x0 + tw, y0 + th))

        # 16:9 Landscape image -> create high-retention ambient blurred canvas
        # 1. Background: scale to cover WxH, blur, and darken
        sc_bg = max(W / iw, H / ih)
        bg = im.resize((int(iw * sc_bg), int(ih * sc_bg)), Image.BILINEAR)
        bx0 = (bg.width - W) // 2
        by0 = (bg.height - H) // 2
        bg = bg.crop((bx0, by0, bx0 + W, by0 + H)).filter(ImageFilter.GaussianBlur(radius=24))
        bg = ImageEnhance.Brightness(bg).enhance(0.65)

        # 2. Foreground: crisp, 100% uncropped 16:9 image centered at y=(H-h)/2
        sc_fg = W / float(iw)
        fg_w = W
        fg_h = int(ih * sc_fg)
        fg = im.resize((fg_w, fg_h), Image.LANCZOS)
        fg_y = (H - fg_h) // 2

        canvas = bg.copy()
        canvas.paste(fg, (0, fg_y))
        cd = ImageDraw.Draw(canvas)
        cd.line([(0, fg_y), (W, fg_y)], fill=(56, 189, 248), width=3)
        cd.line([(0, fg_y + fg_h), (W, fg_y + fg_h)], fill=(56, 189, 248), width=3)
        return canvas

    def load_vclip_frames(ffmpeg_exe, vpath, max_frames=160):
        # High-retention Reels framing:
        # If the video is 16:9 widescreen, preserve 100% of visual action by placing it in the
        # optical center over an ambient blurred and dimmed 9:16 background (0% cropped content).
        # If the input video is already native vertical (w < h), use full-bleed vertical scaling.
        is_vert = _probe_is_vertical(ffmpeg_exe, vpath)
        if is_vert:
            vf = f"scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},fps={FPS}"
        else:
            vf = (
                f"split=2[in1][in2];"
                f"[in1]scale={W}:{H}:force_original_aspect_ratio=increase,crop={W}:{H},boxblur=24:5,eq=brightness=-0.14[bg];"
                f"[in2]scale={W}:-1[fg];"
                f"[bg][fg]overlay=0:({H}-h)/2,fps={FPS}"
            )
        cmd_v = [
            ffmpeg_exe, "-i", vpath,
            "-vf", vf,
            "-frames:v", str(max_frames),
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ]
        res_v = subprocess.run(cmd_v, capture_output=True)
        if res_v.returncode != 0 or not res_v.stdout:
            return []
        fsize = W * H * 3
        n = min(max_frames, len(res_v.stdout) // fsize)
        return [Image.frombytes("RGB", (W, H), res_v.stdout[i * fsize : (i + 1) * fsize]) for i in range(n)]

    ffmpeg_bin_pre = shutil.which("ffmpeg")
    if not ffmpeg_bin_pre:
        import imageio_ffmpeg
        ffmpeg_bin_pre = imageio_ffmpeg.get_ffmpeg_exe()

    v_media = []
    vclip_cache = {}
    for item in scene_paths:
        if isinstance(item, dict):
            vp = item.get("video", "")
            ip = item.get("image", "")
            if vp and os.path.exists(vp):
                if vp not in vclip_cache:
                    vclip_cache[vp] = load_vclip_frames(ffmpeg_bin_pre, vp)
                vf = vclip_cache[vp]
            else:
                vf = []
            if vf:
                v_media.append({"type": "video", "frames": vf})
            elif ip and os.path.exists(ip):
                v_media.append({"type": "image", "img": load_vscene(ip)})
        elif isinstance(item, str) and os.path.exists(item):
            v_media.append({"type": "image", "img": load_vscene(item)})

    if not v_media:
        fallback_im = Image.new("RGB", (W, H), (15, 23, 42))
        v_media.append({"type": "image", "img": fallback_im})

    motions = ["zoom_in", "pan_right", "zoom_out", "pan_left", "drama_push", "zoom_in"]

    def cam_frame(img_hi, motion, prog):
        bw, bh = img_hi.size
        if bw == W and bh == H:
            # Already formatted 9:16 canvas with centered 16:9 content - keep rock-steady
            return img_hi
        e = 0.5 - 0.5 * math.cos(math.pi * prog)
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
        # PRIORITY 1: Repository bundled dual-script fonts (Latin + Tamil full coverage)
        os.path.join(HERE, "assets", "fonts", "NirmalaB.ttf"),
        os.path.join(HERE, "assets", "fonts", "HindMadurai-Bold.ttf"),
        os.path.join(HERE, "assets", "fonts", "MuktaMalar-Bold.ttf"),
        os.path.join(ROOT, "output", "assets", "fonts", "NirmalaB.ttf"),
        os.path.join(ROOT, "output", "assets", "fonts", "HindMadurai-Bold.ttf"),
        os.path.join(ROOT, "output", "assets", "fonts", "MuktaMalar-Bold.ttf"),
        # System fonts
        r"C:\Windows\Fonts\NirmalaB.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansTamilUI-Bold.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansTamil-Bold.otf",
        r"C:\Windows\Fonts\ariblk.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ]
    ui_fonts = [
        os.path.join(HERE, "assets", "fonts", "NirmalaB.ttf"),
        os.path.join(HERE, "assets", "fonts", "HindMadurai-Bold.ttf"),
        os.path.join(HERE, "assets", "fonts", "MuktaMalar-Bold.ttf"),
        os.path.join(ROOT, "output", "assets", "fonts", "NirmalaB.ttf"),
        os.path.join(ROOT, "output", "assets", "fonts", "HindMadurai-Bold.ttf"),
        r"C:\Windows\Fonts\NirmalaB.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansTamilUI-Bold.ttf",
        r"C:\Windows\Fonts\segoeuib.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf",
    ]
    f_ch = _load_ttf(ui_fonts, 32)
    f_cta = _load_ttf(ui_fonts, 32)

    # Professional Broadcast Transition Whoosh SFX
    try:
        from sfx_generator import ensure_sfx_assets
        sfx_dict = ensure_sfx_assets()
        whoosh_path = sfx_dict.get("whoosh", "")
    except Exception:
        whoosh_path = ""

    escaped_ass = reel_ass.replace("\\", "/").replace(":", "\\:")
    cmd = [
        ffmpeg_bin, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{W}x{H}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-",
        "-i", reel_mp3,
    ]
    af_parts = ["[1:a]volume=1.0[vce]"]
    af_labels = ["[vce]"]
    next_a = 2

    if whoosh_path and os.path.exists(whoosh_path):
        cmd.extend(["-i", whoosh_path])
        af_parts.append(f"[{next_a}:a]adelay=100|100,volume=0.28[sfx]")
        af_labels.append("[sfx]")
        next_a += 1

    if music_path and os.path.exists(music_path):
        cmd.extend(["-stream_loop", "-1", "-i", music_path])
        af_parts.append(f"[{next_a}:a]volume=0.10[mus]")
        af_labels.append("[mus]")
        next_a += 1

    if len(af_labels) > 1:
        af_mix = f"{''.join(af_labels)}amix=inputs={len(af_labels)}:duration=first:dropout_transition=2[aout]"
        af_complex = ";".join(af_parts) + ";" + af_mix
    else:
        af_complex = af_parts[0] + ";[vce]anull[aout]"

    filter_complex = f"[0:v]ass='{escaped_ass}'[vout];{af_complex}"

    cmd.extend([
        "-filter_complex", filter_complex,
        "-map", "[vout]", "-map", "[aout]",
        "-t", f"{total_dur:.2f}",
        "-c:v", "libx264", "-preset", "veryfast", "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        out_mp4,
    ])
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    def v_frame(media, motion, prog, el_sec):
        if media["type"] == "video":
            frames = media["frames"]
            n = len(frames)
            if n == 1:
                return frames[0]
            # Smooth continuous ping-pong (forward <-> backward) with sinusoidal turnaround & sub-frame blend
            cyc = 2.0 * (n - 1)
            phase = ((el_sec * FPS * 0.85) % cyc) / cyc
            exact_pos = (n - 1) * 0.5 * (1.0 - math.cos(2.0 * math.pi * phase))
            idx0 = min(n - 1, max(0, int(exact_pos)))
            idx1 = min(n - 1, idx0 + 1)
            frac = exact_pos - idx0
            if frac > 0.02 and idx1 != idx0:
                return Image.blend(frames[idx0], frames[idx1], frac)
            return frames[idx0]
        return cam_frame(media["img"], motion, prog)

    # Load 3.0s Vertical Studio Host opener: prefer rendered MuseTalk reel_hook.mp4 when available
    lipsync_reel_hook = os.path.join(OUT_DIR, "lipsync_clips", "reel_hook.mp4")
    reel_hook_is_lipsync = os.path.exists(lipsync_reel_hook)
    unmasked_matte = os.path.join(HERE, "assets", "studio_host", "unmasked_host_studio_cam2_matte_1080p.mp4")
    host_reel_mp4 = lipsync_reel_hook if reel_hook_is_lipsync else os.path.join(HERE, "assets", "studio_host", "masked_host_studio_1080p.mp4")
    host_reel_m1 = unmasked_matte if (reel_hook_is_lipsync and os.path.exists(unmasked_matte)) else os.path.join(HERE, "assets", "studio_host", "masked_host_studio_matte_1080p.mp4")
    host_reel_cam2_mp4 = "" if reel_hook_is_lipsync else os.path.join(HERE, "assets", "studio_host", "masked_host_studio_cam2_1080p.mp4")
    host_reel_m2 = "" if reel_hook_is_lipsync else os.path.join(HERE, "assets", "studio_host", "masked_host_studio_cam2_matte_1080p.mp4")
    host_hook_frames, host_hook_m1 = [], []
    host_hook_cam2_frames, host_hook_m2 = [], []
    max_hook_f = 90 if reel_hook_is_lipsync else 60
    crop_h = int(round((H * 0.78) / 2.0)) * 2
    pad_y = int(round((H * 0.11) / 2.0)) * 2
    vf_host = f"scale=-1:{crop_h},crop={W}:{crop_h}:(iw-{W})*0.50:0,pad={W}:{H}:0:{pad_y}:color=#080E18,fps={FPS}" if reel_hook_is_lipsync else f"crop=iw:ih-168:0:84,scale=-1:{crop_h},crop={W}:{crop_h}:(iw-{W})*0.50:0,pad={W}:{H}:0:{pad_y}:color=#080E18,fps={FPS}"
    fsize_h = W * H * 3
    fsize_m = W * H
    for h_mp4, m_mp4, target_list, target_m in (
        (host_reel_mp4, host_reel_m1, host_hook_frames, host_hook_m1),
        (host_reel_cam2_mp4, host_reel_m2, host_hook_cam2_frames, host_hook_m2),
    ):
        if h_mp4 and os.path.exists(h_mp4):
            res_h = subprocess.run(
                [ffmpeg_bin_pre, "-hide_banner", "-loglevel", "error", "-i", h_mp4, "-vf", vf_host, "-frames:v", str(max_hook_f), "-f", "rawvideo", "-pix_fmt", "rgb24", "-"],
                capture_output=True,
            )
            if res_h.returncode == 0 and len(res_h.stdout) >= fsize_h:
                nh = len(res_h.stdout) // fsize_h
                target_list.extend([Image.frombytes("RGB", (W, H), res_h.stdout[i * fsize_h : (i + 1) * fsize_h]) for i in range(nh)])
        if m_mp4 and os.path.exists(m_mp4):
            res_m = subprocess.run(
                [ffmpeg_bin_pre, "-hide_banner", "-loglevel", "error", "-i", m_mp4, "-vf", vf_host, "-frames:v", str(max_hook_f), "-f", "rawvideo", "-pix_fmt", "gray", "-"],
                capture_output=True,
            )
            if res_m.returncode == 0 and len(res_m.stdout) >= fsize_m:
                nm = len(res_m.stdout) // fsize_m
                target_m.extend([Image.frombytes("L", (W, H), res_m.stdout[i * fsize_m : (i + 1) * fsize_m]) for i in range(nm)])

    n_frames = max(1, int(total_dur * FPS))
    hook_dur = 3.0 if (host_hook_frames and total_dur >= 9.0) else 0.0
    n_sc = max(1, len(v_media))
    body_dur = max(1.0, total_dur - hook_dur)
    sc_dur = body_dur / n_sc
    reel_hook_stat = (left_txt.strip() or "ALERT").upper()[:14]
    from infographic_canvas import load_canvas_font
    f_big_hook = load_canvas_font(120, bold=True)
    last_hook_frame = None
    for f_idx in range(n_frames):
        t = f_idx / FPS
        if t < hook_dur:
            use_c2 = (not reel_hook_is_lipsync and t >= hook_dur * 0.5 and bool(host_hook_cam2_frames))
            active_hook = host_hook_cam2_frames if use_c2 else host_hook_frames
            active_m = host_hook_m2 if (use_c2 and host_hook_m2) else host_hook_m1
            nh = len(active_hook)
            if reel_hook_is_lipsync:
                hi = min(nh - 1, f_idx)
            else:
                cyc = 2 * (nh - 1) if nh > 1 else 1
                pos = f_idx % cyc
                hi = pos if pos < nh else (cyc - pos)
            fr = active_hook[hi]
            if active_m and t >= 0.25:
                nm = len(active_m)
                if reel_hook_is_lipsync:
                    m_cyc = 2 * (nm - 1) if nm > 1 else 1
                    m_pos = hi % m_cyc
                    m_idx = m_pos if m_pos < nm else (m_cyc - m_pos)
                else:
                    m_idx = min(hi, nm - 1)
                # 2-second visual shock stat layered behind Masked Man's head in 9:16 vertical space
                mid_ov = Image.new("RGBA", (W, H), (0, 0, 0, 0))
                md = ImageDraw.Draw(mid_ov)
                f_big = f_big_hook
                bw_s = md.textbbox((0, 0), reel_hook_stat, font=f_big)
                sx = (W - (bw_s[2] - bw_s[0])) // 2
                sy = int(H * 0.085)
                for dp in range(8, 0, -2):
                    md.text((sx + dp, sy + dp), reel_hook_stat, font=f_big, fill=(10, 12, 20, 195))
                md.text((sx, sy), reel_hook_stat, font=f_big, fill=(239, 68, 68, 245))
                mid_rgb = Image.alpha_composite(fr.convert("RGBA"), mid_ov).convert("RGB")
                fr = Image.composite(fr, mid_rgb, active_m[m_idx])
            last_hook_frame = fr
        else:
            bt = t - hook_dur
            s_idx = min(n_sc - 1, int(bt / sc_dur))
            el = bt - s_idx * sc_dur
            prog = min(1.0, max(0.0, el / sc_dur))
            fr = v_frame(v_media[s_idx], motions[s_idx % len(motions)], prog, el)
            if s_idx == 0 and hook_dur > 0 and el < 0.30 and last_hook_frame is not None:
                fr = Image.blend(last_hook_frame, fr, el / 0.30)
            elif s_idx > 0 and el < 0.35:
                prev = v_frame(v_media[s_idx - 1], motions[(s_idx - 1) % len(motions)], 1.0, sc_dur)
                fr = Image.blend(prev, fr, el / 0.35)
        rgba = Image.alpha_composite(fr.convert("RGBA"), ov).convert("RGB")
        d = ImageDraw.Draw(rgba)
        bw = int(W * min(1.0, t / max(0.1, total_dur)))
        d.rectangle([0, 0, W, 6], fill=(15, 23, 42))
        d.rectangle([0, 0, bw, 6], fill=(251, 191, 36))
        try:
            proc.stdin.write(rgba.tobytes())
        except (BrokenPipeError, OSError):
            break
    try:
        proc.stdin.close()
    except Exception:
        pass
    if proc.wait() != 0 and not os.path.exists(out_mp4):
        raise RuntimeError("ffmpeg reel render failed")

    for tmpf in (reel_raw, reel_ass):
        if os.path.exists(tmpf):
            os.remove(tmpf)
    return total_dur


def _detect_silence_midpoints(audio_path: str, ffmpeg_bin: str = "") -> list:
    """Run ffmpeg silencedetect once over audio_path and return sorted pause midpoints (sec)."""
    if not audio_path or not os.path.exists(audio_path):
        return []
    if not ffmpeg_bin:
        ffmpeg_bin = shutil.which("ffmpeg")
        if not ffmpeg_bin:
            try:
                import imageio_ffmpeg
                ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()
            except Exception:
                return []
    try:
        res = subprocess.run(
            [
                ffmpeg_bin, "-hide_banner", "-i", audio_path,
                "-af", "silencedetect=noise=-35dB:d=0.18",
                "-f", "null", "-",
            ],
            capture_output=True, text=True, encoding="utf-8", errors="replace", timeout=90,
        )
        starts = []
        midpoints = []
        for line in res.stderr.splitlines():
            ms = re.search(r"silence_start:\s*([0-9]+(?:\.[0-9]+)?)", line)
            if ms:
                starts.append(float(ms.group(1)))
                continue
            me = re.search(r"silence_end:\s*([0-9]+(?:\.[0-9]+)?)", line)
            if me and starts:
                s_t = starts.pop(0)
                e_t = float(me.group(1))
                midpoints.append((s_t + e_t) / 2.0)
        return sorted(midpoints)
    except Exception as e:
        print(f"Note: silencedetect skipped ({e})")
        return []


def _format_ass_clock(sec: float) -> str:
    sec = max(0.0, float(sec))
    h = int(sec // 3600)
    m = int((sec % 3600) // 60)
    s = sec % 60
    return f"{h:01d}:{m:02d}:{s:05.2f}"


def _spoken_tamil_prosody_weight(word: str) -> float:
    """Fallback mora syllable weight accounting for Tamil numbers, acronyms, and English words."""
    long_vowels = set("ஆஈஊஏஐஓஔ")
    long_signs = set("ாீூேைோௌ")
    clean = word.strip(".,!?;:\"'()[]")
    if not clean:
        return 1.0

    def _num_w(ns: str) -> float:
        ns = ns.replace(",", "")
        if "." in ns:
            return sum(_num_w(p) for p in ns.split(".") if p) + 3.5
        if not ns.isdigit():
            return len(ns) * 2.5
        val = int(ns)
        if val == 0:
            return 4.5
        w = 0.0
        if val >= 1000:
            w += 4.5 if (val // 1000) == 1 else 8.5
            val %= 1000
            if val == 0:
                return w
        if val >= 100:
            w += 4.5 if (val // 100) == 1 else 7.5
            val %= 100
            if val == 0:
                return w
        if val >= 20:
            w += 6.5 + (4.5 if (val % 10) else 0.0)
        elif val >= 10:
            w += 5.5
        elif val > 0:
            w += 4.5
        return w

    m_num = re.match(r"^(\d+(?:[.,]\d+)*)(.*)$", clean)
    if m_num:
        nw = _num_w(m_num.group(1))
        if m_num.group(2):
            nw += _spoken_tamil_prosody_weight(m_num.group(2))
        return nw

    if clean.isupper() and clean.isalpha() and len(clean) <= 7:
        return max(4.0, len(clean) * 3.8)

    if all(ord(c) < 128 for c in clean):
        syls = max(1, len(re.findall(r"[aeiouyAEIOUY]+", clean)))
        return max(3.2, syls * 3.6 + 0.8)

    weight = 0.0
    for ch in clean:
        if ch in long_vowels or ch in long_signs:
            weight += 2.0
        elif ch == "்":
            weight += 0.3
        else:
            weight += 1.0
    return max(1.5, weight)


def _load_tts_chunks_or_default(script_text: str, total_dur: float, chunks_json: str = "") -> list:
    tts_chunks = []
    if chunks_json and os.path.exists(chunks_json):
        try:
            with open(chunks_json, "r", encoding="utf-8") as cf:
                loaded = json.load(cf)
            if isinstance(loaded, list):
                for item in loaded:
                    txt = (item.get("text") or "").strip()
                    st = float(item.get("start", 0.0))
                    du = float(item.get("dur", 0.0))
                    if txt and du > 0.05:
                        tts_chunks.append({"text": txt, "start": st, "dur": du})
        except Exception as e:
            print(f"Note: could not read chunks_json ({e}); using single-chunk fallback")
    if not tts_chunks:
        tts_chunks = [{"text": script_text.strip(), "start": 0.0, "dur": max(0.5, float(total_dur))}]
    return tts_chunks


def _aligned_words_to_ass_dialogues(
    aligned_words: list,
    style_name: str = "YouTubeSub",
    max_words_per_group: int = 5,
    max_chars_per_group: int = 48,
    lead_in_sec: float = 0.05,
    min_words_per_group: int = 3,
    min_group_sec: float = 0.9,
) -> list:
    """Convert acoustic (start_sec, end_sec, word) tuples into pause-aware ASS word-pop events."""
    if not aligned_words:
        return []

    cleaned_words = []
    for st, en, w in aligned_words:
        cw = re.sub(r'["“”\'‘’]', "", str(w or "")).strip()
        if cw:
            cleaned_words.append((st, en, cw))
    if not cleaned_words:
        return []

    groups = []
    cur = []
    cur_chars = 0
    PAUSE_SPLIT_SEC = 0.32
    HARD_PAUSE_SEC = 0.65

    for st, en, w in cleaned_words:
        if not cur:
            cur = [(st, en, w)]
            cur_chars = len(w)
            continue

        prev_st, prev_en, prev_w = cur[-1]
        gap = st - prev_en
        ends_punct = bool(
            prev_w.endswith((".", "!", "?", "।", ",", ";", ":"))
            and not re.search(r"\d\.$", prev_w)
        )
        too_many_words = len(cur) >= max_words_per_group
        too_wide = len(cur) >= 2 and (cur_chars + 1 + len(w)) > max_chars_per_group

        if gap >= HARD_PAUSE_SEC or too_many_words or too_wide or ((gap >= PAUSE_SPLIT_SEC or ends_punct) and len(cur) >= min_words_per_group):
            groups.append(cur)
            cur = [(st, en, w)]
            cur_chars = len(w)
        else:
            cur.append((st, en, w))
            cur_chars += 1 + len(w)

    if cur:
        groups.append(cur)

    # Fold any tiny 1-2 word or <0.9s trailing/orphan group into its neighbor when gap <= 0.65s
    merged = []
    for grp in groups:
        grp_dur = grp[-1][1] - grp[0][0]
        if merged and (len(grp) < min_words_per_group or grp_dur < min_group_sec):
            prev = merged[-1]
            gap = grp[0][0] - prev[-1][1]
            comb_chars = sum(len(x[2]) for x in prev) + sum(len(x[2]) for x in grp) + len(prev) + len(grp) - 1
            if gap <= HARD_PAUSE_SEC and len(prev) + len(grp) <= max_words_per_group + 1 and comb_chars <= max_chars_per_group + 12:
                merged[-1] = prev + grp
                continue
        merged.append(grp)
    groups = merged

    dialogue_lines = []
    last_emitted_end = 0.0

    for gi, grp in enumerate(groups):
        next_grp_first_on = (
            max(0.0, groups[gi + 1][0][0] - lead_in_sec)
            if gi + 1 < len(groups)
            else (grp[-1][1] + 0.18)
        )
        c_words = [item[2] for item in grp]
        for i, (st, en, _) in enumerate(grp):
            w_start = max(last_emitted_end, max(0.0, st - lead_in_sec))
            if i + 1 < len(grp):
                w_end = max(w_start + 0.04, grp[i + 1][0] - lead_in_sec)
            else:
                # Linger up to 140ms after last syllable, but never bleed across a silence into next phrase
                w_end = min(next_grp_first_on, en + 0.14)
                if w_end <= w_start + 0.04:
                    w_end = min(next_grp_first_on, w_start + 0.06) if next_grp_first_on > w_start + 0.04 else (w_start + 0.06)

            parts = []
            for j, tok in enumerate(c_words):
                if j == i:
                    parts.append(f"{{\\c&H0000E6FF&\\fscx108\\fscy108}}{tok}{{\\c&H00FFFFFF&\\fscx100\\fscy100}}")
                else:
                    parts.append(f"{{\\c&H00FFFFFF&}}{tok}")
            dialogue_lines.append(
                f"Dialogue: 0,{_format_ass_clock(w_start)},{_format_ass_clock(w_end)},{style_name},,0,0,0,,{' '.join(parts)}"
            )
            last_emitted_end = w_end

    return dialogue_lines


def _fallback_prosody_ass_dialogues(
    tts_chunks: list,
    style_name: str = "YouTubeSub",
    max_words_small: int = 3,
    max_words_large: int = 4,
    audio_path: str = "",
    ffmpeg_bin: str = "",
) -> list:
    """Decimal-safe, number-aware prosody fallback used only if ONNX forced aligner is unavailable."""
    LEAD_IN_SEC = 0.09
    silence_mids = _detect_silence_midpoints(audio_path, ffmpeg_bin) if audio_path else []
    dialogue_lines = []

    for chunk in tts_chunks:
        c_text = chunk["text"]
        c_start = chunk["start"]
        c_dur = chunk["dur"]
        c_end = c_start + c_dur

        # Decimal-safe sentence split: never split '5.1' on '.'
        raw_sentences = [
            s.strip()
            for s in re.split(r"(?:(?<!\d)\.(?!\d)|[!?।\n])+\s*", c_text)
            if s.strip()
        ]
        if not raw_sentences:
            raw_sentences = [c_text]

        valid_sentences = []
        s_weights = []
        for stxt in raw_sentences:
            sw = stxt.split()
            if sw:
                valid_sentences.append(stxt)
                s_weights.append(sum(_spoken_tamil_prosody_weight(w) for w in sw))
        if not valid_sentences:
            continue

        c_tot_w = sum(s_weights) or 1.0
        n_sent = len(valid_sentences)
        boundaries = [c_start]
        chunk_silences = [sm for sm in silence_mids if (c_start + 0.25) < sm < (c_end - 0.25)]
        used_silences = set()
        cum_w = 0.0
        MIN_SENT_DUR = 0.30
        SNAP_TOL = 0.85

        for idx in range(n_sent - 1):
            cum_w += s_weights[idx]
            exp_t = c_start + c_dur * (cum_w / c_tot_w)
            min_allowed = boundaries[-1] + MIN_SENT_DUR
            max_allowed = c_end - MIN_SENT_DUR * (n_sent - 1 - idx)
            if min_allowed >= max_allowed:
                boundaries.append(min(c_end, max(boundaries[-1], exp_t)))
                continue
            best_sm = None
            best_dist = SNAP_TOL + 1.0
            for si, sm in enumerate(chunk_silences):
                if si not in used_silences and min_allowed <= sm <= max_allowed:
                    dist = abs(sm - exp_t)
                    if dist <= SNAP_TOL and dist < best_dist:
                        best_dist = dist
                        best_sm = (si, sm)
            if best_sm is not None:
                used_silences.add(best_sm[0])
                boundaries.append(best_sm[1])
            else:
                boundaries.append(max(min_allowed, min(max_allowed, exp_t)))
        boundaries.append(c_end)

        for idx, stxt in enumerate(valid_sentences):
            s_start = boundaries[idx]
            s_end = boundaries[idx + 1]
            s_dur = max(0.10, s_end - s_start)
            raw_words = stxt.split()
            weights = [_spoken_tamil_prosody_weight(w) for w in raw_words]
            total_w = sum(weights) or 1.0
            w_durations = [(w / total_w) * s_dur for w in weights]

            chunk_size = max_words_small if len(raw_words) <= 6 else max_words_large
            w_groups = [raw_words[i : i + chunk_size] for i in range(0, len(raw_words), chunk_size)]
            d_groups = [w_durations[i : i + chunk_size] for i in range(0, len(raw_words), chunk_size)]

            cur_t = s_start
            for c_words, c_durs in zip(w_groups, d_groups):
                for i, (word, wd) in enumerate(zip(c_words, c_durs)):
                    w_start = max(c_start, cur_t - LEAD_IN_SEC)
                    w_end = min(c_end, cur_t + wd - LEAD_IN_SEC)
                    if w_end <= w_start:
                        w_end = min(c_end, w_start + 0.04)
                    parts = []
                    for j, w in enumerate(c_words):
                        if j == i:
                            parts.append(f"{{\\c&H0000E6FF&\\fscx108\\fscy108}}{w}{{\\c&H00FFFFFF&\\fscx100\\fscy100}}")
                        else:
                            parts.append(f"{{\\c&H00FFFFFF&}}{w}")
                    dialogue_lines.append(
                        f"Dialogue: 0,{_format_ass_clock(w_start)},{_format_ass_clock(w_end)},{style_name},,0,0,0,,{' '.join(parts)}"
                    )
                    cur_t += wd

    return dialogue_lines


def _refine_cue_times_from_aligned_words(
    aligned_words: list,
    total_dur: float,
    fallback_intro: float,
    fallback_mid: float,
) -> tuple:
    """Find exact spoken timestamps for intro subscribe bumper (~00:52) and mid subscribe pill."""
    if not aligned_words:
        return fallback_intro, fallback_mid

    intro_t = -1.0
    mid_t = -1.0
    n = len(aligned_words)

    for i, (st, _, w) in enumerate(aligned_words):
        win_txt = " ".join(aligned_words[j][2] for j in range(i, min(n, i + 4)))
        win_low = win_txt.lower()

        if intro_t < 0 and st < 95.0:
            if (
                "பார்த்துக்கொண்டிருப்பது" in w
                or ("one" in w.lower() and "one techie" in win_low)
                or (st > 15.0 and ("சப்ஸ்கிரைப்" in w or "subscribe" in w.lower()))
            ):
                # Start bumper right on 'நீங்கள் பார்த்துக்கொண்டிருப்பது...' (1 word before if 'நீங்கள்')
                intro_t = aligned_words[i - 1][0] if (i > 0 and "நீங்கள்" in aligned_words[i - 1][2]) else st

        if mid_t < 0 and (total_dur * 0.20) <= st <= (total_dur * 0.85):
            if (
                "பயனுள்ளதாக" in w
                or "வினாடிகள்" in w
                or "சப்ஸ்கிரைப்" in w
                or "subscribe" in w.lower()
            ):
                mid_t = max(0.0, st - 1.0)

    return (
        intro_t if intro_t >= 0 else fallback_intro,
        mid_t if mid_t >= 0 else fallback_mid,
    )


_REMBG_SESSION = None


def _get_rembg_session():
    global _REMBG_SESSION
    if _REMBG_SESSION is None:
        from rembg import new_session
        _REMBG_SESSION = new_session("u2netp")
    return _REMBG_SESSION


_BUILDING_BLOCKLIST = (
    "home office", "parliament", "ministry", "department", "building",
    "palace", "headquarters", "embassy", "court", "house of", "capitol",
)
_ENGLISH_STOP_CUTOUTS = {
    "the", "one", "techie", "tamil", "and", "for", "with", "from", "that", "this",
    "but", "are", "was", "were", "have", "has", "had", "not", "you", "your", "all",
    "new", "old", "big", "full", "part", "act", "rule", "rules", "plan", "step",
    "link", "video", "channel", "subscribe", "comment", "like", "share", "update",
    "updates", "news", "alert", "fact", "myth", "true", "false", "yes", "no",
    "jan", "january", "feb", "february", "mar", "march", "apr", "april", "may",
    "jun", "june", "jul", "july", "aug", "august", "sep", "september", "oct",
    "october", "nov", "november", "dec", "december", "year", "years", "month",
    "months", "day", "days", "week", "weeks", "percent", "billion", "million",
    "pound", "pounds", "dollar", "dollars", "route", "model", "system", "market",
    "price", "cap", "bill", "bills", "cost", "rate", "data", "report", "source",
    "official", "verify", "check", "warning", "so", "or", "in", "on", "at", "to",
    "of", "is", "it", "be", "as", "by", "an", "if", "we", "he", "she", "they",
    "hello", "hi", "welcome", "please", "thank", "thanks", "today", "now", "here",
    "first", "second", "third", "final", "good", "bad", "high", "low", "top",
    "shock", "shocking", "major", "change", "changes", "impact", "crisis", "risk",
}
_RESOLVED_CUTOUT_MEMO = {}


_PERSON_BIO_HINTS = (
    "born ", "politician", "minister", "secretary of state", "member of parliament",
    "president", "prime minister", "senator", "chief executive", "ceo", "founder",
    "businessperson", "businessman", "businesswoman", "entrepreneur", "actor",
    "actress", "journalist", "author", "lawyer", "economist", "scientist",
    "official", "diplomat", "governor", "mayor", "chancellor",
)
_NON_PERSON_HINTS = (
    "is a flag", "coat of arms", "emblem", "logo", "company", "corporation",
    "organization", "organisation", "software", "application", "building",
    "palace", "ministry of", "government department", "acronym", "may refer to",
    "residence", "housing", "estate",
)


def _fetch_wikimedia_broll_photo(query: str, out_path: str) -> str:
    """Fetch a real landscape documentary photo (>=800px wide) from Wikimedia Commons for Ken Burns B-roll."""
    q = str(query or "").strip()
    if not q:
        return ""
    if os.path.exists(out_path) and os.path.getsize(out_path) > 5000:
        return out_path
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    try:
        import urllib.parse
        import urllib.request
        headers = {"User-Agent": "TheOneTechieTamil/1.0"}
        api_url = (
            "https://commons.wikimedia.org/w/api.php?action=query&format=json"
            "&generator=search&gsrnamespace=6&gsrlimit=8"
            f"&gsrsearch={urllib.parse.quote(q)}"
            "&prop=imageinfo&iiprop=url|size|mime&iiurlwidth=1600"
        )
        req = urllib.request.Request(api_url, headers=headers)
        with urllib.request.urlopen(req, timeout=8) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        pages = (data.get("query") or {}).get("pages") or {}
        best_url = ""
        for p in pages.values():
            ii = (p.get("imageinfo") or [{}])[0]
            mime = str(ii.get("mime") or "").lower()
            w_px = int(ii.get("width") or 0)
            h_px = int(ii.get("height") or 0)
            url = str(ii.get("thumburl") or ii.get("url") or "")
            if not url or mime not in ("image/jpeg", "image/png"):
                continue
            if w_px >= 800 and w_px > h_px:
                best_url = url
                break
        if not best_url:
            return ""
        req_img = urllib.request.Request(best_url, headers=headers)
        with urllib.request.urlopen(req_img, timeout=10) as r_img:
            raw = r_img.read()
        im = Image.open(io.BytesIO(raw)).convert("RGB")
        im.save(out_path, "JPEG", quality=92, optimize=True)
        return out_path
    except Exception as e:
        print(f"Note: Wikimedia B-roll lookup failed for '{q}': {e}")
        return ""


def _resolve_entity_cutout(slug: str, wiki_query: str, kind: str = "person") -> str:
    """Dynamically fetch a verified human portrait PNG cutout from Wikipedia + rembg (never logos/flags/buildings)."""
    if kind != "person":
        return ""
    q_low = str(wiki_query or "").lower()
    if any(b in q_low for b in _BUILDING_BLOCKLIST):
        return ""
    if slug in _RESOLVED_CUTOUT_MEMO:
        return _RESOLVED_CUTOUT_MEMO[slug]
    cutouts_dir = os.path.join(OUT_DIR, "cutouts")
    os.makedirs(cutouts_dir, exist_ok=True)
    out_png = os.path.join(cutouts_dir, f"{slug}.png")
    if os.path.exists(out_png):
        _RESOLVED_CUTOUT_MEMO[slug] = out_png
        return out_png
    try:
        import urllib.request
        import urllib.parse
        headers = {"User-Agent": "TheOneTechieTamil/1.0"}
        api_url = (
            "https://en.wikipedia.org/w/api.php?action=query&format=json&redirects=1"
            f"&prop=pageimages|extracts&exintro=1&explaintext=1&pithumbsize=700&titles={urllib.parse.quote(wiki_query)}"
        )
        req = urllib.request.Request(api_url, headers=headers)
        with urllib.request.urlopen(req, timeout=6) as resp:
            data = json.loads(resp.read().decode("utf-8", errors="ignore"))
        pages = (data.get("query") or {}).get("pages") or {}
        img_url = ""
        for p in pages.values():
            if int(p.get("pageid", -1)) < 0:
                continue
            ext = str(p.get("extract") or "").lower()[:600]
            if not ext or any(bad in ext for bad in _NON_PERSON_HINTS):
                continue
            # Require explicit biographical birth indicator so office titles (e.g. 'Home Secretary' crown) are never matched
            if "born " not in ext and "(born" not in ext:
                continue
            if not any(good in ext for good in _PERSON_BIO_HINTS):
                continue
            th = p.get("thumbnail") or {}
            src = th.get("source", "")
            if src and not src.lower().endswith(".svg") and "flag" not in src.lower() and "logo" not in src.lower():
                img_url = src
                break

        if not img_url:
            _RESOLVED_CUTOUT_MEMO[slug] = ""
            return ""
        req_img = urllib.request.Request(img_url, headers=headers)
        with urllib.request.urlopen(req_img, timeout=7) as r_img:
            raw_bytes = r_img.read()
        from rembg import remove as rembg_remove
        cut_bytes = rembg_remove(raw_bytes, session=_get_rembg_session())
        im = Image.open(io.BytesIO(cut_bytes)).convert("RGBA")
        im.save(out_png)
        _RESOLVED_CUTOUT_MEMO[slug] = out_png
        return out_png
    except Exception:
        _RESOLVED_CUTOUT_MEMO[slug] = ""
        return ""


def _extract_english_phrase_candidates(aligned_words: list, speech_delay: float) -> list:
    """Extract only multi-word capitalized person names (e.g. Shabana Mahmood, Donald Trump) from aligned_words."""
    candidates = []
    n = len(aligned_words)
    i = 0
    while i < n:
        st, _en, w_raw = aligned_words[i]
        m = re.match(r"^([A-Z][a-z]{2,})$", str(w_raw or "").strip(".,!?;:-'\""))
        if not m or m.group(1).lower() in _ENGLISH_STOP_CUTOUTS:
            i += 1
            continue
        tok1 = m.group(1)
        if i + 1 < n:
            m2 = re.match(r"^([A-Z][a-z]{2,})", str(aligned_words[i + 1][2] or "").strip(".,!?;:-'\""))
            if m2 and m2.group(1).lower() not in _ENGLISH_STOP_CUTOUTS:
                phrase = f"{tok1} {m2.group(1)}"
                candidates.append((float(st) + float(speech_delay), phrase))
                i += 2
                continue
        i += 1
    return candidates


def _attach_keyword_cutouts_to_scenes(
    scene_entries: list,
    aligned_words: list,
    speech_delay: float,
    total_dur: float,
    cutout_entities: list = None,
) -> int:
    """Dynamically match script-specific cutout_entities AND spoken English entities against aligned_words."""
    if not aligned_words or not scene_entries:
        return 0

    rules = []
    for ent_cfg in (cutout_entities or []):
        if not isinstance(ent_cfg, dict):
            continue
        kw_ta = str(ent_cfg.get("keyword_ta") or "").strip().lower()
        query = str(ent_cfg.get("query") or "").strip()
        kind = str(ent_cfg.get("kind") or "person").strip().lower()
        if "person" in kind:
            kind = "person"
        elif "logo" in kind:
            kind = "logo"
        if not query or not kw_ta:
            continue
        slug = re.sub(r"[^a-z0-9]+", "_", query.lower()).strip("_")[:36]
        if not slug:
            continue
        kws = [k for k in (kw_ta, query.lower().split()[0]) if len(k) >= 3]
        rules.append((slug, query, kind, kws))

    # Always prioritize real people (e.g. Shabana Mahmood) before company/institution logos
    rules.sort(key=lambda r: 0 if r[2] == "person" else 1)

    raw_triggers = []
    last_by_slug = {}
    if rules:
        for st, _en, word in aligned_words:
            w_low = str(word or "").strip().lower()
            if not w_low:
                continue
            t_abs = float(st) + float(speech_delay)
            for slug, query, kind, kws in rules:
                if any(kw in w_low for kw in kws):
                    if t_abs - last_by_slug.get(slug, -99.0) < 6.0:
                        break
                    c_path = _resolve_entity_cutout(slug, query, kind=kind)
                    if c_path and os.path.exists(c_path):
                        raw_triggers.append({"slug": slug, "path": c_path, "start": t_abs, "dur": 3.2})
                        last_by_slug[slug] = t_abs
                    break

    # Also auto-detect spoken English entities (e.g. WhatsApp, Ofgem, Student Visa, etc.) in any beat
    eng_candidates = _extract_english_phrase_candidates(aligned_words, speech_delay)

    attached = 0
    side_toggle = 0
    for idx, ent in enumerate(scene_entries):
        if ent.get("kind") not in ("host_studio", "documentary_card"):
            continue
        st = float(ent["start"])
        en = float(scene_entries[idx + 1]["start"]) if idx + 1 < len(scene_entries) else float(total_dur)
        if en - st < 1.2:
            continue
        if not isinstance(ent.get("host_graphic"), dict):
            ent["host_graphic"] = {"mode": "big_stat", "title": "", "sub": "", "color": [56, 189, 248]}
        hg = ent["host_graphic"]
        default_side = "right" if hg.get("mode") in ("big_stat", "key_bullets", "bar_compare") else ("left" if side_toggle % 2 == 0 else "right")
        beat_has_cutout = False
        for trig in raw_triggers:
            if st <= trig["start"] < en - 0.8:
                offset = max(0.0, trig["start"] - st)
                dur = min(trig["dur"], max(1.0, en - trig["start"]))
                hg.setdefault("cutouts", []).append({
                    "path": trig["path"],
                    "offset": round(offset, 2),
                    "dur": round(dur, 2),
                    "side": default_side,
                })
                side_toggle += 1
                attached += 1
                beat_has_cutout = True
                break

        if not beat_has_cutout:
            for t_abs, phrase in eng_candidates:
                if st <= t_abs < en - 0.8:
                    slug = re.sub(r"[^a-z0-9]+", "_", phrase.lower()).strip("_")[:36]
                    if not slug or (t_abs - last_by_slug.get(slug, -99.0) < 4.5):
                        continue
                    c_path = _resolve_entity_cutout(slug, phrase, kind="person")
                    if c_path and os.path.exists(c_path):
                        offset = max(0.0, t_abs - st)
                        dur = min(3.2, max(1.0, en - t_abs))
                        hg.setdefault("cutouts", []).append({
                            "path": c_path,
                            "offset": round(offset, 2),
                            "dur": round(dur, 2),
                            "side": default_side,
                        })
                        last_by_slug[slug] = t_abs
                        side_toggle += 1
                        attached += 1
                        break
    return attached


def _match_spoken_callout_and_beat(
    aligned_words: list,
    speech_delay: float,
    win_start: float,
    win_end: float,
    fact_callouts: list,
    host_beats: list,
    raw_scenes: list,
    default_idx: int,
    itv_tag: str,
) -> tuple:
    """Strict after-script sync: only match callout/beat/scene using words already spoken up to win_end (never future numbers)."""
    def_callout = str(fact_callouts[default_idx]) if default_idx < len(fact_callouts) else itv_tag
    def_beat = host_beats[default_idx] if (default_idx < len(host_beats) and isinstance(host_beats[default_idx], dict)) else {}
    def_stamp = raw_scenes[default_idx].get("stamp", itv_tag) if default_idx < len(raw_scenes) else itv_tag

    if not aligned_words or not fact_callouts:
        return def_callout, def_beat, def_stamp, default_idx

    # Strict causal window: only words spoken in [win_start - 1.5s, win_end] (no future lookahead!)
    sp_lo = max(0.0, win_start - speech_delay - 1.5)
    sp_hi = max(sp_lo + 0.5, win_end - speech_delay)
    spoken = " ".join(str(w or "") for st, _en, w in aligned_words if sp_lo <= float(st) <= sp_hi).lower()
    if not spoken.strip():
        return def_callout, def_beat, def_stamp, default_idx

    spoken_nums = set(re.findall(r"\d+", spoken.replace(",", "")))
    best_idx = default_idx
    best_score = -999

    for k, fc in enumerate(fact_callouts):
        b = host_beats[k] if (k < len(host_beats) and isinstance(host_beats[k], dict)) else {}
        st_lbl = raw_scenes[k].get("stamp", "") if k < len(raw_scenes) else ""
        cand_txt = f"{fc} {st_lbl} {b.get('before', '')} {b.get('after', '')} {b.get('fact', '')} {b.get('warning', '')}".lower()
        cand_nums = set(re.findall(r"\d+", cand_txt.replace(",", "")))

        score = 2 if k == default_idx else 0
        if spoken_nums and cand_nums:
            overlap_n = spoken_nums & cand_nums
            if overlap_n:
                score += 12 * len(overlap_n)
            else:
                # Strong penalty when candidate shows a specific number (e.g. 26%) that clashes with spoken numbers (e.g. 50271)
                score -= 8
        for tok in re.findall(r"[a-z]{3,}", cand_txt):
            if tok in spoken:
                score += 4
        if score > best_score:
            best_score = score
            best_idx = k

    # If best_score <= 2 (zero spoken word/number overlap, only default +2), avoid forcing an unrelated callout
    if best_score <= 2:
        safe_label = def_stamp.split("•")[-1].strip() if "•" in def_stamp else def_stamp
        if not safe_label or _TEMPLATE_STAMP_RE.search(safe_label):
            safe_label = itv_tag
        return safe_label, def_beat, def_stamp, default_idx

    matched_fc = str(fact_callouts[best_idx]) if best_idx < len(fact_callouts) else def_callout
    matched_beat = host_beats[best_idx] if (best_idx < len(host_beats) and isinstance(host_beats[best_idx], dict)) else def_beat
    matched_stamp = raw_scenes[best_idx].get("stamp", def_stamp) if best_idx < len(raw_scenes) else def_stamp
    return matched_fc, matched_beat, matched_stamp, best_idx


def _shift_ass_dialogue_lines(dialogue_lines: list, offset_sec: float) -> list:
    """Shift ASS Dialogue Start and End timestamps by +offset_sec (for pre-speech disclaimer video pause)."""
    if offset_sec <= 0.005:
        return dialogue_lines

    def _parse_ass_clock(ts: str) -> float:
        parts = ts.strip().split(":")
        return int(parts[0]) * 3600 + int(parts[1]) * 60 + float(parts[2])

    shifted = []
    for line in dialogue_lines:
        if line.startswith("Dialogue:"):
            fields = line.split(",", 9)
            if len(fields) == 10:
                fields[1] = _format_ass_clock(_parse_ass_clock(fields[1]) + offset_sec)
                fields[2] = _format_ass_clock(_parse_ass_clock(fields[2]) + offset_sec)
                shifted.append(",".join(fields))
                continue
        shifted.append(line)
    return shifted


def build_16_9_story_ass(
    script_text: str,
    total_dur: float,
    out_ass_path: str,
    channel_name: str = "THE ONE TECHIE TAMIL",
    chunks_json: str = "",
    audio_path: str = "",
    ffmpeg_bin: str = "",
    return_aligned_words: bool = False,
    speech_delay: float = 0.0,
):
    """Generate 16:9 widescreen animated word-pop ASS subtitles for full YouTube videos.

    Uses 20ms-resolution ONNX acoustic CTC forced alignment (`mms-300m-1130-forced-aligner-ONNX`
    + `uroman`) per TTS chunk so Tamil words, spoken numbers/years (2021, 89, 5.1), English
    phrases, and dramatic pauses lock tightly to Enceladus / Puck's voice from 0:00 to the end.
    """
    ass_font = "Nirmala UI" if sys.platform == "win32" else "Noto Sans Tamil UI"

    ass_header = f"""[Script Info]
ScriptType: v4.00+
PlayResX: 1920
PlayResY: 1080
WrapStyle: 2
ScaledBorderAndShadow: yes

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: YouTubeSub,{ass_font},54,&H00FFFFFF,&H0000E6FF,&H00080C16,&H90000000,-1,0,0,0,100,100,0,0,1,5.0,2.0,2,80,80,60,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
"""

    tts_chunks = _load_tts_chunks_or_default(script_text, total_dur, chunks_json)
    aligned_words = None
    if audio_path and os.path.exists(audio_path):
        try:
            from forced_aligner import align_chunks_to_words
            aligned_words = align_chunks_to_words(tts_chunks, audio_path, ffmpeg_bin)
        except Exception as e:
            print(f"Note: ONNX forced aligner unavailable ({e}); using prosody fallback.")

    if aligned_words:
        dialogue_lines = _aligned_words_to_ass_dialogues(
            aligned_words,
            style_name="YouTubeSub",
            max_words_per_group=6,
            max_chars_per_group=52,
            lead_in_sec=0.05,
            min_words_per_group=3,
            min_group_sec=0.9,
        )
    else:
        dialogue_lines = _fallback_prosody_ass_dialogues(
            tts_chunks,
            style_name="YouTubeSub",
            max_words_small=3,
            max_words_large=4,
            audio_path=audio_path,
            ffmpeg_bin=ffmpeg_bin,
        )

    if speech_delay > 0.005:
        dialogue_lines = _shift_ass_dialogue_lines(dialogue_lines, speech_delay)

    with open(out_ass_path, "w", encoding="utf-8") as f:
        f.write(ass_header + "\n".join(dialogue_lines) + "\n")

    if return_aligned_words:
        return out_ass_path, aligned_words
    return out_ass_path


STORY_BEATS = {
    "crime": ["THE CRIME", "THE INVESTIGATION", "THE EVIDENCE", "THE SUSPECT", "THE TRIAL", "THE VERDICT"],
    "policy": ["THE ANNOUNCEMENT", "THE RULE CHANGE", "THE IMPACT", "WHO IS AFFECTED", "BEHIND THE DECISION", "WHAT'S NEXT"],
    "tech": ["THE LAUNCH", "HOW IT WORKS", "THE NUMBERS", "WHO IT AFFECTS", "THE HIDDEN CATCH", "WHAT'S NEXT"],
    "finance": ["THE MOVE", "THE MONEY", "THE NUMBERS", "WINNERS & LOSERS", "BEHIND THE DEAL", "WHAT'S NEXT"],
    "geopolitics": ["THE FLASHPOINT", "THE BACKGROUND", "THE STAKES", "KEY PLAYERS", "THE FALLOUT", "WHAT'S NEXT"],
    "science": ["THE DISCOVERY", "HOW IT WORKS", "THE EVIDENCE", "THE IMPACT", "OPEN QUESTIONS", "WHAT'S NEXT"],
    "general": ["THE STORY", "THE TURNING POINT", "THE EVIDENCE", "WHO IS AFFECTED", "BEHIND THE SCENES", "THE OUTCOME"],
}

STORY_HEADERS = {
    "crime": {"before": "THE CLAIM", "after": "THE EVIDENCE", "bullets": "CASE FACTS", "fact": "KEY EVIDENCE"},
    "policy": {"before": "OLD RULE", "after": "NEW RULE", "bullets": "KEY CHANGES", "fact": "CONFIRMED DETAIL"},
    "tech": {"before": "BEFORE", "after": "AFTER", "bullets": "KEY SPECS", "fact": "KEY FINDING"},
    "finance": {"before": "BEFORE", "after": "AFTER", "bullets": "KEY FIGURES", "fact": "KEY FIGURE"},
    "geopolitics": {"before": "THEN", "after": "NOW", "bullets": "KEY FACTS", "fact": "CONFIRMED FACT"},
    "science": {"before": "PRIOR VIEW", "after": "NEW FINDING", "bullets": "KEY FINDINGS", "fact": "KEY FINDING"},
    "general": {"before": "BEFORE", "after": "AFTER", "bullets": "KEY POINTS", "fact": "KEY FINDING"},
}


def _detect_content_type(topic_text: str, meta_payload: dict = None) -> str:
    """Return content_type from metadata or infer from topic keywords."""
    if isinstance(meta_payload, dict):
        ct = str(meta_payload.get("content_type") or "").strip().lower()
        if ct in STORY_BEATS:
            return ct
    low = (topic_text or "").lower()
    if any(k in low for k in ("murder", "killer", "stab", "court", "verdict", "sentence", "prison", "arrest", "police", "victim", "crime", "trial", "dexter", "forensic", "kill room")):
        return "crime"
    if any(k in low for k in ("visa", "asylum", "immigration", "home office", "dwp", "parliament", "government", "legislation", "uk rule", "policy")):
        return "policy"
    if any(k in low for k in ("stock", "market", "billion", "bank", "invest", "ipo", "crypto", "tax", "recession", "revenue")):
        return "finance"
    if any(k in low for k in ("war", "sanction", "nato", "missile", "border", "treaty", "election", "president")):
        return "geopolitics"
    if any(k in low for k in ("space", "nasa", "planet", "vaccine", "climate", "study", "quantum")):
        return "science"
    if any(k in low for k in ("ai", "google", "apple", "nvidia", "microsoft", "cyber", "hack", "app", "iphone", "software")):
        return "tech"
    return "general"


_TEMPLATE_STAMP_RE = re.compile(
    r"(?:^ACT\s*\d+\b|RULE CHANGE|THRESHOLD\s*/?\s*AFFECTED|ACTION PLAN|IMPACT\s*&\s*METRICS|INVESTIGATION\s*&\s*CRISIS|MAIN DATA|ALTERNATIVES)",
    re.IGNORECASE,
)


def _clean_stamp(stamp: str, idx: int, content_type: str) -> str:
    """Strip 'ACT N' / explainer-template labels and map them to story-appropriate beats."""
    beats = STORY_BEATS.get(content_type, STORY_BEATS["general"])
    fallback = beats[idx % len(beats)]
    s = re.sub(r"^ACT\s*\d+\s*[•:\-]?\s*", "", str(stamp or ""), flags=re.IGNORECASE).strip()
    if not s or _TEMPLATE_STAMP_RE.search(s):
        return fallback
    return s


def _has_real_comparison(beat: dict, episode_tag: str = "") -> bool:
    """True only when beat has two distinct numeric before/after values (never decorative or matching episode_tag)."""
    if not isinstance(beat, dict):
        return False
    b = str(beat.get("before") or "").strip()
    a = str(beat.get("after") or "").strip()
    if not b or not a:
        return False
    bn = re.sub(r"[^A-Z0-9]+", "", b.upper())
    an = re.sub(r"[^A-Z0-9]+", "", a.upper())
    en = re.sub(r"[^A-Z0-9]+", "", (episode_tag or "").upper())
    if not bn or not an or bn == an or (en and (bn == en or an == en)):
        return False
    return bool(re.search(r"\d", b) and re.search(r"\d", a))


class OverlayCooldown:
    """Prevents the same overlay text, sub-tag, or template style from repeating within `window` seconds."""

    def __init__(self, window: float = 30.0):
        self.window = float(window)
        self.seen = {}

    @staticmethod
    def _key(s: str) -> str:
        return re.sub(r"[^A-Z0-9]+", "", str(s or "").upper())

    def ok(self, text: str, t: float) -> bool:
        k = self._key(text)
        return bool(k) and (t - self.seen.get(k, -1e9)) >= self.window

    def mark(self, text: str, t: float) -> None:
        k = self._key(text)
        if k:
            self.seen[k] = float(t)


ALL_VISUAL_HF_STYLES = (
    "threejs_globe_flight",
    "threejs_city_flythrough",
    "anatomy_iso_system",
    "anatomy_iso_flow",
    "map_flight_route",
    "split_versus_duel",
    "evidence_phone_waveform",
    "scale_impact_grid",
    "visual_red_string_board",
    "visual_orbit_3d",
    "visual_radar_network",
    "visual_filmstrip_3d",
    "visual_magnify_sweep",
)

_HF_PHONE_KWS = {
    "tiktok", "whatsapp", "instagram", "youtube", "telegram", "phone", "mobile", "message",
    "chat", "email", "video", "audio", "call", "hack", "cyber", "app", "ai", "tweet", "post",
    "டிக்டாக்", "வாட்ஸ்அப்", "வீடியோ", "மெசேஜ்", "போன்", "கால்", "ஹேக்", "ஆப்", "சோசியல்",
}
_HF_MAP_KWS = {
    "london", "uk", "britain", "england", "india", "chennai", "america", "usa", "china", "russia",
    "airport", "flight", "border", "visa", "harrow", "city", "country", "travel",
    "லண்டன்", "பிரிட்டன்", "இந்தியா", "அமெரிக்கா", "விமான", "எல்லை", "நாட்டு", "நகர",
}
_HF_DUEL_KWS = {
    "vs", "versus", "lie", "truth", "myth", "fact", "claim", "against", "rival", "clash",
    "பொய்", "உண்மை", "வாதம்", "எதிர்", "மறுப்பு", "முரண்", "மோதல்",
}
_HF_BOARD_KWS = {
    "police", "court", "judge", "evidence", "forensic", "murder", "crime", "arrest", "trial", "verdict",
    "போலீஸ்", "கோர்ட்", "நீதிமன்ற", "ஆதாரம்", "விசாரணை", "தண்டனை", "கைது", "வழக்கு",
}
_HF_RADAR_KWS = {
    "cctv", "camera", "radar", "network", "track", "trace", "signal", "server", "bank", "data", "system",
    "கண்காணிப்பு", "கேமரா", "நெட்வொர்க்", "டேட்டா", "சிக்னல்",
}
_HF_CITY_KWS = {
    "airbnb", "flat", "house", "hotel", "building", "office", "hq", "tower", "street", "room",
    "வீடு", "ஹோட்டல்", "அறை", "கட்டிடம்", "தெரு", "அலுவலக",
}
_HF_ISO_SYS_KWS = {
    "nvidia", "openai", "chatgpt", "claude", "cloud", "server", "algorithm", "chip", "gpu", "database", "ransomware",
    "சர்வர்", "அல்காரிதம்", "டேட்டாபேஸ்", "கிளவுட்", "ரான்சம்வேர்",
}
_HF_ISO_FLOW_KWS = {
    "billion", "million", "budget", "tax", "revenue", "profit", "fund", "investment", "economy",
    "பில்லியன்", "மில்லியன்", "பட்ஜெட்", "வரி", "வருமானம்", "நிதி", "பொருளாதார",
}


_STRICT_STOP_WORDS = {
    "the", "and", "for", "with", "from", "that", "this", "was", "were", "are", "have", "has",
    "had", "not", "but", "you", "your", "one", "techie", "tamil", "youtube", "shorts", "subscribe",
    "video", "channel", "update", "news", "story", "part", "act", "will", "what", "how", "why",
    "fine", "perfect", "good", "bad", "big", "small", "new", "old", "first", "last", "time",
    "year", "years", "month", "months", "day", "days", "office", "union", "europe", "british", "home",
    "january", "february", "march", "april", "may", "june", "july", "august", "september",
    "october", "november", "december", "people", "country", "government", "minister", "number",
    "system", "report", "change", "point", "level", "total", "today", "only", "also", "more",
}


def _extract_strict_spoken_behind_text(
    aligned_words: list,
    speech_delay: float,
    win_start: float,
    win_end: float,
    seen_once: set,
) -> dict:
    """Strictly causal & non-duplicate behind-host text extractor.

    Only returns a `big_stat` dict when a concrete number+unit or proper noun is
    acoustically spoken inside `[win_start, win_end]` AND has never appeared before
    in the video (`seen_once`). Returns None when nothing unique is spoken.
    """
    if not aligned_words:
        return None
    lo = max(0.0, win_start - speech_delay - 0.35)
    hi = max(lo + 0.3, win_end - speech_delay - 0.10)
    toks = [str(w or "").strip(".,!?\"'()[]") for st, _et, w in aligned_words if lo <= float(st) <= hi]
    toks = [t for t in toks if t]
    if not toks:
        return None
    spoken_line = " ".join(toks)

    def _try_claim(title_txt: str, sub_txt: str = "", trend_down: bool = False):
        key = re.sub(r"[^A-Z0-9]+", "", title_txt.upper())
        if not key or key in seen_once:
            return None
        seen_once.add(key)
        return {
            "mode": "big_stat",
            "title": title_txt.upper(),
            "sub": sub_txt.upper() if (sub_txt and re.sub(r"[^A-Z0-9]+", "", sub_txt.upper()) != key) else "",
            "trend_down": trend_down,
            "color": [239, 68, 68] if trend_down else [56, 189, 248],
        }

    # 1. Exact spoken number + unit patterns inside this window (no trailing \b after Tamil combining marks!)
    num_patterns = [
        (r"\b(\d{1,3})\s*(?:வருஷ|ஆண்டு|year|years|yr|yrs)", lambda m: f"{m.group(1)} YEARS"),
        (r"\b(\d{1,3})\s*(?:மாத|மாச|month|months)", lambda m: f"{m.group(1)} MONTHS"),
        (r"\b(\d{1,4})\s*(?:கத்திக்குத்து|காயம்|காயங்கள்|wound|wounds|stab|stabs)", lambda m: f"{m.group(1)} WOUNDS"),
        (r"\b(\d{1,4})\s*(?:எபிசோட்|episode|episodes)", lambda m: f"{m.group(1)} EPISODES"),
        (r"\b(\d+(?:\.\d+)?)\s*(?:பில்லியன்|billion)", lambda m: f"{m.group(1)} BILLION"),
        (r"\b(\d+(?:\.\d+)?)\s*(?:மில்லியன்|million)", lambda m: f"{m.group(1)} MILLION"),
        (r"(?:£|\$|€|₹)\s*(\d[\d,\.]*)", lambda m: m.group(0).replace(" ", "")),
        (r"\b(\d[\d,\.]*)\s*(?:பவுண்ட்|pounds?|gbp)", lambda m: f"£{m.group(1)}"),
        (r"\b(\d[\d,\.]*%)", lambda m: m.group(1)),
    ]
    for pat, fmt in num_patterns:
        m = re.search(pat, spoken_line, re.IGNORECASE)
        if m:
            res = _try_claim(fmt(m))
            if res is not None:
                return res

    # 2. Spoken English proper noun / entity inside this window (allow 3-word entities like 'British Home Office' or 'Right to Rest')
    _CONNECTORS = {"to", "of", "in", "on", "for", "and", "the", "a", "an", "by", "at", "with", "from", "or", "as"}
    for idx, tok in enumerate(toks):
        if re.match(r"^[A-Za-z][A-Za-z0-9\-]{2,16}$", tok) and tok.lower() not in _CONNECTORS:
            if idx + 2 < len(toks):
                tok2 = toks[idx + 1]
                tok3 = toks[idx + 2]
                all_caps_entity = bool(
                    re.match(r"^[A-Z]", tok) and re.match(r"^[A-Z]", tok2) and re.match(r"^[A-Z]", tok3)
                    and tok2.lower() not in _CONNECTORS
                )
                connector_phrase = bool(
                    tok2.lower() in _CONNECTORS
                    and tok.lower() not in _STRICT_STOP_WORDS
                    and tok3.lower() not in _STRICT_STOP_WORDS
                )
                if (
                    (all_caps_entity or connector_phrase)
                    and re.match(r"^[A-Za-z][A-Za-z0-9\-]{1,16}$", tok3)
                    and tok3.lower() not in _CONNECTORS
                ):
                    res3 = _try_claim(f"{tok} {tok2} {tok3}")
                    if res3 is not None:
                        seen_once.add(re.sub(r"[^A-Z0-9]", "", tok.upper()))
                        if tok2.lower() not in _CONNECTORS:
                            seen_once.add(re.sub(r"[^A-Z0-9]", "", tok2.upper()))
                        seen_once.add(re.sub(r"[^A-Z0-9]", "", tok3.upper()))
                        return res3
            if tok.lower() not in _STRICT_STOP_WORDS:
                if idx + 1 < len(toks):
                    tok2 = toks[idx + 1]
                    if re.match(r"^[A-Za-z][A-Za-z0-9\-]{1,16}$", tok2) and tok2.lower() not in _STRICT_STOP_WORDS and tok2.lower() not in _CONNECTORS:
                        res2 = _try_claim(f"{tok} {tok2}")
                        if res2 is not None:
                            seen_once.add(re.sub(r"[^A-Z0-9]", "", tok.upper()))
                            seen_once.add(re.sub(r"[^A-Z0-9]", "", tok2.upper()))
                            return res2
                res = _try_claim(tok)
                if res is not None:
                    return res

    return None


_TAMIL_CARD_STYLES = {
    "tamil_comparison_cards",
    "tamil_bar_compare",
    "tamil_checklist_pills",
    "tamil_document_stamp",
}


def _is_valid_tamil_card(style: str, cue: dict) -> bool:
    """Strict gate so Tamil HyperFrames cards only render when structured data is genuinely complete."""
    if style not in _TAMIL_CARD_STYLES or not isinstance(cue, dict):
        return False
    if style == "tamil_comparison_cards":
        if isinstance(cue.get("cards"), list) and cue.get("cards"):
            return any(
                isinstance(c, dict) and str(c.get("left_value") or "").strip() and str(c.get("right_value") or "").strip()
                for c in cue["cards"]
            )
        return bool(str(cue.get("left_value") or "").strip() and str(cue.get("right_value") or "").strip())
    if style == "tamil_bar_compare":
        return bool(str(cue.get("left_value") or "").strip() and str(cue.get("right_value") or "").strip())
    if style == "tamil_checklist_pills":
        items = [x for x in (cue.get("items") or []) if str(x).strip()]
        return len(items) >= 2
    if style == "tamil_document_stamp":
        fields = [f for f in (cue.get("fields") or []) if isinstance(f, dict) and str(f.get("value") or "").strip()]
        return len(fields) >= 2
    return False


def _tamil_card_fallback_tokens(cue: dict) -> tuple:
    """Dynamically extract numeric and keyword fallback tokens from a card's own fields (zero hardcoding)."""
    num_fields = [
        cue.get("left_value"), cue.get("right_value"), cue.get("delta"),
        cue.get("impact_big"), cue.get("stamp"),
    ]
    for c in (cue.get("cards") or []):
        if isinstance(c, dict):
            num_fields.extend([c.get("left_value"), c.get("right_value"), c.get("delta")])
    for f in (cue.get("fields") or []):
        if isinstance(f, dict):
            num_fields.append(f.get("value"))
    nums = []
    for v in num_fields:
        for raw_n in re.findall(r"\d[\d,]*(?:\.\d+)?", str(v or "")):
            n = raw_n.replace(",", "")
            if n not in nums:
                nums.append(n)

    kw_fields = [cue.get("subtitle"), cue.get("left_sub"), cue.get("right_sub"), cue.get("title")]
    kw_fields.extend(cue.get("items") or [])
    kws = []
    for v in kw_fields:
        for tok in re.findall(r"[^\s.,!?\"'()\[\]]{4,}", str(v or "").lower()):
            if not tok.isdigit() and tok not in kws:
                kws.append(tok)
    return nums, kws


def _compute_tamil_card_duration(style: str, cue: dict) -> float:
    """Compute comfortable bilingual viewer reading duration (6.8s–8.8s) based on Tamil card density."""
    if not isinstance(cue, dict):
        return 7.2
    if style == "tamil_bar_compare":
        return 6.8
    if style == "tamil_comparison_cards":
        cards = cue.get("cards") if isinstance(cue.get("cards"), list) and cue.get("cards") else [cue]
        return 8.0 if len(cards[:2]) >= 2 else 7.2
    if style == "tamil_checklist_pills":
        n_it = len([x for x in (cue.get("items") or []) if str(x).strip()][:4])
        return 8.4 if n_it >= 4 else 7.8
    if style == "tamil_document_stamp":
        n_f = len([f for f in (cue.get("fields") or []) if isinstance(f, dict) and str(f.get("value") or "").strip()][:4])
        return 8.8 if n_f >= 4 else 8.2
    return 7.2


def _find_synced_tamil_card_cue(
    aligned_words: list,
    speech_delay: float,
    win_lo: float,
    win_hi: float,
    used_indices: set,
    tamil_cues: list = None,
    card_dur: float = None,
) -> tuple:
    """Strictly match an unused Gemini tamil_card_cues item to its exact spoken word inside [win_lo, win_hi],
    with dynamic card-content fallback if polish/fact-check rewrote trigger_word."""
    min_req_dur = float(card_dur) if card_dur is not None else 6.8
    if not tamil_cues or not aligned_words or (win_hi - win_lo) < min_req_dur + 0.5:
        return None
    all_spoken = [str(w or "").lower().strip(".,!?\"'()[]") for _, _, w in aligned_words]
    all_spoken_nums = {
        re.sub(r"[^\d.]", "", w_c).strip(".")
        for w_c in all_spoken
        if len(re.sub(r"[^\d]", "", w_c)) >= 2
    }
    for ci, cue in enumerate(tamil_cues):
        if ci in used_indices or not isinstance(cue, dict):
            continue
        style = str(cue.get("style") or "").strip()
        trig = str(cue.get("trigger_word") or "").strip().lower().strip(".,!?\"'()[]")
        if not trig or not _is_valid_tamil_card(style, cue):
            continue
        eff_dur = float(card_dur) if card_dur is not None else _compute_tamil_card_duration(style, cue)
        if (win_hi - win_lo) < eff_dur + 0.5:
            continue

        # Anti-drift guard: if trigger_word is a generic non-numeric noun (e.g. 'படகு' / 'வருகை'),
        # but the card has specific >=3-digit/decimal figures ('41,472', '25,636', '3.73') actually spoken in the script,
        # require one of those card numbers to occur within +-22s so the card never fires 2 minutes off-topic!
        fb_nums, fb_kws = _tamil_card_fallback_tokens(cue)
        trig_has_digit = bool(re.search(r"\d", trig))
        specific_card_nums = [
            n.replace(",", "")
            for n in fb_nums
            if (len(re.sub(r"[^\d]", "", n)) >= 3 or "." in n)
            and n.replace(",", "") not in {"2024", "2025", "2026", "2027", "2028", "2029"}
        ]
        spoken_specific_nums = [n for n in specific_card_nums if n in all_spoken_nums]

        for st, _en, w in aligned_words:
            wt = float(st) + speech_delay
            if win_lo <= wt <= win_hi - 2.0:
                w_clean = str(w or "").lower().strip(".,!?\"'()[]")
                w_digits = re.sub(r"[^\d.]", "", w_clean).strip(".")
                # Direct match on a specific spoken card figure inside this window
                if spoken_specific_nums and w_digits in spoken_specific_nums:
                    clamped_t = round(max(win_lo, min(win_hi - eff_dur, wt - 0.12)), 2)
                    return (clamped_t, style, dict(cue), ci, eff_dur)
                if w_clean and (trig in w_clean or w_clean in trig):
                    if spoken_specific_nums and not trig_has_digit:
                        # Verify at least one of the card's specific figures is spoken nearby (+-22s)
                        near_ok = any(
                            abs((float(nst) + speech_delay) - wt) <= 22.0
                            and re.sub(r"[^\d.]", "", str(nw or "")).strip(".") in spoken_specific_nums
                            for nst, _nen, nw in aligned_words
                        )
                        if not near_ok:
                            continue
                    clamped_t = round(max(win_lo, min(win_hi - eff_dur, wt - 0.12)), 2)
                    return (clamped_t, style, dict(cue), ci, eff_dur)

        # Only fall back to the card's own numbers/keywords if trigger_word doesn't appear anywhere in the audio
        trig_exists_anywhere = any(w_c and (trig in w_c or w_c in trig) for w_c in all_spoken)
        if not trig_exists_anywhere:
            fb_nums, fb_kws = _tamil_card_fallback_tokens(cue)
            for st, _en, w in aligned_words:
                wt = float(st) + speech_delay
                if win_lo <= wt <= win_hi - 2.0:
                    w_clean = str(w or "").lower().strip(".,!?\"'()[]")
                    w_num = re.sub(r"^[^\d]+|[^\d]+$", "", w_clean)
                    if (w_num and w_num in fb_nums) or (
                        len(w_clean) >= 4 and any(kw in w_clean or w_clean in kw for kw in fb_kws)
                    ):
                        clamped_t = round(max(win_lo, min(win_hi - eff_dur, wt - 0.12)), 2)
                        return (clamped_t, style, dict(cue), ci, eff_dur)
    return None


def _extract_tamil_card_cues_from_script(script_tamil: str, api_key: str) -> list:
    """Fallback for already-drafted issues missing tamil_card_cues in META_JSON."""
    if not api_key or not (script_tamil or "").strip():
        return []
    prompt = (
        "Extract 0 to 4 Tamil explainer card cues from this Tamil video script ONLY where the script "
        "genuinely has concrete comparative numbers, a sharp ratio, a 3-4 item short list, or an official policy notice. "
        "Return strict JSON: {\"tamil_card_cues\": [...]}. Return {\"tamil_card_cues\": []} if not needed.\n"
        "Each cue must have:\n"
        "- style: one of tamil_comparison_cards | tamil_bar_compare | tamil_checklist_pills | tamil_document_stamp\n"
        "- trigger_word: exact spoken Tamil or English word/number from the script where the card appears\n"
        "- title: short 2-4 word pure Tamil heading (max 28 chars)\n"
        "Plus fields matching the style:\n"
        "- tamil_comparison_cards: left_badge, left_value, left_sub, right_badge, right_value, right_sub, delta, delta_sub\n"
        "- tamil_bar_compare: left_label, left_value, left_ratio (0..1), right_label, right_value, right_ratio (0..1), impact_big, impact_sub, impact_note\n"
        "- tamil_checklist_pills: items (list of 3-4 short 2-3 word pure Tamil labels)\n"
        "- tamil_document_stamp: doc_header, fields ([{label, value}]), stamp\n\n"
        f"SCRIPT:\n{script_tamil[:6000]}"
    )
    try:
        models = discover_gemini_text_models(api_key)
    except Exception:
        return []
    for model in models[:3]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.25, "responseMimeType": "application/json", "maxOutputTokens": 2048},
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
            raw_text = body["candidates"][0]["content"]["parts"][0]["text"]
            parsed = _parse_llm_json(raw_text)
            cues = parsed.get("tamil_card_cues") or []
            valid = [c for c in cues if isinstance(c, dict) and _is_valid_tamil_card(str(c.get("style") or "").strip(), c)]
            print(f"[✓] Stage 2 fallback extracted {len(valid)} tamil_card_cues via {model}")
            return valid[:4]
        except Exception as e:
            print(f"Stage 2 tamil_card_cues fallback ({model}) note: {e}")
    return []


def _find_script_synced_hf_cue(
    aligned_words: list,
    speech_delay: float,
    win_lo: float,
    win_hi: float,
    used_styles: set,
    cues_list: list = None,
    idx_sc: int = 0,
    fallback_imgs: list = None,
    broll_dir: str = "",
    allow_network: bool = True,
    content_type: str = "general",
) -> tuple:
    """Lock a Zero-Text HyperFrame to the exact spoken word timestamp + matching visual archetype in [win_lo, win_hi]."""
    fb_imgs = [p for p in (fallback_imgs or []) if p]
    hf_dur = 3.8
    if win_hi - win_lo < hf_dur + 1.0:
        return None

    def _clamp_t(raw_t: float) -> float:
        return round(max(win_lo, min(win_hi - hf_dur, raw_t - 0.12)), 2)

    def _enrich_imgs(qa: str = "", qb: str = "") -> list:
        imgs = []
        if allow_network and broll_dir:
            for tag, q in (("a", qa), ("b", qb)):
                if q and len(str(q).strip()) >= 3:
                    p_out = os.path.join(broll_dir, f"hf_cue_{idx_sc + 1:02d}_{tag}.jpg")
                    got = _fetch_wikimedia_broll_photo(str(q).strip(), p_out)
                    if got:
                        imgs.append(got)
        imgs.extend(fb_imgs)
        return imgs[:4]

    def _extract_spoken_node_labels(center_wt: float, explicit_labels: list = None) -> list:
        ex = [str(x).strip() for x in (explicit_labels or []) if str(x).strip()]
        if ex:
            return ex[:3]
        picked = []
        seen_k = set()
        for st, _en, w in (aligned_words or []):
            wt_i = float(st) + speech_delay
            if (center_wt - 2.2) <= wt_i <= (center_wt + 2.8):
                tok = str(w or "").strip(".,!?\"'()[]")
                if not tok:
                    continue
                is_eng = bool(re.match(r"^[A-Za-z][A-Za-z0-9\-]{1,18}$", tok))
                is_num = bool(re.match(r"^[£$€₹]?\d[\d,\.]*[%BMK]?$", tok))
                if (is_eng or is_num) and tok.lower() not in {"the", "and", "for", "with"}:
                    kl = tok.lower()
                    if kl not in seen_k:
                        seen_k.add(kl)
                        picked.append(tok)
                        if len(picked) >= 3:
                            break
        return picked

    # 1. Explicit Gemini hyperframe_cues word-lock
    for ci, cue in enumerate(cues_list or []):
        if not isinstance(cue, dict):
            continue
        arch = str(cue.get("archetype") or "").strip()
        trig = str(cue.get("trigger_word") or "").strip().lower().strip(".,!?\"'")
        if arch not in ALL_VISUAL_HF_STYLES or arch in used_styles or not trig:
            continue
        for st, _en, w in (aligned_words or []):
            wt = float(st) + speech_delay
            if win_lo <= wt <= win_hi - 1.5:
                w_clean = str(w or "").lower().strip(".,!?\"'")
                if w_clean and (trig in w_clean or w_clean in trig):
                    ratio_v = float(cue.get("ratio", 0.75) or 0.75)
                    if ratio_v > 1.0:
                        ratio_v = ratio_v / 100.0
                    ratio_v = max(0.08, min(0.96, ratio_v))
                    return (
                        _clamp_t(wt),
                        arch,
                        {
                            "images": _enrich_imgs(cue.get("photo_query_a", ""), cue.get("photo_query_b", "")),
                            "ratio": ratio_v,
                            "node_labels": _extract_spoken_node_labels(wt, cue.get("node_labels")),
                        },
                    )

    # 2. Automatic acoustic spoken-word scanner (works retroactively on any script!)
    best_match = None  # (priority, wt, style, extra_cfg, query_hint)
    for st, _en, w in (aligned_words or []):
        wt = float(st) + speech_delay
        if not (win_lo <= wt <= win_hi - 1.5):
            continue
        raw_w = str(w or "").strip(".,!?\"'()[]")
        wl = raw_w.lower()
        if not wl:
            continue

        # Check digital / phone / social cues -> evidence_phone_waveform
        if "evidence_phone_waveform" not in used_styles and any(wl == k or (len(k) >= 4 and k in wl) for k in _HF_PHONE_KWS):
            cand = (1, wt, "evidence_phone_waveform", {}, raw_w if raw_w.isascii() else "")
            if best_match is None or cand[0] < best_match[0]:
                best_match = cand
                break

        # Check spoken number / percentage (10..99 or N%, excluding calendar years 1900..2099) -> scale_impact_grid
        if "scale_impact_grid" not in used_styles:
            m_num = re.match(r"^(\d{1,3})(%?)$", wl.replace(",", ""))
            if m_num:
                val = int(m_num.group(1))
                is_pct = bool(m_num.group(2))
                if is_pct and 5 <= val <= 99:
                    cand = (2, wt, "scale_impact_grid", {"ratio": val / 100.0}, "")
                    if best_match is None or cand[0] < best_match[0]:
                        best_match = cand
                elif 12 <= val <= 99:
                    cand = (2, wt, "scale_impact_grid", {"ratio": val / 100.0}, "")
                    if best_match is None or cand[0] < best_match[0]:
                        best_match = cand

        # Context-gated Anatomy Isometric diagrams (ONLY when system/AI or money/budget cues are spoken)
        if content_type != "crime" and "anatomy_iso_system" not in used_styles and any(wl == k or (len(k) >= 4 and k in wl) for k in _HF_ISO_SYS_KWS):
            cand = (2, wt, "anatomy_iso_system", {"node_labels": _extract_spoken_node_labels(wt)}, "")
            if best_match is None or cand[0] < best_match[0]:
                best_match = cand

        if content_type != "crime" and "anatomy_iso_flow" not in used_styles and any(wl == k or (len(k) >= 4 and k in wl) for k in _HF_ISO_FLOW_KWS):
            cand = (2, wt, "anatomy_iso_flow", {"node_labels": _extract_spoken_node_labels(wt)}, "")
            if best_match is None or cand[0] < best_match[0]:
                best_match = cand

        # Check place / travel / country -> threejs_globe_flight or map_flight_route
        if any(wl == k or (len(k) >= 4 and k in wl) for k in _HF_MAP_KWS):
            for m_style in ("threejs_globe_flight", "map_flight_route"):
                if m_style not in used_styles:
                    cand = (3, wt, m_style, {}, raw_w if raw_w.isascii() else "")
                    if best_match is None or cand[0] < best_match[0]:
                        best_match = cand
                    break

        # Check building / room / city block -> threejs_city_flythrough
        if "threejs_city_flythrough" not in used_styles and any(wl == k or (len(k) >= 4 and k in wl) for k in _HF_CITY_KWS):
            cand = (3, wt, "threejs_city_flythrough", {}, "")
            if best_match is None or cand[0] < best_match[0]:
                best_match = cand

        # Check opposing claims / clash -> split_versus_duel
        if "split_versus_duel" not in used_styles and any(wl == k or (len(k) >= 4 and k in wl) for k in _HF_DUEL_KWS):
            cand = (4, wt, "split_versus_duel", {}, "")
            if best_match is None or cand[0] < best_match[0]:
                best_match = cand

        # Check police / court / forensic clue -> visual_red_string_board or visual_magnify_sweep
        if any(wl == k or (len(k) >= 4 and k in wl) for k in _HF_BOARD_KWS):
            for b_style in ("visual_red_string_board", "visual_magnify_sweep"):
                if b_style not in used_styles:
                    cand = (5, wt, b_style, {}, raw_w if raw_w.isascii() else "")
                    if best_match is None or cand[0] < best_match[0]:
                        best_match = cand
                    break

        # Check surveillance / data / network -> visual_radar_network
        if "visual_radar_network" not in used_styles and any(wl == k or (len(k) >= 4 and k in wl) for k in _HF_RADAR_KWS):
            cand = (6, wt, "visual_radar_network", {}, "")
            if best_match is None or cand[0] < best_match[0]:
                best_match = cand

    if best_match is not None:
        _, wt, chosen_style, extra_cfg, q_hint = best_match
        cfg = {"images": _enrich_imgs(q_hint, ""), **extra_cfg}
        return _clamp_t(wt), chosen_style, cfg

    # 3. Clean visual fallback only on longer slots (>= 18s window) using remaining 3D photo styles
    if (win_hi - win_lo) >= 18.0:
        for fb_style in ("visual_orbit_3d", "visual_filmstrip_3d", "visual_magnify_sweep"):
            if fb_style not in used_styles:
                mid_t = win_lo + (win_hi - win_lo) * 0.42
                return _clamp_t(mid_t), fb_style, {"images": fb_imgs[:4]}

    return None


def _enforce_documentary_script(script_tamil: str) -> str:
    """Ensure clean documentary pacing: strip accidental opening 'வணக்கம்' greeting and mid-roll subscribe interruptions."""
    txt = (script_tamil or "").strip()
    if not txt:
        return txt
    paras = [p.strip() for p in re.split(r"\n\s*\n", txt) if p.strip()]
    if not paras:
        return txt
    # Strip accidental opening greeting ("எல்லாருக்கும் வணக்கம்..." / "வணக்கம்...") from Cold Open Paragraph 1
    paras[0] = re.sub(r"^(?:எல்லாருக்கும்\s+|அனைவருக்கும்\s+)?வணக்கம்[!,.\s]*", "", paras[0]).strip()
    # Remove any accidental mid-roll subscribe/welcome-only paragraph (keep final paragraph intact)
    cleaned = [paras[0]]
    for p in paras[1:-1]:
        if (
            "80% பேர் இன்னும் சப்ஸ்கிரைப்" in p
            or "இந்த வீடியோ உங்களுக்கு பயனுள்ளதாக இருந்தால்" in p
            or ("சப்ஸ்கிரைப்" in p and len(p.split()) <= 45)
        ):
            continue
        cleaned.append(p)
    if len(paras) > 1:
        cleaned.append(paras[-1])
    return "\n\n".join(p for p in cleaned if p)


def _inject_subtle_tts_pauses(script_tamil: str) -> str:
    """Guarantee subtle Gemini TTS pacing tags (<short pause>, <long pause>, <breath>)
    at natural sentence boundaries in body paragraphs if the LLM omitted them."""
    txt = (script_tamil or "").strip()
    if not txt:
        return txt
    paras = [p.strip() for p in re.split(r"\n\s*\n", txt) if p.strip()]
    if not paras:
        return txt
    mid_idx = len(paras) // 2
    twist_markers = ("ஆனா", "ட்விஸ்ட்", "அதிர்ச்சி", "காரணம்", "உண்மை", "இப்போ", "அதாவது", "?")
    out = []
    for idx, p in enumerate(paras):
        if re.search(r"<(?:short pause|long pause|breath|sigh)>", p, re.IGNORECASE):
            out.append(p)
            continue
        if len(p.split()) < 30 or (idx == len(paras) - 1 and len(paras) > 2):
            out.append(p)
            continue
        sents = [s.strip() for s in re.split(r"(?<=[.?!])\s+", p) if s.strip()]
        if len(sents) < 3:
            out.append(p)
            continue
        tag = "<breath>" if idx == mid_idx else ("<long pause>" if idx == 0 else "<short pause>")
        ins_at = len(sents) // 2
        for si in range(1, len(sents)):
            if any(m in sents[si] for m in twist_markers):
                ins_at = si
                break
        sents[ins_at] = f"{tag} {sents[ins_at]}"
        out.append(" ".join(sents))
    return "\n\n".join(out)


def _ensure_tamil_title_signal(title: str, tamil_hook: str = "தமிழில் விளக்கம்") -> str:
    """Ensure every YouTube title visibly includes Tamil script so Suggested-feed viewers recognize it."""
    t = re.sub(r"\s+", " ", (title or "").strip())
    if not t:
        t = "UK & Tech Update | The One Techie Tamil"
    if re.search(r"[\u0B80-\u0BFF]", t):
        return t[:95].rstrip(" |:-")
    hook = (tamil_hook or "").strip()
    if not re.search(r"[\u0B80-\u0BFF]", hook):
        hook = "தமிழில் விளக்கம்"
    suffix = "| The One Techie Tamil"
    if suffix.lower() in t.lower():
        head = re.sub(r"\|\s*The One Techie Tamil\s*$", "", t, flags=re.IGNORECASE).strip(" |:-")
        max_head = max(20, 95 - len(hook) - len(suffix) - 4)
        if len(head) > max_head:
            head = head[:max_head].rsplit(" ", 1)[0].rstrip(" |:-")
        return f"{head} | {hook} {suffix}"
    max_head = max(20, 95 - len(hook) - 3)
    if len(t) > max_head:
        t = t[:max_head].rsplit(" ", 1)[0].rstrip(" |:-")
    return f"{t} | {hook}"


def run_draft_stage(issue_number: int):
    title = os.environ.get("ISSUE_TITLE", "").strip()
    body = os.environ.get("ISSUE_BODY", "").strip()
    topic_input = f"{title}\n{body}".strip()

    ref_transcript = fetch_reference_transcript(topic_input)
    plan = call_gemini_json(topic_input, ref_transcript)

    script_tamil = plan["script_tamil"].strip()
    script_tamil = expand_tamil_script_if_short(script_tamil, topic_input, ref_transcript)
    script_tamil = polish_tamil_literature_for_voiceover(script_tamil)
    script_tamil = verify_script_facts(script_tamil, topic_input, ref_transcript)
    script_tamil = clean_script_for_tts(script_tamil, keep_expressions=False)
    script_tamil = _enforce_documentary_script(script_tamil)
    word_count = len(strip_tts_expression_tags(script_tamil).split())
    est_sec = int(word_count * 0.72)
    est_min, est_rem = divmod(est_sec, 60)

    scenes_list = ensure_six_topic_scenes(plan, topic_input, script_tamil, ref_transcript)

    left_h = (plan.get("thumbnail_left_text") or "BIG ").strip()
    right_h = (plan.get("thumbnail_right_text") or "மாற்றமா?").strip()

    # Ensure the last word of thumbnail headline is written in native Tamil script (e.g. 'DWP CYBER முடக்கமா?')
    tamil_hook_map = {
        "CHANGED": "மாற்றமா?",
        "CHANGED?": "மாற்றமா?",
        "CHANGE": "மாற்றமா?",
        "CHANGE?": "மாற்றமா?",
        "UPDATE": "மாற்றமா?",
        "UPDATE?": "மாற்றமா?",
        "UPDATE!": "மாற்றமா?",
        "UPDATES": "மாற்றமா?",
        "MAATRAMA": "மாற்றமா?",
        "MAATRAMA?": "மாற்றமா?",
        "MAATTRAMA": "மாற்றமா?",
        "MAATTRAMA?": "மாற்றமா?",
        "MATRAMA?": "மாற்றமா?",
        "TRUE?": "உண்மையா?",
        "REAL?": "உண்மையா?",
        "FACT?": "உண்மையா?",
        "UNMAIYA?": "உண்மையா?",
        "WARNING": "எச்சரிக்கை!",
        "WARNING!": "எச்சரிக்கை!",
        "ALERT!": "எச்சரிக்கை!",
        "ECHARIKKAI!": "எச்சரிக்கை!",
        "PROBLEM?": "சிக்கல்?",
        "RISK?": "சிக்கல்?",
        "SICKAL?": "சிக்கல்?",
        "DANGER?": "ஆபத்தா?",
        "AABATHA?": "ஆபத்தா?",
        "DECISION?": "முடிவு?",
        "END?": "முடிவு?",
        "MUDIVU?": "முடிவு?",
        "FAKE?": "பொய்யா?",
        "POYYA?": "பொய்யா?",
        "GOOD?": "நல்லதா?",
        "NALLADHA?": "நல்லதா?",
        "RULES": "விதிகள்?",
        "RULES?": "விதிகள்?",
        "VIDHIGAL?": "விதிகள்?",
        "NEW?": "புதுசா?",
        "PUDHUSA?": "புதுசா?",
        "ATTACK": "தாக்குதலா?",
        "ATTACK?": "தாக்குதலா?",
        "CYBER": "முடக்கமா?",
        "CYBER?": "முடக்கமா?",
        "HACKED": "முடக்கமா?",
        "HACKED?": "முடக்கமா?",
        "DOWN": "முடக்கமா?",
        "DOWN?": "முடக்கமா?",
        "BREACH": "கசிவா?",
        "BREACH?": "கசிவா?",
        "SCAM": "மோசடியா?",
        "SCAM?": "மோசடியா?",
    }
    clean_r = right_h.upper().strip()
    if clean_r in tamil_hook_map:
        right_h = tamil_hook_map[clean_r]
    elif not any('\u0B80' <= ch <= '\u0BFF' for ch in right_h):
        # If right_h does not yet have Tamil Unicode characters, convert to native Tamil script
        if clean_r.endswith("!"):
            right_h = "எச்சரிக்கை!"
        else:
            right_h = "மாற்றமா?"

    if not left_h.endswith(" "):
        left_h += " "
    plan["thumbnail_left_text"] = left_h
    plan["thumbnail_right_text"] = right_h
    hook_en = f"{left_h.strip()} {right_h}".strip()

    thumbnail_poses = [
        "angled 3/4 toward the left, pointing urgently with his right index finger directly at the giant headline text with wide-eyed urgency",
        "leaning forward dramatically with both hands raised near the sides of his head in shocked disbelief, eyes wide open",
        "standing in a confident 3/4 side profile with arms crossed over his chest and one eyebrow raised skeptically toward the camera",
        "holding his palm forward in a dramatic 'STOP / WARNING' gesture toward the viewer with intense focused eyes",
        "leaning in with one hand resting thoughtfully on his chin in an investigative detective pose, squinting slightly at the data",
        "holding a smartphone/document folder angled toward the camera in one hand while gesturing emphatically with the other hand",
        "turning slightly over his shoulder from a dynamic side angle, looking sharply back toward the camera with a dramatic rim light",
    ]
    selected_pose = thumbnail_poses[int(issue_number) % len(thumbnail_poses)]

    sub_banner_ta = (plan.get("thumbnail_tamil_hook") or "வெளியிடப்பட்ட அதிர்ச்சி அறிக்கை!").strip()
    unmasked_char_desc = "Use my saved Unmasked Host character (realistic expressive South Asian male creator with short dark hair, modern thin-framed glasses, neat trimmed beard, NO face mask, wearing a matte-black crew-neck t-shirt with THE ONE TECHIE TAMIL chest logo)"
    default_thumb_prompt = (
        f"16:9 YouTube thumbnail, ultra-sharp photorealistic studio photography, high-CTR dramatic lighting: "
        f"{unmasked_char_desc} on the right {selected_pose}, "
        f"multi-line bold giant 3D headline text \"{hook_en}\" stacked on the left mixing numbers, English and Tamil with thick black outline and glowing white and yellow colors (highlight key number in a bright red badge), "
        f"plus a bold red torn-paper banner at the bottom-left reading \"{sub_banner_ta}\" in crisp white/yellow Tamil text, "
        f"realistic dramatic background featuring visual elements for '{plan.get('title', topic_input[:70])}', high-contrast commercial thumbnail composition."
    )
    thumb_prompt_raw = (plan.get("thumbnail_prompt") or "").strip()
    if not thumb_prompt_raw:
        thumb_prompt_raw = default_thumb_prompt
    else:
        # Strip any legacy cartoon/animated/masked wording and enforce unmasked host + dynamic pose
        thumb_prompt_raw = re.sub(r"\b(3D\s+animated|animated|cartoon|illustrated)\b", "photorealistic", thumb_prompt_raw, flags=re.IGNORECASE)
        thumb_prompt_raw = re.sub(r"\bmasked\s+man\b", "Unmasked Host", thumb_prompt_raw, flags=re.IGNORECASE)
        thumb_prompt_raw = re.sub(r"\bwearing\s+a\s+black\s+face\s+mask\s+and\s+", "with NO face mask, wearing a ", thumb_prompt_raw, flags=re.IGNORECASE)
        thumb_prompt_raw = re.sub(
            r"looking expressively toward the camera",
            selected_pose,
            thumb_prompt_raw,
            flags=re.IGNORECASE,
        )
        if "unmasked host" not in thumb_prompt_raw.lower():
            thumb_prompt_raw = (
                f"16:9 YouTube thumbnail, ultra-sharp photorealistic studio photography, high-CTR dramatic lighting: "
                f"{unmasked_char_desc} on the right {selected_pose}, "
                f"{thumb_prompt_raw}"
            )
        elif "16:9" not in thumb_prompt_raw:
            thumb_prompt_raw = f"16:9 YouTube thumbnail, ultra-sharp photorealistic studio photography, high-CTR dramatic lighting: {thumb_prompt_raw}"

    if "headline text" in thumb_prompt_raw:
        thumb_prompt_raw = re.sub(
            r'headline text\s*["\'][^"\']+["\']',
            f'headline text "{hook_en}"',
            thumb_prompt_raw,
            flags=re.IGNORECASE,
        )

    default_video_prompt = (
        f"16:9 widescreen cinematic live-action footage, photorealistic, natural daylight and crisp studio lighting, "
        f"smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: "
        f"{(scenes_list[0].get('image_prompt') or '').strip()}"
    )
    video_prompt_raw = (plan.get("video_prompt") or "").strip()
    if not video_prompt_raw:
        video_prompt_raw = default_video_prompt
    elif "16:9" not in video_prompt_raw:
        video_prompt_raw = f"16:9 widescreen cinematic live-action footage, photorealistic, natural daylight, smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles: {video_prompt_raw}"

    n_draft_scenes = max(6, min(8, len(scenes_list)))
    scenes_list = scenes_list[:n_draft_scenes]
    fact_callouts = [str(x).strip() for x in (plan.get("fact_callouts") or []) if str(x).strip()][:n_draft_scenes]
    while len(fact_callouts) < n_draft_scenes:
        sc_stamp = scenes_list[len(fact_callouts)].get("stamp", f"KEY POINT {len(fact_callouts)+1}")
        fact_callouts.append(sc_stamp[:34])

    def _sanitize_flow_prompt(p_txt: str) -> str:
        """Rewrite real-person names and policy-sensitive words into Google Flow-safe cinematic descriptions."""
        s = str(p_txt or "")
        replacements = [
            (r"\b(?:Keir\s+Starmer|Starmer|Vladimir\s+Putin|Putin|Donald\s+Trump|Trump|Rishi\s+Sunak|Sunak|Andy\s+Burnham|Burnham|Shabana\s+Mahmood|Mahmood|Elon\s+Musk|Nigel\s+Farage|Farage|Rachel\s+Reeves|Lisa\s+Nandy|Dan\s+Jarvis)\b", "a senior public leader"),
            (r"\b(?:cyber[\s\-]?attack(?:s)?|cyberattack(?:s)?)\b", "digital network alert"),
            (r"\b(?:hacked|hacker(?:s)?|hacking|hack)\b", "system security alert"),
            (r"\b(?:attack(?:s|ed|ing)?)\b", "incident"),
            (r"\b(?:weapon(?:s)?|gun(?:s)?|knife|knives|missile(?:s)?|bomb(?:s)?|explosion(?:s)?)\b", "security barrier"),
            (r"\b(?:blood|bleeding|dead|death|kill(?:ed|ing)?|murder(?:ed)?|suicide)\b", "serious"),
            (r"\b(?:riot(?:s|ing|ers)?|protest(?:s|ers|ing)?)\b", "public crowd gathering"),
            (r"\b(?:warfare|war|military|troops|soldiers)\b", "official operations"),
            (r"\b(?:prison|jail|arrest(?:ed)?)\b", "courthouse steps"),
            (r"\b(?:shocked|terrified|panicked|panic|crying|tears)\b", "surprised and concerned"),
        ]
        for pat, rep in replacements:
            s = re.sub(pat, rep, s, flags=re.IGNORECASE)
        return re.sub(r"\s{2,}", " ", s).strip()

    # Normalize each of the 6 scene prompts to the exact Google Flow live-action prefix (zero animated/cartoon words)
    all_prompt_lines = []
    order_table_lines = []
    script_act_labels = [
        "Script Act 3 (Main Data / Event)",
        "Script Act 4 Part 1 (Key Rule / Change #1)",
        "Script Act 4 Part 2 (Financial / System Impact)",
        "Script Act 5 (Threshold / Who Is Affected)",
        "Script Act 7 (Behind-the-Scenes / Institutional Crisis)",
        "Script Act 8 (3-Step Action Plan / Alternatives)",
    ]
    for i, sc in enumerate(scenes_list, start=1):
        stamp_label = sc.get("stamp", f"SCENE {i}")
        raw_p = (sc.get("image_prompt") or "").strip()
        # Strip any legacy animated/cartoon phrasing
        raw_p = re.sub(r"\b(A\s+3D\s+animated|An\s+animated\s+scene\s+of|3D\s+animated|animated\s+cartoon\s+style|animated|cartoon)\b", "A photorealistic live-action", raw_p, flags=re.IGNORECASE)
        raw_p = re.sub(r"^A\s+photorealistic\s+live-action\s+a\s+", "A ", raw_p, flags=re.IGNORECASE)
        # Robustly extract core description without splitting on the colon in '16:9'
        core_shot = raw_p.strip()
        prefix_match = re.match(
            r"^(?:(?:16\s*:\s*9|9)\s*)?(?:widescreen\s*)?(?:cinematic\s*)?(?:live-action\s*)?(?:footage\s*)?[^:]*(?:no text|no subtitles|film look|lighting|footage)[^:]*:\s*",
            core_shot,
            flags=re.IGNORECASE,
        )
        if prefix_match:
            core_shot = core_shot[prefix_match.end() :].strip()
        elif ":" in core_shot and ("16:9" in core_shot[:20] or "cinematic" in core_shot[:30]):
            core_shot = core_shot.split(":")[-1].strip()

        full_scene_p = (
            "16:9 widescreen cinematic live-action footage, photorealistic, natural daylight and crisp studio lighting, "
            f"smooth camera motion, shallow depth of field, 4K realistic film look, no text, no subtitles, no readable headlines, no legible words on screens or signs: {core_shot}"
        )
        full_scene_p = _sanitize_flow_prompt(full_scene_p)
        sc["image_prompt"] = full_scene_p
        act_lbl = script_act_labels[i - 1] if i - 1 < len(script_act_labels) else f"Script Topic {i}"
        order_table_lines.append(f"| **`#{i}`** | **`VIDEO {i} of {n_draft_scenes}`** | `{stamp_label}` | {act_lbl} |")
        all_prompt_lines.append(f"=== VIDEO {i} of {n_draft_scenes} ({stamp_label}) - paste in Google Flow ===\n{full_scene_p}")

    thumb_prompt_raw = _sanitize_flow_prompt(thumb_prompt_raw)

    order_table_lines.append(
        f"| **`#{n_draft_scenes + 1}`** | **`THUMBNAIL PHOTO`** | `{hook_en}` | Paste in **Google Flow** using your saved **Unmasked Host** photo |"
    )
    all_prompt_lines.append(
        f"=== THUMBNAIL PHOTO ({hook_en}) - paste in Google Flow (using your saved Unmasked Host photo) ===\n{thumb_prompt_raw}"
    )
    all_prompts_block = "\n\n".join(all_prompt_lines)
    order_table_md = "\n".join(order_table_lines)

    tamil_hook_val = plan.get("thumbnail_tamil_hook", "முழு உண்மை என்ன?")
    content_type = _detect_content_type(f"{topic_input}\n{script_tamil}", plan)
    for idx_s, sc_obj in enumerate(scenes_list):
        sc_obj["stamp"] = _clean_stamp(sc_obj.get("stamp", ""), idx_s, content_type)
    meta_payload = {
        "content_type": content_type,
        "title": _ensure_tamil_title_signal(
            plan.get("title", "UK & Tech Update | தமிழில் விளக்கம் | The One Techie Tamil"),
            tamil_hook=tamil_hook_val,
        ),
        "description": plan.get("description", ""),
        "tags": plan.get("tags", ["The One Techie Tamil", "Tamil", "UK Tamil"]),
        "thumbnail_left_text": plan.get("thumbnail_left_text", "NEW "),
        "thumbnail_right_text": plan.get("thumbnail_right_text", "UPDATE?"),
        "thumbnail_tamil_hook": plan.get("thumbnail_tamil_hook", "முழு உண்மை என்ன?"),
        "video_prompt": video_prompt_raw,
        "thumbnail_prompt": thumb_prompt_raw,
        "reel_script_tamil": plan.get("reel_script_tamil", ""),
        "fact_callouts": fact_callouts,
        "cutout_entities": plan.get("cutout_entities", []),
        "broll_photos": plan.get("broll_photos", []),
        "hyperframe_cues": plan.get("hyperframe_cues", []),
        "tamil_card_cues": plan.get("tamil_card_cues", []),
        "editorial_card_cues": plan.get("editorial_card_cues", []),
        "host_beats": plan.get("host_beats", []),
        "infographic_data": plan.get("infographic_data", {}),
        "scenes": scenes_list,
        "pinned_comment": (plan.get("pinned_comment") or "").strip()
        or (
            "💬 இந்த வீடியோ பற்றிய உங்கள் கருத்து என்ன?\n\n"
            "A: இது சரியான முடிவு / நல்ல மாற்றம்\n"
            "B: இதனால் சாதாரண மக்களுக்கு தான் பாதிப்பு\n\n"
            "கீழே A அல்லது B என்று கமெண்ட் பண்ணுங்க! 👇🔥"
        ),
    }

    delete_previous_bot_drafts(issue_number)

    comment_md = f"""### 📝 Tamil Script + {n_draft_scenes} Live-Action Google Flow Video Prompts & Unmasked Host Thumbnail Prompt Ready (`The One Techie Tamil`)

- **Proposed Title:** `{meta_payload['title']}`
- **Script Length:** `{word_count} Tamil words` (Estimated video duration: **`~{est_min}m {est_rem:02d}s`**)

---

#### 📋 Prompt & Upload Order (`1` → `{n_draft_scenes + 1}` in Script Chronological Order):
| Order | Type | Scene / Headline | Script Position / Instruction |
| :--- | :--- | :--- | :--- |
{order_table_md}

#### ✏️ Mobile Workflow:
1. **Tap the Copy icon (`📋`) on the single box below** to copy all {n_draft_scenes + 1} prompts at once ({n_draft_scenes} live-action video prompts + 1 Unmasked Host thumbnail prompt).
2. **Generate in Google Flow:** paste `VIDEO 1`–`VIDEO {n_draft_scenes}` into **Google Flow** ({n_draft_scenes} `.mp4` clips) and paste `THUMBNAIL PHOTO` into **Google Flow** selecting your saved **Masked Man** character (1 photo).
3. **Upload in exact order (`#1` → `#{n_draft_scenes}` videos + `#{n_draft_scenes + 1}` thumbnail photo), then reply `/approve`.**

---

#### 🎬 All {n_draft_scenes + 1} Google Flow Prompts — One Tap Copy (`#1` → `#{n_draft_scenes + 1}`)

```text
{all_prompts_block}
```

---

<!-- SCRIPT_START -->
```text
{script_tamil}
```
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
    print(f"Posted draft Tamil script ({word_count} words) + 6 Video Prompts & 1 Thumbnail Prompt (single copy box) to Issue #{issue_number}")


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

    img_html_pat = re.compile(
        r'<(?:img|video|source)\b[^>]*?\bsrc=["\'](https://[^"\']+)["\']'
        r'|<a\b[^>]*?\bhref=["\'](https://(?:[^"\']+\.(?:mp4|mov|webm)(?:\?[^"\']*)?|github\.com/user-attachments/assets/[A-Za-z0-9-]+))["\']',
        re.IGNORECASE,
    )
    md_img_pat = re.compile(
        r"https://(?:"
        r"private-user-images\.githubusercontent\.com/[^\s\)\"'>]+"
        r"|user-images\.githubusercontent\.com/[^\s\)\"'>]+"
        r"|github\.com/user-attachments/assets/[A-Za-z0-9-]+"
        r"|github\.com/[^/\s]+/[^/\s]+/assets/\d+/[A-Za-z0-9-]+"
        r"|[^\s\)\"'>]+\.(?:png|jpg|jpeg|webp|mp4|mov|webm)(?:\?[^\s\)\"'>]*)?"
        r")",
        re.IGNORECASE,
    )

    found_in_api_comments = False
    numbered_slots = {}

    def extract_numbered_from_text(raw_text: str, resolved_urls: list):
        """If the user typed slot numbers (1..7) before each image/video in markdown, map each item to its explicit slot."""
        raw_imgs = list(
            re.finditer(
                r"!\[[^\]]*\]\((https://[^\)]+)\)|<(?:img|video|source)\b[^>]*?\bsrc=[\"'](https://[^\"']+)[\"']"
                r"|(https://github\.com/user-attachments/assets/[A-Za-z0-9-]+)",
                raw_text,
                re.IGNORECASE,
            )
        )
        if not raw_imgs or len(raw_imgs) != len(resolved_urls):
            return
        for idx_m, m_im in enumerate(raw_imgs):
            prev_seg = raw_text[raw_imgs[idx_m - 1].end() if idx_m > 0 else 0 : m_im.start()]
            # Look for standalone slot label 1..7 right before this attachment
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
            (m[0] or m[1]).strip().rstrip(".,;:")
            for m in img_html_pat.findall(body_html)
            if (m[0] or m[1]) and "githubassets.com" not in (m[0] or m[1]) and "avatars.githubusercontent.com" not in (m[0] or m[1])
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
        # If raw markdown has more attachments than body_html (e.g. video links), include the remaining ones
        md_urls = [m.group(0).strip().rstrip(".,;:") for m in md_img_pat.finditer(body)]
        if md_urls and len(md_urls) > len(comment_urls):
            found_in_api_comments = True
            if not comment_urls:
                extract_numbered_from_text(body, md_urls)
            for u in (md_urls[len(comment_urls):] if comment_urls else md_urls):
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


def _is_video_payload(raw: bytes, ctype: str = "", url: str = "") -> bool:
    """Return True if the downloaded attachment bytes or MIME type indicate a video (MP4/MOV/WebM)."""
    if not raw or len(raw) < 16:
        return False
    ctype_low = (ctype or "").lower()
    if ctype_low.startswith("video/"):
        return True
    base_u = url.split("?")[0].lower()
    if base_u.endswith((".mp4", ".mov", ".webm", ".m4v")):
        return True
    # ISO Base Media / MP4 / QuickTime 'ftyp' box in first 32 bytes, or WebM/EBML magic header
    if b"ftyp" in raw[:32] or raw[:4] == b"\x1a\x45\xdf\xa3":
        return True
    return False


def _extract_video_poster_rgb(ffmpeg_bin: str, video_path: str, seek_sec: float = 0.5) -> Image.Image:
    """Extract a 1920x1080 RGB PIL Image poster frame from a video clip via FFmpeg."""
    for t_seek in (seek_sec, 0.0):
        cmd = [
            ffmpeg_bin, "-y",
            "-ss", f"{max(0.0, t_seek):.2f}",
            "-i", video_path,
            "-frames:v", "1",
            "-vf", "scale=1920:1080:force_original_aspect_ratio=increase,crop=1920:1080",
            "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
        ]
        res = subprocess.run(cmd, capture_output=True)
        if res.returncode == 0 and len(res.stdout) >= 1920 * 1080 * 3:
            return Image.frombytes("RGB", (1920, 1080), res.stdout[: 1920 * 1080 * 3])
    return Image.new("RGB", (1920, 1080), (15, 23, 42))


def download_issue_media(urls: list) -> tuple:
    """Download user-uploaded attachments from Issue comments and separate into (videos_bytes_list, images_pil_list)."""
    token = os.environ.get("GITHUB_TOKEN", "").strip()
    videos = []
    images = []
    for idx, url in enumerate(urls, start=1):
        raw = b""
        ctype = ""
        try:
            if "githubusercontent.com" in url:
                raw, ctype = _fetch_url_bytes_clean_redirect(url, "")
            else:
                raw, ctype = _fetch_url_bytes_clean_redirect(url, "")
                if len(raw) < 1000 and token:
                    raw, ctype = _fetch_url_bytes_clean_redirect(url, token)
        except Exception as e:
            if token:
                try:
                    raw, ctype = _fetch_url_bytes_clean_redirect(url, token)
                except Exception as e2:
                    print(f"Note: could not download attachment {idx} ({e2})")
                    continue
            else:
                print(f"Note: could not download attachment {idx} ({e})")
                continue

        if _is_video_payload(raw, ctype, url):
            videos.append(raw)
            print(f"Downloaded uploaded VIDEO #{len(videos)} ({len(raw)//1024} KB, type={ctype or 'mp4'})")
            continue

        try:
            im = Image.open(io.BytesIO(raw)).convert("RGB")
            images.append(im)
            print(f"Downloaded uploaded PHOTO #{len(images)} ({im.size[0]}x{im.size[1]}, {len(raw)//1024} KB)")
        except Exception as e:
            print(f"Note: skipped attachment #{idx} (neither video nor valid image: {e})")
    return videos, images


def _ig_json_request(method: str, url: str, payload: dict = None, extra_headers: dict = None, raw_bytes: bytes = None) -> dict:
    """Helper for Meta / Instagram Graph API requests with clear error reporting."""
    headers = {"User-Agent": "TheOneTechieTamil-Pipeline"}
    data = None
    if raw_bytes is not None:
        data = raw_bytes
    elif payload is not None:
        data = json.dumps(payload).encode("utf-8")
        headers["Content-Type"] = "application/json"
    if extra_headers:
        headers.update(extra_headers)
    req = urllib.request.Request(url, data=data, method=method, headers=headers)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            body = resp.read().decode("utf-8", errors="replace")
            return json.loads(body) if body.strip() else {}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"Instagram API HTTP {e.code}: {err_body[:320]}")


def upload_instagram_reel(video_path: str, caption: str) -> str:
    """Upload vertical 9:16 MP4 directly to Instagram Reels via Official Meta Resumable Upload API."""
    ig_token = os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
    ig_user_id = os.environ.get("INSTAGRAM_USER_ID", "").strip()
    if not ig_token:
        return ""

    api_host = "graph.instagram.com" if ig_token.startswith("IG") else "graph.facebook.com"
    api_ver = "v21.0"

    # Auto-discover numeric Instagram Professional User ID from the token
    discovered_id = ""
    if api_host == "graph.instagram.com":
        try:
            me_url = f"https://{api_host}/{api_ver}/me?fields=user_id,id,username&access_token={urllib.parse.quote(ig_token)}"
            me = _ig_json_request("GET", me_url)
            discovered_id = str(me.get("user_id") or me.get("id") or "").strip()
            if discovered_id:
                print(f"Resolved Instagram account @{me.get('username', '')} -> ID {discovered_id}")
        except Exception as e:
            print(f"Note: Instagram /me lookup: {e}")
    else:
        try:
            acc_url = f"https://{api_host}/{api_ver}/me/accounts?fields=instagram_business_account{{id,username}}&access_token={urllib.parse.quote(ig_token)}"
            acc = _ig_json_request("GET", acc_url)
            for page in acc.get("data", []):
                iba = page.get("instagram_business_account") or {}
                if iba.get("id"):
                    discovered_id = str(iba["id"]).strip()
                    print(f"Resolved linked Instagram Business account @{iba.get('username', '')} -> ID {discovered_id}")
                    break
        except Exception as e:
            print(f"Note: Instagram Business lookup: {e}")

        if not discovered_id:
            try:
                aia_url = f"https://{api_host}/{api_ver}/me/assigned_instagram_accounts?access_token={urllib.parse.quote(ig_token)}"
                aia = _ig_json_request("GET", aia_url)
                for a in aia.get("data", []):
                    if a.get("id"):
                        discovered_id = str(a["id"]).strip()
                        print(f"Resolved assigned Instagram account -> ID {discovered_id}")
                        break
            except Exception as e:
                pass

    if discovered_id:
        ig_user_id = discovered_id
    elif not ig_user_id:
        raise RuntimeError("Could not resolve Instagram Business ID. Please ensure your Instagram Professional account is linked to your Facebook Page.")

    # 1. Initialize Resumable Reels Container (no external public video hosting needed!)
    init_url = f"https://{api_host}/{api_ver}/{ig_user_id}/media"
    init_resp = _ig_json_request(
        "POST",
        init_url,
        payload={
            "media_type": "REELS",
            "upload_type": "resumable",
            "caption": caption[:2100],
            "share_to_feed": True,
            "access_token": ig_token,
        },
    )
    creation_id = str(init_resp.get("id") or "").strip()
    if not creation_id:
        raise RuntimeError(f"Instagram container init returned no id: {init_resp}")
    upload_uri = init_resp.get("uri") or f"https://rupload.facebook.com/ig-api-upload/{api_ver}/{creation_id}"

    # 2. Stream local MP4 bytes directly to Meta's rupload endpoint
    with open(video_path, "rb") as vf:
        video_bytes = vf.read()
    _ig_json_request(
        "POST",
        upload_uri,
        raw_bytes=video_bytes,
        extra_headers={
            "Authorization": f"OAuth {ig_token}",
            "offset": "0",
            "file_size": str(len(video_bytes)),
            "Content-Type": "application/octet-stream",
        },
    )
    print(f"Uploaded Reel bytes ({len(video_bytes)//1024} KB) to Instagram container {creation_id}, waiting for processing...")

    # 3. Poll container status until FINISHED
    status_url = f"https://{api_host}/{api_ver}/{creation_id}?fields=status_code,status&access_token={urllib.parse.quote(ig_token)}"
    for _ in range(24):
        time.sleep(5)
        st_resp = _ig_json_request("GET", status_url)
        scode = (st_resp.get("status_code") or "").upper()
        print(f"  Instagram Reel container status: {scode or 'IN_PROGRESS'}")
        if scode == "FINISHED":
            break
        if scode in ("ERROR", "EXPIRED"):
            raise RuntimeError(f"Instagram video processing {scode}: {st_resp.get('status', '')}")
    else:
        raise RuntimeError("Instagram Reel processing timed out after 120s.")

    # 4. Publish the Reel
    pub_url = f"https://{api_host}/{api_ver}/{ig_user_id}/media_publish"
    pub_resp = _ig_json_request(
        "POST",
        pub_url,
        payload={"creation_id": creation_id, "access_token": ig_token},
    )
    media_id = str(pub_resp.get("id") or "").strip()
    if not media_id:
        raise RuntimeError(f"Instagram media_publish returned no id: {pub_resp}")

    # 5. Fetch live Instagram Reel permalink
    perm_url = f"https://{api_host}/{api_ver}/{media_id}?fields=permalink&access_token={urllib.parse.quote(ig_token)}"
    try:
        perm_resp = _ig_json_request("GET", perm_url)
        permalink = perm_resp.get("permalink") or f"https://www.instagram.com/reel/{media_id}/"
    except Exception:
        permalink = f"https://www.instagram.com/"
    print(f"Published Instagram Reel! Link: {permalink}")
    return permalink


def _upload_facebook_video_impl(
    video_path: str,
    description: str,
    title: str = "",
    thumb_path: str = "",
    is_reel: bool = True,
) -> str:
    """Shared Facebook Page video/reel uploader via Meta Graph API (graph-video.facebook.com)."""
    import uuid
    fb_token = os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN", "").strip()
    page_id = os.environ.get("FACEBOOK_PAGE_ID", "").strip() or "1380310265175414"
    ig_token = os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
    api_ver = "v21.0"

    # Auto-discover page token from INSTAGRAM_ACCESS_TOKEN if not explicitly provided
    if not fb_token and ig_token and not ig_token.startswith("IG"):
        try:
            acc_url = f"https://graph.facebook.com/{api_ver}/me/accounts?fields=id,name,access_token&access_token={urllib.parse.quote(ig_token)}"
            acc = _ig_json_request("GET", acc_url)
            for page in acc.get("data", []):
                pid = str(page.get("id") or "").strip()
                if pid == page_id:
                    fb_token = page.get("access_token", "").strip()
                    print(f"Auto-resolved Facebook Page '{page.get('name')}' (ID {page_id}) access token from INSTAGRAM_ACCESS_TOKEN")
                    break
            if not fb_token and acc.get("data"):
                first = acc["data"][0]
                fb_token = first.get("access_token", "").strip()
                page_id = str(first.get("id") or "").strip()
                print(f"Using Facebook Page '{first.get('name')}' (ID {page_id}) access token")
        except Exception as e:
            print(f"Note: Could not auto-resolve Facebook Page from INSTAGRAM_ACCESS_TOKEN: {e}")

    if not fb_token:
        print("Note: FACEBOOK_PAGE_ACCESS_TOKEN not configured; skipping Facebook upload.")
        return ""

    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    file_size = os.path.getsize(video_path)
    kind_lbl = "vertical Reel" if is_reel else "full 16:9 Video"
    print(f"Uploading {kind_lbl} ({file_size // 1024} KB) to Facebook Page ID: {page_id}...")
    upload_url = f"https://graph-video.facebook.com/{api_ver}/{page_id}/videos"

    def _fb_multipart_post(fields: dict, file_field: tuple = None, thumb_file: str = "", timeout_s: int = 180) -> dict:
        bnd = f"----WebKitFormBoundary{uuid.uuid4().hex}"
        parts = []
        for k_f, v_f in fields.items():
            parts.append(f"--{bnd}\r\n".encode("utf-8"))
            parts.append(f'Content-Disposition: form-data; name="{k_f}"\r\n\r\n'.encode("utf-8"))
            parts.append(f"{v_f}\r\n".encode("utf-8"))
        if thumb_file and os.path.exists(thumb_file):
            with open(thumb_file, "rb") as tf:
                t_bytes = tf.read()
            parts.append(f"--{bnd}\r\n".encode("utf-8"))
            parts.append(b'Content-Disposition: form-data; name="thumb"; filename="thumbnail.jpg"\r\n')
            parts.append(b"Content-Type: image/jpeg\r\n\r\n")
            parts.append(t_bytes)
            parts.append(b"\r\n")
        if file_field is not None:
            f_key, f_name, f_bytes = file_field
            parts.append(f"--{bnd}\r\n".encode("utf-8"))
            parts.append(f'Content-Disposition: form-data; name="{f_key}"; filename="{f_name}"\r\n'.encode("utf-8"))
            parts.append(b"Content-Type: video/mp4\r\n\r\n")
            parts.append(f_bytes)
            parts.append(b"\r\n")
        parts.append(f"--{bnd}--\r\n".encode("utf-8"))
        req_m = urllib.request.Request(
            upload_url,
            data=b"".join(parts),
            headers={"Content-Type": f"multipart/form-data; boundary={bnd}", "User-Agent": "Antigravity"},
            method="POST",
        )
        with urllib.request.urlopen(req_m, timeout=timeout_s) as resp_m:
            return json.loads(resp_m.read().decode("utf-8"))

    # Use Meta Resumable Chunked Upload for files > 20 MB to avoid [Errno 32] Broken pipe
    if file_size > 20 * 1024 * 1024:
        start_res = _fb_multipart_post(
            {"upload_phase": "start", "file_size": str(file_size), "access_token": fb_token},
            timeout_s=60,
        )
        session_id = str(start_res.get("upload_session_id") or "")
        video_id = str(start_res.get("video_id") or "")
        s_off = int(start_res.get("start_offset", 0))
        e_off = int(start_res.get("end_offset", file_size))
        if not session_id or not video_id:
            raise RuntimeError(f"Facebook chunked upload start failed: {start_res}")
        with open(video_path, "rb") as vf:
            while s_off < e_off:
                vf.seek(s_off)
                chunk_bytes = vf.read(min(8 * 1024 * 1024, e_off - s_off))
                tr_res = _fb_multipart_post(
                    {
                        "upload_phase": "transfer",
                        "upload_session_id": session_id,
                        "start_offset": str(s_off),
                        "access_token": fb_token,
                    },
                    file_field=("video_file_chunk", "chunk.mp4", chunk_bytes),
                    timeout_s=180,
                )
                s_off = int(tr_res.get("start_offset", e_off))
                e_off = int(tr_res.get("end_offset", e_off))
        fin_fields = {"upload_phase": "finish", "upload_session_id": session_id, "description": description[:5000], "access_token": fb_token}
        if title:
            fin_fields["title"] = title[:255]
        _fb_multipart_post(fin_fields, thumb_file=(thumb_path if not is_reel else ""), timeout_s=120)
    else:
        with open(video_path, "rb") as vf:
            video_bytes = vf.read()
        fields = {"description": description[:5000], "access_token": fb_token}
        if title:
            fields["title"] = title[:255]
        fname = "reel.mp4" if is_reel else "full_video.mp4"
        res = _fb_multipart_post(fields, file_field=("source", fname, video_bytes), thumb_file=(thumb_path if not is_reel else ""), timeout_s=180)
        video_id = str(res.get("id") or "").strip()
        if not video_id:
            raise RuntimeError(f"Facebook upload returned no video id: {res}")

    out_url = f"https://www.facebook.com/reel/{video_id}" if is_reel else f"https://www.facebook.com/{page_id}/videos/{video_id}"
    print(f"Published Facebook {'Reel' if is_reel else 'Full Video'}! Link: {out_url}")
    return out_url


def upload_facebook_reel(video_path: str, caption: str) -> str:
    """Upload vertical 9:16 MP4 directly to Facebook Page Reels for monetization via Meta Graph API."""
    return _upload_facebook_video_impl(video_path, caption, is_reel=True)


def upload_facebook_full_video(video_path: str, title: str, description: str, thumb_path: str = "") -> str:
    """Upload full 16:9 MP4 + thumbnail directly to Facebook Page feed/Videos tab."""
    return _upload_facebook_video_impl(video_path, description, title=title, thumb_path=thumb_path, is_reel=False)


def _reorder_scenes_by_spoken_time(
    raw_scenes: list,
    base_scene_videos: list,
    base_scene_images: list,
    aligned_words: list,
    speech_delay: float,
    fact_callouts: list = None,
) -> tuple:
    """Reorder uploaded Google Flow clips chronologically so each visual (e.g. thermostat vs visa vs house) plays when spoken."""
    n = len(raw_scenes)
    if n < 2 or not aligned_words:
        return raw_scenes, base_scene_videos, base_scene_images

    topic_map = {
        "thermostat": ["energy", "எனர்ஜி", "ofgem", "பில்", "26%", "443", "37"],
        "meter": ["energy", "எனர்ஜி", "ofgem", "பில்", "26%", "443", "37"],
        "heating": ["energy", "எனர்ஜி", "ofgem", "பில்", "26%", "443"],
        "energy": ["energy", "எனர்ஜி", "ofgem", "பில்", "26%", "443"],
        "visa": ["visa", "விசா", "student", "ilr", "settlement", "50,271"],
        "passport": ["visa", "விசா", "ilr", "settlement", "passport", "10 வருஷம்"],
        "settlement": ["ilr", "settlement", "50,271", "10 வருஷம்"],
        "factory": ["worker", "சம்பள", "50,271", "b2", "english", "skilled"],
        "worker": ["worker", "சம்பள", "50,271", "b2", "english", "skilled"],
        "house": ["house", "housing", "வீடு", "property", "0.2%", "விலை"],
        "sale": ["house", "housing", "வீடு", "property", "0.2%", "விலை"],
        "property": ["house", "housing", "வீடு", "property", "0.2%"],
    }

    windows = []
    cur, w_st = [], 0.0
    for st, _et, w in aligned_words:
        if not cur:
            w_st = float(st) + speech_delay
        cur.append(str(w or ""))
        if str(w or "").endswith((".", "?", "!")) or len(cur) >= 14:
            windows.append((w_st, " ".join(cur).lower()))
            cur = []
    if cur:
        windows.append((w_st, " ".join(cur).lower()))
    if not windows:
        return raw_scenes, base_scene_videos, base_scene_images

    generic_skip = {
        "act", "main", "data", "rule", "change", "impact", "metrics", "new", "2026", "2027",
        "the", "and", "for", "with", "from", "that", "this", "showing", "wide", "close",
        "shot", "hand", "desk", "room", "modern", "british", "digital", "smart", "screen",
        "person", "people", "looking", "holding", "large", "small", "daylight", "indoor",
    }
    scored = []
    for idx in range(n):
        sc = raw_scenes[idx]
        ip = str(sc.get("image_prompt", ""))
        ip_core = ip.split(":")[-1] if ":" in ip else ip
        txt = ip_core[:220].lower()
        base_kws = {t for t in re.findall(r"[a-z0-9£%]{3,}", txt) if t not in generic_skip}
        syn_kws = set()
        for k, syns in topic_map.items():
            if k in txt:
                syn_kws.update(syns)
        best_t, best_sc = idx * 1000.0, 0
        for wt, wtxt in windows:
            s = sum(3 for kw in syn_kws if kw in wtxt) + sum(1 for kw in base_kws if kw in wtxt)
            if s > best_sc:
                best_sc, best_t = s, wt
        scored.append((best_t if best_sc >= 3 else (9000.0 + idx), idx))

    order = [idx for _, idx in sorted(scored)]
    if order == list(range(n)):
        return raw_scenes, base_scene_videos, base_scene_images
    print(f"[✓] Reordered 6 Google Flow clips chronologically to match spoken script: {order}")
    return (
        [raw_scenes[i] for i in order],
        [base_scene_videos[i] for i in order],
        [base_scene_images[i] for i in order],
    )


def _find_script_synced_scene_starts(
    raw_scenes: list,
    fact_callouts: list,
    aligned_words: list,
    tts_chunks: list,
    speech_delay: float,
    intro_end: float,
    mid_anchor: float,
    mid_host_end: float,
    outro_start: float,
) -> list:
    """Anchor each of the 6 Google Flow scene videos evenly & chronologically to spoken script timestamps."""
    n_scenes = len(raw_scenes)
    total_span = max(24.0, outro_start - intro_end)
    step = total_span / max(1, n_scenes)
    default_starts = [intro_end + i * step for i in range(n_scenes)]

    if not aligned_words and not tts_chunks:
        return [round(t, 2) for t in default_starts]

    stop_words = {
        "THE", "ONE", "TECHIE", "TAMIL", "AND", "FOR", "WITH", "FROM", "THAT", "THIS",
        "ARE", "WAS", "WERE", "INTO", "OVER", "NEW", "KEY", "FACT", "SCENE", "PART",
        "VIDEO", "ANIMATED", "SHOT", "WIDE", "CLOSE", "SHOWING", "LARGE", "DIGITAL",
    }
    bilingual_synonyms = {
        "dependant": ["டிபென்டன்ட்", "குடும்ப"],
        "dependent": ["டிபென்டன்ட்", "குடும்ப"],
        "ban": ["தடை", "ரூல்"],
        "salary": ["சம்பள", "சம்பளம்", "38,700", "38700"],
        "list": ["பட்டியல்", "லிஸ்ட்"],
        "immigration": ["இமிகிரேஷன்", "குடியேற்ற", "விசா"],
        "isl": ["salary", "list", "சம்பள", "பட்டியல்", "லிஸ்ட்"],
        "skilled": ["ஸ்கில்டு", "வேலை", "திறன்"],
        "worker": ["ஒர்க்கர்", "தொழிலாளர்", "வேலை"],
        "threshold": ["38,700", "26,200", "உயர்வு", "வரம்பு"],
        "ihs": ["1,035", "1035", "மருத்துவ", "surcharge"],
        "fee": ["கட்டண", "1,035", "செலவு"],
        "financial": ["பினான்சியல்", "செலவு", "1,035"],
        "universities": ["யுனிவர்சிட்டி", "கல்லூரி"],
        "university": ["யுனிவர்சிட்டி", "கல்லூரி"],
        "budget": ["பட்ஜெட்", "வருமான", "நெருக்கடி"],
        "action": ["பிளான்", "plan", " என்ன பண்ணனும்"],
        "plan": ["பிளான்", "step", "முதல்ல"],
        "alternatives": ["ஜெர்மனி", "அயர்லாந்து", "ஆஸ்திரேலியா", "வேற"],
        "global": ["ஜெர்மனி", "அயர்லாந்து", "பிரான்ஸ்"],
        "crash": ["23%", "வீழ்ச்சி", "குறைஞ்சி"],
        "drop": ["23%", "1,10,143", "சரிஞ்சி"],
        "energy": ["எனர்ஜி", "பில்", "ofgem", "26%", "443", "thermostat", "meter"],
        "thermostat": ["எனர்ஜி", "பில்", "ofgem", "26%", "443"],
        "meter": ["எனர்ஜி", "பில்", "ofgem", "26%", "443"],
        "visa": ["விசா", "student", "ilr", "settlement", "50,271"],
        "passport": ["விசா", "ilr", "settlement", "passport"],
        "ilr": ["10 வருஷம்", "earned", "settlement", "50,271"],
        "house": ["வீடு", "property", "housing", "விலை"],
        "housing": ["வீடு", "property", "விலை"],
        "bus": ["பஸ்", "பேருந்து", "free", "இலவச"],
        "train": ["ரயில்", "ட்ரெயின்", "rail", "டிக்கெட்", "ticket"],
        "rail": ["ரயில்", "ட்ரெயின்", "train", "டிக்கெட்"],
        "fare": ["கட்டண", "டிக்கெட்", "பயண", "fare", "price"],
        "water": ["தண்ணீர்", "குடிநீர்", "தேம்ஸ்", "நதி", "கழிவு", "thames"],
        "thames": ["தண்ணீர்", "குடிநீர்", "தேம்ஸ்", "water"],
        "mayor": ["மேயர்", "மான்செஸ்டர்", "ஆண்டி", "பர்ன்ஹாம்"],
        "manchester": ["மான்செஸ்டர்", "மேயர்", "பஸ்", "ரயில்"],
        "cyber": ["சைபர்", "ஹேக்", "தாக்குதல்", "கிரிட்"],
        "grid": ["கிரிட்", "மின்சார", "பவர்", "சைபர்"],
        "pension": ["பென்ஷன்", "ஓய்வூதிய", "முதியோர்"],
        "care": ["மருத்துவ", "பராமரிப்பு", "nhs", "care"],
        "bbc": ["பிபிசி", "டிவி", "tv", "licence"],
        "tv": ["டிவி", "பிபிசி", "licence", "தொலைக்காட்சி"],
    }

    scene_keywords = []
    for i in range(n_scenes):
        sc = raw_scenes[i] if i < len(raw_scenes) else {}
        co = str(fact_callouts[i]) if i < len(fact_callouts) else ""
        # Include core shot description after ':' AND any explicit Gemini sync_keywords (supports Tamil + English!)
        ip_full = str(sc.get("image_prompt", ""))
        ip_core = ip_full.split(":")[-1] if ":" in ip_full else ip_full
        raw_txt = f"{sc.get('stamp', '')} {co} {ip_core[:160]}"
        tokens = re.findall(r"[A-Za-z0-9£%.,]+", raw_txt)
        kws = []
        for sk in (sc.get("sync_keywords") or []):
            sk_s = str(sk or "").strip().lower()
            if len(sk_s) >= 2:
                kws.append(sk_s)
        for tok in tokens:
            t_clean = tok.strip(".,").upper()
            if len(t_clean) >= 2 and t_clean not in stop_words:
                kws.append(t_clean.lower())
                for syn in bilingual_synonyms.get(t_clean.lower(), []):
                    kws.append(syn.lower())
        scene_keywords.append(list(dict.fromkeys(kws)))

    # Build sentence-level time windows from aligned_words (shifted by +speech_delay)
    windows = []
    if aligned_words:
        cur_w = []
        w_st = 0.0
        for st, et, word in aligned_words:
            if not cur_w:
                w_st = st + speech_delay
            cur_w.append(word)
            if word.endswith((".", "?", "!")) or len(cur_w) >= 14:
                windows.append((w_st, " ".join(cur_w).lower()))
                cur_w = []
        if cur_w:
            windows.append((w_st, " ".join(cur_w).lower()))
    elif tts_chunks:
        for ch in tts_chunks:
            windows.append((float(ch.get("start", 0.0)) + speech_delay, str(ch.get("text", "")).lower()))

    if not windows:
        return [round(t, 2) for t in default_starts]

    # Also collect paragraph starts from tts_chunks for clean paragraph-level alignment
    para_starts = [
        float(ch.get("start", 0.0)) + speech_delay
        for ch in (tts_chunks or [])
        if (intro_end - 4.0) <= (float(ch.get("start", 0.0)) + speech_delay) <= (outro_start - 8.0)
    ]

    anchored = list(default_starts)
    last_t = intro_end
    for i in range(n_scenes):
        if i == 0:
            anchored[0] = round(intro_end, 2)
            last_t = intro_end
            continue

        rem_scenes = n_scenes - i
        min_step = max(12.0, step * 0.32)
        min_t = last_t + min_step
        max_t = outro_start - rem_scenes * min_step
        if min_t >= max_t:
            anchored[i] = round(max(last_t + 12.0, default_starts[i]), 2)
            last_t = anchored[i]
            continue

        kws = scene_keywords[i]
        best_t = None
        best_score = 0
        for w_t, w_txt in windows:
            if min_t <= w_t <= max_t:
                score = sum(2 if (kw.isdigit() or "%" in kw or "£" in kw) else 1 for kw in kws if kw in w_txt)
                # Prefer matches reasonably close to proportional position when scores tie
                if score > best_score:
                    best_score = score
                    best_t = w_t
                    if score >= 3:
                        break

        if best_t is not None and (best_score >= 2 or (best_score == 1 and len(kws) > 0)):
            for pst in para_starts:
                if min_t <= pst <= max_t and abs(pst - best_t) <= 5.5:
                    best_t = pst
                    break
            anchored[i] = round(best_t, 2)
        else:
            # Snap to the paragraph start closest to the proportional beat default_starts[i]
            cand_paras = [pst for pst in para_starts if min_t <= pst <= max_t]
            if cand_paras:
                nearest_p = min(cand_paras, key=lambda p: abs(p - default_starts[i]))
                anchored[i] = round(nearest_p, 2)
            else:
                anchored[i] = round(max(min_t, min(max_t, default_starts[i])), 2)
        last_t = anchored[i]

    return anchored


def _prepare_reel_script(meta_payload: dict, script_tamil: str) -> str:
    """Build deterministic 9:16 Reel Tamil script shared by prep_lipsync and render_reel."""
    reel_script = (meta_payload.get("reel_script_tamil") or "").strip()
    if len(reel_script.split()) < 20:
        paras = [p.strip() for p in script_tamil.split("\n\n") if p.strip()]
        hook_p = paras[0] if paras else script_tamil[:240]
        mid_p = paras[2] if len(paras) > 2 else ""
        reel_script = (
            f"{hook_p}\n\n"
            f"{' '.join(mid_p.split()[:25])}\n\n"
            "இதன் முழு விளக்கத்தை The One Techie Tamil சேனலில் பாருங்கள், மறக்காமல் சப்ஸ்கிரைப் செய்யுங்கள்!"
        )
    reel_words = reel_script.split()
    if len(reel_words) > 75:
        reel_script = (
            " ".join(reel_words[:58])
            + " இதன் முழு விளக்கத்தை The One Techie Tamil சேனலில் பாருங்கள், சப்ஸ்கிரைப் செய்யுங்கள்!"
        )
    return reel_script


def _slice_host_audio_segments(
    scene_entries: list,
    total_dur: float,
    padded_wav: str,
    prep_dir: str,
    ffmpeg_bin: str,
) -> list:
    """Slice exact 16 kHz mono WAV segments for every host_studio window in scene_entries."""
    os.makedirs(prep_dir, exist_ok=True)
    segments = []
    host_idx = 0
    for s_idx, ent in enumerate(scene_entries):
        if ent.get("kind") != "host_studio":
            continue
        st = max(0.0, float(ent.get("start", 0.0)))
        en = float(scene_entries[s_idx + 1].get("start", total_dur)) if (s_idx + 1 < len(scene_entries)) else float(total_dur)
        dur = max(0.25, round(en - st, 3))
        seg_id = f"seg_{host_idx:03d}"
        wav_name = f"{seg_id}.wav"
        wav_abs = os.path.join(prep_dir, wav_name)
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-ss", f"{st:.3f}",
                "-t", f"{dur:.3f}",
                "-i", padded_wav,
                "-ar", "16000", "-ac", "1",
                wav_abs,
            ],
            check=True,
        )
        segments.append({
            "id": seg_id,
            "scene_idx": s_idx,
            "start": round(st, 3),
            "end": round(st + dur, 3),
            "dur": dur,
            "wav": wav_name,
            "crop_mode": ent.get("crop_mode", "studio_wide"),
            "host_cam": int(ent.get("host_cam", 1)),
        })
        host_idx += 1
    return segments


def apply_rendered_lipsync_clips(
    scene_entries: list,
    clips_dir: str,
    root_dir: str = ROOT,
    manifest_segments: list = None,
) -> int:
    """Swap host_studio entries to use rendered MuseTalk lip-sync clips and enable linear playback."""
    if not os.path.isdir(clips_dir):
        return 0
    matched = 0
    host_idx = 0
    for ent in scene_entries:
        if ent.get("kind") != "host_studio":
            continue
        st = float(ent.get("start", 0.0))
        seg_id = f"seg_{host_idx:03d}"
        if manifest_segments:
            best = min(manifest_segments, key=lambda m: abs(float(m.get("start", 0.0)) - st))
            if abs(float(best.get("start", 0.0)) - st) <= 0.25:
                seg_id = best.get("id", seg_id)
        clip_abs = os.path.join(clips_dir, f"{seg_id}.mp4")
        if os.path.exists(clip_abs) and os.path.getsize(clip_abs) > 1000:
            ent["video"] = os.path.relpath(clip_abs, root_dir).replace("\\", "/")
            ent["is_lipsync"] = True
            matched += 1
        host_idx += 1
    return matched


def _clean_editorial_ascii(text: str, max_len: int = 48) -> str:
    """Keep crisp English editorial copy + currency symbols (£$€₹), trimmed strictly on whole-word boundaries."""
    s = re.sub(r"[^\x20-\x7E£$€₹*]+", " ", str(text or ""))
    s = re.sub(r"\s+", " ", s).strip(" -|•:,;!?")
    if len(s) <= max_len:
        return s
    words = s.split()
    out = []
    for w in words:
        cand = " ".join(out + [w])
        if len(cand) > max_len:
            break
        out.append(w)
    if out:
        res = " ".join(out).strip(" -|•:,;")
        # Close unbalanced '*' highlight marker if word trim split inside *keyword*
        if res.count("*") % 2 == 1:
            res = res.replace("*", "")
        return res
    return s[:max_len].strip()


def _split_stamp_tag_and_title(stamp_raw: str, idx: int) -> tuple:
    """Split a scene stamp like 'UK HOME OFFICE - 2026 DATA' or 'LONDON • THE SCANDAL' into distinct (pill_tag, headline)."""
    cleaned = re.sub(r"[^\x20-\x7E£$€₹•\-–—:|]+", " ", str(stamp_raw or ""))
    cleaned = re.sub(r"\s+", " ", cleaned).strip()
    parts = [p.strip(" -|•:,;") for p in re.split(r"\s*(?:•|\||:|—|–|\s-\s)\s*", cleaned) if p.strip(" -|•:,;")]
    if len(parts) >= 2:
        p_tag = _clean_editorial_ascii(parts[0], 18) or f"STEP {idx + 1}"
        p_title = _clean_editorial_ascii(" ".join(parts[1:]), 24) or p_tag
        return (p_tag, p_title)
    single = _clean_editorial_ascii(cleaned, 24) or f"BEAT {idx + 1}"
    m_yr = re.search(r"\b(20\d{2})\b", single)
    if m_yr and single != m_yr.group(1):
        rem = _clean_editorial_ascii(single.replace(m_yr.group(1), ""), 22)
        if rem:
            return (m_yr.group(1), rem)
    return (f"STEP {idx + 1}", single)


def _safe_english_section_title(meta_payload: dict, scenes_meta: list, slot_num: int) -> str:
    """Derive a 100% pure-English headline for list cards — NEVER strip Tamil out of a bilingual YouTube title."""
    raw_yt_title = str(meta_payload.get("title") or "").split("|")[0].strip()
    # Only use YouTube title if it contains ZERO Tamil script characters (otherwise stripping Tamil leaves '40% ! 15 PR')
    if raw_yt_title and not re.search(r"[\u0B80-\u0BFF]", raw_yt_title):
        cand = _clean_editorial_ascii(raw_yt_title, 34)
        if len(re.findall(r"[A-Za-z]{3,}", cand)) >= 2:
            return cand.upper()
    if scenes_meta:
        sc_pick = scenes_meta[min(len(scenes_meta) - 1, slot_num * max(1, len(scenes_meta) // 3))]
        _, st_head = _split_stamp_tag_and_title(sc_pick.get("stamp", ""), slot_num)
        if st_head and len(st_head) >= 5:
            return st_head.upper()
    defaults = ("KEY FACTS & BREAKDOWN", "POLICY & SYSTEM IMPACT", "CRITICAL TAKEAWAYS", "WHAT CHANGES NEXT")
    return defaults[slot_num % len(defaults)]


def _extract_editorial_card_cues_from_script(script_tamil: str, api_key: str) -> list:
    """Stage 2 fallback for already-drafted issues missing pure-English editorial_card_cues in META_JSON."""
    if not api_key or not (script_tamil or "").strip():
        return []
    prompt = (
        "Extract 3 to 4 Vox/newspaper-style 100% PURE ENGLISH editorial explainer cards from this Tamil video script, "
        "spread evenly across early, middle, and late sections of the script. "
        "Every card MUST match what is actually spoken at its trigger_word! "
        "Return strict JSON: {\"editorial_card_cues\": [...]}.\n"
        "Include a mix of:\n"
        "1) kind='counter': {\"kind\": \"counter\", \"trigger_word\": \"<exact number/word in script>\", "
        "\"tag\": \"<2-3 word English tag max 18 chars>\", \"start_val\": 41472, \"end_val\": 25636, \"prefix\": \"\", \"suffix\": \"\", "
        "\"before_tag\": \"2025 TOTAL\", \"before_value\": \"41,472\", \"before_subtitle\": \"Previous annual total\", "
        "\"subtitle\": \"Arrivals fell by *38%* in 2026\"}\n"
        "2) kind='list': {\"kind\": \"list\", \"trigger_word\": \"<exact word/number in script>\", "
        "\"tag\": \"<2-3 word English tag>\", \"title\": \"<2-4 word pure English headline max 30 chars, ZERO Tamil>\", "
        "\"items\": [\"3 to 4 crisp English bullets matching THAT exact paragraph with *keyword* wrapped in asterisks\"]}\n"
        "3) kind='timeline': {\"kind\": \"timeline\", \"trigger_word\": \"<exact word/number in script>\", "
        "\"tag\": \"KEY TIMELINE\", \"cards\": [{\"tag\": \"<short date/phase max 14 chars>\", "
        "\"title\": \"<2-3 word English headline max 20 chars>\", \"body\": \"<4-7 word English fact matching that phase>\"} (3 items)]}\n\n"
        f"SCRIPT:\n{script_tamil[:6500]}"
    )
    try:
        models = discover_gemini_text_models(api_key)
    except Exception:
        return []
    for model in models[:3]:
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={api_key}"
        payload = {
            "contents": [{"role": "user", "parts": [{"text": prompt}]}],
            "generationConfig": {"temperature": 0.2, "responseMimeType": "application/json", "maxOutputTokens": 2048},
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
            raw_text = body["candidates"][0]["content"]["parts"][0]["text"]
            parsed = _parse_llm_json(raw_text)
            cues = [c for c in (parsed.get("editorial_card_cues") or []) if isinstance(c, dict) and c.get("kind") in ("counter", "list", "timeline")]
            if cues:
                print(f"[✓] Stage 2 extracted {len(cues[:4])} spoken-synced English editorial_card_cues via {model}")
                return cues[:4]
        except Exception as e:
            print(f"Stage 2 editorial_card_cues fallback ({model}) note: {e}")
    return []


def _find_spoken_time_for_editorial_cue(
    cue: dict,
    aligned_words: list,
    speech_delay: float,
    min_time: float = 0.0,
) -> float:
    """Find the exact spoken timestamp (seconds) in `aligned_words` for an `editorial_card_cues` item."""
    if not aligned_words or not isinstance(cue, dict):
        return -1.0
    trig = str(cue.get("trigger_word") or "").strip().lower().strip(".,!?\"'()[]")
    trig_digits = re.sub(r"[^\d.]", "", trig).strip(".")
    # Count digit frequencies across script so repeated headline numbers (e.g. '20,000') don't misfire in intro
    num_freq: dict = {}
    for _s0, _e0, w0 in aligned_words:
        d0 = re.sub(r"[^\d.]", "", str(w0 or "")).strip(".")
        if len(re.sub(r"[^\d]", "", d0)) >= 2:
            num_freq[d0] = num_freq.get(d0, 0) + 1

    cue_nums = []
    for v in (cue.get("end_val"), cue.get("start_val"), cue.get("before_value"), cue.get("subtitle")):
        for rn in re.findall(r"\d[\d,]*(?:\.\d+)?", str(v or "")):
            cn = rn.replace(",", "")
            if len(re.sub(r"[^\d]", "", cn)) >= 2 and cn not in {"2024", "2025", "2026", "2027"} and cn not in cue_nums:
                cue_nums.append(cn)
    for st, _en, w in aligned_words:
        wt = float(st) + speech_delay
        if wt < min_time:
            continue
        w_clean = str(w or "").lower().strip(".,!?\"'()[]")
        w_digits = re.sub(r"[^\d.]", "", w_clean).strip(".")
        if trig_digits and len(trig_digits) >= 2 and w_digits == trig_digits and num_freq.get(trig_digits, 1) <= 3:
            return wt
        if trig and len(trig) >= 3 and not trig.isdigit() and w_clean and (trig in w_clean or w_clean in trig):
            return wt
    # Secondary match on distinctive English keywords inside list items / timeline titles
    item_kws = []
    for it_raw in list(cue.get("items") or []) + [
        f"{c.get('title', '')} {c.get('body', '')}" for c in (cue.get("cards") or []) if isinstance(c, dict)
    ]:
        for kw_tok in re.findall(r"[A-Za-z]{4,}", str(it_raw or "")):
            kl = kw_tok.lower()
            if kl not in {"with", "from", "that", "this", "into", "over", "under", "year", "years", "rule", "rules", "plan"} and kl not in item_kws:
                item_kws.append(kl)
    for st, _en, w in aligned_words:
        wt = float(st) + speech_delay
        if wt < min_time:
            continue
        w_clean = re.sub(r"[^a-z]", "", str(w or "").lower())
        if len(w_clean) >= 4 and w_clean in item_kws:
            return wt
    if cue_nums:
        rare_nums = [n for n in cue_nums if num_freq.get(n, 1) <= 3] or cue_nums
        for st, _en, w in aligned_words:
            wt = float(st) + speech_delay
            if wt < min_time:
                continue
            w_digits = re.sub(r"[^\d.]", "", str(w or "")).strip(".")
            if w_digits in rare_nums:
                return wt
    return -1.0


def _compute_editorial_card_duration(kind: str, cue: dict = None, item_count: int = 3) -> float:
    """Compute generous viewer reading duration (6.5s–9.0s) so every bullet/card has >= 3.6s post-reveal hold."""
    if kind == "counter":
        has_before = bool(isinstance(cue, dict) and str(cue.get("before_value") or "").strip())
        return 7.2 if has_before else 6.5
    if kind == "list":
        n = len([x for x in ((cue or {}).get("items") or []) if str(x).strip()]) if isinstance(cue, dict) else item_count
        if n <= 2:
            return 7.4
        if n == 3:
            return 8.2
        return 8.8
    if kind == "timeline":
        n = len([x for x in ((cue or {}).get("cards") or []) if x]) if isinstance(cue, dict) else item_count
        return 9.0 if n >= 4 else 8.4
    return 7.6


def _expand_scene_slot_for_card(
    scene_entries: list,
    slot_idx: int,
    target_dur: float,
    total_dur: float,
) -> float:
    """Extend `scene_entries[slot_idx]` to `target_dur` seconds without breaking lip-sync audio alignment."""
    if slot_idx < 0 or slot_idx >= len(scene_entries):
        return target_dur
    slot_st = float(scene_entries[slot_idx].get("start", 0.0))
    max_end = max(slot_st + 3.8, float(total_dur) - 10.0)
    desired_end = round(min(max_end, slot_st + float(target_dur)), 2)

    k = slot_idx + 1
    while k < len(scene_entries):
        ent_k = scene_entries[k]
        k_st = float(ent_k.get("start", total_dur))
        if k_st >= desired_end - 0.05:
            break
        v_k = str(ent_k.get("video") or "").lower()
        # Stop before another rendered motion card or bumper
        if ent_k.get("kind") in ("news_bumper", "explainer_card") or "news_bumper" in v_k or "cloud_motion_clips" in v_k:
            desired_end = round(max(slot_st + 3.8, k_st), 2)
            break
        k_end = float(scene_entries[k + 1].get("start", total_dur)) if (k + 1 < len(scene_entries)) else float(total_dur)
        rem_after = k_end - desired_end
        if rem_after < 1.6 and not ent_k.get("is_lipsync"):
            # Swallow tiny non-lipsync micro-cut completely so the card holds undisturbed
            scene_entries.pop(k)
            continue
        if rem_after < 0.8 and ent_k.get("is_lipsync"):
            # Swallow completely covered lip-sync tail rather than leaving a 0.3s flash cut
            scene_entries.pop(k)
            continue
        shift = round(desired_end - k_st, 3)
        ent_k["start"] = round(desired_end, 2)
        if ent_k.get("is_lipsync") and shift > 0.01:
            ent_k["media_offset"] = round(float(ent_k.get("media_offset", 0.0) or 0.0) + shift, 3)
        break

    actual_end = float(scene_entries[slot_idx + 1].get("start", total_dur)) if (slot_idx + 1 < len(scene_entries)) else float(total_dur)
    return round(max(3.8, actual_end - slot_st), 2)


def _find_cold_open_bumper_split_point(
    aligned_words: list,
    tts_chunks: list,
    voice_dur: float,
) -> float:
    """Locate the cleanest sentence-ending silence pause after the cold-open hook (6.0s–16.0s raw VO time)."""
    if voice_dur < 24.0:
        return -1.0
    hi_bound = min(16.5, max(12.5, voice_dur * 0.36))
    lo_bound = 5.8

    best_t = -1.0
    best_score = -1e9

    if aligned_words and len(aligned_words) >= 6:
        for i in range(len(aligned_words) - 1):
            st_i, en_i, w_i = aligned_words[i]
            st_nxt, _en_nxt, _w_nxt = aligned_words[i + 1]
            en_f = float(en_i)
            nxt_f = float(st_nxt)
            if not (lo_bound <= en_f <= hi_bound):
                continue
            gap = max(0.0, nxt_f - en_f)
            w_str = str(w_i or "").strip()
            has_sent_end = w_str.endswith((".", "?", "!", "।"))
            has_clause_end = w_str.endswith((",", ";", ":", "—", "–"))
            # Require either an explicit sentence end or a genuine acoustic breath/pause (>= 0.16s)
            if not has_sent_end and gap < 0.16:
                continue
            eff_gap = min(1.35, gap)
            mid_t = 0.5 * (en_f + min(en_f + 1.4, nxt_f))
            score = (eff_gap * 3.2) + (3.8 if has_sent_end else (0.5 if has_clause_end else 0.0)) - 0.14 * abs(mid_t - 10.0)
            if score > best_score:
                best_score = score
                best_t = round(mid_t, 3)

    if best_t < 0.0 and tts_chunks:
        for ch in tts_chunks:
            ch_end = float(ch.get("end", 0.0) or 0.0)
            if lo_bound <= ch_end <= hi_bound:
                cand_t = round(ch_end, 3)
                sc = -abs(cand_t - 10.0)
                if sc > best_score:
                    best_score = sc
                    best_t = cand_t

    return best_t


def _measure_bumper_duration(root_dir: str, default_dur: float = 3.0) -> tuple:
    """Ensure `assets/news_bumper.mp4` exists and return `(bumper_rel, bumper_abs, bumper_dur)`."""
    bumper_rel = "assets/news_bumper.mp4"
    bumper_abs = os.path.join(root_dir, bumper_rel)
    if not os.path.isfile(bumper_abs):
        try:
            if root_dir not in sys.path:
                sys.path.insert(0, root_dir)
            from src.make_bumper import render_news_bumper
            render_news_bumper(output_path=bumper_abs, duration=default_dur, fps=25)
        except Exception as _be:
            print(f"Note: Could not auto-render {bumper_rel}: {_be}")
    if not os.path.isfile(bumper_abs):
        return bumper_rel, bumper_abs, 0.0
    b_dur = default_dur
    try:
        from build_story_video import get_audio_duration
        import imageio_ffmpeg
        b_dur = round(float(get_audio_duration(imageio_ffmpeg.get_ffmpeg_exe(), bumper_abs)), 2)
    except Exception:
        try:
            from moviepy import VideoFileClip
            with VideoFileClip(bumper_abs) as _bvc:
                if getattr(_bvc, "duration", 0.0):
                    b_dur = round(float(_bvc.duration), 2)
        except Exception:
            b_dur = default_dur
    return bumper_rel, bumper_abs, (b_dur if b_dur >= 1.5 else default_dur)


def _splice_bumper_silence_into_voiceover(
    mp3_path: str,
    script_tamil: str,
    aligned_words: list,
    story_ass_path: str,
    align_cache_path: str,
    speech_delay: float,
    voice_dur: float,
    root_dir: str,
    ffmpeg_bin: str,
) -> dict:
    """Pause the host's voiceover at the cold-open sentence boundary by splicing `bumper_dur` of silence,
    shifting post-bumper word/chunk/ASS timestamps so `news_bumper.mp4` plays cleanly with its music."""
    info = {
        "spliced": False,
        "bumper_rel": "assets/news_bumper.mp4",
        "bumper_start": -1.0,
        "bumper_dur": 0.0,
        "voice_dur": voice_dur,
        "aligned_words": aligned_words,
    }
    if not mp3_path or not os.path.isfile(mp3_path) or voice_dur < 24.0:
        return info

    bumper_rel, bumper_abs, bumper_dur = _measure_bumper_duration(root_dir)
    if bumper_dur <= 0.0 or not os.path.isfile(bumper_abs):
        return info

    sha_path = mp3_path + ".sha256"
    cur_sha = ""
    if os.path.isfile(sha_path):
        try:
            with open(sha_path, encoding="utf-8") as _shf:
                cur_sha = _shf.read().strip()
        except Exception:
            cur_sha = ""

    meta_sidecar = mp3_path + ".bumper.json"
    if os.path.isfile(meta_sidecar):
        try:
            with open(meta_sidecar, encoding="utf-8") as _msf:
                prev = json.load(_msf)
            if prev.get("spliced") and (not cur_sha or prev.get("script_sha256") == cur_sha):
                info["spliced"] = True
                info["bumper_rel"] = prev.get("bumper_rel", bumper_rel)
                info["bumper_start"] = float(prev["bumper_start"])
                info["bumper_dur"] = float(prev["bumper_dur"])
                print(
                    f"[✓] Reusing voice-paused news bumper slot at {info['bumper_start']:.2f}s "
                    f"({info['bumper_dur']:.2f}s silence already spliced)"
                )
                return info
        except Exception:
            pass

    chunks_path = mp3_path + ".chunks.json"
    tts_chunks = _load_tts_chunks_or_default(script_tamil, voice_dur, chunks_path)
    t_split_vo = _find_cold_open_bumper_split_point(aligned_words or [], tts_chunks, voice_dur)
    if t_split_vo < 5.0:
        return info

    tmp_mp3 = mp3_path + ".bumper_tmp.mp3"
    fade_st = max(0.0, t_split_vo - 0.018)
    filt = (
        f"[0:a]atrim=0:{t_split_vo:.3f},afade=t=out:st={fade_st:.3f}:d=0.018,asetpts=PTS-STARTPTS[a0];"
        f"anullsrc=r=24000:cl=mono,atrim=0:{bumper_dur:.3f},asetpts=PTS-STARTPTS[asil];"
        f"[0:a]atrim=start={t_split_vo:.3f},asetpts=PTS-STARTPTS,afade=t=in:st=0:d=0.018[a1];"
        f"[a0][asil][a1]concat=n=3:v=0:a=1[aout]"
    )
    try:
        subprocess.run(
            [
                ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                "-i", mp3_path,
                "-filter_complex", filt,
                "-map", "[aout]",
                "-c:a", "libmp3lame", "-b:a", "192k",
                tmp_mp3,
            ],
            check=True,
        )
        os.replace(tmp_mp3, mp3_path)
    except Exception as _sp_err:
        print(f"Note: Voiceover bumper silence splice skipped ({_sp_err})")
        if os.path.exists(tmp_mp3):
            try:
                os.remove(tmp_mp3)
            except OSError:
                pass
        return info

    new_voice_dur = round(voice_dur + bumper_dur, 3)
    shifted_words = []
    for st_w, en_w, txt_w in (aligned_words or []):
        st_f, en_f = float(st_w), float(en_w)
        if st_f >= t_split_vo - 0.02:
            shifted_words.append([round(st_f + bumper_dur, 3), round(en_f + bumper_dur, 3), txt_w])
        else:
            shifted_words.append([round(min(st_f, t_split_vo), 3), round(min(en_f, t_split_vo), 3), txt_w])

    if os.path.isfile(chunks_path):
        try:
            with open(chunks_path, encoding="utf-8") as _chf:
                raw_ch = json.load(_chf)
            if isinstance(raw_ch, list):
                for ch in raw_ch:
                    if isinstance(ch, dict):
                        cs = float(ch.get("start", 0.0) or 0.0)
                        ce = float(ch.get("end", 0.0) or 0.0)
                        if cs >= t_split_vo - 0.02:
                            ch["start"] = round(cs + bumper_dur, 3)
                            ch["end"] = round(ce + bumper_dur, 3)
                        elif ce > t_split_vo:
                            ch["end"] = round(ce + bumper_dur, 3)
                with open(chunks_path, "w", encoding="utf-8") as cf:
                    json.dump(raw_ch, cf, ensure_ascii=False, indent=2)
        except Exception:
            pass

    t_bumper_abs = round(t_split_vo + speech_delay, 2)
    if shifted_words and story_ass_path:
        try:
            ass_font = "Nirmala UI" if sys.platform == "win32" else "Noto Sans Tamil UI"
            ass_header = (
                "[Script Info]\nScriptType: v4.00+\nPlayResX: 1920\nPlayResY: 1080\nWrapStyle: 2\nScaledBorderAndShadow: yes\n\n"
                "[V4+ Styles]\n"
                "Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
                f"Style: YouTubeSub,{ass_font},54,&H00FFFFFF,&H0000E6FF,&H00080C16,&H90000000,-1,0,0,0,100,100,0,0,1,5.0,2.0,2,80,80,60,1\n\n"
                "[Events]\nFormat: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
            )
            dlg = _aligned_words_to_ass_dialogues(
                shifted_words,
                style_name="YouTubeSub",
                max_words_per_group=6,
                max_chars_per_group=52,
                lead_in_sec=0.05,
                min_words_per_group=3,
                min_group_sec=0.9,
            )
            if speech_delay > 0.005:
                dlg = _shift_ass_dialogue_lines(dlg, speech_delay)
            with open(story_ass_path, "w", encoding="utf-8") as af:
                af.write(ass_header + "\n".join(dlg) + "\n")
            _suppress_ass_subtitles_in_window(story_ass_path, t_bumper_abs, t_bumper_abs + bumper_dur)
        except Exception as _ass_err:
            print(f"Note: ASS regenerate after bumper splice note ({_ass_err})")

    if shifted_words and align_cache_path:
        try:
            import hashlib as _hl_b
            new_sig = _hl_b.sha256(f"{script_tamil}|{new_voice_dur:.2f}|{speech_delay:.2f}".encode("utf-8")).hexdigest()[:16]
            with open(align_cache_path, "w", encoding="utf-8") as acf:
                json.dump({"hash": new_sig, "words": shifted_words}, acf, ensure_ascii=False)
        except Exception:
            pass

    sidecar_payload = {
        "spliced": True,
        "script_sha256": cur_sha,
        "split_vo_sec": t_split_vo,
        "bumper_rel": bumper_rel,
        "bumper_start": t_bumper_abs,
        "bumper_dur": bumper_dur,
    }
    try:
        with open(meta_sidecar, "w", encoding="utf-8") as sf:
            json.dump(sidecar_payload, sf, ensure_ascii=False, indent=2)
    except Exception:
        pass

    print(
        f"[✓] Paused host voiceover at {t_bumper_abs:.2f}s and spliced {bumper_dur:.2f}s silence for news_bumper.mp4 music"
    )
    info.update(
        {
            "spliced": True,
            "bumper_rel": bumper_rel,
            "bumper_start": t_bumper_abs,
            "bumper_dur": bumper_dur,
            "voice_dur": new_voice_dur,
            "aligned_words": shifted_words,
        }
    )
    return info


def _suppress_ass_subtitles_in_window(ass_path: str, win_start: float, win_end: float) -> int:
    """Trim or remove burned-in ASS subtitle Dialogue lines overlapping `[win_start, win_end]` (e.g. 3s newsroom bumper)."""
    if not ass_path or not os.path.isfile(ass_path) or win_end <= win_start:
        return 0
    try:
        with open(ass_path, "r", encoding="utf-8") as f:
            lines = f.readlines()
    except Exception:
        return 0
    def _parse_ass_ts(ts: str) -> float:
        p = ts.strip().split(":")
        return int(p[0]) * 3600 + int(p[1]) * 60 + float(p[2])

    adjusted = 0
    new_lines = []
    for ln in lines:
        if not ln.startswith("Dialogue:"):
            new_lines.append(ln)
            continue
        parts = ln.split(",", 9)
        if len(parts) < 10:
            new_lines.append(ln)
            continue
        try:
            st = _parse_ass_ts(parts[1])
            en = _parse_ass_ts(parts[2])
        except Exception:
            new_lines.append(ln)
            continue
        if en <= win_start or st >= win_end:
            new_lines.append(ln)
            continue
        adjusted += 1
        # Completely inside bumper window -> drop subtitle during masthead sting
        if st >= win_start - 0.15 and en <= win_end + 0.15:
            continue
        if st < win_start and en > win_start:
            if win_start - st >= 0.25:
                p_pre = list(parts)
                p_pre[2] = _format_ass_clock(win_start - 0.04)
                new_lines.append(",".join(p_pre))
        if st < win_end and en > win_end:
            if en - win_end >= 0.25:
                p_post = list(parts)
                p_post[1] = _format_ass_clock(win_end + 0.04)
                new_lines.append(",".join(p_post))
    if adjusted:
        try:
            with open(ass_path, "w", encoding="utf-8") as f:
                f.writelines(new_lines)
        except Exception:
            pass
    return adjusted


def _parse_numeric_stat(text: str):
    """Parse `(prefix, value_num, suffix)` from an editorial stat string like '£17.5M' or '10 YEARS'."""
    m = re.search(r"([£$€₹]?)\s*(\d+(?:,\d{3})*(?:\.\d+)?)\s*([%A-Za-z+]*)", str(text or ""))
    if not m:
        return None
    pref = m.group(1) or ""
    raw_num = m.group(2).replace(",", "")
    val = float(raw_num) if "." in raw_num else int(raw_num)
    suff = (" " + m.group(3).upper()) if (m.group(3) and len(m.group(3)) > 2) else (m.group(3) or "")
    return (pref, val, suff)


def _apply_editorial_cards_and_bumper(
    scene_entries: list,
    meta_payload: dict,
    aligned_story_words: list,
    speech_delay: float,
    total_dur: float,
    root_dir: str,
    motion_clips_dir: str,
    script_tamil: str = "",
    story_ass_path: str = "",
) -> dict:
    """Wire assets/news_bumper.mp4 + spoken-synced Vox/Rimaz editorial cards (src/editorial_cards.py) into Stage 2."""
    stats = {"bumper_inserted": False, "bumper_start": -1.0, "cards_rendered": 0, "rendered_files": []}
    if not scene_entries or total_dur < 20.0:
        return stats

    if root_dir not in sys.path:
        sys.path.insert(0, root_dir)

    try:
        import numpy as _np
        from src.editorial_cards import _make_video_clip, counter_card, pinned_timeline, pip_circle, torn_paper_list
        from src.make_bumper import render_news_bumper
        try:
            from moviepy import VideoFileClip
        except ImportError:
            from moviepy.editor import VideoFileClip  # type: ignore
    except Exception as _imp_err:
        print(f"Note: Editorial cards/bumper pass skipped ({_imp_err})")
        return stats

    # 1) Insert newsroom intro bumper (if not already inserted upstream with a voiceover pause!)
    existing_bumper = next(
        (e for e in scene_entries if e.get("kind") == "news_bumper" or "news_bumper" in str(e.get("video") or "")),
        None,
    )
    bumper_rel = "assets/news_bumper.mp4"
    bumper_abs = os.path.join(root_dir, bumper_rel)
    if existing_bumper is not None:
        stats["bumper_inserted"] = True
        stats["bumper_start"] = round(float(existing_bumper.get("start", 0.0)), 2)
    else:
        if not os.path.isfile(bumper_abs):
            try:
                render_news_bumper(output_path=bumper_abs, duration=3.0, fps=25)
            except Exception as _be:
                print(f"Note: Could not auto-render {bumper_rel}: {_be}")

        if os.path.isfile(bumper_abs):
            bumper_dur = 3.0
            try:
                with VideoFileClip(bumper_abs) as _bvc:
                    if getattr(_bvc, "duration", 0.0) and float(_bvc.duration) >= 1.5:
                        bumper_dur = round(float(_bvc.duration), 2)
            except Exception:
                bumper_dur = 3.0
            for idx_b, ent in enumerate(scene_entries):
                if ent.get("is_host"):
                    continue
                st_b = float(ent.get("start", 0.0))
                nxt_b = float(scene_entries[idx_b + 1]["start"]) if idx_b + 1 < len(scene_entries) else float(total_dur)
                if st_b >= 6.0 and (nxt_b - st_b) >= bumper_dur + 2.2:
                    scene_entries[idx_b]["start"] = round(st_b + bumper_dur, 2)
                    scene_entries.insert(
                        idx_b,
                        {
                            "start": round(st_b, 2),
                            "kind": "news_bumper",
                            "video": bumper_rel,
                            "crop_mode": "wide",
                            "show_stamp": False,
                        },
                    )
                    stats["bumper_inserted"] = True
                    stats["bumper_start"] = round(st_b, 2)
                    if story_ass_path:
                        _suppress_ass_subtitles_in_window(story_ass_path, st_b, st_b + bumper_dur)
                    print(f"[✓] Inserted {bumper_dur:.2f}s newsroom intro bumper at {st_b:.2f}s -> {bumper_rel}")
                    break

    # 2) Collect all eligible B-roll slots (avoid early opening hook; expand slot to full reading budget when rendered)
    min_card_st = 26.0 if total_dur >= 120.0 else 18.0
    if stats["bumper_start"] > 0:
        min_card_st = max(min_card_st, stats["bumper_start"] + 10.0)
    seen_vids = set()
    all_broll_slots = []
    repeated_broll_slots = []
    for idx_e, ent in enumerate(scene_entries):
        v_rel = str(ent.get("video") or "")
        if ent.get("is_host") or ent.get("kind") == "host_studio" or not v_rel:
            continue
        if "cloud_motion_clips" in v_rel or "news_bumper" in v_rel or "lipsync_clips" in v_rel:
            continue
        st_e = float(ent.get("start", 0.0))
        nxt_e = float(scene_entries[idx_e + 1]["start"]) if idx_e + 1 < len(scene_entries) else float(total_dur)
        dur_e = nxt_e - st_e
        is_rep = v_rel in seen_vids
        seen_vids.add(v_rel)
        if dur_e >= 3.2 and min_card_st <= st_e <= total_dur - 18.0:
            slot_tup = (idx_e, st_e, dur_e, is_rep)
            all_broll_slots.append(slot_tup)
            if is_rep and dur_e >= 3.6:
                repeated_broll_slots.append((idx_e, st_e, dur_e))

    if not all_broll_slots:
        return stats

    # 3) Load or extract spoken-synced pure-English editorial_card_cues
    ed_cues = [
        c for c in (meta_payload.get("editorial_card_cues") or [])
        if isinstance(c, dict) and c.get("kind") in ("counter", "list", "timeline")
    ]
    if not ed_cues and "editorial_card_cues" not in meta_payload and script_tamil:
        ed_cues = _extract_editorial_card_cues_from_script(
            script_tamil, os.environ.get("GEMINI_API_KEY", "").strip()
        )

    # Pair cues with their closest spoken B-roll slot (with >=14s spacing between cards so viewers aren't rushed)
    planned_renders = []  # list of (slot_idx, slot_st, slot_dur, cue_or_none, fallback_slot_num)
    used_slot_indices = set()
    chosen_starts = []
    if ed_cues:
        for cue in ed_cues[:4]:
            t_spoken = _find_spoken_time_for_editorial_cue(
                cue, aligned_story_words or [], speech_delay, min_time=min_card_st
            )
            avail = [
                s for s in all_broll_slots
                if s[0] not in used_slot_indices and all(abs(s[1] - cs) >= 14.0 for cs in chosen_starts)
            ]
            if not avail:
                break
            if t_spoken >= 0.0:
                best_s = min(avail, key=lambda s: abs(s[1] - t_spoken) - (2.5 if s[3] else 0.0))
                if abs(best_s[1] - t_spoken) > 34.0:
                    continue
            else:
                rep_avail = [s for s in avail if s[3]] or avail
                best_s = rep_avail[0]
            used_slot_indices.add(best_s[0])
            chosen_starts.append(best_s[1])
            planned_renders.append((best_s[0], best_s[1], best_s[2], cue, len(planned_renders)))
    else:
        if not repeated_broll_slots:
            return stats
        if len(repeated_broll_slots) <= 4:
            chosen_slots = repeated_broll_slots
        else:
            step_f = (len(repeated_broll_slots) - 1) / 3.0
            chosen_slots = [repeated_broll_slots[int(round(i * step_f))] for i in range(4)]
        for s_num, (s_idx, s_st, s_dur) in enumerate(chosen_slots):
            planned_renders.append((s_idx, s_st, s_dur, None, s_num))

    if not planned_renders:
        return stats
    # Render and expand in reverse slot order so extending a card slot never shifts earlier planned slot indices
    planned_renders.sort(key=lambda r: r[0], reverse=True)

    # Locate a live presenter clip (prefer MuseTalk lip-synced segment, else studio host video) for pip_circle
    presenter_vid_abs = None
    for ent in scene_entries:
        v_rel = str(ent.get("video") or "")
        if "lipsync_clips" in v_rel:
            cand = os.path.join(root_dir, v_rel)
            if os.path.isfile(cand):
                presenter_vid_abs = cand
                break
    if not presenter_vid_abs:
        for fallback_name in (
            "unmasked_host_studio_cam2_1080p.mp4",
            "unmasked_host_studio_1080p.mp4",
            "masked_host_studio_cam2_1080p.mp4",
            "masked_host_studio_1080p.mp4",
        ):
            cand = os.path.join(root_dir, "pipeline", "assets", "studio_host", fallback_name)
            if os.path.isfile(cand):
                presenter_vid_abs = cand
                break

    fact_callouts = [_clean_editorial_ascii(x, 54) for x in (meta_payload.get("fact_callouts") or []) if _clean_editorial_ascii(x, 54)]
    host_beats = [b for b in (meta_payload.get("host_beats") or []) if isinstance(b, dict)]
    scenes_meta = [s for s in (meta_payload.get("scenes") or []) if isinstance(s, dict)]

    os.makedirs(motion_clips_dir, exist_ok=True)
    host_vfc = None
    host_clip_for_pip = None
    try:
        if presenter_vid_abs:
            try:
                host_vfc = VideoFileClip(presenter_vid_abs)
                _ = host_vfc.get_frame(0.0)
                host_clip_for_pip = host_vfc
            except Exception as _vfc_err:
                print(f"Note: VideoFileClip reader fallback activated ({_vfc_err})")
                if host_vfc is not None:
                    try:
                        host_vfc.close()
                    except Exception:
                        pass
                    host_vfc = None
                for poster_name in ("unmasked_host_cam2_poster.jpg", "unmasked_host_poster.jpg", "masked_host_cam2_poster.jpg"):
                    p_cand = os.path.join(root_dir, "pipeline", "assets", "studio_host", poster_name)
                    if os.path.isfile(p_cand):
                        p_arr = _np.asarray(Image.open(p_cand).convert("RGB"))
                        host_clip_for_pip = _make_video_clip(lambda _t, _a=p_arr: _a, duration=10.0, fps=25)
                        break

        for card_slot_num, (slot_idx, slot_st, raw_slot_dur, cue_obj, fb_num) in enumerate(planned_renders):
            c_kind_hint = (
                str(cue_obj.get("kind") or "").strip()
                if cue_obj is not None
                else ("counter" if fb_num == 0 else ("timeline" if fb_num == 2 else "list"))
            )
            desired_card_dur = _compute_editorial_card_duration(c_kind_hint, cue_obj)
            slot_dur = _expand_scene_slot_for_card(scene_entries, slot_idx, desired_card_dur, total_dur)

            # Compress item reveal window into the first ~44% of `slot_dur` so viewers get >= 3.8s static reading hold!
            reveal_budget = max(1.6, min(3.2, slot_dur * 0.42))
            local_fw = [
                {"word": str(w), "start": round(float(wst) + speech_delay - slot_st, 3)}
                for wst, _wen, w in (aligned_story_words or [])
                if slot_st <= (float(wst) + speech_delay) <= (slot_st + reveal_budget)
            ]
            slot_host_clip = host_clip_for_pip
            pip_badge = pip_circle(slot_host_clip, size=246, border_color="#F7D117") if slot_host_clip is not None else None
            clip_obj = None
            ed_tag = ""

            if cue_obj is not None:
                c_kind = str(cue_obj.get("kind") or "").strip()
                c_tag = _clean_editorial_ascii(cue_obj.get("tag") or "KEY BRIEFING", 22) or "KEY BRIEFING"
                c_src = _clean_editorial_ascii(cue_obj.get("source") or "", 46)
                if c_kind == "counter" and cue_obj.get("end_val") is not None:
                    try:
                        sv = float(str(cue_obj.get("start_val", 0)).replace(",", ""))
                        ev = float(str(cue_obj.get("end_val", 0)).replace(",", ""))
                        if sv.is_integer():
                            sv = int(sv)
                        if ev.is_integer():
                            ev = int(ev)
                        b_val = _clean_editorial_ascii(cue_obj.get("before_value") or "", 20) or None
                        b_sub = _clean_editorial_ascii(cue_obj.get("before_subtitle") or "", 40) if b_val else None
                        clip_obj = counter_card(
                            tag=c_tag,
                            start_val=sv,
                            end_val=ev,
                            prefix=str(cue_obj.get("prefix") or "")[:6],
                            suffix=str(cue_obj.get("suffix") or "")[:12],
                            draw_circle=True,
                            duration=slot_dur,
                            subtitle=_clean_editorial_ascii(cue_obj.get("subtitle") or "", 48),
                            source=c_src,
                            before_tag=_clean_editorial_ascii(cue_obj.get("before_tag") or "BEFORE", 18) if b_val else None,
                            before_value=b_val,
                            before_subtitle=b_sub,
                            fps=25,
                            pip_clip=pip_badge,
                        )
                        ed_tag = "counter"
                    except Exception:
                        clip_obj = None
                elif c_kind == "list":
                    c_items = [_clean_editorial_ascii(x, 44) for x in (cue_obj.get("items") or []) if _clean_editorial_ascii(x, 44)]
                    if len(c_items) >= 2:
                        c_title = _clean_editorial_ascii(cue_obj.get("title") or "", 34)
                        if not c_title or re.search(r"[\u0B80-\u0BFF]", str(cue_obj.get("title") or "")):
                            c_title = _safe_english_section_title(meta_payload, scenes_meta, card_slot_num)
                        # Cap at 3 crisp bullets so viewers can comfortably read all points alongside Tamil narration
                        use_items = c_items[:3]
                        n_it = len(use_items)
                        def_ts = [round(0.22 + i * (reveal_budget / max(1, n_it)), 2) for i in range(n_it)]
                        clip_obj = torn_paper_list(
                            tag=c_tag,
                            title=c_title,
                            items=use_items,
                            timestamps=local_fw if len(local_fw) >= n_it else def_ts,
                            duration=slot_dur,
                            source=c_src or None,
                            fps=25,
                            pip_clip=pip_badge,
                        )
                        ed_tag = "list"
                elif c_kind == "timeline":
                    raw_tcards = [x for x in (cue_obj.get("cards") or []) if isinstance(x, dict)]
                    tl_clean = []
                    for ti, tc in enumerate(raw_tcards[:4]):
                        ttag = _clean_editorial_ascii(tc.get("tag") or f"STEP {ti + 1}", 16) or f"STEP {ti + 1}"
                        ttit = _clean_editorial_ascii(tc.get("title") or "", 24)
                        tbod = _clean_editorial_ascii(tc.get("body") or "", 46)
                        if ttit:
                            tl_clean.append({"tag": ttag, "title": ttit, "body": tbod})
                    if len(tl_clean) >= 2:
                        def_ts = [round(0.20 + i * (reveal_budget / max(1, len(tl_clean))), 2) for i in range(len(tl_clean))]
                        clip_obj = pinned_timeline(
                            cards=tl_clean,
                            timestamps=def_ts,
                            duration=slot_dur,
                            tag=c_tag,
                            fps=25,
                            pip_clip=pip_badge,
                        )
                        ed_tag = "timeline"

            # Deterministic clean fallback when no LLM editorial_card_cues were provided (e.g. offline tests)
            if clip_obj is None and cue_obj is None and fb_num == 0:
                beat_cmp = next(
                    (b for b in host_beats if _parse_numeric_stat(b.get("after", "")) is not None),
                    None,
                )
                parsed_after = _parse_numeric_stat(beat_cmp.get("after", "")) if beat_cmp else None
                parsed_before = _parse_numeric_stat(beat_cmp.get("before", "")) if beat_cmp else None
                if parsed_after is None:
                    for fc in fact_callouts:
                        p_fc = _parse_numeric_stat(fc)
                        if p_fc is not None:
                            parsed_after = p_fc
                            break
                if parsed_after is not None:
                    pref, end_v, suff = parsed_after
                    start_v = parsed_before[1] if (parsed_before is not None and parsed_before[1] != end_v) else 0
                    before_txt = _clean_editorial_ascii(beat_cmp.get("before", ""), 20) if (beat_cmp and beat_cmp.get("before")) else None
                    sub_txt = _clean_editorial_ascii(
                        (beat_cmp.get("fact") if beat_cmp else "") or (fact_callouts[0] if fact_callouts else "Key verified figure"),
                        46,
                    )
                    clip_obj = counter_card(
                        tag="KEY FIGURE",
                        start_val=start_v,
                        end_val=end_v,
                        prefix=pref,
                        suffix=suff,
                        draw_circle=True,
                        duration=slot_dur,
                        subtitle=sub_txt,
                        before_tag="BEFORE" if before_txt else None,
                        before_value=before_txt,
                        before_subtitle="Previous baseline figure" if before_txt else None,
                        fps=25,
                        pip_clip=pip_badge,
                    )
                    ed_tag = "counter"

            if clip_obj is None and cue_obj is None and fb_num in (0, 1, 3):
                list_items = []
                for b in host_beats:
                    for bl in (b.get("bullets") or []):
                        c_bl = _clean_editorial_ascii(bl, 52)
                        if c_bl and c_bl not in list_items:
                            list_items.append(c_bl)
                if fb_num == 3 and len(fact_callouts) >= 6:
                    list_items = fact_callouts[3:6]
                elif len(list_items) < 3 and len(fact_callouts) >= 3:
                    for fc_extra in fact_callouts:
                        if fc_extra not in list_items:
                            list_items.append(fc_extra)
                        if len(list_items) >= 3:
                            break
                elif len(list_items) < 2:
                    list_items = fact_callouts[:3]
                if len(list_items) >= 2:
                    clip_obj = torn_paper_list(
                        tag="KEY BREAKDOWN",
                        title=_safe_english_section_title(meta_payload, scenes_meta, fb_num),
                        items=list_items[:3],
                        timestamps=local_fw if len(local_fw) >= 3 else [0.22, round(reveal_budget * 0.48, 2), round(reveal_budget * 0.88, 2)],
                        duration=slot_dur,
                        fps=25,
                        pip_clip=pip_badge,
                    )
                    ed_tag = "list"

            if clip_obj is None and cue_obj is None and fb_num == 2 and len(scenes_meta) >= 3:
                tl_cards = []
                pick_idxs = [0, len(scenes_meta) // 2, len(scenes_meta) - 1]
                for pi in pick_idxs:
                    p_tag, p_title = _split_stamp_tag_and_title(scenes_meta[pi].get("stamp", ""), len(tl_cards))
                    fc_body = fact_callouts[pi] if pi < len(fact_callouts) else ""
                    tl_cards.append({
                        "tag": p_tag,
                        "title": p_title,
                        "body": _clean_editorial_ascii(fc_body, 46),
                    })
                clip_obj = pinned_timeline(
                    cards=tl_cards,
                    timestamps=[0.20, round(reveal_budget * 0.48, 2), round(reveal_budget * 0.88, 2)],
                    duration=slot_dur,
                    tag="STORY TIMELINE",
                    fps=25,
                    pip_clip=pip_badge,
                )
                ed_tag = "timeline"

            if clip_obj is not None:
                ed_rel = f"output/cloud_motion_clips/editorial_{card_slot_num + 1:02d}_{ed_tag}.mp4"
                ed_abs = os.path.join(root_dir, ed_rel)
                try:
                    clip_obj.write_videofile(
                        ed_abs,
                        fps=25,
                        codec="libx264",
                        audio=False,
                        preset="fast",
                        ffmpeg_params=["-pix_fmt", "yuv420p"],
                        logger=None,
                    )
                    if os.path.isfile(ed_abs) and os.path.getsize(ed_abs) > 5000:
                        scene_entries[slot_idx]["video"] = ed_rel
                        scene_entries[slot_idx]["kind"] = "explainer_card"
                        scene_entries[slot_idx]["crop_mode"] = "wide"
                        stats["cards_rendered"] += 1
                        stats["rendered_files"].append(ed_rel)
                        print(f"[✓] Placed spoken-synced Editorial '{ed_tag}' card ({slot_dur:.1f}s) at {slot_st:.1f}s (slot #{slot_idx}) -> {ed_rel}")
                finally:
                    try:
                        clip_obj.close()
                    except Exception:
                        pass
    except Exception as _ed_err:
        print(f"Note: Editorial card pass note: {_ed_err}")
    finally:
        if host_vfc is not None:
            try:
                host_vfc.close()
            except Exception:
                pass

    return stats


def run_render_stage(issue_number: int, render_only: bool = False, target: str = "all", prep_only: bool = False):
    lipsync_mode = prep_only or (os.environ.get("USE_LIPSYNC", "").strip() == "1")
    comments = list_issue_comments(issue_number)
    script_tamil = ""
    meta_payload = None

    for c in comments:
        body = c.get("body", "")
        sm = re.search(r"<!-- SCRIPT_START -->\s*([\s\S]*?)\s*<!-- SCRIPT_END -->", body)
        mm = re.search(r"<!-- META_JSON_START -->\s*([\s\S]*?)\s*<!-- META_JSON_END -->", body)
        if sm:
            raw_script = sm.group(1).strip()
            raw_script = re.sub(r"^```(?:text)?\s*\n?", "", raw_script)
            raw_script = re.sub(r"\n?```\s*$", "", raw_script)
            script_tamil = raw_script.strip()
        if mm:
            meta_payload = json.loads(mm.group(1).strip())

    # Check if the user pasted a custom script directly inside their command comment (ignoring markdown image tags/links)
    latest_comment = os.environ.get("COMMENT_BODY", "").strip()
    for cmd_prefix in ("/approve", "/lipsync", "/direct_lipsync", "/render_lipsync", "/preview_lipsync"):
        if latest_comment.lower().startswith(cmd_prefix):
            extra = latest_comment[len(cmd_prefix) :].strip()
            extra_clean = re.sub(r"!\[[^\]]*\]\([^\)]+\)|<img\b[^>]*>|https?://\S+", "", extra).strip()
            if len(extra_clean) > 80:
                script_tamil = extra_clean
            break

    if not script_tamil or not meta_payload:
        raise RuntimeError("Could not find draft Tamil script or metadata in Issue comments.")

    img_urls = extract_issue_image_urls(comments, latest_comment)
    uploaded_videos, uploaded_imgs = download_issue_media(img_urls) if img_urls else ([], [])
    has_moving_video = len(uploaded_videos) >= 1

    # Option A: If user uploaded 1+ moving video AND 1+ photo, the photo is automatically the Custom Thumbnail!
    # Or if user uploaded 7 photos without video, photo #7 is the Custom Thumbnail.
    if has_moving_video and len(uploaded_imgs) >= 1:
        has_uploaded_thumb = True
        custom_thumb_img = uploaded_imgs[-1]
        n_uploaded_scenes = 6
    else:
        has_uploaded_thumb = len(uploaded_imgs) >= 7
        custom_thumb_img = uploaded_imgs[6] if has_uploaded_thumb else None
        n_uploaded_scenes = 6 if has_moving_video else min(6, len(uploaded_imgs))

    gemini_tts_voice = os.environ.get("GEMINI_TTS_VOICE", "Enceladus").strip() or "Enceladus"
    voice_tone_label = "Friendly Conversational" if gemini_tts_voice in ("Enceladus", "Charon", "Puck") else "Conversational"
    active_voice_label = (
        f"Google AI Studio Gemini TTS ('{gemini_tts_voice}' - {voice_tone_label})"
        if os.environ.get("GEMINI_API_KEY", "").strip()
        else (
            f"ElevenLabs Tamil ({os.environ.get('ELEVENLABS_VOICE_ID', DEFAULTELEVENLABS_VOICE_ID if 'DEFAULT_ELEVENLABS_VOICE_ID' in globals() else 'ZofX6WAg9ztroizmikb1')})"
            if os.environ.get("ELEVENLABS_API_KEY", "").strip()
            else "ta-SG-AnbuNeural"
        )
    )
    media_status_str = (
        f"**`{len(uploaded_videos)} moving animation video(s)`**"
        if has_moving_video
        else f"**`{n_uploaded_scenes}/6` uploaded scene picture(s)**"
    )

    # Post initial confirmation comment only once (from render_full, prep_lipsync, or all)
    if target in ("all", "full") and not prep_only:
        post_issue_comment(
            issue_number,
            f"⏳ **Confirmed!** Found {media_status_str}"
            f"{' + **Custom Thumbnail Photo**' if has_uploaded_thumb else ''}. "
            f"Generating **`{active_voice_label}`** voiceover, rendering 12-beat `1920×1080` animated deep-dive video + YouTube Short + Instagram Reel, and uploading to **The One Techie Tamil**...",
        )
    elif prep_only:
        post_issue_comment(
            issue_number,
            f"🎙️ **Preparing Lip-Sync Voice Bundle!** Found {media_status_str}. "
            f"Generating **`{active_voice_label}`** voiceover and slicing exact host segments for Colab GPU...",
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
    flat_thumb = os.path.join(OUT_DIR, "cloud_thumbnail.jpg")
    music_path = os.path.join(OUT_DIR, "assets", "bg_music_thriller.wav")
    raw_mp4 = os.path.join(OUT_DIR, "cloud_raw.mp4")
    final_mp4 = os.path.join(OUT_DIR, "cloud.mp4")
    reel_mp4 = os.path.join(OUT_DIR, "cloud_reel.mp4")
    reel_meta_path = os.path.join(OUT_DIR, "cloud_reel_metadata.json")

    ensure_thriller_music(music_path)

    raw_scenes = (meta_payload.get("scenes") or [])[:8]
    while len(raw_scenes) < 6:
        raw_scenes.append(
            {
                "stamp": "THE ONE TECHIE TAMIL",
                "motion": "zoom_in",
                "image_prompt": "Modern glass cityscape and technology workspace in daylight",
            }
        )

    n_target_scenes = len(raw_scenes)
    fact_callouts = list(meta_payload.get("fact_callouts") or [])[:n_target_scenes]
    while len(fact_callouts) < n_target_scenes:
        fact_callouts.append(raw_scenes[len(fact_callouts)].get("stamp", f"KEY FACT {len(fact_callouts)+1}")[:34])

    alt_motions = {
        "zoom_in": "pan_right",
        "pan_right": "drama_push",
        "drama_push": "pan_left",
        "pan_left": "zoom_out",
        "zoom_out": "zoom_in",
    }
    ffmpeg_bin = shutil.which("ffmpeg")
    if not ffmpeg_bin:
        import imageio_ffmpeg
        ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    base_scene_images = []
    base_scene_videos = []
    n_scenes = len(raw_scenes)
    total_beats = n_scenes * 2

    # Prepare per-scene video clips if user uploaded 1 combined moving video (Option A) or multiple video clips
    prepared_scene_vids = [""] * n_scenes
    if len(uploaded_videos) == 1:
        master_vpath = os.path.join(scenes_dir, "master_upload.mp4")
        with open(master_vpath, "wb") as vf:
            vf.write(uploaded_videos[0])
        master_dur = _probe_audio_duration_sec(ffmpeg_bin, master_vpath)
        print(f"Uploaded master moving video duration: {master_dur:.1f}s")
        if master_dur >= 12.0:
            seg_dur = master_dur / n_scenes
            for i in range(n_scenes):
                seg_rel = f"output/cloud_story_scenes/scene_{i+1:02d}.mp4"
                seg_abs = os.path.join(ROOT, seg_rel)
                st_sec = i * seg_dur
                subprocess.run(
                    [
                        ffmpeg_bin, "-y",
                        "-ss", f"{st_sec:.2f}",
                        "-t", f"{max(2.0, min(8.0, seg_dur)):.2f}",
                        "-i", master_vpath,
                        "-an",
                        "-c:v", "libx264", "-preset", "veryfast", "-crf", "20", "-pix_fmt", "yuv420p",
                        seg_abs,
                    ],
                    capture_output=True,
                )
                if os.path.exists(seg_abs) and os.path.getsize(seg_abs) > 1000:
                    prepared_scene_vids[i] = seg_rel
                else:
                    prepared_scene_vids[i] = "output/cloud_story_scenes/master_upload.mp4"
        else:
            shared_rel = "output/cloud_story_scenes/scene_01.mp4"
            shared_abs = os.path.join(ROOT, shared_rel)
            shutil.copy(master_vpath, shared_abs)
            for i in range(n_scenes):
                prepared_scene_vids[i] = shared_rel
    elif len(uploaded_videos) > 1:
        for i in range(n_scenes):
            v_rel = f"output/cloud_story_scenes/scene_{i+1:02d}.mp4"
            v_abs = os.path.join(ROOT, v_rel)
            with open(v_abs, "wb") as vf:
                vf.write(uploaded_videos[i % len(uploaded_videos)])
            prepared_scene_vids[i] = v_rel

    varied_motions = ["zoom_in", "pan_right", "drama_push", "pan_left", "zoom_out", "drama_push"]
    for i, sc in enumerate(raw_scenes):
        img_rel = f"output/cloud_story_scenes/scene_{i+1:02d}.png"
        img_abs = os.path.join(ROOT, img_rel)
        vid_rel = prepared_scene_vids[i]
        vid_abs = os.path.join(ROOT, vid_rel) if vid_rel else ""

        if vid_rel and os.path.exists(vid_abs):
            poster_im = _extract_video_poster_rgb(ffmpeg_bin, vid_abs, seek_sec=0.5 + (i * 0.2))
            poster_im.save(img_abs, "PNG")
            print(f"Scene {i+1}: using moving animation clip {vid_rel} (+ poster {img_rel})")
        elif i < len(uploaded_imgs) and not has_moving_video and not has_uploaded_thumb:
            fit_cover_rgb(uploaded_imgs[i], 1920, 1080).save(img_abs, "PNG")
            print(f"Using user-uploaded picture #{i+1} for Scene {i+1} -> {img_abs}")
        else:
            generate_cartoon_scene(sc.get("image_prompt", ""), img_abs, i + 1, sc.get("stamp", ""))

        base_scene_images.append(img_rel)
        base_scene_videos.append(vid_rel)

    # =========================================================================
    # PART A: RENDER FULL 1080p STORY VIDEO (if target is 'all' or 'full')
    # =========================================================================
    if target in ("all", "full"):
        script_tamil_tts = clean_script_for_tts(script_tamil, keep_expressions=False, expand_acronyms=True)
        script_tamil_tts = _enforce_documentary_script(script_tamil_tts)
        script_tamil = clean_script_for_tts(script_tamil)
        script_tamil = _enforce_documentary_script(script_tamil)
        with open(script_path, "w", encoding="utf-8") as f:
            f.write(script_tamil)

        voice_dur, mid_sub_time, intro_sub_time = _get_or_generate_tts(script_tamil_tts, mp3_path, srt_path, ffmpeg_bin)
        print(f"Generated full voiceover ({voice_dur:.1f}s), raw intro-sub at {intro_sub_time:.1f}s, raw mid-sub at {mid_sub_time:.1f}s")

        # Immediate 00:00 Hook Start (no 4s silent opening disclaimer; subtle 1.8s disclaimer pill appears at 4.5s)
        disc_end = 0.0
        speech_delay = 0.20

        # Build 16:9 Widescreen Animated Subtitles FIRST (shifted by +speech_delay so zero captions appear during disclaimer)
        import hashlib as _hashlib
        story_ass_path = os.path.join(OUT_DIR, "cloud_story.ass")
        align_cache_path = os.path.join(OUT_DIR, "cloud_aligned_words.json")
        align_sig = _hashlib.sha256(f"{script_tamil}|{voice_dur:.2f}|{speech_delay:.2f}".encode("utf-8")).hexdigest()[:16]
        aligned_story_words = None
        if os.path.exists(align_cache_path) and os.path.exists(story_ass_path):
            try:
                with open(align_cache_path, encoding="utf-8") as cf:
                    cached_align = json.load(cf)
                if cached_align.get("hash") == align_sig and isinstance(cached_align.get("words"), list):
                    aligned_story_words = cached_align["words"]
                    print(f"[✓] Loaded cached ForcedAligner words ({len(aligned_story_words)} words) & ASS -> skipping ForcedAligner!")
            except Exception as e:
                print(f"Note: could not load aligner cache ({e})")

        if aligned_story_words is None:
            _, aligned_story_words = build_16_9_story_ass(
                script_tamil,
                voice_dur,
                story_ass_path,
                chunks_json=mp3_path + ".chunks.json",
                audio_path=mp3_path,
                ffmpeg_bin=ffmpeg_bin,
                return_aligned_words=True,
                speech_delay=speech_delay,
            )
            if aligned_story_words:
                try:
                    with open(align_cache_path, "w", encoding="utf-8") as cf:
                        json.dump({"hash": align_sig, "words": aligned_story_words}, cf, ensure_ascii=False)
                except Exception as e:
                    print(f"Note: could not save aligner cache ({e})")
        if aligned_story_words:
            intro_sub_time, mid_sub_time = _refine_cue_times_from_aligned_words(
                aligned_story_words, voice_dur, intro_sub_time, mid_sub_time
            )
            print(f"[✓] Refined raw cue timestamps from acoustic alignment: intro-sub={intro_sub_time:.1f}s, mid-sub={mid_sub_time:.1f}s")

        # Pause host voiceover cleanly at the cold-open sentence boundary so news_bumper.mp4 plays with its own music!
        bumper_splice = _splice_bumper_silence_into_voiceover(
            mp3_path=mp3_path,
            script_tamil=script_tamil,
            aligned_words=aligned_story_words or [],
            story_ass_path=story_ass_path,
            align_cache_path=align_cache_path,
            speech_delay=speech_delay,
            voice_dur=voice_dur,
            root_dir=ROOT,
            ffmpeg_bin=ffmpeg_bin,
        )
        if bumper_splice.get("spliced"):
            voice_dur = float(bumper_splice["voice_dur"])
            aligned_story_words = bumper_splice["aligned_words"]
            _b_split_vo = float(bumper_splice["bumper_start"]) - speech_delay
            _b_dur = float(bumper_splice["bumper_dur"])
            if intro_sub_time >= _b_split_vo:
                intro_sub_time += _b_dur
            if mid_sub_time >= _b_split_vo:
                mid_sub_time += _b_dur

        # Shift timeline duration and subscribe callout timestamps by +speech_delay
        total_dur = voice_dur + speech_delay
        if intro_sub_time >= 0:
            intro_sub_time += speech_delay
        if mid_sub_time >= 0:
            mid_sub_time += speech_delay
        print(f"[✓] Generated 16:9 HarfBuzz ASS Subtitles (speech starts at {speech_delay:.2f}s, intro-sub={intro_sub_time:.1f}s, mid-sub={mid_sub_time:.1f}s) -> {story_ass_path}")

        disc_vid_rel = "pipeline/assets/studio_host/disclaimer_intro_1080p.mp4"
        if lipsync_mode:
            _uh_c2 = (
                "pipeline/assets/studio_host/unmasked_host_studio_cam2_1080p.mp4",
                "pipeline/assets/studio_host/unmasked_host_studio_cam2_matte_1080p.mp4",
                "pipeline/assets/studio_host/unmasked_host_cam2_poster.jpg",
            )
            host_cam_rel_map = {1: _uh_c2, 2: _uh_c2, 3: _uh_c2, 4: _uh_c2}
            available_cams = [2]
        else:
            host_cam_rel_map = {
                1: (
                    "pipeline/assets/studio_host/masked_host_studio_1080p.mp4",
                    "pipeline/assets/studio_host/masked_host_studio_matte_1080p.mp4",
                    "pipeline/assets/studio_host/masked_host_poster.jpg",
                ),
                2: (
                    "pipeline/assets/studio_host/masked_host_studio_cam2_1080p.mp4",
                    "pipeline/assets/studio_host/masked_host_studio_cam2_matte_1080p.mp4",
                    "pipeline/assets/studio_host/masked_host_cam2_poster.jpg",
                ),
                3: (
                    "pipeline/assets/studio_host/masked_host_studio_cam3_1080p.mp4",
                    "pipeline/assets/studio_host/masked_host_studio_cam3_matte_1080p.mp4",
                    "pipeline/assets/studio_host/masked_host_cam3_poster.jpg",
                ),
                4: (
                    "pipeline/assets/studio_host/masked_host_studio_cam4_1080p.mp4",
                    "pipeline/assets/studio_host/masked_host_studio_cam4_matte_1080p.mp4",
                    "pipeline/assets/studio_host/masked_host_cam4_poster.jpg",
                ),
            }
            available_cams = [cid for cid, (vp, _, _) in host_cam_rel_map.items() if os.path.exists(os.path.join(ROOT, vp))] or [1]
        content_type = _detect_content_type(f"{meta_payload.get('title', '')}\n{script_tamil}", meta_payload)
        story_hdr = STORY_HEADERS.get(content_type, STORY_HEADERS["general"])
        for _si, _sc_obj in enumerate(raw_scenes):
            _sc_obj["stamp"] = _clean_stamp(_sc_obj.get("stamp", ""), _si, content_type)
        cooldown = OverlayCooldown(30.0)

        raw_itv = str((meta_payload.get("infographic_data") or {}).get("in_this_video_tag") or "").strip()
        if not raw_itv or _TEMPLATE_STAMP_RE.search(raw_itv):
            # Never show internal 'ACT 3' labels to viewers; use thumbnail topic hook or first story beat
            raw_itv = (
                str(meta_payload.get("thumbnail_left_text") or "").strip()
                or (str(fact_callouts[0]) if fact_callouts else "")
                or STORY_BEATS.get(content_type, STORY_BEATS["general"])[0]
            )
        itv_tag = _clean_stamp(raw_itv, 0, content_type)
        if len(itv_tag) > 30:
            itv_tag = itv_tag[:30].rsplit(" ", 1)[0].strip() or itv_tag[:30]
        itv_tag = itv_tag or STORY_BEATS.get(content_type, STORY_BEATS["general"])[0]
        # Keep IN THIS VIDEO pill number consistent with cold-open hook number (ignoring opening date dateline e.g. 21, 2026)
        if aligned_story_words:
            _co_nums = []
            _prev_w = ""
            _month_re = re.compile(r"(?:ஜனவரி|பெப்ரவரி|மார்ச்|ஏப்ரல்|மே|ஜூன்|ஜூலை|ஆகஸ்ட்|செப்டம்பர்|அக்டோபர்|நவம்பர்|டிசம்பர்|jan|feb|mar|apr|may|jun|jul|aug|sep|oct|nov|dec)", re.IGNORECASE)
            for _st_c, _et_c, _w_c in aligned_story_words[:45]:
                if float(_st_c) > 12.0:
                    break
                _ws = str(_w_c or "").strip()
                if float(_st_c) >= 2.2 and not _month_re.search(_prev_w):
                    for _nm in re.findall(r"\b(\d{2,4})\b", _ws):
                        if not re.match(r"^202\d$", _nm) and _nm not in _co_nums:
                            _co_nums.append(_nm)
                _prev_w = _ws
            _pill_num = re.search(r"\b(\d{2,4})\b", itv_tag)
            if _pill_num and _co_nums and _pill_num.group(1) not in _co_nums:
                itv_tag = itv_tag.replace(_pill_num.group(1), _co_nums[0], 1)

        def _build_host_graphic(mode: str, title: str, sub: str = "", trend_down: bool = False) -> dict:
            t_str = str(title or story_hdr["fact"])
            s_str = str(sub or "")
            if OverlayCooldown._key(s_str) == OverlayCooldown._key(t_str):
                s_str = ""
            combined_up = f"{t_str} {s_str}".upper()
            is_down = trend_down or any(
                k in combined_up for k in ("DROP", "BAN", "CRASH", "FALL", "CUT", "DOWN", "RISK", "LOSS", "CRISIS", "DECLINE")
            )
            return {
                "mode": mode,
                "title": t_str,
                "sub": s_str,
                "before_header": story_hdr["before"],
                "after_header": story_hdr["after"],
                "bullets_header": story_hdr["bullets"],
                "trend_down": is_down,
                "color": [239, 68, 68] if is_down else [56, 189, 248],
            }

        def _make_host_entry(
            start_sec: float,
            cam_num: int = 1,
            crop_mode: str = "studio_wide",
            in_this_video: str = "",
            host_graphic: dict = None,
        ) -> dict:
            cid = cam_num if cam_num in available_cams else available_cams[(cam_num - 1) % len(available_cams)]
            vp, mp, ip = host_cam_rel_map[cid]
            ent = {
                "start": round(start_sec, 2),
                "kind": "host_studio",
                "host_cam": cid,
                "video": vp,
                "matte": mp,
                "image": ip,
                "crop_mode": crop_mode,
            }
            if in_this_video:
                ent["in_this_video"] = in_this_video
            if host_graphic:
                ent["host_graphic"] = host_graphic
            return ent

        # 3-Pillar Documentary Choreography (Zero mid-roll interruptions):
        # 1) Cold Open + 1-line transition (<= 18s): Mask Man with spoken-synced documentary callouts (NO welcome/subscribe)
        # 2) 6 Google Flow B-roll clips (13-14s max each)
        # 3) HyperFrames (HTML+GSAP) motion-graphic explainers + cutouts filling body
        intro_spoken_end = disc_end + 11.5
        if aligned_story_words:
            for _st, _et, _w in aligned_story_words[:75]:
                if any(tok in str(_w or "") for tok in ("டீகோட்", "பின்னால்", "செய்வோம்")):
                    intro_spoken_end = max(intro_spoken_end, float(_et) + speech_delay + 0.35)
                if "டீகோட்" in str(_w or "") or "செய்வோம்" in str(_w or ""):
                    intro_spoken_end = float(_et) + speech_delay + 0.35
                    break
        _b_active = bool(bumper_splice.get("spliced") and float(bumper_splice.get("bumper_start", -1.0)) > 0.0)
        _b_st_abs = float(bumper_splice["bumper_start"]) if _b_active else -1.0
        _b_dur_abs = float(bumper_splice["bumper_dur"]) if _b_active else 0.0
        _b_en_abs = round(_b_st_abs + _b_dur_abs, 2) if _b_active else -1.0
        _max_intro_cap = 24.5 if _b_active else 18.0
        _min_intro_floor = (_b_en_abs + (5.2 if lipsync_mode else 3.4)) if _b_active else (disc_end + 8.0)
        intro_end = round(min(_max_intro_cap, max(_min_intro_floor, intro_spoken_end)), 2)

        outro_total = 8.0
        outro_start = max(intro_end + 12.0, total_dur - outro_total)
        mid_anchor = outro_start
        mid_host_dur = 0.0
        mid_host_end = outro_start

        def _sc_item(idx_sc, crop_mode="wide", with_callout=False):
            sc_obj = raw_scenes[idx_sc]
            base_mot = sc_obj.get("motion") or varied_motions[idx_sc % len(varied_motions)]
            mot = alt_motions.get(base_mot, "pan_right") if crop_mode == "tight" else base_mot
            return {
                "kind": "scene_video",
                "image": base_scene_images[idx_sc],
                "video": base_scene_videos[idx_sc],
                "motion": mot,
                "crop_mode": crop_mode,
                "stamp": sc_obj.get("stamp", "THE ONE TECHIE TAMIL") if crop_mode == "wide" else "",
                "callout": str(fact_callouts[idx_sc])[:38] if with_callout else "",
            }

        # Keep the 6 Google Flow scene videos in exact chronological upload order (1..6) matching fact_callouts & host_beats
        tts_chunks_for_sync = _load_tts_chunks_or_default(script_tamil, voice_dur, mp3_path + ".chunks.json")
        scene_starts = _find_script_synced_scene_starts(
            raw_scenes,
            fact_callouts,
            aligned_story_words or [],
            tts_chunks_for_sync,
            speech_delay,
            intro_end,
            mid_anchor,
            mid_host_end,
            outro_start,
        )
        print(f"[✓] Script-synced {n_scenes} Google Flow scene start times: {scene_starts}")

        host_beats = meta_payload.get("host_beats") or []
        intro_stat, _, intro_stamp_m, _ = _match_spoken_callout_and_beat(
            aligned_story_words or [],
            speech_delay,
            disc_end,
            intro_end,
            fact_callouts,
            host_beats,
            raw_scenes,
            0,
            itv_tag,
        )
        intro_stamp = intro_stamp_m or (raw_scenes[0].get("stamp", itv_tag) if raw_scenes else itv_tag)
        intro_bullets = [itv_tag, intro_stat, str(fact_callouts[1]) if len(fact_callouts) > 1 else itv_tag]
        scene_entries = []
        def _extract_spoken_sync_context(w_start: float, w_end: float, fallback_callout: str) -> str:
            """Strict after-script sync: extract spoken number+unit ONLY inside [w_start, w_end] (zero lookahead)."""
            if not aligned_story_words:
                return fallback_callout
            lo = max(0.0, w_start - speech_delay - 0.5)
            hi = max(lo + 0.5, w_end - speech_delay)
            toks = [str(w or "").strip(".,!?") for st, _et, w in aligned_story_words if lo <= float(st) <= hi]
            spoken_line = " ".join(toks)
            m_yr = re.search(r"\b(\d+)\s*(?:வருஷ|ஆண்டு|year|years|yr|yrs)", spoken_line, re.IGNORECASE)
            if m_yr:
                num_s = m_yr.group(1)
                if num_s not in fallback_callout:
                    return f"{num_s} YEARS"
                return fallback_callout
            m_mo = re.search(r"\b(\d+)\s*(?:மாத|மாச|month|months)", spoken_line, re.IGNORECASE)
            if m_mo and m_mo.group(1) not in fallback_callout:
                return f"{m_mo.group(1)} MONTHS"
            m_pct = re.search(r"(\d[\d,\.]*%)", spoken_line)
            if m_pct and m_pct.group(1).rstrip("%") not in fallback_callout:
                return m_pct.group(1)
            m_cur = re.search(r"(?:£|\$|€|₹)\s*(\d[\d,\.]*)", spoken_line)
            if m_cur and m_cur.group(1).replace(",", "") not in fallback_callout.replace(",", ""):
                return m_cur.group(0).replace(" ", "")
            m_pnd = re.search(r"\b(\d[\d,\.]*)\s*(?:பவுண்|pound|pounds)", spoken_line, re.IGNORECASE)
            if m_pnd and m_pnd.group(1).replace(",", "") not in fallback_callout.replace(",", ""):
                return f"£{m_pnd.group(1)}"
            return fallback_callout

        # Cold Open -> Voice-Paused News Bumper (with stinger music) -> Host Resumes Speaking!
        _intro_step = 5.5 if lipsync_mode else 2.5
        _intro_guard = 1.5 if lipsync_mode else 0.6
        intro_cut_idx = 0
        host_beat_counter = 0
        seen_behind_texts = set()

        def _append_host_beats_in_window(win_a: float, win_b: float):
            nonlocal intro_cut_idx, host_beat_counter
            cur_t_h = round(win_a, 2)
            while cur_t_h < win_b - _intro_guard or cur_t_h == round(win_a, 2):
                if cur_t_h >= win_b - 0.35:
                    break
                cam_i = available_cams[host_beat_counter % len(available_cams)]
                hg_i = _extract_strict_spoken_behind_text(
                    aligned_story_words or [], speech_delay, cur_t_h, min(win_b, cur_t_h + _intro_step), seen_behind_texts
                )
                scene_entries.append(
                    _make_host_entry(
                        cur_t_h,
                        cam_num=cam_i,
                        crop_mode="studio_wide" if (intro_cut_idx % 2 == 0) else "studio_closeup",
                        in_this_video=itv_tag if (intro_cut_idx == 0) else "",
                        host_graphic=hg_i,
                    )
                )
                host_beat_counter += 1
                cur_t_h = round(cur_t_h + _intro_step, 2)
                intro_cut_idx += 1

        if _b_active:
            _append_host_beats_in_window(disc_end, _b_st_abs)
            scene_entries.append(
                {
                    "start": round(_b_st_abs, 2),
                    "kind": "news_bumper",
                    "video": bumper_splice["bumper_rel"],
                    "crop_mode": "wide",
                    "show_stamp": False,
                }
            )
            _append_host_beats_in_window(_b_en_abs, intro_end)
        else:
            _append_host_beats_in_window(disc_end, intro_end)

        motion_clips_dir = os.path.join(OUT_DIR, "cloud_motion_clips")
        broll_dir = os.path.join(OUT_DIR, "cloud_broll_photos")
        os.makedirs(motion_clips_dir, exist_ok=True)
        os.makedirs(broll_dir, exist_ok=True)
        try:
            from motion_templates.render_motion_clip import render_hyperframes_clip
        except Exception:
            render_hyperframes_clip = None
        used_hf_styles = set()
        hf_cues_meta = list(meta_payload.get("hyperframe_cues") or [])
        if "tamil_card_cues" not in meta_payload:
            tamil_card_cues_meta = _extract_tamil_card_cues_from_script(
                script_tamil, os.environ.get("GEMINI_API_KEY", "").strip()
            )
        else:
            tamil_card_cues_meta = list(meta_payload.get("tamil_card_cues") or [])
        used_tamil_card_idxs = set()
        hf_pending_tasks = []

        def _queue_visual_hf(hf_t: float, hf_style: str, hf_cfg: dict, idx_sc: int, suffix: str = "a", hf_dur: float = 3.8):
            if hf_style not in _TAMIL_CARD_STYLES:
                used_hf_styles.add(hf_style)
            hf_rel = f"output/cloud_motion_clips/visual_{idx_sc + 1:02d}_{suffix}_{hf_style}.mp4"
            hf_abs = os.path.join(ROOT, hf_rel)
            entry_idx = len(scene_entries)
            scene_entries.append({"start": hf_t, **_sc_item(idx_sc, "tight", False)})
            hf_pending_tasks.append({
                "entry_idx": entry_idx,
                "cur_t": hf_t,
                "hc_idx": idx_sc,
                "hf_style": hf_style,
                "hf_cfg": hf_cfg,
                "hf_abs": hf_abs,
                "hf_rel": hf_rel,
                "hf_dur": float(hf_dur),
            })
            print(f"[✓] Script-synced HyperFrame '{hf_style}' ({hf_dur:.1f}s) locked at {hf_t:.2f}s (Scene {idx_sc + 1})")

        # Flow-First + Script-Synced Zero-Text Visual HyperFrames Documentary Body:
        # 6 uploaded Google Flow clips + quick 2.5s rotating cuts across all 4 Masked Host cameras
        # + 3.8s pure-visual 3D HyperFrames locked to exact ForcedAligner spoken cue timestamps (up to 2 on long >45s scenes).
        for idx_sc in range(n_scenes):
            sc_st = scene_starts[idx_sc]
            next_boundary = outro_start if idx_sc == n_scenes - 1 else scene_starts[idx_sc + 1]
            slot_span = max(6.0, next_boundary - sc_st)
            slot_end = round(sc_st + slot_span, 2)

            # 1) Primary Google Flow B-roll clip (wide + brief story-beat stamp)
            scene_entries.append({"start": round(sc_st, 2), **_sc_item(idx_sc, "wide", False)})

            if slot_span >= 14.0:
                img_pool = [
                    os.path.join(ROOT, base_scene_images[(idx_sc + off) % len(base_scene_images)])
                    for off in range(min(4, len(base_scene_images)))
                ]
                tc_match = (
                    _find_synced_tamil_card_cue(
                        aligned_story_words or [],
                        speech_delay,
                        sc_st + 5.0,
                        slot_end - 2.0,
                        used_tamil_card_idxs,
                        tamil_cues=tamil_card_cues_meta,
                        card_dur=None,
                    )
                    if render_hyperframes_clip
                    else None
                )
                synced_hf_dur = 3.8
                if tc_match is not None:
                    hf_t, hf_style, hf_cfg, tc_idx, synced_hf_dur = tc_match
                    used_tamil_card_idxs.add(tc_idx)
                    synced_cue = (hf_t, hf_style, hf_cfg)
                else:
                    synced_cue = (
                        _find_script_synced_hf_cue(
                            aligned_story_words or [],
                            speech_delay,
                            sc_st + 5.5,
                            slot_end - 2.5,
                            used_hf_styles,
                            cues_list=hf_cues_meta,
                            idx_sc=idx_sc,
                            fallback_imgs=img_pool,
                            broll_dir=broll_dir,
                            content_type=content_type,
                        )
                        if (render_hyperframes_clip and os.environ.get("ENABLE_3D_HYPERFRAMES", "0").strip() == "1")
                        else None
                    )

                if synced_cue is not None:
                    hf_t, hf_style, hf_cfg = synced_cue
                    _body_step = 4.5 if lipsync_mode else 2.5
                    # Hard 7.0s max B-roll cap: insert Host + spoken-number cut before hf_t if lead-in exceeds 7.0s
                    if hf_t - sc_st > 7.0:
                        pre_host_t = round(sc_st + min(7.0, (hf_t - sc_st) * 0.55), 2)
                        cam_pre = available_cams[host_beat_counter % len(available_cams)]
                        hg_pre = _extract_strict_spoken_behind_text(
                            aligned_story_words or [], speech_delay, pre_host_t, pre_host_t + _body_step, seen_behind_texts
                        )
                        scene_entries.append(
                            _make_host_entry(
                                pre_host_t,
                                cam_num=cam_pre,
                                crop_mode="studio_wide" if (host_beat_counter % 2 == 0) else "studio_closeup",
                                host_graphic=hg_pre,
                            )
                        )
                        host_beat_counter += 1
                        if hf_t - (pre_host_t + _body_step) >= 3.0:
                            scene_entries.append({"start": round(pre_host_t + _body_step, 2), **_sc_item(idx_sc, "tight", False)})

                    # 2) Script-Synced HyperFrame (Tamil card 5.2s or Zero-Text 3D 3.8s) locked at spoken hf_t!
                    _queue_visual_hf(hf_t, hf_style, hf_cfg, idx_sc, "a", hf_dur=synced_hf_dur)
                    cur_t = round(hf_t + synced_hf_dur, 2)
                else:
                    cur_t = round(sc_st + min(7.0, slot_span * 0.45), 2)

                # 3) Post-cue rhythm: Host rotation + tight Google Flow B-roll (+ 2nd HyperFrame on long scenes)
                _post_step = 4.5 if lipsync_mode else 2.5
                second_hf_done = False
                while cur_t < slot_end - 4.5:
                    cam_choice = available_cams[host_beat_counter % len(available_cams)]
                    crop_choice = "studio_wide" if (host_beat_counter % 2 == 0) else "studio_closeup"
                    hg_cur = _extract_strict_spoken_behind_text(
                        aligned_story_words or [], speech_delay, cur_t, cur_t + _post_step, seen_behind_texts
                    )
                    scene_entries.append(
                        _make_host_entry(
                            cur_t,
                            cam_num=cam_choice,
                            crop_mode=crop_choice,
                            host_graphic=hg_cur,
                        )
                    )
                    host_beat_counter += 1
                    cur_t = round(cur_t + _post_step, 2)

                    rem_left = slot_end - cur_t
                    if not second_hf_done and slot_span >= 45.0 and rem_left >= 18.0 and len(hf_pending_tasks) < 10 and render_hyperframes_clip:
                        tc2 = _find_synced_tamil_card_cue(
                            aligned_story_words or [],
                            speech_delay,
                            cur_t + 2.5,
                            slot_end - 2.5,
                            used_tamil_card_idxs,
                            tamil_cues=tamil_card_cues_meta,
                            card_dur=None,
                        )
                        cue2_dur = 3.8
                        if tc2 is not None:
                            hf2_t, hf2_style, hf2_cfg, tc2_idx, cue2_dur = tc2
                            used_tamil_card_idxs.add(tc2_idx)
                            cue2 = (hf2_t, hf2_style, hf2_cfg)
                        else:
                            cue2 = (
                                _find_script_synced_hf_cue(
                                    aligned_story_words or [],
                                    speech_delay,
                                    cur_t + 3.0,
                                    slot_end - 3.0,
                                    used_hf_styles,
                                    cues_list=hf_cues_meta,
                                    idx_sc=idx_sc,
                                    fallback_imgs=img_pool,
                                    broll_dir=broll_dir,
                                    content_type=content_type,
                                )
                                if os.environ.get("ENABLE_3D_HYPERFRAMES", "0").strip() == "1"
                                else None
                            )
                        if cue2 is not None:
                            hf2_t, hf2_style, hf2_cfg = cue2
                            if hf2_t - cur_t >= 3.0:
                                scene_entries.append({"start": cur_t, **_sc_item(idx_sc, "tight", False)})
                            _queue_visual_hf(hf2_t, hf2_style, hf2_cfg, idx_sc, "b", hf_dur=cue2_dur)
                            second_hf_done = True
                            cur_t = round(hf2_t + cue2_dur, 2)
                            continue

                    if rem_left >= 2.5:
                        scene_entries.append({"start": cur_t, **_sc_item(idx_sc, "tight", False)})
                        if rem_left > 10.5:
                            cur_t = round(cur_t + min(7.0, rem_left - 3.5), 2)
                        else:
                            break

        if hf_pending_tasks and render_hyperframes_clip:
            from concurrent.futures import ThreadPoolExecutor as _HFThreadPool
            print(f"Rendering {len(hf_pending_tasks)} Zero-Text Visual HyperFrames in parallel (2 workers)...")

            def _run_hf_task(ht):
                ok = bool(render_hyperframes_clip(ht["hf_style"], ht["hf_cfg"], ht["hf_abs"], duration=float(ht.get("hf_dur", 3.8))))
                return ht, ok

            with _HFThreadPool(max_workers=2) as _hf_pool:
                for ht, ok in _hf_pool.map(_run_hf_task, hf_pending_tasks):
                    if ok:
                        print(f"[✓] Rendered Zero-Text HyperFrame {ht['hf_style']} -> {ht['hf_rel']}")
                        scene_entries[ht["entry_idx"]] = {
                            "start": ht["cur_t"],
                            "kind": "scene_video",
                            "image": base_scene_images[ht["hc_idx"]] if ht["hc_idx"] < len(base_scene_images) else "",
                            "video": ht["hf_rel"],
                            "motion": "zoom_in",
                            "crop_mode": "wide",
                            "stamp": "",
                            "callout": "",
                        }
                    else:
                        print(f"Note: Visual HyperFrame {ht['hf_style']} skipped; keeping tight Google Flow B-roll.")

        # Outro: Clean Mask Man wrap-up + single SUBSCRIBE CTA
        hw_dur = min(4.0, outro_total * 0.50)
        scene_entries.extend([
            _make_host_entry(
                outro_start,
                cam_num=2,
                crop_mode="studio_wide",
                host_graphic=None,
            ),
            _make_host_entry(
                outro_start + hw_dur,
                cam_num=1,
                crop_mode="studio_closeup",
                # Hide behind-host SUBSCRIBE / channel text during final 10s End-Screen cards to avoid crowding
                host_graphic=None if (outro_start + hw_dur >= total_dur - 10.5) else _build_host_graphic("big_stat", "SUBSCRIBE", "THE ONE TECHIE TAMIL"),
            ),
        ])

        # Enforce strictly monotonic timestamps
        cleaned_entries = []
        for ent in scene_entries:
            st_v = max(0.0, float(ent["start"]))
            if cleaned_entries and st_v <= cleaned_entries[-1]["start"] + 0.15:
                st_v = round(cleaned_entries[-1]["start"] + 0.25, 2)
            if st_v < total_dur - 0.2:
                ent["start"] = round(st_v, 2)
                cleaned_entries.append(ent)
        scene_entries = cleaned_entries

        # HARD MICRO-VISUALS ENFORCER: Guarantee NO B-roll or host beat stays > 7.0s without a rotating cut + graphic!
        paced_entries = []
        broll_use_counts = {}
        rot_modes = ("big_stat", "neon_chart", "bar_compare", "key_bullets", "neon_box")
        rot_idx = 0
        cam_rot_idx = 0

        def _pick_rotating_graphic(t0: float, t1: float, fallback_idx: int) -> dict:
            nonlocal rot_idx
            # 1) Strict acoustic match inside [t0, t1]
            spoken_hg = _extract_strict_spoken_behind_text(
                aligned_story_words or [], speech_delay, t0, t1, seen_behind_texts
            )
            if spoken_hg:
                return spoken_hg
            # 2) Tight causal neighborhood [t0 - 1.5, t1 + 1.0] (never pull unrelated future/past fact_callouts!)
            spoken_near = _extract_strict_spoken_behind_text(
                aligned_story_words or [], speech_delay, max(0.0, t0 - 1.5), t1 + 1.0, seen_behind_texts
            )
            if spoken_near:
                return spoken_near
            # 3) Clean Rimaz-style studio host A-roll when no concrete stat/entity is spoken (no unlabeled floating charts!)
            return None

        for ei, ent in enumerate(scene_entries):
            cur_st = float(ent["start"])
            nxt_st = float(scene_entries[ei + 1]["start"]) if ei + 1 < len(scene_entries) else total_dur
            seg_len = nxt_st - cur_st
            kind_e = ent.get("kind", "scene_video")

            # Ensure every body host_studio cut has a rotating graphic if none was attached
            if kind_e == "host_studio" and not ent.get("host_graphic") and cur_st < outro_start - 0.5:
                est_sc = min(n_scenes - 1, max(0, int((cur_st / max(1.0, total_dur)) * n_scenes)))
                ent["host_graphic"] = _pick_rotating_graphic(cur_st, min(nxt_st, cur_st + 3.0), est_sc)

            paced_entries.append(ent)
            _v_key = str(ent.get("video") or "")
            if kind_e == "scene_video" and _v_key and "cloud_motion_clips" not in _v_key:
                broll_use_counts[_v_key] = broll_use_counts.get(_v_key, 0) + 1

            # Split any B-roll (scene_video) longer than 7.0s into <= 5.2s B-roll + Host cuts (4.5s lipsync / 2.8s masked)
            _split_host_dur = 4.5 if lipsync_mode else 2.8
            _split_guard = 2.2 if lipsync_mode else 1.8
            _cont_max = 7.5 if lipsync_mode else 3.5
            _cont_step = 5.5 if lipsync_mode else 2.5
            if kind_e == "scene_video" and seg_len > 7.0:
                cursor = cur_st + 5.2
                est_sc = min(n_scenes - 1, max(0, int((cur_st / max(1.0, total_dur)) * n_scenes)))
                while nxt_st - cursor >= _split_guard:
                    cam_id = available_cams[cam_rot_idx % len(available_cams)]
                    crop_m = "studio_wide" if (cam_rot_idx % 2 == 0) else "studio_closeup"
                    cam_rot_idx += 1
                    paced_entries.append(
                        _make_host_entry(
                            cursor,
                            cam_num=cam_id,
                            crop_mode=crop_m,
                            host_graphic=_pick_rotating_graphic(cursor, min(nxt_st, cursor + _split_host_dur), est_sc),
                        )
                    )
                    cursor = round(cursor + _split_host_dur, 2)
                    if nxt_st - cursor >= _split_guard:
                        # Hard cap: never show the same B-roll clip more than 3 times; switch to alternating Host Cam 1/2 instead
                        if _v_key and "cloud_motion_clips" not in _v_key and broll_use_counts.get(_v_key, 0) >= 3:
                            continue
                        if _v_key and "cloud_motion_clips" not in _v_key:
                            broll_use_counts[_v_key] = broll_use_counts.get(_v_key, 0) + 1
                        alt_crop = "tight" if (cam_rot_idx % 2 == 1) else "wide"
                        paced_entries.append(
                            {
                                "start": cursor,
                                "kind": "scene_video",
                                "image": ent.get("image", ""),
                                "video": ent.get("video", ""),
                                "motion": ent.get("motion", "zoom_in"),
                                "crop_mode": alt_crop,
                                "stamp": "",
                                "callout": "",
                            }
                        )
                        cursor = round(cursor + 5.2, 2)
                    else:
                        break
            elif kind_e == "host_studio" and cur_st < outro_start - 0.5 and seg_len > _cont_max:
                cursor = round(cur_st + _cont_step, 2)
                est_sc = min(n_scenes - 1, max(0, int((cur_st / max(1.0, total_dur)) * n_scenes)))
                while nxt_st - cursor >= _split_guard:
                    cam_id = available_cams[cam_rot_idx % len(available_cams)]
                    crop_m = "studio_wide" if (cam_rot_idx % 2 == 0) else "studio_closeup"
                    cam_rot_idx += 1
                    paced_entries.append(
                        _make_host_entry(
                            cursor,
                            cam_num=cam_id,
                            crop_mode=crop_m,
                            host_graphic=_pick_rotating_graphic(cursor, min(nxt_st, cursor + _cont_step), est_sc),
                        )
                    )
                    cursor = round(cursor + _cont_step, 2)

        # Final monotonic cleanup after micro-visual pacing
        scene_entries = []
        for ent in sorted(paced_entries, key=lambda x: float(x["start"])):
            st_v = max(0.0, float(ent["start"]))
            if scene_entries and st_v <= scene_entries[-1]["start"] + 0.15:
                st_v = round(scene_entries[-1]["start"] + 0.25, 2)
            if st_v < total_dur - 0.2:
                ent["start"] = round(st_v, 2)
                scene_entries.append(ent)
        print(f"[✓] Micro-visual pacing enforcer produced {len(scene_entries)} timeline cuts (max B-roll <= 7.0s).")

        # Tag main chapter starts with chapter_num / chapter_total for the subtle 6-segment progress pill
        _ch_idx = 0
        _ch_total = sum(1 for e in scene_entries if e.get("kind") == "scene_video" and str(e.get("stamp") or "").strip())
        for e in scene_entries:
            if e.get("kind") == "scene_video" and str(e.get("stamp") or "").strip():
                _ch_idx += 1
                e["chapter_num"] = _ch_idx
                e["chapter_total"] = max(1, _ch_total)

        # Optional Manim 2D Explainer Clips (off by default to preserve unified Rimaz dark-teal editorial look; set ENABLE_MANIM_CLIPS=1 to enable)
        if os.environ.get("PREVIEW_MODE", "").strip() != "1" and os.environ.get("ENABLE_MANIM_CLIPS", "0").strip() == "1":
            try:
                from manim_explainer import (
                    is_manim_available,
                    render_manim_alert_stamp_clip,
                    render_manim_comparison_clip,
                    render_manim_evidence_web_clip,
                    render_manim_flowchart_clip,
                    render_manim_highlighter_clip,
                    render_manim_linechart_clip,
                    render_manim_timeline_clip,
                )
                if is_manim_available() and aligned_story_words:
                    seen_vids_m = set()
                    repeat_slots = []
                    for idx_e, ent in enumerate(scene_entries):
                        if ent.get("kind") != "scene_video":
                            continue
                        v_p = str(ent.get("video") or "")
                        if not v_p or "cloud_motion_clips" in v_p:
                            continue
                        nxt_e = float(scene_entries[idx_e + 1]["start"]) if idx_e + 1 < len(scene_entries) else total_dur
                        if v_p in seen_vids_m and (nxt_e - float(ent["start"])) >= 4.0 and not ent.get("stamp"):
                            repeat_slots.append((idx_e, float(ent["start"]), nxt_e))
                        seen_vids_m.add(v_p)

                    colors_m = ["#38BDF8", "#EF4444", "#F59E0B", "#10B981"]
                    manim_used = 0
                    used_manim_modes = set()
                    for slot_idx, slot_st, slot_en in repeat_slots:
                        if manim_used >= 3:
                            break
                        lo_w = max(0.0, slot_st - speech_delay - 10.0)
                        hi_w = max(lo_w + 2.0, slot_en - speech_delay + 6.0)
                        local_toks = [str(w or "").strip(".,!?()[]") for st_w, _et_w, w in aligned_story_words if lo_w <= float(st_w) <= hi_w]
                        local_txt = " ".join(local_toks)

                        est_sc_m = min(n_scenes - 1, max(0, int((slot_st / max(1.0, total_dur)) * n_scenes)))
                        sc_stamp_m = (raw_scenes[est_sc_m].get("stamp", "") if est_sc_m < len(raw_scenes) else "").split("•")[-1].strip()
                        m_title = re.sub(r"[^\x20-\x7E£€₹]+", " ", sc_stamp_m).strip().upper() or "KEY DATA BREAKDOWN"

                        # 1) Timeline: >= 2 distinct years (2020..2035) spoken in this window
                        years_found = []
                        for ym in re.findall(r"\b(20[2-3]\d)\b", local_txt):
                            if ym not in years_found:
                                years_found.append(ym)

                        # 2) Comparison: >= 2 distinct currencies / percentages with real contextual labels (never POINT 1 / POINT 2)
                        found_vals = []
                        seen_vals_m = set()
                        for m_n in re.finditer(r"([£$€₹]\s*\d[\d,\.]*|\b\d[\d,\.]*%|\b\d[\d,\.]*\s*(?:வருஷ|ஆண்டு|year|years|பவுண்ட்|billion|million))", local_txt, re.IGNORECASE):
                            raw_v = m_n.group(1).strip()
                            v_ascii = re.sub(r"வருஷ\S*|ஆண்டு\S*", "YRS", raw_v)
                            v_ascii = re.sub(r"பவுண்ட்\S*", "", v_ascii).strip()
                            if "பவுண்ட்" in raw_v and not v_ascii.startswith("£"):
                                v_ascii = f"£{v_ascii}"
                            v_clean = re.sub(r"[^\x20-\x7E£€₹]+", "", v_ascii).strip().upper()
                            if v_clean and v_clean not in seen_vals_m:
                                seen_vals_m.add(v_clean)
                                # Extract nearby English context words before/after the number as the bar label
                                pre_ctx = re.findall(r"[A-Za-z][A-Za-z0-9\-]{1,14}", local_txt[max(0, m_n.start() - 48):m_n.start()])
                                post_ctx = re.findall(r"[A-Za-z][A-Za-z0-9\-]{1,14}", local_txt[m_n.end():min(len(local_txt), m_n.end() + 36)])
                                ctx_words = [w.upper() for w in (pre_ctx[-2:] or post_ctx[:2]) if w.lower() not in _STRICT_STOP_WORDS]
                                bar_lbl = " ".join(ctx_words[:2]) if ctx_words else (
                                    str(meta_payload.get("old_label") or "OLD FIGURE") if len(found_vals) == 0 else str(meta_payload.get("new_label") or "NEW FIGURE")
                                )
                                found_vals.append((bar_lbl, v_clean))

                        # 3) Flowchart / Evidence Web / Alert Stamp cues
                        has_flow_cue = any(kw in local_txt.lower() for kw in ("step", "முதல்ல", "அடுத்தது", "இறுதியாக", "விதிவிலக்கு", "exemption", "action plan"))
                        has_trend_cue = any(kw in local_txt.lower() for kw in ("trend", "peak", "spike", "drop", "rise", "அதிகரிப்பு", "வீழ்ச்சி", "சரிவு", "குறைவு"))
                        has_web_cue = any(kw in local_txt.lower() for kw in ("link", "connect", "attack", "target", "behind", "தொடர்பு", "தாக்குதல்", "பின்னாடி"))
                        has_alert_cue = any(kw in local_txt.lower() for kw in ("ban", "penalty", "fine", "confidential", "overhaul", "தடை", "அபராதம்", "எச்சரிக்கை"))
                        has_hi_cue = any(kw in local_txt.lower() for kw in ("report", "framework", "white paper", "brief", "அறிக்கை", "சட்ட", "விதிமுறை"))

                        eng_entities = []
                        for tok_e in local_toks:
                            if re.match(r"^[A-Za-z][A-Za-z0-9\-]{2,14}$", tok_e) and tok_e.lower() not in _STRICT_STOP_WORDS:
                                tu = tok_e.upper()
                                if tu not in eng_entities:
                                    eng_entities.append(tu)

                        got_m = ""
                        m_rel = f"output/cloud_motion_clips/manim_doc_{manim_used + 1:02d}.mp4"
                        m_abs = os.path.join(ROOT, m_rel)
                        if len(years_found) >= 3 and has_trend_cue and "linechart" not in used_manim_modes:
                            pts_lc = [(yr, 40 + 20 * ((k * 2) % 4)) for k, yr in enumerate(sorted(years_found)[:5])]
                            got_m = render_manim_linechart_clip(m_abs, m_title, pts_lc, peak_label=found_vals[0][1] if found_vals else "", width=1920, height=1080, fps=24)
                            if got_m:
                                used_manim_modes.add("linechart")
                        elif len(years_found) >= 2 and "timeline" not in used_manim_modes:
                            ms_list = [(yr, f"PHASE {k+1}", colors_m[k % len(colors_m)]) for k, yr in enumerate(sorted(years_found)[:3])]
                            got_m = render_manim_timeline_clip(m_abs, m_title, ms_list, width=1920, height=1080, fps=24)
                            if got_m:
                                used_manim_modes.add("timeline")
                        elif len(found_vals) >= 2 and "compare" not in used_manim_modes:
                            local_items = [(lbl_s, val_s, min(1.0, 0.38 + 0.22 * k), colors_m[k % len(colors_m)]) for k, (lbl_s, val_s) in enumerate(found_vals[:3])]
                            got_m = render_manim_comparison_clip(m_abs, m_title, local_items, footer="", width=1920, height=1080, fps=24)
                            if got_m:
                                used_manim_modes.add("compare")
                        elif has_web_cue and len(eng_entities) >= 3 and "web" not in used_manim_modes:
                            got_m = render_manim_evidence_web_clip(m_abs, m_title, eng_entities[0], eng_entities[1:4], width=1920, height=1080, fps=24)
                            if got_m:
                                used_manim_modes.add("web")
                        elif has_alert_cue and "alert" not in used_manim_modes:
                            st_lbl = re.sub(r"[^\x20-\x7E£€₹]+", " ", str(fact_callouts[est_sc_m] if est_sc_m < len(fact_callouts) else "POLICY ALERT")).strip().upper()[:20] or "POLICY ALERT"
                            got_m = render_manim_alert_stamp_clip(m_abs, m_title, st_lbl, width=1920, height=1080, fps=24)
                            if got_m:
                                used_manim_modes.add("alert")
                        elif has_flow_cue and "flowchart" not in used_manim_modes:
                            fc_body = re.sub(r"[^\x20-\x7E£€₹]+", " ", str(fact_callouts[est_sc_m] if est_sc_m < len(fact_callouts) else "CHECK ELIGIBILITY")).strip().upper()[:22] or "KEY IMPACT"
                            fl_steps = [
                                ("STEP 1: RULE", m_title[:20] or "POLICY CHANGE", "#38BDF8"),
                                ("STEP 2: IMPACT", fc_body, "#EF4444"),
                                ("STEP 3: ACTION", "VERIFY OPTIONS", "#F59E0B"),
                            ]
                            got_m = render_manim_flowchart_clip(m_abs, m_title, fl_steps, width=1920, height=1080, fps=24)
                            if got_m:
                                used_manim_modes.add("flowchart")
                        elif has_hi_cue and "highlighter" not in used_manim_modes:
                            hi_line = re.sub(r"[^\x20-\x7E£€₹]+", " ", str(fact_callouts[est_sc_m] if est_sc_m < len(fact_callouts) else m_title)).strip().upper()[:36] or m_title[:36]
                            got_m = render_manim_highlighter_clip(m_abs, f"{m_title[:26]}  •  OFFICIAL BRIEF", "Key rule highlighted in the report:", hi_line, width=1920, height=1080, fps=24)
                            if got_m:
                                used_manim_modes.add("highlighter")

                        if got_m and os.path.exists(got_m):
                            manim_used += 1
                            scene_entries[slot_idx]["video"] = m_rel
                            scene_entries[slot_idx]["crop_mode"] = "wide"
                            print(f"[✓] Replaced repeated B-roll slot #{slot_idx} with Manim 2D clip -> {m_rel}")
            except Exception as _me:
                print(f"Note: Manim 2D clip pass skipped: {_me}")

        n_cutouts = _attach_keyword_cutouts_to_scenes(
            scene_entries,
            aligned_story_words,
            speech_delay,
            total_dur,
            cutout_entities=meta_payload.get("cutout_entities") or [],
        )
        if n_cutouts:
            print(f"[✓] Attached {n_cutouts} keyword-triggered behind-host cutout(s)")

        if os.environ.get("USE_LIPSYNC", "").strip() == "1" and not prep_only:
            manifest_segs = None
            manifest_p = os.path.join(OUT_DIR, "prep_lipsync", "lipsync_manifest.json")
            if os.path.exists(manifest_p):
                try:
                    manifest_segs = json.load(open(manifest_p, encoding="utf-8")).get("segments")
                except Exception:
                    manifest_segs = None
            n_ls = apply_rendered_lipsync_clips(
                scene_entries,
                os.path.join(OUT_DIR, "lipsync_clips"),
                root_dir=ROOT,
                manifest_segments=manifest_segs,
            )
            print(f"[✓] Injected {n_ls} rendered MuseTalk lip-sync segment(s) into timeline.")

        if not prep_only:
            ed_res = _apply_editorial_cards_and_bumper(
                scene_entries,
                meta_payload,
                aligned_story_words or [],
                speech_delay,
                total_dur,
                root_dir=ROOT,
                motion_clips_dir=motion_clips_dir,
                script_tamil=script_tamil,
                story_ass_path=story_ass_path,
            )
            if ed_res.get("bumper_inserted") or ed_res.get("cards_rendered"):
                print(
                    f"[✓] Editorial Vox/Rimaz pass complete: bumper={ed_res['bumper_inserted']}, "
                    f"cards={ed_res['cards_rendered']}"
                )

        with open(scenes_json_path, "w", encoding="utf-8") as f:
            json.dump(scene_entries, f, ensure_ascii=False, indent=2)

        if prep_only:
            import zipfile
            prep_dir = os.path.join(OUT_DIR, "prep_lipsync")
            os.makedirs(prep_dir, exist_ok=True)
            padded_wav = os.path.join(prep_dir, "cloud_voiceover_padded.wav")
            if speech_delay > 0.01:
                subprocess.run(
                    [
                        ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error",
                        "-f", "lavfi", "-t", f"{speech_delay:.3f}", "-i", "anullsrc=r=24000:cl=mono",
                        "-i", mp3_path,
                        "-filter_complex", "[0:a][1:a]concat=n=2:v=0:a=1[aout]",
                        "-map", "[aout]", "-ar", "16000", "-ac", "1",
                        padded_wav,
                    ],
                    check=True,
                )
            else:
                subprocess.run(
                    [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-i", mp3_path, "-ar", "16000", "-ac", "1", padded_wav],
                    check=True,
                )

            seg_list = _slice_host_audio_segments(scene_entries, total_dur, padded_wav, prep_dir, ffmpeg_bin)
            if os.path.exists(padded_wav):
                os.remove(padded_wav)

            reel_script_prep = _prepare_reel_script(meta_payload, script_tamil)
            reel_mp3_p = os.path.join(OUT_DIR, "cloud_reel_voiceover.mp3")
            reel_srt_p = os.path.join(OUT_DIR, "cloud_reel_transcript.srt")
            _get_or_generate_tts(reel_script_prep.strip(), reel_mp3_p, reel_srt_p, ffmpeg_bin)
            reel_hook_wav = os.path.join(prep_dir, "reel_hook.wav")
            subprocess.run(
                [ffmpeg_bin, "-y", "-hide_banner", "-loglevel", "error", "-ss", "0", "-t", "3.000", "-i", reel_mp3_p, "-ar", "16000", "-ac", "1", reel_hook_wav],
                check=True,
            )

            host_sec = sum(s["dur"] for s in seg_list)
            manifest = {
                "issue_number": issue_number,
                "speech_delay": speech_delay,
                "total_dur": round(total_dur, 3),
                "total_host_sec": round(host_sec, 2),
                "segments": seg_list,
                "reel_hook": {"id": "reel_hook", "dur": 3.0, "wav": "reel_hook.wav"},
            }
            manifest_path = os.path.join(prep_dir, "lipsync_manifest.json")
            with open(manifest_path, "w", encoding="utf-8") as mf:
                json.dump(manifest, mf, ensure_ascii=False, indent=2)

            bundle_zip = os.path.join(OUT_DIR, "voice_bundle.zip")
            bundle_items = [
                mp3_path,
                mp3_path + ".chunks.json",
                mp3_path + ".sha256",
                mp3_path + ".bumper.json",
                srt_path,
                align_cache_path,
                story_ass_path,
                scenes_json_path,
                reel_mp3_p,
                reel_mp3_p + ".chunks.json",
                reel_mp3_p + ".sha256",
                reel_srt_p,
                manifest_path,
                reel_hook_wav,
            ] + [os.path.join(prep_dir, s["wav"]) for s in seg_list]
            with zipfile.ZipFile(bundle_zip, "w", compression=zipfile.ZIP_DEFLATED) as zf:
                for bp in bundle_items:
                    if os.path.exists(bp):
                        zf.write(bp, os.path.relpath(bp, OUT_DIR).replace("\\", "/"))

            shutil.rmtree(scenes_dir, ignore_errors=True)
            print(f"[✓] PREP_LIPSYNC COMPLETE: {len(seg_list)} host segments ({host_sec:.1f}s / {total_dur:.1f}s total) -> {bundle_zip}")
            return

        os.makedirs(os.path.dirname(thumb_path), exist_ok=True)
        if has_uploaded_thumb and custom_thumb_img is not None:
            fit_cover_rgb(custom_thumb_img, 1280, 720).save(thumb_path, "JPEG", quality=93, optimize=True)
            print(f"Using user-uploaded photo as Custom YouTube Thumbnail -> {thumb_path}")
        else:
            build_cartoon_thumbnail(
                os.path.join(ROOT, base_scene_images[0]),
                meta_payload.get("thumbnail_left_text", "NEW "),
                meta_payload.get("thumbnail_right_text", "UPDATE?"),
                thumb_path,
                tamil_hook=meta_payload.get("thumbnail_tamil_hook", "முழு உண்மை என்ன?"),
                title_hint=meta_payload.get("title", ""),
            )

        if os.path.exists(thumb_path) and thumb_path != flat_thumb:
            try:
                shutil.copyfile(thumb_path, flat_thumb)
            except Exception:
                pass

        # Auto-append accurate YouTube Chapter Timestamps aligned to actual script-synced scene_starts & Tamil SEO footer
        sc_starts = [int(round(t)) for t in (scene_starts or [])]
        base_desc = meta_payload.get("description", "").strip()
        if "00:00" not in base_desc and "0:00" not in base_desc:
            ch_lines = ["\n\n📌 முக்கிய பகுதிகள் (Chapters):"]
            ch_lines.append("00:00 - INTRO • THE ONE TECHIE TAMIL")
            for idx_s, sc_raw in enumerate(raw_scenes[:n_scenes]):
                ch_sec = sc_starts[idx_s] if idx_s < len(sc_starts) else int(round((total_dur / (n_scenes + 1)) * (idx_s + 1)))
                mm, ss = divmod(max(5, ch_sec), 60)
                stamp_clean = sc_raw.get("stamp", f"Part {idx_s+1}").replace("•", "-")
                ch_lines.append(f"{mm:02d}:{ss:02d} - {stamp_clean}")
            base_desc = (base_desc + "\n" + "\n".join(ch_lines)).strip()
        if "#TheOneTechieTamil" not in base_desc:
            base_desc += "\n\n🔔 Subscribe to The One Techie Tamil for deep-dive Tamil tech, AI, UK & global explainers!\n#TheOneTechieTamil #TamilTech #TamilNews #TamilExplainer"

        base_tags = []
        seen_tags_lc = set()
        total_tag_chars = 0
        for t_item in list(meta_payload.get("tags", [])) + ["The One Techie Tamil", "Tamil Tech News", "Tamil Explainer", "Tamil News", "AI Tamil", "UK Tamil"]:
            t_str = str(t_item or "").strip()
            if not t_str or t_str.lower() in seen_tags_lc:
                continue
            if total_tag_chars + len(t_str) + (1 if base_tags else 0) > 480:
                continue
            seen_tags_lc.add(t_str.lower())
            base_tags.append(t_str)
            total_tag_chars += len(t_str) + (1 if len(base_tags) > 1 else 0)

        pinned_comment = meta_payload.get(
            "pinned_comment",
            "💬 இந்த வீடியோ பற்றிய உங்கள் கருத்துக்களை கீழே கமெண்ட்டில் பகிர்ந்து கொள்ளுங்கள்! "
            "மேலும் முக்கிய டெக் & சர்வதேச செய்தி அப்டேட்டுகளுக்கு The One Techie Tamil சேனலை சப்ஸ்கிரைப் செய்யுங்கள்! 🔥\n\n"
            "What are your thoughts on this? Share below!"
        )

        yt_meta = {
            "title": _ensure_tamil_title_signal(
                meta_payload["title"],
                tamil_hook=meta_payload.get("thumbnail_tamil_hook", "தமிழில் விளக்கம்"),
            ),
            "description": base_desc,
            "tags": base_tags,
            "categoryId": "25",
            "privacyStatus": "public",
            "defaultLanguage": "ta",
            "defaultAudioLanguage": "ta",
            "pinned_comment": pinned_comment,
        }
        with open(meta_json_path, "w", encoding="utf-8") as f:
            json.dump(yt_meta, f, ensure_ascii=False, indent=2)

        # Render full video with Opening Disclaimer Video (speech delayed) + Masked Studio Host + Outro-Only Subscribe Bumper + 6 Google Flow Clips + HarfBuzz ASS
        bumper_path = os.path.join(OUT_DIR, "assets", "subscribe_bumper.mp4")
        outro_sub_t = -1.0
        if aligned_story_words:
            for _st, _et, _w in reversed(aligned_story_words):
                _wt = float(_st) + speech_delay
                if _wt < outro_start - 18.0:
                    break
                if "சப்ஸ்கிரைப்" in str(_w or "") or "subscribe" in str(_w or "").lower():
                    outro_sub_t = _wt
                    break
        # Legacy 3D chrome-explosion subscribe_bumper.mp4 disabled by default (sleek top Subscribe CTA overlay handles outro cleanly without mid-sentence interruption)
        use_legacy_sub_bumper = os.environ.get("ENABLE_LEGACY_SUB_BUMPER", "0").strip() == "1"
        if not use_legacy_sub_bumper:
            b_times = []
        elif outro_sub_t >= outro_start - 20.0:
            outro_sub_t = max(0.0, min(outro_sub_t, total_dur - 16.5))
            b_times = [f"{outro_sub_t:.1f}"]
        elif total_dur > 28.0 and os.path.exists(bumper_path):
            b_times = [f"{max(0.0, total_dur - 16.5):.1f}"]
        else:
            b_times = []

        import gc
        gc.collect()

        preview_mode = os.environ.get("PREVIEW_MODE", "").strip() == "1"
        render_workers = max(1, int(os.environ.get("RENDER_WORKERS", "4").strip() or "4"))

        story_cmd_base = [
            sys.executable,
            "-u",
            os.path.join(HERE, "build_story_video.py"),
            "--scenes", scenes_json_path,
            "--audio", mp3_path,
            "--speech-delay", f"{speech_delay:.2f}",
            "--music", music_path,
            "--music-vol", "0.11",
            "--bgm-dip-at", f"{mid_anchor:.2f}" if mid_anchor >= 20.0 else "-1.0",
            "--channel", "The One Techie Tamil",
            "--mid-sub-time", "0.0",
            "--workers", str(render_workers),
            "--out", final_mp4,
        ]
        # Additive: pass live Watch-Next channel titles via --infographics if YouTube token is available
        try:
            _info_ctx = dict(meta_payload.get("infographic_data") or {})
            if os.environ.get("YOUTUBE_TOKEN_JSON", "").strip():
                from upload_youtube import DEFAULT_SECRETS, get_youtube_service
                _yt_srv = get_youtube_service(DEFAULT_SECRETS)
                _ch_res = _yt_srv.channels().list(part="contentDetails", mine=True).execute()
                _up_pl = ((_ch_res.get("items") or [{}])[0].get("contentDetails") or {}).get("relatedPlaylists", {}).get("uploads")
                if _up_pl:
                    _pl_res = _yt_srv.playlistItems().list(part="snippet", playlistId=_up_pl, maxResults=5).execute()
                    _titles = [
                        re.sub(r"[^\x20-\x7E]+", " ", (it.get("snippet") or {}).get("title", "")).split("|")[0].strip()
                        for it in (_pl_res.get("items") or [])
                    ]
                    _titles = [t_s for t_s in _titles if len(t_s) >= 6]
                    if _titles:
                        _info_ctx["watch_next_title"] = _titles[0][:28]
                    if len(_titles) >= 2:
                        _info_ctx["related_title"] = _titles[1][:28]
            if _info_ctx:
                _info_p = os.path.join(OUT_DIR, "cloud_infographics.json")
                with open(_info_p, "w", encoding="utf-8") as _f:
                    json.dump(_info_ctx, _f, ensure_ascii=False, indent=2)
                story_cmd_base.extend(["--infographics", _info_p])
        except Exception as _ye:
            print(f"Note: Live Watch-Next End-Screen titles skipped ({_ye})")
        if preview_mode:
            story_cmd_base.extend(["--width", "1280", "--height", "720", "--preset", "ultrafast", "--crf", "24"])
            print("[PREVIEW_MODE=1] Rendering fast 720p ultrafast draft...")
        if os.path.exists(bumper_path) and b_times:
            story_cmd_base.extend(["--bumper", bumper_path, "--bumper-times", ",".join(b_times)])

        story_cmd = story_cmd_base + ["--ass", story_ass_path]
        try:
            subprocess.run(story_cmd, cwd=ROOT, check=True)
            print(f"[✓] Rendered 1080p Full Story Video with Animated Subtitles (single encode) -> {final_mp4}")
        except Exception as e:
            print(f"Warning: Single-encode render with --ass failed ({e}); retrying without subtitles...")
            subprocess.run(story_cmd_base, cwd=ROOT, check=True)
            print(f"[✓] Rendered 1080p Full Story Video (uncaptioned fallback) -> {final_mp4}")

        try:
            from qa_contact_sheet import generate_contact_sheet
            generate_contact_sheet(final_mp4, os.path.join(OUT_DIR, "qa_contact_sheet.jpg"))
        except Exception as e:
            print(f"[QA] Note: contact sheet skipped ({e})")

        full_platform_data = {
            "issue_number": issue_number,
            "n_scenes": n_scenes,
            "meta_payload": meta_payload,
            "final_mp4": final_mp4,
            "thumb_path": flat_thumb if os.path.exists(flat_thumb) else thumb_path,
            "meta_json_path": meta_json_path,
            "scenes_json_path": scenes_json_path,
            "pinned_comment": pinned_comment,
            "has_moving_video": has_moving_video,
            "len_uploaded_videos": len(uploaded_videos),
            "has_uploaded_thumb": has_uploaded_thumb,
            "n_uploaded_scenes": n_uploaded_scenes,
            "has_uploaded_imgs": bool(uploaded_imgs),
        }
        platform_data_path = os.path.join(OUT_DIR, "cloud_platform_data.json")
        with open(platform_data_path, "w", encoding="utf-8") as f:
            json.dump(full_platform_data, f, ensure_ascii=False, indent=2)

        if target == "full" and render_only:
            shutil.rmtree(scenes_dir, ignore_errors=True)
            print("\n=======================================================")
            print("[✓] RENDER_FULL COMPLETE: 1080p Full Video rendered and saved!")
            print(f"    - Full Video: {final_mp4} ({os.path.getsize(final_mp4):,} bytes)")
            print(f"    - Metadata: {meta_json_path}")
            print(f"    - Thumbnail: {flat_thumb}")
            print("    Artifacts ready for upload_platforms job.")
            print("=======================================================\n")
            return

    # =========================================================================
    # PART B: RENDER 9:16 COMPANION REEL / SHORT (if target is 'all' or 'reel')
    # =========================================================================
    if target in ("all", "reel"):
        reel_script = _prepare_reel_script(meta_payload, script_tamil)

        scene_media_paths = [
            {
                "image": os.path.join(ROOT, img_rel),
                "video": os.path.join(ROOT, vid_rel) if vid_rel else "",
            }
            for img_rel, vid_rel in zip(base_scene_images, base_scene_videos)
        ]

        reel_dur = build_vertical_reel(
            scene_media_paths,
            reel_script,
            meta_payload.get("thumbnail_left_text", "NEW "),
            meta_payload.get("thumbnail_right_text", "UPDATE?"),
            music_path,
            reel_mp4,
        )
        print(f"[✓] Rendered Companion Reel/Short ({reel_dur:.1f}s, 1080x1920) -> {reel_mp4}")

        # Build Reel Metadata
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
            f"{reel_script}\n\n"
            "#Shorts #TheOneTechieTamil #TamilShorts #TamilTech #TamilNews"
        )
        base_tags = list(meta_payload.get("tags", []))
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

        reel_data = {
            "reel_mp4": reel_mp4,
            "reel_meta_path": reel_meta_path,
            "reel_script": reel_script,
        }
        reel_data_path = os.path.join(OUT_DIR, "cloud_reel_data.json")
        with open(reel_data_path, "w", encoding="utf-8") as f:
            json.dump(reel_data, f, ensure_ascii=False, indent=2)

        # Also update cloud_platform_data.json if present
        platform_data_path = os.path.join(OUT_DIR, "cloud_platform_data.json")
        if os.path.exists(platform_data_path):
            try:
                with open(platform_data_path, "r", encoding="utf-8") as f:
                    pdata = json.load(f)
                pdata.update(reel_data)
                with open(platform_data_path, "w", encoding="utf-8") as f:
                    json.dump(pdata, f, ensure_ascii=False, indent=2)
            except Exception:
                pass

        if target == "reel" and render_only:
            shutil.rmtree(scenes_dir, ignore_errors=True)
            print("\n=======================================================")
            print("[✓] RENDER_REEL COMPLETE: 9:16 Vertical Reel rendered and saved!")
            print(f"    - Reel / Short: {reel_mp4} ({os.path.getsize(reel_mp4):,} bytes)")
            print(f"    - Reel Metadata: {reel_meta_path}")
            print("    Artifacts ready for upload_platforms job.")
            print("=======================================================\n")
            return

    shutil.rmtree(scenes_dir, ignore_errors=True)

    if render_only:
        print("\n=======================================================")
        print("[✓] RENDER_ONLY COMPLETE: All media rendered and saved!")
        print(f"    - Full Video: {final_mp4} ({os.path.getsize(final_mp4):,} bytes)")
        print(f"    - Reel / Short: {reel_mp4} ({os.path.getsize(reel_mp4):,} bytes)")
        print("    Artifacts are ready for upload_platforms.")
        print("=======================================================\n")
        return

    # If not render_only, execute upload stage directly (for backward compatibility / local runs)
    run_upload_stage(issue_number)


def run_upload_stage(issue_number: int):
    """Job 3: Upload pre-rendered video artifacts to YouTube, YouTube Shorts, Instagram Reels & Facebook Reels."""
    platform_data_path = os.path.join(OUT_DIR, "cloud_platform_data.json")
    reel_data_path = os.path.join(OUT_DIR, "cloud_reel_data.json")

    pdata = {}
    if os.path.exists(platform_data_path):
        try:
            with open(platform_data_path, "r", encoding="utf-8") as f:
                pdata.update(json.load(f))
        except Exception as e:
            print(f"Warning reading {platform_data_path}: {e}")

    if os.path.exists(reel_data_path):
        try:
            with open(reel_data_path, "r", encoding="utf-8") as f:
                pdata.update(json.load(f))
        except Exception as e:
            print(f"Warning reading {reel_data_path}: {e}")

    meta_payload = pdata.get("meta_payload")
    if not meta_payload:
        for cand_meta in (
            os.path.join(OUT_DIR, "cloud_metadata.json"),
            os.path.join(OUT_DIR, "cloud_reel_metadata.json"),
        ):
            if os.path.exists(cand_meta):
                try:
                    with open(cand_meta, "r", encoding="utf-8") as f:
                        meta_payload = json.load(f)
                    break
                except Exception:
                    pass
    if not meta_payload:
        meta_payload = {"title": "The One Techie Tamil Explainer"}

    final_mp4 = pdata.get("final_mp4") or os.path.join(OUT_DIR, "cloud.mp4")
    meta_json_path = pdata.get("meta_json_path") or os.path.join(OUT_DIR, "cloud_metadata.json")
    thumb_path = pdata.get("thumb_path") or os.path.join(OUT_DIR, "cloud_thumbnail.jpg")
    pinned_comment = pdata.get("pinned_comment", "")
    reel_mp4 = pdata.get("reel_mp4") or os.path.join(OUT_DIR, "cloud_reel.mp4")
    reel_meta_path = pdata.get("reel_meta_path") or os.path.join(OUT_DIR, "cloud_reel_metadata.json")
    reel_script = pdata.get("reel_script", "")

    # Normalize paths in case artifact was extracted into local output/
    if not os.path.exists(final_mp4):
        final_mp4 = os.path.join(OUT_DIR, "cloud.mp4")
    if not os.path.exists(meta_json_path):
        meta_json_path = os.path.join(OUT_DIR, "cloud_metadata.json")
    if not os.path.exists(thumb_path):
        for cand_thumb in (
            os.path.join(OUT_DIR, "cloud_thumbnail.jpg"),
            os.path.join(OUT_DIR, "branding", "cloud_thumbnail.jpg"),
        ):
            if os.path.exists(cand_thumb):
                thumb_path = cand_thumb
                break
    if not os.path.exists(reel_mp4):
        reel_mp4 = os.path.join(OUT_DIR, "cloud_reel.mp4")
    if not os.path.exists(reel_meta_path):
        reel_meta_path = os.path.join(OUT_DIR, "cloud_reel_metadata.json")

    # 1. Upload Full Video to YouTube Public (if present)
    vid = ""
    yt_url = ""
    if os.path.exists(final_mp4) and os.path.exists(meta_json_path):
        print(f"Uploading {final_mp4} to YouTube Public...")
        up_cmd = [
            sys.executable,
            os.path.join(HERE, "upload_youtube.py"),
            "--video", final_mp4,
            "--meta", meta_json_path,
            "--thumb", thumb_path,
            "--comment", pinned_comment,
        ]
        try:
            up = subprocess.run(up_cmd, cwd=ROOT, capture_output=True, text=True, check=True)
            print(up.stdout)
        except subprocess.CalledProcessError as e:
            print(f"[!] YouTube full video upload failed (exit {e.returncode}):\nSTDOUT:\n{e.stdout}\nSTDERR:\n{e.stderr}", file=sys.stderr)
            raise

        m_vid = re.search(r"Video ID:\s*([A-Za-z0-9_-]+)", up.stdout)
        vid = m_vid.group(1) if m_vid else ""
        yt_url = f"https://www.youtube.com/watch?v={vid}" if vid else "(check workflow logs)"
    else:
        print(f"Note: Full story video ({final_mp4}) not present, skipping full video upload.")

    # 1b. Upload Full 16:9 Video to Facebook Page feed/Videos tab (if present & token configured)
    fb_full_url, fb_full_err = "", ""
    has_fb_token = os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN", "").strip() or os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
    if os.path.exists(final_mp4) and has_fb_token:
        try:
            fb_title = str(meta_payload.get("title") or "The One Techie Tamil").split("|")[0].strip()
            fb_desc = str(meta_payload.get("description") or "").strip()
            if os.path.exists(meta_json_path):
                try:
                    with open(meta_json_path, "r", encoding="utf-8") as _mf:
                        _ym = json.load(_mf)
                    fb_title = str(_ym.get("title") or fb_title).split("|")[0].strip()
                    fb_desc = str(_ym.get("description") or fb_desc).strip()
                except Exception:
                    pass
            if yt_url:
                fb_desc = f"{fb_desc}\n\n🎬 Watch on YouTube: {yt_url}".strip()
            fb_full_url = upload_facebook_full_video(final_mp4, fb_title, fb_desc, thumb_path=thumb_path)
        except Exception as _ffe:
            fb_full_err = str(_ffe)
            print(f"Note: Facebook Full Video upload skipped/failed: {_ffe}", file=sys.stderr)

    # 2. Update Reel Metadata with YouTube Watch Link and Upload to YouTube Shorts
    reel_url, reel_err = "", ""
    if os.path.exists(reel_mp4):
        try:
            if os.path.exists(reel_meta_path):
                with open(reel_meta_path, "r", encoding="utf-8") as f:
                    rm = json.load(f)
                if yt_url:
                    rm["description"] = f"🎬 முழு வீடியோ (Watch Full Video): {yt_url}\n\n" + rm.get("description", "")
                with open(reel_meta_path, "w", encoding="utf-8") as f:
                    json.dump(rm, f, ensure_ascii=False, indent=2)

            up_reel = subprocess.run(
                [
                    sys.executable,
                    os.path.join(HERE, "upload_youtube.py"),
                    "--video", reel_mp4,
                    "--meta", reel_meta_path,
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
            print(f"Note: Companion YouTube Short upload failed: {e.stdout}\n{e.stderr}", file=sys.stderr)
        except Exception as e:
            reel_err = str(e)
            print(f"Note: Companion YouTube Short upload skipped: {e}", file=sys.stderr)

        # 3. Upload to Instagram Reels
        ig_reel_url, ig_reel_err = "", ""
        if os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip():
            try:
                watch_line = f"🎬 முழு வீடியோ YouTube-ல் (The One Techie Tamil): {yt_url}\n\n" if yt_url else ""
                ig_caption = (
                    f"{meta_payload.get('title', 'Tamil Tech News').split('|')[0].strip()} 🔥\n\n"
                    f"{reel_script}\n\n"
                    f"{watch_line}"
                    "#TheOneTechieTamil #TamilReels #TamilTech #TamilNews #UKTamil #AITamil #ReelsTamil"
                )
                ig_reel_url = upload_instagram_reel(reel_mp4, ig_caption)
            except Exception as ie:
                ig_reel_err = str(ie)
                print(f"Note: Instagram Reel upload skipped/failed: {ie}", file=sys.stderr)

        # 4. Upload to Facebook Page Reels
        fb_reel_url, fb_reel_err = "", ""
        has_fb_token = os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN", "").strip() or os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
        if has_fb_token:
            try:
                watch_line = f"🎬 முழு வீடியோ YouTube-ல் (The One Techie Tamil): {yt_url}\n\n" if yt_url else ""
                fb_caption = (
                    f"{meta_payload.get('title', 'Tamil Tech News').split('|')[0].strip()} 🔥\n\n"
                    f"{reel_script}\n\n"
                    f"{watch_line}"
                    "#TheOneTechieTamil #FacebookReels #TamilReels #TamilTech #TamilNews #UKTamil #AITamil"
                )
                fb_reel_url = upload_facebook_reel(reel_mp4, fb_caption)
            except Exception as fe:
                fb_reel_err = str(fe)
                print(f"Note: Facebook Reel upload skipped/failed: {fe}", file=sys.stderr)
    else:
        print(f"Note: Reel video ({reel_mp4}) not present, skipping Reel/Short uploads.")
        ig_reel_url, ig_reel_err = "", ""
        fb_reel_url, fb_reel_err = "", ""

    watch_md = f"- **Watch Full Video:** {yt_url}\n" if yt_url else ""
    studio_md = f"- **YouTube Studio:** https://studio.youtube.com/video/{vid}/edit\n" if vid else ""
    reel_md = f"- **YouTube Short:** {reel_url}\n" if reel_url else (f"- **YouTube Short Note:** Skipped ({reel_err})\n" if reel_err else "")
    ig_md = f"- **Instagram Reel:** {ig_reel_url}\n" if ig_reel_url else (f"- **Instagram Reel Note:** Skipped ({ig_reel_err})\n" if ig_reel_err else "")
    fb_full_md = f"- **Facebook Full Video:** {fb_full_url}\n" if fb_full_url else (f"- **Facebook Full Video Note:** Skipped ({fb_full_err})\n" if fb_full_err else "")
    fb_md = f"- **Facebook Reel:** {fb_reel_url}\n" if fb_reel_url else (f"- **Facebook Reel Note:** Skipped ({fb_reel_err})\n" if fb_reel_err else "")
    pics_note = (
        f"- **Uploaded Media Used:** `{pdata.get('len_uploaded_videos', 0)} moving video(s)`"
        + (" + `Custom Thumbnail Photo`\n" if pdata.get("has_uploaded_thumb") else "\n")
        if pdata.get("has_moving_video")
        else (
            f"- **Uploaded Pictures Used:** `{pdata.get('n_uploaded_scenes', 0)}/{pdata.get('n_scenes', 6)} scenes`"
            + (f" + `Custom Thumbnail (#{pdata.get('n_scenes', 6) + 1})`\n" if pdata.get("has_uploaded_thumb") else "\n")
            if pdata.get("has_uploaded_imgs")
            else ""
        )
    )
    platforms_list = []
    if yt_url:
        platforms_list.append("YouTube")
    if reel_url:
        platforms_list.append("Shorts")
    if ig_reel_url:
        platforms_list.append("Instagram")
    if fb_full_url or fb_reel_url:
        platforms_list.append("Facebook")
    platforms_str = " & ".join(platforms_list) if platforms_list else "Platforms"

    post_issue_comment(
        issue_number,
        f"🎉 **Uploaded to {platforms_str} (Public)!**\n\n{watch_md}{fb_full_md}{reel_md}{ig_md}{fb_md}{pics_note}{studio_md}",
    )
    close_issue(issue_number)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--mode", choices=["draft", "prep_lipsync", "render", "render_only", "render_full", "render_reel", "upload_only"], required=True)
    ap.add_argument("--issue", type=int, required=True)
    args = ap.parse_args()

    if args.mode == "draft":
        run_draft_stage(args.issue)
    elif args.mode == "prep_lipsync":
        try:
            run_render_stage(args.issue, render_only=True, target="full", prep_only=True)
        except Exception as e:
            import traceback
            tb = traceback.format_exc()[-1200:]
            err_msg = f"❌ **Prep Lip-Sync Voice Error:** `{e}`\n\n```text\n{tb}\n```"
            try:
                post_issue_comment(args.issue, err_msg)
            except Exception:
                pass
            raise
    elif args.mode == "upload_only":
        try:
            run_upload_stage(args.issue)
        except Exception as e:
            import traceback
            tb = traceback.format_exc()[-1200:]
            err_msg = f"❌ **Upload Stage Error:** `{e}`\n\n```text\n{tb}\n```"
            try:
                post_issue_comment(args.issue, err_msg)
            except Exception:
                pass
            raise
    elif args.mode == "render_full":
        try:
            run_render_stage(args.issue, render_only=True, target="full")
        except Exception as e:
            import traceback
            tb = traceback.format_exc()[-1200:]
            err_msg = f"❌ **Render Full Video Error:** `{e}`\n\n```text\n{tb}\n```"
            try:
                post_issue_comment(args.issue, err_msg)
            except Exception:
                pass
            raise
    elif args.mode == "render_reel":
        try:
            run_render_stage(args.issue, render_only=True, target="reel")
        except Exception as e:
            import traceback
            tb = traceback.format_exc()[-1200:]
            err_msg = f"❌ **Render Reel Error:** `{e}`\n\n```text\n{tb}\n```"
            try:
                post_issue_comment(args.issue, err_msg)
            except Exception:
                pass
            raise
    else:
        render_only = (args.mode == "render_only")
        try:
            run_render_stage(args.issue, render_only=render_only, target="all")
        except Exception as e:
            import traceback
            tb = traceback.format_exc()[-1200:]
            err_msg = f"❌ **Render Stage Error:** `{e}`\n\n```text\n{tb}\n```"
            try:
                post_issue_comment(args.issue, err_msg)
            except Exception:
                pass
            raise


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""fetch_transcript.py - Pull a YouTube video's transcript as research notes.

Usage:
    python pipeline/fetch_transcript.py "https://www.youtube.com/watch?v=VIDEO_ID" --out output/ref_transcript.txt
"""
import argparse
import os
import re
import sys
from youtube_transcript_api import YouTubeTranscriptApi


def extract_video_id(url_or_id):
    m = re.search(r"(?:v=|youtu\.be/|shorts/)([A-Za-z0-9_-]{11})", url_or_id)
    return m.group(1) if m else url_or_id.strip()


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("url", help="YouTube video URL or 11-character video ID")
    ap.add_argument("--out", default="", help="Optional path to save plain text transcript")
    args = ap.parse_args()

    vid = extract_video_id(args.url)
    api = YouTubeTranscriptApi()
    tlist = api.list(vid)
    try:
        t = tlist.find_transcript(["en", "en-GB", "en-US"])
    except Exception:
        t = next(iter(tlist))
    fetched = t.fetch()
    print(f"Fetched transcript language: {t.language} ({t.language_code})")
    lines = [snippet.text.strip() for snippet in fetched if snippet.text.strip()]
    full_text = "\n".join(lines)

    if args.out:
        os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
        with open(args.out, "w", encoding="utf-8") as fh:
            fh.write(full_text)
        print(f"Saved {len(lines)} lines ({len(full_text)} chars) for {vid} -> {args.out}")
    else:
        print(full_text)


if __name__ == "__main__":
    main()

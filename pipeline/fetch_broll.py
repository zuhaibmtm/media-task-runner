#!/usr/bin/env python3
"""fetch_broll.py - Download fresh royalty-free HD B-roll (photos or videos) via Pexels free API.

Get a free API key at https://www.pexels.com/api/ and set PEXELS_API_KEY in your environment.

Usage:
    $env:PEXELS_API_KEY="your_key"
    python pipeline/fetch_broll.py "London Westminster" --type video --out output/assets/broll_london.mp4
    python pipeline/fetch_broll.py "London office" --type photo --out output/assets/bg_office.jpg
"""
import argparse
import json
import os
import sys
import urllib.parse
import urllib.request


def pexels_get(url, api_key):
    req = urllib.request.Request(url, headers={"Authorization": api_key, "User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=20) as resp:
        return json.loads(resp.read().decode("utf-8"))


def download_file(url, out_path):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "Mozilla/5.0"})
    with urllib.request.urlopen(req, timeout=60) as resp, open(out_path, "wb") as fh:
        fh.write(resp.read())


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("query", help="Search query, e.g. 'London Parliament'")
    ap.add_argument("--type", choices=["video", "photo"], default="video")
    ap.add_argument("--orientation", choices=["landscape", "portrait"], default="landscape")
    ap.add_argument("--index", type=int, default=0, help="Pick Nth result for variety")
    ap.add_argument("--out", required=True, help="Output file path")
    args = ap.parse_args()

    api_key = os.environ.get("PEXELS_API_KEY", "").strip()
    if not api_key:
        print(
            "Missing PEXELS_API_KEY environment variable.\n"
            "Get a free key at https://www.pexels.com/api/ then run:\n"
            '  $env:PEXELS_API_KEY="YOUR_KEY"',
            file=sys.stderr,
        )
        sys.exit(1)

    q = urllib.parse.quote(args.query)
    if args.type == "video":
        url = f"https://api.pexels.com/videos/search?query={q}&orientation={args.orientation}&per_page=10"
        data = pexels_get(url, api_key)
        vids = data.get("videos", [])
        if not vids:
            sys.exit(f"No Pexels videos found for '{args.query}'")
        pick = vids[args.index % len(vids)]
        files = sorted(pick.get("video_files", []), key=lambda f: abs((f.get("width") or 0) - 1920))
        dl_url = files[0]["link"]
    else:
        url = f"https://api.pexels.com/v1/search?query={q}&orientation={args.orientation}&per_page=10"
        data = pexels_get(url, api_key)
        photos = data.get("photos", [])
        if not photos:
            sys.exit(f"No Pexels photos found for '{args.query}'")
        pick = photos[args.index % len(photos)]
        dl_url = pick["src"]["large2x"]

    download_file(dl_url, args.out)
    print(f"Downloaded Pexels {args.type} for '{args.query}' -> {args.out}")


if __name__ == "__main__":
    main()

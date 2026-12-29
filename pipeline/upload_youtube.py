#!/usr/bin/env python3
"""upload_youtube.py - Upload video.mp4 + metadata.json as a Private YouTube draft.

Requires pipeline/client_secrets.json from Google Cloud Console (YouTube Data API v3).

Usage:
    python pipeline/upload_youtube.py --video output/video.mp4 --meta output/metadata.json
"""
import argparse
import json
import os
import re
import sys
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.http import MediaFileUpload

SCOPES = ["https://www.googleapis.com/auth/youtube.upload"]
HERE = os.path.dirname(os.path.abspath(__file__))
DEFAULT_SECRETS = os.path.join(HERE, "client_secrets.json")
TOKEN_PATH = os.path.join(HERE, "token.json")


def get_youtube_service(secrets_path):
    env_token = os.environ.get("YOUTUBE_TOKEN_JSON", "").strip()
    if env_token and not os.path.exists(TOKEN_PATH):
        with open(TOKEN_PATH, "w", encoding="utf-8") as fh:
            fh.write(env_token)

    # Load credentials using the scopes actually granted in the token file (avoids invalid_scope refresh failure)
    creds = Credentials.from_authorized_user_file(TOKEN_PATH) if os.path.exists(TOKEN_PATH) else None
    if not creds or not creds.valid:
        if creds and creds.expired and creds.refresh_token:
            try:
                creds.refresh(Request())
            except Exception as e:
                print(f"[!] YouTube token refresh failed: {e}", file=sys.stderr)
                if os.environ.get("GITHUB_ACTIONS"):
                    print(
                        "\n=======================================================\n"
                        "CRITICAL: YOUTUBE_TOKEN_JSON in GitHub Secrets has expired or been revoked.\n"
                        "To fix: Run 'python pipeline/auth_youtube.py' locally to generate a fresh token\n"
                        "and automatically sync it to GitHub Secrets.\n"
                        "Also ensure Google Cloud OAuth Consent Screen is set to 'In production'\n"
                        "(Publish App) to prevent tokens from expiring after 7 days.\n"
                        "=======================================================\n",
                        file=sys.stderr,
                    )
                    sys.exit(1)
                creds = None
        if not creds:
            if not os.path.exists(secrets_path):
                print(
                    f"\nMissing OAuth file: {secrets_path}\n"
                    "To enable automated uploads:\n"
                    "  1. Open Google Cloud Console -> APIs & Services -> Enable 'YouTube Data API v3'.\n"
                    "  2. Create OAuth 2.0 Client ID (Desktop App) and download JSON.\n"
                    f"  3. Save it as: {secrets_path}\n",
                    file=sys.stderr,
                )
                sys.exit(1)
            flow = InstalledAppFlow.from_client_secrets_file(secrets_path, SCOPES)
            creds = flow.run_local_server(
                port=8765,
                open_browser=False,
                authorization_prompt_message="OPEN THIS URL IN YOUR BROWSER:\n{url}\n",
            )
        with open(TOKEN_PATH, "w", encoding="utf-8") as fh:
            fh.write(creds.to_json())
    return build("youtube", "v3", credentials=creds)


def _trim_utf8_bytes(text: str, max_bytes: int) -> str:
    """Trim string cleanly on phrase/word boundaries so UTF-8 byte length <= max_bytes without ugly mid-number '...'."""
    text = " ".join((text or "").split()).strip()
    if len(text.encode("utf-8")) <= max_bytes:
        return text

    # 1) Prefer keeping complete clauses separated by '|', '!', '?', '—', ':' if >= 36 bytes
    clauses = re.split(r"(?<=[!?])\s+|\s*[|—:]\s*", text)
    built_clauses = []
    for cl in clauses:
        cl = cl.strip()
        if not cl:
            continue
        sep = " | " if built_clauses and not built_clauses[-1].endswith(("!", "?")) else " "
        cand = (built_clauses[-1] if not built_clauses else "")
        joined = (sep.join(built_clauses + [cl])).strip() if built_clauses else cl
        if len(joined.encode("utf-8")) <= max_bytes:
            built_clauses = [joined]
        else:
            break
    if built_clauses and len(built_clauses[0].encode("utf-8")) >= 38:
        return built_clauses[0].rstrip("|-:, ")

    # 2) Clean whole-word boundary trim (drop dangling trailing numbers or 1-word prepositions, no '...' mid-hook)
    words = text.split()
    out = []
    for w in words:
        cand = (" ".join(out + [w])).strip()
        if len(cand.encode("utf-8")) > max_bytes:
            break
        out.append(w)
    while len(out) > 3 and (
        re.match(r"^\d+[%+]?$", out[-1])
        or out[-1].lower() in {"புதிய", "மற்றும்", "இல்", "ஒரு", "new", "the", "in", "for", "of", "to", "vs"}
    ):
        out.pop()
    if out:
        return " ".join(out).rstrip("|-:, ")
    b = text.encode("utf-8")[:max_bytes]
    return b.decode("utf-8", errors="ignore").strip()


def sanitize_youtube_metadata(meta: dict) -> dict:
    """Enforce YouTube Data API v3 strict UTF-8 byte limits: title <= 100 bytes, no < or >, tags <= 450 bytes."""
    raw_title = (meta.get("title") or "The One Techie Tamil").replace("<", "").replace(">", "").strip()
    raw_title = " ".join(raw_title.split())
    if len(raw_title.encode("utf-8")) > 100:
        # Drop redundant trailing channel-name suffix first so the full bilingual Tamil+English hook stays 100% intact!
        stripped_brand = re.sub(
            r"\s*\|\s*The One Techie(?:\s+Tamil)?\s*$",
            "",
            raw_title,
            flags=re.IGNORECASE,
        ).strip()
        if stripped_brand and len(stripped_brand.encode("utf-8")) <= 100:
            raw_title = stripped_brand
        else:
            raw_title = _trim_utf8_bytes(stripped_brand or raw_title, 100)

    raw_desc = (meta.get("description") or "").replace("<", "").replace(">", "").strip()
    if len(raw_desc.encode("utf-8")) > 4800:
        raw_desc = raw_desc.encode("utf-8")[:4700].decode("utf-8", errors="ignore")

    clean_tags = []
    total_tag_bytes = 0
    seen_tags = set()
    for t in meta.get("tags", []):
        ct = str(t).replace("<", "").replace(">", "").replace("#", "").strip()
        if not ct or ct.lower() in seen_tags:
            continue
        ct_bytes = len(ct.encode("utf-8"))
        if ct_bytes > 90:
            continue
        # YouTube API counts quotes/commas per tag toward a 500-byte total keyword limit
        if total_tag_bytes + ct_bytes + 4 > 440:
            break
        seen_tags.add(ct.lower())
        clean_tags.append(ct)
        total_tag_bytes += ct_bytes + 4

    return {
        "title": raw_title,
        "description": raw_desc,
        "tags": clean_tags,
        "categoryId": str(meta.get("categoryId", "25")),
        "privacyStatus": meta.get("privacyStatus", "public"),
        "defaultLanguage": meta.get("defaultLanguage", "ta"),
        "defaultAudioLanguage": meta.get("defaultAudioLanguage", "ta"),
    }


def post_discussion_comment(youtube, video_id: str, comment_text: str):
    """Post creator discussion question at the top of the video comments."""
    if not comment_text or not video_id:
        return None
    try:
        req = youtube.commentThreads().insert(
            part="snippet",
            body={
                "snippet": {
                    "videoId": video_id,
                    "topLevelComment": {
                        "snippet": {
                            "textOriginal": comment_text.strip()
                        }
                    }
                }
            }
        )
        resp = req.execute()
        cid = resp.get("id", "")
        print(f"Posted creator discussion comment on video {video_id} (ID: {cid})")
        return cid
    except Exception as e:
        print(f"Note: Could not post discussion comment automatically ({e}). Ensure token has youtube.force-ssl scope.")
        return None


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video", required=True, help="Path to MP4 file")
    ap.add_argument("--meta", required=True, help="Path to metadata.json")
    ap.add_argument("--thumb", default="", help="Optional path to custom thumbnail PNG/JPG")
    ap.add_argument("--comment", default="", help="Optional creator engagement / discussion comment to post")
    ap.add_argument("--secrets", default=DEFAULT_SECRETS, help="Path to client_secrets.json")
    ap.add_argument("--cleanup", action="store_true", help="Delete uploaded video & related generated files after upload succeeds")
    ap.add_argument("--cleanup-files", nargs="*", default=[], help="Extra files to delete when --cleanup is set")
    args = ap.parse_args()

    raw_meta = json.load(open(args.meta, encoding="utf-8"))
    meta = sanitize_youtube_metadata(raw_meta)
    youtube = get_youtube_service(args.secrets)

    body = {
        "snippet": {
            "title": meta["title"],
            "description": meta["description"],
            "tags": meta.get("tags", []),
            "categoryId": str(meta.get("categoryId", "25")),  # 25 = News & Politics
            "defaultLanguage": meta.get("defaultLanguage", "ta"),
            "defaultAudioLanguage": meta.get("defaultAudioLanguage", "ta"),
        },
        "status": {
            "privacyStatus": meta.get("privacyStatus", "private"),
            "selfDeclaredMadeForKids": False,
            "containsSyntheticMedia": True,
        },
    }

    media = MediaFileUpload(args.video, chunksize=4 * 1024 * 1024, resumable=True)
    req = youtube.videos().insert(part="snippet,status", body=body, media_body=media)

    print(f"Uploading {args.video} as {body['status']['privacyStatus']}...")
    resp = None
    while resp is None:
        status, resp = req.next_chunk()
        if status:
            print(f"  Progress: {int(status.progress() * 100)}%")

    vid = resp["id"]
    print(f"Upload complete! Video ID: {vid}")
    if args.thumb and os.path.exists(args.thumb):
        try:
            youtube.thumbnails().set(
                videoId=vid,
                media_body=MediaFileUpload(args.thumb)
            ).execute()
            print(f"Custom thumbnail set: {args.thumb}")
        except Exception as e:
            print(f"Note: Could not set custom thumbnail automatically ({e}). Verify your phone number in YouTube Studio to enable custom thumbnails.")

    # Post Creator Engagement Discussion Comment if provided or in metadata
    comm_to_post = args.comment or raw_meta.get("pinned_comment") or raw_meta.get("discussion_comment")
    if comm_to_post:
        post_discussion_comment(youtube, vid, comm_to_post)

    print(f"Studio link: https://studio.youtube.com/video/{vid}/edit")

    if args.cleanup:
        try:
            media.stream().close()
        except Exception:
            pass
        del media, req
        vdir = os.path.dirname(os.path.abspath(args.video))
        stem = os.path.splitext(os.path.basename(args.video))[0]
        # Match both "video.mp4" -> "script.txt" and "video3.mp4" -> "video3_script.txt"
        prefix = "" if stem == "video" else f"{stem}_"
        candidates = [
            args.video,
            args.meta,
            args.thumb if args.thumb else "",
            os.path.join(vdir, f"{prefix}voiceover.mp3"),
            os.path.join(vdir, f"{prefix}transcript.srt"),
            os.path.join(vdir, f"{prefix}script.txt"),
            os.path.join(vdir, f"{prefix}slides.json"),
            *args.cleanup_files,
        ]
        removed = []
        for p in candidates:
            if p and os.path.exists(p):
                try:
                    os.remove(p)
                    removed.append(p)
                except OSError as e:
                    print(f"Note: could not remove {p}: {e}")
        print(f"Cleaned up {len(removed)} uploaded video files.")


if __name__ == "__main__":
    main()

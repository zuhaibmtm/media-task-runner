#!/usr/bin/env python3
"""upload_facebook.py - Upload a 9:16 vertical Reel to a Facebook Page via Meta Graph API.

Usage:
    python pipeline/upload_facebook.py --video output/reel.mp4 --caption "Your caption" --page-id 61596807849275 --token "YOUR_TOKEN"
"""
import argparse
import json
import os
import subprocess
import sys
import urllib.parse
import urllib.request
from base64 import b64encode


def update_github_secret(secret_name: str, secret_value: str) -> bool:
    try:
        from nacl import encoding, public
        p = subprocess.Popen(
            ["git", "credential", "fill"],
            stdin=subprocess.PIPE,
            stdout=subprocess.PIPE,
            stderr=subprocess.PIPE,
            text=True,
        )
        out, _ = p.communicate("protocol=https\nhost=github.com\n")
        cred = dict(line.split("=", 1) for line in out.strip().splitlines() if "=" in line)
        token = cred.get("password")
        if not token:
            return False

        repo = "zuhaibmtm/youtube_Automation"
        key_url = f"https://api.github.com/repos/{repo}/actions/secrets/public-key"
        req = urllib.request.Request(
            key_url,
            headers={
                "Authorization": f"token {token}",
                "Accept": "application/vnd.github.v3+json",
                "User-Agent": "Antigravity-Agent",
            },
        )
        with urllib.request.urlopen(req) as resp:
            key_data = json.loads(resp.read().decode("utf-8"))

        pk = public.PublicKey(key_data["key"].encode("utf-8"), encoding.Base64Encoder())
        sealed_box = public.SealedBox(pk)
        encrypted = b64encode(sealed_box.encrypt(secret_value.encode("utf-8"))).decode("utf-8")

        put_url = f"https://api.github.com/repos/{repo}/actions/secrets/{secret_name}"
        payload = json.dumps({"encrypted_value": encrypted, "key_id": key_data["key_id"]}).encode("utf-8")
        put_req = urllib.request.Request(
            put_url,
            data=payload,
            headers={
                "Authorization": f"token {token}",
                "Accept": "application/vnd.github.v3+json",
                "User-Agent": "Antigravity-Agent",
            },
            method="PUT",
        )
        with urllib.request.urlopen(put_req) as resp:
            if resp.status in (201, 204):
                print(f"[✓] Automatically saved '{secret_name}' into GitHub Secrets!")
                return True
    except Exception as e:
        print(f"[!] Note: Could not auto-sync secret to GitHub: {e}")
    return False


def _json_request(method: str, url: str, payload: dict = None, raw_bytes: bytes = None, extra_headers: dict = None) -> dict:
    headers = {"User-Agent": "Antigravity-Pipeline/1.0"}
    if extra_headers:
        headers.update(extra_headers)

    data = None
    if raw_bytes is not None:
        data = raw_bytes
    elif payload is not None:
        headers["Content-Type"] = "application/json"
        data = json.dumps(payload).encode("utf-8")

    req = urllib.request.Request(url, data=data, headers=headers, method=method)
    try:
        with urllib.request.urlopen(req, timeout=120) as resp:
            content = resp.read()
            if not content:
                return {}
            try:
                return json.loads(content.decode("utf-8"))
            except Exception:
                return {"raw": content.decode("utf-8", errors="ignore")}
    except urllib.error.HTTPError as e:
        err_body = e.read().decode("utf-8", errors="ignore")
        raise RuntimeError(f"Meta Graph API error (HTTP {e.code}): {err_body}") from e


def upload_facebook_reel(video_path: str, caption: str, page_id: str = "1380310265175414", token: str = None) -> str:
    import uuid
    fb_token = (token or os.environ.get("FACEBOOK_PAGE_ACCESS_TOKEN") or "").strip()
    if not fb_token:
        # Check INSTAGRAM_ACCESS_TOKEN fallback
        ig_token = os.environ.get("INSTAGRAM_ACCESS_TOKEN", "").strip()
        if ig_token and not ig_token.startswith("IG"):
            try:
                acc_url = f"https://graph.facebook.com/v21.0/me/accounts?fields=id,name,access_token&access_token={urllib.parse.quote(ig_token)}"
                acc = _json_request("GET", acc_url)
                for page in acc.get("data", []):
                    pid = str(page.get("id") or "").strip()
                    if pid == page_id or not page_id:
                        fb_token = page.get("access_token", "").strip()
                        page_id = pid
                        print(f"[✓] Auto-discovered Page token for '{page.get('name')}' (ID {page_id})")
                        break
            except Exception as e:
                print(f"[!] Could not auto-resolve page token from INSTAGRAM_ACCESS_TOKEN: {e}")

    if not fb_token:
        raise ValueError("Missing Facebook Page Access Token. Pass --token or set FACEBOOK_PAGE_ACCESS_TOKEN environment variable.")

    if not os.path.exists(video_path):
        raise FileNotFoundError(f"Video file not found: {video_path}")

    with open(video_path, "rb") as vf:
        video_bytes = vf.read()

    api_ver = "v21.0"
    print(f"Uploading Reel ({len(video_bytes)//1024} KB) to Facebook Page ID: {page_id}...")

    boundary = f"----WebKitFormBoundary{uuid.uuid4().hex}"
    body = []

    def add_field(name: str, val: str):
        body.append(f"--{boundary}\r\n".encode("utf-8"))
        body.append(f'Content-Disposition: form-data; name="{name}"\r\n\r\n'.encode("utf-8"))
        body.append(f"{val}\r\n".encode("utf-8"))

    add_field("description", caption[:5000])
    add_field("access_token", fb_token)

    body.append(f"--{boundary}\r\n".encode("utf-8"))
    body.append(b'Content-Disposition: form-data; name="source"; filename="reel.mp4"\r\n')
    body.append(b"Content-Type: video/mp4\r\n\r\n")
    body.append(video_bytes)
    body.append(b"\r\n")
    body.append(f"--{boundary}--\r\n".encode("utf-8"))

    full_body = b"".join(body)
    upload_url = f"https://graph-video.facebook.com/{api_ver}/{page_id}/videos"
    req = urllib.request.Request(
        upload_url,
        data=full_body,
        headers={
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "User-Agent": "Antigravity",
        },
        method="POST",
    )

    with urllib.request.urlopen(req, timeout=180) as resp:
        res = json.loads(resp.read().decode("utf-8"))

    video_id = str(res.get("id") or "").strip()
    if not video_id:
        raise RuntimeError(f"Facebook upload returned no video id: {res}")

    reel_url = f"https://www.facebook.com/reel/{video_id}"
    print(f"\n🎉 SUCCESS! Published Facebook Reel: {reel_url}")
    return reel_url


def main():
    parser = argparse.ArgumentParser(description="Upload Reel to Facebook Page")
    parser.add_argument("--video", required=True, help="Path to 9:16 MP4 video file")
    parser.add_argument("--caption", default="The One Techie Tamil Reel 🔥 #TheOneTechieTamil #TamilReels", help="Reel caption/description")
    parser.add_argument("--page-id", default="61596807849275", help="Facebook Page ID (default: 61596807849275)")
    parser.add_argument("--token", default=None, help="Facebook Page Access Token")
    args = parser.parse_args()

    try:
        url = upload_facebook_reel(args.video, args.caption, args.page_id, args.token)
        print(f"Reel URL: {url}")
        if args.token:
            update_github_secret("FACEBOOK_PAGE_ACCESS_TOKEN", args.token.strip())
            update_github_secret("FACEBOOK_PAGE_ID", str(args.page_id).strip())
    except Exception as e:
        print(f"Error: {e}", file=sys.stderr)
        sys.exit(1)


if __name__ == "__main__":
    main()

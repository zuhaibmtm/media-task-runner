#!/usr/bin/env python3
"""auth_youtube.py - Interactive OAuth helper to refresh and upload YOUTUBE_TOKEN_JSON to GitHub Secrets.

Usage:
    python pipeline/auth_youtube.py
"""
import json
import os
import subprocess
import sys
import urllib.request
from base64 import b64encode

from google_auth_oauthlib.flow import InstalledAppFlow
from nacl import encoding, public

SCOPES = [
    "https://www.googleapis.com/auth/youtube.upload",
    "https://www.googleapis.com/auth/youtube.force-ssl",
]
HERE = os.path.dirname(os.path.abspath(__file__))
SECRETS_PATH = os.path.join(HERE, "client_secrets.json")
TOKEN_PATH = os.path.join(HERE, "token.json")


def update_github_secret(secret_name: str, secret_value: str):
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
        print("[!] Warning: Could not find GitHub token in git credentials to auto-update secret.")
        return False

    # Get public key for repo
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

    # Encrypt secret using PyNaCl
    pk = public.PublicKey(key_data["key"].encode("utf-8"), encoding.Base64Encoder())
    sealed_box = public.SealedBox(pk)
    encrypted = b64encode(sealed_box.encrypt(secret_value.encode("utf-8"))).decode("utf-8")

    # PUT secret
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
            print(f"[✓] GitHub Secret '{secret_name}' successfully updated in {repo}!")
            return True
        else:
            print(f"[!] GitHub Secret update returned status: {resp.status}")
            return False


def main():
    if not os.path.exists(SECRETS_PATH):
        print(f"Error: {SECRETS_PATH} not found!", file=sys.stderr)
        sys.exit(1)

    print("=" * 60, flush=True)
    print("YouTube OAuth Authorization", flush=True)
    print("=" * 60, flush=True)
    print("Starting local authorization server on port 8765...", flush=True)
    flow = InstalledAppFlow.from_client_secrets_file(SECRETS_PATH, SCOPES)
    creds = flow.run_local_server(
        port=8765,
        open_browser=True,
        authorization_prompt_message="\n👉 PLEASE OPEN THIS URL IN YOUR BROWSER TO AUTHORIZE:\n{url}\n\nWaiting for authorization...",
    )

    token_json = creds.to_json()
    with open(TOKEN_PATH, "w", encoding="utf-8") as fh:
        fh.write(token_json)
    print(f"\n[✓] Fresh token saved to {TOKEN_PATH}")

    # Automatically sync to GitHub Secrets
    print("\nSyncing new token to GitHub Actions Secrets...")
    try:
        update_github_secret("YOUTUBE_TOKEN_JSON", token_json)
    except Exception as e:
        print(f"[!] Could not auto-sync to GitHub Secrets: {e}")
        print("\nYou can manually copy the token into GitHub Settings -> Secrets -> Actions -> YOUTUBE_TOKEN_JSON:")
        print(token_json)

    print("\n" + "=" * 60)
    print("IMPORTANT: TO PREVENT 7-DAY EXPIRATION")
    print("=" * 60)
    print("1. Open Google Cloud Console: https://console.cloud.google.com/apis/credentials/consent")
    print("2. Check 'Publishing status': If it says 'Testing', click 'PUBLISH APP'.")
    print("3. In 'In production' status, refresh tokens NEVER expire after 7 days!")
    print("=" * 60)


if __name__ == "__main__":
    main()

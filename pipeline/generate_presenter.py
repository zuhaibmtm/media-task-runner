#!/usr/bin/env python3
"""generate_presenter.py - Generate full-motion talking presenter video via HeyGen or Hedra API.

Standard-library Python 3 only. Requires HEYGEN_API_KEY or HEDRA_API_KEY in environment,
or you can manually upload output/assets/avatar_3d/presenter_greenscreen.png + audio in
the HeyGen / Hedra web UI and pass the downloaded MP4 into build_video.py --presenter-center.

Usage:
    python pipeline/generate_presenter.py --provider heygen --image-url https://... --script output/script.txt --voice-id VOICE_ID --out output/presenter.webm --transparent
    python pipeline/generate_presenter.py --provider heygen --image-url https://... --script output/script.txt --voice-id VOICE_ID --out output/presenter.mp4 --green-screen
    python pipeline/generate_presenter.py --provider hedra --model character-3 --prompt "A friendly tech host speaking calmly" --out output/presenter.mp4
"""
import argparse
import json
import os
import sys
import time
import urllib.error
import urllib.request


def api_request(url, method="GET", headers=None, payload=None):
    hdrs = {"User-Agent": "the-one-techie-pipeline/1.0"}
    if headers:
        hdrs.update(headers)
    data = None
    if payload is not None:
        data = json.dumps(payload).encode("utf-8")
        hdrs.setdefault("Content-Type", "application/json")
    req = urllib.request.Request(url, data=data, headers=hdrs, method=method)
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            return json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        body = e.read().decode("utf-8", errors="replace")
        raise RuntimeError(f"HTTP {e.code} from {url}: {body}") from e


def download_file(url, out_path):
    os.makedirs(os.path.dirname(os.path.abspath(out_path)), exist_ok=True)
    req = urllib.request.Request(url, headers={"User-Agent": "the-one-techie-pipeline/1.0"})
    with urllib.request.urlopen(req, timeout=120) as resp, open(out_path, "wb") as fh:
        fh.write(resp.read())


def print_missing_key_guide(provider, env_var):
    print(
        f"\nMissing {env_var} environment variable for {provider}.\n"
        "Option A (API automation):\n"
        f'  $env:{env_var}="YOUR_API_KEY"\n'
        "  Then re-run this script.\n\n"
        "Option B (Manual web UI, zero API setup):\n"
        "  1. Open Hedra (https://www.hedra.com) or HeyGen (https://app.heygen.com).\n"
        "  2. Upload output/assets/avatar_3d/presenter_greenscreen.png and your voiceover MP3.\n"
        "  3. Download the generated green-screen MP4 (e.g., output/presenter.mp4).\n"
        "  4. Composite dead-center with:\n"
        "     python pipeline/build_video.py --slides output/slides.json --audio output/voiceover.mp3 "
        "--srt output/transcript.srt --presenter-center output/presenter.mp4 --out output/video.mp4\n",
        file=sys.stderr,
    )
    sys.exit(1)


def run_heygen(args):
    api_key = os.environ.get("HEYGEN_API_KEY", "").strip()
    if not api_key:
        print_missing_key_guide("HeyGen", "HEYGEN_API_KEY")

    if not args.image_url or not args.voice_id or not args.script:
        sys.exit("HeyGen requires --image-url, --script, and --voice-id.")

    script_text = open(args.script, encoding="utf-8").read().strip() if os.path.exists(args.script) else args.script
    headers = {"X-Api-Key": api_key}

    if args.transparent:
        out_fmt = "webm"
        bg_cfg = {"remove_background": True}
    else:
        out_fmt = "mp4"
        bg_cfg = {"color": "#00FF00"}

    payload = {
        "type": "image",
        "image": {"type": "url", "url": args.image_url},
        "script": script_text,
        "voice_id": args.voice_id,
        "output_format": out_fmt,
        "background": bg_cfg,
    }

    print("Submitting HeyGen v3 video job...")
    resp = api_request("https://api.heygen.com/v3/videos", method="POST", headers=headers, payload=payload)
    data = resp.get("data") or resp
    video_id = data.get("video_id") or data.get("id")
    if not video_id:
        raise RuntimeError(f"Unexpected HeyGen response: {resp}")

    print(f"HeyGen job queued: {video_id}")
    status_url = f"https://api.heygen.com/v3/videos/{video_id}"
    while True:
        time.sleep(args.poll_interval)
        st = api_request(status_url, headers=headers)
        sdata = st.get("data") or st
        status = (sdata.get("status") or "").lower()
        print(f"  status: {status}")
        if status == "completed":
            dl_url = sdata.get("video_url") or sdata.get("url")
            if not dl_url:
                raise RuntimeError(f"Completed without video_url: {st}")
            download_file(dl_url, args.out)
            print(f"Saved HeyGen presenter -> {args.out}")
            return
        if status in ("failed", "error"):
            raise RuntimeError(f"HeyGen job failed: {st}")


def run_hedra(args):
    api_key = os.environ.get("HEDRA_API_KEY", "").strip()
    if not api_key:
        print_missing_key_guide("Hedra", "HEDRA_API_KEY")

    headers = {"Authorization": f"Key {api_key}"}
    inp = {"prompt": args.prompt}
    if args.aspect:
        inp["aspect_ratio"] = args.aspect
    if args.resolution:
        inp["resolution"] = args.resolution
    if args.duration_ms:
        inp["duration_ms"] = args.duration_ms
    if args.image_url:
        inp["start_keyframe_url"] = args.image_url
    if args.audio_url:
        inp["audio_url"] = args.audio_url

    submit_url = f"https://api.hedra.com/v3/models/{args.model}"
    print(f"Submitting Hedra v3 job to {args.model}...")
    resp = api_request(submit_url, method="POST", headers=headers, payload={"input": inp})
    job_id = resp.get("job_id") or resp.get("id")
    if not job_id:
        raise RuntimeError(f"Unexpected Hedra response: {resp}")

    print(f"Hedra job queued: {job_id}")
    poll_url = f"https://api.hedra.com/v3/jobs/{job_id}"
    while True:
        time.sleep(args.poll_interval)
        st = api_request(poll_url, headers=headers)
        status = (st.get("status") or "").lower()
        print(f"  status: {status}")
        if status in ("complete", "completed", "succeeded"):
            output = st.get("output") or {}
            dl_url = output.get("url") or output.get("video_url") or st.get("url")
            if not dl_url:
                raise RuntimeError(f"Completed without output url: {st}")
            download_file(dl_url, args.out)
            print(f"Saved Hedra presenter -> {args.out}")
            return
        if status in ("failed", "error", "canceled"):
            raise RuntimeError(f"Hedra job failed: {st}")


def main():
    ap = argparse.ArgumentParser(description="Generate talking presenter video via HeyGen or Hedra API.")
    ap.add_argument("--provider", choices=["heygen", "hedra"], required=True)
    ap.add_argument("--out", required=True, help="Output presenter video path (.mp4 or .webm)")
    ap.add_argument("--image-url", default="", help="Public URL to presenter portrait")
    ap.add_argument("--audio-url", default="", help="Public URL to voiceover audio (Hedra)")
    ap.add_argument("--script", default="", help="Script file path or raw text (HeyGen)")
    ap.add_argument("--voice-id", default="", help="HeyGen voice ID")
    mode = ap.add_mutually_exclusive_group()
    mode.add_argument("--transparent", action="store_true", help="HeyGen WebM with native alpha background")
    mode.add_argument("--green-screen", action="store_true", help="HeyGen MP4 with #00FF00 background (default)")
    ap.add_argument("--model", default="character-3", help="Hedra v3 model ID (default: character-3)")
    ap.add_argument("--prompt", default="A friendly tech presenter speaking naturally to camera on a solid bright green screen background", help="Prompt for Hedra")
    ap.add_argument("--aspect", default="1:1", help="Aspect ratio for Hedra (e.g. 1:1 or 16:9)")
    ap.add_argument("--resolution", default="720p", help="Resolution for Hedra")
    ap.add_argument("--duration-ms", type=int, default=0, help="Duration in ms for Hedra")
    ap.add_argument("--poll-interval", type=int, default=8, help="Polling interval in seconds")
    args = ap.parse_args()

    if args.provider == "heygen":
        run_heygen(args)
    else:
        run_hedra(args)


if __name__ == "__main__":
    main()

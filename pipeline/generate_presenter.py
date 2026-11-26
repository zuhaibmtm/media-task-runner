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
import shutil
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


def run_sadtalker(args):
    """Generate talking presenter video via SadTalker (Local GPU or Replicate API)."""
    image_src = args.image_path or args.image_url or "output/assets/avatar_3d/presenter_greenscreen.png"
    audio_src = args.audio_path or args.audio_url
    if not audio_src:
        sys.exit("SadTalker requires --audio-path or --audio-url.")
    if not os.path.exists(image_src) and not image_src.startswith("http"):
        sys.exit(f"Presenter image not found: {image_src}")

    # Check for local SadTalker installation (e.g., in Google Colab or local GPU environment)
    local_sadtalker_paths = [
        "/content/SadTalker/inference.py",
        os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))), "SadTalker", "inference.py"),
        "./SadTalker/inference.py",
    ]
    local_script = next((p for p in local_sadtalker_paths if os.path.exists(p)), None)

    if local_script:
        print(f"🚀 Running SadTalker on local GPU via {local_script}...")
        import tempfile
        import glob
        import subprocess

        sadtalker_dir = os.path.dirname(os.path.abspath(local_script))
        checkpoint_dir = os.path.join(sadtalker_dir, "checkpoints")
        abs_audio = os.path.abspath(audio_src)
        abs_image = os.path.abspath(image_src)
        abs_out = os.path.abspath(args.out)

        # Detect Python binary with Torch + CUDA support (e.g. Colab /usr/bin/python3)
        py_bin = sys.executable
        for cand in ["/usr/bin/python3", "/usr/local/bin/python3", sys.executable]:
            if os.path.exists(cand):
                try:
                    c_ret = subprocess.run([cand, "-c", "import torch; print(torch.cuda.is_available())"], capture_output=True, text=True)
                    if c_ret.returncode == 0 and "True" in c_ret.stdout:
                        py_bin = cand
                        break
                except Exception:
                    pass
        print(f"Using Python for SadTalker: {py_bin} (dir: {sadtalker_dir})")

        temp_res = tempfile.mkdtemp(prefix="sadtalker_res_")
        cmd = [
            py_bin,
            local_script,
            "--driven_audio", abs_audio,
            "--source_image", abs_image,
            "--checkpoint_dir", checkpoint_dir,
            "--still",
            "--preprocess", "full",
            "--result_dir", temp_res,
        ]
        # Check if GFPGAN enhancer is available in python environment
        try:
            chk_enh = subprocess.run([py_bin, "-c", "import gfpgan; print('ok')"], capture_output=True, text=True)
            if "ok" in chk_enh.stdout:
                cmd.extend(["--enhancer", "gfpgan"])
        except Exception:
            pass

        print(f"Executing: {' '.join(cmd[:6])}...")
        p = subprocess.run(cmd, cwd=sadtalker_dir, capture_output=True, text=True)
        if p.returncode != 0:
            print(f"SadTalker stdout:\n{p.stdout[-1500:]}\nSadTalker stderr:\n{p.stderr[-1500:]}")
            raise RuntimeError(f"SadTalker failed with code {p.returncode}")

        # Find generated mp4 in result_dir
        mp4_files = glob.glob(os.path.join(temp_res, "**", "*.mp4"), recursive=True)
        if not mp4_files:
            raise RuntimeError(f"SadTalker completed but no .mp4 was found in {temp_res}")
        shutil.copy2(mp4_files[0], abs_out)
        print(f"Saved Local GPU SadTalker presenter -> {abs_out}")
        return

    # Fallback to Replicate SadTalker API if token is provided
    replicate_token = os.environ.get("REPLICATE_API_TOKEN", "").strip()
    if replicate_token:
        print("🌐 Calling SadTalker via Replicate Cloud GPU API...")
        # If image/audio are local files, convert to data URI or read
        import base64
        def _to_uri(file_or_url, mime):
            if file_or_url.startswith("http"):
                return file_or_url
            with open(file_or_url, "rb") as fh:
                b64 = base64.b64encode(fh.read()).decode("utf-8")
                return f"data:{mime};base64,{b64}"

        source_img_uri = _to_uri(image_src, "image/png")
        audio_uri = _to_uri(audio_src, "audio/mp3")

        headers = {
            "Authorization": f"Token {replicate_token}",
            "Content-Type": "application/json",
        }
        payload = {
            "version": "3aa3dac9353cc4d6bd62a8fcf3e5f4d8fbabcfe92784ae4d6bf163a924d54238",
            "input": {
                "source_image": source_img_uri,
                "driven_audio": audio_uri,
                "use_enhancer": True,
                "preprocess": "full",
                "still_mode": True,
                "use_eyeblink": True,
                "size_of_image": 512,
            },
        }
        resp = api_request("https://api.replicate.com/v1/predictions", method="POST", headers=headers, payload=payload)
        pred_id = resp.get("id")
        if not pred_id:
            raise RuntimeError(f"Unexpected Replicate response: {resp}")
        print(f"Replicate SadTalker job queued: {pred_id}")
        poll_url = f"https://api.replicate.com/v1/predictions/{pred_id}"
        while True:
            time.sleep(args.poll_interval)
            st = api_request(poll_url, headers=headers)
            status = (st.get("status") or "").lower()
            print(f"  status: {status}")
            if status == "succeeded":
                output_url = st.get("output")
                if not output_url:
                    raise RuntimeError(f"Replicate completed without output: {st}")
                download_file(output_url, args.out)
                print(f"Saved Replicate SadTalker presenter -> {args.out}")
                return
            if status in ("failed", "canceled"):
                raise RuntimeError(f"Replicate SadTalker job failed: {st}")

    print(
        "\nSadTalker requires either:\n"
        "1. Google Colab GPU environment (run notebooks/sadtalker_colab_runner.ipynb)\n"
        "2. REPLICATE_API_TOKEN environment variable set.\n",
        file=sys.stderr,
    )
    sys.exit(1)


def main():
    ap = argparse.ArgumentParser(description="Generate talking presenter video via SadTalker, HeyGen or Hedra API.")
    ap.add_argument("--provider", choices=["sadtalker", "heygen", "hedra"], default="sadtalker")
    ap.add_argument("--out", required=True, help="Output presenter video path (.mp4 or .webm)")
    ap.add_argument("--image-url", default="", help="Public URL to presenter portrait")
    ap.add_argument("--image-path", default="", help="Local path to presenter portrait")
    ap.add_argument("--audio-url", default="", help="Public URL to voiceover audio (Hedra / Replicate)")
    ap.add_argument("--audio-path", default="", help="Local path to voiceover audio (SadTalker)")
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

    if args.provider == "sadtalker":
        run_sadtalker(args)
    elif args.provider == "heygen":
        run_heygen(args)
    else:
        run_hedra(args)


if __name__ == "__main__":
    main()

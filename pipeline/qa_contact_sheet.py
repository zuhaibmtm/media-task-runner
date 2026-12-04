#!/usr/bin/env python3
"""Generate a 1-frame-every-10s QA contact sheet JPEG from a rendered video."""
import os
import subprocess
import sys
import imageio_ffmpeg


def generate_contact_sheet(video_path: str, out_jpg: str, interval_sec: int = 10, cols: int = 5, rows: int = 8) -> bool:
    """Extract 1 frame every `interval_sec` seconds and tile into a single QA contact sheet JPEG."""
    if not video_path or not os.path.exists(video_path):
        return False
    os.makedirs(os.path.dirname(os.path.abspath(out_jpg)), exist_ok=True)
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    vf = f"fps=1/{max(1, int(interval_sec))},scale=480:-1,tile={cols}x{rows}"
    cmd = [
        ffmpeg_exe, "-y",
        "-i", video_path,
        "-vf", vf,
        "-frames:v", "1",
        "-q:v", "3",
        out_jpg,
    ]
    res = subprocess.run(cmd, capture_output=True, text=True)
    ok = res.returncode == 0 and os.path.exists(out_jpg) and os.path.getsize(out_jpg) > 1000
    if ok:
        print(f"[QA] Generated contact sheet -> {out_jpg}")
    else:
        print(f"[QA] Note: contact sheet generation skipped ({(res.stderr or '')[-200:]})")
    return ok


if __name__ == "__main__":
    if len(sys.argv) < 3:
        print("Usage: python qa_contact_sheet.py <input.mp4> <out_contact_sheet.jpg>")
        sys.exit(2)
    sys.exit(0 if generate_contact_sheet(sys.argv[1], sys.argv[2]) else 1)

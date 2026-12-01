#!/usr/bin/env python3
"""One-time helper to pre-bake grayscale foreground alpha mattes for Mask Man 1 & 2.

Produces:
  - pipeline/assets/studio_host/masked_host_studio_matte_1080p.mp4
  - pipeline/assets/studio_host/masked_host_studio_cam2_matte_1080p.mp4

Once committed to the repo, GitHub Actions needs zero ML/rembg dependencies at render time.
"""
import os
import subprocess
import imageio_ffmpeg
import numpy as np
from PIL import Image, ImageFilter
from rembg import new_session, remove

HERE = os.path.dirname(os.path.abspath(__file__))
STUDIO_DIR = os.path.join(HERE, "assets", "studio_host")


def bake_matte(src_mp4: str, dst_matte_mp4: str, session):
    ff = imageio_ffmpeg.get_ffmpeg_exe()
    w, h, fps = 1920, 1080, 24
    # Decode all frames from source MP4
    cmd_in = [
        ff, "-hide_banner", "-loglevel", "error",
        "-i", src_mp4,
        "-vf", f"scale={w}:{h},fps={fps}",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    res = subprocess.run(cmd_in, capture_output=True, check=True)
    fsize = w * h * 3
    n_frames = len(res.stdout) // fsize
    print(f"Segmenting {n_frames} frames from {os.path.basename(src_mp4)}...")

    raw_masks = []
    for i in range(n_frames):
        rgb = Image.frombytes("RGB", (w, h), res.stdout[i * fsize : (i + 1) * fsize])
        small = rgb.resize((640, 360), Image.BILINEAR)
        mask_small = remove(small, session=session, only_mask=True)
        arr = np.asarray(mask_small, dtype=np.float32)
        raw_masks.append(arr)

    # Mild 3-frame temporal smoothing prevents hair/shoulder edge jitter
    smoothed = []
    for i in range(n_frames):
        prev_m = raw_masks[max(0, i - 1)]
        curr_m = raw_masks[i]
        next_m = raw_masks[min(n_frames - 1, i + 1)]
        avg = 0.25 * prev_m + 0.50 * curr_m + 0.25 * next_m
        # Tighten soft edges slightly so background never bleeds through
        avg = np.clip((avg - 20.0) * (255.0 / 215.0), 0, 255).astype(np.uint8)
        m_img = Image.fromarray(avg, mode="L").resize((w, h), Image.BICUBIC)
        m_img = m_img.filter(ImageFilter.GaussianBlur(radius=1.2))
        smoothed.append(m_img.convert("RGB"))

    cmd_out = [
        ff, "-y", "-hide_banner", "-loglevel", "error",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", str(fps),
        "-i", "-",
        "-c:v", "libx264", "-preset", "slow", "-crf", "16", "-pix_fmt", "yuv420p",
        "-an", dst_matte_mp4,
    ]
    proc = subprocess.Popen(cmd_out, stdin=subprocess.PIPE)
    for m_rgb in smoothed:
        proc.stdin.write(m_rgb.tobytes())
    proc.stdin.close()
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"FFmpeg failed encoding {dst_matte_mp4}")
    print(f"[OK] Saved {dst_matte_mp4} ({os.path.getsize(dst_matte_mp4):,} bytes)")


def main():
    session = new_session("u2net_human_seg")
    pairs = [
        ("masked_host_studio_1080p.mp4", "masked_host_studio_matte_1080p.mp4"),
        ("masked_host_studio_cam2_1080p.mp4", "masked_host_studio_cam2_matte_1080p.mp4"),
        ("masked_host_studio_cam3_1080p.mp4", "masked_host_studio_cam3_matte_1080p.mp4"),
        ("masked_host_studio_cam4_1080p.mp4", "masked_host_studio_cam4_matte_1080p.mp4"),
    ]
    for src_name, dst_name in pairs:
        src_p = os.path.join(STUDIO_DIR, src_name)
        dst_p = os.path.join(STUDIO_DIR, dst_name)
        if os.path.exists(src_p) and not os.path.exists(dst_p):
            bake_matte(src_p, dst_p, session)


if __name__ == "__main__":
    main()

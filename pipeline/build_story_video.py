#!/usr/bin/env python3
"""build_story_video.py - Multi-layer investigative video compositor for The One Techie Tamil.

Combines three visual layers in a single fast 1080p FFmpeg encode pass:
1. Masked Studio Host (`host_studio`): Multi-camera (`studio_wide` 1.0x & `studio_closeup` 1.13x)
   ping-pong studio loop with Rimaz-style `IN THIS VIDEO` lower-third badge.
2. Dynamic Infographic Canvas (`disclaimer`, `infographic`: dossier, dashboard, comparison, takeaways).
3. Uploaded Google Flow Scene Videos (`scene_video` #1..#6) with smooth crossfades & location stamps.
"""
import argparse
import functools
import gc
import glob
import json
import math
import os
import re
import shutil
import subprocess
import sys
import tempfile
import textwrap
from concurrent.futures import ProcessPoolExecutor
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageEnhance, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)
if HERE not in sys.path:
    sys.path.insert(0, HERE)

from infographic_canvas import (
    ensure_infographic_data,
    get_qa_events,
    load_canvas_font,
    make_dashboard_base,
    render_behind_host_layer,
    render_comparison_split_frame,
    render_data_dashboard_frame,
    reset_qa_events,
    render_disclaimer_frame,
    render_dossier_highlight_frame,
    render_takeaways_grid_frame,
)

FPS = 24
TEXT = (248, 250, 252)
AMBER = (251, 191, 36)
ACCENT = (56, 189, 248)
RED = (220, 38, 38)

UNMASKED_HOST_CAM2_POSTER = os.path.join(HERE, "assets", "studio_host", "unmasked_host_cam2_poster.jpg")
UNMASKED_HOST_POSTER = os.path.join(HERE, "assets", "studio_host", "unmasked_host_poster.jpg")
DEFAULT_HOST_MP4 = os.path.join(HERE, "assets", "studio_host", "masked_host_studio_1080p.mp4")
DEFAULT_HOST_MATTE_MP4 = os.path.join(HERE, "assets", "studio_host", "masked_host_studio_matte_1080p.mp4")
DEFAULT_HOST_POSTER = os.path.join(HERE, "assets", "studio_host", "masked_host_poster.jpg")
DEFAULT_HOST_CAM2_MP4 = os.path.join(HERE, "assets", "studio_host", "masked_host_studio_cam2_1080p.mp4")
DEFAULT_HOST_CAM2_MATTE_MP4 = os.path.join(HERE, "assets", "studio_host", "masked_host_studio_cam2_matte_1080p.mp4")
DEFAULT_HOST_CAM2_POSTER = os.path.join(HERE, "assets", "studio_host", "masked_host_cam2_poster.jpg")
DEFAULT_HOST_CAM3_MP4 = os.path.join(HERE, "assets", "studio_host", "masked_host_studio_cam3_1080p.mp4")
DEFAULT_HOST_CAM3_MATTE_MP4 = os.path.join(HERE, "assets", "studio_host", "masked_host_studio_cam3_matte_1080p.mp4")
DEFAULT_HOST_CAM3_POSTER = os.path.join(HERE, "assets", "studio_host", "masked_host_cam3_poster.jpg")
DEFAULT_HOST_CAM4_MP4 = os.path.join(HERE, "assets", "studio_host", "masked_host_studio_cam4_1080p.mp4")
DEFAULT_HOST_CAM4_MATTE_MP4 = os.path.join(HERE, "assets", "studio_host", "masked_host_studio_cam4_matte_1080p.mp4")
DEFAULT_HOST_CAM4_POSTER = os.path.join(HERE, "assets", "studio_host", "masked_host_cam4_poster.jpg")
DEFAULT_DISCLAIMER_MP4 = os.path.join(HERE, "assets", "studio_host", "disclaimer_intro_1080p.mp4")

HOST_CAM_ASSETS = {
    1: (DEFAULT_HOST_MP4, DEFAULT_HOST_MATTE_MP4, DEFAULT_HOST_POSTER),
    2: (DEFAULT_HOST_CAM2_MP4, DEFAULT_HOST_CAM2_MATTE_MP4, DEFAULT_HOST_CAM2_POSTER),
    3: (DEFAULT_HOST_CAM3_MP4, DEFAULT_HOST_CAM3_MATTE_MP4, DEFAULT_HOST_CAM3_POSTER),
    4: (DEFAULT_HOST_CAM4_MP4, DEFAULT_HOST_CAM4_MATTE_MP4, DEFAULT_HOST_CAM4_POSTER),
}


@functools.lru_cache(maxsize=64)
def load_font(size, bold=True):
    """Load bold or regular font with prioritized Tamil & Latin Unicode support."""
    candidates = [
        os.path.join(HERE, "assets", "fonts", "NirmalaB.ttf"),
        os.path.join(HERE, "assets", "fonts", "HindMadurai-Bold.ttf"),
        os.path.join(HERE, "assets", "fonts", "MuktaMalar-Bold.ttf"),
        os.path.join(ROOT, "output", "assets", "fonts", "NirmalaB.ttf"),
        r"C:\Windows\Fonts\NirmalaB.ttf" if bold else r"C:\Windows\Fonts\Nirmala.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansTamilUI-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSansTamilUI-Regular.ttf",
    ]
    for pattern in (
        os.path.join(HERE, "assets", "fonts", "*Tamil*.ttf"),
        "/usr/share/fonts/truetype/noto/*Tamil*.ttf",
    ):
        for matched in glob.glob(pattern):
            if matched not in candidates:
                candidates.append(matched)

    candidates.extend([
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
    ])
    for path in candidates:
        if os.path.exists(path):
            try:
                return ImageFont.truetype(path, size)
            except Exception:
                continue
    return ImageFont.load_default()


def get_audio_duration(ffmpeg_exe, audio_path):
    if not os.path.exists(audio_path):
        raise RuntimeError(f"Audio file not found: {audio_path}")
    fsize = os.path.getsize(audio_path)
    if fsize < 500:
        raise RuntimeError(f"Audio file is too small or empty ({fsize} bytes): {audio_path}")
    res = subprocess.run(
        [ffmpeg_exe, "-i", audio_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr)
    if not m:
        raise RuntimeError(
            f"Could not read duration from {audio_path} ({fsize} bytes). FFmpeg output:\n{res.stderr[-1000:]}"
        )
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def load_scene_video_frames(ffmpeg_exe, video_path, w, h, fps=FPS, max_frames=216):
    """Stream-decode an MP4 video clip (Google Flow scene or Masked Studio Host) into 1920x1080 RGB PIL frames."""
    if not video_path or not os.path.exists(video_path):
        return []
    cmd = [
        ffmpeg_exe, "-hide_banner", "-loglevel", "error",
        "-i", video_path,
        "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps}",
        "-frames:v", str(max_frames),
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    fsize = w * h * 3
    frames = []
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while len(frames) < max_frames:
            buf = proc.stdout.read(fsize)
            if not buf or len(buf) < fsize:
                break
            frames.append(Image.frombytes("RGB", (w, h), buf))
    finally:
        if proc.stdout:
            proc.stdout.close()
        proc.wait()
    if not frames:
        print(f"Note: could not decode scene video {video_path}", flush=True)
        return []

    # Auto-detect & center-crop baked-in 2.35:1 / 2.39:1 black cinema letterbox bars on B-roll clips
    vp_low = str(video_path).replace("\\", "/").lower()
    is_broll_clip = not any(
        skip_k in vp_low
        for skip_k in ("lipsync_clips", "studio_host", "cloud_motion_clips", "news_bumper", "subscribe_bumper", "disclaimer")
    )
    if is_broll_clip and len(frames) >= 2:
        try:
            import numpy as _np_lb
            sample_a = _np_lb.asarray(frames[min(3, len(frames) - 1)], dtype=_np_lb.uint8)
            sample_b = _np_lb.asarray(frames[len(frames) // 2], dtype=_np_lb.uint8)
            row_luma = 0.5 * (sample_a.mean(axis=(1, 2)) + sample_b.mean(axis=(1, 2)))
            row_peak = _np_lb.maximum(sample_a.max(axis=(1, 2)), sample_b.max(axis=(1, 2)))
            max_bar = int(h * 0.20)
            top_bar = 0
            while top_bar < max_bar and row_luma[top_bar] < 16.0 and row_peak[top_bar] < 46:
                top_bar += 1
            bot_bar = 0
            while bot_bar < max_bar and row_luma[h - 1 - bot_bar] < 16.0 and row_peak[h - 1 - bot_bar] < 46:
                bot_bar += 1
            mid_luma = float(row_luma[h // 3 : (2 * h) // 3].mean())
            if top_bar >= 34 and bot_bar >= 34 and abs(top_bar - bot_bar) <= 28 and mid_luma > 24.0:
                pad_in = 2
                y0_c = min(h // 3, top_bar + pad_in)
                y1_c = max((2 * h) // 3, h - bot_bar - pad_in)
                act_h = max(120, y1_c - y0_c)
                act_w = min(w, max(160, int(round(act_h * (w / float(h))))))
                x0_c = (w - act_w) // 2
                crop_box = (x0_c, y0_c, x0_c + act_w, y0_c + act_h)
                frames = [fr.crop(crop_box).resize((w, h), Image.BILINEAR) for fr in frames]
                print(
                    f"[✓] Auto-cropped cinema letterbox bars (top={top_bar}px, bottom={bot_bar}px) -> full 16:9: {video_path}",
                    flush=True,
                )
        except Exception as _lb_err:
            print(f"Note: letterbox check skipped on {video_path}: {_lb_err}", flush=True)

    print(f"Loaded moving video clip: {video_path} ({len(frames)} frames / {len(frames)/fps:.1f}s)", flush=True)
    return frames


def load_scene_matte_frames(ffmpeg_exe, matte_path, w, h, fps=FPS, max_frames=216):
    """Stream-decode a pre-baked grayscale alpha matte MP4 into 1920x1080 'L' PIL frames."""
    if not matte_path or not os.path.exists(matte_path):
        return []
    cmd = [
        ffmpeg_exe, "-hide_banner", "-loglevel", "error",
        "-i", matte_path,
        "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps}",
        "-frames:v", str(max_frames),
        "-f", "rawvideo", "-pix_fmt", "gray", "-",
    ]
    fsize = w * h
    frames = []
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while len(frames) < max_frames:
            buf = proc.stdout.read(fsize)
            if not buf or len(buf) < fsize:
                break
            frames.append(Image.frombytes("L", (w, h), buf))
    finally:
        if proc.stdout:
            proc.stdout.close()
        proc.wait()
    if frames:
        print(f"Loaded host alpha matte: {matte_path} ({len(frames)} frames)", flush=True)
    return frames


def load_scene_image(path, w, h):
    """Load and cover-scale scene image with extra headroom for Ken Burns motion."""
    im = Image.open(path).convert("RGB")
    tw, th = int(w * 1.24), int(h * 1.24)
    iw, ih = im.size
    scale = max(tw / iw, th / ih)
    nw, nh = int(iw * scale), int(ih * scale)
    im = im.resize((nw, nh), Image.LANCZOS)
    x0 = (nw - tw) // 2
    y0 = (nh - th) // 2
    return im.crop((x0, y0, x0 + tw, y0 + th))


def camera_frame(img_hi, motion, prog, w, h, crop_mode="wide"):
    """Apply smooth Ken Burns camera move from pre-scaled image to (w, h)."""
    e = 0.5 - 0.5 * math.cos(math.pi * prog)
    bw, bh = img_hi.size
    if motion == "zoom_in":
        zoom = 1.0 + 0.14 * e
        pan_x, pan_y = 0.0, -0.02 * e
    elif motion == "zoom_out":
        zoom = 1.14 - 0.14 * e
        pan_x, pan_y = 0.0, 0.02 * (1.0 - e)
    elif motion == "pan_left":
        zoom = 1.08
        pan_x, pan_y = 0.6 - 1.2 * e, 0.0
    elif motion == "pan_right":
        zoom = 1.08
        pan_x, pan_y = -0.6 + 1.2 * e, 0.0
    else:
        zoom = 1.02 + 0.16 * (prog ** 0.75)
        pan_x, pan_y = 0.0, -0.03 * e

    if crop_mode == "tight":
        zoom = min(1.23, zoom * 1.10)
        pan_x = max(-0.85, min(0.85, pan_x * 0.7 + 0.18))
        pan_y = max(-0.85, min(0.85, pan_y - 0.08))

    cw = int(bw / zoom)
    ch = int(bh / zoom)
    max_dx = max(0, (bw - cw) // 2)
    max_dy = max(0, (bh - ch) // 2)
    x0 = max(0, min(bw - cw, (bw - cw) // 2 + int(max_dx * pan_x)))
    y0 = max(0, min(bh - ch, (bh - ch) // 2 + int(max_dy * pan_y)))
    return img_hi.crop((x0, y0, x0 + cw, y0 + ch)).resize((w, h), Image.BILINEAR)


def studio_host_frame(
    frames: list,
    global_t: float,
    crop_mode: str,
    prog: float,
    w: int,
    h: int,
    fps: int = FPS,
    matte_frames: list = None,
    host_graphic: dict = None,
    elapsed: float = 0.0,
    seg_dur: float = 4.0,
    host_cam: int = 1,
    is_lipsync: bool = False,
    media_offset: float = 0.0,
) -> Image.Image:
    """Render Studio Host (linear 1:1 playback when lip-synced, ping-pong looped otherwise) with behind-host graphics."""
    n = len(frames)
    is_closeup = crop_mode in ("studio_closeup", "tight")
    if n == 1:
        idx = 0
        base = frames[0]
    elif is_lipsync:
        # Strict 1:1 linear playback (+ optional media_offset when trimmed after an extended card) matching master voiceover
        idx = min(n - 1, max(0, int(round((elapsed + float(media_offset or 0.0)) * fps))))
        base = frames[idx]
    else:
        # Offset phase by 37 frames on close-up cuts so camera switches land on a fresh natural expression
        raw_idx = int(global_t * fps) + (37 if is_closeup else 0)
        cycle = 2 * (n - 1)
        pos = raw_idx % cycle
        idx = pos if pos < n else cycle - pos
        base = frames[idx]

    if is_lipsync:
        if is_closeup:
            z = 1.10 + 0.015 * math.sin(math.pi * prog)
            cw, ch = w / z, h / z
            x0 = (w - cw) * (0.44 if host_cam in (2, 4) else 0.56 if host_cam == 3 else 0.50)
            y0 = (h - ch) * 0.28
        else:
            z = 1.00 + 0.015 * (0.5 - 0.5 * math.cos(math.pi * prog))
            cw, ch = w / z, h / z
            x0 = (w - cw) * 0.50
            y0 = (h - ch) * 0.42
    elif is_closeup:
        # 1.32x second-camera punch-in centered on host's eyes and mask (zero top/bottom black bars)
        z = 1.32 + 0.025 * math.sin(math.pi * prog)
        cw = w / z
        ch = h / z
        x0 = (w - cw) * 0.50
        y0 = (h - ch) * 0.36
    else:
        # Full-bleed 1.18x base framing removes the 82px top/bottom black letterbox bars with subtle 0.022x breathing drift
        z = 1.18 + 0.022 * (0.5 - 0.5 * math.cos(math.pi * prog))
        cw = w / z
        ch = h / z
        x0 = (w - cw) * 0.50
        y0 = (h - ch) * 0.50

    bg_layer = base.transform((w, h), Image.EXTENT, (x0, y0, x0 + cw, y0 + ch), Image.BILINEAR)

    if matte_frames:
        nm = len(matte_frames)
        if nm == 1:
            m_idx = 0
        elif is_lipsync:
            m_cyc = 2 * (nm - 1)
            m_pos = idx % m_cyc
            m_idx = m_pos if m_pos < nm else m_cyc - m_pos
        else:
            m_idx = min(idx, nm - 1)
        # Subtle dynamic multi-cam studio ambient light shift behind host (zero effect on host skin/mask)
        ambient_col = (14, 42, 74) if (host_cam in (1, 3)) else (48, 28, 12)
        pulse_a = 0.08 + 0.04 * (0.5 + 0.5 * math.sin(global_t * 1.6))
        studio_bg = Image.blend(bg_layer, Image.new("RGB", (w, h), ambient_col), pulse_a)
        mid_layer = render_behind_host_layer(studio_bg, host_graphic, elapsed, seg_dur, host_cam, w, h) if host_graphic else studio_bg
        matte_crop = matte_frames[m_idx].transform((w, h), Image.EXTENT, (x0, y0, x0 + cw, y0 + ch), Image.BILINEAR)
        return Image.composite(bg_layer, mid_layer, matte_crop)

    return bg_layer


def get_scene_frame(scene_media, scene_cfg, prog, elapsed, global_t, seg_dur, info_ctx, w, h, fps=FPS):
    """Dispatch frame generation across Disclaimer Video, Masked Host Studio, and Story Video."""
    kind = scene_cfg.get("kind", "scene_video")

    if kind in ("disclaimer", "disclaimer_video", "news_bumper"):
        if scene_media["type"] == "video" and scene_media["frames"]:
            frames = scene_media["frames"]
            idx = min(len(frames) - 1, max(0, int(elapsed * fps)))
            return frames[idx].copy()
        return render_disclaimer_frame(elapsed, w, h)

    v_rel_low = str(scene_cfg.get("video") or "").replace("\\", "/").lower()
    if "news_bumper" in v_rel_low or "cloud_motion_clips" in v_rel_low or kind == "explainer_card":
        if scene_media["type"] == "video" and scene_media["frames"]:
            frames = scene_media["frames"]
            # 1:1 pixel-exact linear playback (no sinusoidal speed warp, no reverse ping-pong, no 1.045x zoom blur)
            idx = min(len(frames) - 1, max(0, int(round(elapsed * fps))))
            return frames[idx].copy()

    if kind == "host_studio":
        if scene_media["type"] == "video" and scene_media["frames"]:
            return studio_host_frame(
                scene_media["frames"],
                global_t,
                scene_cfg.get("crop_mode", "studio_wide"),
                prog,
                w,
                h,
                fps,
                matte_frames=scene_media.get("matte_frames"),
                host_graphic=scene_cfg.get("host_graphic"),
                elapsed=elapsed,
                seg_dur=seg_dur,
                host_cam=int(scene_cfg.get("host_cam", 1)),
                is_lipsync=bool(scene_cfg.get("is_lipsync", False)),
                media_offset=float(scene_cfg.get("media_offset", 0.0) or 0.0),
            )
        return camera_frame(scene_media["img"], "zoom_in", prog, w, h, crop_mode="wide")

    if kind == "infographic":
        itype = scene_cfg.get("infographic_type", "dashboard")
        info_data = info_ctx["data"]
        if itype == "dossier":
            return render_dossier_highlight_frame(info_ctx["bg_dark"], elapsed, seg_dur, info_data["dossier"], w, h)
        if itype == "comparison":
            return render_comparison_split_frame(info_ctx["bg_dark"], elapsed, info_data["comparison"], w, h)
        if itype == "takeaways":
            return render_takeaways_grid_frame(info_ctx["bg_blurred"], elapsed, info_data["takeaways"], w=w, h=h)
        return render_data_dashboard_frame(info_ctx["dash_base"], elapsed, info_data["dashboard"], w, h)

    # Default: Uploaded Google Flow story video (smooth ping-pong forward <-> backward motion — never pauses or freezes!)
    motion = scene_cfg.get("motion", "zoom_in")
    crop_mode = scene_cfg.get("crop_mode", "wide")
    if scene_media["type"] == "video":
        frames = scene_media["frames"]
        n = len(frames)
        if n == 1:
            base_frame = frames[0].copy()
        else:
            # Smooth continuous ping-pong (forward <-> backward) with sinusoidal turnaround & sub-frame blending
            cycle = 2.0 * (n - 1)
            phase = ((elapsed * fps * 0.80) % cycle) / cycle
            exact_pos = (n - 1) * 0.5 * (1.0 - math.cos(2.0 * math.pi * phase))
            idx0 = min(n - 1, max(0, int(exact_pos)))
            idx1 = min(n - 1, idx0 + 1)
            frac = exact_pos - idx0
            if frac > 0.02 and idx1 != idx0:
                base_frame = Image.blend(frames[idx0], frames[idx1], frac)
            else:
                base_frame = frames[idx0].copy()
        if crop_mode == "tight":
            # Crisp 1.04x -> 1.10x punch-in without heavy 1080p upscaling softness
            e = 0.5 - 0.5 * math.cos(math.pi * prog)
            z = 1.04 + 0.06 * e
            cw, ch = w / z, h / z
            x0 = (w - cw) * (0.50 + 0.08 * e)
            y0 = (h - ch) * 0.44
            bg_out = base_frame.transform((w, h), Image.EXTENT, (x0, y0, x0 + cw, y0 + ch), Image.BILINEAR)
        else:
            # Subtle 1.00x -> 1.045x documentary lens push keeps slow-motion B-roll fluid
            z = 1.0 + 0.045 * (0.5 - 0.5 * math.cos(math.pi * prog))
            if z > 1.002:
                cw, ch = w / z, h / z
                x0, y0 = (w - cw) * 0.5, (h - ch) * 0.5
                bg_out = base_frame.transform((w, h), Image.EXTENT, (x0, y0, x0 + cw, y0 + ch), Image.BILINEAR)
            else:
                bg_out = base_frame
    else:
        bg_out = camera_frame(scene_media["img"], motion, prog, w, h, crop_mode=crop_mode)

    if kind == "documentary_card":
        # Full-screen Neon Box / Chart / Stat / Cutout over darkened moving B-roll (no silent host loop)
        dark_bg = ImageEnhance.Brightness(bg_out).enhance(0.32)
        hg = scene_cfg.get("host_graphic")
        if hg:
            return render_behind_host_layer(dark_bg, hg, elapsed, seg_dur, host_cam=1, w=w, h=h)
        return dark_bg

    return bg_out


def apply_bottom_scrim_rgb(frame_rgb: Image.Image, w: int, h: int, scrim_mask: Image.Image, dark_bar: Image.Image) -> Image.Image:
    """Fast bottom subtitle readability gradient without full-frame RGBA conversion."""
    grad_h = scrim_mask.height
    bottom_crop = frame_rgb.crop((0, h - grad_h, w, h))
    darkened = Image.composite(dark_bar, bottom_crop, scrim_mask)
    frame_rgb.paste(darkened, (0, h - grad_h))
    return frame_rgb


_OVERLAY_FONT_CACHE = {}


def _get_overlay_font(size: int, bold: bool = True):
    key = (size, bold)
    if key not in _OVERLAY_FONT_CACHE:
        _OVERLAY_FONT_CACHE[key] = load_canvas_font(size, bold=bold)
    return _OVERLAY_FONT_CACHE[key]


def _slide_progress(elapsed: float, start: float, end: float, anim: float = 0.35) -> float:
    """Smooth 0->1->0 slide/ease factor across [start, end]."""
    if elapsed < start + anim:
        return max(0.0, min(1.0, (elapsed - start) / anim))
    if elapsed > end - anim:
        return max(0.0, min(1.0, (end - elapsed) / anim))
    return 1.0


def draw_overlays_rgb(
    frame_rgb: Image.Image,
    scene_cfg: dict,
    t: float,
    total_dur: float,
    channel_name: str,
    elapsed: float,
    w: int,
    h: int,
    mid_sub_t: float = 0.0,
    info_ctx: dict = None,
):
    """Draw clean pure-RGB broadcast badges, IN THIS VIDEO pill, callouts, and Subscribe CTA."""
    kind = scene_cfg.get("kind", "scene_video")
    if kind in ("disclaimer", "disclaimer_video"):
        return frame_rgb

    d = ImageDraw.Draw(frame_rgb)
    vid_rel = str(scene_cfg.get("video") or "").lower()
    is_motion_card = any(
        k in vid_rel for k in ("cloud_motion_clips", "news_bumper", "editorial_", "tamil_", "manim_")
    )

    # 1. Clean Rimaz/Vox-style frame: no persistent top-right corner watermark (avoids duplicate/triplicate brand badges)

    # 2. Rimaz-style editorial torn-paper 'IN THIS VIDEO' lower-third on opening Host Studio segment
    itv_raw = (scene_cfg.get("in_this_video") or "").strip()
    itv_tag = re.sub(r"\s+", " ", re.sub(r"[^\x20-\x7E£$€₹]+", " ", itv_raw)).strip(" -|•:;,")
    # Guard against Tamil-stripped number/punctuation fragments like '2026 40% !'
    if not re.search(r"[A-Za-z]{3,}", itv_tag):
        itv_tag = ""
    if itv_tag and 0.45 <= elapsed <= 7.8 and not is_motion_card:
        sz_itv = 21
        f_lbl = _get_overlay_font(19, bold=True)
        f_b = _get_overlay_font(sz_itv, bold=True)
        tag_u = itv_tag.upper()[:38]
        lbl_txt = "IN THIS VIDEO"
        lbl_tw = d.textbbox((0, 0), lbl_txt, font=f_lbl)[2]
        lbl_box_w = lbl_tw + 36
        tw_t = d.textbbox((0, 0), tag_u, font=f_b)[2]
        while lbl_box_w + tw_t + 44 > 820 and sz_itv > 14:
            sz_itv -= 1
            f_b = _get_overlay_font(sz_itv, bold=True)
            tw_t = d.textbbox((0, 0), tag_u, font=f_b)[2]
        total_pw = max(390, lbl_box_w + tw_t + 44)
        sp = _slide_progress(elapsed, 0.45, 7.8, 0.35)
        slide_ox = int((1.0 - sp) * -(total_pw + 60))
        x0, y0, y1 = 46 + slide_ox, 840, 898
        # Cream editorial strip (#F4EFE6) + crimson tag (#C82828) + canary yellow accent rule (#F7D117)
        d.rounded_rectangle([x0 + 3, y0 + 5, x0 + total_pw + 3, y1 + 5], radius=3, fill=(5, 12, 18))
        d.rounded_rectangle([x0, y0, x0 + total_pw, y1], radius=3, fill=(244, 239, 230))
        d.rectangle([x0, y1 - 5, x0 + total_pw, y1], fill=(247, 209, 23))
        d.rounded_rectangle([x0, y0, x0 + lbl_box_w, y1], radius=3, fill=(200, 40, 40))
        d.text((x0 + 18, y0 + 17), lbl_txt, font=f_lbl, fill=(255, 255, 255))
        d.text((x0 + lbl_box_w + 18, y0 + 16), tag_u, font=f_b, fill=(20, 20, 20))

    # 3. Chapter stamp on major B-roll chapter starts (hidden on motion-graphic cards/bumpers)
    chapter_title = (scene_cfg.get("stamp") or "").strip()
    if kind == "scene_video" and not is_motion_card and chapter_title and elapsed < 0.16 and t > 2.0:
        whip_p = elapsed / 0.16
        shift_x = int((1.0 - whip_p) * 260)
        frame_rgb = frame_rgb.transform((w, h), Image.AFFINE, (1, 0, shift_x, 0, 1, 0), Image.BILINEAR).filter(ImageFilter.GaussianBlur(radius=8))
        d = ImageDraw.Draw(frame_rgb)
    if kind == "scene_video" and not is_motion_card and chapter_title and 0.32 <= elapsed <= 4.4 and not (4.3 <= t <= 6.5):
        sz_loc = 20
        ch_u = chapter_title.upper()
        f_loc = _get_overlay_font(sz_loc, bold=True)
        tw = d.textbbox((0, 0), ch_u, font=f_loc)[2]
        max_pill_w = max(240, w - 340)
        while tw + 40 > max_pill_w and sz_loc > 13:
            sz_loc -= 2
            f_loc = _get_overlay_font(sz_loc, bold=True)
            tw = d.textbbox((0, 0), ch_u, font=f_loc)[2]
        sx0 = 40
        pill_w = tw + 40
        d.rounded_rectangle([sx0, 26, sx0 + pill_w, 64], radius=3, fill=(200, 40, 40))
        d.text((sx0 + 20, 33), ch_u, font=f_loc, fill=(255, 255, 255))

    # 4. Key Fact Callout Card on secondary B-roll beats (skip on motion cards so cards never double-stack)
    callout_text = (scene_cfg.get("callout") or "").strip()
    if kind == "scene_video" and not is_motion_card and callout_text and 0.45 <= elapsed <= 7.5:
        f_tag = _get_overlay_font(16, bold=True)
        f_val = _get_overlay_font(26, bold=True)
        c_str = callout_text.upper()
        tw_val = d.textbbox((0, 0), c_str, font=f_val)[2]
        card_w = max(290, tw_val + 56)
        ca = _slide_progress(elapsed, 0.45, 7.5, 0.35)
        slide_x = int((1.0 - ca) * -(card_w + 60))
        cx0, cy0 = 44 + slide_x, h - 238
        d.rounded_rectangle([cx0 + 3, cy0 + 5, cx0 + card_w + 3, cy0 + 89], radius=4, fill=(4, 10, 14))
        d.rounded_rectangle([cx0, cy0, cx0 + card_w, cy0 + 84], radius=4, fill=(244, 239, 230))
        d.rectangle([cx0, cy0, cx0 + 10, cy0 + 84], fill=(200, 40, 40))
        d.text((cx0 + 24, cy0 + 12), "KEY FACT  •  VERIFIED", font=f_tag, fill=(200, 40, 40))
        d.text((cx0 + 24, cy0 + 37), c_str, font=f_val, fill=(20, 20, 20))

    # 5. Sleek Animated YouTube Subscribe Card (suppressed while motion/explainer cards are on screen!)
    mid_start = mid_sub_t if mid_sub_t > 0 else (total_dur * 0.48)
    show_mid = total_dur > 30 and (mid_start <= t <= mid_start + 8.5) and not is_motion_card
    show_outro = total_dur > 18 and t >= (total_dur - 10.0) and not is_motion_card
    if show_mid or show_outro:
        if show_mid:
            t_local = t - mid_start
            if t < mid_start + 0.45:
                ease = (t - mid_start) / 0.45
            elif t > mid_start + 8.05:
                ease = (mid_start + 8.5 - t) / 0.45
            else:
                ease = 1.0
        else:
            t_local = t - (total_dur - 10.0)
            ease = min(1.0, t_local / 0.45)
        ease = max(0.0, min(1.0, ease))
        offset = int((1.0 - ease) * 95)

        pw, ph = 610, 68
        # Position both mid-video AND outro Subscribe CTA top-left (x=40) so it never collides with Cam 2 presenter hair
        px0, py0 = 40, 22 - offset

        # Soft drop shadow + dark glassmorphic card with subtle cyan-amber accent border
        card_ov = Image.new("RGBA", (pw + 20, ph + 20), (0, 0, 0, 0))
        cd = ImageDraw.Draw(card_ov)
        cd.rounded_rectangle([10, 14, 10 + pw, 14 + ph], radius=34, fill=(0, 0, 0, 115))
        cd.rounded_rectangle([10, 10, 10 + pw, 10 + ph], radius=34, fill=(10, 16, 30, 232), outline=(56, 189, 248, 220), width=2)

        # Left circular Masked Man avatar
        av = _get_subscribe_avatar(48)
        if av is not None:
            card_ov.paste(av, (20, 20), av)
        else:
            cd.ellipse([20, 20, 68, 68], fill=(220, 38, 38, 255))

        # Channel name + verified blue checkmark badge + tagline
        f_ch = load_canvas_font(21, bold=True)
        f_tag = load_canvas_font(14, bold=True)
        f_btn = load_canvas_font(17, bold=True)
        ch_u = channel_name.upper()
        cd.text((80, 20), ch_u, font=f_ch, fill=(248, 250, 252, 250))
        ch_w = cd.textbbox((0, 0), ch_u, font=f_ch)[2]
        vx, vy = 80 + ch_w + 8, 23
        cd.ellipse([vx, vy, vx + 18, vy + 18], fill=(56, 189, 248, 255))
        cd.line([(vx + 4, vy + 9), (vx + 8, vy + 13), (vx + 14, vy + 5)], fill=(255, 255, 255, 255), width=2)
        cd.text((80, 47), "TECH  •  AI  •  GLOBAL EXPLAINERS", font=f_tag, fill=(148, 163, 184, 245))

        # SUBSCRIBE call-to-action pill + ringing golden bell icon (stays SUBSCRIBE CTA)
        btn_x0, btn_y0, btn_x1, btn_y1 = 10 + pw - 214, 10 + 13, 10 + pw - 16, 10 + ph - 13
        cd.rounded_rectangle([btn_x0, btn_y0, btn_x1, btn_y1], radius=21, fill=(220, 38, 38, 255))
        if 1.30 <= t_local < 2.20:
            cd.rounded_rectangle([btn_x0, btn_y0, btn_x1, btn_y1], radius=21, outline=(251, 191, 36, 235), width=2)
        ring_ang = math.sin((t_local - 1.30) * 24.0) * 3.0 if 1.30 <= t_local < 2.85 else 0.0
        bx_c = btn_x0 + 22 + int(ring_ang)
        by_c = btn_y0 + 21
        cd.polygon(
            [(bx_c - 6, by_c + 5), (bx_c + 6, by_c + 5), (bx_c + 4, by_c - 5), (bx_c - 4, by_c - 5)],
            fill=(251, 191, 36, 255),
        )
        cd.pieslice([bx_c - 4, by_c - 8, bx_c + 4, by_c + 1], 180, 360, fill=(251, 191, 36, 255))
        cd.ellipse([bx_c - 2, by_c + 5, bx_c + 2, by_c + 8], fill=(251, 191, 36, 255))
        bw_txt = cd.textbbox((0, 0), "SUBSCRIBE", font=f_btn)[2]
        cd.text((btn_x0 + 36 + ((btn_x1 - (btn_x0 + 36)) - bw_txt) // 2, btn_y0 + 11), "SUBSCRIBE", font=f_btn, fill=(255, 255, 255, 255))

        rgba_base = frame_rgb.convert("RGBA")
        rgba_base.alpha_composite(card_ov, dest=(px0 - 10, py0 - 10))
        frame_rgb = rgba_base.convert("RGB")

    # 6. Subtle 1.8s non-intrusive disclaimer pill at t = 4.5s..6.3s (top-left, clear of hook & subtitles)
    if total_dur > 10.0 and (4.5 <= t <= 6.3):
        d_alpha = min(1.0, (t - 4.5) / 0.25, (6.3 - t) / 0.25)
        if d_alpha > 0.05:
            f_disc = load_canvas_font(16, bold=True)
            disc_txt = "INFORMATIONAL & EDUCATIONAL ANALYSIS • VERIFY OFFICIAL SOURCES"
            dw = d.textbbox((0, 0), disc_txt, font=f_disc)[2] + 32
            ov_d = Image.new("RGBA", (dw + 4, 38), (0, 0, 0, 0))
            dd = ImageDraw.Draw(ov_d)
            dd.rounded_rectangle([0, 0, dw, 34], radius=17, fill=(10, 16, 30, int(195 * d_alpha)), outline=(148, 163, 184, int(170 * d_alpha)), width=1)
            dd.text((16, 8), disc_txt, font=f_disc, fill=(226, 232, 240, int(235 * d_alpha)))
            rgba_base = frame_rgb.convert("RGBA")
            rgba_base.alpha_composite(ov_d, dest=(40, 24))
            frame_rgb = rgba_base.convert("RGB")

    # 7. YouTube End-Screen 'WATCH NEXT' card slots in final 8.5s (LEFT side on Cam 2, 100% clear of presenter face!)
    if total_dur > 24.0 and t >= (total_dur - 8.5):
        es_p = min(1.0, (t - (total_dur - 8.5)) / 0.5)
        ov_es = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        ed = ImageDraw.Draw(ov_es)
        f_es_hdr = load_canvas_font(18, bold=True)
        f_es_sub = load_canvas_font(24, bold=True)
        _ctx_d = (info_ctx or {}).get("data") or (info_ctx or {})
        _wn_title = re.sub(r"[^\x20-\x7E]+", " ", str(_ctx_d.get("watch_next_title") or "")).strip().upper()[:28] or "WATCH FULL EXPLAINER"
        _rel_title = re.sub(r"[^\x20-\x7E]+", " ", str(_ctx_d.get("related_title") or "")).strip().upper()[:28] or "MORE ON THIS TOPIC"
        for box_idx, (by0, lbl_top, lbl_main) in enumerate((
            (185, "UP NEXT  •  RECOMMENDED", _wn_title),
            (525, "RELATED DEEP DIVE", _rel_title),
        )):
            bx0, bx1, by1 = 76, 616, by0 + 300
            ed.rounded_rectangle(
                [bx0, by0, bx1, by1],
                radius=14,
                fill=(14, 40, 50, int(195 * es_p)),
                outline=(247, 209, 23, int(225 * es_p)),
                width=2,
            )
            ed.text((bx0 + 24, by0 + 24), lbl_top, font=f_es_hdr, fill=(251, 191, 36, int(235 * es_p)))
            ed.text(
                (bx0 + 24, by0 + 56),
                lbl_main,
                font=f_es_sub,
                fill=(248, 250, 252, int(245 * es_p)),
                stroke_width=1,
                stroke_fill=(8, 12, 22, int(190 * es_p)),
            )
            # Subtle play icon circle in center of End-Screen placeholder
            cx_p, cy_p = (bx0 + bx1) // 2, by0 + 185
            ed.ellipse([cx_p - 28, cy_p - 28, cx_p + 28, cy_p + 28], fill=(56, 189, 248, int(185 * es_p)))
            ed.polygon([(cx_p - 8, cy_p - 12), (cx_p + 14, cy_p), (cx_p - 8, cy_p + 12)], fill=(255, 255, 255, int(245 * es_p)))
        rgba_base = frame_rgb.convert("RGBA")
        rgba_base.alpha_composite(ov_es, dest=(0, 0))
        frame_rgb = rgba_base.convert("RGB")

    return frame_rgb


@functools.lru_cache(maxsize=4)
def _get_subscribe_avatar(size: int = 48):
    """Build a crisp circular Unmasked Presenter (Cam 2) avatar badge for the Subscribe CTA card."""
    poster_path = None
    is_cam2_unmasked = False
    for cand_p, is_c2 in (
        (UNMASKED_HOST_CAM2_POSTER, True),
        (UNMASKED_HOST_POSTER, False),
        (DEFAULT_HOST_POSTER, False),
    ):
        if os.path.exists(cand_p):
            poster_path = cand_p
            is_cam2_unmasked = is_c2
            break
    if not poster_path:
        return None
    try:
        im = Image.open(poster_path).convert("RGB")
        iw, ih = im.size
        side = int(min(iw, ih) * (0.48 if is_cam2_unmasked else 0.56))
        cx = int(iw * 0.605) if is_cam2_unmasked else (iw // 2)
        x0 = max(0, min(iw - side, cx - side // 2))
        y0 = int(ih * 0.06)
        face = im.crop((x0, y0, x0 + side, y0 + side)).resize((size, size), Image.LANCZOS).convert("RGBA")
        mask = Image.new("L", (size, size), 0)
        md = ImageDraw.Draw(mask)
        md.ellipse([1, 1, size - 2, size - 2], fill=255)
        out = Image.new("RGBA", (size, size), (0, 0, 0, 0))
        out.paste(face, (0, 0), mask)
        od = ImageDraw.Draw(out)
        od.ellipse([1, 1, size - 2, size - 2], outline=(247, 209, 23, 250), width=2)
        return out
    except Exception:
        return None


def has_audio_stream(ffmpeg_exe, path):
    if not path or not os.path.exists(path):
        return False
    res = subprocess.run([ffmpeg_exe, "-i", path], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return "Audio:" in res.stderr


def load_bumper_frames(ffmpeg_exe, bumper_path, w, h, fps=FPS):
    if not bumper_path or not os.path.exists(bumper_path):
        return []
    cmd = [
        ffmpeg_exe, "-hide_banner", "-loglevel", "error",
        "-i", bumper_path,
        "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps}",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    fsize = w * h * 3
    frames = []
    proc = subprocess.Popen(cmd, stdout=subprocess.PIPE, stderr=subprocess.DEVNULL)
    try:
        while True:
            buf = proc.stdout.read(fsize)
            if not buf or len(buf) < fsize:
                break
            frames.append(Image.frombytes("RGB", (w, h), buf))
    finally:
        if proc.stdout:
            proc.stdout.close()
        proc.wait()
    return frames


def _resolve_media_path(rel_or_abs: str) -> str:
    if not rel_or_abs:
        return ""
    if os.path.isabs(rel_or_abs) and os.path.exists(rel_or_abs):
        return rel_or_abs
    cand_root = os.path.join(ROOT, rel_or_abs)
    if os.path.exists(cand_root):
        return cand_root
    return rel_or_abs


def _build_scene_context(scenes, meta_for_info, ffmpeg_exe, w, h, load_first_bg_only=False):
    """Initialize scene media descriptors, lazy loaders, eviction, and shared overlay masks."""
    info_data = ensure_infographic_data(meta_for_info)
    scene_media = []
    video_cache = {}
    matte_cache = {}
    image_cache = {}
    first_bg_pil = None
    disclaimer_audio_sources = []

    for idx_s, s in enumerate(scenes):
        kind = s.get("kind", "scene_video")
        if kind == "infographic":
            scene_media.append({"type": "synthetic"})
            continue

        seg_start = float(s.get("start", 0.0))
        next_start = float(scenes[idx_s + 1].get("start", seg_start + 12.0)) if (idx_s + 1 < len(scenes)) else (seg_start + 12.0)
        seg_span = max(2.0, next_start - seg_start)
        v_hint_low = str(s.get("video") or "").replace("\\", "/").lower()
        is_linear_clip = (
            (kind == "host_studio" and s.get("is_lipsync"))
            or kind in ("news_bumper", "explainer_card")
            or "news_bumper" in v_hint_low
            or "cloud_motion_clips" in v_hint_low
        )
        req_frames = max(216, int(math.ceil((seg_span + float(s.get("media_offset", 0.0) or 0.0)) * FPS)) + 24) if is_linear_clip else 216

        mpath = ""
        if kind in ("disclaimer", "disclaimer_video"):
            vpath = _resolve_media_path(s.get("video") or DEFAULT_DISCLAIMER_MP4)
            ipath = ""
            if vpath and os.path.exists(vpath) and has_audio_stream(ffmpeg_exe, vpath):
                disclaimer_audio_sources.append((float(s.get("start", 0.0)), vpath))
        elif kind == "host_studio":
            cam_id = int(s.get("host_cam") or (2 if "cam2" in str(s.get("video", "")).lower() else 1))
            def_v, def_m, def_i = HOST_CAM_ASSETS.get(cam_id, HOST_CAM_ASSETS[1])
            if not os.path.exists(def_v):
                def_v, def_m, def_i = HOST_CAM_ASSETS[1]
            vpath = _resolve_media_path(s.get("video") or def_v)
            mpath = _resolve_media_path(s.get("matte") or def_m)
            ipath = _resolve_media_path(s.get("image") or def_i)
        elif kind == "news_bumper" or "news_bumper" in v_hint_low:
            vpath = _resolve_media_path(s.get("video", ""))
            ipath = ""
            if vpath and os.path.exists(vpath) and has_audio_stream(ffmpeg_exe, vpath):
                disclaimer_audio_sources.append((seg_start, vpath, round(seg_span, 3)))
        else:
            vpath = _resolve_media_path(s.get("video", ""))
            ipath = _resolve_media_path(s.get("image", ""))

        if vpath and os.path.exists(vpath):
            # Defer decoding 1080p video frames until the scene becomes active (prevents multi-GB OOM on 7GB cloud runners)
            scene_media.append({"type": "video", "vpath": vpath, "mpath": mpath, "ipath": ipath, "req_frames": req_frames, "frames": None, "matte_frames": None})
            if first_bg_pil is None and kind == "scene_video" and ipath and os.path.exists(ipath):
                try:
                    first_bg_pil = Image.open(ipath).convert("RGB").resize((w, h), Image.BILINEAR)
                except Exception:
                    pass
        elif ipath and os.path.exists(ipath):
            if not load_first_bg_only:
                if ipath not in image_cache:
                    image_cache[ipath] = load_scene_image(ipath, w, h)
                scene_media.append({"type": "image", "img": image_cache[ipath]})
                if first_bg_pil is None and kind == "scene_video":
                    first_bg_pil = image_cache[ipath].resize((w, h), Image.BILINEAR)
            else:
                scene_media.append({"type": "image", "ipath": ipath, "img": None})
        else:
            fallback_im = Image.new("RGB", (int(w * 1.24), int(h * 1.24)), (12, 22, 36))
            scene_media.append({"type": "image", "img": fallback_im})

    def _get_media_for_scene(idx: int) -> dict:
        sm = scene_media[idx]
        if sm.get("type") == "image" and sm.get("img") is None:
            ip = sm.get("ipath", "")
            if ip and os.path.exists(ip):
                if ip not in image_cache:
                    image_cache[ip] = load_scene_image(ip, w, h)
                sm["img"] = image_cache[ip]
            else:
                sm["img"] = Image.new("RGB", (int(w * 1.24), int(h * 1.24)), (12, 22, 36))
            return sm
        if sm.get("type") == "video" and sm.get("frames") is None:
            vp = sm.get("vpath", "")
            req_f = int(sm.get("req_frames", 216))
            if vp not in video_cache or (len(video_cache[vp]) < req_f and req_f > 216):
                video_cache[vp] = load_scene_video_frames(ffmpeg_exe, vp, w, h, FPS, max_frames=req_f)
            vframes = video_cache[vp]
            if vframes:
                sm["frames"] = vframes
                mp = sm.get("mpath", "")
                if mp and os.path.exists(mp):
                    if mp not in matte_cache:
                        matte_cache[mp] = load_scene_matte_frames(ffmpeg_exe, mp, w, h, FPS)
                    sm["matte_frames"] = matte_cache[mp]
            else:
                ip = sm.get("ipath", "")
                if ip and os.path.exists(ip):
                    if ip not in image_cache:
                        image_cache[ip] = load_scene_image(ip, w, h)
                    sm["type"] = "image"
                    sm["img"] = image_cache[ip]
                else:
                    sm["type"] = "image"
                    sm["img"] = Image.new("RGB", (int(w * 1.24), int(h * 1.24)), (12, 22, 36))
        return sm

    def _evict_past_videos(active_idx: int):
        """Keep only a 3-scene sliding window of decoded 1080p RGB frames in RAM to prevent runner OOM."""
        needed_vpaths = set()
        for win_i in range(max(0, active_idx - 1), min(len(scene_media), active_idx + 2)):
            vp = scene_media[win_i].get("vpath")
            if vp:
                needed_vpaths.add(vp)
        freed = False
        for old_i in range(len(scene_media)):
            if scene_media[old_i].get("frames") is not None:
                vp = scene_media[old_i].get("vpath")
                if vp not in needed_vpaths:
                    scene_media[old_i]["frames"] = None
                    scene_media[old_i]["matte_frames"] = None
        for vp in list(video_cache.keys()):
            if vp not in needed_vpaths:
                del video_cache[vp]
                freed = True
        if freed:
            gc.collect()

    if first_bg_pil is None:
        if os.path.exists(DEFAULT_HOST_POSTER):
            first_bg_pil = Image.open(DEFAULT_HOST_POSTER).convert("RGB").resize((w, h), Image.LANCZOS)
        else:
            first_bg_pil = Image.new("RGB", (w, h), (12, 22, 36))

    info_ctx = {
        "data": info_data,
        "bg_dark": ImageEnhance.Brightness(first_bg_pil).enhance(0.34),
        "bg_blurred": ImageEnhance.Brightness(first_bg_pil).enhance(0.26).filter(ImageFilter.GaussianBlur(radius=8)),
        "dash_base": make_dashboard_base(info_data["dashboard"], w, h),
    }

    starts = [float(s["start"]) for s in scenes]

    grad_h = 185
    scrim_mask = Image.new("L", (w, grad_h), 0)
    sd = ImageDraw.Draw(scrim_mask)
    for i in range(grad_h):
        sd.line([(0, i), (w, i)], fill=int(135 * ((i / float(grad_h)) ** 1.5)))
    dark_bar = Image.new("RGB", (w, grad_h), (5, 8, 16))

    chapter_marks = [
        (float(sc["start"]), str(sc.get("stamp", "")).split("•")[-1].strip()[:26])
        for sc in scenes
        if sc.get("kind") == "scene_video" and sc.get("stamp")
    ]

    return {
        "info_ctx": info_ctx,
        "scene_media": scene_media,
        "_get_media_for_scene": _get_media_for_scene,
        "_evict_past_videos": _evict_past_videos,
        "disclaimer_audio_sources": disclaimer_audio_sources,
        "starts": starts,
        "scrim_mask": scrim_mask,
        "dark_bar": dark_bar,
        "chapter_marks": chapter_marks,
    }


def _render_frame_range(
    f_start,
    f_end,
    scenes,
    starts,
    total_dur,
    w,
    h,
    info_ctx,
    _get_media_for_scene,
    _evict_past_videos,
    bumper_frames,
    bumper_dur,
    bumper_times,
    scrim_mask,
    dark_bar,
    chapter_marks,
    channel,
    mid_sub_time,
    proc_stdin,
):
    """Render frames [f_start, f_end) in order and write raw RGB24 bytes to proc_stdin."""
    s_idx = 0
    t_init = f_start / FPS
    while s_idx + 1 < len(starts) and t_init >= starts[s_idx + 1]:
        s_idx += 1

    for f_idx in range(f_start, f_end):
        t = f_idx / FPS
        advanced = False
        while s_idx + 1 < len(starts) and t >= starts[s_idx + 1]:
            s_idx += 1
            advanced = True
        if advanced:
            _evict_past_videos(s_idx)

        s_start = starts[s_idx]
        s_end = starts[s_idx + 1] if s_idx + 1 < len(starts) else total_dur
        seg_dur = max(0.1, s_end - s_start)
        elapsed = t - s_start
        prog = min(1.0, max(0.0, elapsed / seg_dur))
        cur_cfg = scenes[s_idx]
        cur_kind = cur_cfg.get("kind", "scene_video")

        frame = get_scene_frame(
            _get_media_for_scene(s_idx), cur_cfg, prog, elapsed, t, seg_dur, info_ctx, w, h, FPS
        )

        # Smooth 0.32s crossfade across major scene changes (0.16s crisp transition into/out of news_bumper; instant cut between host cams)
        is_cur_bumper = cur_kind == "news_bumper" or "news_bumper" in str(cur_cfg.get("video") or "").lower()
        prev_cfg = scenes[s_idx - 1] if s_idx > 0 else {}
        prev_kind = prev_cfg.get("kind", "scene_video") if s_idx > 0 else ""
        is_prev_bumper = s_idx > 0 and (prev_kind == "news_bumper" or "news_bumper" in str(prev_cfg.get("video") or "").lower())
        xfade_dur = 0.16 if (is_cur_bumper or is_prev_bumper) else 0.32
        if s_idx > 0 and elapsed < xfade_dur:
            if not (prev_kind == "host_studio" and cur_kind == "host_studio"):
                prev_dur = max(0.1, starts[s_idx] - starts[s_idx - 1])
                prev_frame = get_scene_frame(
                    _get_media_for_scene(s_idx - 1), prev_cfg, 1.0, prev_dur, t, prev_dur, info_ctx, w, h, FPS
                )
                frame = Image.blend(prev_frame, frame, elapsed / xfade_dur)

        in_bumper = False
        if bumper_frames and bumper_times:
            for bt in bumper_times:
                if bt <= t < bt + bumper_dur:
                    b_el = t - bt
                    b_idx = min(len(bumper_frames) - 1, int(b_el * FPS))
                    b_frame = bumper_frames[b_idx]
                    if b_el < 0.28:
                        frame = Image.blend(frame, b_frame, b_el / 0.28)
                    elif b_el > bumper_dur - 0.28:
                        frame = Image.blend(b_frame, frame, (b_el - (bumper_dur - 0.28)) / 0.28)
                    else:
                        frame = b_frame.copy()
                    in_bumper = True
                    break

        if not in_bumper and not is_cur_bumper and cur_kind not in ("disclaimer", "disclaimer_video", "news_bumper"):
            is_motion_card = "cloud_motion_clips" in str(cur_cfg.get("video") or "").lower() or cur_kind == "explainer_card"
            if cur_kind in ("scene_video", "host_studio", "documentary_card") and not is_motion_card:
                frame = apply_bottom_scrim_rgb(frame, w, h, scrim_mask, dark_bar)
            frame = draw_overlays_rgb(
                frame, cur_cfg, t, total_dur, channel, elapsed, w, h, mid_sub_t=mid_sub_time, info_ctx=info_ctx
            )
            d_bar = ImageDraw.Draw(frame)
            # Upcoming chapter mini-tease pill (only on host_studio, clear of motion cards; no bottom yellow scrub-bar clash)
            for ch_t, ch_lbl in chapter_marks:
                dt_next = ch_t - t
                if ch_lbl and 0.4 <= dt_next <= 2.6 and cur_kind == "host_studio" and t < total_dur - 12.0:
                    f_nxt = _get_overlay_font(16, bold=True)
                    nxt_txt = f"NEXT  •  {ch_lbl.upper()}"
                    ntw = d_bar.textbbox((0, 0), nxt_txt, font=f_nxt)[2]
                    d_bar.rounded_rectangle([38, 24, 38 + ntw + 36, 56], radius=3, fill=(14, 40, 50), outline=(247, 209, 23), width=2)
                    d_bar.text((56, 31), nxt_txt, font=f_nxt, fill=(247, 209, 23))
                    break

        proc_stdin.write(frame.tobytes())


def _render_chunk_worker(task: dict) -> tuple:
    """Render a contiguous frame range [f_start, f_end) to a video-only intermediate MP4 chunk."""
    reset_qa_events()
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    w = task["w"]
    h = task["h"]
    scenes = task["scenes"]
    meta_for_info = task["meta_for_info"]
    ctx = _build_scene_context(scenes, meta_for_info, ffmpeg_exe, w, h)
    bumper_frames = load_bumper_frames(ffmpeg_exe, task["bumper_path"], w, h, FPS) if task["bumper_times"] else []
    bumper_dur = len(bumper_frames) / FPS if bumper_frames else 0.0

    chunk_out = task["chunk_out"]
    cmd = [
        ffmpeg_exe, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-",
        "-threads", "2",
        "-c:v", "libx264", "-preset", "ultrafast", "-crf", "15", "-pix_fmt", "yuv420p",
        "-an", chunk_out,
    ]
    log_path = chunk_out + ".ffmpeg.log"
    with open(log_path, "wb") as lf:
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=lf)
        try:
            _render_frame_range(
                task["f_start"],
                task["f_end"],
                scenes,
                ctx["starts"],
                task["total_dur"],
                w,
                h,
                ctx["info_ctx"],
                ctx["_get_media_for_scene"],
                ctx["_evict_past_videos"],
                bumper_frames,
                bumper_dur,
                task["bumper_times"],
                ctx["scrim_mask"],
                ctx["dark_bar"],
                ctx["chapter_marks"],
                task["channel"],
                task["mid_sub_time"],
                proc.stdin,
            )
        finally:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            ret = proc.wait()

    if ret != 0:
        err_tail = open(log_path, encoding="utf-8", errors="replace").read()[-800:] if os.path.exists(log_path) else ""
        raise RuntimeError(f"Chunk {task['chunk_idx']} ffmpeg exited with {ret}:\n{err_tail}")
    if os.path.exists(log_path):
        try:
            os.remove(log_path)
        except OSError:
            pass
    return chunk_out, get_qa_events()


def _build_ffmpeg_mix_cmd(
    ffmpeg_exe,
    video_input_args,
    args,
    speech_delay,
    disclaimer_audio_sources,
    bumper_has_audio,
    bumper_path,
    bumper_times,
    has_music,
    scenes,
    starts,
):
    """Build final FFmpeg command combining video stream, ASS subtitles, voiceover EQ, music, and SFX."""
    cmd = [ffmpeg_exe, "-y"]
    cmd.extend(video_input_args)
    cmd.extend(["-i", args.audio])

    vo_eq_chain = (
        "highpass=f=75,"
        "equalizer=f=160:t=q:w=1.2:g=2.0,"
        "equalizer=f=3200:t=q:w=1.4:g=1.5,"
        "acompressor=threshold=-18dB:ratio=2.5:attack=15:release=180:makeup=1.5dB,"
        "volume=1.0"
    )
    if speech_delay > 0.01:
        vo_delay_ms = int(round(speech_delay * 1000))
        filter_parts = [f"[1:a]{vo_eq_chain},adelay={vo_delay_ms}|{vo_delay_ms}[v]"]
    else:
        filter_parts = [f"[1:a]{vo_eq_chain}[v]"]
    mix_labels = ["[v]"]
    next_idx = 2

    # Collect any news_bumper windows so background loop music ducks cleanly while bumper music plays
    bumper_duck_windows = []
    for _da_item in disclaimer_audio_sources:
        if len(_da_item) >= 3 and _da_item[2] and float(_da_item[2]) > 0.2:
            _bs = max(0.0, float(_da_item[0]) - 0.12)
            _be = float(_da_item[0]) + float(_da_item[2]) + 0.15
            bumper_duck_windows.append((_bs, _be))

    if has_music:
        cmd.extend(["-stream_loop", "-1", "-i", args.music])
        dip_at = float(getattr(args, "bgm_dip_at", -1.0) or -1.0)
        duck_terms = []
        if dip_at >= 10.0:
            d0, d1 = max(5.0, dip_at - 1.2), dip_at
            duck_terms.append(f"between(t,{d0:.2f},{d1:.2f})")
        for bw0, bw1 in bumper_duck_windows:
            duck_terms.append(f"between(t,{bw0:.2f},{bw1:.2f})")
        if duck_terms:
            cond_expr = "+".join(duck_terms)
            m_vol_expr = f"volume='if(gt({cond_expr},0),{args.music_vol * 0.06:.4f},{args.music_vol})':eval=frame"
            filter_parts.append(f"[{next_idx}:a]{m_vol_expr}[m]")
        else:
            filter_parts.append(f"[{next_idx}:a]volume={args.music_vol}[m]")
        mix_labels.append("[m]")
        next_idx += 1

    for di, da_item in enumerate(disclaimer_audio_sources):
        d_st = float(da_item[0])
        d_vpath = da_item[1]
        d_dur = float(da_item[2]) if len(da_item) >= 3 else 0.0
        cmd.extend(["-i", d_vpath])
        d_ms = max(0, int(round(d_st * 1000)))
        vol_da = 0.92 if d_dur > 0.2 else 0.85
        fade_chain = f",atrim=0:{d_dur:.3f},afade=t=out:st={max(0.1, d_dur - 0.20):.3f}:d=0.18" if d_dur > 0.4 else ""
        if d_ms > 0:
            filter_parts.append(f"[{next_idx}:a]volume={vol_da:.2f}{fade_chain},adelay={d_ms}|{d_ms}[da{di}]")
        else:
            filter_parts.append(f"[{next_idx}:a]volume={vol_da:.2f}{fade_chain}[da{di}]")
        mix_labels.append(f"[da{di}]")
        next_idx += 1

    if bumper_has_audio:
        for bi, bt in enumerate(bumper_times):
            cmd.extend(["-i", bumper_path])
            delay_ms = int(round(bt * 1000))
            filter_parts.append(f"[{next_idx}:a]volume=0.22,adelay={delay_ms}|{delay_ms}[b{bi}]")
            mix_labels.append(f"[b{bi}]")
            next_idx += 1

    whoosh_path = args.whoosh
    pop_path = args.pop
    tick_path = ""
    boom_path = ""
    if not args.no_sfx:
        try:
            from sfx_generator import ensure_sfx_assets
            sfx_dict = ensure_sfx_assets()
            whoosh_path = whoosh_path or sfx_dict.get("whoosh", "")
            pop_path = pop_path or sfx_dict.get("pop", "")
            tick_path = sfx_dict.get("tick", "")
            boom_path = sfx_dict.get("boom", "")
        except Exception as e:
            print(f"Note: Could not auto-load SFX assets: {e}")

    # Chapter & HyperFrame transitions only (skip routine 5.2s B-roll <-> host micro-cuts so SFX stays balanced over 7 min)
    if not args.no_sfx and whoosh_path and os.path.exists(whoosh_path):
        w_count = 0
        last_main_vid = scenes[0].get("video", "") if scenes else ""
        for ci in range(1, len(scenes)):
            sc_c = scenes[ci]
            cur_k = sc_c.get("kind", "scene_video")
            cur_vid = sc_c.get("video", "")
            prev_sc = scenes[ci - 1]
            if (
                cur_k == "news_bumper"
                or "news_bumper" in str(cur_vid).lower()
                or prev_sc.get("kind") == "news_bumper"
                or "news_bumper" in str(prev_sc.get("video", "")).lower()
            ):
                # news_bumper.mp4 has its own built-in whoosh & orchestral stinger; skip overlapping generic SFX
                continue
            is_chapter_switch = bool(sc_c.get("stamp")) or (cur_k == "scene_video" and cur_vid and cur_vid != last_main_vid)
            is_hyperframe = ("cloud_motion_clips" in str(cur_vid))
            if cur_k == "scene_video" and cur_vid and not is_hyperframe:
                last_main_vid = cur_vid
            if not (is_chapter_switch or is_hyperframe or cur_k == "infographic"):
                continue
            if w_count >= 18:
                break
            delay_ms = max(0, int(round((starts[ci] - 0.12) * 1000)))
            use_boom = is_chapter_switch and not is_hyperframe and boom_path and os.path.exists(boom_path)
            sfx_file = boom_path if use_boom else whoosh_path
            sfx_vol = args.sfx_vol * (0.70 if use_boom else 0.85)
            cmd.extend(["-i", sfx_file])
            filter_parts.append(f"[{next_idx}:a]volume={sfx_vol:.2f},adelay={delay_ms}|{delay_ms}[w{w_count}]")
            mix_labels.append(f"[w{w_count}]")
            next_idx += 1
            w_count += 1

    # Crisp pop ONLY on big_stat numbers/entities & infographics; soft tick on person cutouts (skip plain neon_chart)
    if not args.no_sfx and pop_path and os.path.exists(pop_path):
        p_count = 0
        for pi, sc in enumerate(scenes):
            hg = sc.get("host_graphic") if isinstance(sc.get("host_graphic"), dict) else None
            hg_mode = hg.get("mode", "") if hg else ""
            has_big_stat = (hg_mode == "big_stat" and bool(str(hg.get("title") or "").strip()))
            has_cutouts = bool(hg and (hg.get("cutouts") or hg_mode == "cutout_pop"))
            if has_cutouts and tick_path and os.path.exists(tick_path) and p_count < 22:
                co_list = (hg.get("cutouts") or []) if hg else []
                co_off = float(co_list[0].get("offset", 0.2)) if co_list else 0.25
                delay_ms = int(round((starts[pi] + co_off) * 1000))
                cmd.extend(["-i", tick_path])
                filter_parts.append(f"[{next_idx}:a]volume={min(1.0, args.sfx_vol * 0.75):.2f},adelay={delay_ms}|{delay_ms}[p{p_count}]")
                mix_labels.append(f"[p{p_count}]")
                next_idx += 1
                p_count += 1
            elif sc.get("callout") or sc.get("kind") == "infographic" or has_big_stat:
                if p_count >= 22:
                    break
                pop_t = starts[pi] + (0.20 if has_big_stat else 0.35)
                delay_ms = int(round(pop_t * 1000))
                vol = args.sfx_vol * (0.60 if has_big_stat else 0.95)
                cmd.extend(["-i", pop_path])
                filter_parts.append(f"[{next_idx}:a]volume={min(1.0, vol):.2f},adelay={delay_ms}|{delay_ms}[p{p_count}]")
                mix_labels.append(f"[p{p_count}]")
                next_idx += 1
                p_count += 1

    v_filter = ""
    has_lipsync_scene = any(s.get("is_lipsync") for s in (scenes or []))
    grain_prefix = "noise=alls=3:allf=t+u," if has_lipsync_scene else ""
    if args.ass and os.path.exists(args.ass):
        ass_esc = os.path.abspath(args.ass).replace("\\", "/").replace(":", "\\:")
        fonts_dir = os.path.join(HERE, "assets", "fonts")
        if os.path.isdir(fonts_dir):
            fonts_esc = os.path.abspath(fonts_dir).replace("\\", "/").replace(":", "\\:")
            v_filter = f"[0:v:0]{grain_prefix}subtitles=filename='{ass_esc}':fontsdir='{fonts_esc}'[vout]"
        else:
            v_filter = f"[0:v:0]{grain_prefix}subtitles=filename='{ass_esc}'[vout]"
    elif grain_prefix:
        v_filter = f"[0:v:0]{grain_prefix.rstrip(',')}[vout]"

    if len(mix_labels) > 1:
        filter_parts.append(
            f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=2:normalize=0,loudnorm=I=-14:TP=-1.5:LRA=11[aout]"
        )
        if v_filter:
            filter_parts.insert(0, v_filter)
            cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[vout]", "-map", "[aout]"])
        else:
            cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "0:v:0", "-map", "[aout]"])
    else:
        filter_parts.append(f"{mix_labels[0]}loudnorm=I=-14:TP=-1.5:LRA=11[aout]")
        if v_filter:
            filter_parts.insert(0, v_filter)
            cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[vout]", "-map", "[aout]"])
        else:
            cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "0:v:0", "-map", "[aout]"])

    cmd.extend([
        "-c:v", "libx264", "-preset", args.preset, "-crf", str(args.crf), "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest", args.out,
    ])
    return cmd


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenes", required=True, help="JSON list of timeline beats")
    ap.add_argument("--infographics", default="", help="Optional JSON metadata/infographic_data payload")
    ap.add_argument("--audio", required=True, help="Voiceover MP3/WAV")
    ap.add_argument("--srt", default="", help="SRT subtitles (legacy)")
    ap.add_argument("--ass", default="", help="HarfBuzz ASS subtitle file to burn in single encode")
    ap.add_argument("--music", default="", help="Background music WAV/MP3")
    ap.add_argument("--music-vol", type=float, default=0.11)
    ap.add_argument("--bgm-dip-at", type=float, default=-1.0, help="Optional timestamp (s) to dip BGM for 1.2s before mid-video twist")
    ap.add_argument("--channel", default="The One Techie Tamil")
    ap.add_argument("--mid-sub-time", type=float, default=0.0)
    ap.add_argument("--speech-delay", type=float, default=0.0, help="Seconds to delay voiceover speech after disclaimer video")
    ap.add_argument("--bumper", default="")
    ap.add_argument("--bumper-times", default="")
    ap.add_argument("--whoosh", default="")
    ap.add_argument("--pop", default="")
    ap.add_argument("--sfx-vol", type=float, default=0.20)
    ap.add_argument("--no-sfx", action="store_true")
    ap.add_argument("--width", type=int, default=1920)
    ap.add_argument("--height", type=int, default=1080)
    ap.add_argument("--workers", type=int, default=1, help="Parallel worker processes for chunk frame rendering")
    ap.add_argument("--preset", default="veryfast", help="x264 preset for final encode")
    ap.add_argument("--crf", type=int, default=19, help="x264 CRF for final encode")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    w, h = int(args.width), int(args.height)
    scenes = json.load(open(args.scenes, encoding="utf-8"))
    meta_for_info = {}
    if args.infographics and os.path.exists(args.infographics):
        try:
            meta_for_info = json.load(open(args.infographics, encoding="utf-8"))
        except Exception as e:
            print(f"Note: could not load --infographics JSON ({e})")

    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    speech_delay = max(0.0, float(args.speech_delay))
    voice_dur = get_audio_duration(ffmpeg_exe, args.audio)
    total_dur = voice_dur + speech_delay
    total_frames = int(total_dur * FPS)

    bumper_path = args.bumper or os.path.join(ROOT, "output", "assets", "subscribe_bumper.mp4")
    bumper_frames = load_bumper_frames(ffmpeg_exe, bumper_path, w, h, FPS)
    bumper_dur = len(bumper_frames) / FPS if bumper_frames else 0.0
    bumper_times = []
    if bumper_frames and args.bumper_times.strip():
        for tok in args.bumper_times.split(","):
            tok = tok.strip()
            if tok:
                try:
                    val = float(tok)
                    if val >= 0.0:
                        bumper_times.append(val)
                except ValueError:
                    pass

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    bumper_has_audio = bool(bumper_frames and bumper_times and has_audio_stream(ffmpeg_exe, bumper_path))
    has_music = bool(args.music and os.path.exists(args.music))

    use_parallel = int(args.workers) > 1 and total_frames >= 360
    ctx = _build_scene_context(scenes, meta_for_info, ffmpeg_exe, w, h, load_first_bg_only=use_parallel)

    ff_log_path = os.path.abspath(args.out) + ".ffmpeg.log"

    qa_collected = []
    if use_parallel:
        n_workers = min(int(args.workers), max(1, total_frames // 90))
        chunk_dir = tempfile.mkdtemp(prefix="story_chunks_", dir=os.path.dirname(os.path.abspath(args.out)))
        try:
            chunk_size = math.ceil(total_frames / n_workers)
            tasks = []
            for ci in range(n_workers):
                fs = ci * chunk_size
                fe = min(total_frames, (ci + 1) * chunk_size)
                if fs >= fe:
                    break
                tasks.append({
                    "chunk_idx": ci,
                    "f_start": fs,
                    "f_end": fe,
                    "w": w,
                    "h": h,
                    "scenes": scenes,
                    "meta_for_info": meta_for_info,
                    "total_dur": total_dur,
                    "bumper_path": bumper_path,
                    "bumper_times": bumper_times,
                    "channel": args.channel,
                    "mid_sub_time": args.mid_sub_time,
                    "chunk_out": os.path.join(chunk_dir, f"chunk_{ci:03d}.mp4"),
                })

            print(f"Rendering {total_frames} frames across {len(tasks)} parallel worker chunks ({w}x{h})...")
            with ProcessPoolExecutor(max_workers=len(tasks)) as pool:
                chunk_results = list(pool.map(_render_chunk_worker, tasks))
            chunk_paths = [cr[0] for cr in chunk_results]
            for _, evs in chunk_results:
                qa_collected.extend(evs)

            concat_txt = os.path.join(chunk_dir, "concat.txt")
            with open(concat_txt, "w", encoding="utf-8") as cf:
                for cp in chunk_paths:
                    cp_esc = os.path.abspath(cp).replace("\\", "/").replace("'", "'\\''")
                    cf.write(f"file '{cp_esc}'\n")

            cmd = _build_ffmpeg_mix_cmd(
                ffmpeg_exe,
                ["-f", "concat", "-safe", "0", "-i", concat_txt],
                args,
                speech_delay,
                ctx["disclaimer_audio_sources"],
                bumper_has_audio,
                bumper_path,
                bumper_times,
                has_music,
                scenes,
                ctx["starts"],
            )
            with open(ff_log_path, "wb") as ff_log_fh:
                proc = subprocess.run(cmd, stderr=ff_log_fh)
            ret = proc.returncode
        finally:
            shutil.rmtree(chunk_dir, ignore_errors=True)
    else:
        reset_qa_events()
        cmd = _build_ffmpeg_mix_cmd(
            ffmpeg_exe,
            [
                "-f", "rawvideo", "-vcodec", "rawvideo",
                "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", str(FPS),
                "-i", "-",
            ],
            args,
            speech_delay,
            ctx["disclaimer_audio_sources"],
            bumper_has_audio,
            bumper_path,
            bumper_times,
            has_music,
            scenes,
            ctx["starts"],
        )
        ff_log_fh = open(ff_log_path, "wb")
        proc = subprocess.Popen(cmd, stdin=subprocess.PIPE, stderr=ff_log_fh)
        try:
            _render_frame_range(
                0,
                total_frames,
                scenes,
                ctx["starts"],
                total_dur,
                w,
                h,
                ctx["info_ctx"],
                ctx["_get_media_for_scene"],
                ctx["_evict_past_videos"],
                bumper_frames,
                bumper_dur,
                bumper_times,
                ctx["scrim_mask"],
                ctx["dark_bar"],
                ctx["chapter_marks"],
                args.channel,
                args.mid_sub_time,
                proc.stdin,
            )
        finally:
            if proc.stdin and not proc.stdin.closed:
                proc.stdin.close()
            ret = proc.wait()
            ff_log_fh.close()

    if ret != 0:
        err_tail = ""
        if os.path.exists(ff_log_path):
            err_tail = open(ff_log_path, encoding="utf-8", errors="replace").read()[-1200:]
        raise RuntimeError(f"ffmpeg exited with code {ret}:\n{err_tail}")

    if os.path.exists(ff_log_path):
        try:
            os.remove(ff_log_path)
        except OSError:
            pass

    if not use_parallel:
        qa_collected = get_qa_events()
    dedup_qa = []
    seen_qa = set()
    for ev in qa_collected:
        k = (ev.get("kind"), ev.get("detail"))
        if k not in seen_qa:
            seen_qa.add(k)
            dedup_qa.append(ev)
    qa_path = os.path.join(os.path.dirname(os.path.abspath(args.out)), "overlay_qa.json")
    try:
        with open(qa_path, "w", encoding="utf-8") as qf:
            json.dump({"out": args.out, "events": dedup_qa}, qf, ensure_ascii=False, indent=2)
        print(f"[QA] Overlay QA check: {len(dedup_qa)} event(s) -> {qa_path}")
    except Exception as e:
        print(f"[QA] Note: could not write overlay_qa.json ({e})")

    print(f"Rendered investigative video {args.out} ({w}x{h}, {total_dur:.1f}s, {len(scenes)} timeline beats)")


if __name__ == "__main__":
    main()

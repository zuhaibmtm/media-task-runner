#!/usr/bin/env python3
"""build_story_video.py - Full-screen illustrated cartoon documentary/thriller video engine.

Features:
- Full-screen 16:9 illustrated scenes (no PowerPoint cards)
- Smooth cinematic Ken Burns camera moves (zoom_in, zoom_out, pan_left, pan_right, drama_push)
- Crisp crossfade / dip-to-black cuts + subtle cinematic vignette
- Bold movie-style dynamic 6-7 word subtitles with dark outline shadow
- Optional dark thriller ambient music mixed cleanly under voiceover
- Minimal channel badge + intro/outro Subscribe promo pill

Usage:
    python pipeline/build_story_video.py --scenes output/story_scenes.json --audio output/voiceover.mp3 --srt output/transcript.srt --music output/assets/bg_music_thriller.wav --out output/story.mp4
"""
import argparse
import functools
import glob
import json
import math
import os
import re
import subprocess
import textwrap
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

FPS = 24
TEXT = (248, 250, 252)
AMBER = (251, 191, 36)
ACCENT = (56, 189, 248)
RED = (220, 38, 38)
HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


@functools.lru_cache(maxsize=64)
def load_font(size, bold=True):
    """Load bold or regular font with prioritized Tamil & Latin Unicode support to eliminate tofu boxes (□□□)."""
    candidates = [
        # PRIORITY 1: Repository bundled dual-script fonts (Latin + Tamil full coverage)
        os.path.join(HERE, "assets", "fonts", "NirmalaB.ttf"),
        os.path.join(HERE, "assets", "fonts", "HindMadurai-Bold.ttf"),
        os.path.join(HERE, "assets", "fonts", "MuktaMalar-Bold.ttf"),
        os.path.join(ROOT, "output", "assets", "fonts", "NirmalaB.ttf"),
        os.path.join(ROOT, "output", "assets", "fonts", "HindMadurai-Bold.ttf"),
        os.path.join(ROOT, "output", "assets", "fonts", "MuktaMalar-Bold.ttf"),

        # Windows system fonts
        r"C:\Windows\Fonts\NirmalaB.ttf" if bold else r"C:\Windows\Fonts\Nirmala.ttf",
        r"C:\Windows\Fonts\NirmalaS.ttf",

        # Linux / Ubuntu system fonts (Noto Sans Tamil)
        "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSansTamil-Regular.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansTamilUI-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSansTamilUI-Regular.ttf",
        "/usr/share/fonts/opentype/noto/NotoSansTamil-Bold.otf" if bold else "/usr/share/fonts/opentype/noto/NotoSansTamil-Regular.otf",
        "/usr/share/fonts/opentype/noto/NotoSansTamilUI-Bold.otf" if bold else "/usr/share/fonts/opentype/noto/NotoSansTamilUI-Regular.otf",
    ]
    # Dynamic glob scan for bundled or installed Tamil fonts
    for pattern in (
        os.path.join(HERE, "assets", "fonts", "*Tamil*.ttf"),
        os.path.join(ROOT, "output", "assets", "fonts", "*Tamil*.ttf"),
        "/usr/share/fonts/truetype/noto/*Tamil*.ttf",
        "/usr/share/fonts/opentype/noto/*Tamil*.otf",
    ):
        for matched in glob.glob(pattern):
            if matched not in candidates:
                candidates.append(matched)

    # Latin / standard fallbacks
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


def parse_ts(s):
    s = s.strip().replace(",", ".")
    p = s.split(":")
    return int(p[0]) * 3600 + int(p[1]) * 60 + float(p[2]) if len(p) == 3 else int(p[0]) * 60 + float(p[1])


def load_srt(path, max_words=7):
    """Load SRT and split long cues into dynamic 6-7 word movie captions."""
    if not path or not os.path.exists(path):
        return []
    raw = open(path, encoding="utf-8", errors="replace").read()
    raw_cues, cur = [], None
    for line in raw.splitlines():
        m = re.match(r"\s*(\d[\d:.,]+)\s*-->\s*(\d[\d:.,]+)", line)
        if m:
            cur = [parse_ts(m.group(1)), parse_ts(m.group(2)), []]
        elif cur and line.strip() == "":
            txt = " ".join(cur[2]).strip()
            if txt:
                raw_cues.append((cur[0], cur[1], txt))
            cur = None
        elif cur and not line.strip().isdigit():
            cur[2].append(line.strip())
    if cur and cur[2]:
        raw_cues.append((cur[0], cur[1], " ".join(cur[2]).strip()))

    cues = []
    for st, en, txt in raw_cues:
        words = txt.split()
        if len(words) <= max_words:
            cues.append((st, en, txt))
            continue
        chunks = [" ".join(words[i:i + max_words]) for i in range(0, len(words), max_words)]
        dur = max(0.2, en - st)
        total_w = len(words)
        cur_t = st
        for ch in chunks:
            ch_dur = dur * (len(ch.split()) / total_w)
            cues.append((cur_t, cur_t + ch_dur, ch))
            cur_t += ch_dur
    return cues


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


def load_scene_video_frames(ffmpeg_exe, video_path, w, h, fps=FPS, max_frames=192):
    """Decode an AI-generated MP4 scene clip (e.g. Google AI Flow) into 1920x1080 RGB PIL frames."""
    if not video_path or not os.path.exists(video_path):
        return []
    cmd = [
        ffmpeg_exe, "-i", video_path,
        "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps}",
        "-frames:v", str(max_frames),
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode != 0 or not res.stdout:
        print(f"Note: could not decode scene video {video_path}")
        return []
    fsize = w * h * 3
    n = min(max_frames, len(res.stdout) // fsize)
    frames = [Image.frombytes("RGB", (w, h), res.stdout[i * fsize : (i + 1) * fsize]) for i in range(n)]
    print(f"Loaded AI moving video clip: {video_path} ({len(frames)} frames / {len(frames)/fps:.1f}s)")
    return frames


def get_scene_frame(scene_media, motion, prog, elapsed, w, h, fps=FPS, crop_mode="wide"):
    """Return a (w, h) RGB PIL frame from either a video clip (ping-pong looped + dynamic camera crop) or a Ken Burns image."""
    if scene_media["type"] == "video":
        frames = scene_media["frames"]
        n = len(frames)
        if n == 1:
            base_frame = frames[0]
        else:
            raw_idx = int(elapsed * fps)
            # Smooth ping-pong loop so 5-8s AI Flow clips never jump/snap when repeated
            cycle = 2 * (n - 1)
            pos = raw_idx % cycle
            idx = pos if pos < n else cycle - pos
            base_frame = frames[idx]
        if crop_mode == "tight":
            return camera_frame(base_frame, motion, prog, w, h, crop_mode="tight")
        return base_frame
    return camera_frame(scene_media["img"], motion, prog, w, h, crop_mode=crop_mode)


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
    """Apply smooth Ken Burns camera move from pre-scaled 1.24x image to (w, h)."""
    # Ease in-out sine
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
    else:  # drama_push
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


def make_vignette_overlay(w, h):
    """Subtle bottom gradient for readable movie captions + cinematic frame depth."""
    ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    # Bottom dark gradient for subtitles
    grad_h = 220
    for i in range(grad_h):
        alpha = int(195 * ((i / grad_h) ** 1.5))
        d.line([(0, h - grad_h + i), (w, h - grad_h + i)], fill=(5, 8, 16, alpha))
    # Subtle top gradient for badge legibility
    top_h = 100
    for i in range(top_h):
        alpha = int(115 * ((1.0 - i / top_h) ** 1.6))
        d.line([(0, i), (w, i)], fill=(5, 8, 16, alpha))
    return ov


def render_movie_caption(text, w, h):
    """Bold movie-style bottom captions with crisp stroke outline (no bulky box)."""
    if not text:
        return None
    font = load_font(46, bold=True)
    lines = textwrap.wrap(text, width=48)[:2]
    ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(ov)
    lh = 58
    total_h = len(lines) * lh
    y = h - total_h - 46
    for ln in lines:
        bb = d.textbbox((0, 0), ln, font=font, stroke_width=4)
        tw = bb[2] - bb[0]
        x = (w - tw) // 2
        d.text((x, y), ln, font=font, fill=TEXT, stroke_width=5, stroke_fill=(8, 12, 22, 245))
        y += lh
    return ov


def draw_story_branding(frame_rgba, t, total_dur, channel_name, chapter_title, elapsed, w, h, mid_sub_t=0.0, callout_text=""):
    d = ImageDraw.Draw(frame_rgba)
    if channel_name:
        f_ch = load_font(20, bold=True)
        lbl = f"  {channel_name.upper()}  "
        bw = d.textbbox((0, 0), lbl, font=f_ch)[2] + 30
        bx0, by0 = w - bw - 34, 24
        d.rounded_rectangle([bx0, by0, bx0 + bw, by0 + 38], radius=19, fill=(8, 12, 22, 185), outline=AMBER + (180,), width=2)
        d.ellipse([bx0 + 13, by0 + 13, bx0 + 25, by0 + 25], fill=RED + (255,))
        d.text((bx0 + 32, by0 + 6), channel_name.upper(), font=f_ch, fill=TEXT)

    # Subtle chapter/location stamp fades in for first 3.5s of a new scene
    if chapter_title and elapsed < 3.8:
        if elapsed < 0.4:
            a = elapsed / 0.4
        elif elapsed > 3.2:
            a = (3.8 - elapsed) / 0.6
        else:
            a = 1.0
        alpha_bg = int(200 * max(0.0, min(1.0, a)))
        alpha_txt = int(255 * max(0.0, min(1.0, a)))
        f_loc = load_font(24, bold=True)
        tw = d.textbbox((0, 0), chapter_title.upper(), font=f_loc)[2]
        d.rounded_rectangle([40, 24, 40 + tw + 44, 68], radius=10, fill=(8, 12, 22, alpha_bg), outline=(251, 191, 36, alpha_bg), width=2)
        d.text((62, 32), chapter_title.upper(), font=f_loc, fill=(251, 191, 36, alpha_txt))

    # Animated Key Fact / Data Callout Card on secondary beats (0.35s -> 7.2s)
    if callout_text and 0.35 <= elapsed <= 7.2:
        if elapsed < 0.80:
            ca = (elapsed - 0.35) / 0.45
        elif elapsed > 6.6:
            ca = (7.2 - elapsed) / 0.60
        else:
            ca = 1.0
        ca = max(0.0, min(1.0, ca))
        slide_x = int((1.0 - ca) * -60)
        f_tag = load_font(17, bold=True)
        f_val = load_font(30, bold=True)
        c_str = callout_text.upper().strip()
        tw_val = d.textbbox((0, 0), c_str, font=f_val)[2]
        card_w = max(290, tw_val + 58)
        cx0 = 44 + slide_x
        cy0 = h - 248
        bg_a = int(232 * ca)
        txt_a = int(255 * ca)
        d.rounded_rectangle([cx0, cy0, cx0 + card_w, cy0 + 88], radius=14, fill=(8, 14, 28, bg_a), outline=(56, 189, 248, bg_a), width=2)
        d.rounded_rectangle([cx0, cy0, cx0 + 10, cy0 + 88], radius=5, fill=(251, 191, 36, txt_a))
        d.text((cx0 + 24, cy0 + 12), "KEY FACT  •  HIGHLIGHT", font=f_tag, fill=(56, 189, 248, txt_a))
        d.text((cx0 + 24, cy0 + 38), c_str, font=f_val, fill=(255, 255, 255, txt_a))

    # Subscribe promo pill: IN BETWEEN (mid-video for 8.5s) AND near end (last 10s)
    mid_start = mid_sub_t if mid_sub_t > 0 else (total_dur * 0.45)
    show_mid = total_dur > 30 and (mid_start <= t <= mid_start + 8.5)
    show_outro = total_dur > 20 and t >= (total_dur - 10.0)
    if show_mid or show_outro:
        if show_mid:
            if t < mid_start + 0.5:
                ease = (t - mid_start) / 0.5
            elif t > mid_start + 8.0:
                ease = (mid_start + 8.5 - t) / 0.5
            else:
                ease = 1.0
        else:
            ease = min(1.0, (t - (total_dur - 10.0)) / 0.5)
        ease = max(0.0, min(1.0, ease))
        offset = int((1.0 - ease) * 80)
        f_sub = load_font(24, bold=True)
        f_btn = load_font(20, bold=True)
        txt = f"Enjoying this story? Subscribe to {channel_name}"
        tw = d.textbbox((0, 0), txt, font=f_sub)[2]
        pw = tw + 190
        px0, py0 = (w - pw) // 2, 24 - offset
        d.rounded_rectangle([px0, py0, px0 + pw, py0 + 52], radius=26, fill=(10, 15, 28, 238), outline=AMBER + (235,), width=2)
        d.text((px0 + 22, py0 + 11), txt, font=f_sub, fill=TEXT)
        d.rounded_rectangle([px0 + pw - 152, py0 + 8, px0 + pw - 10, py0 + 44], radius=18, fill=RED + (255,))
        d.text((px0 + pw - 134, py0 + 13), "SUBSCRIBE", font=f_btn, fill=TEXT)

    return frame_rgba


def has_audio_stream(ffmpeg_exe, path):
    if not path or not os.path.exists(path):
        return False
    res = subprocess.run([ffmpeg_exe, "-i", path], capture_output=True, text=True, encoding="utf-8", errors="replace")
    return "Audio:" in res.stderr


def load_bumper_frames(ffmpeg_exe, bumper_path, w, h, fps=FPS):
    """Pre-decode a short MP4 channel intro / subscribe bumper into RGB PIL frames."""
    if not bumper_path or not os.path.exists(bumper_path):
        return []
    cmd = [
        ffmpeg_exe, "-i", bumper_path,
        "-vf", f"scale={w}:{h}:force_original_aspect_ratio=increase,crop={w}:{h},fps={fps}",
        "-f", "rawvideo", "-pix_fmt", "rgb24", "-",
    ]
    res = subprocess.run(cmd, capture_output=True)
    if res.returncode != 0 or not res.stdout:
        print(f"Note: could not decode bumper {bumper_path}")
        return []
    fsize = w * h * 3
    n = len(res.stdout) // fsize
    frames = [Image.frombytes("RGB", (w, h), res.stdout[i * fsize : (i + 1) * fsize]) for i in range(n)]
    print(f"Loaded channel subscribe bumper: {bumper_path} ({len(frames)} frames / {len(frames)/fps:.1f}s)")
    return frames


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--scenes", required=True, help="JSON list of scenes: start, image, motion, stamp")
    ap.add_argument("--audio", required=True, help="Voiceover MP3/WAV")
    ap.add_argument("--srt", default="", help="SRT subtitles")
    ap.add_argument("--ass", default="", help="Optional HarfBuzz ASS subtitle file to burn in single encode")
    ap.add_argument("--music", default="", help="Background thriller music WAV/MP3")
    ap.add_argument("--music-vol", type=float, default=0.14)
    ap.add_argument("--channel", default="The One Techie Tamil")
    ap.add_argument("--mid-sub-time", type=float, default=0.0, help="Exact second for mid-video Subscribe popup (0 = auto 45%%)")
    ap.add_argument("--bumper", default="", help="Optional MP4 channel intro / subscribe bumper clip to crossfade in at subscribe callouts")
    ap.add_argument("--bumper-times", default="", help="Comma-separated seconds to play the bumper (e.g. '18.5,112.0')")
    ap.add_argument("--whoosh", default="", help="Optional transition whoosh SFX WAV")
    ap.add_argument("--pop", default="", help="Optional callout pop SFX WAV")
    ap.add_argument("--sfx-vol", type=float, default=0.22, help="Sound effects volume (default: 0.22)")
    ap.add_argument("--no-sfx", action="store_true", help="Disable transition and callout sound effects")
    ap.add_argument("--out", required=True)
    args = ap.parse_args()

    w, h = 1920, 1080
    scenes = json.load(open(args.scenes, encoding="utf-8"))
    cues = []  # Subtitle generation deactivated
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    total_dur = get_audio_duration(ffmpeg_exe, args.audio)

    scene_media = []
    video_cache = {}
    image_cache = {}
    for s in scenes:
        vpath = s.get("video", "")
        if vpath:
            if vpath not in video_cache:
                video_cache[vpath] = load_scene_video_frames(ffmpeg_exe, vpath, w, h, FPS)
            vframes = video_cache[vpath]
        else:
            vframes = []
        if vframes:
            scene_media.append({"type": "video", "frames": vframes})
        else:
            ipath = s["image"]
            if ipath not in image_cache:
                image_cache[ipath] = load_scene_image(ipath, w, h)
            scene_media.append({"type": "image", "img": image_cache[ipath]})
    starts = [float(s["start"]) for s in scenes]
    vignette = make_vignette_overlay(w, h)

    bumper_frames = load_bumper_frames(ffmpeg_exe, args.bumper, w, h, FPS)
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
    bumper_has_audio = bool(bumper_frames and bumper_times and has_audio_stream(ffmpeg_exe, args.bumper))
    has_music = bool(args.music and os.path.exists(args.music))

    cmd = [
        ffmpeg_exe, "-y",
        "-f", "rawvideo", "-vcodec", "rawvideo",
        "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", str(FPS),
        "-i", "-",
        "-i", args.audio,
    ]
    filter_parts = ["[1:a]volume=1.0[v]"]
    mix_labels = ["[v]"]
    next_idx = 2

    if has_music:
        cmd.extend(["-stream_loop", "-1", "-i", args.music])
        filter_parts.append(f"[{next_idx}:a]volume={args.music_vol}[m]")
        mix_labels.append("[m]")
        next_idx += 1

    if bumper_has_audio:
        for bi, bt in enumerate(bumper_times):
            cmd.extend(["-i", args.bumper])
            delay_ms = int(round(bt * 1000))
            filter_parts.append(f"[{next_idx}:a]volume=0.38,adelay={delay_ms}|{delay_ms}[b{bi}]")
            mix_labels.append(f"[b{bi}]")
            next_idx += 1

    # Professional Broadcast Transition Whoosh & Callout Pop SFX
    whoosh_path = args.whoosh
    pop_path = args.pop
    if not args.no_sfx and (not whoosh_path or not pop_path):
        try:
            from sfx_generator import ensure_sfx_assets
            sfx_dict = ensure_sfx_assets()
            whoosh_path = whoosh_path or sfx_dict.get("whoosh", "")
            pop_path = pop_path or sfx_dict.get("pop", "")
        except Exception as e:
            print(f"Note: Could not auto-load SFX assets: {e}")

    if not args.no_sfx and whoosh_path and os.path.exists(whoosh_path):
        for ci, ct in enumerate(starts[1:], start=1):
            delay_ms = max(0, int(round((ct - 0.15) * 1000)))
            cmd.extend(["-i", whoosh_path])
            filter_parts.append(f"[{next_idx}:a]volume={args.sfx_vol:.2f},adelay={delay_ms}|{delay_ms}[w{ci}]")
            mix_labels.append(f"[w{ci}]")
            next_idx += 1

    if not args.no_sfx and pop_path and os.path.exists(pop_path):
        for pi, sc in enumerate(scenes):
            if sc.get("callout"):
                pop_t = starts[pi] + 0.35
                delay_ms = int(round(pop_t * 1000))
                cmd.extend(["-i", pop_path])
                filter_parts.append(f"[{next_idx}:a]volume={min(1.0, args.sfx_vol * 1.15):.2f},adelay={delay_ms}|{delay_ms}[p{pi}]")
                mix_labels.append(f"[p{pi}]")
                next_idx += 1

    v_filter = ""
    if args.ass and os.path.exists(args.ass):
        ass_esc = os.path.abspath(args.ass).replace("\\", "/").replace(":", "\\:")
        fonts_dir = os.path.join(HERE, "assets", "fonts")
        if os.path.isdir(fonts_dir):
            fonts_esc = os.path.abspath(fonts_dir).replace("\\", "/").replace(":", "\\:")
            v_filter = f"[0:v:0]subtitles=filename='{ass_esc}':fontsdir='{fonts_esc}'[vout]"
        else:
            v_filter = f"[0:v:0]subtitles=filename='{ass_esc}'[vout]"

    if len(mix_labels) > 1:
        filter_parts.append(f"{''.join(mix_labels)}amix=inputs={len(mix_labels)}:duration=first:dropout_transition=2:normalize=0[aout]")
        if v_filter:
            filter_parts.insert(0, v_filter)
            cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "[vout]", "-map", "[aout]"])
        else:
            cmd.extend(["-filter_complex", ";".join(filter_parts), "-map", "0:v:0", "-map", "[aout]"])
    else:
        if v_filter:
            cmd.extend(["-filter_complex", v_filter, "-map", "[vout]", "-map", "1:a:0"])
        else:
            cmd.extend(["-map", "0:v:0", "-map", "1:a:0"])

    cmd.extend([
        "-c:v", "libx264", "-preset", "fast", "-crf", "19", "-pix_fmt", "yuv420p",
        "-c:a", "aac", "-b:a", "192k",
        "-shortest", args.out,
    ])
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    total_frames = int(total_dur * FPS)
    cue_idx = 0
    cached_txt = None
    cached_cap = None

    for f_idx in range(total_frames):
        t = f_idx / FPS
        s_idx = 0
        for i, st in enumerate(starts):
            if t >= st:
                s_idx = i
        s_start = starts[s_idx]
        s_end = starts[s_idx + 1] if s_idx + 1 < len(starts) else total_dur
        elapsed = t - s_start
        prog = min(1.0, max(0.0, elapsed / max(0.1, s_end - s_start)))

        frame = get_scene_frame(
            scene_media[s_idx],
            scenes[s_idx].get("motion", "zoom_in"),
            prog,
            elapsed,
            w,
            h,
            FPS,
            crop_mode=scenes[s_idx].get("crop_mode", "wide"),
        )

        # Smooth 0.45s crossfade between cartoon scenes
        if s_idx > 0 and elapsed < 0.45:
            prev_dur = max(0.1, starts[s_idx] - starts[s_idx - 1])
            prev_frame = get_scene_frame(
                scene_media[s_idx - 1],
                scenes[s_idx - 1].get("motion", "zoom_in"),
                1.0,
                prev_dur,
                w,
                h,
                FPS,
                crop_mode=scenes[s_idx - 1].get("crop_mode", "wide"),
            )
            frame = Image.blend(prev_frame, frame, elapsed / 0.45)

        # Check if we are inside a channel subscribe bumper window
        in_bumper = False
        if bumper_frames and bumper_times:
            for bt in bumper_times:
                if bt <= t < bt + bumper_dur:
                    b_el = t - bt
                    b_idx = min(len(bumper_frames) - 1, int(b_el * FPS))
                    b_frame = bumper_frames[b_idx]
                    if b_el < 0.30:
                        frame = Image.blend(frame, b_frame, b_el / 0.30)
                    elif b_el > bumper_dur - 0.30:
                        frame = Image.blend(b_frame, frame, (b_el - (bumper_dur - 0.30)) / 0.30)
                    else:
                        frame = b_frame
                    in_bumper = True
                    break

        frame_rgba = frame.convert("RGBA")
        if not in_bumper:
            frame_rgba.alpha_composite(vignette)
            frame_rgba = draw_story_branding(
                frame_rgba,
                t,
                total_dur,
                args.channel,
                scenes[s_idx].get("stamp", ""),
                elapsed,
                w,
                h,
                mid_sub_t=args.mid_sub_time,
                callout_text=scenes[s_idx].get("callout", ""),
            )

        while cue_idx < len(cues) and cues[cue_idx][1] < t:
            cue_idx += 1
        active_txt = cues[cue_idx][2] if (cue_idx < len(cues) and cues[cue_idx][0] <= t <= cues[cue_idx][1]) else ""
        if active_txt != cached_txt:
            cached_txt = active_txt
            cached_cap = render_movie_caption(active_txt, w, h)
        if cached_cap is not None:
            frame_rgba.alpha_composite(cached_cap)

        frame_rgb = frame_rgba.convert("RGB")
        # Thin sleek bottom progress line
        d = ImageDraw.Draw(frame_rgb)
        bar_w = int(w * min(1.0, t / max(0.1, total_dur)))
        d.rectangle([0, h - 6, w, h], fill=(15, 23, 42))
        d.rectangle([0, h - 6, bar_w, h], fill=AMBER)

        proc.stdin.write(frame_rgb.tobytes())

    proc.stdin.close()
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"ffmpeg exited with code {ret}")
    print(f"Rendered storybook thriller {args.out} ({w}x{h}, {total_dur:.1f}s, {len(scenes)} scenes)")


if __name__ == "__main__":
    main()

#!/usr/bin/env python3
"""build_video.py - Documentary explainer video with AI scenes, animated charts, live captions & optional 2D animated presenter.

Usage:
    python pipeline/build_video.py --slides output/slides.json --audio output/voiceover.mp3 --srt output/transcript.srt --out output/video.mp4 --avatar
    python pipeline/build_video.py --slides output/slides.json --audio output/voiceover.mp3 --srt output/transcript.srt --out output/preview_avatar.mp4 --avatar --max-seconds 15
"""
import argparse
import array
import json
import math
import os
import re
import subprocess
import textwrap
import imageio_ffmpeg
from PIL import Image, ImageDraw, ImageFont

FPS = 24
BG_TOP = (9, 14, 28)
BG_BOT = (17, 24, 39)
CARD_BG = (15, 23, 42, 208)
CARD_BORDER = (71, 85, 105, 180)
ACCENT = (56, 189, 248)
AMBER = (251, 191, 36)
EMERALD = (52, 211, 153)
ROSE = (251, 113, 133)
TEXT = (248, 250, 252)
MUTED = (180, 194, 212)
PILL_BG = (10, 15, 28, 232)
DEFAULT_AVATAR_3D_DIR = os.path.join(os.path.dirname(os.path.abspath(__file__)), "..", "output", "assets", "avatar_3d")


def load_font(size, bold=False):
    candidates = [
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
    ]
    for path in candidates:
        if os.path.exists(path):
            return ImageFont.truetype(path, size)
    return ImageFont.load_default()


def parse_ts(s):
    s = s.strip().replace(",", ".")
    p = s.split(":")
    return int(p[0]) * 3600 + int(p[1]) * 60 + float(p[2]) if len(p) == 3 else int(p[0]) * 60 + float(p[1])


def load_srt(path, max_words=7):
    """Load SRT and split long cues into dynamic 6-8 word chunks so 100% of words appear."""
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

    # Split each cue proportionally by word count so nothing is ever truncated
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
    res = subprocess.run(
        [ffmpeg_exe, "-i", audio_path],
        capture_output=True, text=True, encoding="utf-8", errors="replace"
    )
    m = re.search(r"Duration:\s*(\d+):(\d+):(\d+(?:\.\d+)?)", res.stderr)
    if not m:
        raise RuntimeError(f"Could not read duration from {audio_path}")
    return int(m.group(1)) * 3600 + int(m.group(2)) * 60 + float(m.group(3))


def extract_audio_envelope(ffmpeg_exe, audio_path, fps):
    """Return normalized per-frame RMS loudness (0.0..1.0) for lip-sync."""
    sr = 8000
    cmd = [ffmpeg_exe, "-i", audio_path, "-ac", "1", "-ar", str(sr), "-f", "s16le", "-"]
    res = subprocess.run(cmd, capture_output=True, check=True)
    samples = array.array("h")
    samples.frombytes(res.stdout)
    spf = sr // fps
    env = []
    for i in range(0, len(samples), spf):
        chunk = samples[i:i + spf]
        if not chunk:
            break
        rms = math.sqrt(sum(s * s for s in chunk) / len(chunk))
        env.append(rms)
    peak = sorted(env)[int(len(env) * 0.95)] if env else 1.0
    peak = max(peak, 1.0)
    return [min(1.0, v / peak) for v in env]


def make_fallback_bg(w, h):
    img = Image.new("RGB", (w, h), BG_TOP)
    draw = ImageDraw.Draw(img)
    for y in range(0, h, 4):
        t = y / h
        r = int(BG_TOP[0] * (1 - t) + BG_BOT[0] * t)
        g = int(BG_TOP[1] * (1 - t) + BG_BOT[1] * t)
        b = int(BG_TOP[2] * (1 - t) + BG_BOT[2] * t)
        draw.rectangle([0, y, w, y + 4], fill=(r, g, b))
    return img


def load_bg_photo(path, w, h):
    if not path or not os.path.exists(path):
        return make_fallback_bg(w, h)
    im = Image.open(path).convert("RGB")
    iw, ih = im.size
    scale = max(w / iw, h / ih)
    nw, nh = int(iw * scale), int(ih * scale)
    im = im.resize((nw, nh), Image.LANCZOS)
    x0 = (nw - w) // 2
    y0 = (nh - h) // 2
    return im.crop((x0, y0, x0 + w, y0 + h))


def draw_animated_presenter(frame_rgba, t, loudness, w, h, center_mode=False):
    """Draw a sleek flat-vector animated presenter synced to audio."""
    # Draw on a 2x supersampled canvas for ultra-smooth anti-aliased edges
    pw, ph = 520, 620
    S = 2
    canv = Image.new("RGBA", (pw * S, ph * S), (0, 0, 0, 0))
    d = ImageDraw.Draw(canv)

    # Subtle breathing & speaking head bob
    bob = int((math.sin(t * 2.2) * 5 + loudness * 7) * S)
    nod = int(math.sin(t * 3.1) * 4 * S) if loudness > 0.18 else 0
    cx = (pw * S) // 2

    # Soft studio halo behind presenter
    d.ellipse([cx - 380, 140 + bob, cx + 380, 900 + bob], fill=(56, 189, 248, 35))

    # Shoulders / tailored dark navy blazer
    body_top = 690 + bob // 2
    d.rounded_rectangle([cx - 340, body_top, cx + 340, ph * S + 80], radius=190, fill=(22, 33, 56, 255), outline=(56, 189, 248, 120), width=4)
    # Crisp white shirt V-neck + subtle amber/sky tie
    d.polygon([(cx - 95, body_top), (cx + 95, body_top), (cx, body_top + 230)], fill=(241, 245, 249, 255))
    d.polygon([(cx - 26, body_top + 45), (cx + 26, body_top + 45), (cx + 16, body_top + 230), (cx - 16, body_top + 230)], fill=(56, 189, 248, 255))
    # Blazer lapels
    d.polygon([(cx - 95, body_top), (cx - 160, body_top + 40), (cx - 15, body_top + 240), (cx, body_top + 225)], fill=(30, 45, 76, 255))
    d.polygon([(cx + 95, body_top), (cx + 160, body_top + 40), (cx + 15, body_top + 240), (cx, body_top + 225)], fill=(30, 45, 76, 255))

    # Neck
    skin = (229, 181, 146, 255)
    skin_shadow = (205, 152, 118, 255)
    d.rounded_rectangle([cx - 64, 560 + bob, cx + 64, 730 + bob], radius=36, fill=skin_shadow)

    # Ears
    hy = 230 + bob + nod
    d.ellipse([cx - 208, hy + 165, cx - 154, hy + 255], fill=skin_shadow)
    d.ellipse([cx + 154, hy + 165, cx + 208, hy + 255], fill=skin_shadow)

    # Head shape
    d.rounded_rectangle([cx - 180, hy, cx + 180, hy + 385], radius=165, fill=skin)

    # Modern styled hair
    hair = (28, 34, 48, 255)
    d.pieslice([cx - 190, hy - 35, cx + 190, hy + 260], start=180, end=360, fill=hair)
    d.rounded_rectangle([cx - 185, hy + 15, cx + 185, hy + 125], radius=55, fill=hair)
    # Side hair sweep
    d.ellipse([cx - 170, hy - 32, cx + 110, hy + 105], fill=(38, 46, 64, 255))

    # Eyebrows (lift slightly when speaking loudly)
    brow_lift = int(loudness * 14)
    ey = hy + 185
    d.rounded_rectangle([cx - 115, ey - 48 - brow_lift, cx - 32, ey - 32 - brow_lift], radius=8, fill=hair)
    d.rounded_rectangle([cx + 32, ey - 48 - brow_lift, cx + 115, ey - 32 - brow_lift], radius=8, fill=hair)

    # Eyes with periodic natural blink every 3.6s
    blink_phase = t % 3.6
    is_blinking = blink_phase > 3.46
    if is_blinking:
        d.line([(cx - 102, ey), (cx - 42, ey)], fill=(20, 26, 38, 255), width=8)
        d.line([(cx + 42, ey), (cx + 102, ey)], fill=(20, 26, 38, 255), width=8)
    else:
        for ex in (cx - 72, cx + 72):
            d.ellipse([ex - 26, ey - 24, ex + 26, ey + 24], fill=(255, 255, 255, 255))
            d.ellipse([ex - 13, ey - 13, ex + 13, ey + 13], fill=(24, 32, 48, 255))
            d.ellipse([ex - 5, ey - 9, ex + 3, ey - 1], fill=(255, 255, 255, 255))

    # Sleek modern glasses
    glass_col = (24, 34, 54, 235)
    d.rounded_rectangle([cx - 132, ey - 40, cx - 14, ey + 38], radius=20, outline=glass_col, width=9)
    d.rounded_rectangle([cx + 14, ey - 40, cx + 132, ey + 38], radius=20, outline=glass_col, width=9)
    d.line([(cx - 14, ey - 6), (cx + 14, ey - 6)], fill=glass_col, width=8)

    # Subtle nose
    d.line([(cx, ey + 22), (cx - 10, ey + 72), (cx + 10, ey + 76)], fill=skin_shadow, width=6, joint="curve")

    # Audio-reactive lip-sync mouth
    my = hy + 300
    if loudness < 0.08:
        # Calm closed smile
        d.arc([cx - 48, my - 18, cx + 48, my + 24], start=15, end=165, fill=(135, 65, 60, 255), width=8)
    else:
        open_h = int(12 + loudness * 46)
        open_w = int(38 + loudness * 24)
        d.rounded_rectangle([cx - open_w, my - open_h // 2, cx + open_w, my + open_h // 2], radius=min(open_w, open_h // 2), fill=(110, 38, 42, 255), outline=(150, 72, 68, 255), width=4)
        if open_h > 22:
            # Top teeth highlight
            d.rounded_rectangle([cx - open_w + 10, my - open_h // 2 + 4, cx + open_w - 10, my - open_h // 2 + 16], radius=5, fill=(248, 250, 252, 235))

    # Subtle pulsing audio-wave ring badge at bottom-right of presenter
    for i in range(5):
        bh = int(14 + loudness * (26 + (i % 3) * 18) * (0.7 + 0.3 * math.sin(t * 14 + i)))
        bx = cx - 44 + i * 22
        d.rounded_rectangle([bx, ph * S - 54 - bh, bx + 12, ph * S - 54], radius=6, fill=ACCENT + (220,))

    presenter = canv.resize((pw, ph), Image.LANCZOS)
    px = ((w - pw) // 2) if center_mode else (w - pw - 36)
    py = max(0, h - ph - (44 if center_mode else 10))
    frame_rgba.alpha_composite(presenter, dest=(px, py))
    return frame_rgba


def load_avatar_3d(avatar_dir):
    """Load the 4 aligned 3D expression sprites if present, else return None."""
    names = ("idle", "talk_mid", "talk_wide", "blink")
    if not avatar_dir or not os.path.isdir(avatar_dir):
        return None
    sprites = {}
    for name in names:
        path = os.path.join(avatar_dir, f"{name}.png")
        if not os.path.exists(path):
            return None
        sprites[name] = Image.open(path).convert("RGBA")
    return sprites


def draw_3d_presenter(frame_rgba, t, loudness, w, h, sprites, center_mode=False):
    """Composite audio-synced 3D Pixar-style presenter sprite with subtle motion and equalizer."""
    is_blinking = (t % 3.6) > 3.46
    if is_blinking and loudness < 0.25:
        key = "blink"
    elif loudness < 0.09:
        key = "idle"
    elif loudness < 0.42:
        key = "talk_mid"
    else:
        key = "talk_wide"

    sprite = sprites[key]
    if center_mode:
        target_h = int(round(h * 0.72))
        target_w = int(round(sprite.size[0] * (target_h / sprite.size[1])))
        sprite = sprite.resize((target_w, target_h), Image.LANCZOS)
    pw, ph = sprite.size
    bob = int(math.sin(t * 2.2) * 4 + loudness * 5)
    angle = math.sin(t * 2.6) * (1.2 if loudness > 0.12 else 0.35)
    tilted = sprite.rotate(angle, resample=Image.BICUBIC, expand=False)

    px = ((w - pw) // 2) if center_mode else (w - pw - 36)
    bottom_pad = 44 if center_mode else 10
    py = max(0, min(h - ph, h - ph - bottom_pad + bob))

    # Subtle studio rim glow behind presenter + 5-bar audio equalizer at bottom
    glow = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx = pw // 2
    gd.ellipse([cx - int(pw * 0.4), 40, cx + int(pw * 0.4), int(ph * 0.78)], fill=(56, 189, 248, 38))
    frame_rgba.alpha_composite(glow, dest=(px, py))
    frame_rgba.alpha_composite(tilted, dest=(px, py))

    eq = Image.new("RGBA", (pw, ph), (0, 0, 0, 0))
    ed = ImageDraw.Draw(eq)
    for i in range(5):
        bh = int(8 + loudness * (16 + (i % 3) * 10) * (0.7 + 0.3 * math.sin(t * 14 + i)))
        bx = cx - 26 + i * 12
        ed.rounded_rectangle([bx, ph - 32 - bh, bx + 7, ph - 32], radius=3, fill=ACCENT + (225,))
    frame_rgba.alpha_composite(eq, dest=(px, py))
    return frame_rgba


def probe_video_size(ffmpeg_exe, path):
    """Return (width, height) of an external presenter video via ffmpeg stderr."""
    res = subprocess.run(
        [ffmpeg_exe, "-i", path],
        capture_output=True, text=True, encoding="utf-8", errors="replace",
    )
    m = re.search(r"Stream #\d+:\d+.*?Video:.*?(\d{2,5})x(\d{2,5})", res.stderr)
    if not m:
        m = re.search(r"\b(\d{3,5})x(\d{3,5})\b", res.stderr)
    if not m:
        raise RuntimeError(f"Could not read video dimensions from {path}")
    return int(m.group(1)), int(m.group(2))


def open_presenter_stream(ffmpeg_exe, path, pw, ph, fps, chroma_key, similarity, blend):
    """Stream RGBA frames (pw x ph) from a green-screen MP4 or native-alpha WebM."""
    in_opts = []
    if chroma_key.lower() == "none":
        if path.lower().endswith(".webm"):
            in_opts = ["-c:v", "libvpx-vp9"]
        vf = f"fps={fps},scale={pw}:{ph},format=rgba"
    else:
        vf = f"fps={fps},scale={pw}:{ph},colorkey={chroma_key}:{similarity}:{blend},despill=green,format=rgba"

    cmd = [
        ffmpeg_exe, "-v", "error",
        *in_opts,
        "-i", path,
        "-vf", vf,
        "-f", "rawvideo", "-pix_fmt", "rgba", "-",
    ]
    return subprocess.Popen(cmd, stdout=subprocess.PIPE)


def composite_center_video_presenter(frame_rgba, presenter_rgba, w, h):
    """Composite a decoded full-motion RGBA presenter dead-center with studio rim glow."""
    pw, ph = presenter_rgba.size
    px = (w - pw) // 2
    py = max(0, h - ph - 44)
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    cx = w // 2
    gd.ellipse([cx - 260, py + 20, cx + 260, min(h, py + ph - 40)], fill=(56, 189, 248, 36))
    frame_rgba.alpha_composite(glow)
    frame_rgba.alpha_composite(presenter_rgba, dest=(px, py))
    return frame_rgba


def render_center_wing_overlay(slide, w, h):
    """Render left/right dual-wing studio cards around a centered presenter."""
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, w, h], fill=(8, 12, 24, 130))

    top_y, bot_y = 105, h - 205
    # Left wing: x=44..580 (536px); Right wing: x=1340..1876 (536px)
    lx0, lx1 = 44, 580
    rx0, rx1 = 1340, 1876

    draw.rounded_rectangle([lx0, top_y, lx1, bot_y], radius=24, fill=CARD_BG, outline=CARD_BORDER, width=2)
    draw.rounded_rectangle([lx0 + 24, top_y + 28, lx0 + 31, top_y + 88], radius=4, fill=AMBER + (255,))

    font_tag = load_font(20, bold=True)
    font_h1 = load_font(36, bold=True)
    font_body = load_font(24, bold=False)

    lcx = lx0 + 44
    lcy = top_y + 26
    lright = lx1 - 24

    tag = slide.get("tag", "")
    if tag:
        draw.text((lcx, lcy), tag.upper(), font=font_tag, fill=AMBER)
        lcy += 32

    for line in textwrap.wrap(slide.get("heading", ""), width=23):
        draw.text((lcx, lcy), line, font=font_h1, fill=TEXT)
        lcy += 44
    lcy += 18

    is_compare = slide.get("layout") == "compare" and "compare" in slide
    if is_compare:
        cmp = slide["compare"]
        draw.text((lcx, lcy), cmp.get("left_title", "SIDE A"), font=load_font(26, bold=True), fill=ACCENT)
        lcy += 42
        for item in cmp.get("left_items", []):
            lines = textwrap.wrap(item, width=32)
            bh = len(lines) * 32 + 20
            if lcy + bh > bot_y - 20:
                break
            draw.rounded_rectangle([lcx, lcy, lright, lcy + bh], radius=14, fill=(10, 15, 30, 195), outline=ACCENT + (110,), width=1)
            ty = lcy + 10
            for ln in lines:
                draw.text((lcx + 14, ty), ln, font=font_body, fill=TEXT)
                ty += 32
            lcy += bh + 12
    else:
        for b in slide.get("bullets", []):
            lines = textwrap.wrap(b, width=33)
            bh = len(lines) * 32 + 20
            if lcy + bh > bot_y - 20:
                break
            draw.rounded_rectangle([lcx, lcy, lright, lcy + bh], radius=14, fill=(10, 15, 30, 195), outline=(56, 189, 248, 85), width=1)
            ty = lcy + 10
            for ln in lines:
                draw.text((lcx + 14, ty), ln, font=font_body, fill=TEXT)
                ty += 32
            lcy += bh + 12

    has_right = (
        is_compare
        or "chart" in slide
        or "steps" in slide
        or "table" in slide
        or "right_panel" in slide
    )
    rcx, rcy, rright = rx0 + 30, top_y + 28, rx1 - 24
    if has_right:
        draw.rounded_rectangle([rx0, top_y, rx1, bot_y], radius=24, fill=CARD_BG, outline=CARD_BORDER, width=2)
        draw.rounded_rectangle([rx0 + 24, top_y + 28, rx0 + 31, top_y + 88], radius=4, fill=EMERALD + (255,))
        rcx = rx0 + 44
        if is_compare:
            cmp = slide["compare"]
            draw.text((rcx, top_y + 26), "COMPARISON  •  VS", font=font_tag, fill=AMBER)
            draw.text((rcx, top_y + 58), cmp.get("right_title", "SIDE B"), font=load_font(34, bold=True), fill=EMERALD)
            rcy = top_y + 114
            for item in cmp.get("right_items", []):
                lines = textwrap.wrap(item, width=32)
                bh = len(lines) * 32 + 20
                if rcy + bh > bot_y - 20:
                    break
                draw.rounded_rectangle([rcx, rcy, rright, rcy + bh], radius=14, fill=(10, 15, 30, 195), outline=EMERALD + (110,), width=1)
                ty = rcy + 10
                for ln in lines:
                    draw.text((rcx + 14, ty), ln, font=font_body, fill=TEXT)
                    ty += 32
                rcy += bh + 12
        else:
            rp = slide.get("right_panel", {})
            r_tag = rp.get("tag") or ("TIMELINE" if "steps" in slide else ("DATA" if "chart" in slide else "KEY DETAILS"))
            r_head = rp.get("heading") or ("Next Milestones" if "steps" in slide else ("Breakdown" if "chart" in slide else "Comparison"))
            draw.text((rcx, top_y + 26), r_tag.upper(), font=font_tag, fill=EMERALD)
            rcy = top_y + 58
            for line in textwrap.wrap(r_head, width=23):
                draw.text((rcx, rcy), line, font=font_h1, fill=TEXT)
                rcy += 44
            rcy += 18
            for b in rp.get("bullets", []):
                lines = textwrap.wrap(b, width=33)
                bh = len(lines) * 32 + 20
                if rcy + bh > bot_y - 20:
                    break
                draw.rounded_rectangle([rcx, rcy, rright, rcy + bh], radius=14, fill=(10, 15, 30, 195), outline=EMERALD + (90,), width=1)
                ty = rcy + 10
                for ln in lines:
                    draw.text((rcx + 14, ty), ln, font=font_body, fill=TEXT)
                    ty += 32
                rcy += bh + 12

            if "table" in slide:
                rows = slide["table"].get("rows", [])
                col_w = (rright - rcx) // max(1, len(rows[0])) if rows else 150
                row_h = 62
                for r_idx, row in enumerate(rows):
                    ry = rcy + r_idx * (row_h + 6)
                    if ry + row_h > bot_y - 20:
                        break
                    r_bg = (30, 58, 138, 225) if r_idx == 0 else (10, 15, 30, 195)
                    draw.rounded_rectangle([rcx, ry, rright, ry + row_h], radius=12, fill=r_bg, outline=(51, 65, 85, 150), width=1)
                    for c_idx, cell in enumerate(row):
                        tx = rcx + 10 + c_idx * col_w
                        f = load_font(18 if r_idx == 0 else 17, bold=(r_idx == 0))
                        col = AMBER if r_idx == 0 else TEXT
                        draw.text((tx, ry + 20), textwrap.shorten(str(cell), width=16, placeholder=".."), font=f, fill=col)

    wing_meta = {
        "cx": lcx, "cy": lcy, "right": lright, "bot": bot_y - 20, "compact": True, "wing": True,
        "rcx": rcx, "rcy": rcy, "rright": rright, "rbot": bot_y - 20,
    }
    return img, wing_meta


def render_static_card_overlay(slide, w, h, has_avatar=False, center_mode=False):
    if center_mode and w >= h:
        return render_center_wing_overlay(slide, w, h)
    img = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw = ImageDraw.Draw(img)
    draw.rectangle([0, 0, w, h], fill=(8, 12, 24, 140))

    is_vert = h > w
    pad_l = 60 if is_vert else 90
    pad_r = 60 if is_vert else (570 if has_avatar else 120)
    card_top = 160 if is_vert else 80
    card_bot = h - (340 if is_vert else 200)

    draw.rounded_rectangle([pad_l, card_top, w - pad_r, card_bot], radius=28, fill=CARD_BG, outline=CARD_BORDER, width=2)
    draw.rounded_rectangle([pad_l + 32, card_top + 34, pad_l + 40, card_top + 104], radius=4, fill=AMBER + (255,))

    font_tag = load_font(22 if has_avatar else 26, bold=True)
    font_h1 = load_font(44 if has_avatar else 54, bold=True)
    font_body = load_font(29 if has_avatar else 33, bold=False)
    font_tbl_h = load_font(22 if has_avatar else 27, bold=True)
    font_tbl = load_font(21 if has_avatar else 26, bold=False)

    cx = pad_l + 60
    cy = card_top + 32
    right = w - pad_r - 40

    tag = slide.get("tag", "")
    if tag:
        draw.text((cx, cy), tag.upper(), font=font_tag, fill=AMBER)
        cy += 38

    wrap_h1 = 24 if is_vert else (32 if has_avatar else 44)
    for line in textwrap.wrap(slide.get("heading", ""), width=wrap_h1):
        draw.text((cx, cy), line, font=font_h1, fill=TEXT)
        cy += 54 if has_avatar else 62
    cy += 22

    wrap_b = 34 if is_vert else (46 if has_avatar else 66)
    for b in slide.get("bullets", []):
        lines = textwrap.wrap(b, width=wrap_b)
        bh = len(lines) * 40 + 24
        if cy + bh > card_bot - 24:
            break
        draw.rounded_rectangle([cx, cy, right, cy + bh], radius=16, fill=(10, 15, 30, 190), outline=(56, 189, 248, 85), width=1)
        ty = cy + 12
        for line in lines:
            draw.text((cx + 20, ty), line, font=font_body, fill=TEXT)
            ty += 40
        cy += bh + 14

    table = slide.get("table")
    if table:
        rows = table.get("rows", [])
        usable_w = right - cx
        col_w = usable_w // max(1, len(rows[0])) if rows else 260
        row_h = 66
        for r_idx, row in enumerate(rows):
            ry = cy + r_idx * (row_h + 6)
            if ry + row_h > card_bot - 20:
                break
            r_bg = (30, 58, 138, 225) if r_idx == 0 else (10, 15, 30, 195)
            draw.rounded_rectangle([cx, ry, right, ry + row_h], radius=12, fill=r_bg, outline=(51, 65, 85, 150), width=1)
            for c_idx, cell in enumerate(row):
                tx = cx + 16 + c_idx * col_w
                f = font_tbl_h if r_idx == 0 else font_tbl
                col = AMBER if r_idx == 0 else TEXT
                cell_txt = textwrap.shorten(str(cell), width=24 if has_avatar else 38, placeholder="...")
                draw.text((tx, ry + 20), cell_txt, font=f, fill=col)

    chart_meta = {"cx": cx, "cy": cy, "right": right, "bot": card_bot - 24, "compact": has_avatar}
    return img, chart_meta


def draw_animated_chart(frame_rgba, chart, meta, elapsed):
    bars = chart.get("bars", [])
    if not bars:
        return frame_rgba
    draw = ImageDraw.Draw(frame_rgba)
    is_wing = meta.get("wing", False)
    compact = meta.get("compact", False)
    font_lbl = load_font(20 if is_wing else (23 if compact else 28), bold=True)
    font_val = load_font(18 if is_wing else (21 if compact else 26), bold=False)

    p = min(1.0, max(0.0, elapsed / 1.6))
    ease = 1.0 - (1.0 - p) ** 3

    max_val = max(float(b["value"]) for b in bars) or 1.0
    cx = meta["rcx"] if is_wing else meta["cx"]
    cy = meta["rcy"] if is_wing else meta["cy"]
    right = meta["rright"] if is_wing else meta["right"]
    bot = meta["rbot"] if is_wing else meta["bot"]

    palette = {"emerald": EMERALD, "accent": ACCENT, "amber": AMBER, "rose": ROSE}
    if is_wing:
        # Stacked bar rows fit cleanly inside a 468px right wing
        for idx, b in enumerate(bars):
            ry = cy + idx * 86
            if ry + 70 > bot:
                break
            draw.text((cx, ry), b["label"], font=font_lbl, fill=TEXT)
            if b.get("note"):
                draw.text((cx + 210, ry + 2), b["note"], font=font_val, fill=MUTED)
            bar_w = max(120, right - cx)
            bw = int(bar_w * (float(b["value"]) / max_val) * ease)
            col = palette.get(b.get("color", "accent"), ACCENT)
            draw.rounded_rectangle([cx, ry + 32, cx + bar_w, ry + 62], radius=10, fill=(15, 23, 42, 185))
            if bw > 10:
                draw.rounded_rectangle([cx, ry + 32, cx + bw, ry + 62], radius=10, fill=col + (240,))
        return frame_rgba

    lbl_w = 210 if compact else 270
    note_w = 240 if compact else 280
    bar_max_w = max(140, right - cx - lbl_w - note_w)
    bar_h = 52 if compact else 56
    gap = 18

    for idx, b in enumerate(bars):
        ry = cy + idx * (bar_h + gap)
        if ry + bar_h > bot:
            break
        draw.text((cx, ry + 12), b["label"], font=font_lbl, fill=TEXT)
        bx0 = cx + lbl_w
        bw = int(bar_max_w * (float(b["value"]) / max_val) * ease)
        col = palette.get(b.get("color", "accent"), ACCENT)
        draw.rounded_rectangle([bx0, ry + 6, bx0 + bar_max_w, ry + bar_h - 6], radius=10, fill=(15, 23, 42, 180))
        if bw > 12:
            draw.rounded_rectangle([bx0, ry + 6, bx0 + bw, ry + bar_h - 6], radius=10, fill=col + (240,))
        draw.text((bx0 + bar_max_w + 16, ry + 13), b.get("note", ""), font=font_val, fill=MUTED)
    return frame_rgba


def draw_dynamic_layout(frame_rgba, slide, meta, elapsed):
    """Render per-frame animated layouts: 'chart', 'stat', 'highlight', 'timeline', or 'compare'."""
    if "chart" in slide:
        frame_rgba = draw_animated_chart(frame_rgba, slide["chart"], meta, elapsed)

    layout = slide.get("layout", "")
    is_wing = meta.get("wing", False)
    cx, cy, right, bot = meta["cx"], meta["cy"], meta["right"], meta["bot"]
    d = ImageDraw.Draw(frame_rgba)

    if (layout == "stat" or "stat" in slide) and "stat" in slide:
        st = slide["stat"]
        p = min(1.0, max(0.0, elapsed / 1.4))
        ease = 1.0 - (1.0 - p) ** 3
        target = float(st.get("number", 0))
        prefix = st.get("prefix", "")
        suffix = st.get("suffix", "")
        val_txt = f"{prefix}{int(round(target * ease)):,}{suffix}"
        f_hero = load_font(84 if is_wing else (120 if meta.get("compact") else 148), bold=True)
        f_sub = load_font(25 if is_wing else 34, bold=False)
        d.text((cx, cy + 16), val_txt, font=f_hero, fill=AMBER)
        bar_y = cy + (126 if is_wing else 185)
        d.rounded_rectangle([cx, bar_y, cx + int((right - cx) * ease), bar_y + 10], radius=5, fill=ACCENT + (240,))
        if st.get("subtitle"):
            for i, ln in enumerate(textwrap.wrap(st["subtitle"], width=32 if is_wing else 44)):
                d.text((cx, bar_y + 28 + i * 36), ln, font=f_sub, fill=TEXT)

    if (layout == "highlight" or "quote" in slide) and "quote" in slide:
        q_lines = textwrap.wrap(slide["quote"], width=30 if is_wing else (42 if meta.get("compact") else 56))
        f_q = load_font(24 if is_wing else (34 if meta.get("compact") else 38), bold=True)
        lh = 38 if is_wing else 56
        box_h = len(q_lines) * lh + 44
        d.rounded_rectangle([cx, cy + 8, right, min(bot, cy + 8 + box_h)], radius=16, fill=(248, 250, 252, 235))
        total_prog = min(1.0, max(0.0, elapsed / max(1.0, len(q_lines) * 0.7)))
        for idx, ln in enumerate(q_lines):
            ly = cy + 28 + idx * lh
            if ly + lh > bot:
                break
            line_p = min(1.0, max(0.0, total_prog * len(q_lines) - idx))
            bb = d.textbbox((0, 0), ln, font=f_q)
            tw = bb[2] - bb[0]
            if line_p > 0.02:
                d.rounded_rectangle([cx + 16, ly + 2, cx + 20 + int(tw * line_p), ly + lh - 6], radius=5, fill=(253, 224, 71, 210))
            d.text((cx + 18, ly), ln, font=f_q, fill=(15, 23, 42, 255))

    if (layout == "timeline" or "steps" in slide) and "steps" in slide:
        steps = slide["steps"]
        tcx = meta["rcx"] if is_wing else cx
        tcy = meta["rcy"] if is_wing else cy
        tright = meta["rright"] if is_wing else right
        tbot = meta["rbot"] if is_wing else bot
        f_step = load_font(23 if is_wing else 28, bold=True)
        f_desc = load_font(20 if is_wing else 24, bold=False)
        gap = min(120, max(78, (tbot - tcy) // max(1, len(steps))))
        for idx, step in enumerate(steps):
            sy = tcy + 10 + idx * gap
            if sy + 64 > tbot:
                break
            active = elapsed >= idx * 0.75
            node_col = AMBER if active else (71, 85, 105)
            if idx < len(steps) - 1:
                d.line([(tcx + 15, sy + 24), (tcx + 15, sy + gap + 6)], fill=(71, 85, 105, 180), width=4)
            d.ellipse([tcx + 3, sy + 4, tcx + 27, sy + 28], fill=node_col + (255,))
            d.text((tcx + 42, sy), step.get("title", ""), font=f_step, fill=TEXT if active else MUTED)
            if step.get("detail"):
                dy = sy + 32
                for ln in textwrap.wrap(step["detail"], width=32 if is_wing else 55):
                    if dy + 24 <= sy + gap:
                        d.text((tcx + 42, dy), ln, font=f_desc, fill=MUTED)
                        dy += 26

    if layout == "compare" and "compare" in slide and not is_wing:
        cmp = slide["compare"]
        p = min(1.0, max(0.0, elapsed / 0.85))
        ease = 1.0 - (1.0 - p) ** 3
        slide_px = int((1.0 - ease) * 140)
        mid = (cx + right) // 2
        gap = 28
        top_y = cy + 16
        box_b = min(bot - 16, top_y + 390)
        f_ch = load_font(28, bold=True)
        f_cb = load_font(24, bold=False)

        l_box = [cx - slide_px, top_y, mid - gap - slide_px, box_b]
        d.rounded_rectangle(l_box, radius=20, fill=(30, 58, 138, 225), outline=ACCENT + (210,), width=2)
        d.text((l_box[0] + 24, top_y + 22), cmp.get("left_title", "LEFT"), font=f_ch, fill=AMBER)
        ly = top_y + 72
        for item in cmp.get("left_items", []):
            for ln in textwrap.wrap(f"• {item}", width=24 if meta.get("compact") else 34):
                if ly + 32 < box_b - 12:
                    d.text((l_box[0] + 24, ly), ln, font=f_cb, fill=TEXT)
                    ly += 34
            ly += 10

        r_box = [mid + gap + slide_px, top_y, right + slide_px, box_b]
        d.rounded_rectangle(r_box, radius=20, fill=(15, 23, 42, 230), outline=EMERALD + (210,), width=2)
        d.text((r_box[0] + 24, top_y + 22), cmp.get("right_title", "RIGHT"), font=f_ch, fill=EMERALD)
        ry = top_y + 72
        for item in cmp.get("right_items", []):
            for ln in textwrap.wrap(f"• {item}", width=24 if meta.get("compact") else 34):
                if ry + 32 < box_b - 12:
                    d.text((r_box[0] + 24, ry), ln, font=f_cb, fill=TEXT)
                    ry += 34
            ry += 10

        vy = (top_y + box_b) // 2
        d.ellipse([mid - 34, vy - 34, mid + 34, vy + 34], fill=AMBER + (255,), outline=(15, 23, 42, 255), width=4)
        d.text((mid - 20, vy - 16), "VS", font=load_font(26, bold=True), fill=(15, 23, 42, 255))

    return frame_rgba


def draw_news_ticker(frame_rgb, t, ticker_text, w, h):
    """Draw a smooth scrolling editorial news ticker strip above the progress bar."""
    if not ticker_text:
        return frame_rgb
    d = ImageDraw.Draw(frame_rgb)
    bar_h = 36
    y0 = h - bar_h - 8
    d.rectangle([0, y0, w, y0 + bar_h], fill=(10, 15, 30))
    f_lbl = load_font(20, bold=True)
    f_tk = load_font(21, bold=False)
    chunk = f"   {ticker_text}   •   "
    tw = d.textbbox((0, 0), chunk, font=f_tk)[2]
    offset = int(t * 115) % max(1, tw)
    x = 165 - offset
    while x < w:
        d.text((x, y0 + 6), chunk, font=f_tk, fill=(226, 232, 240))
        x += tw
    d.rectangle([0, y0, 155, y0 + bar_h], fill=(220, 38, 38))
    d.text((20, y0 + 6), "UK BRIEFING", font=f_lbl, fill=TEXT)
    return frame_rgb


def render_caption_overlay(text, w, h, has_avatar=False, center_mode=False):
    if not text:
        return None
    is_vert = h > w
    font = load_font(36 if center_mode else (34 if has_avatar else 38), bold=True)
    lines = textwrap.wrap(text, width=28 if is_vert else (52 if center_mode else (44 if has_avatar else 56)))[:2]
    dummy = Image.new("RGBA", (w, 200), (0, 0, 0, 0))
    d = ImageDraw.Draw(dummy)
    line_sizes = [d.textbbox((0, 0), ln, font=font) for ln in lines]
    max_tw = max((b[2] - b[0]) for b in line_sizes)
    lh = 46
    box_w = max_tw + 56
    box_h = len(lines) * lh + 24
    center_x = (w // 2) if (center_mode or is_vert or not has_avatar) else ((w - 480) // 2)
    bx0 = max(40, center_x - box_w // 2)
    by0 = (h - 260) if is_vert else (h - (165 if center_mode else 158))

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    od.rounded_rectangle([bx0, by0, bx0 + box_w, by0 + box_h], radius=18, fill=PILL_BG, outline=ACCENT + (200,), width=2)
    ty = by0 + 12
    for ln, b in zip(lines, line_sizes):
        tw = b[2] - b[0]
        od.text((bx0 + (box_w - tw) // 2, ty), ln, font=font, fill=TEXT)
        ty += lh
    return overlay


def apply_zoom_pan(img_rgb, zoom, pan_x=0.0):
    w, h = img_rgb.size
    nw, nh = int(w / zoom), int(h / zoom)
    max_dx = max(0, (w - nw) // 2)
    x0 = (w - nw) // 2 + int(max_dx * pan_x)
    y0 = (h - nh) // 2
    return img_rgb.crop((x0, y0, x0 + nw, y0 + nh)).resize((w, h), Image.BILINEAR)


def draw_branding_overlays(frame_rgba, t, total_dur, channel_name, w, h):
    """Draw persistent top-right channel badge + animated intro/outro Subscribe promo pill."""
    if not channel_name:
        return frame_rgba
    d = ImageDraw.Draw(frame_rgba)
    font_brand = load_font(22, bold=True)
    font_sub = load_font(24, bold=True)
    font_btn = load_font(21, bold=True)

    # 1. Persistent top-right channel badge
    label = f"  {channel_name.upper()}  "
    bb = d.textbbox((0, 0), label, font=font_brand)
    bw = (bb[2] - bb[0]) + 34
    bx0 = w - bw - 36
    by0 = 24
    d.rounded_rectangle([bx0, by0, bx0 + bw, by0 + 42], radius=21, fill=(10, 15, 28, 210), outline=ACCENT + (180,), width=2)
    d.ellipse([bx0 + 14, by0 + 14, bx0 + 28, by0 + 28], fill=AMBER + (255,))
    d.text((bx0 + 34, by0 + 7), channel_name.upper(), font=font_brand, fill=TEXT)

    # 2. Animated Subscribe promo pill at start (2.5s..9.5s) and outro (last 12s)
    show_intro = 2.5 <= t <= 9.5
    show_outro = total_dur > 15 and t >= (total_dur - 12.0)
    if show_intro or show_outro:
        if show_intro:
            if t < 3.1:
                ease = (t - 2.5) / 0.6
            elif t > 8.9:
                ease = (9.5 - t) / 0.6
            else:
                ease = 1.0
        else:
            ease = min(1.0, (t - (total_dur - 12.0)) / 0.6)
        ease = max(0.0, min(1.0, ease))
        slide_offset = int((1.0 - ease) * 90)

        promo_txt = f"{channel_name}  •  Hit Subscribe for weekly updates"
        pb = d.textbbox((0, 0), promo_txt, font=font_sub)
        btn_w = 148
        pill_w = (pb[2] - pb[0]) + btn_w + 56
        pill_h = 56
        px0 = 90
        py0 = 18 - slide_offset

        d.rounded_rectangle([px0, py0, px0 + pill_w, py0 + pill_h], radius=28, fill=(15, 23, 42, 235), outline=AMBER + (210,), width=2)
        d.text((px0 + 22, py0 + 13), promo_txt, font=font_sub, fill=TEXT)
        btn_x0 = px0 + pill_w - btn_w - 10
        d.rounded_rectangle([btn_x0, py0 + 9, btn_x0 + btn_w, py0 + pill_h - 9], radius=19, fill=(220, 38, 38, 255))
        d.text((btn_x0 + 20, py0 + 15), "SUBSCRIBE", font=font_btn, fill=TEXT)

    return frame_rgba


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--slides", required=True)
    ap.add_argument("--audio", required=True)
    ap.add_argument("--srt", default="")
    ap.add_argument("--out", required=True)
    ap.add_argument("--aspect", choices=["16:9", "9:16"], default="16:9")
    ap.add_argument("--avatar", action="store_true", help="Overlay audio-synced animated presenter")
    ap.add_argument("--avatar-style", choices=["auto", "3d", "2d"], default="auto", help="Presenter style: auto (3d if sprites exist), 3d, or 2d")
    ap.add_argument("--avatar-dir", default=DEFAULT_AVATAR_3D_DIR, help="Directory with 3D presenter sprites (idle, talk_mid, talk_wide, blink)")
    ap.add_argument("--presenter-center", default="", help="Path to full-motion presenter video (MP4 green screen or alpha WebM) cast dead-center")
    ap.add_argument("--chroma-key", default="0x00FF00", help="Hex key color for FFmpeg colorkey (or 'none' for native alpha WebM)")
    ap.add_argument("--chroma-similarity", type=float, default=0.18, help="FFmpeg colorkey similarity")
    ap.add_argument("--chroma-blend", type=float, default=0.08, help="FFmpeg colorkey blend")
    ap.add_argument("--presenter-scale", type=float, default=0.78, help="Centered presenter height as fraction of frame height")
    ap.add_argument("--center-stage", action="store_true", help="Cast built-in --avatar presenter dead-center with dual-wing studio layout")
    ap.add_argument("--channel", default="The One Techie", help="Channel name for watermark & Subscribe promo")
    ap.add_argument("--music", default="", help="Optional background music WAV/MP3 mixed softly under voiceover")
    ap.add_argument("--music-vol", type=float, default=0.10, help="Background music volume (default 0.10)")
    ap.add_argument("--ticker", default="", help="Optional scrolling news ticker text along bottom")
    ap.add_argument("--max-seconds", type=float, default=0.0, help="Optional trim length for quick previews")
    args = ap.parse_args()

    w, h = (1080, 1920) if args.aspect == "9:16" else (1920, 1080)
    slides = json.load(open(args.slides, encoding="utf-8"))
    cues = []  # Subtitle generation deactivated
    ffmpeg_exe = imageio_ffmpeg.get_ffmpeg_exe()
    full_dur = get_audio_duration(ffmpeg_exe, args.audio)
    total_dur = min(full_dur, args.max_seconds) if args.max_seconds > 0 else full_dur
    center_mode = bool(args.presenter_center) or args.center_stage
    use_builtin_avatar = args.avatar and not args.presenter_center
    env = extract_audio_envelope(ffmpeg_exe, args.audio, FPS) if use_builtin_avatar else []
    sprites_3d = None
    if use_builtin_avatar and args.avatar_style in ("auto", "3d"):
        sprites_3d = load_avatar_3d(args.avatar_dir)
        if args.avatar_style == "3d" and sprites_3d is None:
            raise FileNotFoundError(f"3D avatar sprites not found in {args.avatar_dir}")

    presenter_proc = None
    p_w = p_h = 0
    if args.presenter_center:
        if not os.path.exists(args.presenter_center):
            raise FileNotFoundError(f"Presenter video not found: {args.presenter_center}")
        vw, vh = probe_video_size(ffmpeg_exe, args.presenter_center)
        p_h = max(2, int(round(h * args.presenter_scale)) & ~1)
        p_w = max(2, min(w, int(round(p_h * vw / max(1, vh))) & ~1))
        presenter_proc = open_presenter_stream(
            ffmpeg_exe, args.presenter_center, p_w, p_h, FPS,
            args.chroma_key, args.chroma_similarity, args.chroma_blend,
        )

    bg_photos = [load_bg_photo(s.get("bg_image", ""), w, h) for s in slides]
    card_layers = [render_static_card_overlay(s, w, h, has_avatar=use_builtin_avatar, center_mode=center_mode) for s in slides]
    starts = [float(s["start"]) for s in slides]

    os.makedirs(os.path.dirname(os.path.abspath(args.out)), exist_ok=True)
    if args.music and os.path.exists(args.music):
        cmd = [
            ffmpeg_exe, "-y",
            "-f", "rawvideo", "-vcodec", "rawvideo",
            "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", str(FPS),
            "-i", "-",
            "-i", args.audio,
            "-stream_loop", "-1", "-i", args.music,
            "-filter_complex", f"[1:a]volume=1.0[v];[2:a]volume={args.music_vol}[m];[v][m]amix=inputs=2:duration=first:dropout_transition=2[aout]",
            "-map", "0:v:0", "-map", "[aout]",
            "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", args.out,
        ]
    else:
        cmd = [
            ffmpeg_exe, "-y",
            "-f", "rawvideo", "-vcodec", "rawvideo",
            "-s", f"{w}x{h}", "-pix_fmt", "rgb24", "-r", str(FPS),
            "-i", "-",
            "-i", args.audio,
            "-c:v", "libx264", "-preset", "fast", "-crf", "20", "-pix_fmt", "yuv420p",
            "-c:a", "aac", "-b:a", "192k",
            "-shortest", args.out,
        ]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)

    total_frames = int(total_dur * FPS)
    cue_idx = 0
    cached_cue_txt = None
    cached_cap_overlay = None
    last_presenter_frame = None
    p_frame_bytes = p_w * p_h * 4

    try:
        for f_idx in range(total_frames):
            t = f_idx / FPS
            s_idx = 0
            for i, st in enumerate(starts):
                if t >= st:
                    s_idx = i
            s_start = starts[s_idx]
            s_end = starts[s_idx + 1] if s_idx + 1 < len(starts) else full_dur
            elapsed = t - s_start
            prog_slide = min(1.0, max(0.0, elapsed / max(0.1, s_end - s_start)))

            pan = (-0.5 + prog_slide) if s_idx % 2 == 0 else (0.5 - prog_slide)
            bg_frame = apply_zoom_pan(bg_photos[s_idx], 1.02 + 0.08 * prog_slide, pan).convert("RGBA")

            card_ov, chart_meta = card_layers[s_idx]
            bg_frame.alpha_composite(card_ov)
            bg_frame = draw_dynamic_layout(bg_frame, slides[s_idx], chart_meta, elapsed)

            if s_idx > 0 and elapsed < 0.45:
                alpha = elapsed / 0.45
                prev_bg = apply_zoom_pan(bg_photos[s_idx - 1], 1.10, 0.5).convert("RGBA")
                prev_ov, prev_meta = card_layers[s_idx - 1]
                prev_bg.alpha_composite(prev_ov)
                prev_bg = draw_dynamic_layout(prev_bg, slides[s_idx - 1], prev_meta, 5.0)
                bg_frame = Image.blend(prev_bg, bg_frame, alpha)

            if presenter_proc is not None:
                raw = presenter_proc.stdout.read(p_frame_bytes)
                if raw and len(raw) == p_frame_bytes:
                    last_presenter_frame = Image.frombytes("RGBA", (p_w, p_h), raw)
                if last_presenter_frame is not None:
                    bg_frame = composite_center_video_presenter(bg_frame, last_presenter_frame, w, h)
            elif use_builtin_avatar:
                loud = env[f_idx] if f_idx < len(env) else 0.0
                if sprites_3d is not None:
                    bg_frame = draw_3d_presenter(bg_frame, t, loud, w, h, sprites_3d, center_mode=center_mode)
                else:
                    bg_frame = draw_animated_presenter(bg_frame, t, loud, w, h, center_mode=center_mode)

            if args.channel:
                bg_frame = draw_branding_overlays(bg_frame, t, total_dur, args.channel, w, h)

            while cue_idx < len(cues) and cues[cue_idx][1] < t:
                cue_idx += 1
            active_txt = cues[cue_idx][2] if (cue_idx < len(cues) and cues[cue_idx][0] <= t <= cues[cue_idx][1]) else ""
            if active_txt != cached_cue_txt:
                cached_cue_txt = active_txt
                cached_cap_overlay = render_caption_overlay(active_txt, w, h, has_avatar=use_builtin_avatar, center_mode=center_mode)
            if cached_cap_overlay is not None:
                bg_frame.alpha_composite(cached_cap_overlay)

            frame_rgb = bg_frame.convert("RGB")
            if args.ticker:
                frame_rgb = draw_news_ticker(frame_rgb, t, args.ticker, w, h)
            d = ImageDraw.Draw(frame_rgb)
            bar_w = int(w * min(1.0, t / max(0.1, total_dur)))
            d.rectangle([0, h - 8, w, h], fill=(30, 41, 59))
            d.rectangle([0, h - 8, bar_w, h], fill=ACCENT)

            proc.stdin.write(frame_rgb.tobytes())
    finally:
        if presenter_proc is not None:
            try:
                presenter_proc.stdout.close()
            except Exception:
                pass
            if presenter_proc.poll() is None:
                presenter_proc.terminate()
            presenter_proc.wait()

    proc.stdin.close()
    ret = proc.wait()
    if ret != 0:
        raise RuntimeError(f"ffmpeg exited with code {ret}")
    print(f"Rendered {args.out} ({w}x{h}, {total_dur:.1f}s, center={center_mode}, avatar={args.avatar})")


if __name__ == "__main__":
    main()

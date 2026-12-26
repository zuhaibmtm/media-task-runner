"""Sarhoon's View-style 9:16 (1080x1920) vertical Tamil explainer Reel generator.

Renders cohesive, high-retention vertical Reels using a unified dark-navy blueprint
language (#0E2238), 4-color diagonal stripe wipe transitions (yellow/navy/cream/red),
a rounded dark-navy subtitle bar with diagonal red/white/navy top stripe, and 5
vertical templates:

1. ``reel_talking_head``: Full-screen vertical presenter hook/bridge cut.
2. ``reel_document_card``: Vertical official document card + line-by-line reveal + tilted yellow stamp.
3. ``reel_comparison_math``: Two stacked cream cards revealing math step-by-step with red/green pills.
4. ``reel_bar_compare``: Animated coral-red vs short green bar comparison chart + giant yellow callout.
5. ``reel_checklist``: Compact yellow-icon + cream pills with 2-4 word pure Tamil labels and red ``+``.
"""

from __future__ import annotations

import os
import re
import subprocess
import tempfile
from dataclasses import dataclass
from typing import List, Optional, Sequence, Tuple

import numpy as np
from PIL import Image, ImageDraw
from moviepy import AudioFileClip, CompositeVideoClip, ImageClip, VideoClip

from src.explainer_cards import (
    BlueprintTheme,
    SubtitleCue,
    _draw_shadow_round_rect,
    _draw_vector_icon,
    _fit_text_and_size,
    _highlight_ass_keywords,
    _load_looped_media,
    _load_symbol_font,
    clamp01,
    draw_shaped_text,
    ease_out_back,
    ease_out_cubic,
    render_animated_blueprint_bg,
    resolve_tamil_font,
)

REEL_THEME = BlueprintTheme(width=1080, height=1920, fps=24)

WIPE_COLORS = (
    (250, 204, 21, 255),   # Yellow
    (14, 34, 56, 255),     # Navy
    (253, 246, 227, 255),  # Cream
    (239, 68, 68, 255),    # Coral-Red
)


@dataclass(frozen=True)
class ReelMathCard:
    """Single stacked math card in ``reel_comparison_math``."""

    tag: str
    headline: str
    formula: str = ""
    pill_text: str = ""
    pill_color: Tuple[int, int, int, int] = (239, 68, 68, 255)
    icon: str = "pound"


@dataclass(frozen=True)
class ReelBarCompareData:
    """Data for ``reel_bar_compare`` (tall coral-red bar vs short green bar + big yellow callout)."""

    header: str
    left_label: str
    left_value_text: str
    left_ratio: float
    right_label: str
    right_value_text: str
    right_ratio: float
    impact_big: str
    impact_sub: str = ""


# ---------------------------------------------------------------------------
# Brand Badge, Presenter Overlay, Diagonal Wipe & Striped Subtitle Box
# ---------------------------------------------------------------------------


def _draw_channel_badge(canvas: Image.Image, label: str = "The One Techie Tamil") -> None:
    """Subtle top-left yellow-bar + navy channel badge."""
    x0, y0 = 64, 190
    d = ImageDraw.Draw(canvas)
    d.rectangle([x0, y0, x0 + 8, y0 + 48], fill=(250, 204, 21, 255))
    d.rounded_rectangle([x0 + 16, y0 + 2, x0 + 340, y0 + 46], radius=8, fill=(9, 23, 40, 210))
    f = _load_symbol_font(23)
    d.text((x0 + 30, y0 + 24), label, font=f, fill=(255, 255, 255, 235), anchor="lm")


def _attach_reel_presenter_cutout(
    base_clip: VideoClip,
    presenter_path: Optional[str],
    matte_path: Optional[str],
    pos: Tuple[int, int] = (640, 860),
    size: Tuple[int, int] = (420, 315),
    theme: BlueprintTheme = REEL_THEME,
) -> VideoClip:
    """Overlay transparent Cam 2 presenter cutout (or rounded cream-bordered PiP fallback)."""
    if not presenter_path or not os.path.exists(presenter_path):
        return base_clip
    cw, ch = size
    pres = _load_looped_media(presenter_path, base_clip.duration, (cw, ch))
    if matte_path and os.path.exists(matte_path):
        matte = _load_looped_media(matte_path, base_clip.duration, (cw, ch)).to_mask()
        layer = pres.with_mask(matte).with_position(pos)
        return CompositeVideoClip([base_clip, layer], size=(theme.width, theme.height)).with_duration(base_clip.duration)

    # Rounded cream-bordered PiP fallback when no matte exists
    frame = Image.new("RGBA", (cw + 20, ch + 20), (0, 0, 0, 0))
    _draw_shadow_round_rect(frame, [4, 4, cw + 16, ch + 16], radius=20, fill=(253, 246, 227, 255), shadow_blur=10)
    f_clip = ImageClip(np.array(frame), transparent=True).with_duration(base_clip.duration).with_position((pos[0] - 10, pos[1] - 10))
    mask_img = Image.new("L", (cw, ch), 0)
    ImageDraw.Draw(mask_img).rounded_rectangle([0, 0, cw, ch], radius=14, fill=255)
    p_clip = pres.with_mask(ImageClip(np.array(mask_img) / 255.0, is_mask=True).with_duration(base_clip.duration)).with_position(pos)
    return CompositeVideoClip([base_clip, f_clip, p_clip], size=(theme.width, theme.height)).with_duration(base_clip.duration)


def _render_reel_subtitle_box(
    cue: SubtitleCue,
    theme: BlueprintTheme = REEL_THEME,
    box_w: int = 860,
    box_h: int = 210,
    box_y: int = 1230,
) -> Image.Image:
    """Render Sarhoon-style rounded dark-navy subtitle card with diagonal red/white/navy top stripe."""
    full = Image.new("RGBA", (theme.width, theme.height), (0, 0, 0, 0))
    x0 = (theme.width - box_w) // 2
    y0 = box_y
    radius = 22

    _draw_shadow_round_rect(
        full, [x0, y0, x0 + box_w, y0 + box_h], radius=radius, fill=(9, 23, 40, 246), shadow_offset=(0, 10), shadow_blur=18, shadow_alpha=150
    )

    stripe = Image.new("RGBA", (box_w, box_h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stripe)
    sh, bw = 12, 22
    cols = [(239, 68, 68, 255), (255, 255, 255, 255), (14, 34, 56, 255)]
    for i, sx in enumerate(range(-sh * 2, box_w + sh * 2, bw)):
        sd.polygon([(sx, sh), (sx + bw, sh), (sx + bw + sh, 0), (sx + sh, 0)], fill=cols[i % 3])
    bmask = Image.new("L", (box_w, box_h), 0)
    ImageDraw.Draw(bmask).rounded_rectangle([0, 0, box_w, box_h], radius=radius, fill=255)
    stripe.putalpha(Image.composite(stripe.getchannel("A"), Image.new("L", (box_w, box_h), 0), bmask))
    full.alpha_composite(stripe, (x0, y0))
    ImageDraw.Draw(full).rounded_rectangle([x0, y0, x0 + box_w, y0 + box_h], radius=radius, outline=(255, 255, 255, 38), width=2)

    fpath = resolve_tamil_font(theme.font_path)
    font_dir = os.path.dirname(os.path.abspath(fpath)).replace("\\", "/")
    font_name = "Nirmala UI" if "Nirmala" in os.path.basename(fpath) else "Noto Sans Tamil"

    # Wrap cleanly into max 2 balanced lines; highlight keywords per line before joining with \N
    clean_text = " ".join(str(cue.text or "").split())
    words = clean_text.split()
    if len(clean_text) > 22 and len(words) >= 3:
        mid = len(words) // 2
        lines = [" ".join(words[:mid]), " ".join(words[mid:])]
    else:
        lines = [clean_text]
    ass_line = r"\N".join(_highlight_ass_keywords(ln, cue.keywords) for ln in lines if ln)
    center_y = y0 + box_h // 2 + 6
    font_size = 44 if len(clean_text) > 42 else 48

    with tempfile.TemporaryDirectory() as tmp:
        ass_path = os.path.join(tmp, "rsub.ass")
        in_png = os.path.join(tmp, "bg.png")
        out_png = os.path.join(tmp, "out.png")
        Image.new("RGB", (theme.width, theme.height), (9, 23, 40)).save(in_png)
        ass_content = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {theme.width}
PlayResY: {theme.height}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: RSub,{font_name},{font_size},&H00FFFFFF,&H00FFFFFF,&H00091728,&H00000000,-1,0,0,0,100,100,0,0,1,2,0,5,40,40,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:02.00,RSub,,0,0,0,,{{\\an5\\pos({theme.width // 2},{center_y})}}{ass_line}
"""
        with open(ass_path, "w", encoding="utf-8") as f:
            f.write(ass_content)
        ass_esc = ass_path.replace("\\", "/").replace(":", "\\:")
        fd_esc = font_dir.replace(":", "\\:")
        subprocess.run(
            ["ffmpeg", "-y", "-i", in_png, "-vf", f"ass='{ass_esc}':fontsdir='{fd_esc}'", "-frames:v", "1", out_png],
            check=True,
            stdout=subprocess.DEVNULL,
            stderr=subprocess.DEVNULL,
        )
        rendered = Image.open(out_png).convert("RGBA")
        crop = rendered.crop((x0 + 18, y0 + 20, x0 + box_w - 18, y0 + box_h - 14))
        full.paste(crop, (x0 + 18, y0 + 20))
    return full


def attach_reel_subtitles(
    clip: VideoClip,
    subtitles: Optional[Sequence[SubtitleCue]],
    theme: BlueprintTheme = REEL_THEME,
) -> VideoClip:
    """Composite Sarhoon-style rounded dark-navy subtitle boxes over a 9:16 Reel."""
    if not subtitles:
        return clip
    layers: List[VideoClip] = [clip]
    for cue in subtitles:
        dur = max(0.15, float(cue.end) - float(cue.start))
        img = np.array(_render_reel_subtitle_box(cue, theme))
        layers.append(ImageClip(img, transparent=True).with_start(float(cue.start)).with_duration(dur))
    return CompositeVideoClip(layers, size=(theme.width, theme.height)).with_duration(clip.duration)


def diagonal_wipe_transition(
    clip_a: VideoClip,
    clip_b: VideoClip,
    wipe_dur: float = 0.42,
    theme: BlueprintTheme = REEL_THEME,
) -> VideoClip:
    """Join two 9:16 clips with Sarhoon's signature 4-color diagonal stripe wipe."""
    w, h = theme.width, theme.height
    d_a = max(0.5, float(clip_a.duration))
    d_b = max(0.5, float(clip_b.duration))
    wd = min(wipe_dur, d_a * 0.4, d_b * 0.4)
    total = d_a + d_b - wd

    def make_frame(t: float) -> np.ndarray:
        if t < d_a - wd:
            return clip_a.get_frame(t)
        if t >= d_a:
            return clip_b.get_frame(min(d_b - 0.01, t - (d_a - wd)))

        p = clamp01((t - (d_a - wd)) / max(0.05, wd))
        base_arr = clip_a.get_frame(min(d_a - 0.01, t)) if p < 0.5 else clip_b.get_frame(min(d_b - 0.01, t - (d_a - wd)))
        frame = Image.fromarray(base_arr).convert("RGBA")
        ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        d = ImageDraw.Draw(ov)

        band_w = 240
        slant = 460
        span = w + slant + band_w * len(WIPE_COLORS) + 200
        lead_x = int(-band_w * len(WIPE_COLORS) - 100 + p * span)
        for idx, col in enumerate(WIPE_COLORS):
            bx = lead_x + idx * band_w
            pts = [(bx + slant, 0), (bx + slant + band_w + 4, 0), (bx + band_w + 4, h), (bx, h)]
            d.polygon(pts, fill=col)
        return np.array(Image.alpha_composite(frame, ov).convert("RGB"))

    return VideoClip(make_frame, duration=total).with_fps(theme.fps)


def chain_with_diagonal_wipes(
    clips: Sequence[VideoClip],
    wipe_dur: float = 0.42,
    theme: BlueprintTheme = REEL_THEME,
) -> VideoClip:
    """Chain a list of 9:16 scene clips using 4-color diagonal stripe wipes."""
    clips = list(clips)
    if not clips:
        raise ValueError("At least one scene clip is required.")
    out = clips[0]
    for nxt in clips[1:]:
        out = diagonal_wipe_transition(out, nxt, wipe_dur=wipe_dur, theme=theme)
    return out


# ---------------------------------------------------------------------------
# 5 Vertical 9:16 Sarhoon-Style Scene Templates
# ---------------------------------------------------------------------------


def reel_talking_head(
    presenter_path: str,
    duration: float,
    channel_label: str = "The One Techie Tamil",
    theme: BlueprintTheme = REEL_THEME,
) -> VideoClip:
    """Scene 1/5: Full-screen vertical talking-head cut (zoomed center crop of Cam 2)."""
    w, h = theme.width, theme.height
    scaled_w = int(round(h * 16.0 / 9.0))
    vid = _load_looped_media(presenter_path, duration, (scaled_w, h))
    # Bias crop slightly right because Cam 2 frames the host right-of-center
    x0 = min(scaled_w - w, max(0, (scaled_w - w) // 2 + int(scaled_w * 0.08)))
    cropped = vid.cropped(x1=x0, y1=0, x2=x0 + w, y2=h)

    badge = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _draw_channel_badge(badge, channel_label)
    b_clip = ImageClip(np.array(badge), transparent=True).with_duration(duration)
    return CompositeVideoClip([cropped, b_clip], size=(w, h)).with_duration(duration)


def reel_document_card(
    doc_title: str,
    doc_subtitle: str,
    fields: Sequence[Tuple[str, str]],
    stamp_text: str,
    duration: float,
    side_note: str = "",
    presenter_path: Optional[str] = None,
    matte_path: Optional[str] = None,
    theme: BlueprintTheme = REEL_THEME,
) -> VideoClip:
    """Scene 2: Vertical Certificate / Official Document card + line-by-line reveal + tilted yellow stamp."""
    w, h = theme.width, theme.height
    header_ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _draw_channel_badge(header_ov)

    has_host = bool(presenter_path and os.path.exists(presenter_path))
    x0, y0, x1, y1 = (56, 300, 670, 1080) if has_host else (100, 300, 980, 1080)
    _draw_shadow_round_rect(header_ov, [x0, y0, x1, y1], radius=22, fill=(250, 246, 235, 255))
    d = ImageDraw.Draw(header_ov)
    d.rounded_rectangle([x0 + 18, y0 + 18, x1 - 18, y1 - 18], radius=14, outline=(203, 213, 225, 255), width=3)

    t_txt, t_fs = _fit_text_and_size(doc_title, max_chars=28 if not has_host else 24, base_size=44 if not has_host else 40, min_size=26)
    draw_shaped_text(header_ov, ((x0 + x1) // 2, y0 + 82), t_txt, t_fs, (15, 23, 42, 255), theme.font_path, anchor="mm")
    if doc_subtitle:
        st_txt, st_fs = _fit_text_and_size(doc_subtitle, max_chars=30 if not has_host else 26, base_size=34 if not has_host else 32, min_size=22)
        draw_shaped_text(header_ov, ((x0 + x1) // 2, y0 + 150), st_txt, st_fs, (220, 38, 38, 255), theme.font_path, anchor="mm")
    if side_note:
        if has_host:
            sn_lines = [ln.strip() for ln in str(side_note).splitlines() if ln.strip()][:2]
            for s_idx, sn_line in enumerate(sn_lines):
                sn_txt, sn_fs = _fit_text_and_size(sn_line, max_chars=16, base_size=30, min_size=22)
                draw_shaped_text(header_ov, (705, 420 + s_idx * 42), sn_txt, sn_fs, (255, 255, 255, 255), theme.font_path, anchor="lt")
        else:
            sn_flat = " ".join(str(side_note).split())
            sn_txt, sn_fs = _fit_text_and_size(sn_flat, max_chars=28, base_size=28, min_size=20)
            draw_shaped_text(header_ov, ((x0 + x1) // 2, y0 - 44), sn_txt, sn_fs, (179, 245, 253, 255), theme.font_path, anchor="mm")

    row_sprites: List[Tuple[Image.Image, int, float]] = []
    ry = y0 + 235
    step_t = max(0.35, (duration - 1.2) / max(1, len(fields[:4])))
    for idx, (lbl, val) in enumerate(fields[:4]):
        sp = Image.new("RGBA", (x1 - x0 - 80, 110), (0, 0, 0, 0))
        combined = f"{lbl}: {val}" if val else lbl
        l_txt, l_fs = _fit_text_and_size(combined, max_chars=38 if not has_host else 30, base_size=32 if not has_host else 28, min_size=20)
        draw_shaped_text(sp, (0, 32), l_txt, l_fs, (15, 23, 42, 255), theme.font_path, anchor="lm")
        ImageDraw.Draw(sp).line([(0, 82), (sp.width, 82)], fill=(203, 213, 225, 255), width=2)
        row_sprites.append((sp, ry, round(0.25 + idx * step_t, 2)))
        ry += 112

    sw, sh = 320, 130
    st_img = Image.new("RGBA", (sw, sh), (0, 0, 0, 0))
    sd = ImageDraw.Draw(st_img)
    sd.rounded_rectangle([4, 4, sw - 4, sh - 4], radius=18, fill=theme.yellow_accent, outline=(14, 34, 56, 255), width=7)
    sm_txt, sm_fs = _fit_text_and_size(stamp_text, max_chars=14, base_size=44, min_size=28)
    draw_shaped_text(st_img, (sw // 2, sh // 2), sm_txt, sm_fs, (14, 34, 56, 255), theme.font_path, anchor="mm")
    rot_stamp = st_img.rotate(8, resample=Image.Resampling.BICUBIC, expand=True)
    stamp_t = min(max(0.8, duration - 1.1), duration * 0.52)
    stamp_x_base = (x0 + 140) if has_host else (x0 + ((x1 - x0) - rot_stamp.width) // 2)

    def make_frame(t: float) -> np.ndarray:
        frame = render_animated_blueprint_bg(t, theme, header_ov)
        for sp, row_y, rt in row_sprites:
            if t >= rt:
                p = clamp01((t - rt) / 0.25)
                frame.alpha_composite(sp, (x0 + 40 + int((1.0 - ease_out_cubic(p)) * 20), row_y))
        if t >= stamp_t:
            p = clamp01((t - stamp_t) / 0.28)
            sc = 1.65 - 0.65 * ease_out_back(p)
            rw, rh = max(1, int(rot_stamp.width * sc)), max(1, int(rot_stamp.height * sc))
            rs = rot_stamp.resize((rw, rh), Image.Resampling.BILINEAR) if p < 1.0 else rot_stamp
            frame.alpha_composite(rs, (stamp_x_base + (rot_stamp.width - rw) // 2, y1 - 210 + (rot_stamp.height - rh) // 2))
        return np.array(frame.convert("RGB"))

    clip = VideoClip(make_frame, duration=duration).with_fps(theme.fps)
    return _attach_reel_presenter_cutout(clip, presenter_path, matte_path, pos=(650, 790), size=(410, 310), theme=theme)


def reel_comparison_math(
    card_top: ReelMathCard,
    card_bottom: ReelMathCard,
    duration: float,
    presenter_path: Optional[str] = None,
    matte_path: Optional[str] = None,
    theme: BlueprintTheme = REEL_THEME,
) -> VideoClip:
    """Scene 3: Two stacked vertical cream math cards with sequential step + red/green pill reveals."""
    w, h = theme.width, theme.height
    header_ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _draw_channel_badge(header_ov)

    def _build_card_layers(mc: ReelMathCard) -> Tuple[Image.Image, Image.Image, Image.Image]:
        cw, ch = 950, 370
        base = Image.new("RGBA", (cw + 24, ch + 24), (0, 0, 0, 0))
        _draw_shadow_round_rect(base, [12, 12, 12 + cw, 12 + ch], radius=24, fill=theme.cream_card)
        d = ImageDraw.Draw(base)
        d.rounded_rectangle([38, 36, 410, 92], radius=12, fill=(30, 58, 95, 255))
        t_txt, t_fs = _fit_text_and_size(mc.tag, max_chars=20, base_size=28, min_size=20)
        draw_shaped_text(base, (224, 64), t_txt, t_fs, (255, 255, 255, 255), theme.font_path, anchor="mm")
        d.ellipse([48, 136, 178, 266], fill=theme.yellow_accent)
        _draw_vector_icon(d, mc.icon, 113, 201, 52, color=theme.bg_color)

        math_sp = Image.new("RGBA", (cw + 24, ch + 24), (0, 0, 0, 0))
        h_txt, h_fs = _fit_text_and_size(mc.headline, max_chars=18, base_size=50, min_size=32)
        draw_shaped_text(math_sp, (216, 178), h_txt, h_fs, (15, 23, 42, 255), theme.font_path, anchor="lm")
        if mc.formula:
            f_txt, f_fs = _fit_text_and_size(mc.formula, max_chars=24, base_size=34, min_size=24)
            draw_shaped_text(math_sp, (216, 246), f_txt, f_fs, (71, 85, 105, 255), theme.font_path, anchor="lm")

        pill_sp = Image.new("RGBA", (cw + 24, ch + 24), (0, 0, 0, 0))
        if mc.pill_text:
            ImageDraw.Draw(pill_sp).rounded_rectangle([610, 224, cw - 14, 304], radius=18, fill=mc.pill_color)
            p_txt, p_fs = _fit_text_and_size(mc.pill_text, max_chars=16, base_size=34, min_size=22)
            draw_shaped_text(pill_sp, (610 + (cw - 624) // 2, 264), p_txt, p_fs, (255, 255, 255, 255), theme.font_path, anchor="mm")
        return base, math_sp, pill_sp

    top_b, top_m, top_p = _build_card_layers(card_top)
    bot_b, bot_m, bot_p = _build_card_layers(card_bottom)
    half = duration * 0.48

    def make_frame(t: float) -> np.ndarray:
        frame = render_animated_blueprint_bg(t, theme, header_ov)
        p1 = clamp01(t / 0.35)
        frame.alpha_composite(top_b, (53, 305 + int((1.0 - ease_out_cubic(p1)) * 30)))
        if t >= 0.30:
            frame.alpha_composite(top_m, (53, 305))
        if t >= half * 0.55:
            frame.alpha_composite(top_p, (53, 305))
        if t >= half:
            p2 = clamp01((t - half) / 0.35)
            by = 715 + int((1.0 - ease_out_cubic(p2)) * 45)
            frame.alpha_composite(bot_b, (53, by))
            if t >= half + 0.30:
                frame.alpha_composite(bot_m, (53, by))
            if t >= half + (duration - half) * 0.52:
                frame.alpha_composite(bot_p, (53, by))
        return np.array(frame.convert("RGB"))

    return VideoClip(make_frame, duration=duration).with_fps(theme.fps)


def reel_bar_compare(
    data: ReelBarCompareData,
    duration: float,
    presenter_path: Optional[str] = None,
    matte_path: Optional[str] = None,
    theme: BlueprintTheme = REEL_THEME,
) -> VideoClip:
    """Scene 4: Tall coral-red vs short green bar comparison chart + giant yellow multiplier callout."""
    w, h = theme.width, theme.height
    header_ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _draw_channel_badge(header_ov)
    ht, hfs = _fit_text_and_size(data.header, max_chars=28, base_size=48, min_size=32)
    draw_shaped_text(header_ov, (w // 2, 340), ht, hfs, (255, 255, 255, 255), theme.font_path, anchor="mm")

    has_host = bool(presenter_path and os.path.exists(presenter_path))
    base_y = 1040
    max_bar_h = 470
    if has_host:
        lx0, lx1, rx0, rx1, lcx, rcx, base_line = 120, 310, 380, 570, 215, 475, (88, 610)
        ix, iy, isy = 815, 595, 695
    else:
        lx0, lx1, rx0, rx1, lcx, rcx, base_line = 140, 330, 410, 600, 235, 505, (110, 640)
        ix, iy, isy = 835, 680, 780

    ImageDraw.Draw(header_ov).line([(base_line[0], base_y), (base_line[1], base_y)], fill=(255, 255, 255, 210), width=4)
    ll, lfs = _fit_text_and_size(data.left_label, max_chars=14, base_size=30, min_size=22)
    rl, rfs = _fit_text_and_size(data.right_label, max_chars=14, base_size=30, min_size=22)
    draw_shaped_text(header_ov, (lcx, base_y + 44), ll, lfs, (255, 255, 255, 255), theme.font_path, anchor="mm")
    draw_shaped_text(header_ov, (rcx, base_y + 44), rl, rfs, (255, 255, 255, 255), theme.font_path, anchor="mm")

    lv_sp = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    draw_shaped_text(lv_sp, (lcx, base_y - int(max_bar_h * clamp01(data.left_ratio)) - 42), data.left_value_text, 44, (255, 255, 255, 255), theme.font_path, anchor="mm")
    draw_shaped_text(lv_sp, (rcx, base_y - max(24, int(max_bar_h * clamp01(data.right_ratio))) - 36), data.right_value_text, 34, (203, 213, 225, 255), theme.font_path, anchor="mm")

    impact_sp = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ib_txt, ib_fs = _fit_text_and_size(data.impact_big, max_chars=10, base_size=96 if not has_host else 92, min_size=52)
    draw_shaped_text(impact_sp, (ix, iy), ib_txt, ib_fs, theme.yellow_accent, theme.font_path, anchor="mm")
    if data.impact_sub:
        is_txt, is_fs = _fit_text_and_size(data.impact_sub, max_chars=14, base_size=46 if not has_host else 44, min_size=26)
        draw_shaped_text(impact_sp, (ix, isy), is_txt, is_fs, theme.yellow_accent, theme.font_path, anchor="mm")

    def make_frame(t: float) -> np.ndarray:
        frame = render_animated_blueprint_bg(t, theme, header_ov)
        p = ease_out_cubic(clamp01((t - 0.15) / 0.80))
        lh = max(12, int(max_bar_h * clamp01(data.left_ratio) * p))
        rh = max(10, int(max_bar_h * clamp01(data.right_ratio) * p))
        d = ImageDraw.Draw(frame)
        d.rounded_rectangle([lx0, base_y - lh, lx1, base_y], radius=12, fill=(239, 68, 68, 255))
        d.rounded_rectangle([rx0, base_y - rh, rx1, base_y], radius=8, fill=(22, 163, 74, 255))
        if p > 0.80:
            frame.alpha_composite(lv_sp)
        if t >= min(0.95, duration * 0.45):
            frame.alpha_composite(impact_sp)
        return np.array(frame.convert("RGB"))

    clip = VideoClip(make_frame, duration=duration).with_fps(theme.fps)
    return _attach_reel_presenter_cutout(clip, presenter_path, matte_path, pos=(640, 810), size=(420, 315), theme=theme)


def reel_checklist(
    title: str,
    items: Sequence[Tuple[str, str]],
    duration: float,
    presenter_path: Optional[str] = None,
    matte_path: Optional[str] = None,
    theme: BlueprintTheme = REEL_THEME,
) -> VideoClip:
    """Scene 5: Compact Sarhoon-style checklist pills (yellow icon block + cream body + red '+')."""
    w, h = theme.width, theme.height
    header_ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    _draw_channel_badge(header_ov)
    tt, tfs = _fit_text_and_size(title, max_chars=28, base_size=46, min_size=30)
    draw_shaped_text(header_ov, (w // 2, 345), tt, tfs, theme.yellow_accent, theme.font_path, anchor="mm")

    has_host = bool(presenter_path and os.path.exists(presenter_path))
    pw, ph = (620, 118) if has_host else (900, 126)
    base_x = 54 if has_host else (w - (pw + 20)) // 2
    max_lbl_chars = 20 if has_host else 30

    pill_sprites: List[Tuple[Image.Image, float]] = []
    step_t = max(0.35, (duration - 0.75) / max(1, len(items[:4])))
    for idx, (icon_kind, label) in enumerate(items[:4]):
        sp = Image.new("RGBA", (pw + 20, ph + 20), (0, 0, 0, 0))
        _draw_shadow_round_rect(sp, [10, 10, 10 + pw, 10 + ph], radius=22, fill=theme.cream_card, shadow_blur=10)
        d = ImageDraw.Draw(sp)
        d.rounded_rectangle([10, 10, 126, 10 + ph], radius=22, fill=theme.yellow_accent)
        d.rectangle([102, 10, 126, 10 + ph], fill=theme.yellow_accent)
        _draw_vector_icon(d, icon_kind, 68, 10 + ph // 2, 36, color=theme.bg_color)
        lt, lfs = _fit_text_and_size(label, max_chars=max_lbl_chars, base_size=40 if not has_host else 36, min_size=24)
        draw_shaped_text(sp, (158, 10 + ph // 2), lt, lfs, (15, 23, 42, 255), theme.font_path, anchor="lm")
        draw_shaped_text(sp, (pw - 24, 10 + ph // 2), "+", 48, (239, 68, 68, 255), theme.font_path, anchor="mm")
        pill_sprites.append((sp, round(0.20 + idx * step_t, 2)))

    def make_frame(t: float) -> np.ndarray:
        frame = render_animated_blueprint_bg(t, theme, header_ov)
        for idx, (sp, rt) in enumerate(pill_sprites):
            if t < rt:
                continue
            p = clamp01((t - rt) / 0.30)
            x_off = int((1.0 - ease_out_cubic(p)) * -42)
            frame.alpha_composite(sp, (base_x + x_off, 435 + idx * (ph + 30)))
        return np.array(frame.convert("RGB"))

    clip = VideoClip(make_frame, duration=duration).with_fps(theme.fps)
    return _attach_reel_presenter_cutout(clip, presenter_path, matte_path, pos=(650, 810), size=(410, 310), theme=theme)


# ---------------------------------------------------------------------------
# Full Reel Assembly & Pipeline Payload Adapter
# ---------------------------------------------------------------------------


def build_sarhoon_style_reel_mp4(
    out_mp4: str,
    audio_path: str,
    scenes: Sequence[VideoClip],
    subtitles: Optional[Sequence[SubtitleCue]] = None,
    theme: BlueprintTheme = REEL_THEME,
) -> float:
    """Assemble Sarhoon-style 9:16 scenes with diagonal wipes, striped subtitle box, and audio."""
    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    chained = chain_with_diagonal_wipes(scenes, wipe_dur=0.42, theme=theme)
    with_subs = attach_reel_subtitles(chained, subtitles, theme=theme)

    audio = None
    final = with_subs
    if audio_path and os.path.exists(audio_path):
        audio = AudioFileClip(audio_path)
        target_dur = min(with_subs.duration, audio.duration + 0.25)
        final = with_subs.subclipped(0, target_dur).with_audio(audio.subclipped(0, min(audio.duration, target_dur)))

    final.write_videofile(
        out_mp4,
        fps=theme.fps,
        codec="libx264",
        audio_codec="aac" if audio else None,
        audio=bool(audio),
        preset="veryfast",
        ffmpeg_params=["-pix_fmt", "yuv420p"],
        logger=None,
    )
    dur = float(final.duration)
    final.close()
    if audio:
        audio.close()
    return dur


def _auto_highlight_keywords(words: Sequence[str]) -> Tuple[str, ...]:
    """Select numeric, currency, percentage, or key English tokens for yellow highlights."""
    hits: List[str] = []
    for w in words:
        tok = w.strip(".,!?()[]{}\"'")
        if not tok:
            continue
        if any(ch.isdigit() for ch in tok) or any(sym in tok for sym in ("£", "$", "€", "₹", "%")):
            hits.append(tok)
        elif re.match(r"^[A-Za-z][A-Za-z0-9\-]{2,}$", tok) and tok.lower() not in {"the", "and", "for", "with", "that", "this", "from"}:
            hits.append(tok)
    return tuple(dict.fromkeys(hits))[:3]


def _build_subtitle_cues(
    reel_script: str,
    aligned_words: Optional[Sequence[Tuple[float, float, str]]],
    total_dur: float,
) -> List[SubtitleCue]:
    """Group aligned words (or evenly split script words) into 3-6 word ``SubtitleCue`` blocks."""
    cues: List[SubtitleCue] = []
    if aligned_words:
        group: List[Tuple[float, float, str]] = []
        for st, et, w in aligned_words:
            ws = str(w or "").strip()
            if not ws:
                continue
            group.append((float(st), float(et), ws))
            is_end = ws.endswith((".", "!", "?", "।"))
            if len(group) >= 5 or (len(group) >= 3 and is_end):
                txt = " ".join(x[2] for x in group)
                kws = _auto_highlight_keywords([x[2] for x in group])
                cues.append(SubtitleCue(text=txt, start=group[0][0], end=max(group[0][0] + 0.35, group[-1][1]), keywords=kws))
                group = []
        if group:
            txt = " ".join(x[2] for x in group)
            kws = _auto_highlight_keywords([x[2] for x in group])
            cues.append(SubtitleCue(text=txt, start=group[0][0], end=min(total_dur, max(group[0][0] + 0.35, group[-1][1])), keywords=kws))
        return cues

    words = [w for w in str(reel_script or "").split() if w.strip()]
    if not words:
        return []
    groups = [words[i : i + 5] for i in range(0, len(words), 5)]
    step = max(0.5, total_dur / max(1, len(groups)))
    t = 0.0
    for grp in groups:
        end_t = min(total_dur, t + step)
        cues.append(SubtitleCue(text=" ".join(grp), start=t, end=end_t, keywords=_auto_highlight_keywords(grp)))
        t = end_t
    return cues


def _short_tamil_label(text: str, max_words: int = 4, max_chars: int = 22) -> str:
    """Keep card labels concise (2-4 words) for clean Sarhoon-style readability."""
    clean = " ".join(str(text or "").split()).strip(" .,-:;")
    if not clean:
        return ""
    words = clean.split()[:max_words]
    joined = " ".join(words)
    if len(joined) > max_chars:
        joined = joined[: max_chars - 1].rsplit(" ", 1)[0].strip() or joined[: max_chars - 1]
    return joined


def build_sarhoon_reel_from_payload(
    out_mp4: str,
    audio_path: str,
    total_dur: float,
    reel_script: str,
    aligned_words: Optional[Sequence[Tuple[float, float, str]]],
    meta_payload: Optional[dict],
    presenter_path: str,
    matte_path: Optional[str] = None,
    hook_video_path: Optional[str] = None,
    theme: BlueprintTheme = REEL_THEME,
) -> float:
    """Build a complete 5-scene Sarhoon-style 9:16 Reel MP4 from pipeline metadata."""
    meta = meta_payload or {}
    cards = [c for c in (meta.get("explainer_cards") or []) if isinstance(c, dict)]
    wipe_dur = 0.42
    n_scenes = 5
    raw_total = max(8.0, float(total_dur)) + (n_scenes - 1) * wipe_dur

    # Balanced 5-scene pacing: Hook -> Document -> Math -> Bar/Checklist -> Closing CTA
    d_hook = round(raw_total * 0.16, 2)
    d_doc = round(raw_total * 0.22, 2)
    d_math = round(raw_total * 0.26, 2)
    d_feat = round(raw_total * 0.22, 2)
    d_cta = round(max(1.8, raw_total - (d_hook + d_doc + d_math + d_feat)), 2)

    hook_src = hook_video_path if (hook_video_path and os.path.exists(hook_video_path)) else presenter_path
    s1 = reel_talking_head(hook_src, duration=d_hook, theme=theme)

    # Scene 2: Document Card
    doc_card = next((c for c in cards if str(c.get("kind", "")).lower() == "document"), None) or (cards[0] if cards else None)
    if doc_card and doc_card.get("fields"):
        doc_fields = [
            (_short_tamil_label(str(f.get("label") or ""), 3, 18), _short_tamil_label(str(f.get("value") or ""), 4, 22))
            for f in doc_card["fields"][:4]
            if isinstance(f, dict)
        ]
        doc_title = _short_tamil_label(str(doc_card.get("title") or "முக்கிய அறிவிப்பு"), 4, 24)
        doc_sub = _short_tamil_label(str(doc_card.get("subtext") or "புதிய விதி"), 3, 22)
        stamp_txt = str(doc_card.get("stamp") or "முக்கியம்!")
    else:
        raw_title = str(meta.get("thumbnail_left_text") or meta.get("title") or "முக்கிய அறிவிப்பு").split("|")[0].strip()
        raw_hook = str(meta.get("thumbnail_tamil_hook") or "புதிய தகவல்").strip()
        callouts = [str(x).strip() for x in (meta.get("fact_callouts") or []) if str(x).strip()]
        doc_title = _short_tamil_label(raw_title, 4, 24) or "முக்கிய அறிவிப்பு"
        doc_sub = _short_tamil_label(raw_hook, 4, 24) or "புதிய விதி"
        doc_fields = [
            ("தலைப்பு", doc_title),
            ("முக்கிய தகவல்", _short_tamil_label(callouts[0], 4, 22) if callouts else "அதிகாரப்பூர்வ தகவல்"),
            ("நிலை", "நடைமுறை மாற்றம்"),
        ]
        stamp_txt = _short_tamil_label(str(meta.get("thumbnail_right_text") or "முக்கியம்!"), 2, 14) or "முக்கியம்!"
    s2 = reel_document_card(doc_title, doc_sub, doc_fields, stamp_txt, duration=d_doc, presenter_path=None, matte_path=None, theme=theme)

    # Scene 3: Comparison Math Card
    comp_card = next((c for c in cards if str(c.get("kind", "")).lower() == "comparison"), None)
    if comp_card and comp_card.get("left_value") and comp_card.get("right_value"):
        top_mc = ReelMathCard(
            tag=_short_tamil_label(str(comp_card.get("left_badge") or "பழைய நிலை"), 3, 18),
            headline=str(comp_card.get("left_value")),
            formula=_short_tamil_label(str(comp_card.get("title") or ""), 4, 24),
            pill_text=str(comp_card.get("left_value")),
            pill_color=(239, 68, 68, 255),
            icon="pound",
        )
        bot_mc = ReelMathCard(
            tag=_short_tamil_label(str(comp_card.get("right_badge") or "புதிய நிலை"), 3, 18),
            headline=str(comp_card.get("right_value")),
            formula=_short_tamil_label(str(comp_card.get("delta") or "புதிய மாற்றம்"), 3, 22),
            pill_text=str(comp_card.get("delta") or comp_card.get("right_value")),
            pill_color=(22, 163, 74, 255),
            icon="check",
        )
    else:
        nums = re.findall(r"[£$€₹]\s*\d[\d,\.]*[BKM]?|\b\d[\d,\.]*%", f"{reel_script} {' '.join(map(str, meta.get('fact_callouts') or []))}")
        v1 = nums[0] if len(nums) >= 1 else "முன்பு"
        v2 = nums[1] if len(nums) >= 2 else "இப்போது"
        top_mc = ReelMathCard(tag="பழைய நிலை", headline=v1, formula="முந்தைய கணக்கு", pill_text=v1, pill_color=(239, 68, 68, 255), icon="alert")
        bot_mc = ReelMathCard(tag="புதிய நிலை", headline=v2, formula="புதிய மாற்றம்", pill_text=v2, pill_color=(22, 163, 74, 255), icon="check")
    s3 = reel_comparison_math(top_mc, bot_mc, duration=d_math, presenter_path=None, matte_path=None, theme=theme)

    # Scene 4: Bar Compare (if stat_counter present) or Checklist (concise 2-4 word Tamil labels)
    stat_card = next((c for c in cards if str(c.get("kind", "")).lower() == "stat_counter"), None)
    ck_card = next((c for c in cards if str(c.get("kind", "")).lower() == "checklist"), None)
    if stat_card and not ck_card:
        bar_val = f"{stat_card.get('prefix', '')}{stat_card.get('target_value', '')}{stat_card.get('suffix', '')}"
        bdata = ReelBarCompareData(
            header=_short_tamil_label(str(stat_card.get("title") or "முக்கிய ஒப்பீடு"), 4, 24),
            left_label="அதிகம்",
            left_value_text=bar_val or "முக்கியம்",
            left_ratio=0.90,
            right_label="குறைவு",
            right_value_text="மாற்றம்",
            right_ratio=0.22,
            impact_big=str(stat_card.get("delta") or bar_val or "NEW")[:10],
            impact_sub="மாற்றம்",
        )
        s4 = reel_bar_compare(bdata, duration=d_feat, presenter_path=None, matte_path=None, theme=theme)
    else:
        icons = ("doc", "pound", "clock", "shield")
        if ck_card and ck_card.get("items"):
            ck_title = _short_tamil_label(str(ck_card.get("title") or "முக்கியப் புள்ளிகள்"), 4, 24)
            ck_items = [(icons[i % len(icons)], _short_tamil_label(str(p), 3, 18)) for i, p in enumerate(ck_card["items"][:4]) if str(p).strip()]
        else:
            ck_title = "முக்கியப் புள்ளிகள்"
            callouts = [_short_tamil_label(str(c), 3, 18) for c in (meta.get("fact_callouts") or []) if str(c).strip()][:4]
            if callouts:
                ck_items = [(icons[i % len(icons)], c) for i, c in enumerate(callouts)]
            else:
                ck_items = [("doc", "புதிய விதி"), ("pound", "செலவு மாற்றம்"), ("clock", "நேரக் கணக்கு"), ("shield", "பாதுகாப்பு")]
        s4 = reel_checklist(ck_title, ck_items, duration=d_feat, presenter_path=None, matte_path=None, theme=theme)

    # Scene 5: Closing CTA Talking Head
    s5 = reel_talking_head(presenter_path, duration=d_cta, theme=theme)

    subtitles = _build_subtitle_cues(reel_script, aligned_words, float(total_dur))
    return build_sarhoon_style_reel_mp4(out_mp4, audio_path, [s1, s2, s3, s4, s5], subtitles=subtitles, theme=theme)

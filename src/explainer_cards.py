"""Modular Pillow + MoviePy motion-graphics generator for Tamil/Tanglish explainer scenes.

Provides 4 reusable animated scene templates driven by ``faster-whisper`` timestamps on a
dark navy blueprint grid background (``#0E2238`` with subtle ``40px`` grid lines at ``15%``
opacity):

1. ``checklist_stack``: Yellow/cream rounded pills with left icon + right ``+`` badge.
2. ``comparison_cards``: Two stacked cream cards with side-by-side math and red/green badges.
3. ``document_stamp``: Official document card revealing fields line by line + tilted stamp pop.
4. ``stamp_pip``: Overlays a MuseTalk presenter clip inside a tilted serrated postage-stamp
   border with a soft drop shadow.

Tamil text is shaped via Pillow ``RAQM`` when available, or via FFmpeg ``libass``/``libharfbuzz``
so Tamil vowel signs always render cleanly on both Windows and Linux.
"""

from __future__ import annotations

import functools
import os
import subprocess
import tempfile
from dataclasses import dataclass, field
from typing import Iterable, List, Optional, Sequence, Tuple, Union

import numpy as np
from PIL import Image, ImageDraw, ImageFilter, ImageFont, features
from moviepy import CompositeVideoClip, ImageClip, VideoClip, VideoFileClip

ROOT_DIR = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))


@dataclass(frozen=True)
class BlueprintTheme:
    """Visual configuration for the dark-navy blueprint grid and card palette."""

    width: int = 1920
    height: int = 1080
    fps: int = 30
    bg_color: Tuple[int, int, int] = (14, 34, 56)          # #0E2238
    grid_step: int = 40
    grid_opacity: float = 0.15
    font_path: Optional[str] = None
    navy_bar_color: Tuple[int, int, int, int] = (9, 23, 40, 245)
    cream_card: Tuple[int, int, int, int] = (255, 249, 232, 255)
    cream_pill: Tuple[int, int, int, int] = (254, 243, 199, 255)
    yellow_accent: Tuple[int, int, int, int] = (250, 204, 21, 255)
    red_badge: Tuple[int, int, int, int] = (220, 38, 38, 255)
    green_badge: Tuple[int, int, int, int] = (22, 163, 74, 255)


@dataclass(frozen=True)
class WhisperWord:
    """Normalized word-level timestamp from ``faster-whisper``."""

    word: str
    start: float
    end: float


@dataclass(frozen=True)
class ChecklistItem:
    """Single item in ``checklist_stack``."""

    text: str
    icon: str = "check"  # check | clock | shield | pound | doc | alert | star
    trigger: Optional[str] = None
    time: Optional[float] = None


@dataclass(frozen=True)
class ComparisonCardData:
    """Single comparison row card in ``comparison_cards``."""

    title: str
    left_badge: str
    left_value: str
    right_badge: str
    right_value: str
    delta_badge: str = ""
    trigger: Optional[str] = None
    time: Optional[float] = None


@dataclass(frozen=True)
class DocumentField:
    """Single ``label: value`` line in ``document_stamp``."""

    label: str
    value: str
    trigger: Optional[str] = None
    time: Optional[float] = None


@dataclass(frozen=True)
class SubtitleCue:
    """Timed subtitle phrase with optional yellow keyword highlights."""

    text: str
    start: float
    end: float
    keywords: Sequence[str] = field(default_factory=tuple)


# ---------------------------------------------------------------------------
# Easing & Font Helpers
# ---------------------------------------------------------------------------


def clamp01(val: float) -> float:
    return max(0.0, min(1.0, float(val)))


def ease_out_cubic(t: float) -> float:
    u = 1.0 - clamp01(t)
    return 1.0 - u * u * u


def ease_out_back(t: float, overshoot: float = 1.70158) -> float:
    u = clamp01(t) - 1.0
    return 1.0 + (overshoot + 1.0) * (u ** 3) + overshoot * (u ** 2)


def resolve_tamil_font(explicit_path: Optional[str] = None) -> str:
    """Locate ``NirmalaB.ttf`` (or fallback Tamil UI bold font)."""
    candidates = []
    if explicit_path:
        candidates.append(explicit_path)
    candidates.extend([
        os.path.join(ROOT_DIR, "pipeline", "assets", "fonts", "NirmalaB.ttf"),
        r"C:\Windows\Fonts\NirmalaB.ttf",
        r"C:\Windows\Fonts\Nirmala.ttf",
        os.path.join(ROOT_DIR, "pipeline", "assets", "fonts", "NotoSansTamil-Bold.ttf"),
        "/usr/share/fonts/truetype/noto/NotoSansTamil-Bold.ttf",
        "/usr/share/fonts/truetype/noto/NotoSansTamilUI-Bold.ttf",
    ])
    for path in candidates:
        if path and os.path.exists(path):
            return path
    raise FileNotFoundError(
        "Tamil font not found. Ensure pipeline/assets/fonts/NirmalaB.ttf exists."
    )


@functools.lru_cache(maxsize=32)
def _load_pil_font(font_path: str, size: int) -> ImageFont.FreeTypeFont:
    try:
        return ImageFont.truetype(font_path, size)
    except Exception:
        return ImageFont.load_default()


def _load_symbol_font(size: int) -> ImageFont.FreeTypeFont:
    for p in (r"C:\Windows\Fonts\segoeuib.ttf", r"C:\Windows\Fonts\arialbd.ttf",
              "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf"):
        if os.path.exists(p):
            return ImageFont.truetype(p, size)
    return ImageFont.load_default()


# ---------------------------------------------------------------------------
# Blueprint Background & Vector Drawing Helpers
# ---------------------------------------------------------------------------


@functools.lru_cache(maxsize=8)
def _cached_blueprint_bg(
    width: int,
    height: int,
    bg_color: Tuple[int, int, int],
    grid_step: int,
    grid_opacity: float,
) -> Image.Image:
    base = Image.new("RGBA", (width, height), (*bg_color, 255))
    grid = Image.new("RGBA", (width, height), (0, 0, 0, 0))
    draw = ImageDraw.Draw(grid)
    line_col = (255, 255, 255, int(round(255 * clamp01(grid_opacity))))
    for x in range(0, width, grid_step):
        draw.line([(x, 0), (x, height)], fill=line_col, width=1)
    for y in range(0, height, grid_step):
        draw.line([(0, y), (width, y)], fill=line_col, width=1)
    return Image.alpha_composite(base, grid)


def build_blueprint_background(theme: BlueprintTheme = BlueprintTheme()) -> Image.Image:
    """Return a copy of the cached ``#0E2238`` 40px-grid blueprint background."""
    return _cached_blueprint_bg(
        theme.width, theme.height, theme.bg_color, theme.grid_step, theme.grid_opacity
    ).copy()


def _draw_shadow_round_rect(
    canvas: Image.Image,
    box: Sequence[int],
    radius: int,
    fill: Tuple[int, int, int, int],
    shadow_offset: Tuple[int, int] = (0, 10),
    shadow_blur: int = 16,
    shadow_alpha: int = 110,
) -> None:
    x0, y0, x1, y1 = [int(v) for v in box]
    sh = Image.new("RGBA", canvas.size, (0, 0, 0, 0))
    sd = ImageDraw.Draw(sh)
    sd.rounded_rectangle(
        [x0 + shadow_offset[0], y0 + shadow_offset[1], x1 + shadow_offset[0], y1 + shadow_offset[1]],
        radius=radius,
        fill=(0, 0, 0, shadow_alpha),
    )
    sh = sh.filter(ImageFilter.GaussianBlur(shadow_blur))
    canvas.alpha_composite(sh)
    ImageDraw.Draw(canvas).rounded_rectangle([x0, y0, x1, y1], radius=radius, fill=fill)


def _draw_vector_icon(
    draw: ImageDraw.ImageDraw,
    kind: str,
    cx: int,
    cy: int,
    r: int,
    color: Tuple[int, int, int] = (14, 34, 56),
) -> None:
    k = (kind or "check").lower()
    if k == "clock":
        draw.ellipse([cx - r * 0.55, cy - r * 0.55, cx + r * 0.55, cy + r * 0.55], outline=color, width=5)
        draw.line([(cx, cy), (cx, cy - r * 0.32)], fill=color, width=5)
        draw.line([(cx, cy), (cx + r * 0.25, cy + r * 0.12)], fill=color, width=5)
    elif k == "shield":
        pts = [
            (cx, cy - r * 0.55),
            (cx + r * 0.48, cy - r * 0.32),
            (cx + r * 0.38, cy + r * 0.22),
            (cx, cy + r * 0.58),
            (cx - r * 0.38, cy + r * 0.22),
            (cx - r * 0.48, cy - r * 0.32),
        ]
        draw.polygon(pts, outline=color, width=5)
    elif k == "pound":
        draw.text((cx, cy), "£", font=_load_symbol_font(int(r * 1.15)), fill=color, anchor="mm")
    elif k == "doc":
        draw.rectangle([cx - r * 0.42, cy - r * 0.52, cx + r * 0.42, cy + r * 0.52], outline=color, width=5)
        draw.line([(cx - r * 0.24, cy - r * 0.15), (cx + r * 0.24, cy - r * 0.15)], fill=color, width=4)
        draw.line([(cx - r * 0.24, cy + r * 0.15), (cx + r * 0.24, cy + r * 0.15)], fill=color, width=4)
    elif k == "alert":
        pts = [(cx, cy - r * 0.52), (cx + r * 0.5, cy + r * 0.45), (cx - r * 0.5, cy + r * 0.45)]
        draw.polygon(pts, outline=color, width=5)
        draw.line([(cx, cy - r * 0.15), (cx, cy + r * 0.15)], fill=color, width=5)
    else:  # check
        pts = [(cx - r * 0.45, cy + r * 0.05), (cx - r * 0.1, cy + r * 0.4), (cx + r * 0.5, cy - r * 0.35)]
        draw.line(pts, fill=color, width=6, joint="curve")


# ---------------------------------------------------------------------------
# faster-whisper Timestamp Helpers
# ---------------------------------------------------------------------------


def normalize_whisper_words(
    words: Optional[Sequence[Union[WhisperWord, dict]]],
) -> List[WhisperWord]:
    """Convert raw ``faster-whisper`` dict/object entries into ``WhisperWord`` items."""
    if not words:
        return []
    out: List[WhisperWord] = []
    for item in words:
        if isinstance(item, WhisperWord):
            out.append(item)
        elif isinstance(item, dict):
            txt = str(item.get("word") or item.get("text") or "").strip()
            if txt:
                out.append(WhisperWord(txt, float(item.get("start", 0.0)), float(item.get("end", 0.0))))
        else:
            txt = str(getattr(item, "word", "") or getattr(item, "text", "")).strip()
            if txt:
                out.append(WhisperWord(txt, float(getattr(item, "start", 0.0)), float(getattr(item, "end", 0.0))))
    return out


def extract_whisper_timestamps(
    audio_path: str,
    model_size: str = "small",
    language: Optional[str] = None,
    device: str = "auto",
    compute_type: str = "int8",
) -> List[WhisperWord]:
    """Run ``faster-whisper`` on ``audio_path`` and return word-level timestamps."""
    from faster_whisper import WhisperModel

    model = WhisperModel(model_size, device=device, compute_type=compute_type)
    segments, _ = model.transcribe(audio_path, language=language, word_timestamps=True)
    words: List[WhisperWord] = []
    for seg in segments:
        for w in getattr(seg, "words", None) or []:
            txt = (w.word or "").strip()
            if txt:
                words.append(WhisperWord(txt, float(w.start), float(w.end)))
    return words


def resolve_cue_times(
    cues: Sequence[object],
    whisper_words: Optional[Sequence[Union[WhisperWord, dict]]] = None,
    default_start: float = 0.35,
    default_step: float = 1.4,
) -> List[float]:
    """Resolve reveal timestamps from explicit ``time``, ``trigger`` match, or fallback step."""
    norm = normalize_whisper_words(whisper_words)
    times: List[float] = []
    cursor_idx = 0
    for idx, cue in enumerate(cues):
        explicit = getattr(cue, "time", None)
        if explicit is not None:
            times.append(float(explicit))
            continue
        trig = (getattr(cue, "trigger", None) or "").strip().lower()
        matched_t: Optional[float] = None
        if trig and norm:
            for wi in range(cursor_idx, len(norm)):
                if trig in norm[wi].word.lower():
                    matched_t = norm[wi].start
                    cursor_idx = wi + 1
                    break
        if matched_t is None:
            prev = times[-1] if times else (default_start - default_step)
            matched_t = max(default_start, prev + default_step)
        times.append(matched_t)
    return times


# ---------------------------------------------------------------------------
# Shaped Tamil Text Rendering (Pillow RAQM or FFmpeg libass/libharfbuzz)
# ---------------------------------------------------------------------------


def _ass_escape(text: str) -> str:
    return text.replace("\\", "\\\\").replace("{", "\\{").replace("}", "\\}")


def _render_text_mask_ass(
    text: str,
    width: int,
    height: int,
    font_path: str,
    font_size: int,
    align: int = 4,
    pos: Tuple[int, int] = (0, 0),
) -> Image.Image:
    """Render white text onto pure black via FFmpeg libass to obtain an anti-aliased alpha mask."""
    font_dir = os.path.dirname(os.path.abspath(font_path)).replace("\\", "/")
    font_name = "Nirmala UI" if "Nirmala" in os.path.basename(font_path) else "Noto Sans Tamil"
    with tempfile.TemporaryDirectory() as tmp:
        ass_path = os.path.join(tmp, "mask.ass")
        out_png = os.path.join(tmp, "mask.png")
        escaped_text = _ass_escape(text)
        ass_content = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {width}
PlayResY: {height}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Mask,{font_name},{font_size},&H00FFFFFF,&H00FFFFFF,&H00000000,&H00000000,-1,0,0,0,100,100,0,0,1,0,0,{align},0,0,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:02.00,Mask,,0,0,0,,{{\\an{align}\\pos({pos[0]},{pos[1]})}}{escaped_text}
"""
        with open(ass_path, "w", encoding="utf-8") as f:
            f.write(ass_content)
        ass_escaped = ass_path.replace("\\", "/").replace(":", "\\:")
        fd_escaped = font_dir.replace(":", "\\:")
        cmd = [
            "ffmpeg", "-y", "-f", "lavfi", "-i", f"color=c=black:s={width}x{height}:d=0.1",
            "-vf", f"ass='{ass_escaped}':fontsdir='{fd_escaped}'", "-frames:v", "1", out_png,
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        return Image.open(out_png).convert("L")


def draw_shaped_text(
    canvas: Image.Image,
    pos: Tuple[int, int],
    text: str,
    font_size: int,
    color: Tuple[int, int, int, int],
    font_path: Optional[str] = None,
    anchor: str = "lm",
) -> None:
    """Draw shaped Tamil/Tanglish text onto ``canvas`` using RAQM or FFmpeg libass."""
    if not text:
        return
    fpath = resolve_tamil_font(font_path)
    if features.check("raqm"):
        font = _load_pil_font(fpath, font_size)
        ImageDraw.Draw(canvas).text(pos, text, font=font, fill=color, anchor=anchor)
        return

    align_map = {"lt": 7, "mt": 8, "rt": 9, "lm": 4, "mm": 5, "rm": 6, "lb": 1, "mb": 2, "rb": 3}
    align = align_map.get(anchor, 4)
    mask = _render_text_mask_ass(
        text=text,
        width=canvas.width,
        height=canvas.height,
        font_path=fpath,
        font_size=font_size,
        align=align,
        pos=(int(pos[0]), int(pos[1])),
    )
    solid = Image.new("RGBA", canvas.size, (*color[:3], 255))
    solid.putalpha(mask)
    canvas.alpha_composite(solid)


# ---------------------------------------------------------------------------
# Bottom Rounded Dark-Navy Subtitle Bar
# ---------------------------------------------------------------------------


def _build_subtitle_bar_base(bar_w: int, bar_h: int, theme: BlueprintTheme) -> Image.Image:
    radius = 24
    bar = Image.new("RGBA", (bar_w + 40, bar_h + 40), (0, 0, 0, 0))
    _draw_shadow_round_rect(
        bar, [20, 12, 20 + bar_w, 12 + bar_h], radius=radius, fill=theme.navy_bar_color, shadow_offset=(0, 8), shadow_blur=14
    )

    stripe = Image.new("RGBA", (bar_w, bar_h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(stripe)
    stripe_h, band_w = 10, 18
    stripe_cols = [(220, 38, 38, 255), (255, 255, 255, 255), (*theme.bg_color, 255)]
    for idx, sx in enumerate(range(-stripe_h * 2, bar_w + stripe_h * 2, band_w)):
        col = stripe_cols[idx % 3]
        sd.polygon([(sx, stripe_h), (sx + band_w, stripe_h), (sx + band_w + stripe_h, 0), (sx + stripe_h, 0)], fill=col)

    bar_mask = Image.new("L", (bar_w, bar_h), 0)
    ImageDraw.Draw(bar_mask).rounded_rectangle([0, 0, bar_w, bar_h], radius=radius, fill=255)
    stripe.putalpha(Image.composite(stripe.getchannel("A"), Image.new("L", (bar_w, bar_h), 0), bar_mask))
    bar.alpha_composite(stripe, (20, 12))
    ImageDraw.Draw(bar).rounded_rectangle(
        [20, 12, 20 + bar_w, 12 + bar_h], radius=radius, outline=(255, 255, 255, 45), width=2
    )
    return bar


def _highlight_ass_keywords(text: str, keywords: Sequence[str]) -> str:
    """Wrap matched keywords in ASS yellow color tags (``#FACC15`` -> ``&H0015CCFA&``)."""
    out = _ass_escape(text)
    for kw in sorted((k for k in keywords if k), key=len, reverse=True):
        esc_kw = _ass_escape(kw)
        if esc_kw in out:
            out = out.replace(esc_kw, rf"{{\c&H0015CCFA&}}{esc_kw}{{\c&H00FFFFFF&}}")
    return out


def _render_subtitle_cue_frame(
    cue: SubtitleCue,
    theme: BlueprintTheme,
    bar_w: int = 1480,
    bar_h: int = 114,
) -> Image.Image:
    full = Image.new("RGBA", (theme.width, theme.height), (0, 0, 0, 0))
    bar = _build_subtitle_bar_base(bar_w, bar_h, theme)
    bx = (theme.width - bar.width) // 2
    by = theme.height - bar_h - 50
    full.alpha_composite(bar, (bx, by))

    fpath = resolve_tamil_font(theme.font_path)
    font_dir = os.path.dirname(os.path.abspath(fpath)).replace("\\", "/")
    font_name = "Nirmala UI" if "Nirmala" in os.path.basename(fpath) else "Noto Sans Tamil"
    ass_line = _highlight_ass_keywords(cue.text, cue.keywords)
    center_y = by + 12 + bar_h // 2 + 4

    with tempfile.TemporaryDirectory() as tmp:
        ass_path = os.path.join(tmp, "sub.ass")
        in_png = os.path.join(tmp, "bar.png")
        out_png = os.path.join(tmp, "bar_txt.png")
        # Render text onto opaque navy match inside bar region, then composite text mask?
        # Even cleaner: save the bar RGB on a navy canvas, burn ASS, and crop back to bar bounds!
        bg_proxy = Image.new("RGB", (theme.width, theme.height), theme.navy_bar_color[:3])
        bg_proxy.save(in_png)
        ass_content = f"""[Script Info]
ScriptType: v4.00+
PlayResX: {theme.width}
PlayResY: {theme.height}

[V4+ Styles]
Format: Name, Fontname, Fontsize, PrimaryColour, SecondaryColour, OutlineColour, BackColour, Bold, Italic, Underline, StrikeOut, ScaleX, ScaleY, Spacing, Angle, BorderStyle, Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding
Style: Sub,{font_name},40,&H00FFFFFF,&H00FFFFFF,&H00091728,&H00000000,-1,0,0,0,100,100,0,0,1,2,0,5,60,60,0,1

[Events]
Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text
Dialogue: 0,0:00:00.00,0:00:02.00,Sub,,0,0,0,,{{\\an5\\pos({theme.width // 2},{center_y})}}{ass_line}
"""
        with open(ass_path, "w", encoding="utf-8") as f:
            f.write(ass_content)
        ass_escaped = ass_path.replace("\\", "/").replace(":", "\\:")
        fd_escaped = font_dir.replace(":", "\\:")
        cmd = [
            "ffmpeg", "-y", "-i", in_png,
            "-vf", f"ass='{ass_escaped}':fontsdir='{fd_escaped}'", "-frames:v", "1", out_png,
        ]
        subprocess.run(cmd, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL)
        rendered = Image.open(out_png).convert("RGBA")
        # Extract only the interior text area (avoid overwriting the diagonal top stripe)
        x0 = (theme.width - bar_w) // 2 + 24
        x1 = x0 + bar_w - 48
        y0 = by + 28
        y1 = by + 12 + bar_h - 10
        crop = rendered.crop((x0, y0, x1, y1))
        full.paste(crop, (x0, y0))
    return full


def attach_subtitle_bar(
    base_clip: VideoClip,
    subtitles: Optional[Sequence[SubtitleCue]] = None,
    theme: BlueprintTheme = BlueprintTheme(),
) -> VideoClip:
    """Overlay the rounded dark-navy subtitle bar onto ``base_clip``."""
    if not subtitles:
        return base_clip
    layers: List[VideoClip] = [base_clip]
    for cue in subtitles:
        dur = max(0.1, float(cue.end) - float(cue.start))
        img = np.array(_render_subtitle_cue_frame(cue, theme))
        ic = ImageClip(img, transparent=True).with_start(float(cue.start)).with_duration(dur)
        layers.append(ic)
    return CompositeVideoClip(layers, size=(theme.width, theme.height)).with_duration(base_clip.duration)


# ---------------------------------------------------------------------------
# Template 1: checklist_stack
# ---------------------------------------------------------------------------


def _build_checklist_pill_sprite(item: ChecklistItem, theme: BlueprintTheme, width: int = 1240, height: int = 124) -> Image.Image:
    pad = 24
    sprite = Image.new("RGBA", (width + pad * 2, height + pad * 2), (0, 0, 0, 0))
    _draw_shadow_round_rect(sprite, [pad, pad, pad + width, pad + height], radius=28, fill=theme.cream_pill)
    d = ImageDraw.Draw(sprite)
    d.ellipse([pad + 24, pad + 22, pad + 104, pad + 102], fill=theme.yellow_accent)
    _draw_vector_icon(d, item.icon, pad + 64, pad + 62, 34, color=theme.bg_color)
    d.rounded_rectangle([pad + width - 96, pad + 28, pad + width - 26, pad + 96], radius=20, fill=(*theme.bg_color, 255))
    draw_shaped_text(sprite, (pad + 132, pad + 62), item.text, 33, (*theme.bg_color, 255), theme.font_path, anchor="lm")
    draw_shaped_text(sprite, (pad + width - 61, pad + 62), "+", 42, theme.yellow_accent, theme.font_path, anchor="mm")
    return sprite


def checklist_stack(
    items: Sequence[ChecklistItem],
    duration: float,
    title: str = "",
    subtitle: str = "",
    whisper_words: Optional[Sequence[Union[WhisperWord, dict]]] = None,
    subtitles: Optional[Sequence[SubtitleCue]] = None,
    theme: BlueprintTheme = BlueprintTheme(),
) -> VideoClip:
    """Animate yellow/cream rounded pills with icon + ``+`` badge, one per timestamp."""
    bg = build_blueprint_background(theme)
    if title:
        draw_shaped_text(bg, (120, 66), title, 50, (255, 255, 255, 255), theme.font_path, anchor="lt")
    if subtitle:
        draw_shaped_text(bg, (120, 136), subtitle, 28, (179, 245, 253, 255), theme.font_path, anchor="lt")

    cue_times = resolve_cue_times(items, whisper_words, default_start=0.35, default_step=1.4)
    sprites = [_build_checklist_pill_sprite(it, theme) for it in items]

    def make_frame(t: float) -> np.ndarray:
        frame = bg.copy()
        y_base = 196
        for idx, (sp, reveal_t) in enumerate(zip(sprites, cue_times)):
            if t < reveal_t:
                continue
            p = clamp01((t - reveal_t) / 0.35)
            scale = 0.88 + 0.12 * ease_out_back(p)
            y_off = int((1.0 - ease_out_cubic(p)) * 32)
            sw = max(1, int(sp.width * scale))
            sh = max(1, int(sp.height * scale))
            scaled = sp.resize((sw, sh), Image.Resampling.BILINEAR) if p < 1.0 else sp
            px = 96 + (sp.width - sw) // 2
            py = y_base + idx * 148 + y_off + (sp.height - sh) // 2
            frame.alpha_composite(scaled, (px, py))
        return np.array(frame.convert("RGB"))

    clip = VideoClip(make_frame, duration=duration).with_fps(theme.fps)
    return attach_subtitle_bar(clip, subtitles, theme)


# ---------------------------------------------------------------------------
# Template 2: comparison_cards
# ---------------------------------------------------------------------------


def _build_comparison_card_sprite(card: ComparisonCardData, theme: BlueprintTheme, width: int = 1260, height: int = 265) -> Image.Image:
    pad = 24
    sp = Image.new("RGBA", (width + pad * 2, height + pad * 2), (0, 0, 0, 0))
    _draw_shadow_round_rect(sp, [pad, pad, pad + width, pad + height], radius=28, fill=theme.cream_card)
    d = ImageDraw.Draw(sp)

    draw_shaped_text(sp, (pad + 40, pad + 30), card.title, 28, (51, 65, 85, 255), theme.font_path, anchor="lt")

    # Left (Red badge + figure)
    d.rounded_rectangle([pad + 40, pad + 92, pad + 240, pad + 138], radius=18, fill=theme.red_badge)
    draw_shaped_text(sp, (pad + 140, pad + 115), card.left_badge, 24, (255, 255, 255, 255), theme.font_path, anchor="mm")
    draw_shaped_text(sp, (pad + 40, pad + 195), card.left_value, 60, (185, 28, 28, 255), theme.font_path, anchor="lm")

    # Arrow
    draw_shaped_text(sp, (pad + 520, pad + 165), "→", 54, (100, 116, 139, 255), theme.font_path, anchor="mm")

    # Right (Green badge + figure)
    d.rounded_rectangle([pad + 620, pad + 92, pad + 840, pad + 138], radius=18, fill=theme.green_badge)
    draw_shaped_text(sp, (pad + 730, pad + 115), card.right_badge, 24, (255, 255, 255, 255), theme.font_path, anchor="mm")
    draw_shaped_text(sp, (pad + 620, pad + 195), card.right_value, 60, (21, 128, 61, 255), theme.font_path, anchor="lm")

    if card.delta_badge:
        d.rounded_rectangle([pad + width - 265, pad + 135, pad + width - 38, pad + 198], radius=22, fill=(*theme.bg_color, 255))
        draw_shaped_text(sp, (pad + width - 151, pad + 166), card.delta_badge, 28, theme.yellow_accent, theme.font_path, anchor="mm")
    return sp


def comparison_cards(
    cards: Sequence[ComparisonCardData],
    duration: float,
    title: str = "",
    subtitle: str = "",
    whisper_words: Optional[Sequence[Union[WhisperWord, dict]]] = None,
    subtitles: Optional[Sequence[SubtitleCue]] = None,
    theme: BlueprintTheme = BlueprintTheme(),
) -> VideoClip:
    """Animate two stacked cream cards showing side-by-side math with red/green badges."""
    bg = build_blueprint_background(theme)
    if title:
        draw_shaped_text(bg, (120, 66), title, 50, (255, 255, 255, 255), theme.font_path, anchor="lt")
    if subtitle:
        draw_shaped_text(bg, (120, 136), subtitle, 28, (179, 245, 253, 255), theme.font_path, anchor="lt")

    cue_times = resolve_cue_times(cards, whisper_words, default_start=0.35, default_step=1.8)
    sprites = [_build_comparison_card_sprite(c, theme) for c in cards[:2]]

    def make_frame(t: float) -> np.ndarray:
        frame = bg.copy()
        for idx, (sp, reveal_t) in enumerate(zip(sprites, cue_times)):
            if t < reveal_t:
                continue
            p = clamp01((t - reveal_t) / 0.38)
            x_off = int((1.0 - ease_out_cubic(p)) * -60)
            frame.alpha_composite(sp, (96 + x_off, 200 + idx * 305))
        return np.array(frame.convert("RGB"))

    clip = VideoClip(make_frame, duration=duration).with_fps(theme.fps)
    return attach_subtitle_bar(clip, subtitles, theme)


# ---------------------------------------------------------------------------
# Template 3: document_stamp
# ---------------------------------------------------------------------------


def _build_stamp_badge_sprite(stamp_text: str, theme: BlueprintTheme, angle: float = 12.0) -> Image.Image:
    w, h = 390, 150
    badge = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    d = ImageDraw.Draw(badge)
    d.rounded_rectangle([4, 4, w - 4, h - 4], radius=20, fill=theme.yellow_accent, outline=(*theme.bg_color, 255), width=8)
    d.rounded_rectangle([16, 16, w - 16, h - 16], radius=12, outline=(185, 28, 28, 220), width=4)
    draw_shaped_text(badge, (w // 2, h // 2), stamp_text, 44, (*theme.bg_color, 255), theme.font_path, anchor="mm")
    rot = badge.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)

    out = Image.new("RGBA", (rot.width + 28, rot.height + 28), (0, 0, 0, 0))
    alpha = rot.getchannel("A")
    sh = Image.new("RGBA", rot.size, (0, 0, 0, 0))
    sh.paste((0, 0, 0, 120), (0, 0), alpha)
    sh = sh.filter(ImageFilter.GaussianBlur(10))
    out.alpha_composite(sh, (18, 20))
    out.alpha_composite(rot, (10, 10))
    return out


def document_stamp(
    doc_header: str,
    fields: Sequence[DocumentField],
    stamp_text: str,
    duration: float,
    title: str = "",
    subtitle: str = "",
    stamp_time: Optional[float] = None,
    whisper_words: Optional[Sequence[Union[WhisperWord, dict]]] = None,
    subtitles: Optional[Sequence[SubtitleCue]] = None,
    theme: BlueprintTheme = BlueprintTheme(),
) -> VideoClip:
    """Mock official document card revealing fields line by line, then popping a yellow stamp."""
    bg = build_blueprint_background(theme)
    if title:
        draw_shaped_text(bg, (120, 66), title, 50, (255, 255, 255, 255), theme.font_path, anchor="lt")
    if subtitle:
        draw_shaped_text(bg, (120, 136), subtitle, 28, (179, 245, 253, 255), theme.font_path, anchor="lt")

    x0, y0, x1, y1 = 150, 215, 1290, 845
    _draw_shadow_round_rect(bg, [x0, y0, x1, y1], radius=22, fill=(250, 246, 235, 255))
    d = ImageDraw.Draw(bg)
    d.rounded_rectangle([x0, y0, x1, y0 + 86], radius=22, fill=(30, 58, 95, 255))
    d.rectangle([x0, y0 + 50, x1, y0 + 86], fill=(30, 58, 95, 255))
    draw_shaped_text(bg, (x0 + 42, y0 + 43), doc_header, 30, (255, 255, 255, 255), theme.font_path, anchor="lm")

    cue_times = resolve_cue_times(fields, whisper_words, default_start=0.4, default_step=1.1)
    if stamp_time is None:
        stamp_time = (cue_times[-1] + 0.8) if cue_times else 2.5

    row_sprites: List[Tuple[Image.Image, int]] = []
    ry = y0 + 124
    for fld in fields[:4]:
        row = Image.new("RGBA", (x1 - x0 - 92, 98), (0, 0, 0, 0))
        draw_shaped_text(row, (0, 0), fld.label, 23, (100, 116, 139, 255), theme.font_path, anchor="lt")
        draw_shaped_text(row, (0, 34), fld.value, 32, (15, 23, 42, 255), theme.font_path, anchor="lt")
        ImageDraw.Draw(row).line([(0, 92), (row.width, 92)], fill=(203, 213, 225, 255), width=2)
        row_sprites.append((row, ry))
        ry += 116

    stamp_sprite = _build_stamp_badge_sprite(stamp_text, theme, angle=12.0)

    def make_frame(t: float) -> np.ndarray:
        frame = bg.copy()
        for (row_sp, row_y), rt in zip(row_sprites, cue_times):
            if t < rt:
                continue
            p = clamp01((t - rt) / 0.25)
            x_off = int((1.0 - ease_out_cubic(p)) * 24)
            frame.alpha_composite(row_sp, (x0 + 46 + x_off, row_y))
        if t >= stamp_time:
            sp = clamp01((t - stamp_time) / 0.28)
            scale = 1.75 - 0.75 * ease_out_back(sp)
            sw = max(1, int(stamp_sprite.width * scale))
            sh = max(1, int(stamp_sprite.height * scale))
            scaled = stamp_sprite.resize((sw, sh), Image.Resampling.BILINEAR) if sp < 1.0 else stamp_sprite
            sx = x1 - stamp_sprite.width - 20 + (stamp_sprite.width - sw) // 2
            sy = y0 + 125 + (stamp_sprite.height - sh) // 2
            frame.alpha_composite(scaled, (sx, sy))
        return np.array(frame.convert("RGB"))

    clip = VideoClip(make_frame, duration=duration).with_fps(theme.fps)
    return attach_subtitle_bar(clip, subtitles, theme)


# ---------------------------------------------------------------------------
# Template 4: stamp_pip
# ---------------------------------------------------------------------------


def _build_serrated_stamp_frame(pip_w: int, pip_h: int, border: int = 20, tooth_r: int = 10, step: int = 28) -> Tuple[Image.Image, Image.Image]:
    """Create a white serrated postage-stamp border + inner cutout mask."""
    tw, th = pip_w + border * 2, pip_h + border * 2
    frame = Image.new("RGBA", (tw, th), (0, 0, 0, 0))
    ImageDraw.Draw(frame).rectangle([tooth_r, tooth_r, tw - tooth_r, th - tooth_r], fill=(248, 250, 252, 255))

    outer_mask = Image.new("L", (tw, th), 0)
    md = ImageDraw.Draw(outer_mask)
    md.rectangle([tooth_r, tooth_r, tw - tooth_r, th - tooth_r], fill=255)
    for x in range(tooth_r + step // 2, tw - tooth_r, step):
        md.ellipse([x - tooth_r, 0, x + tooth_r, tooth_r * 2], fill=0)
        md.ellipse([x - tooth_r, th - tooth_r * 2, x + tooth_r, th], fill=0)
    for y in range(tooth_r + step // 2, th - tooth_r, step):
        md.ellipse([0, y - tooth_r, tooth_r * 2, y + tooth_r], fill=0)
        md.ellipse([tw - tooth_r * 2, y - tooth_r, tw, y + tooth_r], fill=0)
    frame.putalpha(outer_mask)
    return frame, outer_mask


def _load_looped_media(media_path: str, duration: float, size: Tuple[int, int]) -> VideoClip:
    """Load an image or video, loop/trim to ``duration``, and resize to ``size``."""
    ext = os.path.splitext(media_path)[1].lower()
    if ext in {".png", ".jpg", ".jpeg", ".webp"}:
        src = Image.open(media_path).convert("RGB").resize(size, Image.Resampling.LANCZOS)
        return ImageClip(np.array(src)).with_duration(duration)
    raw_vid = VideoFileClip(media_path).without_audio()
    if raw_vid.duration < duration:
        from moviepy import concatenate_videoclips
        loops = int(np.ceil(duration / max(0.1, raw_vid.duration)))
        raw_vid = concatenate_videoclips([raw_vid] * loops)
    return raw_vid.subclipped(0, duration).resized(size)


def _corner_xy(corner: str, w: int, h: int, theme: BlueprintTheme, bottom_pad: int = 175) -> Tuple[int, int]:
    if corner == "bottom_left":
        return 46, theme.height - h - bottom_pad
    if corner == "top_right":
        return theme.width - w - 46, 46
    if corner == "top_left":
        return 46, 46
    return theme.width - w - 46, theme.height - h - bottom_pad


def presenter_pip(
    base_clip: VideoClip,
    presenter_path: str,
    style: str = "cutout",
    matte_path: Optional[str] = None,
    corner: str = "bottom_right",
    angle: float = -4.0,
    pip_size: Optional[Tuple[int, int]] = None,
    theme: BlueprintTheme = BlueprintTheme(),
) -> VideoClip:
    """Overlay the MuseTalk presenter clip in ``cutout``, ``glass_card``, ``circle_badge``, or ``stamp`` style."""
    mode = (style or "cutout").lower()
    if mode == "cutout" and matte_path and os.path.exists(matte_path):
        cw, ch = pip_size or (460, 259)
        pres = _load_looped_media(presenter_path, base_clip.duration, (cw, ch))
        matte = _load_looped_media(matte_path, base_clip.duration, (cw, ch)).to_mask()
        px, py = _corner_xy(corner, cw, ch, theme, bottom_pad=168)
        masked = pres.with_mask(matte).with_position((px, py))
        return CompositeVideoClip([base_clip, masked], size=(theme.width, theme.height)).with_duration(base_clip.duration)

    if mode == "glass_card" or (mode == "cutout" and not (matte_path and os.path.exists(matte_path))):
        cw, ch = pip_size or (340, 230)
        border = 8
        tw, th = cw + border * 2, ch + border * 2
        frame = Image.new("RGBA", (tw + 24, th + 24), (0, 0, 0, 0))
        _draw_shadow_round_rect(frame, [12, 8, 12 + tw, 8 + th], radius=24, fill=(9, 23, 40, 240), shadow_offset=(0, 8), shadow_blur=14)
        ImageDraw.Draw(frame).rounded_rectangle([12, 8, 12 + tw, 8 + th], radius=24, outline=theme.yellow_accent, width=3)
        px, py = _corner_xy(corner, tw, th, theme, bottom_pad=175)
        frame_clip = ImageClip(np.array(frame), transparent=True).with_duration(base_clip.duration).with_position((px - 12, py - 8))
        pres = _load_looped_media(presenter_path, base_clip.duration, (cw, ch))
        inner_mask = Image.new("L", (cw, ch), 0)
        ImageDraw.Draw(inner_mask).rounded_rectangle([0, 0, cw, ch], radius=18, fill=255)
        mask_clip = ImageClip(np.array(inner_mask) / 255.0, is_mask=True).with_duration(base_clip.duration)
        pres = pres.with_mask(mask_clip).with_position((px + border, py + border))
        return CompositeVideoClip([base_clip, frame_clip, pres], size=(theme.width, theme.height)).with_duration(base_clip.duration)

    if mode == "circle_badge":
        d_size = (pip_size[0] if pip_size else 260)
        border = 8
        tw = d_size + border * 2
        ring = Image.new("RGBA", (tw + 24, tw + 24), (0, 0, 0, 0))
        sh = Image.new("RGBA", ring.size, (0, 0, 0, 0))
        ImageDraw.Draw(sh).ellipse([14, 16, 14 + tw, 16 + tw], fill=(0, 0, 0, 140))
        ring.alpha_composite(sh.filter(ImageFilter.GaussianBlur(12)))
        ImageDraw.Draw(ring).ellipse([12, 8, 12 + tw, 8 + tw], fill=(9, 23, 40, 255), outline=theme.yellow_accent, width=5)
        px, py = _corner_xy(corner, tw, tw, theme, bottom_pad=175)
        ring_clip = ImageClip(np.array(ring), transparent=True).with_duration(base_clip.duration).with_position((px - 12, py - 8))
        pres = _load_looped_media(presenter_path, base_clip.duration, (int(d_size * 1.35), d_size))
        crop_x = (pres.w - d_size) // 2
        pres = pres.cropped(x1=crop_x, y1=0, x2=crop_x + d_size, y2=d_size)
        cmask = Image.new("L", (d_size, d_size), 0)
        ImageDraw.Draw(cmask).ellipse([0, 0, d_size, d_size], fill=255)
        pres = pres.with_mask(ImageClip(np.array(cmask) / 255.0, is_mask=True).with_duration(base_clip.duration)).with_position((px + border, py + border))
        return CompositeVideoClip([base_clip, ring_clip, pres], size=(theme.width, theme.height)).with_duration(base_clip.duration)

    # Default: "stamp"
    pip_w, pip_h = pip_size or (330, 240)
    border = 20
    stamp_frame, _ = _build_serrated_stamp_frame(pip_w, pip_h, border=border)
    rot_frame = stamp_frame.rotate(angle, resample=Image.Resampling.BICUBIC, expand=True)
    rw, rh = rot_frame.size
    shadow = Image.new("RGBA", (rw + 24, rh + 24), (0, 0, 0, 0))
    shadow.paste((0, 0, 0, 150), (14, 18), rot_frame.getchannel("A"))
    shadow = shadow.filter(ImageFilter.GaussianBlur(12))
    px, py = _corner_xy(corner, rw, rh, theme, bottom_pad=175)

    pres_clip = _load_looped_media(presenter_path, base_clip.duration, (pip_w, pip_h))
    rot_pres = pres_clip.rotated(angle)
    shadow_clip = ImageClip(np.array(shadow), transparent=True).with_duration(base_clip.duration).with_position((px - 6, py - 6))
    frame_clip = ImageClip(np.array(rot_frame), transparent=True).with_duration(base_clip.duration).with_position((px, py))
    rot_pres = rot_pres.with_position((px + (rw - rot_pres.w) // 2, py + (rh - rot_pres.h) // 2))
    return CompositeVideoClip([base_clip, shadow_clip, frame_clip, rot_pres], size=(theme.width, theme.height)).with_duration(base_clip.duration)


def stamp_pip(
    base_clip: VideoClip,
    presenter_path: str,
    corner: str = "bottom_right",
    angle: float = -4.0,
    pip_size: Tuple[int, int] = (330, 240),
    theme: BlueprintTheme = BlueprintTheme(),
) -> VideoClip:
    """Overlay a MuseTalk presenter clip inside a tilted serrated postage-stamp border."""
    return presenter_pip(
        base_clip,
        presenter_path,
        style="stamp",
        corner=corner,
        angle=angle,
        pip_size=pip_size,
        theme=theme,
    )


def render_explainer_slot_mp4(
    out_mp4: str,
    slot_kind: str,
    title: str,
    duration: float,
    presenter_path: Optional[str] = None,
    matte_path: Optional[str] = None,
    checklist_items: Optional[Sequence[ChecklistItem]] = None,
    comparison_items: Optional[Sequence[ComparisonCardData]] = None,
    doc_header: str = "",
    doc_fields: Optional[Sequence[DocumentField]] = None,
    stamp_text: str = "",
    whisper_words: Optional[Sequence[Union[WhisperWord, dict]]] = None,
    subtitle: str = "",
    theme: BlueprintTheme = BlueprintTheme(fps=24),
) -> str:
    """Render an explainer card template (+ transparent presenter cutout) to an MP4 file."""
    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    dur = max(2.5, float(duration))
    kind = (slot_kind or "checklist").lower()

    if kind == "comparison" and comparison_items:
        clip = comparison_cards(
            comparison_items,
            duration=dur,
            title=title,
            subtitle=subtitle,
            whisper_words=whisper_words,
            theme=theme,
        )
    elif kind == "document" and doc_fields:
        clip = document_stamp(
            doc_header=doc_header or title,
            fields=doc_fields,
            stamp_text=stamp_text or "முக்கியம்!",
            duration=dur,
            title=title,
            subtitle=subtitle,
            whisper_words=whisper_words,
            theme=theme,
        )
    else:
        items = list(checklist_items or [])
        clip = checklist_stack(
            items,
            duration=dur,
            title=title,
            subtitle=subtitle,
            whisper_words=whisper_words,
            theme=theme,
        )

    final_clip = clip
    if presenter_path and os.path.exists(presenter_path):
        final_clip = presenter_pip(
            clip,
            presenter_path,
            style="cutout",
            matte_path=matte_path,
            corner="bottom_right",
            theme=theme,
        )

    final_clip.write_videofile(
        out_mp4,
        fps=theme.fps,
        codec="libx264",
        audio=False,
        preset="veryfast",
        ffmpeg_params=["-pix_fmt", "yuv420p"],
        logger=None,
    )
    final_clip.close()
    if final_clip is not clip:
        clip.close()
    return out_mp4

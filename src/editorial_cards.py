"""Vox / Newspaper-inspired 16:9 editorial motion-graphics generator (Pillow + MoviePy).

Visual system:
- Background: Dark teal blueprint grid (#0E2832 with faint 48px grid lines & radial spotlight vignette).
- Palette: Cream torn-paper deckle cards (#F4EFE6 with fine newsprint grain), crimson header pills (#C82828),
  animated canary-yellow highlighter swipes (#F7D117), and bold black editorial serif/display typography.
- Driven by faster-whisper word/segment timestamps (or plain float seconds).

Note: Designed for crisp English editorial headlines, stats, and callout cards (matching Rimaz VLOG / Vox style),
while native FFmpeg HarfBuzz ASS handles Tamil subtitles in the main video pipeline.
"""

from __future__ import annotations

import math
import os
import re
from typing import Any, Callable, Dict, Iterable, List, Optional, Sequence, Tuple, Union

import numpy as np
from PIL import Image, ImageChops, ImageDraw, ImageFilter, ImageFont

try:
    from moviepy import CompositeVideoClip, VideoClip
except ImportError:  # MoviePy 1.x fallback
    from moviepy.editor import CompositeVideoClip, VideoClip  # type: ignore


# ---------------------------------------------------------------------------
# Color Palette Constants
# ---------------------------------------------------------------------------
HEX_BG_TEAL = "#0E2832"
HEX_CREAM_PAPER = "#F4EFE6"
HEX_RED_PILL = "#C82828"
HEX_YELLOW_SWIPE = "#F7D117"
HEX_SLATE_PILL = "#285258"
HEX_INK_BLACK = "#141414"
HEX_INK_MUTED = "#4E4A42"


def hex_to_rgb(hex_color: str) -> Tuple[int, int, int]:
    h = hex_color.strip().lstrip("#")
    if len(h) == 3:
        h = "".join(c * 2 for c in h)
    return (int(h[0:2], 16), int(h[2:4], 16), int(h[4:6], 16))


BG_TEAL_RGB = hex_to_rgb(HEX_BG_TEAL)
CREAM_PAPER_RGB = hex_to_rgb(HEX_CREAM_PAPER)
RED_PILL_RGB = hex_to_rgb(HEX_RED_PILL)
YELLOW_SWIPE_RGB = hex_to_rgb(HEX_YELLOW_SWIPE)
SLATE_PILL_RGB = hex_to_rgb(HEX_SLATE_PILL)
INK_BLACK_RGB = hex_to_rgb(HEX_INK_BLACK)
INK_MUTED_RGB = hex_to_rgb(HEX_INK_MUTED)


# ---------------------------------------------------------------------------
# MoviePy 1.x / 2.x Compatibility Helpers
# ---------------------------------------------------------------------------
def _make_video_clip(make_frame: Callable[[float], np.ndarray], duration: float, fps: int = 25, is_mask: bool = False):
    clip = VideoClip(make_frame, is_mask=is_mask, duration=float(duration))
    if hasattr(clip, "with_fps"):
        clip = clip.with_fps(fps)
    else:
        clip.fps = fps
    return clip


def _with_duration(clip, duration: float):
    if hasattr(clip, "with_duration"):
        return clip.with_duration(float(duration))
    return clip.set_duration(float(duration))


def _with_position(clip, pos):
    if hasattr(clip, "with_position"):
        return clip.with_position(pos)
    return clip.set_position(pos)


def _with_mask(clip, mask_clip):
    if hasattr(clip, "with_mask"):
        return clip.with_mask(mask_clip)
    return clip.set_mask(mask_clip)


def _with_start(clip, start_t: float):
    if hasattr(clip, "with_start"):
        return clip.with_start(float(start_t))
    return clip.set_start(float(start_t))


def _overlay_pip_if_present(base_clip, pip_clip, size: Tuple[int, int]):
    if pip_clip is None:
        return base_clip
    dur = float(base_clip.duration)
    pip_d = _with_duration(pip_clip, min(dur, float(pip_clip.duration)) if getattr(pip_clip, "duration", None) else dur)
    comp = CompositeVideoClip([base_clip, pip_d], size=size)
    return _with_duration(comp, dur)


# ---------------------------------------------------------------------------
# Easing Curves
# ---------------------------------------------------------------------------
def clamp01(x: float) -> float:
    return 0.0 if x <= 0.0 else (1.0 if x >= 1.0 else float(x))


def ease_out_cubic(x: float) -> float:
    t = clamp01(x)
    return 1.0 - (1.0 - t) ** 3


def ease_out_back(x: float, overshoot: float = 1.15) -> float:
    t = clamp01(x)
    c1 = overshoot
    c3 = c1 + 1.0
    return 1.0 + c3 * ((t - 1.0) ** 3) + c1 * ((t - 1.0) ** 2)


def ease_in_out_cubic(x: float) -> float:
    t = clamp01(x)
    return 4.0 * t * t * t if t < 0.5 else 1.0 - ((-2.0 * t + 2.0) ** 3) / 2.0


# ---------------------------------------------------------------------------
# Cross-Platform Editorial Font Discovery (Windows + Linux)
# ---------------------------------------------------------------------------
_FONT_CACHE: Dict[Tuple[str, int], ImageFont.FreeTypeFont] = {}

_FONT_CANDIDATES: Dict[str, List[str]] = {
    "serif_bold": [
        "C:/Windows/Fonts/georgiab.ttf",
        "C:/Windows/Fonts/timesbd.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif-Bold.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSerifBold.ttf",
    ],
    "serif_regular": [
        "C:/Windows/Fonts/georgia.ttf",
        "C:/Windows/Fonts/times.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSerif-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSerif.ttf",
        "/usr/share/fonts/truetype/freefont/FreeSerif.ttf",
    ],
    "display_heavy": [
        "C:/Windows/Fonts/impact.ttf",
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/bahnschrift.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSansNarrow-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
    "sans_bold": [
        "C:/Windows/Fonts/arialbd.ttf",
        "C:/Windows/Fonts/calibrib.ttf",
        "C:/Windows/Fonts/segoeuib.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Bold.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf",
    ],
    "sans_regular": [
        "C:/Windows/Fonts/arial.ttf",
        "C:/Windows/Fonts/calibri.ttf",
        "C:/Windows/Fonts/segoeui.ttf",
        "/usr/share/fonts/truetype/liberation/LiberationSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
    ],
}


def get_editorial_font(role: str, size: int) -> ImageFont.FreeTypeFont:
    key = (role, int(size))
    if key in _FONT_CACHE:
        return _FONT_CACHE[key]
    for path in _FONT_CANDIDATES.get(role, _FONT_CANDIDATES["sans_bold"]):
        if os.path.exists(path):
            try:
                fnt = ImageFont.truetype(path, int(size))
                _FONT_CACHE[key] = fnt
                return fnt
            except Exception:
                continue
    fnt = ImageFont.load_default()
    _FONT_CACHE[key] = fnt
    return fnt  # type: ignore


def fit_editorial_font(
    draw: ImageDraw.ImageDraw,
    text: str,
    role: str,
    max_width: int,
    start_size: int,
    min_size: int = 18,
) -> ImageFont.FreeTypeFont:
    sz = int(start_size)
    while sz >= min_size:
        fnt = get_editorial_font(role, sz)
        bbox = draw.textbbox((0, 0), text, font=fnt)
        if (bbox[2] - bbox[0]) <= max_width:
            return fnt
        sz -= 2
    return get_editorial_font(role, min_size)


def fit_and_truncate_text(
    draw: ImageDraw.ImageDraw,
    text: str,
    role: str,
    max_width: int,
    start_size: int,
    min_size: int = 18,
) -> Tuple[str, ImageFont.FreeTypeFont]:
    """Shrink font down to `min_size`, and ellipsize cleanly only if text still exceeds `max_width`."""
    fnt = fit_editorial_font(draw, text, role, max_width, start_size, min_size=min_size)
    bbox = draw.textbbox((0, 0), text, font=fnt)
    if (bbox[2] - bbox[0]) <= max_width:
        return text, fnt
    trimmed = text.rstrip()
    while len(trimmed) > 3:
        trimmed = trimmed[:-1].rstrip()
        cand = trimmed + "…"
        cb = draw.textbbox((0, 0), cand, font=fnt)
        if (cb[2] - cb[0]) <= max_width:
            return cand, fnt
    return trimmed, fnt


# ---------------------------------------------------------------------------
# faster-whisper Timestamp Normalization
# ---------------------------------------------------------------------------
def normalize_timestamps(
    timestamps: Optional[Sequence[Any]],
    count: int,
    items: Optional[Sequence[str]] = None,
    default_start: float = 0.25,
    default_step: float = 1.05,
) -> List[float]:
    """Normalize faster-whisper word/segment timestamps or plain float seconds to `count` trigger times.

    Supports:
    - Plain numbers: `[0.3, 1.4, 2.6]`
    - faster-whisper dicts: `[{'word': 'legal', 'start': 1.2, 'end': 1.5}, ...]`
    - faster-whisper objects with `.start` (and optional `.word` / `.text`)
    - `(start, end)` or `(start, end, word)` tuples
    """
    if count <= 0:
        return []
    if not timestamps:
        return [round(default_start + i * default_step, 3) for i in range(count)]

    parsed_words: List[Tuple[float, str]] = []
    plain_times: List[float] = []

    for entry in timestamps:
        if isinstance(entry, (int, float)):
            plain_times.append(max(0.0, float(entry)))
        elif isinstance(entry, dict):
            st = float(entry.get("start", entry.get("t", 0.0)) or 0.0)
            wd = str(entry.get("word", entry.get("text", "")) or "").strip()
            plain_times.append(max(0.0, st))
            if wd:
                parsed_words.append((max(0.0, st), wd))
        elif hasattr(entry, "start"):
            st = float(getattr(entry, "start", 0.0) or 0.0)
            wd = str(getattr(entry, "word", getattr(entry, "text", "")) or "").strip()
            plain_times.append(max(0.0, st))
            if wd:
                parsed_words.append((max(0.0, st), wd))
        elif isinstance(entry, (tuple, list)) and len(entry) >= 1:
            st = float(entry[0] or 0.0)
            wd = str(entry[2] if len(entry) >= 3 else "").strip()
            plain_times.append(max(0.0, st))
            if wd:
                parsed_words.append((max(0.0, st), wd))

    # If a full faster-whisper word stream was supplied (more entries than items), align to item keywords
    if items and parsed_words and len(parsed_words) > count:
        matched: List[float] = []
        last_t = -0.01
        for idx, raw_item in enumerate(items[:count]):
            item_txt = raw_item.get("text", "") if isinstance(raw_item, dict) else str(raw_item)
            _, kw, _ = _split_highlight_segments(item_txt)
            target_tokens = [
                re.sub(r"[^a-z0-9]+", "", tok.lower())
                for tok in (kw or item_txt).split()
                if len(re.sub(r"[^a-z0-9]+", "", tok.lower())) >= 3
            ]
            hit_t: Optional[float] = None
            for wt, wd in parsed_words:
                if wt <= last_t:
                    continue
                w_clean = re.sub(r"[^a-z0-9]+", "", wd.lower())
                if w_clean and any(tok in w_clean or w_clean in tok for tok in target_tokens):
                    hit_t = wt
                    break
            if hit_t is None:
                frac_idx = min(len(parsed_words) - 1, int(round(idx * (len(parsed_words) - 1) / max(1, count - 1))))
                hit_t = max(last_t + 0.25, parsed_words[frac_idx][0])
            matched.append(round(hit_t, 3))
            last_t = hit_t
        return matched

    out = list(plain_times[:count])
    while len(out) < count:
        prev = out[-1] if out else (default_start - default_step)
        out.append(round(prev + default_step, 3))
    return out


# ---------------------------------------------------------------------------
# Background & Tactile Torn-Paper Card Builders
# ---------------------------------------------------------------------------
_BG_CACHE: Dict[Tuple[int, int, int], np.ndarray] = {}


def make_blueprint_grid_array(
    size: Tuple[int, int] = (1920, 1080),
    grid_px: int = 48,
    base_hex: str = HEX_BG_TEAL,
) -> np.ndarray:
    """Build and cache the dark teal blueprint grid (#0E2832) with radial spotlight & 48px hairlines."""
    w, h = int(size[0]), int(size[1])
    cache_key = (w, h, int(grid_px))
    if cache_key in _BG_CACHE and base_hex == HEX_BG_TEAL:
        return _BG_CACHE[cache_key].copy()

    base_r, base_g, base_b = hex_to_rgb(base_hex)
    yy, xx = np.mgrid[0:h, 0:w].astype(np.float32)
    nx = (xx - w * 0.48) / (w * 0.58)
    ny = (yy - h * 0.48) / (h * 0.58)
    dist2 = nx * nx + ny * ny

    # Center spotlight lift + smooth dark outer vignette (matching Rimaz VLOG / Vox studio board)
    spotlight = np.clip(1.16 - 0.46 * dist2, 0.36, 1.16)
    arr = np.zeros((h, w, 3), dtype=np.float32)
    arr[..., 0] = base_r * spotlight
    arr[..., 1] = base_g * spotlight
    arr[..., 2] = base_b * spotlight

    # Faint 48px coordinate grid lines
    grid_alpha = 0.075
    gx = (np.arange(w) % grid_px) == 0
    gy = (np.arange(h) % grid_px) == 0
    grid_mask = np.zeros((h, w), dtype=bool)
    grid_mask[:, gx] = True
    grid_mask[gy, :] = True

    arr[grid_mask, 0] = arr[grid_mask, 0] * (1.0 - grid_alpha) + 210.0 * grid_alpha
    arr[grid_mask, 1] = arr[grid_mask, 1] * (1.0 - grid_alpha) + 245.0 * grid_alpha
    arr[grid_mask, 2] = arr[grid_mask, 2] * (1.0 - grid_alpha) + 250.0 * grid_alpha

    res = np.clip(arr, 0, 255).astype(np.uint8)
    if base_hex == HEX_BG_TEAL:
        _BG_CACHE[cache_key] = res
    return res.copy()


def _deckle_edge_points(
    x0: float,
    y0: float,
    x1: float,
    y1: float,
    rng: np.random.Generator,
    amp: float = 4.5,
    step: float = 13.0,
) -> List[Tuple[float, float]]:
    """Generate organic irregular torn-paper deckle points between two corners."""
    dx, dy = x1 - x0, y1 - y0
    length = max(1.0, math.hypot(dx, dy))
    n_steps = max(4, int(length / step))
    # Normal vector perpendicular to edge
    nx, ny = -dy / length, dx / length
    pts: List[Tuple[float, float]] = []
    drift = 0.0
    for i in range(n_steps):
        if i == 0:
            pts.append((x0, y0))
            continue
        frac = i / float(n_steps)
        drift = 0.55 * drift + float(rng.uniform(-amp, amp))
        micro = float(rng.uniform(-amp * 0.45, amp * 0.45))
        off = max(-amp * 1.25, min(amp * 1.25, drift * 0.7 + micro))
        px = x0 + dx * frac + nx * off
        py = y0 + dy * frac + ny * off
        pts.append((px, py))
    return pts


def create_torn_paper_surface(
    card_w: int,
    card_h: int,
    seed: int = 42,
    amp: float = 4.8,
    paper_rgb: Tuple[int, int, int] = CREAM_PAPER_RGB,
    shadow_blur: int = 14,
    shadow_offset: Tuple[int, int] = (8, 15),
) -> Tuple[Image.Image, Tuple[int, int]]:
    """Create an RGBA cream newsprint card (#F4EFE6) with 4 torn deckle edges, fiber grain, and drop shadow.

    Returns `(rgba_surface, (pad_x, pad_y))` where `(pad_x, pad_y)` is the top-left interior origin of the card.
    """
    pad = max(24, shadow_blur * 2 + max(abs(shadow_offset[0]), abs(shadow_offset[1])) + int(amp) + 6)
    surf_w = card_w + pad * 2
    surf_h = card_h + pad * 2

    rng = np.random.default_rng(seed)
    x0, y0 = float(pad), float(pad)
    x1, y1 = float(pad + card_w), float(pad + card_h)

    poly: List[Tuple[float, float]] = []
    poly.extend(_deckle_edge_points(x0, y0, x1, y0, rng, amp=amp))
    poly.extend(_deckle_edge_points(x1, y0, x1, y1, rng, amp=amp))
    poly.extend(_deckle_edge_points(x1, y1, x0, y1, rng, amp=amp))
    poly.extend(_deckle_edge_points(x0, y1, x0, y0, rng, amp=amp))

    # Supersampled 2x mask for crisp anti-aliased torn paper teeth
    ss = 2
    mask_hi = Image.new("L", (surf_w * ss, surf_h * ss), 0)
    d_hi = ImageDraw.Draw(mask_hi)
    d_hi.polygon([(px * ss, py * ss) for px, py in poly], fill=255)
    paper_mask = mask_hi.resize((surf_w, surf_h), Image.Resampling.LANCZOS)

    # Soft ambient drop shadow
    shadow_layer = Image.new("RGBA", (surf_w, surf_h), (0, 0, 0, 0))
    shadow_mask = ImageChops.offset(paper_mask, shadow_offset[0], shadow_offset[1]).filter(
        ImageFilter.GaussianBlur(radius=shadow_blur)
    )
    shadow_black = Image.new("RGBA", (surf_w, surf_h), (3, 10, 14, 155))
    shadow_layer.paste(shadow_black, (0, 0), shadow_mask)

    # Tactile cream newsprint stock with fine warm/cool fiber speckle
    grain = rng.normal(0.0, 3.8, size=(surf_h, surf_w, 1)).astype(np.float32)
    speck = rng.choice([0.0, -9.0, 6.0], size=(surf_h, surf_w, 1), p=[0.985, 0.010, 0.005]).astype(np.float32)
    paper_arr = np.empty((surf_h, surf_w, 3), dtype=np.float32)
    paper_arr[..., 0] = paper_rgb[0] + grain[..., 0] + speck[..., 0]
    paper_arr[..., 1] = paper_rgb[1] + grain[..., 0] * 0.95 + speck[..., 0] * 0.9
    paper_arr[..., 2] = paper_rgb[2] + grain[..., 0] * 0.85 + speck[..., 0] * 0.8

    # Subtle paper edge shading for tactile depth
    paper_img = Image.fromarray(np.clip(paper_arr, 0, 255).astype(np.uint8)).convert("RGBA")
    out = shadow_layer.copy()
    out.paste(paper_img, (0, 0), paper_mask)

    # Very faint inner rim definition so overlapping cream cards separate cleanly
    d_out = ImageDraw.Draw(out)
    d_out.line(poly + [poly[0]], fill=(195, 186, 170, 120), width=1)
    return out, (pad, pad)


def draw_header_pill(
    draw: ImageDraw.ImageDraw,
    x: int,
    y: int,
    text: str,
    fill_rgb: Tuple[int, int, int] = RED_PILL_RGB,
    font_size: int = 23,
    pad_x: int = 18,
    pad_y: int = 8,
) -> Tuple[int, int]:
    """Draw a sharp Vox / Rimaz-style crimson editorial tag bar (#C82828) and return `(pill_w, pill_h)`."""
    label = (text or "").strip().upper()
    if not label:
        return (0, 0)
    fnt = get_editorial_font("sans_bold", font_size)
    spaced = " ".join(label.split())
    bbox = draw.textbbox((0, 0), spaced, font=fnt)
    tw, th = bbox[2] - bbox[0], bbox[3] - bbox[1]
    pw = tw + pad_x * 2
    ph = th + pad_y * 2
    draw.rounded_rectangle([x, y, x + pw, y + ph], radius=2, fill=(*fill_rgb, 255))
    draw.text((x + pad_x - bbox[0], y + pad_y - bbox[1]), spaced, font=fnt, fill=(255, 255, 255, 255))
    return (pw, ph)


def _split_highlight_segments(raw_text: str) -> Tuple[str, str, str]:
    """Split an item string into `(prefix, highlighted_keyword, suffix)`.

    Uses `*keyword*` or `**keyword**` if provided; otherwise highlights numbers/currency or the trailing 1-2 words.
    """
    txt = (raw_text or "").strip()
    if not txt:
        return ("", "", "")
    m = re.search(r"\*{1,2}([^*]+)\*{1,2}", txt)
    if m:
        return (txt[: m.start()], m.group(1).strip(), txt[m.end() :])

    # Auto-detect currency/number span (e.g., "£17.5 Million", "10 YEARS", "75%")
    m_num = re.search(
        r"([£$€₹]?\d[\d,.]*(?:\s*(?:%|Million|Billion|Years?|Months?|Days?|Hours?|Crore|K|M|B))?)",
        txt,
        re.IGNORECASE,
    )
    if m_num:
        return (txt[: m_num.start()], m_num.group(1), txt[m_num.end() :])

    words = txt.split()
    if len(words) <= 2:
        return ("", txt, "")
    kw_count = 2 if len(words[-1]) <= 7 else 1
    prefix = " ".join(words[:-kw_count]) + " "
    kw = " ".join(words[-kw_count:])
    return (prefix, kw, "")


def _draw_highlighted_line(
    overlay: Image.Image,
    x: int,
    y: int,
    prefix: str,
    keyword: str,
    suffix: str,
    font: ImageFont.FreeTypeFont,
    swipe_progress: float,
    alpha: int = 255,
    ink_rgb: Tuple[int, int, int] = INK_BLACK_RGB,
    swipe_rgb: Tuple[int, int, int] = YELLOW_SWIPE_RGB,
):
    """Draw editorial text with an animated left-to-right yellow highlighter marker wipe on `keyword`."""
    draw = ImageDraw.Draw(overlay)
    cur_x = float(x)

    if prefix:
        pb = draw.textbbox((0, 0), prefix, font=font)
        pw = draw.textlength(prefix, font=font)
        draw.text((int(round(cur_x)), y), prefix, font=font, fill=(*ink_rgb, alpha))
        cur_x += pw

    if keyword:
        kb = draw.textbbox((0, 0), keyword, font=font)
        kw_w = max(1.0, draw.textlength(keyword, font=font))
        top_y = y + kb[1] - 4
        bot_y = y + kb[3] + 5
        prog = ease_out_cubic(swipe_progress)
        if prog > 0.01:
            wipe_w = int(round((kw_w + 12.0) * prog))
            sx0 = int(round(cur_x - 6))
            draw.rounded_rectangle(
                [sx0, top_y, sx0 + wipe_w, bot_y],
                radius=2,
                fill=(*swipe_rgb, int(round(alpha * 0.96))),
            )
        draw.text((int(round(cur_x)), y), keyword, font=font, fill=(*ink_rgb, alpha))
        cur_x += kw_w

    if suffix:
        draw.text((int(round(cur_x)), y), suffix, font=font, fill=(*ink_rgb, alpha))


# ---------------------------------------------------------------------------
# 1. torn_paper_list(tag, items, timestamps)
# ---------------------------------------------------------------------------
def torn_paper_list(
    tag: str,
    items: Sequence[Union[str, Dict[str, str]]],
    timestamps: Optional[Sequence[Any]] = None,
    duration: Optional[float] = None,
    title: Optional[str] = None,
    source: Optional[str] = None,
    fps: int = 25,
    size: Tuple[int, int] = (1920, 1080),
    pip_clip: Any = None,
    tilt: float = -1.0,
    min_hold_sec: float = 3.4,
):
    """Reveal numbered editorial points one by one with a left-to-right yellow highlighter wipe (#F7D117).

    Parameters
    ----------
    tag:
        Uppercase crimson header pill text (e.g. ``"WHO IS FIGHTING IT"`` or ``"KEY CHANGES"``).
    items:
        List of point strings (wrap highlighted keyword in ``*...*``, e.g. ``"Preparing *legal action*"``)
        or dicts ``{"text": "...", "highlight": "..."}``.
    timestamps:
        Reveal times in seconds or faster-whisper word/segment objects/dicts.
    """
    w, h = int(size[0]), int(size[1])
    clean_items: List[Tuple[str, str, str]] = []
    raw_strings: List[str] = []
    for it in items:
        if isinstance(it, dict):
            txt = str(it.get("text", "")).strip()
            hl = str(it.get("highlight", "")).strip()
            raw_strings.append(txt)
            if hl and hl in txt:
                idx = txt.index(hl)
                clean_items.append((txt[:idx], hl, txt[idx + len(hl) :]))
            else:
                clean_items.append(_split_highlight_segments(txt))
        else:
            s = str(it).strip()
            raw_strings.append(s)
            clean_items.append(_split_highlight_segments(s))

    n_items = len(clean_items)
    is_explicit_floats = bool(timestamps) and all(isinstance(x, (int, float)) for x in timestamps)
    trig_times = normalize_timestamps(timestamps, n_items, items=raw_strings)
    total_dur = float(duration) if duration is not None else max(6.8, (trig_times[-1] if trig_times else 1.0) + 3.6)
    # Ensure spoken word-stream timestamps never push the last bullet so late that viewers can't read the full list
    if trig_times and not is_explicit_floats and total_dur >= 5.5:
        max_last_t = max(0.85, total_dur - float(min_hold_sec) - 0.48)
        if trig_times[-1] > max_last_t:
            t0_first = min(0.32, trig_times[0])
            span_old = max(0.01, trig_times[-1] - trig_times[0])
            span_new = max(0.35, max_last_t - t0_first)
            trig_times = [
                round(t0_first + ((t_v - trig_times[0]) / span_old) * span_new, 3)
                for t_v in trig_times
            ]

    bg_arr = make_blueprint_grid_array(size=size, grid_px=48)

    # Leave generous room on the right if a circular PiP badge is present, hugging card height tightly to item count
    card_w = 1300 if pip_clip is not None else 1420
    has_title = bool((title or "").strip())
    top_block_h = 118 + (84 if has_title else 0)
    bot_block_h = 54 if source else 28
    max_rows_budget = 860 - (top_block_h + bot_block_h)
    if n_items <= 2:
        ideal_row_h = 104
    elif n_items == 3:
        ideal_row_h = 108
    elif n_items == 4:
        ideal_row_h = 98
    else:
        ideal_row_h = max(62, int((520 - (84 if has_title else 0)) / max(1, n_items)))
    row_h = max(50, min(ideal_row_h, max_rows_budget // max(1, n_items)))
    card_h = min(880, top_block_h + max(1, n_items) * row_h + bot_block_h)

    base_card, (pad_x, pad_y) = create_torn_paper_surface(card_w, card_h, seed=107 + n_items)
    d_base = ImageDraw.Draw(base_card)

    inner_x = pad_x + 58
    cur_y = pad_y + 46
    _, pill_h = draw_header_pill(d_base, inner_x, cur_y, tag, fill_rgb=RED_PILL_RGB, font_size=22)
    cur_y += pill_h + 24

    if has_title:
        t_txt = str(title).strip().upper()
        t_txt, f_title = fit_and_truncate_text(d_base, t_txt, "serif_bold", card_w - 116, start_size=54, min_size=26)
        d_base.text((inner_x, cur_y), t_txt, font=f_title, fill=(*INK_BLACK_RGB, 255))
        tb = d_base.textbbox((0, 0), t_txt, font=f_title)
        cur_y += (tb[3] - tb[1]) + 28

    rows_top_y = cur_y
    if source:
        f_src = get_editorial_font("sans_regular", 19)
        d_base.text(
            (inner_x, pad_y + card_h - 44),
            f"Source: {source.strip()}",
            font=f_src,
            fill=(*INK_MUTED_RGB, 225),
        )

    active_zone_w = (w - 260) if pip_clip is not None else w
    card_pos_x = max(84, (active_zone_w - card_w) // 2 + (18 if pip_clip is not None else 0)) - pad_x
    card_pos_y = (h - card_h) // 2 - pad_y - 12

    base_font_sz = 40 if n_items <= 4 else (34 if n_items <= 5 else 28)
    font_size_item = max(20, min(base_font_sz, row_h - 26))
    f_num = get_editorial_font("display_heavy", font_size_item + 2)
    f_chev = get_editorial_font("sans_bold", font_size_item - 2)

    def make_frame(t: float) -> np.ndarray:
        canvas = Image.fromarray(bg_arr).convert("RGBA")

        # Gentle card entrance during first 0.35s
        card_in = ease_out_cubic(t / 0.32)
        card_work = base_card.copy()
        d_card = ImageDraw.Draw(card_work)

        for idx, (pref, kw, suff) in enumerate(clean_items):
            t0 = trig_times[idx]
            if t < t0:
                continue
            dt = t - t0
            row_in = ease_out_cubic(dt / 0.24)
            swipe_p = clamp01((dt - 0.14) / 0.34)
            alpha = int(round(255 * row_in))
            slide_dx = int(round((1.0 - row_in) * 26))

            ry = rows_top_y + idx * row_h
            if idx > 0:
                rule_w = int(round((card_w - 116) * row_in))
                d_card.line(
                    [(inner_x, ry - 12), (inner_x + rule_w, ry - 12)],
                    fill=(20, 20, 20, int(round(34 * row_in))),
                    width=1,
                )

            # Numbered crimson badge + editorial chevron ('01 ›')
            num_str = f"{idx + 1:02d}"
            nx = inner_x + slide_dx
            ty = ry + max(4, (row_h - font_size_item - 18) // 2)
            d_card.text((nx, ty), num_str, font=f_num, fill=(*RED_PILL_RGB, alpha))
            d_card.text((nx + 54, ty + 2), ">", font=f_chev, fill=(*RED_PILL_RGB, alpha))

            full_line = f"{pref}{kw}{suff}"
            max_item_w = card_w - 210
            fitted_line, f_item = fit_and_truncate_text(d_card, full_line, "serif_bold", max_item_w, font_size_item, min_size=20)
            if fitted_line != full_line:
                pref_use, kw_use, suff_use = _split_highlight_segments(fitted_line)
            else:
                pref_use, kw_use, suff_use = pref, kw, suff
            _draw_highlighted_line(
                card_work,
                nx + 86,
                ty + 2,
                pref_use,
                kw_use,
                suff_use,
                font=f_item,
                swipe_progress=swipe_p,
                alpha=alpha,
            )

        if abs(tilt) > 0.05:
            card_work = card_work.rotate(tilt, resample=Image.Resampling.BICUBIC, expand=False)

        dy_enter = int(round((1.0 - card_in) * 34))
        if card_in < 0.999:
            a_ch = card_work.getchannel("A").point(lambda p: int(p * card_in))
            card_work.putalpha(a_ch)

        canvas.alpha_composite(card_work, dest=(card_pos_x, card_pos_y + dy_enter))
        return np.asarray(canvas.convert("RGB"))

    clip = _make_video_clip(make_frame, duration=total_dur, fps=fps)
    return _overlay_pip_if_present(clip, pip_clip, size=size)


# ---------------------------------------------------------------------------
# 2. counter_card(tag, start_val, end_val, prefix, suffix, draw_circle=True)
# ---------------------------------------------------------------------------
def _format_counter_number(val: float, is_float: bool, decimals: int = 1) -> str:
    if is_float:
        return f"{val:,.{decimals}f}"
    return f"{int(round(val)):,}"


def _draw_progressive_red_ellipse(
    draw: ImageDraw.ImageDraw,
    cx: float,
    cy: float,
    rx: float,
    ry: float,
    progress: float,
    color_rgb: Tuple[int, int, int] = RED_PILL_RGB,
):
    """Draw a hand-sketched editorial crimson ellipse progressively around `(cx, cy)`."""
    prog = ease_out_cubic(progress)
    if prog <= 0.01:
        return
    tilt_rad = math.radians(-3.5)
    cos_t, sin_t = math.cos(tilt_rad), math.sin(tilt_rad)

    # Two slightly offset strokes with 18-degree overshoot give an authentic editorial marker feel
    for pass_idx, (scale_x, scale_y, phase_deg, width) in enumerate(
        [(1.00, 1.00, -105.0, 6), (1.03, 0.96, -98.0, 3)]
    ):
        max_sweep = (382.0 if pass_idx == 0 else 350.0) * prog
        n_pts = max(6, int(max_sweep / 5.0))
        pts: List[Tuple[float, float]] = []
        for i in range(n_pts + 1):
            ang = math.radians(phase_deg + (max_sweep * i / float(n_pts)))
            # Subtle organic wobble so it looks hand-drawn rather than CAD-perfect
            wobble = 1.0 + 0.018 * math.sin(ang * 3.0 + pass_idx * 1.7)
            ex = rx * scale_x * wobble * math.cos(ang)
            ey = ry * scale_y * wobble * math.sin(ang)
            px = cx + ex * cos_t - ey * sin_t
            py = cy + ex * sin_t + ey * cos_t
            pts.append((px, py))
        if len(pts) >= 2:
            alpha = 242 if pass_idx == 0 else 165
            draw.line(pts, fill=(*color_rgb, alpha), width=width, joint="curve")


def counter_card(
    tag: str,
    start_val: Union[int, float],
    end_val: Union[int, float],
    prefix: str = "",
    suffix: str = "",
    draw_circle: bool = True,
    duration: float = 6.4,
    subtitle: str = "",
    source: str = "",
    before_tag: Optional[str] = None,
    before_value: Optional[str] = None,
    before_subtitle: Optional[str] = None,
    fps: int = 25,
    size: Tuple[int, int] = (1920, 1080),
    pip_clip: Any = None,
):
    """Animate a bold editorial number rolling with an ease-out curve and draw a red ellipse around the final value.

    Optionally renders a companion left-side ``BEFORE`` card with an animated crimson strike-through
    (matching the ``5 YEARS`` -> ``10 YEARS`` comparison at 0:46 in the reference video) when
    ``before_value`` is supplied.
    """
    w, h = int(size[0]), int(size[1])
    total_dur = max(2.2, float(duration))
    bg_arr = make_blueprint_grid_array(size=size, grid_px=48)

    is_float = (isinstance(start_val, float) and not float(start_val).is_integer()) or (
        isinstance(end_val, float) and not float(end_val).is_integer()
    )
    decimals = 2 if is_float and (abs(end_val - round(end_val, 1)) > 1e-4) else 1

    dual_mode = bool((before_value or "").strip())
    main_w = 640 if dual_mode else 980
    main_h = 540 if dual_mode else 520

    main_card_base, (mpad_x, mpad_y) = create_torn_paper_surface(main_w, main_h, seed=211)
    d_main_base = ImageDraw.Draw(main_card_base)
    _, pill_h = draw_header_pill(d_main_base, mpad_x + 54, mpad_y + 46, tag, fill_rgb=RED_PILL_RGB, font_size=22)

    sub_pref, sub_kw, sub_suff = _split_highlight_segments(subtitle) if subtitle else ("", "", "")

    left_card_rot: Optional[Image.Image] = None
    lpad_x, lpad_y = 0, 0
    if dual_mode:
        lcard, (lpad_x, lpad_y) = create_torn_paper_surface(560, 520, seed=193)
        dl = ImageDraw.Draw(lcard)
        draw_header_pill(dl, lpad_x + 48, lpad_y + 44, before_tag or "BEFORE", fill_rgb=SLATE_PILL_RGB, font_size=21)
        b_txt = str(before_value).strip()
        f_b = fit_editorial_font(dl, b_txt, "display_heavy", 464, start_size=122, min_size=54)
        bb = dl.textbbox((0, 0), b_txt, font=f_b)
        bx = lpad_x + 48
        by = lpad_y + 185
        dl.text((bx, by - bb[1]), b_txt, font=f_b, fill=(*INK_BLACK_RGB, 255))
        left_sub_txt = (
            re.sub(r"\*{1,2}", "", before_subtitle).strip()
            if before_subtitle is not None
            else ("Previous verified baseline" if subtitle else "")
        )
        if left_sub_txt:
            left_sub_fit, f_ls = fit_and_truncate_text(dl, left_sub_txt, "serif_bold", 464, start_size=28, min_size=19)
            dl.text((bx, lpad_y + 378), left_sub_fit, font=f_ls, fill=(*INK_MUTED_RGB, 235))
        left_card_rot = lcard

    roll_start = 0.25
    roll_dur = min(1.55, total_dur * 0.34)
    circle_start = roll_start + roll_dur * 0.88
    circle_dur = 0.62

    def make_frame(t: float) -> np.ndarray:
        canvas = Image.fromarray(bg_arr).convert("RGBA")

        # Companion BEFORE card with animated red diagonal strike-through
        if dual_mode and left_card_rot is not None:
            l_in = ease_out_cubic(t / 0.30)
            l_work = left_card_rot.copy()
            dl_w = ImageDraw.Draw(l_work)
            strike_p = ease_out_cubic((t - 0.55) / 0.35)
            if strike_p > 0.01:
                sx0, sy0 = lpad_x + 42, lpad_y + 295
                sx1 = sx0 + int(round(430 * strike_p))
                sy1 = sy0 - int(round(58 * strike_p))
                dl_w.line([(sx0, sy0), (sx1, sy1)], fill=(*RED_PILL_RGB, 245), width=10)
            l_rot = l_work.rotate(1.8, resample=Image.Resampling.BICUBIC, expand=False)
            lx = (148 if pip_clip is not None else 210) - lpad_x
            ly = (h - 520) // 2 - lpad_y + int(round((1.0 - l_in) * 30)) - 10
            canvas.alpha_composite(l_rot, dest=(lx, ly))

        # Rolling number card
        c_in = ease_out_cubic((t - (0.18 if dual_mode else 0.0)) / 0.32)
        if c_in > 0.001:
            roll_p = ease_out_cubic((t - roll_start) / roll_dur)
            cur_val = float(start_val) + (float(end_val) - float(start_val)) * roll_p
            val_str = f"{prefix}{_format_counter_number(cur_val, is_float, decimals)}{suffix}".strip()
            final_str = f"{prefix}{_format_counter_number(float(end_val), is_float, decimals)}{suffix}".strip()

            card_work = main_card_base.copy()
            dc = ImageDraw.Draw(card_work)

            max_num_w = main_w - 116
            f_big = fit_editorial_font(dc, final_str, "display_heavy", max_num_w, start_size=148, min_size=62)
            vb = dc.textbbox((0, 0), val_str, font=f_big)
            fb = dc.textbbox((0, 0), final_str, font=f_big)
            vw, vh = vb[2] - vb[0], vb[3] - vb[1]
            fw, fh = fb[2] - fb[0], fb[3] - fb[1]

            num_x = mpad_x + (54 if dual_mode else max(54, (main_w - fw) // 2))
            num_y = mpad_y + pill_h + 108
            dc.text((num_x - vb[0], num_y - vb[1]), val_str, font=f_big, fill=(*INK_BLACK_RGB, 255))

            if draw_circle and t >= circle_start:
                c_prog = clamp01((t - circle_start) / circle_dur)
                cx = num_x + fw * 0.50
                cy = num_y + fh * 0.52
                rx = min(main_w * 0.45, fw * 0.58 + 34.0)
                ry = fh * 0.66 + 22.0
                _draw_progressive_red_ellipse(dc, cx, cy, rx, ry, c_prog)

            if subtitle:
                f_sub = fit_editorial_font(
                    dc, f"{sub_pref}{sub_kw}{sub_suff}", "serif_bold", main_w - 108, start_size=34, min_size=20
                )
                sub_y = mpad_y + main_h - 112
                sub_x = mpad_x + (54 if dual_mode else max(54, (main_w - int(dc.textlength(f"{sub_pref}{sub_kw}{sub_suff}", font=f_sub))) // 2))
                swipe_p = clamp01((t - (roll_start + 0.35)) / 0.40)
                _draw_highlighted_line(card_work, sub_x, sub_y, sub_pref, sub_kw, sub_suff, f_sub, swipe_p)

            tilt_deg = -1.4 if dual_mode else 1.2
            card_rot = card_work.rotate(tilt_deg, resample=Image.Resampling.BICUBIC, expand=False)
            if c_in < 0.999:
                card_rot.putalpha(card_rot.getchannel("A").point(lambda p: int(p * c_in)))

            if dual_mode:
                mx = (774 if pip_clip is not None else 836) - mpad_x
            else:
                mx = ((w - 220 if pip_clip is not None else w) - main_w) // 2 - mpad_x
            my = (h - main_h) // 2 - mpad_y + int(round((1.0 - c_in) * 32)) - 10
            canvas.alpha_composite(card_rot, dest=(mx, my))

        if source:
            d_can = ImageDraw.Draw(canvas)
            f_src = get_editorial_font("sans_regular", 20)
            src_txt = f"Source: {source.strip()}"
            sb = d_can.textbbox((0, 0), src_txt, font=f_src)
            sx = 115 if dual_mode else max(80, ((w - 220 if pip_clip is not None else w) - (sb[2] - sb[0])) // 2)
            d_can.text((sx, h - 84), src_txt, font=f_src, fill=(240, 244, 245, 225))

        return np.asarray(canvas.convert("RGB"))

    clip = _make_video_clip(make_frame, duration=total_dur, fps=fps)
    return _overlay_pip_if_present(clip, pip_clip, size=size)


# ---------------------------------------------------------------------------
# 3. pinned_timeline(cards, timestamps)
# ---------------------------------------------------------------------------
def _parse_timeline_card(raw: Any, idx: int) -> Dict[str, str]:
    if isinstance(raw, dict):
        return {
            "tag": str(raw.get("tag", raw.get("date", f"STEP {idx + 1}"))).strip(),
            "title": str(raw.get("title", raw.get("headline", ""))).strip(),
            "body": str(raw.get("body", raw.get("sub", raw.get("text", "")))).strip(),
        }
    if isinstance(raw, (tuple, list)):
        if len(raw) >= 3:
            return {"tag": str(raw[0]).strip(), "title": str(raw[1]).strip(), "body": str(raw[2]).strip()}
        if len(raw) == 2:
            return {"tag": f"BEAT {idx + 1}", "title": str(raw[0]).strip(), "body": str(raw[1]).strip()}
    return {"tag": f"BEAT {idx + 1}", "title": str(raw).strip(), "body": ""}


def _wrap_editorial_lines(draw: ImageDraw.ImageDraw, text: str, font: ImageFont.FreeTypeFont, max_w: int) -> List[str]:
    words = (text or "").split()
    if not words:
        return []
    lines: List[str] = []
    cur = words[0]
    for wd in words[1:]:
        cand = f"{cur} {wd}"
        if draw.textlength(cand, font=font) <= max_w:
            cur = cand
        else:
            lines.append(cur)
            cur = wd
    lines.append(cur)
    return lines


def _draw_curved_red_string(
    draw: ImageDraw.ImageDraw,
    p0: Tuple[float, float],
    p1: Tuple[float, float],
    progress: float,
    sag: float = 54.0,
):
    """Draw a progressive quadratic-Bezier crimson string connecting two red push-pins."""
    prog = ease_in_out_cubic(progress)
    if prog <= 0.01:
        return
    mx = (p0[0] + p1[0]) * 0.5
    my = (p0[1] + p1[1]) * 0.5 + sag
    n_seg = max(8, int(44 * prog))
    pts: List[Tuple[float, float]] = []
    for i in range(n_seg + 1):
        u = (i / float(n_seg)) * prog
        omu = 1.0 - u
        bx = omu * omu * p0[0] + 2.0 * omu * u * mx + u * u * p1[0]
        by = omu * omu * p0[1] + 2.0 * omu * u * my + u * u * p1[1]
        pts.append((bx, by))
    if len(pts) >= 2:
        draw.line([(px + 2, py + 5) for px, py in pts], fill=(0, 0, 0, 110), width=6, joint="curve")
        draw.line(pts, fill=(*RED_PILL_RGB, 245), width=5, joint="curve")


def _draw_red_pushpin(draw: ImageDraw.ImageDraw, cx: float, cy: float, scale: float = 1.0):
    r = max(4.0, 13.0 * scale)
    draw.ellipse([cx - r + 3, cy - r + 5, cx + r + 3, cy + r + 5], fill=(0, 0, 0, 135))
    draw.ellipse([cx - r, cy - r, cx + r, cy + r], fill=(*RED_PILL_RGB, 255), outline=(120, 16, 16, 255), width=2)
    hr = max(2.0, r * 0.34)
    draw.ellipse([cx - r * 0.42, cy - r * 0.45, cx - r * 0.42 + hr * 2, cy - r * 0.45 + hr * 2], fill=(255, 195, 195, 215))


def pinned_timeline(
    cards: Sequence[Any],
    timestamps: Optional[Sequence[Any]] = None,
    duration: Optional[float] = None,
    tag: str = "",
    fps: int = 25,
    size: Tuple[int, int] = (1920, 1080),
    pip_clip: Any = None,
    min_hold_sec: float = 3.8,
):
    """Drop tilted cream torn-paper cards pinned with red dots and connect them sequentially with a curved red string."""
    w, h = int(size[0]), int(size[1])
    parsed = [_parse_timeline_card(c, i) for i, c in enumerate(cards)]
    n_cards = len(parsed)
    raw_labels = [f"{c['title']} {c['body']}".strip() for c in parsed]
    is_explicit_floats = bool(timestamps) and all(isinstance(x, (int, float)) for x in timestamps)
    trig_times = normalize_timestamps(timestamps, n_cards, items=raw_labels, default_start=0.25, default_step=0.95)
    total_dur = float(duration) if duration is not None else max(7.6, (trig_times[-1] if trig_times else 1.0) + 4.0)
    if trig_times and not is_explicit_floats and total_dur >= 6.0:
        max_last_t = max(0.95, total_dur - float(min_hold_sec) - 0.50)
        if trig_times[-1] > max_last_t:
            t0_first = min(0.30, trig_times[0])
            span_old = max(0.01, trig_times[-1] - trig_times[0])
            span_new = max(0.40, max_last_t - t0_first)
            trig_times = [
                round(t0_first + ((t_v - trig_times[0]) / span_old) * span_new, 3)
                for t_v in trig_times
            ]

    bg_arr = make_blueprint_grid_array(size=size, grid_px=48)

    usable_w = (w - 290) if (pip_clip is not None and n_cards <= 3) else (w - 160)
    left_margin = 98 if pip_clip is not None else 80
    gap = 34 if n_cards <= 3 else 22
    card_w = max(280, min(460, int((usable_w - gap * max(0, n_cards - 1)) / max(1, n_cards))))
    card_h = 340 if n_cards <= 3 else 315

    tilts = [-2.2, 1.7, -1.5, 2.0, -1.6]
    y_offsets = [-16, 22, -12, 20, -14]

    rendered_cards: List[Tuple[Image.Image, Tuple[int, int], Tuple[int, int], Tuple[float, float]]] = []
    total_row_w = n_cards * card_w + max(0, n_cards - 1) * gap
    start_x = left_margin + max(0, (usable_w - total_row_w) // 2)
    base_y = (h - card_h) // 2 + (16 if tag else -8)

    for idx, cinfo in enumerate(parsed):
        surf, (px, py) = create_torn_paper_surface(card_w, card_h, seed=313 + idx * 17, amp=4.2)
        ds = ImageDraw.Draw(surf)

        # Auto-shrink pill font if tag is wide so tags never clip or require mid-word slicing
        pill_lbl = (cinfo["tag"] or f"STEP {idx + 1}").strip().upper()
        pill_fsz = 19
        while pill_fsz > 13:
            if ds.textlength(pill_lbl, font=get_editorial_font("sans_bold", pill_fsz)) + 28 <= card_w - 64:
                break
            pill_fsz -= 1
        _, ph = draw_header_pill(ds, px + 32, py + 58, pill_lbl, fill_rgb=RED_PILL_RGB, font_size=pill_fsz, pad_x=14, pad_y=6)
        cy_txt = py + 58 + ph + 20

        if cinfo["title"]:
            t_clean = re.sub(r"\*{1,2}", "", cinfo["title"]).strip()
            t_sz = 33 if card_w >= 380 else 27
            f_t = get_editorial_font("serif_bold", t_sz)
            # Shrink headline font if any individual word exceeds card inner width so words never split/clip
            longest_w = max((len(wd) for wd in t_clean.split()), default=0)
            if longest_w > 0:
                while t_sz > 20 and any(ds.textlength(wd, font=f_t) > (card_w - 64) for wd in t_clean.split()):
                    t_sz -= 2
                    f_t = get_editorial_font("serif_bold", t_sz)
            t_lines = _wrap_editorial_lines(ds, t_clean, f_t, card_w - 64)[:2]
            line_step = t_sz + 9
            for si, ln in enumerate(t_lines):
                ln_fit, f_ln = fit_and_truncate_text(ds, ln, "serif_bold", card_w - 64, t_sz, min_size=19)
                if si == len(t_lines) - 1:
                    lp, lk, ls = _split_highlight_segments(ln_fit)
                    _draw_highlighted_line(surf, px + 32, cy_txt, lp, lk, ls, f_ln, swipe_progress=1.0)
                else:
                    ds.text((px + 32, cy_txt), ln_fit, font=f_ln, fill=(*INK_BLACK_RGB, 255))
                cy_txt += line_step
            cy_txt += 10

        if cinfo["body"]:
            b_clean = re.sub(r"\*{1,2}", "", cinfo["body"]).strip()
            f_b = get_editorial_font("serif_regular", 26 if card_w >= 380 else 22)
            for ln in _wrap_editorial_lines(ds, b_clean, f_b, card_w - 64)[:4]:
                ds.text((px + 32, cy_txt), ln, font=f_b, fill=(*INK_MUTED_RGB, 240))
                cy_txt += 34

        rot_deg = tilts[idx % len(tilts)]
        surf_rot = surf.rotate(rot_deg, resample=Image.Resampling.BICUBIC, expand=False)

        cx_card = start_x + idx * (card_w + gap)
        cy_card = base_y + y_offsets[idx % len(y_offsets)]
        pin_pt = (float(cx_card + card_w * 0.5), float(cy_card + 6))
        rendered_cards.append((surf_rot, (cx_card - px, cy_card - py), (px, py), pin_pt))

    def make_frame(t: float) -> np.ndarray:
        canvas = Image.fromarray(bg_arr).convert("RGBA")
        d_can = ImageDraw.Draw(canvas)

        if tag:
            draw_header_pill(d_can, start_x, 56, tag, fill_rgb=RED_PILL_RGB, font_size=22)

        # 1. Place dropped cards first
        for idx, (surf_rot, (dx, dy), _, _) in enumerate(rendered_cards):
            t0 = trig_times[idx]
            if t < t0:
                continue
            drop_p = ease_out_back(min(1.0, (t - t0) / 0.30), overshoot=1.05)
            fade_p = ease_out_cubic((t - t0) / 0.20)
            drop_dy = int(round((1.0 - clamp01(drop_p)) * -52))
            c_img = surf_rot
            if fade_p < 0.999:
                c_img = surf_rot.copy()
                c_img.putalpha(c_img.getchannel("A").point(lambda p: int(p * fade_p)))
            canvas.alpha_composite(c_img, dest=(dx, dy + drop_dy))

        # 2. Draw sequential curved red strings + crimson push-pin dots on top
        d_top = ImageDraw.Draw(canvas)
        for idx in range(1, n_cards):
            t_cur = trig_times[idx]
            if t < t_cur + 0.08:
                continue
            str_p = clamp01((t - (t_cur + 0.08)) / 0.42)
            _draw_curved_red_string(
                d_top,
                rendered_cards[idx - 1][3],
                rendered_cards[idx][3],
                progress=str_p,
                sag=18.0,
            )

        for idx, (_, _, _, pin_pt) in enumerate(rendered_cards):
            t0 = trig_times[idx]
            if t < t0 + 0.05:
                continue
            pin_s = ease_out_back(min(1.0, (t - (t0 + 0.05)) / 0.22), overshoot=1.25)
            _draw_red_pushpin(d_top, pin_pt[0], pin_pt[1], scale=max(0.2, pin_s))

        return np.asarray(canvas.convert("RGB"))

    clip = _make_video_clip(make_frame, duration=total_dur, fps=fps)
    return _overlay_pip_if_present(clip, pip_clip, size=size)


# ---------------------------------------------------------------------------
# 4. pip_circle(video_clip, size=240, border_color='#F7D117')
# ---------------------------------------------------------------------------
def pip_circle(
    video_clip: Any,
    size: int = 246,
    border_color: str = HEX_YELLOW_SWIPE,
    inner_border_color: str = HEX_RED_PILL,
    margin: Tuple[int, int] = (52, 58),
    canvas_size: Tuple[int, int] = (1920, 1080),
    corner: str = "bottom-right",
):
    """Mask a MuseTalk presenter clip into a circular PiP badge with a yellow ring in the bottom-right corner.

    Includes the Rimaz VLOG signature double-ring accent (outer #F7D117 yellow ring + crisp inner #C82828 ring)
    and soft ambient drop shadow, returning a positioned MoviePy clip ready for ``CompositeVideoClip``.
    """
    diam = max(80, int(size))
    outer_w = max(5, int(round(diam * 0.026)))
    inner_w = max(2, int(round(diam * 0.011)))
    pad = 18  # room for soft drop shadow without clipping
    box = diam + pad * 2

    outer_rgb = hex_to_rgb(border_color)
    inner_rgb = hex_to_rgb(inner_border_color) if inner_border_color else outer_rgb

    # Precompute supersampled circular face mask, ring overlay, and total alpha mask
    ss = 2
    hi = box * ss
    cx = cy = hi // 2
    r_outer = (diam * ss) // 2
    r_inner_ring = r_outer - outer_w * ss
    r_face = r_inner_ring - inner_w * ss

    face_mask_hi = Image.new("L", (hi, hi), 0)
    ImageDraw.Draw(face_mask_hi).ellipse([cx - r_face, cy - r_face, cx + r_face, cy + r_face], fill=255)
    face_mask = face_mask_hi.resize((box, box), Image.Resampling.LANCZOS)

    # Ring + drop shadow static RGBA overlay
    ring_hi = Image.new("RGBA", (hi, hi), (0, 0, 0, 0))
    dr = ImageDraw.Draw(ring_hi)
    dr.ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], fill=(*outer_rgb, 255))
    dr.ellipse([cx - r_inner_ring, cy - r_inner_ring, cx + r_inner_ring, cy + r_inner_ring], fill=(*inner_rgb, 255))
    # Punch transparent center for presenter video
    punch = Image.new("L", (hi, hi), 255)
    ImageDraw.Draw(punch).ellipse([cx - r_face, cy - r_face, cx + r_face, cy + r_face], fill=0)
    ring_hi.putalpha(ImageChops.multiply(ring_hi.getchannel("A"), punch))
    ring_rgba = ring_hi.resize((box, box), Image.Resampling.LANCZOS)

    shadow_disc_hi = Image.new("L", (hi, hi), 0)
    ImageDraw.Draw(shadow_disc_hi).ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], fill=170)
    shadow_disc = (
        ImageChops.offset(shadow_disc_hi.resize((box, box), Image.Resampling.LANCZOS), 3, 7)
        .filter(ImageFilter.GaussianBlur(radius=7))
    )

    shadow_rgba = Image.new("RGBA", (box, box), (2, 10, 14, 0))
    shadow_rgba.putalpha(shadow_disc)

    dur = float(getattr(video_clip, "duration", 5.0) or 5.0)
    fps = int(round(getattr(video_clip, "fps", 25) or 25))

    def _render_rgba(t: float) -> Image.Image:
        t_clamped = max(0.0, min(dur - 1e-3, float(t)))
        raw_frame = video_clip.get_frame(t_clamped)
        im = Image.fromarray(raw_frame.astype(np.uint8)).convert("RGB")
        iw, ih = im.size
        # Tight ~1.67x head-and-shoulders close-up on 16:9 studio Cam 2 clips (face centered at cx ≈ 0.612, cy ≈ 0.35)
        if iw >= int(ih * 1.45):
            side = max(80, int(round(ih * 0.60)))
            focus_x = int(round(iw * 0.612))
            focus_y = int(round(ih * 0.35))
            left = max(0, min(iw - side, focus_x - side // 2))
            top = max(0, min(ih - side, focus_y - int(round(side * 0.45))))
        else:
            side = min(iw, ih)
            left = (iw - side) // 2
            top = max(0, int((ih - side) * 0.32))
        cropped = im.crop((left, top, left + side, top + side)).resize(
            (diam, diam), Image.Resampling.LANCZOS
        )

        frame_rgba = shadow_rgba.copy()
        face_layer = Image.new("RGBA", (box, box), (12, 28, 34, 255))
        face_layer.paste(cropped.convert("RGBA"), (pad, pad))
        frame_rgba.paste(face_layer, (0, 0), face_mask)
        frame_rgba.alpha_composite(ring_rgba)
        return frame_rgba

    def make_rgb(t: float) -> np.ndarray:
        return np.asarray(_render_rgba(t).convert("RGB"))

    solid_disc_hi = Image.new("L", (hi, hi), 0)
    ImageDraw.Draw(solid_disc_hi).ellipse([cx - r_outer, cy - r_outer, cx + r_outer, cy + r_outer], fill=255)
    solid_disc = solid_disc_hi.resize((box, box), Image.Resampling.LANCZOS)
    combined_alpha = ImageChops.lighter(shadow_disc, solid_disc)
    static_mask_float = np.asarray(combined_alpha, dtype=np.float32) / 255.0

    def make_static_mask(_t: float) -> np.ndarray:
        return static_mask_float

    rgb_clip = _make_video_clip(make_rgb, duration=dur, fps=fps, is_mask=False)
    mask_clip = _make_video_clip(make_static_mask, duration=dur, fps=fps, is_mask=True)
    badged = _with_mask(rgb_clip, mask_clip)

    cw, ch = int(canvas_size[0]), int(canvas_size[1])
    mx, my = int(margin[0]), int(margin[1])
    corner_norm = (corner or "bottom-right").strip().lower()
    if corner_norm == "bottom-left":
        pos = (mx - pad, ch - diam - my - pad)
    elif corner_norm == "top-right":
        pos = (cw - diam - mx - pad, my - pad)
    elif corner_norm == "top-left":
        pos = (mx - pad, my - pad)
    else:
        pos = (cw - diam - mx - pad, ch - diam - my - pad)

    return _with_position(badged, pos)


__all__ = [
    "HEX_BG_TEAL",
    "HEX_CREAM_PAPER",
    "HEX_RED_PILL",
    "HEX_YELLOW_SWIPE",
    "make_blueprint_grid_array",
    "create_torn_paper_surface",
    "normalize_timestamps",
    "torn_paper_list",
    "counter_card",
    "pinned_timeline",
    "pip_circle",
]

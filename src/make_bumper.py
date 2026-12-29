"""Standalone 3-second 16:9 (1920x1080, 25fps) newsroom intro bumper generator (Pillow + MoviePy).

Renders to `assets/news_bumper.mp4` by default:
- Background: Dark teal blueprint grid (#0E2832) with faint 48px grid lines and a subtle moving scanline sweep.
- (0.0s - 0.6s): Thin crimson horizontal bar (#C82828) slides in fast from the left across the center with a
  cream torn-paper tag strip (#F4EFE6) behind it.
- (0.6s - 1.8s): Bold editorial headline text snaps onto the center strip: "THE ONE TECHIE TAMIL", with a
  yellow highlighter swipe (#F7D117) drawing left-to-right underneath it and a small top pill reading
  "UK & TECH DECODED".
- (1.8s - 3.0s): Holds briefly with a subtle zoom-in (1.00x -> 1.04x) and fades out cleanly via alpha so it
  overlays smoothly onto the cold open or chapter transitions.
- Optional SFX hooks: automatically mixes `assets/whoosh.wav` at 0.0s and `assets/hit.wav` at 0.6s if present.
"""

from __future__ import annotations

import argparse
import os
import sys
from typing import List, Optional, Tuple

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

try:
    from moviepy import AudioFileClip, CompositeAudioClip
except ImportError:  # MoviePy 1.x fallback
    from moviepy.editor import AudioFileClip, CompositeAudioClip  # type: ignore

from src.editorial_cards import (
    CREAM_PAPER_RGB,
    INK_BLACK_RGB,
    INK_MUTED_RGB,
    RED_PILL_RGB,
    YELLOW_SWIPE_RGB,
    _make_video_clip,
    _with_duration,
    _with_mask,
    _with_start,
    clamp01,
    create_torn_paper_surface,
    draw_header_pill,
    ease_out_back,
    ease_out_cubic,
    fit_editorial_font,
    get_editorial_font,
    make_blueprint_grid_array,
)


def _with_audio(clip, audio_clip):
    if hasattr(clip, "with_audio"):
        return clip.with_audio(audio_clip)
    return clip.set_audio(audio_clip)


def _subclip_audio(aclip, t_start: float, t_end: float):
    if hasattr(aclip, "subclipped"):
        return aclip.subclipped(t_start, t_end)
    return aclip.subclip(t_start, t_end)


def build_news_bumper_clip(
    duration: float = 3.0,
    fps: int = 25,
    size: Tuple[int, int] = (1920, 1080),
    headline: str = "THE ONE TECHIE TAMIL",
    top_pill: str = "UK & TECH DECODED",
    whoosh_path: Optional[str] = None,
    hit_path: Optional[str] = None,
):
    """Build the 3.0s 16:9 newsroom intro bumper MoviePy VideoClip (with alpha fade-out mask & optional SFX)."""
    w, h = int(size[0]), int(size[1])
    total_dur = max(1.5, float(duration))
    base_grid = make_blueprint_grid_array(size=(w, h), grid_px=48)

    # Prebuild the tactile cream torn-paper center strip (#F4EFE6)
    strip_w, strip_h = 1360, 276
    strip_surf, (spad_x, spad_y) = create_torn_paper_surface(
        strip_w,
        strip_h,
        seed=509,
        amp=5.2,
        paper_rgb=CREAM_PAPER_RGB,
        shadow_blur=16,
        shadow_offset=(10, 18),
    )

    # Pre-draw fine newspaper masthead double-rule inside the cream strip (Vox / Rimaz broadsheet touch)
    ds_base = ImageDraw.Draw(strip_surf)
    rule_x0, rule_x1 = spad_x + 48, spad_x + strip_w - 48
    ds_base.line([(rule_x0, spad_y + 48), (rule_x1, spad_y + 48)], fill=(20, 20, 20, 55), width=2)
    ds_base.line([(rule_x0, spad_y + 53), (rule_x1, spad_y + 53)], fill=(20, 20, 20, 30), width=1)
    ds_base.line([(rule_x0, spad_y + strip_h - 38), (rule_x1, spad_y + strip_h - 38)], fill=(20, 20, 20, 42), width=1)

    f_meta = get_editorial_font("sans_bold", 16)
    ds_base.text((rule_x0, spad_y + 24), "EDITORIAL BRIEFING", font=f_meta, fill=(*INK_MUTED_RGB, 210))
    ed_right = "VERIFIED REPORT"
    eb = ds_base.textbbox((0, 0), ed_right, font=f_meta)
    ds_base.text((rule_x1 - (eb[2] - eb[0]), spad_y + 24), ed_right, font=f_meta, fill=(*INK_MUTED_RGB, 210))

    # Precompute subtle horizontal scanline modulation pattern
    yy = np.arange(h, dtype=np.float32)[:, None]

    def _alpha_at(t: float) -> float:
        # Clean alpha fade-out across final 0.70s (2.30s -> 3.00s) for smooth cold-open / chapter overlay
        fade_start = max(1.85, total_dur - 0.70)
        if t <= fade_start:
            return 1.0
        return clamp01(1.0 - ease_out_cubic((t - fade_start) / max(0.05, total_dur - fade_start)))

    def _render_rgba(t: float) -> Tuple[np.ndarray, float]:
        # 1) Dark teal blueprint grid + subtle moving scanline sweep
        bg = base_grid.astype(np.float32)
        sweep_y = ((t / total_dur) * (h + 360.0)) - 180.0
        band = np.exp(-0.5 * ((yy - sweep_y) / 68.0) ** 2)  # soft moving scan beam
        fine_lines = (0.5 + 0.5 * np.sin(yy * 1.57)) * 0.025
        lift = (band * 0.14 + fine_lines)[..., None]
        bg[..., 0] = bg[..., 0] + 18.0 * lift[..., 0]
        bg[..., 1] = bg[..., 1] + 52.0 * lift[..., 0]
        bg[..., 2] = bg[..., 2] + 64.0 * lift[..., 0]

        canvas = Image.fromarray(np.clip(bg, 0, 255).astype(np.uint8)).convert("RGBA")

        # 2) Phase 1 (0.0s - 0.6s): Cream torn-paper strip + thin crimson horizontal bar slide in fast from left
        strip_p = ease_out_cubic(t / 0.52)
        bar_p = ease_out_cubic(t / 0.46)

        strip_work = strip_surf.copy()
        d_strip = ImageDraw.Draw(strip_work)

        # Phase 2 (0.6s - 1.8s): Headline snaps in + yellow highlighter swipe draws L->R + top pill
        if t >= 0.58:
            snap_p = ease_out_back(min(1.0, (t - 0.58) / 0.22), overshoot=1.18)
            txt_alpha = int(round(255 * clamp01((t - 0.58) / 0.12)))

            # Bold editorial headline on dark crimson/charcoal contrast plaque + yellow swipe underneath
            hl_txt = headline.strip().upper()
            f_hl = fit_editorial_font(d_strip, hl_txt, "serif_bold", strip_w - 130, start_size=74, min_size=40)
            hb = d_strip.textbbox((0, 0), hl_txt, font=f_hl)
            hw, hh = hb[2] - hb[0], hb[3] - hb[1]
            hx = spad_x + (strip_w - hw) // 2
            hy = spad_y + (strip_h - hh) // 2 - 4 + int(round((1.0 - clamp01(snap_p)) * 12))

            # Left-to-right yellow highlighter swipe (#F7D117) underneath headline
            swipe_p = ease_out_cubic((t - 0.66) / 0.62)
            if swipe_p > 0.01:
                sw_w = int(round((hw + 36) * swipe_p))
                sx0 = hx - 18
                sy0 = hy + hh - 6
                d_strip.rounded_rectangle(
                    [sx0, sy0, sx0 + sw_w, sy0 + 22],
                    radius=2,
                    fill=(*YELLOW_SWIPE_RGB, 248),
                )

            # High-contrast dark ink drop + warm cream/editorial headline lettering
            # Dark ink plate behind headline so bold white/yellow editorial text & black newsprint both pop crisply
            plate_x0, plate_y0 = hx - 24, hy - 14
            plate_x1, plate_y1 = hx + hw + 24, hy + hh + 6
            d_strip.rounded_rectangle([plate_x0, plate_y0, plate_x1, plate_y1], radius=3, fill=(*INK_BLACK_RGB, txt_alpha))

            # Split last word ("TAMIL") in #F7D117 yellow, main words in crisp white (matches spec: white/yellow headline)
            parts = hl_txt.rsplit(" ", 1)
            if len(parts) == 2:
                lead_txt = parts[0] + " "
                tail_txt = parts[1]
                lead_w = d_strip.textlength(lead_txt, font=f_hl)
                d_strip.text((hx - hb[0], hy - hb[1]), lead_txt, font=f_hl, fill=(255, 255, 255, txt_alpha))
                d_strip.text(
                    (int(round(hx - hb[0] + lead_w)), hy - hb[1]),
                    tail_txt,
                    font=f_hl,
                    fill=(*YELLOW_SWIPE_RGB, txt_alpha),
                )
            else:
                d_strip.text((hx - hb[0], hy - hb[1]), hl_txt, font=f_hl, fill=(255, 255, 255, txt_alpha))

        # Slight editorial tilt (-1.0 deg) on the torn-paper strip
        strip_rot = strip_work.rotate(-1.0, resample=Image.Resampling.BICUBIC, expand=False)
        target_sx = (w - strip_w) // 2 - spad_x
        target_sy = (h - strip_h) // 2 - spad_y + 10
        cur_sx = int(round(-strip_w - 120 + (target_sx - (-strip_w - 120)) * strip_p))
        canvas.alpha_composite(strip_rot, dest=(cur_sx, target_sy))

        # Thin crimson horizontal bar (#C82828) sliding fast across center
        d_can = ImageDraw.Draw(canvas)
        bar_w = int(round(w * bar_p))
        bar_y = (h // 2) - strip_h // 2 + 2
        if bar_w > 0:
            d_can.rectangle([0, bar_y, bar_w, bar_y + 10], fill=(*RED_PILL_RGB, 248))
            # Accent lower hairline bar
            bot_bar_w = int(round((strip_w + 140) * ease_out_cubic(max(0.0, (t - 0.08) / 0.50))))
            if bot_bar_w > 0:
                bx0 = max(0, (w - strip_w) // 2 - 70)
                by1 = (h // 2) + strip_h // 2 + 12
                d_can.rectangle([bx0, by1, bx0 + bot_bar_w, by1 + 6], fill=(*RED_PILL_RGB, 230))

        # Small top pill reading "UK & TECH DECODED" snapping in at 0.6s
        if t >= 0.60:
            pill_in = ease_out_back(min(1.0, (t - 0.60) / 0.24), overshoot=1.15)
            pill_x = (w - strip_w) // 2 + 36
            pill_y = bar_y - 46 + int(round((1.0 - clamp01(pill_in)) * 16))
            draw_header_pill(
                d_can,
                pill_x,
                pill_y,
                top_pill,
                fill_rgb=RED_PILL_RGB,
                font_size=22,
                pad_x=20,
                pad_y=9,
            )

        # 3) Phase 3 (1.8s - 3.0s): Subtle zoom-in (1.00x -> 1.04x) + clean alpha fade-out
        if t > 1.80:
            zoom_p = ease_out_cubic((t - 1.80) / max(0.1, total_dur - 1.80))
            zoom = 1.0 + 0.04 * zoom_p
            crop_w = w / zoom
            crop_h = h / zoom
            cx0 = (w - crop_w) * 0.5
            cy0 = (h - crop_h) * 0.5
            canvas = canvas.resize(
                (w, h),
                resample=Image.Resampling.BICUBIC,
                box=(cx0, cy0, cx0 + crop_w, cy0 + crop_h),
            )

        alpha_val = _alpha_at(t)
        rgb_arr = np.asarray(canvas.convert("RGB"), dtype=np.float32)
        # Premultiply RGB by alpha so standalone MP4 export fades cleanly to black while mask carries true alpha
        if alpha_val < 0.999:
            rgb_arr = rgb_arr * alpha_val
        return np.clip(rgb_arr, 0, 255).astype(np.uint8), alpha_val

    def make_rgb(t: float) -> np.ndarray:
        rgb, _ = _render_rgba(t)
        return rgb

    def make_mask(t: float) -> np.ndarray:
        a = _alpha_at(t)
        return np.full((h, w), a, dtype=np.float32)

    rgb_clip = _make_video_clip(make_rgb, duration=total_dur, fps=fps, is_mask=False)
    mask_clip = _make_video_clip(make_mask, duration=total_dur, fps=fps, is_mask=True)
    bumper = _with_mask(rgb_clip, mask_clip)

    # Optional SFX hooks (`assets/whoosh.wav` at 0.0s, `assets/hit.wav` at 0.6s)
    w_file = whoosh_path or os.path.join(REPO_ROOT, "assets", "whoosh.wav")
    h_file = hit_path or os.path.join(REPO_ROOT, "assets", "hit.wav")
    sfx_layers: List = []
    for sfx_path, start_t in ((w_file, 0.0), (h_file, 0.6)):
        if sfx_path and os.path.isfile(sfx_path):
            try:
                ac = AudioFileClip(sfx_path)
                rem = max(0.05, total_dur - start_t)
                if getattr(ac, "duration", 0.0) and ac.duration > rem:
                    ac = _subclip_audio(ac, 0.0, rem)
                sfx_layers.append(_with_start(ac, start_t))
            except Exception as exc:
                print(f"[make_bumper] Optional SFX skipped ({sfx_path}): {exc}")

    if sfx_layers:
        comp_audio = _with_duration(CompositeAudioClip(sfx_layers), total_dur)
        bumper = _with_audio(bumper, comp_audio)

    return bumper


def render_news_bumper(
    output_path: Optional[str] = None,
    duration: float = 3.0,
    fps: int = 25,
) -> str:
    """Render and write `assets/news_bumper.mp4` (1920x1080, 25fps)."""
    out = output_path or os.path.join(REPO_ROOT, "assets", "news_bumper.mp4")
    os.makedirs(os.path.dirname(os.path.abspath(out)), exist_ok=True)
    clip = build_news_bumper_clip(duration=duration, fps=fps)
    try:
        has_audio = getattr(clip, "audio", None) is not None
        clip.write_videofile(
            out,
            fps=fps,
            codec="libx264",
            audio=has_audio,
            audio_codec="aac" if has_audio else None,
            preset="medium",
            ffmpeg_params=["-pix_fmt", "yuv420p", "-movflags", "+faststart"],
            logger=None,
        )
    finally:
        try:
            clip.close()
        except Exception:
            pass
    return out


def main() -> int:
    parser = argparse.ArgumentParser(description="Render 3s 16:9 Vox/newspaper newsroom intro bumper.")
    parser.add_argument(
        "--output",
        default=os.path.join(REPO_ROOT, "assets", "news_bumper.mp4"),
        help="Destination MP4 path (default: assets/news_bumper.mp4)",
    )
    parser.add_argument("--duration", type=float, default=3.0, help="Bumper duration in seconds (default: 3.0)")
    parser.add_argument("--fps", type=int, default=25, help="Frame rate (default: 25)")
    args = parser.parse_args()

    saved = render_news_bumper(output_path=args.output, duration=args.duration, fps=args.fps)
    print(f"[✓] Rendered 3s newsroom bumper -> {saved}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

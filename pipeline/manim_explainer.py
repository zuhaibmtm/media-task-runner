"""manim_explainer.py - CPU-only 16:9 Manim 2D documentary explainer clip generator.

Generates short (5-6s, 1920x1080, 24fps) dark-mode animated comparison bars and
step-by-step milestone cards from scene callouts/facts to break up long B-roll repeats.
Fails gracefully (returns None) if `manim` is not installed.
"""
import importlib.util
import json
import os
import re
import shutil
import subprocess
import sys
import tempfile

import imageio_ffmpeg


def is_manim_available() -> bool:
    return importlib.util.find_spec("manim") is not None


def _clean_ascii_label(txt: str, max_len: int = 34) -> str:
    s = re.sub(r"[^\x20-\x7E]+", " ", str(txt or "")).strip()
    s = re.sub(r"\s+", " ", s)
    return s[:max_len].strip()


def render_manim_comparison_clip(
    out_mp4: str,
    title: str,
    items: list,
    footer: str = "",
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 animated Manim bar-comparison clip.

    `items`: list of `(label, value_str, fraction_0_to_1, hex_color)` (2 to 4 items).
    Returns `out_mp4` on success, or "" if Manim is unavailable or rendering fails.
    """
    if not is_manim_available():
        return ""
    clean_items = []
    for lbl, val, frac, col in (items or [])[:4]:
        l_c = _clean_ascii_label(lbl, 26) or "METRIC"
        v_c = _clean_ascii_label(val, 14) or ""
        f_c = max(0.15, min(1.0, float(frac or 0.5)))
        c_c = str(col or "#38BDF8")
        clean_items.append((l_c, v_c, f_c, c_c))
    if len(clean_items) < 2:
        return ""

    t_c = _clean_ascii_label(title, 38) or "KEY DATA COMPARISON"
    f_c_txt = _clean_ascii_label(footer, 40)

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_doc_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")

    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump(
                {
                    "title": t_c,
                    "items": clean_items,
                    "footer": f_c_txt,
                    "width": int(width),
                    "height": int(height),
                    "fps": int(fps),
                },
                df,
            )

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocComparisonScene(Scene):
    def construct(self):
        title = Text(_CFG["title"], font_size=36, weight=BOLD, color="#F8FAFC")
        title.to_edge(UP, buff=0.55)
        if title.width > 11.5:
            title.set_width(11.5)
        underline = Line(LEFT * 3.8, RIGHT * 3.8, color="#38BDF8", stroke_width=4).next_to(title, DOWN, buff=0.18)
        self.play(FadeIn(title, shift=DOWN * 0.18), Create(underline), run_time=0.55)

        rows = VGroup()
        for lbl_s, val_s, frac, col in _CFG["items"]:
            lbl = Text(lbl_s, font_size=23, weight=BOLD, color="#CBD5E1")
            if lbl.width > 3.5:
                lbl.set_width(3.5)
            bar_bg = RoundedRectangle(
                corner_radius=0.12, width=6.4, height=0.60,
                fill_color="#111827", fill_opacity=1.0,
                stroke_color="#1E293B", stroke_width=2,
            )
            bar_fg = RoundedRectangle(
                corner_radius=0.12, width=max(0.6, 6.4 * frac), height=0.60,
                fill_color=col, fill_opacity=0.92, stroke_width=0,
            )
            bar_fg.align_to(bar_bg, LEFT)
            val_txt = Text(val_s, font_size=25, weight=BOLD, color="#FFFFFF")
            if val_txt.width > 2.2:
                val_txt.set_width(2.2)
            val_txt.next_to(bar_bg, RIGHT, buff=0.32)
            lbl.next_to(bar_bg, LEFT, buff=0.38)
            rows.add(VGroup(lbl, bar_bg, bar_fg, val_txt))

        rows.arrange(DOWN, buff=0.52, aligned_edge=LEFT).move_to(DOWN * 0.28)
        for row in rows:
            lbl, bar_bg, bar_fg, val_txt = row
            self.play(
                FadeIn(lbl, shift=RIGHT * 0.18),
                FadeIn(bar_bg),
                GrowFromEdge(bar_fg, LEFT),
                FadeIn(val_txt, shift=LEFT * 0.15),
                run_time=0.80,
            )

        if _CFG.get("footer"):
            ft = Text(_CFG["footer"], font_size=25, weight=BOLD, color="#FBBF24")
            if ft.width > 10.5:
                ft.set_width(10.5)
            ft.to_edge(DOWN, buff=0.45)
            self.play(FadeIn(ft, scale=1.06), run_time=0.45)
        self.wait(1.3)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)

        env = os.environ.copy()
        ff_dir = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe())
        env["PATH"] = ff_dir + os.pathsep + env.get("PATH", "")

        cmd = [
            sys.executable, "-m", "manim",
            "--disable_caching",
            "-q", "h" if width >= 1920 else "l",
            "--media_dir", media_dir,
            "-o", "doc_clip.mp4",
            script_path,
            "DocComparisonScene",
        ]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            print(f"Note: Manim render skipped ({res.returncode}): {res.stderr[-250:]}")
            return ""

        found = ""
        for root, _dirs, files in os.walk(media_dir):
            if "doc_clip.mp4" in files:
                found = os.path.join(root, "doc_clip.mp4")
                break
        if found and os.path.exists(found):
            shutil.copy2(found, out_mp4)
            return out_mp4
        return ""
    except Exception as e:
        print(f"Note: Manim render skipped ({e})")
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)

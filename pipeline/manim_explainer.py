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
    s = re.sub(r"[^\x20-\x7E£€₹•–—]+", " ", str(txt or "")).strip()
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


def render_manim_timeline_clip(
    out_mp4: str,
    title: str,
    milestones: list,
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 animated Manim policy/history timeline clip.

    `milestones`: list of `(year_str, short_label, hex_color)` (2 to 4 items).
    """
    if not is_manim_available():
        return ""
    clean_ms = []
    for yr, desc, col in (milestones or [])[:4]:
        y_c = _clean_ascii_label(yr, 10) or "YEAR"
        d_c = _clean_ascii_label(desc, 18) or "UPDATE"
        clean_ms.append((y_c, d_c, str(col or "#38BDF8")))
    if len(clean_ms) < 2:
        return ""

    t_c = _clean_ascii_label(title, 38) or "POLICY TIMELINE"
    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_tl_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"title": t_c, "milestones": clean_ms, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocTimelineScene(Scene):
    def construct(self):
        title = Text(_CFG["title"], font_size=36, weight=BOLD, color="#F8FAFC").to_edge(UP, buff=0.55)
        if title.width > 11.5:
            title.set_width(11.5)
        sub_line = Line(LEFT * 3.5, RIGHT * 3.5, color="#38BDF8", stroke_width=4).next_to(title, DOWN, buff=0.16)
        self.play(FadeIn(title, shift=DOWN * 0.18), Create(sub_line), run_time=0.45)

        track = Line(LEFT * 4.8, RIGHT * 4.8, color="#1E293B", stroke_width=8).shift(DOWN * 0.1)
        self.play(Create(track), run_time=0.35)

        ms = _CFG["milestones"]
        n = len(ms)
        xs = [-4.0 + i * (8.0 / max(1, n - 1)) for i in range(n)]
        prev_x = -4.8
        for (yr, desc, col), x in zip(ms, xs):
            seg = Line([prev_x, -0.1, 0], [x, -0.1, 0], color=col, stroke_width=8)
            dot = Dot([x, -0.1, 0], radius=0.22, color=col)
            ring = Circle(radius=0.34, color=col, stroke_width=3).move_to([x, -0.1, 0])
            yr_t = Text(yr, font_size=30, weight=BOLD, color="#FFFFFF").next_to(ring, UP, buff=0.30)
            ds_t = Text(desc, font_size=21, weight=BOLD, color=col).next_to(ring, DOWN, buff=0.32)
            if ds_t.width > 3.0:
                ds_t.set_width(3.0)
            self.play(Create(seg), GrowFromCenter(dot), Create(ring), FadeIn(yr_t, shift=DOWN * 0.15), FadeIn(ds_t, shift=UP * 0.15), run_time=0.72)
            prev_x = x
        self.wait(1.0)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "tl_clip.mp4", script_path, "DocTimelineScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "tl_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "tl_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_manim_highlighter_clip(
    out_mp4: str,
    brief_header: str,
    lead_line: str,
    highlight_line: str,
    sub_line: str = "",
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 dark-glass official brief card with an animated yellow highlighter sweep."""
    if not is_manim_available() or not highlight_line:
        return ""
    h_c = _clean_ascii_label(brief_header, 38) or "OFFICIAL POLICY BRIEF"
    l_c = _clean_ascii_label(lead_line, 48) or "Key rule highlighted in the official report:"
    hi_c = _clean_ascii_label(highlight_line, 36)
    s_c = _clean_ascii_label(sub_line, 52)
    if not hi_c:
        return ""

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_hi_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"hdr": h_c, "lead": l_c, "hi": hi_c, "sub": s_c, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocHighlighterScene(Scene):
    def construct(self):
        card = RoundedRectangle(corner_radius=0.22, width=10.2, height=4.8, fill_color="#0F172A", fill_opacity=0.96, stroke_color="#38BDF8", stroke_width=3)
        hdr = Text(_CFG["hdr"], font_size=22, weight=BOLD, color="#38BDF8").move_to(card.get_top() + DOWN * 0.58 + LEFT * 0.1)
        if hdr.width > 8.8:
            hdr.set_width(8.8)
        hdr.align_to(card, LEFT).shift(RIGHT * 0.65)
        rule = Line(LEFT * 4.4, RIGHT * 4.4, color="#334155", stroke_width=2).next_to(hdr, DOWN, buff=0.22).align_to(hdr, LEFT)

        lead = Text(_CFG["lead"], font_size=24, color="#CBD5E1").next_to(rule, DOWN, buff=0.45).align_to(hdr, LEFT)
        if lead.width > 8.8:
            lead.set_width(8.8)

        hi_txt = Text(_CFG["hi"], font_size=32, weight=BOLD, color="#F8FAFC").next_to(lead, DOWN, buff=0.52).align_to(hdr, LEFT)
        if hi_txt.width > 8.6:
            hi_txt.set_width(8.6)
        hi_bar = RoundedRectangle(corner_radius=0.10, width=hi_txt.width + 0.40, height=hi_txt.height + 0.34, fill_color="#FACC15", fill_opacity=0.90, stroke_width=0).move_to(hi_txt)

        self.play(FadeIn(card), FadeIn(hdr), Create(rule), FadeIn(lead), FadeIn(hi_txt), run_time=0.55)
        self.play(GrowFromEdge(hi_bar, LEFT), hi_txt.animate.set_color("#0F172A"), run_time=0.80)
        self.bring_to_front(hi_txt)

        if _CFG.get("sub"):
            sub = Text(_CFG["sub"], font_size=22, color="#94A3B8").next_to(hi_bar, DOWN, buff=0.48).align_to(hdr, LEFT)
            if sub.width > 8.8:
                sub.set_width(8.8)
            self.play(FadeIn(sub, shift=UP * 0.12), run_time=0.40)
        self.wait(1.1)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "hi_clip.mp4", script_path, "DocHighlighterScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "hi_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "hi_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_manim_linechart_clip(
    out_mp4: str,
    title: str,
    points: list,
    peak_label: str = "",
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 animated Manim multi-year trend line chart.

    `points`: list of `(x_label_str, y_val_float)` (3 to 7 points).
    """
    if not is_manim_available() or len(points or []) < 3:
        return ""
    clean_pts = []
    for xl, yv in (points or [])[:7]:
        clean_pts.append((_clean_ascii_label(xl, 8) or "YR", float(yv)))
    t_c = _clean_ascii_label(title, 38) or "MULTI-YEAR TREND"
    pk_c = _clean_ascii_label(peak_label, 24)

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_lc_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"title": t_c, "points": clean_pts, "peak": pk_c, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocLineChartScene(Scene):
    def construct(self):
        title = Text(_CFG["title"], font_size=34, weight=BOLD, color="#F8FAFC").to_edge(UP, buff=0.5)
        if title.width > 11.5:
            title.set_width(11.5)
        sub = Line(LEFT * 4.0, RIGHT * 4.0, color="#38BDF8", stroke_width=4).next_to(title, DOWN, buff=0.14)
        self.play(FadeIn(title, shift=DOWN * 0.18), Create(sub), run_time=0.45)

        pts = _CFG["points"]
        n = len(pts)
        ys = [p[1] for p in pts]
        y_max = max(ys) * 1.18 if max(ys) > 0 else 100.0
        ax = Axes(
            x_range=[0, max(1, n - 1), 1],
            y_range=[0, y_max, max(1.0, y_max / 5.0)],
            x_length=9.2,
            y_length=4.1,
            axis_config={{"color": "#475569", "stroke_width": 3, "include_numbers": False}},
            tips=False,
        ).shift(DOWN * 0.35)
        x_lbls = VGroup(*[
            Text(pts[i][0], font_size=18, weight=BOLD, color="#94A3B8").next_to(ax.c2p(i, 0), DOWN, buff=0.22)
            for i in range(n)
        ])
        self.play(Create(ax), FadeIn(x_lbls), run_time=0.5)

        graph = ax.plot_line_graph(
            x_values=list(range(n)),
            y_values=ys,
            line_color="#38BDF8",
            vertex_dot_radius=0.08,
            vertex_dot_style={{"color": "#F8FAFC"}},
            stroke_width=6,
        )
        self.play(Create(graph), run_time=1.4)

        pk_idx = max(range(n), key=lambda i: ys[i])
        pk_pt = ax.c2p(pk_idx, ys[pk_idx])
        ring = Circle(radius=0.28, color="#EF4444", stroke_width=4).move_to(pk_pt)
        if _CFG.get("peak"):
            tag = Text(_CFG["peak"], font_size=22, weight=BOLD, color="#EF4444").next_to(ring, UP, buff=0.15)
            self.play(Create(ring), FadeIn(tag, scale=1.08), run_time=0.5)
        else:
            self.play(Create(ring), run_time=0.45)
        self.wait(1.0)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "lc_clip.mp4", script_path, "DocLineChartScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "lc_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "lc_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_manim_highlighter_clip(
    out_mp4: str,
    brief_header: str,
    lead_line: str,
    highlight_line: str,
    sub_line: str = "",
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 dark-glass official brief card with an animated yellow highlighter sweep."""
    if not is_manim_available() or not highlight_line:
        return ""
    h_c = _clean_ascii_label(brief_header, 38) or "OFFICIAL POLICY BRIEF"
    l_c = _clean_ascii_label(lead_line, 48) or "Key rule highlighted in the official report:"
    hi_c = _clean_ascii_label(highlight_line, 36)
    s_c = _clean_ascii_label(sub_line, 52)
    if not hi_c:
        return ""

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_hi_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"hdr": h_c, "lead": l_c, "hi": hi_c, "sub": s_c, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocHighlighterScene(Scene):
    def construct(self):
        card = RoundedRectangle(corner_radius=0.22, width=10.2, height=4.8, fill_color="#0F172A", fill_opacity=0.96, stroke_color="#38BDF8", stroke_width=3)
        hdr = Text(_CFG["hdr"], font_size=22, weight=BOLD, color="#38BDF8").move_to(card.get_top() + DOWN * 0.58 + LEFT * 0.1)
        if hdr.width > 8.8:
            hdr.set_width(8.8)
        hdr.align_to(card, LEFT).shift(RIGHT * 0.65)
        rule = Line(LEFT * 4.4, RIGHT * 4.4, color="#334155", stroke_width=2).next_to(hdr, DOWN, buff=0.22).align_to(hdr, LEFT)

        lead = Text(_CFG["lead"], font_size=24, color="#CBD5E1").next_to(rule, DOWN, buff=0.45).align_to(hdr, LEFT)
        if lead.width > 8.8:
            lead.set_width(8.8)

        hi_txt = Text(_CFG["hi"], font_size=32, weight=BOLD, color="#F8FAFC").next_to(lead, DOWN, buff=0.52).align_to(hdr, LEFT)
        if hi_txt.width > 8.6:
            hi_txt.set_width(8.6)
        hi_bar = RoundedRectangle(corner_radius=0.10, width=hi_txt.width + 0.40, height=hi_txt.height + 0.34, fill_color="#FACC15", fill_opacity=0.90, stroke_width=0).move_to(hi_txt)

        self.play(FadeIn(card), FadeIn(hdr), Create(rule), FadeIn(lead), FadeIn(hi_txt), run_time=0.55)
        self.play(GrowFromEdge(hi_bar, LEFT), hi_txt.animate.set_color("#0F172A"), run_time=0.80)
        self.bring_to_front(hi_txt)

        if _CFG.get("sub"):
            sub = Text(_CFG["sub"], font_size=22, color="#94A3B8").next_to(hi_bar, DOWN, buff=0.48).align_to(hdr, LEFT)
            if sub.width > 8.8:
                sub.set_width(8.8)
            self.play(FadeIn(sub, shift=UP * 0.12), run_time=0.40)
        self.wait(1.1)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "hi_clip.mp4", script_path, "DocHighlighterScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "hi_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "hi_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_manim_evidence_web_clip(
    out_mp4: str,
    title: str,
    center_node: str,
    satellites: list,
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 investigative entity connection web (center node -> 2..3 connected nodes)."""
    if not is_manim_available() or not center_node or len(satellites or []) < 2:
        return ""
    t_c = _clean_ascii_label(title, 38) or "INVESTIGATIVE EVIDENCE WEB"
    c_c = _clean_ascii_label(center_node, 22) or "KEY ENTITY"
    sats = [_clean_ascii_label(s, 22) or "TARGET" for s in (satellites or [])[:3]]

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_ew_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"title": t_c, "center": c_c, "sats": sats, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocEvidenceWebScene(Scene):
    def construct(self):
        title = Text(_CFG["title"], font_size=34, weight=BOLD, color="#F8FAFC").to_edge(UP, buff=0.5)
        if title.width > 11.5:
            title.set_width(11.5)
        sub = Line(LEFT * 3.6, RIGHT * 3.6, color="#EF4444", stroke_width=4).next_to(title, DOWN, buff=0.14)
        self.play(FadeIn(title, shift=DOWN * 0.18), Create(sub), run_time=0.45)

        def make_node(label, pos, col):
            box = RoundedRectangle(corner_radius=0.16, width=3.1, height=1.05, fill_color="#0F172A", fill_opacity=0.96, stroke_color=col, stroke_width=4).move_to(pos)
            txt = Text(label, font_size=22, weight=BOLD, color="#F8FAFC").move_to(pos)
            if txt.width > 2.75:
                txt.set_width(2.75)
            return VGroup(box, txt)

        n_center = make_node(_CFG["center"], ORIGIN + DOWN * 0.1, "#EF4444")
        self.play(FadeIn(n_center, scale=0.9), run_time=0.45)

        layouts = [
            (LEFT * 4.1 + UP * 1.1, "#F59E0B", lambda a, b: Arrow(a.get_left(), b.get_bottom(), buff=0.12, color="#F59E0B", stroke_width=5)),
            (RIGHT * 4.1 + UP * 1.1, "#38BDF8", lambda a, b: Arrow(a.get_right(), b.get_bottom(), buff=0.12, color="#38BDF8", stroke_width=5)),
            (DOWN * 2.15, "#10B981", lambda a, b: Arrow(a.get_bottom(), b.get_top(), buff=0.12, color="#10B981", stroke_width=5)),
        ]
        for idx, s_lbl in enumerate(_CFG["sats"][:3]):
            pos, col, arr_fn = layouts[idx]
            node = make_node(s_lbl, pos, col)
            arr = arr_fn(n_center, node)
            self.play(GrowArrow(arr), FadeIn(node, scale=0.92), run_time=0.55)
        self.wait(1.0)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "ew_clip.mp4", script_path, "DocEvidenceWebScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "ew_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "ew_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_manim_highlighter_clip(
    out_mp4: str,
    brief_header: str,
    lead_line: str,
    highlight_line: str,
    sub_line: str = "",
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 dark-glass official brief card with an animated yellow highlighter sweep."""
    if not is_manim_available() or not highlight_line:
        return ""
    h_c = _clean_ascii_label(brief_header, 38) or "OFFICIAL POLICY BRIEF"
    l_c = _clean_ascii_label(lead_line, 48) or "Key rule highlighted in the official report:"
    hi_c = _clean_ascii_label(highlight_line, 36)
    s_c = _clean_ascii_label(sub_line, 52)
    if not hi_c:
        return ""

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_hi_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"hdr": h_c, "lead": l_c, "hi": hi_c, "sub": s_c, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocHighlighterScene(Scene):
    def construct(self):
        card = RoundedRectangle(corner_radius=0.22, width=10.2, height=4.8, fill_color="#0F172A", fill_opacity=0.96, stroke_color="#38BDF8", stroke_width=3)
        hdr = Text(_CFG["hdr"], font_size=22, weight=BOLD, color="#38BDF8").move_to(card.get_top() + DOWN * 0.58 + LEFT * 0.1)
        if hdr.width > 8.8:
            hdr.set_width(8.8)
        hdr.align_to(card, LEFT).shift(RIGHT * 0.65)
        rule = Line(LEFT * 4.4, RIGHT * 4.4, color="#334155", stroke_width=2).next_to(hdr, DOWN, buff=0.22).align_to(hdr, LEFT)

        lead = Text(_CFG["lead"], font_size=24, color="#CBD5E1").next_to(rule, DOWN, buff=0.45).align_to(hdr, LEFT)
        if lead.width > 8.8:
            lead.set_width(8.8)

        hi_txt = Text(_CFG["hi"], font_size=32, weight=BOLD, color="#F8FAFC").next_to(lead, DOWN, buff=0.52).align_to(hdr, LEFT)
        if hi_txt.width > 8.6:
            hi_txt.set_width(8.6)
        hi_bar = RoundedRectangle(corner_radius=0.10, width=hi_txt.width + 0.40, height=hi_txt.height + 0.34, fill_color="#FACC15", fill_opacity=0.90, stroke_width=0).move_to(hi_txt)

        self.play(FadeIn(card), FadeIn(hdr), Create(rule), FadeIn(lead), FadeIn(hi_txt), run_time=0.55)
        self.play(GrowFromEdge(hi_bar, LEFT), hi_txt.animate.set_color("#0F172A"), run_time=0.80)
        self.bring_to_front(hi_txt)

        if _CFG.get("sub"):
            sub = Text(_CFG["sub"], font_size=22, color="#94A3B8").next_to(hi_bar, DOWN, buff=0.48).align_to(hdr, LEFT)
            if sub.width > 8.8:
                sub.set_width(8.8)
            self.play(FadeIn(sub, shift=UP * 0.12), run_time=0.40)
        self.wait(1.1)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "hi_clip.mp4", script_path, "DocHighlighterScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "hi_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "hi_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_manim_highlighter_clip(
    out_mp4: str,
    brief_header: str,
    lead_line: str,
    highlight_line: str,
    sub_line: str = "",
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 dark-glass official brief card with an animated yellow highlighter sweep."""
    if not is_manim_available() or not highlight_line:
        return ""
    h_c = _clean_ascii_label(brief_header, 38) or "OFFICIAL POLICY BRIEF"
    l_c = _clean_ascii_label(lead_line, 48) or "Key rule highlighted in the official report:"
    hi_c = _clean_ascii_label(highlight_line, 36)
    s_c = _clean_ascii_label(sub_line, 52)
    if not hi_c:
        return ""

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_hi_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"hdr": h_c, "lead": l_c, "hi": hi_c, "sub": s_c, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocHighlighterScene(Scene):
    def construct(self):
        card = RoundedRectangle(corner_radius=0.22, width=10.2, height=4.8, fill_color="#0F172A", fill_opacity=0.96, stroke_color="#38BDF8", stroke_width=3)
        hdr = Text(_CFG["hdr"], font_size=22, weight=BOLD, color="#38BDF8").move_to(card.get_top() + DOWN * 0.58 + LEFT * 0.1)
        if hdr.width > 8.8:
            hdr.set_width(8.8)
        hdr.align_to(card, LEFT).shift(RIGHT * 0.65)
        rule = Line(LEFT * 4.4, RIGHT * 4.4, color="#334155", stroke_width=2).next_to(hdr, DOWN, buff=0.22).align_to(hdr, LEFT)

        lead = Text(_CFG["lead"], font_size=24, color="#CBD5E1").next_to(rule, DOWN, buff=0.45).align_to(hdr, LEFT)
        if lead.width > 8.8:
            lead.set_width(8.8)

        hi_txt = Text(_CFG["hi"], font_size=32, weight=BOLD, color="#F8FAFC").next_to(lead, DOWN, buff=0.52).align_to(hdr, LEFT)
        if hi_txt.width > 8.6:
            hi_txt.set_width(8.6)
        hi_bar = RoundedRectangle(corner_radius=0.10, width=hi_txt.width + 0.40, height=hi_txt.height + 0.34, fill_color="#FACC15", fill_opacity=0.90, stroke_width=0).move_to(hi_txt)

        self.play(FadeIn(card), FadeIn(hdr), Create(rule), FadeIn(lead), FadeIn(hi_txt), run_time=0.55)
        self.play(GrowFromEdge(hi_bar, LEFT), hi_txt.animate.set_color("#0F172A"), run_time=0.80)
        self.bring_to_front(hi_txt)

        if _CFG.get("sub"):
            sub = Text(_CFG["sub"], font_size=22, color="#94A3B8").next_to(hi_bar, DOWN, buff=0.48).align_to(hdr, LEFT)
            if sub.width > 8.8:
                sub.set_width(8.8)
            self.play(FadeIn(sub, shift=UP * 0.12), run_time=0.40)
        self.wait(1.1)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "hi_clip.mp4", script_path, "DocHighlighterScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "hi_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "hi_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_manim_alert_stamp_clip(
    out_mp4: str,
    brief_title: str,
    stamp_text: str,
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 official brief card with a red warning/policy stamp slam."""
    if not is_manim_available() or not stamp_text:
        return ""
    b_c = _clean_ascii_label(brief_title, 30) or "OFFICIAL BRIEFING"
    s_c = _clean_ascii_label(stamp_text, 20) or "POLICY ALERT"

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_as_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"brief": b_c, "stamp": s_c, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocAlertStampScene(Scene):
    def construct(self):
        doc = RoundedRectangle(corner_radius=0.18, width=6.4, height=4.4, fill_color="#0F172A", fill_opacity=0.95, stroke_color="#334155", stroke_width=3)
        hdr = Text(_CFG["brief"], font_size=24, weight=BOLD, color="#CBD5E1").move_to(doc.get_top() + DOWN * 0.65)
        if hdr.width > 5.6:
            hdr.set_width(5.6)
        lines = VGroup(*[
            Line(LEFT * 2.3, RIGHT * 2.3, color="#334155", stroke_width=6).shift(DOWN * (0.2 + i * 0.45))
            for i in range(4)
        ])
        self.play(FadeIn(doc), FadeIn(hdr), Create(lines), run_time=0.55)

        stamp_box = RoundedRectangle(corner_radius=0.14, width=4.4, height=1.25, fill_color="#7F1D1D", fill_opacity=0.25, stroke_color="#EF4444", stroke_width=6)
        stamp_txt = Text(_CFG["stamp"], font_size=28, weight=BOLD, color="#EF4444")
        if stamp_txt.width > 3.8:
            stamp_txt.set_width(3.8)
        stamp = VGroup(stamp_box, stamp_txt).rotate(12 * DEGREES)
        self.play(FadeIn(stamp, scale=1.9), run_time=0.30)

        ring = Circle(radius=0.9, color="#EF4444", stroke_width=4)
        self.play(ring.animate.scale(3.0).set_opacity(0), run_time=0.65)
        self.wait(0.85)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "as_clip.mp4", script_path, "DocAlertStampScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "as_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "as_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_manim_highlighter_clip(
    out_mp4: str,
    brief_header: str,
    lead_line: str,
    highlight_line: str,
    sub_line: str = "",
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 dark-glass official brief card with an animated yellow highlighter sweep."""
    if not is_manim_available() or not highlight_line:
        return ""
    h_c = _clean_ascii_label(brief_header, 38) or "OFFICIAL POLICY BRIEF"
    l_c = _clean_ascii_label(lead_line, 48) or "Key rule highlighted in the official report:"
    hi_c = _clean_ascii_label(highlight_line, 36)
    s_c = _clean_ascii_label(sub_line, 52)
    if not hi_c:
        return ""

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_hi_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"hdr": h_c, "lead": l_c, "hi": hi_c, "sub": s_c, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocHighlighterScene(Scene):
    def construct(self):
        card = RoundedRectangle(corner_radius=0.22, width=10.2, height=4.8, fill_color="#0F172A", fill_opacity=0.96, stroke_color="#38BDF8", stroke_width=3)
        hdr = Text(_CFG["hdr"], font_size=22, weight=BOLD, color="#38BDF8").move_to(card.get_top() + DOWN * 0.58 + LEFT * 0.1)
        if hdr.width > 8.8:
            hdr.set_width(8.8)
        hdr.align_to(card, LEFT).shift(RIGHT * 0.65)
        rule = Line(LEFT * 4.4, RIGHT * 4.4, color="#334155", stroke_width=2).next_to(hdr, DOWN, buff=0.22).align_to(hdr, LEFT)

        lead = Text(_CFG["lead"], font_size=24, color="#CBD5E1").next_to(rule, DOWN, buff=0.45).align_to(hdr, LEFT)
        if lead.width > 8.8:
            lead.set_width(8.8)

        hi_txt = Text(_CFG["hi"], font_size=32, weight=BOLD, color="#F8FAFC").next_to(lead, DOWN, buff=0.52).align_to(hdr, LEFT)
        if hi_txt.width > 8.6:
            hi_txt.set_width(8.6)
        hi_bar = RoundedRectangle(corner_radius=0.10, width=hi_txt.width + 0.40, height=hi_txt.height + 0.34, fill_color="#FACC15", fill_opacity=0.90, stroke_width=0).move_to(hi_txt)

        self.play(FadeIn(card), FadeIn(hdr), Create(rule), FadeIn(lead), FadeIn(hi_txt), run_time=0.55)
        self.play(GrowFromEdge(hi_bar, LEFT), hi_txt.animate.set_color("#0F172A"), run_time=0.80)
        self.bring_to_front(hi_txt)

        if _CFG.get("sub"):
            sub = Text(_CFG["sub"], font_size=22, color="#94A3B8").next_to(hi_bar, DOWN, buff=0.48).align_to(hdr, LEFT)
            if sub.width > 8.8:
                sub.set_width(8.8)
            self.play(FadeIn(sub, shift=UP * 0.12), run_time=0.40)
        self.wait(1.1)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "hi_clip.mp4", script_path, "DocHighlighterScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "hi_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "hi_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_manim_flowchart_clip(
    out_mp4: str,
    title: str,
    steps: list,
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 animated Manim 3-step Cause -> Effect flowchart clip.

    `steps`: list of `(header_str, body_str, hex_color)` (2 or 3 items).
    """
    if not is_manim_available():
        return ""
    clean_st = []
    for hdr, body, col in (steps or [])[:3]:
        h_c = _clean_ascii_label(hdr, 20) or "STEP"
        b_c = _clean_ascii_label(body, 22) or "ACTION"
        clean_st.append((h_c, b_c, str(col or "#38BDF8")))
    if len(clean_st) < 2:
        return ""

    t_c = _clean_ascii_label(title, 38) or "IMPACT BREAKDOWN"
    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_fl_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"title": t_c, "steps": clean_st, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocFlowchartScene(Scene):
    def construct(self):
        title = Text(_CFG["title"], font_size=36, weight=BOLD, color="#F8FAFC").to_edge(UP, buff=0.55)
        if title.width > 11.5:
            title.set_width(11.5)
        sub_line = Line(LEFT * 3.8, RIGHT * 3.8, color="#38BDF8", stroke_width=4).next_to(title, DOWN, buff=0.16)
        self.play(FadeIn(title, shift=DOWN * 0.18), Create(sub_line), run_time=0.45)

        boxes = VGroup()
        for hdr, body, col in _CFG["steps"]:
            rect = RoundedRectangle(corner_radius=0.18, width=3.5, height=2.1, fill_color="#0F172A", fill_opacity=0.95, stroke_color=col, stroke_width=4)
            h_t = Text(hdr, font_size=20, weight=BOLD, color=col).move_to(rect.get_top() + DOWN * 0.55)
            b_t = Text(body, font_size=22, weight=BOLD, color="#F8FAFC").move_to(rect.get_center() + DOWN * 0.25)
            if h_t.width > 3.1:
                h_t.set_width(3.1)
            if b_t.width > 3.1:
                b_t.set_width(3.1)
            boxes.add(VGroup(rect, h_t, b_t))

        boxes.arrange(RIGHT, buff=0.70).move_to(DOWN * 0.2)
        for i, box in enumerate(boxes):
            self.play(FadeIn(box, scale=0.92), run_time=0.62)
            if i < len(boxes) - 1:
                arr = Arrow(box.get_right(), boxes[i + 1].get_left(), buff=0.10, color="#94A3B8", stroke_width=5)
                self.play(GrowArrow(arr), run_time=0.32)
        self.wait(1.0)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "fl_clip.mp4", script_path, "DocFlowchartScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "fl_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "fl_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def render_manim_highlighter_clip(
    out_mp4: str,
    brief_header: str,
    lead_line: str,
    highlight_line: str,
    sub_line: str = "",
    width: int = 1920,
    height: int = 1080,
    fps: int = 24,
) -> str:
    """Render a 16:9 dark-glass official brief card with an animated yellow highlighter sweep."""
    if not is_manim_available() or not highlight_line:
        return ""
    h_c = _clean_ascii_label(brief_header, 38) or "OFFICIAL POLICY BRIEF"
    l_c = _clean_ascii_label(lead_line, 48) or "Key rule highlighted in the official report:"
    hi_c = _clean_ascii_label(highlight_line, 36)
    s_c = _clean_ascii_label(sub_line, 52)
    if not hi_c:
        return ""

    os.makedirs(os.path.dirname(os.path.abspath(out_mp4)), exist_ok=True)
    tmp_dir = tempfile.mkdtemp(prefix="manim_hi_")
    script_path = os.path.join(tmp_dir, "scene.py")
    data_path = os.path.join(tmp_dir, "data.json")
    media_dir = os.path.join(tmp_dir, "media")
    try:
        with open(data_path, "w", encoding="utf-8") as df:
            json.dump({"hdr": h_c, "lead": l_c, "hi": hi_c, "sub": s_c, "width": int(width), "height": int(height), "fps": int(fps)}, df)

        scene_code = f'''import json
from manim import *

with open(r"{data_path}", "r", encoding="utf-8") as _f:
    _CFG = json.load(_f)

config.pixel_width = _CFG["width"]
config.pixel_height = _CFG["height"]
config.frame_rate = _CFG["fps"]
config.background_color = "#080D16"


class DocHighlighterScene(Scene):
    def construct(self):
        card = RoundedRectangle(corner_radius=0.22, width=10.2, height=4.8, fill_color="#0F172A", fill_opacity=0.96, stroke_color="#38BDF8", stroke_width=3)
        hdr = Text(_CFG["hdr"], font_size=22, weight=BOLD, color="#38BDF8").move_to(card.get_top() + DOWN * 0.58 + LEFT * 0.1)
        if hdr.width > 8.8:
            hdr.set_width(8.8)
        hdr.align_to(card, LEFT).shift(RIGHT * 0.65)
        rule = Line(LEFT * 4.4, RIGHT * 4.4, color="#334155", stroke_width=2).next_to(hdr, DOWN, buff=0.22).align_to(hdr, LEFT)

        lead = Text(_CFG["lead"], font_size=24, color="#CBD5E1").next_to(rule, DOWN, buff=0.45).align_to(hdr, LEFT)
        if lead.width > 8.8:
            lead.set_width(8.8)

        hi_txt = Text(_CFG["hi"], font_size=32, weight=BOLD, color="#F8FAFC").next_to(lead, DOWN, buff=0.52).align_to(hdr, LEFT)
        if hi_txt.width > 8.6:
            hi_txt.set_width(8.6)
        hi_bar = RoundedRectangle(corner_radius=0.10, width=hi_txt.width + 0.40, height=hi_txt.height + 0.34, fill_color="#FACC15", fill_opacity=0.90, stroke_width=0).move_to(hi_txt)

        self.play(FadeIn(card), FadeIn(hdr), Create(rule), FadeIn(lead), FadeIn(hi_txt), run_time=0.55)
        self.play(GrowFromEdge(hi_bar, LEFT), hi_txt.animate.set_color("#0F172A"), run_time=0.80)
        self.bring_to_front(hi_txt)

        if _CFG.get("sub"):
            sub = Text(_CFG["sub"], font_size=22, color="#94A3B8").next_to(hi_bar, DOWN, buff=0.48).align_to(hdr, LEFT)
            if sub.width > 8.8:
                sub.set_width(8.8)
            self.play(FadeIn(sub, shift=UP * 0.12), run_time=0.40)
        self.wait(1.1)
'''
        with open(script_path, "w", encoding="utf-8") as sf:
            sf.write(scene_code)
        env = os.environ.copy()
        env["PATH"] = os.path.dirname(imageio_ffmpeg.get_ffmpeg_exe()) + os.pathsep + env.get("PATH", "")
        cmd = [sys.executable, "-m", "manim", "--disable_caching", "-q", "h" if width >= 1920 else "l", "--media_dir", media_dir, "-o", "hi_clip.mp4", script_path, "DocHighlighterScene"]
        res = subprocess.run(cmd, env=env, capture_output=True, text=True, timeout=120)
        if res.returncode != 0:
            return ""
        for r, _d, fs in os.walk(media_dir):
            if "hi_clip.mp4" in fs:
                shutil.copy2(os.path.join(r, "hi_clip.mp4"), out_mp4)
                return out_mp4
        return ""
    except Exception:
        return ""
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)



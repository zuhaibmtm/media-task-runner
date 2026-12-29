import os
import subprocess
import sys
import tempfile
import unittest
import wave
from dataclasses import dataclass

import numpy as np
from PIL import Image, ImageDraw

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from src.editorial_cards import (
    _make_video_clip,
    _split_highlight_segments,
    clamp01,
    counter_card,
    create_torn_paper_surface,
    draw_header_pill,
    ease_in_out_cubic,
    ease_out_back,
    ease_out_cubic,
    fit_and_truncate_text,
    fit_editorial_font,
    hex_to_rgb,
    make_blueprint_grid_array,
    normalize_timestamps,
    pinned_timeline,
    pip_circle,
    torn_paper_list,
)
from src.make_bumper import build_news_bumper_clip, render_news_bumper

try:
    from moviepy import CompositeVideoClip, VideoFileClip
except ImportError:
    from moviepy.editor import CompositeVideoClip, VideoFileClip  # type: ignore


@dataclass
class MockWhisperWord:
    word: str
    start: float
    end: float
    probability: float = 0.99


class EditorialCardsAndBumperTests(unittest.TestCase):
    def _dummy_presenter_clip(self, duration: float = 4.0, shape=(720, 1280)):
        h, w = shape

        def make_host(_t: float) -> np.ndarray:
            arr = np.full((h, w, 3), (28, 36, 44), dtype=np.uint8)
            arr[int(h * 0.18) : int(h * 0.92), int(w * 0.34) : int(w * 0.66)] = (198, 148, 118)
            return arr

        return _make_video_clip(make_host, duration=duration, fps=25)

    def _write_silent_wav(self, path: str, duration_sec: float = 0.5, sr: int = 24000):
        n_frames = int(sr * duration_sec)
        with wave.open(path, "wb") as wf:
            wf.setnchannels(1)
            wf.setsampwidth(2)
            wf.setframerate(sr)
            wf.writeframes(b"\x00\x00" * n_frames)

    # ------------------------------------------------------------------
    # 1. Color, Easing, Font & Highlight Helpers
    # ------------------------------------------------------------------
    def test_hex_to_rgb_and_easing_bounds(self):
        self.assertEqual(hex_to_rgb("#0E2832"), (14, 40, 50))
        self.assertEqual(hex_to_rgb("F4EFE6"), (244, 239, 230))
        self.assertEqual(hex_to_rgb("#F70"), (255, 119, 0))
        self.assertEqual(clamp01(-3.0), 0.0)
        self.assertEqual(clamp01(4.0), 1.0)
        self.assertAlmostEqual(ease_out_cubic(0.0), 0.0)
        self.assertAlmostEqual(ease_out_cubic(1.0), 1.0)
        self.assertAlmostEqual(ease_in_out_cubic(0.5), 0.5)
        self.assertGreater(ease_out_back(0.65), 1.0)  # subtle overshoot peak
        self.assertAlmostEqual(ease_out_back(1.0), 1.0, places=5)

    def test_split_highlight_segments_variants(self):
        self.assertEqual(_split_highlight_segments("Preparing *legal action* now"), ("Preparing ", "legal action", " now"))
        self.assertEqual(_split_highlight_segments(" Rule **10 YEARS** active "), ("Rule ", "10 YEARS", " active"))
        # Auto currency / unit detection
        pref, kw, suff = _split_highlight_segments("Fine up to £17.5 Million under GDPR")
        self.assertIn("£17.5 Million", kw)
        self.assertEqual(pref + kw + suff, "Fine up to £17.5 Million under GDPR")
        # Short 1-2 word strings highlight cleanly in full
        self.assertEqual(_split_highlight_segments("BIG CHANGE"), ("", "BIG CHANGE", ""))
        self.assertEqual(_split_highlight_segments(""), ("", "", ""))

    def test_fit_editorial_font_and_torn_surface(self):
        surf, (px, py) = create_torn_paper_surface(420, 220, seed=77)
        self.assertGreater(surf.size[0], 420)
        self.assertGreater(surf.size[1], 220)
        self.assertGreater(px, 16)
        self.assertGreater(py, 16)
        d = ImageDraw.Draw(surf)
        # Medium headline shrinks cleanly below 340px without truncation
        med = "NEW UK VISA RULE"
        fnt_med = fit_editorial_font(d, med, "serif_bold", 340, 64, 16)
        bb_med = d.textbbox((0, 0), med, font=fnt_med)
        self.assertLessEqual(bb_med[2] - bb_med[0], 340)

        # Extreme headline shrinks to min_size and truncates with ellipsis so it never overflows card edge
        long_txt = "VERY LONG EDITORIAL HEADLINE THAT MUST SHRINK AND TRUNCATE CLEANLY INSIDE NARROW BOX"
        fitted_txt, fnt_long = fit_and_truncate_text(d, long_txt, "serif_bold", 340, 64, 16)
        bb_long = d.textbbox((0, 0), fitted_txt, font=fnt_long)
        self.assertLessEqual(bb_long[2] - bb_long[0], 340)
        self.assertTrue(fitted_txt.endswith("…"))
        self.assertEqual(draw_header_pill(d, 10, 10, ""), (0, 0))

    def test_blueprint_grid_dimensions_and_palette(self):
        bg = make_blueprint_grid_array(size=(1920, 1080), grid_px=48)
        self.assertEqual(bg.shape, (1080, 1920, 3))
        self.assertEqual(bg.dtype, np.uint8)
        self.assertGreater(int(bg[540, 960].sum()), int(bg[4, 4].sum()))

    # ------------------------------------------------------------------
    # 2. faster-whisper Timestamp Normalization Edge Cases
    # ------------------------------------------------------------------
    def test_faster_whisper_dict_and_dataclass_word_streams(self):
        fw_dicts = [
            {"word": "First", "start": 0.20, "end": 0.45},
            {"word": "Preparing", "start": 0.50, "end": 0.80},
            {"word": "legal", "start": 0.82, "end": 1.10},
            {"word": "action", "start": 1.12, "end": 1.45},
            {"word": "Large", "start": 1.90, "end": 2.15},
            {"word": "fund", "start": 2.18, "end": 2.40},
            {"word": "raised", "start": 2.42, "end": 2.80},
        ]
        items = ["Preparing *legal action*", "Large fund *raised*"]
        ts = normalize_timestamps(fw_dicts, count=2, items=items)
        self.assertEqual(ts, [0.82, 2.42])

        # Actual faster-whisper Word dataclass objects + duplicate keyword strictly monotonic check
        fw_objs = [
            MockWhisperWord("legal", 0.60, 0.90),
            MockWhisperWord("review", 0.92, 1.20),
            MockWhisperWord("legal", 1.80, 2.10),
            MockWhisperWord("challenge", 2.12, 2.50),
            MockWhisperWord("filed", 2.55, 2.90),
        ]
        ts_obj = normalize_timestamps(fw_objs, count=2, items=["First *legal*", "Second *legal*"])
        self.assertEqual(ts_obj, [0.6, 1.8])
        self.assertLess(ts_obj[0], ts_obj[1])

    def test_timestamp_normalization_empty_short_negative_and_tuples(self):
        self.assertEqual(normalize_timestamps(None, count=0), [])
        self.assertEqual(len(normalize_timestamps(None, count=3)), 3)
        self.assertEqual(len(normalize_timestamps([], count=3)), 3)
        # Fewer timestamps than count extrapolates monotonically
        ext = normalize_timestamps([-0.5, 0.8], count=4, default_step=1.0)
        self.assertEqual(ext, [0.0, 0.8, 1.8, 2.8])
        # Tuple inputs (start, end, word)
        tup_ts = normalize_timestamps([(0.4, 0.7, "alpha"), (1.3, 1.6)], count=2)
        self.assertEqual(tup_ts, [0.4, 1.3])

    # ------------------------------------------------------------------
    # 3. torn_paper_list Tests & Edge Cases
    # ------------------------------------------------------------------
    def test_torn_paper_list_progressive_reveal_and_pip(self):
        pip = pip_circle(self._dummy_presenter_clip(4.5), size=240, border_color="#F7D117")
        clip = torn_paper_list(
            tag="WHO IS FIGHTING IT",
            title="SKILL MIGRANTS ALLIANCE",
            items=[
                "Preparing *legal action*",
                {"text": "Large fund raised", "highlight": "raised"},
                {"text": "MP briefing underway", "highlight": "nonexistent"},
            ],
            timestamps=[0.4, 1.4, 2.4],
            source="skillmigrantsalliance.co.uk, Dec 2026",
            pip_clip=pip,
        )
        f_early = clip.get_frame(0.25)
        f_mid = clip.get_frame(1.75)
        f_late = clip.get_frame(3.10)
        self.assertEqual(f_late.shape, (1080, 1920, 3))
        self.assertGreater(float(np.abs(f_mid.astype(np.int16) - f_early.astype(np.int16)).mean()), 0.3)
        self.assertGreater(float(np.abs(f_late.astype(np.int16) - f_mid.astype(np.int16)).mean()), 0.2)

    def test_torn_paper_list_empty_and_dense_8_items_no_overflow(self):
        empty_clip = torn_paper_list(tag="EMPTY CHECK", items=[], timestamps=[], duration=1.5, tilt=0.0)
        self.assertEqual(empty_clip.get_frame(0.7).shape, (1080, 1920, 3))

        dense_items = [f"Point number {i} with *key detail*" for i in range(1, 9)]
        dense_clip = torn_paper_list(
            tag="8-POINT AUDIT",
            title="FULL REGULATORY CHECKLIST",
            items=dense_items,
            source="GOV.UK Audit",
            duration=4.0,
            timestamps=[0.1 * i for i in range(8)],
        )
        fr = dense_clip.get_frame(3.5)
        self.assertEqual(fr.shape, (1080, 1920, 3))

    # ------------------------------------------------------------------
    # 4. counter_card Tests & Edge Cases
    # ------------------------------------------------------------------
    def test_counter_card_dual_comparison_and_red_ellipse_toggle(self):
        clip_circle = counter_card(
            tag="FROM 27 JANUARY 2027",
            start_val=5,
            end_val=10,
            suffix=" YEARS",
            draw_circle=True,
            duration=3.6,
            subtitle="Usual wait for *Skilled Workers*",
            before_tag="BEFORE",
            before_value="5 YEARS",
        )
        clip_no_circle = counter_card(
            tag="FROM 27 JANUARY 2027",
            start_val=5,
            end_val=10,
            suffix=" YEARS",
            draw_circle=False,
            duration=3.6,
            subtitle="Usual wait for *Skilled Workers*",
            before_tag="BEFORE",
            before_value="5 YEARS",
        )
        f_with = clip_circle.get_frame(3.0)
        f_without = clip_no_circle.get_frame(3.0)
        # Red ellipse adds crimson pixels on the right card when draw_circle=True
        diff = np.abs(f_with.astype(np.int16) - f_without.astype(np.int16)).mean()
        self.assertGreater(float(diff), 0.35)

    def test_counter_card_descending_float_and_thousands_single_card(self):
        # Descending float (e.g. £3.81B -> £3.73B)
        c_float = counter_card(
            tag="BOXING DAY SPENDING",
            start_val=3.81,
            end_val=3.73,
            prefix="£",
            suffix="B",
            draw_circle=True,
            duration=2.8,
            subtitle="UK retail *spending drop*",
            source="BRC Retail Monitor",
        )
        self.assertEqual(c_float.get_frame(2.4).shape, (1080, 1920, 3))

        # Large integer with comma formatting + equal start/end edge case
        c_big = counter_card(tag="SALARY THRESHOLD", start_val=38700, end_val=38700, prefix="£", duration=2.4)
        self.assertEqual(c_big.get_frame(1.8).shape, (1080, 1920, 3))

    # ------------------------------------------------------------------
    # 5. pinned_timeline Tests & Edge Cases
    # ------------------------------------------------------------------
    def test_pinned_timeline_sequential_drop_and_string(self):
        cards = [
            {"tag": "2024", "title": "5 YEAR RULE", "body": "Standard Skilled Worker route to ILR"},
            ("DEC 2026", "HC 791 TABLED", "Home Office doubles qualifying wait"),
            ("10 YEAR WAIT", "Legal challenge & MP petitions filed"),
            "FINAL VERDICT PENDING",
        ]
        clip = pinned_timeline(cards, timestamps=[0.2, 0.9, 1.6, 2.3], tag="TIMELINE OF THE CHANGE")
        fa = clip.get_frame(0.45)
        fb = clip.get_frame(3.20)
        self.assertEqual(fa.shape, (1080, 1920, 3))
        self.assertEqual(fb.shape, (1080, 1920, 3))
        self.assertGreater(float(np.abs(fb.astype(np.int16) - fa.astype(np.int16)).mean()), 2.0)

    def test_pinned_timeline_single_and_empty_cards(self):
        single = pinned_timeline([{"tag": "SOLO", "title": "ONE CARD", "body": "No string needed"}], duration=2.0)
        self.assertEqual(single.get_frame(1.2).shape, (1080, 1920, 3))

        empty = pinned_timeline([], duration=1.5)
        self.assertEqual(empty.get_frame(0.5).shape, (1080, 1920, 3))

    # ------------------------------------------------------------------
    # 6. pip_circle Tests & Edge Cases (4 Corners & Aspect Ratios)
    # ------------------------------------------------------------------
    def test_pip_circle_all_four_corners_and_portrait_source(self):
        base = _make_video_clip(lambda _t: make_blueprint_grid_array(), duration=2.0, fps=25)
        # Portrait 9:16 presenter source + single-ring mode check
        portrait_host = self._dummy_presenter_clip(2.0, shape=(1280, 720))

        expected_centers = {
            "bottom-right": (1920 - 54 - 110, 1080 - 46 - 110),
            "bottom-left": (54 + 110, 1080 - 46 - 110),
            "top-right": (1920 - 54 - 110, 46 + 110),
            "top-left": (54 + 110, 46 + 110),
        }
        for corner_name, (cx, cy) in expected_centers.items():
            badge = pip_circle(
                portrait_host,
                size=220,
                border_color="#F7D117",
                inner_border_color="" if corner_name == "top-left" else "#C82828",
                corner=corner_name,
            )
            comp = CompositeVideoClip([base, badge], size=(1920, 1080))
            fr = comp.get_frame(1.999)  # boundary timestamp test
            self.assertEqual(fr.shape, (1080, 1920, 3))
            self.assertGreater(int(fr[cy, cx, 0]), 150, f"Presenter missing in {corner_name}")

    # ------------------------------------------------------------------
    # 7. Newsroom Bumper (make_bumper.py) Phases, Overlay Fade, SFX & MP4
    # ------------------------------------------------------------------
    def test_news_bumper_overlay_alpha_transparency_and_dual_sfx(self):
        with tempfile.TemporaryDirectory() as td:
            whoosh_wav = os.path.join(td, "whoosh.wav")
            hit_wav = os.path.join(td, "hit.wav")
            self._write_silent_wav(whoosh_wav, 0.8)
            self._write_silent_wav(hit_wav, 3.5)  # longer than remaining duration -> tests subclipping

            bumper = build_news_bumper_clip(
                duration=3.0,
                fps=25,
                headline="BREAKING",  # single-word headline branch
                whoosh_path=whoosh_wav,
                hit_path=hit_wav,
            )
            self.assertIsNotNone(bumper.audio)
            self.assertIsNotNone(bumper.mask)

            # Composite over a bright green cold-open background clip to prove alpha fade-out reveals underlying video
            cold_open = _make_video_clip(
                lambda _t: np.full((1080, 1920, 3), (20, 220, 60), dtype=np.uint8),
                duration=3.2,
                fps=25,
            )
            overlaid = CompositeVideoClip([cold_open, bumper], size=(1920, 1080))
            f_opaque = overlaid.get_frame(1.20)
            f_faded = overlaid.get_frame(2.99)
            # At 1.20s bumper covers cold open; at 2.99s alpha fade reveals bright green cold open (G > 200)
            self.assertLess(int(f_opaque[100, 100, 1]), 90)
            self.assertGreater(int(f_faded[100, 100, 1]), 200)

    def test_rendered_assets_news_bumper_mp4_and_cli(self):
        prod_bumper = os.path.join(REPO_ROOT, "assets", "news_bumper.mp4")
        self.assertTrue(os.path.isfile(prod_bumper), "assets/news_bumper.mp4 should exist")
        vc = VideoFileClip(prod_bumper)
        try:
            self.assertEqual(tuple(vc.size), (1920, 1080))
            self.assertGreaterEqual(int(round(vc.fps)), 24)
            self.assertLessEqual(int(round(vc.fps)), 30)
            self.assertGreaterEqual(float(vc.duration), 2.5)
            self.assertLessEqual(float(vc.duration), 5.0)
        finally:
            vc.close()

        # Verify CLI entrypoint end-to-end
        with tempfile.TemporaryDirectory() as td:
            cli_out = os.path.join(td, "cli_bumper.mp4")
            res = subprocess.run(
                [
                    sys.executable,
                    os.path.join(REPO_ROOT, "src", "make_bumper.py"),
                    "--output",
                    cli_out,
                    "--duration",
                    "2.0",
                    "--fps",
                    "25",
                ],
                capture_output=True,
                text=True,
                check=False,
            )
            self.assertEqual(res.returncode, 0, msg=res.stderr)
            self.assertTrue(os.path.isfile(cli_out))
            self.assertGreater(os.path.getsize(cli_out), 10000)

    def test_stage2_pipeline_wiring_and_workflow_moviepy(self):
        sys.path.insert(0, os.path.join(REPO_ROOT, "pipeline"))
        import cloud_mobile_pipeline as cmp

        # 1) Verify workflow pins pillow<12.0 and moviepy>=2.0.0 in all 4 full-video render jobs
        wf_path = os.path.join(REPO_ROOT, ".github", "workflows", "mobile_youtube_pipeline.yml")
        with open(wf_path, "r", encoding="utf-8") as f:
            wf = f.read()
        self.assertGreaterEqual(wf.count('"pillow<12.0"'), 4)
        self.assertGreaterEqual(wf.count('"moviepy>=2.0.0"'), 4)

        # 2) Run _apply_editorial_cards_and_bumper end-to-end (including broken lipsync_clips MP4 fallback test)
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "assets"), exist_ok=True)
            os.makedirs(os.path.join(td, "output", "cloud_motion_clips"), exist_ok=True)
            os.makedirs(os.path.join(td, "output", "lipsync_clips"), exist_ok=True)
            os.makedirs(os.path.join(td, "pipeline", "assets", "studio_host"), exist_ok=True)
            # Create a dummy corrupt lipsync MP4 + valid Cam 2 poster so VideoFileClip fallback path is exercised!
            with open(os.path.join(td, "output", "lipsync_clips", "seg_000.mp4"), "wb") as bf:
                bf.write(b"not_a_valid_mp4")
            Image.new("RGB", (640, 360), (180, 130, 100)).save(
                os.path.join(td, "pipeline", "assets", "studio_host", "unmasked_host_cam2_poster.jpg")
            )
            # Reuse existing rendered bumper to keep test fast
            src_bumper = os.path.join(REPO_ROOT, "assets", "news_bumper.mp4")
            dst_bumper = os.path.join(td, "assets", "news_bumper.mp4")
            with open(src_bumper, "rb") as rf, open(dst_bumper, "wb") as wf_b:
                wf_b.write(rf.read())

            scene_entries = [
                {"start": 0.0, "is_host": True, "video": "output/lipsync_clips/seg_000.mp4"},
                {"start": 12.0, "video": "broll_1.mp4", "crop_mode": "wide"},
                {"start": 20.0, "is_host": True, "video": "host.mp4"},
                {"start": 24.5, "video": "broll_1.mp4", "crop_mode": "tight"},
                {"start": 30.0, "is_host": True, "video": "host.mp4"},
                {"start": 35.0, "video": "broll_2.mp4", "crop_mode": "wide"},
                {"start": 41.0, "video": "broll_2.mp4", "crop_mode": "tight"},
                {"start": 47.0, "video": "broll_1.mp4", "crop_mode": "tight"},
                {"start": 54.0, "is_host": True, "video": "host.mp4"},
                {"start": 80.0, "is_host": True, "video": "host.mp4"},
            ]
            meta = {
                "title": "UK ILR 10 Year Rule | The One Techie Tamil",
                "fact_callouts": [
                    "10 YEARS usual wait for ILR",
                    "High Court legal challenge prepared",
                    "MP petitions filed nationwide",
                ],
                "host_beats": [
                    {
                        "before": "5 YEARS",
                        "after": "10 YEARS",
                        "fact": "Qualifying wait doubled for Skilled Workers",
                        "bullets": [
                            "Preparing *legal action* in High Court",
                            "Large legal fund *raised*",
                            "MP briefing *underway*",
                        ],
                    }
                ],
                "scenes": [
                    {"stamp": "2024 • OLD RULE"},
                    {"stamp": "DEC 2026 • HC 791"},
                    {"stamp": "JAN 2027 • 10 YEARS"},
                ],
            }
            res = cmp._apply_editorial_cards_and_bumper(
                scene_entries,
                meta,
                aligned_story_words=[(25.0, 25.4, "10"), (41.5, 42.0, "legal"), (42.5, 43.0, "fund")],
                speech_delay=0.2,
                total_dur=90.0,
                root_dir=td,
                motion_clips_dir=os.path.join(td, "output", "cloud_motion_clips"),
            )
            self.assertTrue(res["bumper_inserted"])
            self.assertEqual(res["cards_rendered"], 3)
            self.assertEqual(scene_entries[1]["video"], "assets/news_bumper.mp4")
            self.assertEqual(scene_entries[1]["start"], 12.0)
            self.assertGreaterEqual(scene_entries[2]["start"], 15.0)
            self.assertLessEqual(scene_entries[2]["start"], 17.0)
            for rel_p in res["rendered_files"]:
                full_p = os.path.join(td, rel_p)
                self.assertTrue(os.path.isfile(full_p))
                self.assertGreater(os.path.getsize(full_p), 5000)


if __name__ == "__main__":
    unittest.main()

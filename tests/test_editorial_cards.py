import os
import sys
import tempfile
import unittest
import wave

import numpy as np

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if REPO_ROOT not in sys.path:
    sys.path.insert(0, REPO_ROOT)

from src.editorial_cards import (
    _make_video_clip,
    counter_card,
    make_blueprint_grid_array,
    normalize_timestamps,
    pinned_timeline,
    pip_circle,
    torn_paper_list,
)
from src.make_bumper import build_news_bumper_clip, render_news_bumper

try:
    from moviepy import CompositeVideoClip
except ImportError:
    from moviepy.editor import CompositeVideoClip  # type: ignore


class EditorialCardsAndBumperTests(unittest.TestCase):
    def _dummy_presenter_clip(self, duration: float = 4.0):
        def make_host(t: float) -> np.ndarray:
            arr = np.full((720, 1280, 3), (28, 36, 44), dtype=np.uint8)
            # Simulated warm studio presenter silhouette in center
            arr[140:680, 460:820] = (198, 148, 118)
            return arr

        return _make_video_clip(make_host, duration=duration, fps=25)

    def test_blueprint_grid_dimensions_and_palette(self):
        bg = make_blueprint_grid_array(size=(1920, 1080), grid_px=48)
        self.assertEqual(bg.shape, (1080, 1920, 3))
        self.assertEqual(bg.dtype, np.uint8)
        # Center should be brighter than dark vignetted corner
        self.assertGreater(int(bg[540, 960].sum()), int(bg[4, 4].sum()))

    def test_faster_whisper_timestamp_normalization(self):
        fw_words = [
            {"word": "First", "start": 0.20, "end": 0.45},
            {"word": "Preparing", "start": 0.50, "end": 0.80},
            {"word": "legal", "start": 0.82, "end": 1.10},
            {"word": "action", "start": 1.12, "end": 1.45},
            {"word": "Large", "start": 1.90, "end": 2.15},
            {"word": "fund", "start": 2.18, "end": 2.40},
            {"word": "raised", "start": 2.42, "end": 2.80},
        ]
        items = ["Preparing *legal action*", "Large fund *raised*"]
        ts = normalize_timestamps(fw_words, count=2, items=items)
        self.assertEqual(len(ts), 2)
        self.assertAlmostEqual(ts[0], 0.82, places=2)
        self.assertAlmostEqual(ts[1], 2.42, places=2)

    def test_torn_paper_list_progressive_reveal_and_pip(self):
        pip = pip_circle(self._dummy_presenter_clip(4.5), size=240, border_color="#F7D117")
        clip = torn_paper_list(
            tag="WHO IS FIGHTING IT",
            title="SKILL MIGRANTS ALLIANCE",
            items=[
                "Preparing *legal action*",
                "Large fund *raised*",
                "MP briefing *underway*",
            ],
            timestamps=[0.4, 1.4, 2.4],
            source="skillmigrantsalliance.co.uk, Dec 2026",
            pip_clip=pip,
        )
        f_early = clip.get_frame(0.25)
        f_late = clip.get_frame(3.10)
        self.assertEqual(f_early.shape, (1080, 1920, 3))
        self.assertEqual(f_late.shape, (1080, 1920, 3))
        # Later frame has revealed rows + yellow highlighter swipes so pixels differ significantly
        self.assertGreater(float(np.abs(f_late.astype(np.int16) - f_early.astype(np.int16)).mean()), 0.5)

    def test_counter_card_ease_out_and_red_ellipse(self):
        clip = counter_card(
            tag="FROM 27 JANUARY 2027",
            start_val=5,
            end_val=10,
            prefix="",
            suffix=" YEARS",
            draw_circle=True,
            duration=3.6,
            subtitle="Usual wait for *Skilled Workers*",
            before_tag="BEFORE",
            before_value="5 YEARS",
        )
        f0 = clip.get_frame(0.35)
        f1 = clip.get_frame(2.80)
        self.assertEqual(f0.shape, (1080, 1920, 3))
        self.assertEqual(f1.shape, (1080, 1920, 3))
        self.assertGreater(float(np.abs(f1.astype(np.int16) - f0.astype(np.int16)).mean()), 1.0)

    def test_pinned_timeline_sequential_drop_and_string(self):
        cards = [
            {"tag": "2024", "title": "5 YEAR RULE", "body": "Standard Skilled Worker route to ILR"},
            {"tag": "DEC 2026", "title": "HC 791 TABLED", "body": "Home Office doubles qualifying wait"},
            {"tag": "JAN 2027", "title": "10 YEAR WAIT", "body": "Legal challenge & MP petitions filed"},
        ]
        clip = pinned_timeline(cards, timestamps=[0.3, 1.3, 2.3], tag="TIMELINE OF THE CHANGE")
        fa = clip.get_frame(0.55)
        fb = clip.get_frame(3.20)
        self.assertEqual(fa.shape, (1080, 1920, 3))
        self.assertEqual(fb.shape, (1080, 1920, 3))
        self.assertGreater(float(np.abs(fb.astype(np.int16) - fa.astype(np.int16)).mean()), 2.0)

    def test_pip_circle_compositing_bottom_right(self):
        base = _make_video_clip(lambda _t: make_blueprint_grid_array(), duration=2.0, fps=25)
        badge = pip_circle(self._dummy_presenter_clip(2.0), size=240, border_color="#F7D117")
        comp = CompositeVideoClip([base, badge], size=(1920, 1080))
        fr = comp.get_frame(1.0)
        self.assertEqual(fr.shape, (1080, 1920, 3))
        # Bottom-right PiP center should show the presenter flesh-tone RGB rather than dark teal grid
        self.assertGreater(int(fr[1080 - 46 - 120, 1920 - 54 - 120, 0]), 150)

    def test_news_bumper_phases_alpha_fade_and_optional_sfx(self):
        with tempfile.TemporaryDirectory() as td:
            whoosh_wav = os.path.join(td, "whoosh.wav")
            with wave.open(whoosh_wav, "wb") as wf:
                wf.setnchannels(1)
                wf.setsampwidth(2)
                wf.setframerate(24000)
                wf.writeframes(b"\x00\x00" * 12000)

            bumper = build_news_bumper_clip(duration=3.0, fps=25, whoosh_path=whoosh_wav)
            self.assertIsNotNone(bumper.audio)
            self.assertIsNotNone(bumper.mask)
            f_slide = bumper.get_frame(0.35)
            f_hold = bumper.get_frame(1.60)
            f_end = bumper.get_frame(2.98)
            self.assertEqual(f_hold.shape, (1080, 1920, 3))
            self.assertGreater(float(f_hold.mean()), float(f_end.mean()))
            self.assertAlmostEqual(float(bumper.mask.get_frame(1.50)[540, 960]), 1.0, places=2)
            self.assertLess(float(bumper.mask.get_frame(2.98)[540, 960]), 0.10)

            out_mp4 = os.path.join(td, "test_bumper.mp4")
            render_news_bumper(output_path=out_mp4, duration=3.0, fps=25)
            self.assertTrue(os.path.isfile(out_mp4))
            self.assertGreater(os.path.getsize(out_mp4), 10000)


if __name__ == "__main__":
    unittest.main()

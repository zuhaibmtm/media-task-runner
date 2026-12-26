"""Tests for src.sarhoon_reel 9:16 vertical Tamil explainer templates."""

import os
import unittest

import numpy as np

from src.explainer_cards import BlueprintTheme, SubtitleCue
from src.sarhoon_reel import (
    ReelBarCompareData,
    ReelMathCard,
    attach_reel_subtitles,
    diagonal_wipe_transition,
    reel_bar_compare,
    reel_checklist,
    reel_comparison_math,
    reel_document_card,
    reel_talking_head,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAM2_VIDEO = os.path.join(REPO_ROOT, "pipeline", "assets", "studio_host", "unmasked_host_studio_cam2_1080p.mp4")
CAM2_MATTE = os.path.join(REPO_ROOT, "pipeline", "assets", "studio_host", "unmasked_host_studio_cam2_matte_1080p.mp4")
CAM2_POSTER = os.path.join(REPO_ROOT, "pipeline", "assets", "studio_host", "unmasked_host_cam2_poster.jpg")


class TestSarhoonReel(unittest.TestCase):
    def setUp(self):
        self.theme = BlueprintTheme(width=1080, height=1920, fps=12)
        self.presenter = CAM2_VIDEO if os.path.exists(CAM2_VIDEO) else CAM2_POSTER
        self.matte = CAM2_MATTE if os.path.exists(CAM2_MATTE) else None

    def test_reel_talking_head(self):
        clip = reel_talking_head(self.presenter, duration=1.5, theme=self.theme)
        frame = clip.get_frame(0.5)
        self.assertEqual(frame.shape, (1920, 1080, 3))
        self.assertEqual(frame.dtype, np.uint8)
        clip.close()

    def test_reel_document_card_animates_and_stamps(self):
        clip = reel_document_card(
            "அதிகாரப்பூர்வ அறிவிப்பு",
            "புதிய விதி 2026",
            [("பிரிவு", "Skilled Worker"), ("காலம்", "10 ஆண்டுகள்")],
            "£1,500",
            duration=2.4,
            presenter_path=self.presenter,
            matte_path=self.matte,
            theme=self.theme,
        )
        f0 = clip.get_frame(0.1)
        f1 = clip.get_frame(2.0)
        self.assertEqual(f1.shape, (1920, 1080, 3))
        self.assertFalse(np.array_equal(f0, f1))
        clip.close()

    def test_reel_comparison_math_animates(self):
        top = ReelMathCard("சிறிய உற்பத்தியாளர்", "100 கிலோ", "1,500 ÷ 100", "£15/கிலோ", (239, 68, 68, 255), "pound")
        bot = ReelMathCard("பெரிய நிறுவனம்", "10,000 கிலோ", "1,500 ÷ 10,000", "15p/கிலோ", (22, 163, 74, 255), "check")
        clip = reel_comparison_math(top, bot, duration=2.4, theme=self.theme)
        f0 = clip.get_frame(0.1)
        f1 = clip.get_frame(2.1)
        self.assertEqual(f1.shape, (1920, 1080, 3))
        self.assertFalse(np.array_equal(f0, f1))
        clip.close()

    def test_reel_bar_compare_animates(self):
        data = ReelBarCompareData(
            header="ஒரே கட்டணம்: £1,500",
            left_label="சிறியவர்",
            left_value_text="£15",
            left_ratio=0.92,
            right_label="பெரியவர்",
            right_value_text="15p",
            right_ratio=0.12,
            impact_big="100",
            impact_sub="மடங்கு",
        )
        clip = reel_bar_compare(data, duration=2.2, presenter_path=self.presenter, matte_path=self.matte, theme=self.theme)
        f0 = clip.get_frame(0.1)
        f1 = clip.get_frame(1.8)
        self.assertEqual(f1.shape, (1920, 1080, 3))
        self.assertFalse(np.array_equal(f0, f1))
        clip.close()

    def test_reel_checklist_animates(self):
        items = [
            ("doc", "ஆவணச் செலவு"),
            ("pound", "முகவர் கட்டணம்"),
            ("clock", "நேர விரயம்"),
            ("shield", "போக்குவரத்து"),
        ]
        clip = reel_checklist("சான்றிதழ் மட்டும் அல்ல...", items, duration=2.4, presenter_path=self.presenter, matte_path=self.matte, theme=self.theme)
        f0 = clip.get_frame(0.05)
        f1 = clip.get_frame(2.1)
        self.assertEqual(f1.shape, (1920, 1080, 3))
        self.assertFalse(np.array_equal(f0, f1))
        clip.close()

    def test_diagonal_wipe_and_subtitles(self):
        a = reel_talking_head(self.presenter, duration=1.2, theme=self.theme)
        b = reel_checklist("முக்கியப் புள்ளிகள்", [("doc", "ஆவணச் செலவு")], duration=1.2, theme=self.theme)
        wiped = diagonal_wipe_transition(a, b, wipe_dur=0.4, theme=self.theme)
        self.assertAlmostEqual(wiped.duration, 2.0, places=2)
        mid = wiped.get_frame(1.0)
        self.assertEqual(mid.shape, (1920, 1080, 3))
        # Mid-wipe frame should contain bright yellow band pixels (250, 204, 21)
        yellow_mask = (mid[:, :, 0] > 235) & (mid[:, :, 1] > 190) & (mid[:, :, 2] < 45)
        self.assertTrue(np.any(yellow_mask))

        subbed = attach_reel_subtitles(
            wiped,
            [SubtitleCue("சிறிய உற்பத்தியாளருக்கு 100 மடங்கு அதிக செலவு.", 0.0, 2.0, keywords=("100 மடங்கு",))],
            theme=self.theme,
        )
        sf = subbed.get_frame(0.4)
        self.assertEqual(sf.shape, (1920, 1080, 3))
        self.assertFalse(np.array_equal(wiped.get_frame(0.4), sf))
        subbed.close()
        wiped.close()
        b.close()
        a.close()


if __name__ == "__main__":
    unittest.main()

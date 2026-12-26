"""Tests for src.explainer_cards motion-graphics templates."""

import os
import unittest

import numpy as np

from src.explainer_cards import (
    BarCompareData,
    BlueprintTheme,
    ChecklistItem,
    ComparisonCardData,
    DocumentField,
    StatCounterData,
    SubtitleCue,
    TimelineStep,
    WhisperWord,
    apply_diagonal_wipe_edges,
    bar_compare,
    build_blueprint_background,
    checklist_stack,
    comparison_cards,
    document_stamp,
    presenter_pip,
    render_animated_blueprint_bg,
    render_explainer_slot_mp4,
    resolve_cue_times,
    resolve_tamil_font,
    stamp_pip,
    stat_counter,
    timeline_steps,
)

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
CAM2_VIDEO = os.path.join(REPO_ROOT, "pipeline", "assets", "studio_host", "unmasked_host_studio_cam2_1080p.mp4")
CAM2_MATTE = os.path.join(REPO_ROOT, "pipeline", "assets", "studio_host", "unmasked_host_studio_cam2_matte_1080p.mp4")
CAM2_POSTER = os.path.join(REPO_ROOT, "pipeline", "assets", "studio_host", "unmasked_host_cam2_poster.jpg")


class TestExplainerCards(unittest.TestCase):
    def setUp(self):
        self.theme = BlueprintTheme(fps=10)
        self.words = [
            WhisperWord("புதிய", 0.2, 0.5),
            WhisperWord("£150", 0.8, 1.2),
            WhisperWord("10", 1.6, 2.0),
            WhisperWord("ரத்து", 2.4, 2.9),
        ]

    def test_blueprint_background_and_font(self):
        bg = build_blueprint_background(self.theme)
        self.assertEqual(bg.size, (1920, 1080))
        # Off-grid pixel should be exact #0E2238
        self.assertEqual(bg.getpixel((5, 5))[:3], (14, 34, 56))
        # On-grid pixel (0, 5) should be brighter than off-grid due to 15% white grid line
        self.assertGreater(bg.getpixel((0, 5))[0], 14)
        font_path = resolve_tamil_font()
        self.assertTrue(os.path.exists(font_path))

    def test_resolve_cue_times_matches_whisper_triggers(self):
        cues = [
            ChecklistItem("Fine capped", trigger="£150"),
            ChecklistItem("Grace period", trigger="10"),
            ChecklistItem("Auto cancel", trigger="ரத்து"),
        ]
        times = resolve_cue_times(cues, self.words)
        self.assertEqual(times, [0.8, 1.6, 2.4])

    def test_checklist_stack_and_stamp_pip_frames(self):
        items = [
            ChecklistItem("அபராதம் £150 ஆக குறைப்பு", icon="pound", trigger="£150"),
            ChecklistItem("10 நிமிடம் சலுகை நேரம்", icon="clock", trigger="10"),
        ]
        subs = [SubtitleCue("புதிய விதிப்படி £150 வரை சலுகை!", 0.0, 2.5, keywords=("£150",))]
        clip = checklist_stack(
            items,
            duration=2.5,
            title="முக்கிய புதிய விதிகள்",
            whisper_words=self.words,
            subtitles=subs,
            theme=self.theme,
        )
        presenter = CAM2_VIDEO if os.path.exists(CAM2_VIDEO) else CAM2_POSTER
        pip_clip = stamp_pip(clip, presenter, theme=self.theme)
        frame = pip_clip.get_frame(1.8)
        self.assertEqual(frame.shape, (1080, 1920, 3))
        self.assertEqual(frame.dtype, np.uint8)
        pip_clip.close()
        clip.close()

    def test_comparison_cards_frames(self):
        cards = [
            ComparisonCardData("சிறிய பிழைகள்", "பழைய விதி", "£100", "புதிய விதி", "£20", "80% குறைவு", time=0.2),
            ComparisonCardData("வதிவிடக் காலம்", "தற்போது", "5 வருடம்", "புதிய திட்டம்", "10 வருடம்", "2 மடங்கு", time=0.8),
        ]
        clip = comparison_cards(cards, duration=2.0, title="பழைய vs புதிய கணக்கு", theme=self.theme)
        frame = clip.get_frame(1.5)
        self.assertEqual(frame.shape, (1080, 1920, 3))
        clip.close()

    def test_document_stamp_frames(self):
        fields = [
            DocumentField("விண்ணப்பப் பிரிவு", "Skilled Worker விசா", time=0.2),
            DocumentField("புதிய பரிந்துரை", "10 ஆண்டுகள் வதிவிடம்", time=0.6),
        ]
        clip = document_stamp(
            "உள்துறை அமைச்சகம் • #2026-UK",
            fields,
            stamp_text="10 வருடம்!",
            duration=2.0,
            stamp_time=1.0,
            theme=self.theme,
        )
        before_stamp = clip.get_frame(0.8)
        after_stamp = clip.get_frame(1.5)
        self.assertEqual(before_stamp.shape, (1080, 1920, 3))
        self.assertFalse(np.array_equal(before_stamp, after_stamp))
        clip.close()

    def test_presenter_pip_styles(self):
        cards = [ComparisonCardData("பிழைகள்", "பழைய விதி", "£100", "புதிய விதி", "£20", time=0.1)]
        base = comparison_cards(cards, duration=1.5, theme=self.theme)
        presenter = CAM2_VIDEO if os.path.exists(CAM2_VIDEO) else CAM2_POSTER
        for style in ("cutout", "glass_card", "circle_badge"):
            pip = presenter_pip(base, presenter, style=style, matte_path=CAM2_MATTE, theme=self.theme)
            frame = pip.get_frame(0.8)
            self.assertEqual(frame.shape, (1080, 1920, 3))
            pip.close()
        base.close()

    def test_stat_counter_and_timeline_steps(self):
        sc = stat_counter(
            StatCounterData("பாக்ஸிங் டே விற்பனை", 3.73, prefix="£", suffix="B", decimals=2, badge="2026 DATA", subtext="முந்தைய ஆண்டை விட குறைவு"),
            duration=1.8,
            title="முக்கியப் புள்ளிவிவரம்",
            theme=self.theme,
        )
        f0 = sc.get_frame(0.2)
        f1 = sc.get_frame(1.4)
        self.assertEqual(f1.shape, (1080, 1920, 3))
        self.assertFalse(np.array_equal(f0, f1))
        sc.close()

        tl = timeline_steps(
            [
                TimelineStep("2024", "முதல் அறிவிப்பு", time=0.2),
                TimelineStep("2025", "மசோதா தாக்கல்", time=0.7),
                TimelineStep("2026", "புதிய விதி அமல்", time=1.2),
            ],
            duration=1.8,
            title="காலவரிசை",
            theme=self.theme,
        )
        t0 = tl.get_frame(0.3)
        t1 = tl.get_frame(1.5)
        self.assertEqual(t1.shape, (1080, 1920, 3))
        self.assertFalse(np.array_equal(t0, t1))
        tl.close()

    def test_animated_grid_and_floating_behind_host(self):
        g0 = np.array(render_animated_blueprint_bg(0.0, self.theme))
        g1 = np.array(render_animated_blueprint_bg(1.2, self.theme))
        self.assertFalse(np.array_equal(g0, g1))

        import sys
        sys.path.insert(0, os.path.join(REPO_ROOT, "pipeline"))
        from infographic_canvas import render_behind_host_layer
        from PIL import Image

        base = Image.new("RGB", (1920, 1080), (18, 24, 34))
        out = render_behind_host_layer(
            base,
            {"mode": "floating_card", "title": "RIGHT TO REST", "sub": "New UK 2026 Rule", "color": [250, 204, 21]},
            elapsed=0.6,
            seg_dur=3.0,
            host_cam=2,
        )
        self.assertFalse(np.array_equal(np.array(base), np.array(out)))

    def test_bar_compare_wipe_and_no_host_export(self):
        import tempfile

        bdata = BarCompareData(
            header="ஒரே கட்டணம்: £1,500",
            left_label="சிறியவர்",
            left_value_text="£15",
            left_ratio=0.92,
            right_label="பெரியவர்",
            right_value_text="15p",
            right_ratio=0.14,
            impact_big="100",
            impact_sub="மடங்கு",
        )
        bc = bar_compare(bdata, duration=2.5, title="ஒரே கட்டணம்: £1,500", theme=self.theme)
        f_early = bc.get_frame(0.1)
        f_late = bc.get_frame(1.8)
        self.assertEqual(f_late.shape, (1080, 1920, 3))
        self.assertFalse(np.array_equal(f_early, f_late))

        wiped = apply_diagonal_wipe_edges(bc, wipe_dur=0.35, theme=self.theme)
        mid_intro = wiped.get_frame(0.18)
        # Should contain yellow diagonal stripe pixels during intro wipe
        yellow_mask = (mid_intro[:, :, 0] > 235) & (mid_intro[:, :, 1] > 190) & (mid_intro[:, :, 2] < 45)
        self.assertTrue(np.any(yellow_mask))
        wiped.close()
        bc.close()

        with tempfile.TemporaryDirectory() as tmp:
            out_mp4 = os.path.join(tmp, "bar_no_host.mp4")
            saved = render_explainer_slot_mp4(
                out_mp4,
                slot_kind="bar_compare",
                title="ஒரே கட்டணம்: £1,500",
                duration=2.5,
                presenter_path=None,
                matte_path=None,
                bar_data=bdata,
                wipe_edges=True,
                theme=BlueprintTheme(fps=8),
            )
            self.assertTrue(os.path.exists(saved))
            self.assertGreater(os.path.getsize(saved), 5000)


if __name__ == "__main__":
    unittest.main()

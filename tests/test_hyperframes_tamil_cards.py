"""Unit tests for HyperFrames Tamil card builders, strict acoustic sync, and Manim currency fix."""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PIPELINE_DIR = os.path.join(REPO_ROOT, "pipeline")
MOTION_DIR = os.path.join(PIPELINE_DIR, "motion_templates")
for p in (REPO_ROOT, PIPELINE_DIR, MOTION_DIR):
    if p not in sys.path:
        sys.path.insert(0, p)

import cloud_mobile_pipeline as cmp
import manim_explainer as me
import render_motion_clip as rmc


class TestHyperFramesTamilCards(unittest.TestCase):
    def _assert_valid_scene(self, index_html: str, scene_html: str, expected_text: str):
        self.assertIn('data-composition-id="main"', index_html)
        self.assertIn('<template>', scene_html)
        self.assertIn('window.__timelines["scene"] = tl', scene_html)
        self.assertIn("Noto Sans Tamil", scene_html)
        self.assertIn("Nirmala UI", scene_html)
        for color in ("#F7D117", "#0E2832", "#F4EFE6", "#C82828"):
            self.assertIn(color, scene_html)
        self.assertNotIn("ott-badge", scene_html)
        self.assertIn(expected_text, scene_html)

    def test_four_tamil_builders_valid_html(self):
        idx1, sc1 = rmc._build_tamil_comparison_cards_html(
            {
                "title": "பழைய vs புதிய கணக்கு",
                "left_badge": "பழைய விதி",
                "left_value": "£3.81B",
                "right_badge": "புதிய நிலை",
                "right_value": "£3.73B",
                "delta": "-£80M",
            },
            5.2,
        )
        self._assert_valid_scene(idx1, sc1, "£3.81B")

        idx2, sc2 = rmc._build_tamil_bar_compare_html(
            {
                "title": "ஒரே கட்டணம்: £1,500",
                "left_label": "சிறியவர்",
                "left_value": "£15",
                "right_label": "பெரியவர்",
                "right_value": "15p",
                "impact_big": "100",
                "impact_sub": "மடங்கு",
            },
            5.2,
        )
        self._assert_valid_scene(idx2, sc2, "மடங்கு")

        idx3, sc3 = rmc._build_tamil_checklist_pills_html(
            {
                "title": "சான்றிதழ் மட்டும் அல்ல...",
                "items": ["ஆவணச் செலவு", "முகவர் கட்டணம்", "நேர விரயம்"],
            },
            5.2,
        )
        self._assert_valid_scene(idx3, sc3, "ஆவணச் செலவு")

        idx4, sc4 = rmc._build_tamil_document_stamp_html(
            {
                "title": "அதிகாரப்பூர்வ அறிவிப்பு",
                "fields": [
                    {"label": "விண்ணப்பப் பிரிவு", "value": "Skilled Worker விசா"},
                    {"label": "புதிய பரிந்துரை", "value": "10 ஆண்டுகள் வதிவிடம்"},
                ],
                "stamp": "10 வருடம்!",
            },
            5.2,
        )
        self._assert_valid_scene(idx4, sc4, "10 வருடம்!")
        self.assertIn("padding: 22px 430px 22px 0", sc4)

    def test_strict_tamil_card_cue_sync_and_gating(self):
        words = [
            (2.0, 2.4, "புதிய"),
            (2.5, 3.0, "விற்பனை"),
            (10.0, 10.6, "£3.73B"),
            (11.0, 11.4, "குறைவு"),
        ]
        # Empty cues -> None ("only when needed")
        self.assertIsNone(cmp._find_synced_tamil_card_cue(words, 0.2, 5.0, 22.0, set(), []))

        # Incomplete card -> skipped silently
        bad_cue = [{"style": "tamil_comparison_cards", "trigger_word": "£3.73B", "left_value": "£3.81B"}]
        self.assertIsNone(cmp._find_synced_tamil_card_cue(words, 0.2, 5.0, 22.0, set(), bad_cue))

        # Valid card -> strictly locked to spoken timestamp (10.0 + 0.2 - 0.12 = 10.08)
        good_cue = [
            {
                "style": "tamil_comparison_cards",
                "trigger_word": "£3.73B",
                "title": "விற்பனை சரிவு",
                "left_value": "£3.81B",
                "right_value": "£3.73B",
            }
        ]
        match = cmp._find_synced_tamil_card_cue(words, 0.2, 5.0, 22.0, set(), good_cue, card_dur=5.2)
        self.assertIsNotNone(match)
        t_lock, style, _cfg, idx, dur = match
        self.assertAlmostEqual(t_lock, 10.08, places=2)
        self.assertEqual(style, "tamil_comparison_cards")
        self.assertEqual(idx, 0)
        self.assertEqual(dur, 5.2)

        # Already-used cue index -> None
        self.assertIsNone(cmp._find_synced_tamil_card_cue(words, 0.2, 5.0, 22.0, {0}, good_cue))

    def test_manim_preserves_currency_symbols(self):
        self.assertEqual(me._clean_ascii_label("£3.81B"), "£3.81B")
        self.assertEqual(me._clean_ascii_label("€120 • ₹500"), "€120 • ₹500")

    def test_html_escaping_and_fit_script_injection(self):
        evil = 'A & B <script>alert("x")</script> தமிழ்'
        _, sc_cmp = rmc._build_tamil_comparison_cards_html(
            {"title": evil, "left_value": "£10", "right_value": "£5"}, 5.2
        )
        _, sc_bar = rmc._build_tamil_bar_compare_html(
            {"title": evil, "left_value": "£10", "right_value": "£5"}, 5.2
        )
        _, sc_ck = rmc._build_tamil_checklist_pills_html(
            {"title": evil, "items": [evil, "இரண்டாவது"]}, 5.2
        )
        _, sc_doc = rmc._build_tamil_document_stamp_html(
            {"title": evil, "fields": [{"label": "k", "value": evil}, {"label": "k2", "value": "v2"}]}, 5.2
        )
        for sc in (sc_cmp, sc_bar, sc_ck, sc_doc):
            self.assertNotIn("<script>alert", sc)
            self.assertIn("&lt;script&gt;", sc)
            self.assertIn("&amp;", sc)
            injected = rmc._inject_fit_script(sc)
            self.assertIn("function fitAll()", injected)

    def test_card_limits_icons_and_bar_clamping(self):
        # Comparison caps at 2 cards (#cc0, #cc1)
        _, sc_cmp = rmc._build_tamil_comparison_cards_html(
            {
                "title": "ஒப்பீடு",
                "cards": [
                    {"left_value": "£10", "right_value": "£5"},
                    {"left_value": "£20", "right_value": "£10"},
                    {"left_value": "£30", "right_value": "£15"},
                ],
            },
            5.2,
        )
        self.assertIn('id="cc0"', sc_cmp)
        self.assertIn('id="cc1"', sc_cmp)
        self.assertNotIn('id="cc2"', sc_cmp)

        # Checklist caps at 4 items (#cp0..#cp3) and falls back unknown icon to check SVG
        _, sc_ck = rmc._build_tamil_checklist_pills_html(
            {
                "title": "பட்டியல்",
                "items": [
                    {"icon": "nonexistent_icon", "text": "ஒன்று"},
                    "இரண்டு",
                    {"icon": "clock", "text": "மூன்று"},
                    {"icon": "shield", "text": "நான்கு"},
                    "ஐந்து",
                ],
            },
            5.2,
        )
        for i in range(4):
            self.assertIn(f'id="cp{i}"', sc_ck)
        self.assertNotIn('id="cp4"', sc_ck)
        self.assertIn(rmc._TAMIL_CARD_SVGS["check"], sc_ck)

        # Bar ratios clamp cleanly to [0.10, 1.0] (42px..420px)
        _, sc_bar = rmc._build_tamil_bar_compare_html(
            {"title": "விகிதம்", "left_value": "£99", "right_value": "£1", "left_ratio": 5.0, "right_ratio": 0.01},
            5.2,
        )
        self.assertIn("height: 420px;", sc_bar)
        self.assertIn("height: 42px;", sc_bar)

        # Document caps at 4 fields (#dr0..#dr3) and wipe bands start off-screen
        _, sc_doc = rmc._build_tamil_document_stamp_html(
            {
                "title": "அறிவிப்பு",
                "fields": [{"label": f"L{i}", "value": f"V{i}"} for i in range(5)],
                "stamp": "10 வருடம்!",
            },
            5.2,
        )
        for i in range(4):
            self.assertIn(f'id="dr{i}"', sc_doc)
        self.assertNotIn('id="dr4"', sc_doc)
        self.assertIn("left: -1480px;", sc_doc)
        self.assertIn("left: -652px;", sc_doc)

    def test_sync_edge_cases_window_clamping_and_validation(self):
        words = [
            (2.0, 2.4, "ஆரம்பம்"),
            (5.1, 5.5, "(£3.73B),"),
            (18.5, 19.0, "விதி"),
            (25.0, 25.5, "கடைசி"),
        ]
        # Window too short (< card_dur + 0.5)
        self.assertIsNone(
            cmp._find_synced_tamil_card_cue(
                words,
                0.0,
                5.0,
                9.0,
                set(),
                [{"style": "tamil_bar_compare", "trigger_word": "£3.73B", "left_value": "£15", "right_value": "15p"}],
                card_dur=5.2,
            )
        )
        # Trigger outside [win_lo, win_hi - 2.0]
        self.assertIsNone(
            cmp._find_synced_tamil_card_cue(
                words,
                0.0,
                5.0,
                20.0,
                set(),
                [{"style": "tamil_bar_compare", "trigger_word": "விதி", "left_value": "£15", "right_value": "15p"}],
                card_dur=5.2,
            )
        )
        # Punctuated token matches trigger & clamps to win_lo
        m1 = cmp._find_synced_tamil_card_cue(
            words,
            0.0,
            5.0,
            22.0,
            set(),
            [{"style": "tamil_bar_compare", "trigger_word": "£3.73B", "left_value": "£15", "right_value": "15p"}],
            card_dur=5.2,
        )
        self.assertIsNotNone(m1)
        self.assertEqual(m1[0], 5.0)
        # Boundary clamping keeps end inside win_hi (20.0 - 5.2 = 14.8)
        m2 = cmp._find_synced_tamil_card_cue(
            [(17.8, 18.0, "விதி")],
            0.0,
            5.0,
            20.0,
            set(),
            [{"style": "tamil_bar_compare", "trigger_word": "விதி", "left_value": "£15", "right_value": "15p"}],
            card_dur=5.2,
        )
        self.assertIsNotNone(m2)
        self.assertAlmostEqual(m2[0], 14.8, places=2)

        # Validation rejections
        self.assertFalse(cmp._is_valid_tamil_card("unknown_style", {"left_value": "1", "right_value": "2"}))
        self.assertFalse(cmp._is_valid_tamil_card("tamil_comparison_cards", {"left_value": "1"}))
        self.assertFalse(cmp._is_valid_tamil_card("tamil_checklist_pills", {"items": ["ஒரே ஒரு"]}))
        self.assertFalse(cmp._is_valid_tamil_card("tamil_document_stamp", {"fields": [{"label": "a", "value": "b"}]}))
        self.assertTrue(
            cmp._is_valid_tamil_card("tamil_comparison_cards", {"cards": [{"left_value": "£5", "right_value": "£10"}]})
        )

        # Sequential matching respects used_indices
        cues = [
            {"style": "tamil_checklist_pills", "trigger_word": "£3.73B", "items": ["a", "b"]},
            {"style": "tamil_document_stamp", "trigger_word": "விதி", "fields": [{"label": "k", "value": "v"}, {"label": "k2", "value": "v2"}]},
        ]
        hit0 = cmp._find_synced_tamil_card_cue(words, 0.0, 4.0, 22.0, set(), cues, card_dur=5.2)
        self.assertEqual(hit0[3], 0)
        hit1 = cmp._find_synced_tamil_card_cue(words, 0.0, 4.0, 22.0, {hit0[3]}, cues, card_dur=5.2)
        self.assertEqual(hit1[3], 1)

    def test_behind_host_connector_phrases_and_dedup(self):
        seen = set()
        r1 = cmp._extract_strict_spoken_behind_text(
            [(0.1, 0.4, "Right"), (0.4, 0.6, "to"), (0.6, 1.0, "Rest")], 0.0, 0.0, 2.0, seen
        )
        self.assertEqual(r1["title"], "RIGHT TO REST")
        # Duplicate call returns None
        r1_dup = cmp._extract_strict_spoken_behind_text(
            [(0.1, 0.4, "Right"), (0.4, 0.6, "to"), (0.6, 1.0, "Rest")], 0.0, 0.0, 2.0, seen
        )
        self.assertIsNone(r1_dup)

        r2 = cmp._extract_strict_spoken_behind_text(
            [(0.1, 0.4, "House"), (0.4, 0.6, "of"), (0.6, 1.0, "Lords")], 0.0, 0.0, 2.0, set()
        )
        self.assertEqual(r2["title"], "HOUSE OF LORDS")

        # Trailing connector with no 3rd word must NOT produce "RIGHT TO"
        r3 = cmp._extract_strict_spoken_behind_text(
            [(0.1, 0.4, "Right"), (0.4, 0.6, "to")], 0.0, 0.0, 2.0, set()
        )
        self.assertEqual(r3["title"], "RIGHT")

    def test_manim_edge_cases(self):
        self.assertEqual(me._clean_ascii_label("£10 – €20 — ₹500 • 50% 🔥 தமிழ்"), "£10 – €20 — ₹500 • 50%")
        self.assertEqual(len(me._clean_ascii_label("A" * 60, max_len=12)), 12)
        self.assertEqual(me.render_manim_comparison_clip("unused.mp4", "TITLE", [("ONLY", "1", 0.5, "#38BDF8")]), "")

    def test_workflow_contracts_hyperframes_manim_voice_and_cleanup(self):
        wf_path = os.path.join(REPO_ROOT, ".github", "workflows", "mobile_youtube_pipeline.yml")
        with open(wf_path, "r", encoding="utf-8") as f:
            wf = f.read()
        self.assertIn("hyperframes@0.9.104", wf)
        self.assertIn("manim", wf)
        voices = [ln.strip() for ln in wf.splitlines() if "GEMINI_TTS_VOICE:" in ln]
        self.assertEqual(len(voices), 6)
        self.assertTrue(all("'voice_aern70v5n8dv'" in v for v in voices))
        self.assertIn("contains(github.event.comment.body, '/cleanup_lipsync')", wf)
        self.assertNotIn("if: success() && contains(github.event.comment.body, '/direct_lipsync')", wf)

    def test_tamil_card_dynamic_fallback_when_trigger_rewritten(self):
        # If polish/fact-check rewrote trigger_word ('சம்பளம்' -> 'Salary'), card must still lock onto its own number ('5')
        cues = [
            {
                "style": "tamil_comparison_cards",
                "trigger_word": "சம்பளம்",
                "title": "கியூபா பொருளாதார நிலை",
                "left_value": "$20",
                "right_value": "$5",
                "delta": "-75%",
            }
        ]
        aligned = [
            (2.0, 2.4, "மாச"),
            (2.4, 2.9, "Salary"),
            (2.9, 3.2, "வெறும்"),
            (3.2, 3.6, "5"),
            (3.6, 4.1, "Dollar"),
        ]
        hit = cmp._find_synced_tamil_card_cue(aligned, 0.0, 0.0, 12.0, set(), tamil_cues=cues, card_dur=5.2)
        self.assertIsNotNone(hit)
        t_hit, style_hit, _cfg, idx_hit, dur_hit = hit
        self.assertEqual(style_hit, "tamil_comparison_cards")
        self.assertEqual(idx_hit, 0)
        self.assertEqual(t_hit, 3.08)
        self.assertEqual(dur_hit, 5.2)

    def test_anti_drift_numeric_anchor_and_orphan_behind_host_fixes(self):
        import upload_youtube as uy

        # 1) Exact jdlloH6kVgo title bug: 119-byte bilingual title keeps '15 வருட PR விதி' intact (<=100 UTF-8 bytes, no '15...')
        raw_t = "UK Small Boat Arrivals 40% சரிவு! 😱 புதிய 15 வருட PR விதி | The One Techie Tamil"
        clean_meta = uy.sanitize_youtube_metadata({"title": raw_t, "description": "test", "tags": []})
        self.assertLessEqual(len(clean_meta["title"].encode("utf-8")), 100)
        self.assertIn("15 வருட PR விதி", clean_meta["title"])
        self.assertNotIn("15...", clean_meta["title"])

        # 1b) Over-100-byte title even AFTER stripping brand suffix must trim cleanly via _trim_utf8_bytes (no IndexError!)
        long_tamil_t = "2027 இல் AI & Tech பங்குகள் வீழ்ச்சியா? 😱 தங்கம் மற்றும் FTSE 100 பாதுகாப்பானதா? முழு விளக்கம் | The One Techie Tamil"
        clean_long = uy.sanitize_youtube_metadata({"title": long_tamil_t, "description": "test", "tags": []})
        self.assertLessEqual(len(clean_long["title"].encode("utf-8")), 100)
        self.assertGreater(len(clean_long["title"]), 10)

        # 2) Card with specific figures (41,472 -> 25,636) and generic trigger ('படகு') MUST NOT drift to 180s Bulgaria scene
        cues = [
            {
                "style": "tamil_comparison_cards",
                "trigger_word": "படகு",
                "title": "வருகை எண்ணிக்கை சரிவு",
                "left_value": "41,472",
                "right_value": "25,636",
                "delta": "-15,836",
            }
        ]
        aligned_full = [
            (22.0, 22.6, "41,472"),
            (23.0, 23.5, "படகு"),
            (24.0, 24.6, "25,636"),
            (180.0, 180.4, "Bulgaria"),
            (181.0, 181.5, "படகு"),
        ]
        # Wrong late window [170, 195] must reject generic 'படகு' because 41,472 / 25,636 are nowhere nearby
        self.assertIsNone(cmp._find_synced_tamil_card_cue(aligned_full, 0.0, 170.0, 195.0, set(), cues, card_dur=5.2))
        # Correct early window [18, 40] locks directly onto 41,472 at 22.0s!
        early_hit = cmp._find_synced_tamil_card_cue(aligned_full, 0.0, 18.0, 40.0, set(), cues, card_dur=5.2)
        self.assertIsNotNone(early_hit)
        self.assertAlmostEqual(early_hit[0], 21.88, places=2)

        # 3) Behind-host text merges 'British Home Office' intact and blocks single-word orphans ('Office', 'Union', 'Fine', 'Perfect', 'November')
        seen_bh = set()
        bh_bho = cmp._extract_strict_spoken_behind_text(
            [(0.2, 0.5, "British"), (0.5, 0.8, "Home"), (0.8, 1.2, "Office")], 0.0, 0.0, 2.0, seen_bh
        )
        self.assertIsNotNone(bh_bho)
        self.assertEqual(bh_bho["title"], "BRITISH HOME OFFICE")
        for orphan in ("Office", "Union", "Europe", "Fine", "Perfect", "November"):
            res_o = cmp._extract_strict_spoken_behind_text([(0.2, 0.6, orphan)], 0.0, 0.0, 2.0, set())
            self.assertIsNone(res_o, f"Orphan word {orphan} should be suppressed")

    def test_round2_editorial_word_trim_spoken_sync_icon_and_bumper_ass(self):
        import tempfile

        # 1) Whole-word trim never slices '2027' -> '202' or 'NEW RULES' -> 'NEW R'
        self.assertEqual(cmp._clean_editorial_ascii("FUTURE OUTLOOK 2027", 18), "FUTURE OUTLOOK")
        self.assertEqual(
            cmp._split_stamp_tag_and_title("UK HOME OFFICE - 2026 DATA", 0),
            ("UK HOME OFFICE", "2026 DATA"),
        )
        self.assertEqual(
            cmp._split_stamp_tag_and_title("MIGRATION ACT 2026 - NEW RULES", 1),
            ("MIGRATION ACT 2026", "NEW RULES"),
        )

        # 2) Bilingual YouTube title is NEVER stripped into '40% ! 15 PR'
        safe_h = cmp._safe_english_section_title(
            {"title": "UK Small Boat Arrivals 40% சரிவு! 😱 புதிய 15 வருஷ PR ரூல்?"},
            [{"stamp": "BULGARIA - BORDER CONTROL"}],
            0,
        )
        self.assertEqual(safe_h, "BORDER CONTROL")
        self.assertNotIn("40%", safe_h)

        # 3) Spoken-time cue matcher locks onto 'Bulgaria' at 156.0s
        t_bul = cmp._find_spoken_time_for_editorial_cue(
            {"kind": "list", "trigger_word": "Bulgaria", "items": ["AI *cameras*", "Thermal *sensors*"]},
            [(10.0, 10.4, "25,636"), (156.0, 156.6, "Bulgaria"), (210.0, 210.5, "Minister")],
            0.2,
        )
        self.assertAlmostEqual(t_bul, 156.2, places=2)

        # 4) Tamil checklist assigns shield SVG (never delivery truck!) to 'கடுமையான குற்றவியல் விதி'
        _, sc_ck = rmc._build_tamil_checklist_pills_html(
            {
                "title": "புதிய குடியேற்ற விதிகள்",
                "items": ["30 மாத தங்குமிடம்", "10 வருட PR", "15 வருட கேர் ஒர்க்கர் PR", "கடுமையான குற்றவியல் விதி"],
            },
            5.2,
        )
        self.assertIn(rmc._TAMIL_CARD_SVGS["shield"], sc_ck)
        self.assertNotIn(rmc._TAMIL_CARD_SVGS["truck"], sc_ck)

        # 5) ASS subtitle suppression cleanly mutes Dialogue lines inside [11.0, 14.0] newsroom bumper window
        with tempfile.NamedTemporaryFile("w+", suffix=".ass", encoding="utf-8", delete=False) as tf:
            ass_p = tf.name
            tf.write(
                "[Events]\n"
                "Format: Layer, Start, End, Style, Name, MarginL, MarginR, MarginV, Effect, Text\n"
                "Dialogue: 0,0:00:08.00,0:00:10.50,Default,,0,0,0,,Before bumper\n"
                "Dialogue: 0,0:00:11.20,0:00:13.80,Default,,0,0,0,,Inside bumper\n"
                "Dialogue: 0,0:00:14.20,0:00:17.00,Default,,0,0,0,,After bumper\n"
            )
        try:
            n_adj = cmp._suppress_ass_subtitles_in_window(ass_p, 11.0, 14.0)
            self.assertEqual(n_adj, 1)
            with open(ass_p, "r", encoding="utf-8") as rf:
                out_ass = rf.read()
            self.assertIn("Before bumper", out_ass)
            self.assertNotIn("Inside bumper", out_ass)
            self.assertIn("After bumper", out_ass)
        finally:
            os.remove(ass_p)

        # 6) Workflow installs pynacl in all 4 full-video render jobs
        wf_path = os.path.join(REPO_ROOT, ".github", "workflows", "mobile_youtube_pipeline.yml")
        with open(wf_path, "r", encoding="utf-8") as wf_f:
            self.assertGreaterEqual(wf_f.read().count("pynacl"), 4)

    def test_bumper_voice_pause_splice_music_duck_and_card_reading_hold(self):
        import argparse
        import json
        import subprocess
        import tempfile
        import wave
        import build_story_video as bsv
        import imageio_ffmpeg
        from PIL import Image
        from src.editorial_cards import pinned_timeline, torn_paper_list

        # 1) Cold-open split detector picks exact sentence pause (9.30..10.27 -> ~9.78s), never mid-clause at 11.4s
        ao_words = [
            (0.10, 0.55, "ஏப்ரல்"),
            (8.60, 9.30, "நாள்."),
            (10.27, 10.70, "John"),
            (10.72, 11.40, "புதிய"),
            (11.42, 12.10, "பட்ஜெட்"),
            (18.00, 18.60, "பாக்கலாம்!"),
        ]
        split_t = cmp._find_cold_open_bumper_split_point(ao_words, [], 60.0)
        self.assertGreaterEqual(split_t, 9.30)
        self.assertLessEqual(split_t, 10.27)

        # 2) End-to-end voiceover silence splice + idempotency + ASS & chunks shift
        ff_exe = imageio_ffmpeg.get_ffmpeg_exe()
        with tempfile.TemporaryDirectory() as td:
            os.makedirs(os.path.join(td, "assets"), exist_ok=True)
            src_bmp = os.path.join(REPO_ROOT, "assets", "news_bumper.mp4")
            dst_bmp = os.path.join(td, "assets", "news_bumper.mp4")
            with open(src_bmp, "rb") as rf, open(dst_bmp, "wb") as wf_b:
                wf_b.write(rf.read())

            mp3_p = os.path.join(td, "vo.mp3")
            subprocess.run(
                [
                    ff_exe, "-y", "-hide_banner", "-loglevel", "error",
                    "-f", "lavfi", "-t", "30.0", "-i", "sine=frequency=440:sample_rate=24000",
                    "-c:a", "libmp3lame", "-b:a", "128k", mp3_p,
                ],
                check=True,
            )
            with open(mp3_p + ".sha256", "w", encoding="utf-8") as sf:
                sf.write("abc123sha")
            with open(mp3_p + ".chunks.json", "w", encoding="utf-8") as cf:
                json.dump([{"start": 0.0, "end": 9.3, "text": "hook"}, {"start": 10.27, "end": 30.0, "text": "body"}], cf)

            ass_p = os.path.join(td, "story.ass")
            align_p = os.path.join(td, "aligned.json")
            sp_res = cmp._splice_bumper_silence_into_voiceover(
                mp3_path=mp3_p,
                script_tamil="ஏப்ரல் நாள். John புதிய பட்ஜெட் பாக்கலாம்!",
                aligned_words=ao_words,
                story_ass_path=ass_p,
                align_cache_path=align_p,
                speech_delay=0.20,
                voice_dur=30.0,
                root_dir=td,
                ffmpeg_bin=ff_exe,
            )
            self.assertTrue(sp_res["spliced"])
            b_dur = sp_res["bumper_dur"]
            self.assertGreaterEqual(b_dur, 3.0)
            self.assertAlmostEqual(sp_res["voice_dur"], 30.0 + b_dur, places=2)
            # Post-bumper word ('John' at 10.27) shifted forward by +b_dur
            john_entry = next(w for w in sp_res["aligned_words"] if w[2] == "John")
            self.assertAlmostEqual(john_entry[0], 10.27 + b_dur, places=2)
            # Decode spliced gap [split_t + 0.4 .. split_t + b_dur - 0.4] and verify true silence!
            chk_wav = os.path.join(td, "gap.wav")
            subprocess.run(
                [
                    ff_exe, "-y", "-hide_banner", "-loglevel", "error",
                    "-ss", f"{split_t + 0.4:.2f}", "-t", f"{max(0.5, b_dur - 0.8):.2f}",
                    "-i", mp3_p, "-ar", "16000", "-ac", "1", chk_wav,
                ],
                check=True,
            )
            with wave.open(chk_wav, "rb") as wf_chk:
                raw_pcm = wf_chk.readframes(wf_chk.getnframes())
            import numpy as _np
            samples = _np.frombuffer(raw_pcm, dtype=_np.int16).astype(_np.float32) / 32768.0
            rms_gap = float(_np.sqrt(_np.mean(samples * samples))) if len(samples) else 0.0
            self.assertLess(rms_gap, 0.005, "Host voiceover must be completely silent during news_bumper!")

            # Idempotent second call does NOT splice again
            sp_res2 = cmp._splice_bumper_silence_into_voiceover(
                mp3_path=mp3_p,
                script_tamil="ஏப்ரல் நாள். John புதிய பட்ஜெட் பாக்கலாம்!",
                aligned_words=sp_res["aligned_words"],
                story_ass_path=ass_p,
                align_cache_path=align_p,
                speech_delay=0.20,
                voice_dur=sp_res["voice_dur"],
                root_dir=td,
                ffmpeg_bin=ff_exe,
            )
            self.assertTrue(sp_res2["spliced"])
            self.assertEqual(sp_res2["voice_dur"], sp_res["voice_dur"])

            # 3) Compositor mixes news_bumper audio, ducks BGM, skips whoosh/boom on bumper, and honors media_offset
            scenes_bsv = [
                {"start": 0.0, "kind": "host_studio", "video": dst_bmp},
                {"start": 9.98, "kind": "news_bumper", "video": dst_bmp, "show_stamp": False},
                {"start": 14.01, "kind": "host_studio", "video": dst_bmp, "is_lipsync": True, "media_offset": 1.5},
            ]
            ctx = bsv._build_scene_context(scenes_bsv, {}, ff_exe, 320, 180)
            self.assertEqual(len(ctx["disclaimer_audio_sources"]), 1)
            self.assertAlmostEqual(ctx["disclaimer_audio_sources"][0][0], 9.98, places=2)
            dummy_args = argparse.Namespace(
                audio=mp3_p, music=mp3_p, music_vol=0.11, bgm_dip_at=-1.0,
                whoosh="", pop="", sfx_vol=0.2, no_sfx=True, ass="", preset="ultrafast", crf=24, out="out.mp4",
            )
            mix_cmd = " ".join(
                bsv._build_ffmpeg_mix_cmd(
                    ff_exe, ["-i", dst_bmp], dummy_args, 0.2, ctx["disclaimer_audio_sources"],
                    False, "", [], True, scenes_bsv, ctx["starts"],
                )
            )
            self.assertIn("between(t,9.86,", mix_cmd)
            self.assertIn("volume=0.92", mix_cmd)

            # Linear 1:1 frame indexing on explainer_card & media_offset on is_lipsync host
            f_seq = [Image.new("RGB", (64, 36), (i * 10, 0, 0)) for i in range(25)]
            fr_host = bsv.studio_host_frame(f_seq, 5.0, "studio_wide", 0.5, 64, 36, fps=10, elapsed=0.2, is_lipsync=True, media_offset=1.0)
            # (0.2 + 1.0) * 10 = frame 12 -> R == 120
            self.assertEqual(fr_host.getpixel((32, 18))[0], 120)

        # 4) Dynamic card durations (6.5s-9.0s), slot expansion with lip-sync offset, intro guard & word-stream hold
        self.assertGreaterEqual(cmp._compute_tamil_card_duration("tamil_checklist_pills", {"items": ["a", "b", "c"]}), 7.5)
        self.assertGreaterEqual(cmp._compute_editorial_card_duration("list", {"items": ["a", "b", "c"]}), 8.0)
        self.assertGreaterEqual(cmp._compute_editorial_card_duration("timeline", {"cards": [{}, {}, {}]}), 8.2)

        # Repeated number '20000' in intro is skipped when min_time=26.0, locking onto actual body mention at 72.0s!
        cue_isa = {"kind": "list", "trigger_word": "ISA", "items": ["Maximize *ISA* allowance", "Before *March* deadline"]}
        words_intro_trap = [
            (4.0, 4.5, "20,000"),
            (18.0, 18.4, "ISA"),
            (72.0, 72.5, "ISA"),
            (74.0, 74.5, "March"),
        ]
        t_guarded = cmp._find_spoken_time_for_editorial_cue(cue_isa, words_intro_trap, 0.2, min_time=26.0)
        self.assertAlmostEqual(t_guarded, 72.2, places=2)

        # Slot expansion pushes overlapping is_lipsync host cut cleanly and sets media_offset so mouth sync stays exact
        entries_exp = [
            {"start": 30.0, "video": "broll_1.mp4"},
            {"start": 34.0, "kind": "host_studio", "is_lipsync": True, "video": "output/lipsync_clips/seg_003.mp4"},
            {"start": 40.0, "video": "broll_2.mp4"},
        ]
        act_dur = cmp._expand_scene_slot_for_card(entries_exp, 0, 8.0, 90.0)
        self.assertAlmostEqual(act_dur, 8.0, places=2)
        self.assertAlmostEqual(entries_exp[1]["start"], 38.0, places=2)
        self.assertAlmostEqual(entries_exp[1]["media_offset"], 4.0, places=2)

        # Word-stream list card compresses late reveals so final bullet still gets >= 3.4s static reading hold
        late_words = [
            {"word": "alpha", "start": 0.5},
            {"word": "beta", "start": 3.8},
            {"word": "gamma", "start": 7.6},
        ]
        list_clip = torn_paper_list(
            tag="KEY PLAN",
            title="READABILITY CHECK",
            items=["First *alpha* point", "Second *beta* point", "Third *gamma* point"],
            timestamps=late_words,
            duration=8.0,
        )
        # By t=4.6s (3.4s BEFORE end of 8.0s clip), all 3 items have completely finished animating and remain static!
        f_hold_start = list_clip.get_frame(4.65)
        f_hold_end = list_clip.get_frame(7.85)
        self.assertLess(float(_np.abs(f_hold_end.astype(_np.int16) - f_hold_start.astype(_np.int16)).mean()), 0.05)


if __name__ == "__main__":
    unittest.main()

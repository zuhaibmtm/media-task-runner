"""Unit tests for HyperFrames Tamil card builders, strict acoustic sync, and Manim currency fix."""

import os
import sys
import unittest

REPO_ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PIPELINE_DIR = os.path.join(REPO_ROOT, "pipeline")
MOTION_DIR = os.path.join(PIPELINE_DIR, "motion_templates")
for p in (PIPELINE_DIR, MOTION_DIR):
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


if __name__ == "__main__":
    unittest.main()

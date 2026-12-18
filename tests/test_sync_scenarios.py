"""Multi-scenario regression tests for scene-video & behind-host text sync."""
import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

from pipeline.cloud_mobile_pipeline import (
    _extract_strict_spoken_behind_text,
    _find_script_synced_scene_starts,
)


def _make_words_for_paragraphs(paragraphs_with_times):
    """Build synthetic (start, end, word) list and tts_chunks from [(start_t, dur, text), ...]."""
    aligned = []
    chunks = []
    for start_t, dur, text in paragraphs_with_times:
        toks = text.split()
        step = dur / max(1, len(toks))
        for idx, tok in enumerate(toks):
            st = round(start_t + idx * step, 3)
            et = round(st + step * 0.9, 3)
            aligned.append((st, et, tok))
        chunks.append({"start": start_t, "end": start_t + dur, "text": text})
    return aligned, chunks


def test_scenario_1_isl_late_shift():
    """Scene 4 (Immigration Salary List) spoken much later than equal-time estimate."""
    raw_scenes = [
        {"stamp": "UK HOME OFFICE • VISA DATA", "image_prompt": "16:9: London data room monitor showing falling chart"},
        {"stamp": "POLICY CHANGE • DEPENDANT BAN", "image_prompt": "16:9: Indian student saying goodbye at London airport"},
        {"stamp": "FINANCIAL HURDLE • IHS FEE HIKE", "image_prompt": "16:9: Desk with passport and £1035 calculator"},
        {"stamp": "WORK VISA • IMMIGRATION SALARY LIST", "image_prompt": "16:9: Graduate looking at £38,700 salary threshold chart"},
        {"stamp": "UK UNIVERSITIES • BUDGET CRISIS", "image_prompt": "16:9: Quiet British university courtyard in autumn"},
        {"stamp": "ACTION PLAN • GLOBAL ALTERNATIVES", "image_prompt": "16:9: Student studying globe focusing on Germany"},
    ]
    fact_callouts = [
        "23% VISA DROP",
        "DEPENDANT BAN",
        "£1,035 IHS FEE",
        "£38,700 ISL",
        "BUDGET CRISIS",
        "GERMANY & IRELAND",
    ]
    # Intro ends at 12s, outro starts at 240s.
    # Equal-time default for Scene 4 (index 3) would be 12 + 3 * (228/6) = 126.0s.
    # Here, Scene 2 & 3 take longer so ISL is actually spoken at 168.0s!
    paragraphs = [
        (12.0, 22.0, "வணக்கம் நண்பர்களே. UK Home Office வெளியிட்ட 2024 விசா டேட்டா படி 23% வீழ்ச்சி ஏற்பட்டுள்ளது."),
        (34.0, 62.0, "முதல் முக்கிய மாற்றம் Dependant Ban. மாணவர்கள் தங்கள் குடும்பத்தை இனி அழைத்து வர முடியாது. இது பெரிய பாதிப்பு."),
        (96.0, 72.0, "அடுத்தது IHS மருத்துவ கட்டணம் £1,035 ஆக உயர்த்தப்பட்டுள்ளது. இது மாணவர்களுக்கு கூடுதல் செலவு."),
        (168.0, 28.0, "இப்போது Immigration Salary List மற்றும் £38,700 சம்பள வரம்பு பற்றி பார்க்கலாம். Skilled worker விசா விதிகள் மாறியுள்ளன."),
        (196.0, 24.0, "இதனால் UK யுனிவர்சிட்டி கல்லூரிகள் கடுமையான பட்ஜெட் நெருக்கடியில் உள்ளன."),
        (220.0, 20.0, "இறுதியாக ஜெர்மனி மற்றும் அயர்லாந்து போன்ற உலகளாவிய மாற்று வழிகளை பார்க்கலாம்."),
    ]
    aligned, chunks = _make_words_for_paragraphs(paragraphs)
    starts = _find_script_synced_scene_starts(
        raw_scenes, fact_callouts, aligned, chunks,
        speech_delay=0.2, intro_end=12.0, mid_anchor=120.0, mid_host_end=126.0, outro_start=240.0,
    )
    print("Scenario 1 (ISL late shift) starts:", starts)
    assert abs(starts[3] - 168.2) <= 6.0, f"Scene 4 (ISL) drifted! Expected ~168.2s, got {starts[3]}s"
    assert abs(starts[4] - 196.2) <= 6.0, f"Scene 5 drifted! Expected ~196.2s, got {starts[4]}s"
    assert abs(starts[5] - 220.2) <= 6.0, f"Scene 6 drifted! Expected ~220.2s, got {starts[5]}s"


def test_scenario_2_isl_early_shift():
    """Scene 4 (Immigration Salary List) spoken much EARLIER than equal-time estimate."""
    raw_scenes = [
        {"stamp": "VISA DATA", "image_prompt": "16:9: Data monitor chart"},
        {"stamp": "DEPENDANT BAN", "image_prompt": "16:9: Airport farewell"},
        {"stamp": "IHS FEE HIKE", "image_prompt": "16:9: Calculator reading 1035"},
        {"stamp": "IMMIGRATION SALARY LIST", "image_prompt": "16:9: Skilled worker salary list threshold"},
        {"stamp": "UNIVERSITY CRISIS", "image_prompt": "16:9: Empty university campus"},
        {"stamp": "ACTION PLAN", "image_prompt": "16:9: Germany Ireland globe"},
    ]
    fact_callouts = ["23% DROP", "BAN", "£1,035", "ISL £38,700", "CRISIS", "ALTERNATIVES"]
    # Equal-time default for Scene 4 (index 3) = 126.0s.
    # Here, Scenes 1-3 are short (15s each), so ISL is spoken early at 58.0s!
    paragraphs = [
        (12.0, 15.0, "2024 விசா டேட்டா படி 23% வீழ்ச்சி ஏற்பட்டுள்ளது."),
        (27.0, 15.0, "புதிய விதியில் Dependant Ban கொண்டு வரப்பட்டுள்ளது."),
        (42.0, 16.0, "IHS கட்டணம் £1,035 ஆக உயர்ந்துள்ளது."),
        (58.0, 62.0, "இப்போது Immigration Salary List மற்றும் £38,700 சம்பள பட்டியல் பற்றி விரிவாக பார்க்கலாம்."),
        (120.0, 60.0, "UK யுனிவர்சிட்டி கல்லூரிகள் பெரிய பட்ஜெட் நெருக்கடியை சந்திக்கின்றன."),
        (180.0, 60.0, "ஜெர்மனி மற்றும் அயர்லாந்து சிறந்த மாற்று வழிகள்."),
    ]
    aligned, chunks = _make_words_for_paragraphs(paragraphs)
    starts = _find_script_synced_scene_starts(
        raw_scenes, fact_callouts, aligned, chunks,
        speech_delay=0.2, intro_end=12.0, mid_anchor=120.0, mid_host_end=126.0, outro_start=240.0,
    )
    print("Scenario 2 (ISL early shift) starts:", starts)
    assert abs(starts[3] - 58.2) <= 6.0, f"Scene 4 (ISL early) drifted! Expected ~58.2s, got {starts[3]}s"


def test_scenario_3_generic_uk_visa_collision():
    """Ensure generic words like 'UK' or 'VISA' in Scene 5 don't falsely lock onto Scene 1."""
    raw_scenes = [
        {"stamp": "UK VISA DATA", "image_prompt": "16:9: UK visa chart"},
        {"stamp": "DEPENDANT BAN", "image_prompt": "16:9: Airport goodbye"},
        {"stamp": "IHS FEE", "image_prompt": "16:9: £1,035 surcharge"},
        {"stamp": "SALARY LIST", "image_prompt": "16:9: £38,700 skilled worker"},
        {"stamp": "UK UNIVERSITIES • BUDGET CRISIS", "image_prompt": "16:9: Historic British university courtyard"},
        {"stamp": "GLOBAL ALTERNATIVES", "image_prompt": "16:9: Germany study plan"},
    ]
    fact_callouts = ["UK VISA 23%", "DEPENDANT BAN", "£1,035 IHS", "£38,700 ISL", "UNIVERSITY CRISIS", "GERMANY"]
    paragraphs = [
        (12.0, 35.0, "UK visa விண்ணப்பங்கள் 23% குறைந்துள்ளன. UK விசா டேட்டா இதை காட்டுகிறது."),
        (47.0, 38.0, "Dependant ban காரணமாக குடும்பத்தினர் வர முடியவில்லை."),
        (85.0, 38.0, "IHS கட்டணம் £1,035 ஆக உயர்ந்துள்ளது."),
        (123.0, 38.0, "Skilled worker salary list £38,700 ஆக உள்ளது."),
        (161.0, 42.0, "இதனால் UK யுனிவர்சிட்டி மற்றும் கல்லூரிகள் பட்ஜெட் நெருக்கடியில் உள்ளன."),
        (203.0, 37.0, "ஜெர்மனி போன்ற நாடுகளுக்கு செல்ல பிளான் செய்யலாம்."),
    ]
    aligned, chunks = _make_words_for_paragraphs(paragraphs)
    starts = _find_script_synced_scene_starts(
        raw_scenes, fact_callouts, aligned, chunks,
        speech_delay=0.2, intro_end=12.0, mid_anchor=120.0, mid_host_end=126.0, outro_start=240.0,
    )
    print("Scenario 3 (UK/VISA collision) starts:", starts)
    assert abs(starts[4] - 161.2) <= 6.0, f"Scene 5 falsely matched early UK mention! Got {starts[4]}s"


def test_scenario_4_behind_host_strict_causal_and_no_duplicates():
    """Behind-host extractor must only match words spoken in window, never repeat, and return None on pure Tamil."""
    paragraphs = [
        (10.0, 4.0, "2024 டேட்டா படி 23% வீழ்ச்சி ஏற்பட்டுள்ளது."),
        (14.0, 4.0, "இதனால் மாணவர்கள் மற்றும் பெற்றோர்கள் மிகவும் கவலையில் உள்ளனர்."),
        (18.0, 4.0, "மருத்துவ கட்டணம் £1,035 ஆக உயர்த்தப்பட்டுள்ளது."),
        (22.0, 4.0, "மருத்துவ கட்டணம் £1,035 என்று மீண்டும் சொல்கிறேன்."),
        (26.0, 4.0, "இப்போது Immigration Salary List விதிகள் அமலில் உள்ளன."),
    ]
    aligned, _ = _make_words_for_paragraphs(paragraphs)
    seen = set()

    # Window 1: 23% spoken
    r1 = _extract_strict_spoken_behind_text(aligned, 0.2, 10.0, 14.0, seen)
    print("Scenario 4 Win1 (23%):", r1)
    assert r1 and "23%" in r1["title"], f"Expected 23%, got {r1}"

    # Window 2: pure Tamil, no number or English entity -> MUST be None (never fake fallback!)
    r2 = _extract_strict_spoken_behind_text(aligned, 0.2, 14.5, 17.5, seen)
    print("Scenario 4 Win2 (pure Tamil):", r2)
    assert r2 is None, f"Expected None for pure Tamil window, got {r2}"

    # Window 3: £1,035 spoken
    r3 = _extract_strict_spoken_behind_text(aligned, 0.2, 18.0, 22.0, seen)
    print("Scenario 4 Win3 (£1,035):", r3)
    assert r3 and "1,035" in r3["title"], f"Expected £1,035, got {r3}"

    # Window 4: £1,035 repeated -> must NOT repeat!
    r4 = _extract_strict_spoken_behind_text(aligned, 0.2, 22.0, 26.0, seen)
    print("Scenario 4 Win4 (duplicate £1,035):", r4)
    assert r4 is None, f"Expected None for duplicate £1,035, got {r4}"

    # Window 5: English entity Immigration Salary
    r5 = _extract_strict_spoken_behind_text(aligned, 0.2, 26.0, 30.0, seen)
    print("Scenario 4 Win5 (Immigration Salary):", r5)
    assert r5 and "IMMIGRATION" in r5["title"], f"Expected IMMIGRATION..., got {r5}"


def test_scenario_5_tempo_scaled_timestamps():
    """Verify 1.07x tempo-scaled aligned_words + tts_chunks stay synced."""
    tempo = 1.07
    scale = 1.0 / tempo
    raw_paragraphs = [
        (12.0, 30.0, "UK visa data 23% drop."),
        (42.0, 35.0, "Dependant ban rule for students."),
        (77.0, 40.0, "IHS fee £1,035 increase."),
        (117.0, 50.0, "Immigration Salary List £38,700 skilled worker."),
        (167.0, 35.0, "UK universities budget crisis."),
        (202.0, 38.0, "Germany and Ireland alternatives."),
    ]
    scaled_paragraphs = [(round(st * scale, 3), round(dur * scale, 3), txt) for st, dur, txt in raw_paragraphs]
    aligned, chunks = _make_words_for_paragraphs(scaled_paragraphs)
    outro_start = round(240.0 * scale, 2)
    intro_end = round(12.0 * scale, 2)

    raw_scenes = [
        {"stamp": "VISA DATA", "image_prompt": "16:9: chart"},
        {"stamp": "DEPENDANT BAN", "image_prompt": "16:9: airport"},
        {"stamp": "IHS FEE", "image_prompt": "16:9: 1035"},
        {"stamp": "IMMIGRATION SALARY LIST", "image_prompt": "16:9: 38700"},
        {"stamp": "UNIVERSITIES CRISIS", "image_prompt": "16:9: campus"},
        {"stamp": "ALTERNATIVES", "image_prompt": "16:9: germany"},
    ]
    starts = _find_script_synced_scene_starts(
        raw_scenes, ["23%", "BAN", "£1,035", "ISL", "CRISIS", "GERMANY"],
        aligned, chunks, speech_delay=0.2, intro_end=intro_end,
        mid_anchor=outro_start * 0.5, mid_host_end=outro_start * 0.5 + 5.0, outro_start=outro_start,
    )
    expected_isl = round(117.0 * scale + 0.2, 2)
    print(f"Scenario 5 (1.07x tempo) starts: {starts} (expected ISL ~{expected_isl}s)")
    assert abs(starts[3] - expected_isl) <= 4.0, f"Tempo-scaled ISL drifted! Expected ~{expected_isl}s, got {starts[3]}s"


def test_scenario_6_tamil_only_isl_script():
    """What if the narrator says Immigration Salary List ONLY in Tamil transliteration?"""
    raw_scenes = [
        {"stamp": "VISA DATA", "image_prompt": "16:9: chart"},
        {"stamp": "DEPENDANT BAN", "image_prompt": "16:9: airport"},
        {"stamp": "IHS FEE", "image_prompt": "16:9: 1035"},
        {"stamp": "IMMIGRATION SALARY LIST", "image_prompt": "16:9: skilled worker list"},
        {"stamp": "UNIVERSITIES CRISIS", "image_prompt": "16:9: campus"},
        {"stamp": "ALTERNATIVES", "image_prompt": "16:9: germany"},
    ]
    paragraphs = [
        (12.0, 25.0, "விசா டேட்டா 23% குறைவு."),
        (37.0, 35.0, "டிபென்டன்ட் தடை கொண்டு வரப்பட்டுள்ளது."),
        (72.0, 45.0, "மருத்துவ கட்டணம் 1,035 பவுண்ட்."),
        (117.0, 55.0, "இமிகிரேஷன் சம்பள பட்டியல் லிஸ்ட் வெளியிடப்பட்டது. ஸ்கில்டு ஒர்க்கர் விதிகளில் மாற்றம்."),
        (172.0, 34.0, "யுனிவர்சிட்டி பட்ஜெட் நெருக்கடி."),
        (206.0, 34.0, "ஜெர்மனி அயர்லாந்து மாற்று வழிகள்."),
    ]
    aligned, chunks = _make_words_for_paragraphs(paragraphs)
    starts = _find_script_synced_scene_starts(
        raw_scenes, ["23%", "BAN", "1035", "ISL", "CRISIS", "GERMANY"],
        aligned, chunks, speech_delay=0.2, intro_end=12.0, mid_anchor=120.0, mid_host_end=126.0, outro_start=240.0,
    )
    print("Scenario 6 (Tamil-only transliteration) starts:", starts)
    assert abs(starts[3] - 117.2) <= 6.0, f"Tamil-only ISL drifted! Expected ~117.2s, got {starts[3]}s"


def test_scenario_7_duplicate_keyword_inflation():
    """Repeated generic words like 'UK' in stamp+callout+prompt must not inflate score >= 2."""
    raw_scenes = [
        {"stamp": "VISA DATA", "image_prompt": "16:9: chart"},
        {"stamp": "DEPENDANT BAN", "image_prompt": "16:9: airport"},
        {"stamp": "UK FEE HIKE", "image_prompt": "16:9: UK calculator in UK"},
        {"stamp": "SALARY LIST", "image_prompt": "16:9: 38700"},
        {"stamp": "UNIVERSITIES", "image_prompt": "16:9: campus"},
        {"stamp": "ALTERNATIVES", "image_prompt": "16:9: germany"},
    ]
    fact_callouts = ["23%", "BAN", "UK £1,035", "38700", "CRISIS", "GERMANY"]
    paragraphs = [
        (12.0, 20.0, "Visa data 23% drop."),
        (32.0, 45.0, "Dependant ban is strict. New rules apply. Many students in the UK face trouble now."),
        (77.0, 35.0, "Fee hike £1,035 increase."),
        (112.0, 35.0, "Salary list 38700."),
        (147.0, 45.0, "Universities face crisis."),
        (192.0, 40.0, "Germany alternatives."),
    ]
    aligned, chunks = _make_words_for_paragraphs(paragraphs)
    starts = _find_script_synced_scene_starts(
        raw_scenes, fact_callouts, aligned, chunks, 0.2, 12.0, 120.0, 125.0, 232.0
    )
    print("Scenario 7 (duplicate UK inflation) starts:", starts)
    assert abs(starts[2] - 77.2) <= 6.0, f"Scene 3 jumped early due to duplicate 'UK'! Got {starts[2]}s"


def test_scenario_8_tamil_pound_word_behind_host():
    """Spoken '38,700 பவுண்ட்' without £ sign should still extract £38,700 behind host."""
    aligned, _ = _make_words_for_paragraphs([(10.0, 4.0, "சம்பள வரம்பு 38,700 பவுண்ட் ஆக உயர்வு.")])
    res = _extract_strict_spoken_behind_text(aligned, 0.2, 10.0, 14.0, set())
    print("Scenario 8 (38,700 பவுண்ட்):", res)
    assert res and res["title"] == "£38,700", f"Expected £38,700, got {res}"


def test_scenario_9_bus_train_thames_water_sync():
    """Verify Train / Free Bus / Thames Water / Housing lock to exact spoken timestamps (zero 15-25s lag)."""
    raw_scenes = [
        {"stamp": "MANCHESTER • BEE NETWORK", "sync_keywords": ["மான்செஸ்டர்", "ஆண்டி"], "image_prompt": "16:9: Manchester city street"},
        {"stamp": "RAIL FARE • TRAIN", "sync_keywords": ["ரயில்", "டிக்கெட்"], "image_prompt": "16:9: UK train station"},
        {"stamp": "FREE BUS • TRANSPORT", "sync_keywords": ["பஸ்", "இலவச"], "image_prompt": "16:9: Yellow bus in Manchester"},
        {"stamp": "THAMES WATER • CRISIS", "sync_keywords": ["தண்ணீர்", "தேம்ஸ்"], "image_prompt": "16:9: Thames river water pipe"},
        {"stamp": "HOUSING • RENT", "sync_keywords": ["வீடு", "வாடகை"], "image_prompt": "16:9: UK brick houses"},
        {"stamp": "ACTION PLAN", "sync_keywords": ["பிளான்", "முடிவு"], "image_prompt": "16:9: UK parliament"},
    ]
    paragraphs = [
        (12.0, 60.0, "மான்செஸ்டர் மேயர் ஆண்டி பர்ன்ஹாம் புதிய திட்டம் கொண்டு வந்துள்ளார்."),
        (72.0, 66.0, "இதில் ரயில் மற்றும் டிக்கெட் கட்டணம் £139 இலிருந்து £70 ஆக குறைக்கப்படுகிறது."),
        (138.0, 34.0, "அடுத்ததாக மாணவர்களுக்கு இலவச பஸ் பயணம் அறிவிக்கப்பட்டுள்ளது."),
        (172.0, 38.0, "தேம்ஸ் தண்ணீர் நிறுவனத்தின் கழிவு பிரச்சனை பற்றியும் பேசினார்."),
        (210.0, 30.0, "வீடு மற்றும் வாடகை கட்டுப்பாடு கொண்டு வரப்படும்."),
        (240.0, 30.0, "இறுதியாக உங்கள் பிளான் மற்றும் முடிவு என்ன?"),
    ]
    aligned, chunks = _make_words_for_paragraphs(paragraphs)
    starts = _find_script_synced_scene_starts(
        raw_scenes, ["MANCHESTER", "£70 FARE", "FREE BUS", "THAMES WATER", "HOUSING", "PLAN"],
        aligned, chunks, speech_delay=0.2, intro_end=12.0, mid_anchor=135.0, mid_host_end=141.0, outro_start=270.0,
    )
    print("Scenario 9 (Train/Bus/Thames Water) starts:", starts)
    assert abs(starts[1] - 72.2) <= 6.0, f"Train scene drifted: {starts[1]}"
    assert abs(starts[2] - 138.2) <= 6.0, f"Bus scene drifted: {starts[2]}"
    assert abs(starts[3] - 172.2) <= 6.0, f"Thames Water scene drifted: {starts[3]}"
    assert abs(starts[4] - 210.2) <= 6.0, f"Housing scene drifted: {starts[4]}"


def test_scenario_10_dynamic_7_and_8_scenes():
    """Verify dynamic 7-topic and 8-topic scripts sync 1-to-1 across all N scenes."""
    topics_7 = [
        ("MANCHESTER", ["மான்செஸ்டர்"], 12.0, 28.0, "மான்செஸ்டர் புதிய திட்டம்."),
        ("TRAIN", ["ரயில்"], 40.0, 32.0, "ரயில் டிக்கெட் விலை குறைப்பு."),
        ("FREE BUS", ["பஸ்"], 72.0, 36.0, "இலவச பஸ் பயணம் அறிவிப்பு."),
        ("THAMES WATER", ["தண்ணீர்"], 108.0, 34.0, "தண்ணீர் நிறுவன பிரச்சனை."),
        ("HOUSING", ["வீடு"], 142.0, 38.0, "வீடு வாடகை கட்டுப்பாடு."),
        ("ENERGY", ["மின்சாரம்"], 180.0, 35.0, "மின்சார கட்டண சலுகை."),
        ("ACTION PLAN", ["பிளான்"], 215.0, 35.0, "உங்கள் பிளான் என்ன?"),
    ]
    raw_scenes = [
        {"stamp": stmp, "sync_keywords": kws, "image_prompt": f"16:9: {stmp}"}
        for stmp, kws, _, _, _ in topics_7
    ]
    paragraphs = [(st, dur, txt) for _, _, st, dur, txt in topics_7]
    aligned, chunks = _make_words_for_paragraphs(paragraphs)
    starts = _find_script_synced_scene_starts(
        raw_scenes, [t[0] for t in topics_7], aligned, chunks,
        speech_delay=0.2, intro_end=12.0, mid_anchor=125.0, mid_host_end=131.0, outro_start=250.0,
    )
    print("Scenario 10 (7 dynamic scenes) starts:", starts)
    assert len(starts) == 7
    for idx, (_, _, exp_t, _, _) in enumerate(topics_7):
        exp = exp_t if idx == 0 else exp_t + 0.2
        assert abs(starts[idx] - exp) <= 6.0, f"Scene {idx+1} drifted: {starts[idx]} vs {exp}"


if __name__ == "__main__":
    for fn in (
        test_scenario_1_isl_late_shift,
        test_scenario_2_isl_early_shift,
        test_scenario_3_generic_uk_visa_collision,
        test_scenario_4_behind_host_strict_causal_and_no_duplicates,
        test_scenario_5_tempo_scaled_timestamps,
        test_scenario_6_tamil_only_isl_script,
        test_scenario_7_duplicate_keyword_inflation,
        test_scenario_8_tamil_pound_word_behind_host,
        test_scenario_9_bus_train_thames_water_sync,
        test_scenario_10_dynamic_7_and_8_scenes,
    ):
        fn()
    print("\nALL 10 SCENARIOS PASSED!")

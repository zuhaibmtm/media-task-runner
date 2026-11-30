"""Acoustic CTC Forced Aligner for Tamil + Tanglish voiceovers (20ms precision).

Uses the quantized ONNX export of Meta's Massively Multilingual Speech forced aligner
(`onnx-community/mms-300m-1130-forced-aligner-ONNX`) + `uroman` romanization and a
vectorized NumPy CTC Viterbi decoder. Zero PyTorch dependency, $0 API cost.
"""
import json
import os
import re
import shutil
import ssl
import subprocess
import urllib.request
from typing import List, Optional, Tuple

HF_REPO = "onnx-community/mms-300m-1130-forced-aligner-ONNX"
ONNX_URL = f"https://huggingface.co/{HF_REPO}/resolve/main/onnx/model_quantized.onnx"
VOCAB_URL = f"https://huggingface.co/{HF_REPO}/resolve/main/vocab.json"
SAMPLE_RATE = 16000

_CACHED_SESSION = None
_CACHED_VOCAB = None
_CACHED_UROMAN = None


def _get_cache_dir() -> str:
    base = os.environ.get("MMS_FA_CACHE_DIR", "").strip()
    if not base:
        base = os.path.join(os.path.expanduser("~"), ".cache", "one_techie_mms_fa")
    os.makedirs(base, exist_ok=True)
    return base


def _ssl_ctx():
    try:
        import certifi
        return ssl.create_default_context(cafile=certifi.where())
    except Exception:
        return ssl.create_default_context()


def _download_if_missing(url: str, dest: str, min_bytes: int = 100) -> str:
    if os.path.exists(dest) and os.path.getsize(dest) >= min_bytes:
        return dest
    tmp = dest + ".part"
    print(f"[ForcedAligner] Downloading {os.path.basename(dest)} from Hugging Face...")
    req = urllib.request.Request(url, headers={"User-Agent": "one-techie-tamil-aligner/1.0"})
    with urllib.request.urlopen(req, timeout=300, context=_ssl_ctx()) as resp, open(tmp, "wb") as out:
        while True:
            buf = resp.read(1024 * 1024 * 4)
            if not buf:
                break
            out.write(buf)
    if os.path.getsize(tmp) < min_bytes:
        os.remove(tmp)
        raise RuntimeError(f"Downloaded file too small: {dest}")
    os.replace(tmp, dest)
    print(f"[ForcedAligner] Cached {dest} ({os.path.getsize(dest):,} bytes)")
    return dest


def _load_aligner():
    global _CACHED_SESSION, _CACHED_VOCAB, _CACHED_UROMAN
    if _CACHED_SESSION is not None and _CACHED_VOCAB is not None and _CACHED_UROMAN is not None:
        return _CACHED_SESSION, _CACHED_VOCAB, _CACHED_UROMAN

    import onnxruntime as ort
    import uroman as ur

    cdir = _get_cache_dir()
    vocab_path = _download_if_missing(VOCAB_URL, os.path.join(cdir, "vocab.json"), min_bytes=100)
    onnx_path = _download_if_missing(ONNX_URL, os.path.join(cdir, "model_quantized.onnx"), min_bytes=100_000_000)

    with open(vocab_path, "r", encoding="utf-8") as vf:
        _CACHED_VOCAB = json.load(vf)

    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = max(1, min(4, os.cpu_count() or 2))
    sess_opts.enable_cpu_mem_arena = False
    sess_opts.graph_optimization_level = ort.GraphOptimizationLevel.ORT_ENABLE_ALL
    _CACHED_SESSION = ort.InferenceSession(onnx_path, sess_options=sess_opts, providers=["CPUExecutionProvider"])
    _CACHED_UROMAN = ur.Uroman()
    return _CACHED_SESSION, _CACHED_VOCAB, _CACHED_UROMAN


def release_aligner_memory():
    """Free ONNX Runtime session and uroman buffers so video rendering has full system RAM."""
    global _CACHED_SESSION, _CACHED_VOCAB, _CACHED_UROMAN
    _CACHED_SESSION = None
    _CACHED_VOCAB = None
    _CACHED_UROMAN = None
    import gc
    gc.collect()


# Spoken Tamil number phonetics (romanized directly so digits align to Knox's spoken syllables)
_ONES_ROM = {
    0: "", 1: "onru", 2: "irandu", 3: "munru", 4: "nanku",
    5: "ainthu", 6: "aru", 7: "ezhu", 8: "ettu", 9: "onpathu",
    10: "pathu", 11: "pathinonru", 12: "pannirandu", 13: "pathimunru",
    14: "pathinanku", 15: "pathinainthu", 16: "pathinaru", 17: "pathinezhu",
    18: "pathinettu", 19: "pathonpathu",
}
_TENS_ROM = {
    2: ("irupathu", "irupathi"),
    3: ("muppathu", "muppathi"),
    4: ("narpathu", "narpathi"),
    5: ("aimbathu", "aimbathi"),
    6: ("arupathu", "arupathi"),
    7: ("ezhupathu", "ezhupathi"),
    8: ("enbathu", "enbathi"),
    9: ("thonnuru", "thonnutri"),
}
_HUNDREDS_ROM = {
    1: ("nuru", "nutri"),
    2: ("irunuru", "irunutri"),
    3: ("munnuru", "munnutri"),
    4: ("nanuru", "nanutri"),
    5: ("ainuru", "ainutri"),
    6: ("arunuru", "arunutri"),
    7: ("ezhunuru", "ezhunutri"),
    8: ("ennuru", "ennutri"),
    9: ("thollayiram", "thollayirathi"),
}
_LETTER_PHONETIC = {
    "A": "ey", "B": "bi", "C": "si", "D": "di", "E": "ii", "F": "ef",
    "G": "ji", "H": "hech", "I": "ai", "J": "jey", "K": "key", "L": "el",
    "M": "em", "N": "en", "O": "oh", "P": "pi", "Q": "kyu", "R": "aar",
    "S": "es", "T": "ti", "U": "yu", "V": "vi", "W": "dabalyu", "X": "eks",
    "Y": "wai", "Z": "zed",
}
# Common all-caps words spoken as normal words rather than spelled letter-by-letter
_SPOKEN_AS_WORD = {"NASA", "NATO", "UNESCO", "UNICEF", "COVID", "PIN", "SIM", "RAM", "ROM", "LAN", "WIFI"}


def _int_to_tamil_rom(n: int) -> str:
    if n == 0:
        return "pujjiyam"
    if n < 0:
        return "mainas " + _int_to_tamil_rom(-n)
    parts = []
    if n >= 10_000_000:
        crores = n // 10_000_000
        parts.append(_int_to_tamil_rom(crores) + " kodi")
        n %= 10_000_000
    if n >= 100_000:
        lakhs = n // 100_000
        parts.append(_int_to_tamil_rom(lakhs) + " latcham")
        n %= 100_000
    if n >= 1000:
        th = n // 1000
        rem = n % 1000
        if th == 1:
            parts.append("ayirathi" if rem else "ayiram")
        elif th == 2:
            parts.append("rendayirathi" if rem else "rendayiram")
        else:
            parts.append(_int_to_tamil_rom(th) + (" ayirathi" if rem else " ayiram"))
        n = rem
    if n >= 100:
        h = n // 100
        rem = n % 100
        exact_h, prefix_h = _HUNDREDS_ROM.get(h, ("nuru", "nutri"))
        parts.append(prefix_h if rem else exact_h)
        n = rem
    if n >= 20:
        t = n // 10
        rem = n % 10
        exact_t, prefix_t = _TENS_ROM[t]
        if rem:
            parts.append(prefix_t + " " + _ONES_ROM[rem])
        else:
            parts.append(exact_t)
    elif n > 0:
        parts.append(_ONES_ROM[n])
    return " ".join(p for p in parts if p)


def _num_str_to_rom(s: str) -> str:
    s_clean = s.replace(",", "")
    if "." in s_clean:
        segs = [p for p in s_clean.split(".") if p != ""]
        if len(segs) == 2 and segs[0].isdigit() and segs[1].isdigit():
            right = " ".join(_int_to_tamil_rom(int(ch)) for ch in segs[1])
            return f"{_int_to_tamil_rom(int(segs[0]))} pulli {right}"
    if s_clean.isdigit():
        return _int_to_tamil_rom(int(s_clean))
    return s_clean


def _word_to_roman_chars(word: str, uroman_obj, vocab: dict) -> str:
    """Convert a single Tamil/Tanglish/numeric display token into valid MMS a..z/' chars."""
    # Expand any embedded digit sequences into spoken Tamil romanized words
    expanded_parts = []
    pos = 0
    for m in re.finditer(r"\d+(?:[.,]\d+)*", word):
        if m.start() > pos:
            expanded_parts.append(word[pos:m.start()])
        expanded_parts.append(" " + _num_str_to_rom(m.group(0)) + " ")
        pos = m.end()
    if pos < len(word):
        expanded_parts.append(word[pos:])
    expanded = "".join(expanded_parts).strip()

    # Expand spelled-out uppercase acronyms (e.g. UNHCR -> yu en hech si aar)
    alpha_clean = re.sub(r"[^A-Za-z\u0B80-\u0BFF]", "", expanded)
    if alpha_clean.isupper() and alpha_clean.isascii() and 2 <= len(alpha_clean) <= 7 and alpha_clean not in _SPOKEN_AS_WORD:
        expanded = " ".join(_LETTER_PHONETIC.get(ch, ch.lower()) for ch in alpha_clean)

    rom = uroman_obj.romanize_string(expanded, lcode="tam").lower()
    valid = "".join(ch for ch in rom if ch in vocab and vocab[ch] >= 4)
    return valid or "a"


def tokenize_script_preserving_decimals(text: str) -> List[str]:
    """Split text into display words without breaking decimal numbers like 5.1."""
    return [w for w in text.split() if w.strip()]


def _decode_audio_16k_f32(audio_path: str, ffmpeg_bin: str = ""):
    import numpy as np

    if not ffmpeg_bin:
        ffmpeg_bin = shutil.which("ffmpeg") or ""
        if not ffmpeg_bin:
            import imageio_ffmpeg
            ffmpeg_bin = imageio_ffmpeg.get_ffmpeg_exe()

    res = subprocess.run(
        [
            ffmpeg_bin, "-hide_banner", "-loglevel", "error",
            "-i", audio_path,
            "-vn", "-ac", "1", "-ar", str(SAMPLE_RATE),
            "-f", "f32le", "-",
        ],
        capture_output=True,
        check=True,
    )
    return np.frombuffer(res.stdout, dtype=np.float32).copy()


def _infer_log_probs(session, wav_1d) -> "np.ndarray":
    """Run Wav2Vec2 ONNX in <=25s overlapping windows and stitch frame log-probs."""
    import numpy as np

    n_samples = len(wav_1d)
    if n_samples < 400:
        wav_1d = np.pad(wav_1d, (0, 400 - n_samples))
        n_samples = len(wav_1d)

    input_names = [inp.name for inp in session.get_inputs()]
    win_samples = 25 * SAMPLE_RATE     # 25s window
    overlap = 2 * SAMPLE_RATE          # 2s overlap (1s trimmed on each interior side)
    stride_samples = 320               # Wav2Vec2 conv stride -> 20ms

    def _run_window(seg):
        mean = float(seg.mean())
        var = float(seg.var())
        normed = ((seg - mean) / np.sqrt(var + 1e-7)).astype(np.float32)[None, :]
        feeds = {input_names[0]: normed}
        if "attention_mask" in input_names:
            feeds["attention_mask"] = np.ones_like(normed, dtype=np.int64)
        logits = session.run(None, feeds)[0][0]  # (T, V)
        # Stable log-softmax
        mx = logits.max(axis=-1, keepdims=True)
        ex = np.exp(logits - mx)
        return logits - mx - np.log(ex.sum(axis=-1, keepdims=True) + 1e-12)

    if n_samples <= int(win_samples * 1.25):
        return _run_window(wav_1d)

    pieces = []
    step = win_samples - overlap
    half_ov_frames = (overlap // 2) // stride_samples
    start = 0
    while start < n_samples:
        end = min(n_samples, start + win_samples)
        lp = _run_window(wav_1d[start:end])
        is_first = (start == 0)
        is_last = (end >= n_samples)
        lo = 0 if is_first else min(half_ov_frames, len(lp) // 4)
        hi = len(lp) if is_last else max(lo + 1, len(lp) - half_ov_frames)
        pieces.append(lp[lo:hi])
        if is_last:
            break
        start += step

    return np.concatenate(pieces, axis=0)


def _ctc_viterbi_word_spans(
    log_probs: "np.ndarray",
    word_char_ids: List[List[int]],
    blank_id: int = 0,
    unk_id: int = 3,
) -> List[Tuple[int, int]]:
    """Vectorized CTC Viterbi forced alignment returning (start_frame, end_frame) per word."""
    import numpy as np

    T, _ = log_probs.shape
    flat_chars: List[int] = []
    char_to_word: List[int] = []
    word_char_bounds: List[Tuple[int, int]] = []

    for wi, cids in enumerate(word_char_ids):
        c0 = len(flat_chars)
        flat_chars.extend(cids)
        char_to_word.extend([wi] * len(cids))
        word_char_bounds.append((c0, len(flat_chars) - 1))

    L = len(flat_chars)
    if L == 0 or T == 0:
        return [(0, max(1, T)) for _ in word_char_ids]

    # If audio has fewer frames than characters (extremely rare), upsample frames linearly
    if T < L:
        idx = np.linspace(0, T - 1, L + 2).astype(np.int32)
        log_probs = log_probs[idx]
        T = len(log_probs)

    N = 2 * L + 1
    # Build per-state emission matrix Indices/Values:
    # Even states 2*k: blank (intra-word) or max(blank, unk) (inter-word pause/noise absorber)
    blank_lp = log_probs[:, blank_id]
    pause_lp = np.maximum(blank_lp, log_probs[:, unk_id] - 0.3)

    is_word_boundary_even = np.zeros(L + 1, dtype=bool)
    is_word_boundary_even[0] = True
    is_word_boundary_even[L] = True
    for k in range(1, L):
        if char_to_word[k] != char_to_word[k - 1]:
            is_word_boundary_even[k] = True

    # Skip-2 mask: allowed into odd state s = 2*k + 1 from 2*k - 1 when k >= 1 and
    # (chars differ OR belong to different words)
    can_skip2 = np.zeros(N, dtype=bool)
    for k in range(1, L):
        if flat_chars[k] != flat_chars[k - 1] or char_to_word[k] != char_to_word[k - 1]:
            can_skip2[2 * k + 1] = True

    char_arr = np.array(flat_chars, dtype=np.int32)
    NEG_INF = -1e15
    dp = np.full(N, NEG_INF, dtype=np.float64)
    backptr = np.zeros((T, N), dtype=np.uint8)

    # Frame 0 initialization: state 0 (leading pause) or state 1 (first char)
    dp[0] = pause_lp[0]
    dp[1] = log_probs[0, char_arr[0]]

    even_idx = np.arange(0, N, 2)
    odd_idx = np.arange(1, N, 2)
    skip2_targets = np.where(can_skip2)[0]
    skip2_sources = skip2_targets - 2

    emit_t = np.empty(N, dtype=np.float64)
    for t in range(1, T):
        # Emissions at frame t
        even_vals = np.where(is_word_boundary_even, pause_lp[t], blank_lp[t])
        emit_t[even_idx] = even_vals
        emit_t[odd_idx] = log_probs[t, char_arr]

        # Candidate 0: stay (s -> s)
        best = dp.copy()
        bp = np.zeros(N, dtype=np.uint8)

        # Candidate 1: step 1 (s-1 -> s)
        cand1 = dp[:-1]
        better1 = cand1 > best[1:]
        best[1:] = np.where(better1, cand1, best[1:])
        bp[1:] = np.where(better1, 1, bp[1:])

        # Candidate 2: skip blank (s-2 -> s)
        cand2 = dp[skip2_sources]
        better2 = cand2 > best[skip2_targets]
        best[skip2_targets] = np.where(better2, cand2, best[skip2_targets])
        bp[skip2_targets] = np.where(better2, 2, bp[skip2_targets])

        dp = best + emit_t
        backptr[t] = bp

    # Backtrack optimal path
    state = N - 1 if dp[N - 1] >= dp[N - 2] else N - 2
    char_first = np.full(L, -1, dtype=np.int32)
    char_last = np.full(L, -1, dtype=np.int32)

    for t in range(T - 1, -1, -1):
        if state % 2 == 1:
            k = state // 2
            if char_last[k] == -1:
                char_last[k] = t
            char_first[k] = t
        step_back = int(backptr[t, state])
        state = max(0, state - step_back)

    spans: List[Tuple[int, int]] = []
    for c0, c1 in word_char_bounds:
        f_start = int(char_first[c0])
        f_end = int(char_last[c1]) + 1
        if f_start < 0:
            f_start = spans[-1][1] if spans else 0
        if f_end <= f_start:
            f_end = f_start + 1
        spans.append((f_start, f_end))
    return spans


def align_chunks_to_words(
    tts_chunks: List[dict],
    audio_path: str,
    ffmpeg_bin: str = "",
) -> Optional[List[Tuple[float, float, str]]]:
    """Align a list of {'text', 'start', 'dur'} chunks against audio_path.

    Returns [(start_sec, end_sec, display_word), ...] at 20ms acoustic resolution,
    or None if onnxruntime / model loading is unavailable (allowing caller fallback).
    """
    if not audio_path or not os.path.exists(audio_path) or not tts_chunks:
        return None

    try:
        session, vocab, uroman_obj = _load_aligner()
        wav_all = _decode_audio_16k_f32(audio_path, ffmpeg_bin)
    except Exception as e:
        print(f"[ForcedAligner] Warning: could not initialize ONNX aligner ({e}); using fallback.")
        return None

    total_samples = len(wav_all)
    all_word_events: List[Tuple[float, float, str]] = []

    for c_idx, chunk in enumerate(tts_chunks):
        c_text = (chunk.get("text") or "").strip()
        c_start = max(0.0, float(chunk.get("start", 0.0)))
        c_dur = max(0.1, float(chunk.get("dur", 0.1)))
        words = tokenize_script_preserving_decimals(c_text)
        if not words:
            continue

        s_samp = min(total_samples, int(round(c_start * SAMPLE_RATE)))
        e_samp = min(total_samples, int(round((c_start + c_dur) * SAMPLE_RATE)))
        if e_samp - s_samp < 320:
            continue

        seg_wav = wav_all[s_samp:e_samp]
        actual_seg_dur = (e_samp - s_samp) / float(SAMPLE_RATE)

        try:
            log_probs = _infer_log_probs(session, seg_wav)
            n_frames = len(log_probs)
            sec_per_frame = actual_seg_dur / float(max(1, n_frames))

            word_char_ids = []
            for w in words:
                rom_chars = _word_to_roman_chars(w, uroman_obj, vocab)
                word_char_ids.append([vocab[ch] for ch in rom_chars])

            spans = _ctc_viterbi_word_spans(log_probs, word_char_ids)
            for w, (f0, f1) in zip(words, spans):
                w_st = c_start + f0 * sec_per_frame
                w_en = c_start + f1 * sec_per_frame
                if w_en <= w_st + 0.03:
                    w_en = min(c_start + actual_seg_dur, w_st + 0.06)
                all_word_events.append((round(w_st, 3), round(w_en, 3), w))
        except Exception as ce:
            print(f"[ForcedAligner] Warning: chunk {c_idx+1} alignment failed ({ce}); interpolating chunk.")
            step_t = actual_seg_dur / max(1, len(words))
            for wi, w in enumerate(words):
                all_word_events.append((round(c_start + wi * step_t, 3), round(c_start + (wi + 1) * step_t, 3), w))

    del wav_all, session, vocab, uroman_obj
    release_aligner_memory()
    print(f"[ForcedAligner] Aligned {len(all_word_events)} words acoustically across {len(tts_chunks)} chunk(s) (memory released).")
    return all_word_events if all_word_events else None

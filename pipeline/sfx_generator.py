#!/usr/bin/env python3
"""sfx_generator.py - Pure-Python broadcast sound effects synthesizer for video cuts and callouts.

Generates:
  1. whoosh.wav: 0.45s cinematic transition whoosh (smooth frequency sweep + white noise envelope)
  2. pop.wav: 0.16s crisp digital pop/click for fact callout cards and badges
"""
import math
import os
import random
import struct
import wave

HERE = os.path.dirname(os.path.abspath(__file__))
SFX_DIR = os.path.join(HERE, "assets", "sfx")


def synthesize_whoosh(out_path: str, rate: int = 44100, duration: float = 0.45):
    """Synthesize a smooth broadcast transition whoosh."""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    n_samples = int(duration * rate)
    wf_bytes = bytearray()
    for i in range(n_samples):
        t = i / rate
        prog = i / n_samples
        # Bell-shaped envelope: starts at 0, peaks at middle, returns to 0
        env = math.sin(math.pi * prog) ** 3
        # Frequency sweep up and down
        freq = 240 + 1500 * math.sin(math.pi * prog)
        tone = math.sin(2 * math.pi * freq * t)
        noise = random.uniform(-1, 1)
        val = (noise * 0.42 + tone * 0.58) * env * 0.40
        sample = max(-32768, min(32767, int(val * 32767)))
        wf_bytes.extend(struct.pack("<h", sample))

    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(wf_bytes)
    return out_path


def synthesize_pop(out_path: str, rate: int = 44100, duration: float = 0.16):
    """Synthesize a crisp UI pop / notification cue."""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    n_samples = int(duration * rate)
    wf_bytes = bytearray()
    for i in range(n_samples):
        t = i / rate
        prog = i / n_samples
        # Fast attack, exponential decay
        env = (1.0 - prog) ** 3
        # Frequency drops from 950Hz to 380Hz
        freq = 380 + 570 * (1.0 - prog)
        val = math.sin(2 * math.pi * freq * t) * env * 0.50
        sample = max(-32768, min(32767, int(val * 32767)))
        wf_bytes.extend(struct.pack("<h", sample))

    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(wf_bytes)
    return out_path


def ensure_sfx_assets() -> dict:
    """Ensure whoosh.wav and pop.wav exist in pipeline/assets/sfx; synthesize if missing."""
    os.makedirs(SFX_DIR, exist_ok=True)
    whoosh_p = os.path.join(SFX_DIR, "whoosh.wav")
    pop_p = os.path.join(SFX_DIR, "pop.wav")

    if not os.path.exists(whoosh_p) or os.path.getsize(whoosh_p) < 500:
        synthesize_whoosh(whoosh_p)
        print(f"Generated transition sound effect: {whoosh_p}")

    if not os.path.exists(pop_p) or os.path.getsize(pop_p) < 500:
        synthesize_pop(pop_p)
        print(f"Generated callout sound effect: {pop_p}")

    return {"whoosh": whoosh_p, "pop": pop_p}


if __name__ == "__main__":
    paths = ensure_sfx_assets()
    print("SFX assets verified:", paths)

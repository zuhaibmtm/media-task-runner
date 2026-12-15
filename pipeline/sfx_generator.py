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


def synthesize_tick(out_path: str, rate: int = 44100, duration: float = 0.09):
    """Synthesize a crisp, subtle documentary shutter/evidence tick for person cutouts."""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    n_samples = int(duration * rate)
    wf_bytes = bytearray()
    for i in range(n_samples):
        t = i / rate
        prog = i / n_samples
        env = (1.0 - prog) ** 5
        tone = math.sin(2 * math.pi * 1650 * t) * 0.65 + math.sin(2 * math.pi * 620 * t) * 0.35
        noise = random.uniform(-1, 1) * 0.20 * ((1.0 - prog) ** 7)
        val = (tone * env + noise) * 0.34
        sample = max(-32768, min(32767, int(val * 32767)))
        wf_bytes.extend(struct.pack("<h", sample))

    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(wf_bytes)
    return out_path


def synthesize_boom(out_path: str, rate: int = 44100, duration: float = 0.65):
    """Synthesize a gentle low documentary sub-impact for major chapter shifts."""
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    n_samples = int(duration * rate)
    wf_bytes = bytearray()
    for i in range(n_samples):
        t = i / rate
        prog = i / n_samples
        attack = min(1.0, prog / 0.03)
        decay = (1.0 - prog) ** 2.4
        freq = 42.0 + 52.0 * ((1.0 - prog) ** 2.0)
        val = math.sin(2 * math.pi * freq * t) * attack * decay * 0.42
        sample = max(-32768, min(32767, int(val * 32767)))
        wf_bytes.extend(struct.pack("<h", sample))

    with wave.open(out_path, "wb") as wf:
        wf.setnchannels(1)
        wf.setsampwidth(2)
        wf.setframerate(rate)
        wf.writeframes(wf_bytes)
    return out_path


def ensure_sfx_assets() -> dict:
    """Ensure whoosh.wav, pop.wav, tick.wav, and boom.wav exist in pipeline/assets/sfx; synthesize if missing."""
    os.makedirs(SFX_DIR, exist_ok=True)
    whoosh_p = os.path.join(SFX_DIR, "whoosh.wav")
    pop_p = os.path.join(SFX_DIR, "pop.wav")
    tick_p = os.path.join(SFX_DIR, "tick.wav")
    boom_p = os.path.join(SFX_DIR, "boom.wav")

    if not os.path.exists(whoosh_p) or os.path.getsize(whoosh_p) < 500:
        synthesize_whoosh(whoosh_p)
        print(f"Generated transition sound effect: {whoosh_p}")

    if not os.path.exists(pop_p) or os.path.getsize(pop_p) < 500:
        synthesize_pop(pop_p)
        print(f"Generated callout sound effect: {pop_p}")

    if not os.path.exists(tick_p) or os.path.getsize(tick_p) < 500:
        synthesize_tick(tick_p)
        print(f"Generated evidence tick sound effect: {tick_p}")

    if not os.path.exists(boom_p) or os.path.getsize(boom_p) < 500:
        synthesize_boom(boom_p)
        print(f"Generated chapter boom sound effect: {boom_p}")

    return {"whoosh": whoosh_p, "pop": pop_p, "tick": tick_p, "boom": boom_p}


if __name__ == "__main__":
    paths = ensure_sfx_assets()
    print("SFX assets verified:", paths)

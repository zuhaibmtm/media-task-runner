#!/usr/bin/env python3
"""Unit tests for Unmasked Lip-Sync pipeline timeline slicing, clip injection, and linear playback."""
import os
import sys
import json
import math
import shutil
import tempfile
import unittest
from PIL import Image

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
PIPELINE_DIR = os.path.join(ROOT, "pipeline")
if PIPELINE_DIR not in sys.path:
    sys.path.insert(0, PIPELINE_DIR)

import build_story_video as bsv
import cloud_mobile_pipeline as cmp


class TestLipSyncPipeline(unittest.TestCase):
    def test_studio_host_linear_playback_when_lipsync(self):
        # Create 300 distinct solid-color frames where pixel[0,0][0] == frame index mod 255
        n_frames = 250
        frames = [Image.new("RGB", (64, 36), (i % 250, 10, 20)) for i in range(n_frames)]
        matte_frames = [Image.new("L", (64, 36), 255) for _ in range(60)]  # shorter matte (~2.5s)

        # At elapsed = 5.0s, fps = 24 -> frame 120 must map to frames[120], NOT ping-pong
        im_5s = bsv.studio_host_frame(
            frames, global_t=5.0, crop_mode="studio_wide", prog=0.5,
            w=64, h=36, fps=24, matte_frames=matte_frames,
            host_graphic=None, elapsed=5.0, seg_dur=10.0, host_cam=1, is_lipsync=True,
        )
        # At elapsed = 9.0s, fps = 24 -> frame 216 (> 215!)
        im_9s = bsv.studio_host_frame(
            frames, global_t=9.0, crop_mode="studio_closeup", prog=0.9,
            w=64, h=36, fps=24, matte_frames=matte_frames,
            host_graphic=None, elapsed=9.0, seg_dur=10.0, host_cam=2, is_lipsync=True,
        )
        r5 = im_5s.getpixel((32, 18))[0]
        r9 = im_9s.getpixel((32, 18))[0]
        self.assertGreaterEqual(r5, 118)
        self.assertLessEqual(r5, 122)
        self.assertGreaterEqual(r9, 214)
        self.assertLessEqual(r9, 218)

    def test_apply_rendered_lipsync_clips_injects_only_valid_segments(self):
        with tempfile.TemporaryDirectory() as tmp:
            clips_dir = os.path.join(tmp, "output", "lipsync_clips")
            os.makedirs(clips_dir, exist_ok=True)
            seg0 = os.path.join(clips_dir, "seg_000.mp4")
            seg1 = os.path.join(clips_dir, "seg_001.mp4")
            with open(seg0, "wb") as f:
                f.write(b"\x00" * 4096)
            with open(seg1, "wb") as f:
                f.write(b"\x00" * 4096)

            scene_entries = [
                {"start": 0.0, "kind": "host_studio", "video": "base.mp4"},
                {"start": 12.0, "kind": "scene_video", "video": "broll1.mp4"},
                {"start": 25.0, "kind": "host_studio", "video": "base.mp4"},
            ]
            manifest = [
                {"id": "seg_000", "start": 0.05},
                {"id": "seg_001", "start": 24.95},
            ]
            matched = cmp.apply_rendered_lipsync_clips(
                scene_entries, clips_dir, root_dir=tmp, manifest_segments=manifest
            )
            self.assertEqual(matched, 2)
            self.assertTrue(scene_entries[0].get("is_lipsync"))
            self.assertEqual(scene_entries[0]["video"], "output/lipsync_clips/seg_000.mp4")
            self.assertNotIn("is_lipsync", scene_entries[1])
            self.assertTrue(scene_entries[2].get("is_lipsync"))
            self.assertEqual(scene_entries[2]["video"], "output/lipsync_clips/seg_001.mp4")

    def test_slice_host_audio_segments_ffmpeg(self):
        ff = shutil.which("ffmpeg")
        if not ff:
            import imageio_ffmpeg
            ff = imageio_ffmpeg.get_ffmpeg_exe()
        import subprocess
        with tempfile.TemporaryDirectory() as tmp:
            padded_wav = os.path.join(tmp, "padded.wav")
            subprocess.run([
                ff, "-y", "-hide_banner", "-loglevel", "error",
                "-f", "lavfi", "-t", "10.0", "-i", "anullsrc=r=16000:cl=mono",
                padded_wav,
            ], check=True)
            prep_dir = os.path.join(tmp, "prep")
            entries = [
                {"start": 0.0, "kind": "host_studio"},
                {"start": 2.5, "kind": "scene_video"},
                {"start": 7.0, "kind": "host_studio"},
            ]
            segs = cmp._slice_host_audio_segments(entries, 10.0, padded_wav, prep_dir, ff)
            self.assertEqual(len(segs), 2)
            self.assertAlmostEqual(segs[0]["dur"], 2.5, places=2)
            self.assertAlmostEqual(segs[1]["dur"], 3.0, places=2)
            self.assertTrue(os.path.exists(os.path.join(prep_dir, "seg_000.wav")))
            self.assertTrue(os.path.exists(os.path.join(prep_dir, "seg_001.wav")))

    def test_notebook_json_and_python_syntax(self):
        nb_path = os.path.join(ROOT, "notebooks", "musetalk_pipeline_colab.ipynb")
        with open(nb_path, encoding="utf-8") as f:
            nb = json.load(f)
        self.assertEqual(nb["nbformat"], 4)
        import ast
        for cell in nb["cells"]:
            if cell["cell_type"] == "code":
                src = "".join(
                    (" " * (len(line) - len(line.lstrip())) + "pass\n")
                    if line.lstrip().startswith(("%", "!"))
                    else line
                    for line in cell["source"]
                )
                ast.parse(src)


if __name__ == "__main__":
    unittest.main(verbosity=2)

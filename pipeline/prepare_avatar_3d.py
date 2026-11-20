#!/usr/bin/env python3
"""prepare_avatar_3d.py - Align and chroma-key 4 expression sprites into 520x620 transparent PNGs.

Usage:
    python pipeline/prepare_avatar_3d.py --idle idle.jpg --talk-mid mid.jpg --talk-wide wide.jpg --blink blink.jpg --out-dir output/assets/avatar_3d
"""
import argparse
import os
from collections import deque
from PIL import Image

TARGET_W, TARGET_H = 520, 620


def normalize_frame(path, target_w=TARGET_W, target_h=TARGET_H):
    """Resize and center-crop identically across all 4 sprites."""
    im = Image.open(path).convert("RGBA")
    iw, ih = im.size
    # Scale to fit target_h, or wider if needed to cover target_w
    scale = max(target_h / ih, target_w / iw)
    nw, nh = int(round(iw * scale)), int(round(ih * scale))
    im = im.resize((nw, nh), Image.LANCZOS)
    x0 = (nw - target_w) // 2
    y0 = (nh - target_h) // 2
    return im.crop((x0, y0, x0 + target_w, y0 + target_h))


def chromakey_cutout(im):
    """Remove solid green background via border-connected flood fill + feather + green despill."""
    w, h = im.size
    px = im.load()

    def green_dom(r, g, b):
        return g - max(r, b)

    # Flood-fill from image borders across green-dominant pixels
    visited = bytearray(w * h)
    q = deque()

    def try_push(x, y):
        idx = y * w + x
        if visited[idx]:
            return
        r, g, b, _ = px[x, y]
        gd = green_dom(r, g, b)
        if gd > 12 and g > 70:
            visited[idx] = 1
            q.append((x, y))

    for x in range(w):
        try_push(x, 0)
        try_push(x, h - 1)
    for y in range(h):
        try_push(0, y)
        try_push(w - 1, y)

    while q:
        cx, cy = q.popleft()
        r, g, b, _ = px[cx, cy]
        gd = green_dom(r, g, b)
        if gd > 28 and g > 90:
            px[cx, cy] = (r, g, b, 0)
        else:
            # Soft feather + green despill on semi-transparent edge pixels
            alpha = int(max(0, min(255, round(255 * (28 - gd) / 16.0))))
            new_g = min(g, max(r, b))
            px[cx, cy] = (r, new_g, b, alpha)

        for nx, ny in ((cx - 1, cy), (cx + 1, cy), (cx, cy - 1), (cx, cy + 1)):
            if 0 <= nx < w and 0 <= ny < h:
                try_push(nx, ny)

    # Also clear any enclosed bright green gaps (e.g., between arms and torso)
    for y in range(h):
        for x in range(w):
            idx = y * w + x
            if visited[idx]:
                continue
            r, g, b, _ = px[x, y]
            gd = green_dom(r, g, b)
            if gd > 32 and g > 100:
                px[x, y] = (r, g, b, 0)
            elif gd > 16 and g > 85:
                alpha = int(max(0, min(255, round(255 * (32 - gd) / 16.0))))
                px[x, y] = (r, min(g, max(r, b)), b, alpha)

    # Extra 1-pixel despill pass along remaining opaque pixels bordering transparent bg
    despill_coords = []
    for y in range(1, h - 1):
        for x in range(1, w - 1):
            r, g, b, a = px[x, y]
            if a == 0:
                continue
            gd = green_dom(r, g, b)
            if gd > 8 and (
                px[x - 1, y][3] < 128
                or px[x + 1, y][3] < 128
                or px[x, y - 1][3] < 128
                or px[x, y + 1][3] < 128
            ):
                despill_coords.append((x, y, r, min(g, max(r, b)), b, min(a, 210)))

    for x, y, r, g, b, a in despill_coords:
        px[x, y] = (r, g, b, a)

    return im


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--idle", required=True)
    ap.add_argument("--talk-mid", required=True)
    ap.add_argument("--talk-wide", required=True)
    ap.add_argument("--blink", required=True)
    ap.add_argument("--out-dir", required=True)
    args = ap.parse_args()

    os.makedirs(args.out_dir, exist_ok=True)
    mapping = {
        "idle.png": args.idle,
        "talk_mid.png": args.talk_mid,
        "talk_wide.png": args.talk_wide,
        "blink.png": args.blink,
    }
    for name, src in mapping.items():
        if not os.path.exists(src):
            raise FileNotFoundError(f"Missing input sprite: {src}")
        im = normalize_frame(src)
        im = chromakey_cutout(im)
        out_path = os.path.join(args.out_dir, name)
        im.save(out_path, "PNG")
        print(f"Saved {out_path} ({im.size[0]}x{im.size[1]})")


if __name__ == "__main__":
    main()

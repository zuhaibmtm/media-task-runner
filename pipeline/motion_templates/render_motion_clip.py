#!/usr/bin/env python3
"""Render dynamic 1080p HyperFrames (HTML + GSAP) motion-graphic explainer clips for The One Techie Tamil."""
import base64
import html
import json
import os
import shutil
import subprocess
import tempfile

HERE = os.path.dirname(os.path.abspath(__file__))


def _lbl(txt, soft_max: int = 48) -> str:
    """Trim a label at a WORD boundary (never mid-word); final fitting is done in-browser by _FIT_SCRIPT."""
    s = " ".join(str(txt or "").split())
    if len(s) <= soft_max:
        return s
    cut = s[:soft_max].rsplit(" ", 1)[0].rstrip(" ,.;:-|")
    return cut if len(cut) >= max(6, soft_max // 3) else s[:soft_max]


# Shrinks any text element whose content overflows its box or the frame (layout-based, ignores GSAP transforms).
_FIT_SCRIPT = """<script>
(function () {
  function absLeft(el) { let x = 0; while (el) { x += el.offsetLeft || 0; el = el.offsetParent; } return x; }
  function fitAll() {
    const root = document.querySelector('#scene-root');
    if (!root) return;
    const rootW = root.clientWidth || window.innerWidth;
    const rootH = root.clientHeight || window.innerHeight;
    root.querySelectorAll('div, span, h1, h2, h3, p').forEach(function (el) {
      if (el.children.length || !el.textContent.trim()) return;
      const cs = getComputedStyle(el);
      let fs = parseFloat(cs.fontSize) || 0;
      if (!fs) return;
      const minFs = Math.max(16, fs * 0.42);
      let guard = 0;
      function overflowing() {
        const lh = parseFloat(getComputedStyle(el).lineHeight) || fs * 1.15;
        const left = absLeft(el);
        return el.scrollWidth > el.clientWidth + 1
          || left + el.scrollWidth > rootW - 12 || left < 0
          || (fs >= 40 && el.scrollHeight > lh * 2.25)
          || el.offsetTop + el.scrollHeight > rootH;
      }
      while (overflowing() && fs > minFs && guard++ < 60) {
        fs -= 2;
        el.style.fontSize = fs + 'px';
      }
    });
  }
  fitAll();
  if (document.fonts && document.fonts.ready) { document.fonts.ready.then(fitAll); }
})();
</script>
"""


def _inject_fit_script(scene_html: str) -> str:
    if "<script>" in scene_html:
        return scene_html.replace("<script>", _FIT_SCRIPT + "  <script>", 1)
    return scene_html.replace("</template>", _FIT_SCRIPT + "</template>", 1)


def _svg_cork(c="#8A6A48"):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="400" height="400" viewBox="0 0 400 400">'
        '<filter id="n" x="0" y="0" width="100%" height="100%">'
        '<feTurbulence type="fractalNoise" baseFrequency="0.9" numOctaves="3" seed="7" stitchTiles="stitch"/>'
        '<feColorMatrix values="0 0 0 0 0.25  0 0 0 0 0.16  0 0 0 0 0.08  0 0 0 0.55 0"/></filter>'
        '<filter id="s" x="0" y="0" width="100%" height="100%">'
        '<feTurbulence type="fractalNoise" baseFrequency="0.05" numOctaves="2" seed="3" stitchTiles="stitch"/>'
        '<feColorMatrix values="0 0 0 0 0  0 0 0 0 0  0 0 0 0 0  0 0 0 0.35 0"/></filter>'
        f'<rect width="400" height="400" fill="{c}"/>'
        '<rect width="400" height="400" filter="url(#n)"/>'
        '<rect width="400" height="400" filter="url(#s)"/></svg>'
    )


def _svg_paper(c="#EFE8D8"):
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">'
        '<filter id="n"><feTurbulence type="fractalNoise" baseFrequency="0.65" numOctaves="3" stitchTiles="stitch"/>'
        '<feColorMatrix values="0 0 0 0 0.2  0 0 0 0 0.18  0 0 0 0 0.14  0 0 0 0.18 0"/></filter>'
        f'<rect width="300" height="300" fill="{c}"/>'
        '<rect width="300" height="300" filter="url(#n)"/></svg>'
    )


def _svg_photo_placeholder(c1="#475569", c2="#1E293B", label="EVIDENCE"):
    lbl = html.escape(_lbl(label, 44))
    return (
        '<svg xmlns="http://www.w3.org/2000/svg" width="300" height="300" viewBox="0 0 300 300">'
        '<defs><linearGradient id="g" x1="0" y1="0" x2="0" y2="1">'
        f'<stop offset="0%" stop-color="{c1}"/><stop offset="100%" stop-color="{c2}"/></linearGradient></defs>'
        '<rect width="300" height="300" fill="url(#g)"/>'
        '<circle cx="150" cy="112" r="46" fill="rgba(15,23,42,0.55)"/>'
        '<path d="M58 270 C58 205 242 205 242 270" fill="rgba(15,23,42,0.55)"/>'
        f'<text x="150" y="286" text-anchor="middle" fill="rgba(248,250,252,0.75)" '
        f'font-family="sans-serif" font-size="16" font-weight="700">{lbl}</text></svg>'
    )


def _img_to_data_uri(img_path: str) -> str:
    if not img_path or not os.path.exists(img_path):
        return ""
    try:
        ext = "png" if img_path.lower().endswith(".png") else "jpeg"
        with open(img_path, "rb") as f:
            b64 = base64.b64encode(f.read()).decode("ascii")
        return f"data:image/{ext};base64,{b64}"
    except Exception:
        return ""


def _build_detective_board_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    title = html.escape(_lbl(cfg.get("title") or "INVESTIGATION FILE", 46).upper())
    raw_lines = [str(x).strip() for x in (cfg.get("lines") or []) if str(x).strip()][:5]
    if not raw_lines:
        raw_lines = ["STATUS: VERIFIED UPDATE", "SOURCE: OFFICIAL DATA"]
    sticky_txt = html.escape(_lbl(cfg.get("sticky") or "KEY FACT", 44).upper())
    pola_a_lbl = html.escape(_lbl(cfg.get("pola_a_label") or "EVIDENCE A", 44).upper())
    pola_b_lbl = html.escape(_lbl(cfg.get("pola_b_label") or "KEY FIGURE", 44).upper())
    portrait_uri = _img_to_data_uri(cfg.get("portrait_path", ""))

    k = dur / 4.0
    cam_keys = [
        {"t": 0.0, "cx": 700, "cy": 520, "s": 0.72, "rx": 28, "rz": -6},
        {"t": round(1.1 * k, 3), "cx": 410, "cy": 430, "s": 1.38, "rx": 20, "rz": -2, "ease": "power2.inOut"},
        {"t": round(2.7 * k, 3), "cx": 1000, "cy": 580, "s": 1.48, "rx": 18, "rz": 2, "ease": "sine.inOut"},
        {"t": round(dur, 3), "cx": 700, "cy": 520, "s": 0.86, "rx": 25, "rz": -4, "ease": "power2.inOut"},
    ]
    lines_html = "\n".join(f'          <div class="ln">{html.escape(_lbl(ln, 48))}</div>' for ln in raw_lines)

    if portrait_uri:
        pola_b_bg = f"background-color:#1e293b;background-image:url('{portrait_uri}');background-size:contain;background-repeat:no-repeat;background-position:center bottom;"
    else:
        pola_b_bg = "background-image:url('assets/photo-b.svg');"

    pins = [[370, 128], [940, 136], [1045, 516], [615, 762], [160, 750]]
    strings = [[0, 1, round(1.3 * k, 3)], [1, 2, round(1.6 * k, 3)], [0, 3, round(1.9 * k, 3)], [3, 2, round(2.2 * k, 3)], [4, 3, round(2.5 * k, 3)]]
    strings_svg = "\n".join(
        f'          <path id="str{i}" class="str" pathLength="1" d="M{pins[a][0]} {pins[a][1]} Q{(pins[a][0]+pins[b][0])//2} {(pins[a][1]+pins[b][1])//2 + 32} {pins[b][0]} {pins[b][1]}"/>'
        for i, (a, b, _) in enumerate(strings)
    )
    pins_html = "\n".join(f'        <div class="pin" style="left:{px-11}px;top:{py-11}px"></div>' for px, py in pins)

    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: #060504; }}
#room {{ position: absolute; inset: 0; background: radial-gradient(ellipse 70% 45% at 50% 42%, #2a1f16 0%, #120d09 55%, #060504 100%); }}
#view {{ position: absolute; inset: 0; perspective: {int(max(w, h) * 1.1)}px; perspective-origin: 50% 40%; }}
#cam {{ position: absolute; left: 0; top: 0; width: 1400px; height: 1000px; transform-origin: 0 0; transform-style: preserve-3d; }}
#corkboard {{ position: absolute; left: 0; top: 0; width: 1400px; height: 1000px; border-radius: 6px;
  background-color: #8A6A48; background-image: url(assets/cork.svg); background-size: 400px 400px;
  box-shadow: 0 0 0 26px #3B2A1C, 0 0 0 29px #1a120b, 0 60px 120px rgba(0,0,0,.75); }}
#pool {{ position: absolute; inset: -26px; pointer-events: none;
  background: radial-gradient(ellipse 55% 60% at 50% 45%, rgba(255,230,190,.16) 0%, rgba(0,0,0,0) 55%, rgba(0,0,0,.55) 100%); }}
.paper {{ position: absolute; left: 110px; top: 110px; width: 540px; height: 660px; transform: rotate(-2deg);
  background-color: #EFE8D8; background-image: url(assets/paper.svg); background-size: 300px 300px;
  box-shadow: 0 10px 24px rgba(0,0,0,.45); padding: 44px 42px; color: #2A2622; font-family: 'Courier New', monospace; }}
.paper h1 {{ font-size: 40px; letter-spacing: .04em; font-weight: 800; border-bottom: 3px solid #2A2622; padding-bottom: 12px; margin-bottom: 24px; }}
.ln {{ font-size: 26px; font-weight: 700; line-height: 1.85; white-space: nowrap; }}
.pola {{ position: absolute; background: #F4F1EA; padding: 14px 14px 0; box-shadow: 0 12px 26px rgba(0,0,0,.5); }}
.pola .ph {{ width: 100%; height: 75%; background-size: cover; background-position: center; }}
.pola .cap {{ font-family: sans-serif; font-size: 22px; font-weight: 800; color: #1e293b; text-align: center; padding-top: 14px; }}
.sticky {{ position: absolute; left: 500px; top: 740px; width: 250px; height: 190px; background: #E9D27A;
  box-shadow: 0 10px 18px rgba(0,0,0,.4); display: flex; align-items: center; justify-content: center; text-align: center;
  font-family: sans-serif; font-size: 34px; font-weight: 900; color: #2b2210; padding: 14px; transform-origin: 50% 0; }}
.pin {{ position: absolute; width: 22px; height: 22px; border-radius: 50%; background: radial-gradient(circle at 35% 30%, #ff8a80 0%, #C9302C 45%, #5a0f0c 100%);
  box-shadow: 3px 5px 6px rgba(0,0,0,.55); }}
#strings, #marks {{ position: absolute; left: 0; top: 0; overflow: visible; }}
.str {{ fill: none; stroke: #B3201C; stroke-width: 4; stroke-linecap: round; stroke-dasharray: 1 1.2; stroke-dashoffset: 1.1; }}
.mark {{ fill: none; stroke: #D21F1F; stroke-width: 9; stroke-linecap: round; stroke-linejoin: round; stroke-dasharray: 1 1.2; stroke-dashoffset: 1.1; opacity: .92; }}
#spot {{ position: absolute; inset: 0; pointer-events: none;
  background: radial-gradient(ellipse 60% 38% at 50% 40%, rgba(255,226,180,0.34) 0%, rgba(0,0,0,0) 60%),
              radial-gradient(ellipse 90% 70% at 50% 45%, rgba(0,0,0,0) 40%, rgba(0,0,0,.82) 100%); }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="room"></div>
    <div id="view">
      <div id="cam">
        <div id="corkboard"></div>
        <div class="paper" id="casefile">
          <h1>{title}</h1>
{lines_html}
        </div>
        <div class="pola" id="photo-a" style="left:790px;top:120px;width:300px;height:340px;transform:rotate(4deg)">
          <div class="ph" style="background-image:url('assets/photo-a.svg')"></div>
          <div class="cap">{pola_a_lbl}</div>
        </div>
        <div class="pola" id="photo-b" style="left:890px;top:500px;width:320px;height:370px;transform:rotate(-4deg)">
          <div class="ph" style="{pola_b_bg}"></div>
          <div class="cap">{pola_b_lbl}</div>
        </div>
        <div class="sticky" id="note">{sticky_txt}</div>
        <svg id="strings" width="1400" height="1000" viewBox="0 0 1400 1000">
{strings_svg}
        </svg>
        <svg id="marks" width="1400" height="1000" viewBox="0 0 1400 1000">
          <ellipse id="mark" class="mark" pathLength="1" cx="1050" cy="685" rx="185" ry="205" transform="rotate(-4 1050 685)"/>
        </svg>
{pins_html}
        <div id="pool"></div>
      </div>
    </div>
    <div id="spot"></div>
  </div>
  <script>
    (function () {{
      const W = {w}, H = {h}, DUR = {dur};
      const KEYS = {json.dumps(cam_keys)};
      const STRINGS = {json.dumps(strings)};
      const camEl = document.querySelector("#cam");
      const cam = Object.assign({{}}, KEYS[0]);
      const applyCam = () => {{
        camEl.style.transform = `translate(${{W/2}}px, ${{H/2}}px) rotateX(${{cam.rx}}deg) rotateZ(${{cam.rz}}deg) scale(${{cam.s}}) translate(${{-cam.cx}}px, ${{-cam.cy}}px)`;
      }};
      applyCam();
      const tl = gsap.timeline({{ paused: true, onUpdate: applyCam }});
      for (let i = 1; i < KEYS.length; i++) {{
        const k = KEYS[i], p = KEYS[i - 1];
        tl.to(cam, {{ cx: k.cx, cy: k.cy, s: k.s, rx: k.rx, rz: k.rz, duration: k.t - p.t, ease: k.ease || "power2.inOut", onUpdate: applyCam }}, p.t);
      }}
      document.querySelectorAll("#casefile .ln").forEach((el, i) => {{
        const n = Math.max(el.textContent.length, 1);
        tl.fromTo(el, {{ clipPath: "inset(0 100% 0 0)" }}, {{ clipPath: "inset(0 0% 0 0)", duration: {0.32 * k:.3f}, ease: `steps(${{n}})` }}, {0.3 * k:.3f} + i * {0.32 * k:.3f});
      }});
      tl.fromTo("#photo-b", {{ opacity: 0, y: -60, rotation: -14, scale: 1.18 }}, {{ opacity: 1, y: 0, rotation: -4, scale: 1, duration: 0.45, ease: "back.out(1.6)" }}, {1.2 * k:.3f});
      tl.fromTo("#note", {{ opacity: 0, rotation: -6, scaleY: 0.2 }}, {{ opacity: 1, rotation: 6, scaleY: 1, duration: 0.35, ease: "power3.out" }}, {1.65 * k:.3f});
      STRINGS.forEach((s, i) => {{
        tl.fromTo("#str" + i, {{ strokeDashoffset: 1.1 }}, {{ strokeDashoffset: 0, duration: 0.42, ease: "power1.inOut" }}, s[2]);
      }});
      tl.fromTo("#mark", {{ strokeDashoffset: 1.1 }}, {{ strokeDashoffset: 0, duration: 0.55, ease: "power2.out" }}, {2.95 * k:.3f});
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""

    index = f"""<!doctype html>
<html lang="en"><head><meta charset="UTF-8" /><meta name="viewport" content="width={w}, height={h}" />
<script src="https://cdn.jsdelivr.net/npm/gsap@3.12.5/dist/gsap.min.js"></script>
<style>*{{margin:0;padding:0;box-sizing:border-box;}} html,body{{width:{w}px;height:{h}px;overflow:hidden;background:#000;}} #root{{position:relative;width:100%;height:100%;}}</style></head>
<body><div id="root" data-composition-id="main" data-start="0" data-duration="{dur}" data-width="{w}" data-height="{h}">
<div id="scene" data-composition-id="scene" data-composition-src="compositions/scene.html" data-start="0" data-duration="{dur}" data-track-index="1" data-width="{w}" data-height="{h}"></div></div>
<script>window.__timelines=window.__timelines||{{}};window.__timelines["main"]=gsap.timeline({{paused:true}});</script></body></html>"""
    return index, scene


def _build_kinetic_compare_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    headline = html.escape(_lbl(cfg.get("title") or "KEY COMPARISON", 48).upper())
    before_lbl = html.escape(_lbl(cfg.get("before_label") or "INITIAL CLAIM", 44).upper())
    after_lbl = html.escape(_lbl(cfg.get("after_label") or "KEY FINDING", 44).upper())
    before_hdr = html.escape(_lbl(cfg.get("before_header") or "BEFORE", 28).upper())
    after_hdr = html.escape(_lbl(cfg.get("after_header") or "AFTER", 28).upper())
    b_pct = max(10, min(100, int(float(cfg.get("before_pct", 0.35)) * 100)))
    a_pct = max(10, min(100, int(float(cfg.get("after_pct", 0.88)) * 100)))
    accent = "#ef4444" if cfg.get("trend_down") else "#34d399"
    portrait_uri = _img_to_data_uri(cfg.get("portrait_path", ""))
    portrait_tag = f'<img id="por" src="{portrait_uri}" />' if portrait_uri else ""

    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 35%, #172554 0%, #090d16 70%, #030712 100%); font-family: 'Inter', sans-serif; color: #f8fafc; }}
#grid {{ position: absolute; inset: 0; background-image: linear-gradient(rgba(56,189,248,.07) 1px, transparent 1px), linear-gradient(90deg, rgba(56,189,248,.07) 1px, transparent 1px); background-size: 64px 64px; }}
#stage {{ position: absolute; inset: 0; perspective: 1400px; display: flex; flex-direction: column; align-items: center; justify-content: center; }}
#panel {{ width: 1520px; transform-style: preserve-3d; padding: 54px 64px; border-radius: 28px; background: rgba(15,23,42,0.88); border: 2px solid rgba(56,189,248,0.45); box-shadow: 0 40px 100px rgba(0,0,0,0.75); }}
#hdr {{ font-size: 52px; font-weight: 900; letter-spacing: 0.04em; color: #38bdf8; margin-bottom: 42px; }}
.row {{ display: flex; gap: 48px; align-items: stretch; }}
.card {{ flex: 1; background: rgba(30,41,59,0.75); border-radius: 20px; padding: 34px 36px; border: 2px solid rgba(148,163,184,0.25); }}
.tag {{ font-size: 22px; font-weight: 800; letter-spacing: 0.08em; margin-bottom: 12px; }}
.val {{ font-size: 40px; font-weight: 900; margin-bottom: 26px; color: #ffffff; }}
.track {{ width: 100%; height: 34px; background: #0f172a; border-radius: 17px; overflow: hidden; }}
.fill {{ height: 100%; width: 0%; border-radius: 17px; }}
#por {{ position: absolute; right: 72px; bottom: 0; height: 420px; filter: drop-shadow(0 20px 40px rgba(0,0,0,0.75)); opacity: 0; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="grid"></div>
    <div id="stage">
      <div id="panel">
        <div id="hdr">{headline}</div>
        <div class="row">
          <div class="card" id="c1">
            <div class="tag" style="color:#38bdf8">{before_hdr}</div>
            <div class="val">{before_lbl}</div>
            <div class="track"><div class="fill" id="f1" style="background:#38bdf8"></div></div>
          </div>
          <div class="card" id="c2" style="border-color:{accent}">
            <div class="tag" style="color:{accent}">{after_hdr}</div>
            <div class="val">{after_lbl}</div>
            <div class="track"><div class="fill" id="f2" style="background:{accent}"></div></div>
          </div>
        </div>
      </div>
    </div>
    {portrait_tag}
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#panel", {{ rotationY: -10, rotationX: 8, scale: 0.88, opacity: 0 }}, {{ rotationY: 2, rotationX: 0, scale: 1.0, opacity: 1, duration: 0.9, ease: "power3.out" }}, 0);
      tl.to("#panel", {{ rotationY: -2, scale: 1.04, duration: DUR - 1.0, ease: "sine.inOut" }}, 0.9);
      tl.to("#f1", {{ width: "{b_pct}%", duration: 1.1, ease: "power2.out" }}, 0.55);
      tl.to("#f2", {{ width: "{a_pct}%", duration: 1.25, ease: "power2.out" }}, 0.85);
      if (document.querySelector("#por")) {{
        tl.fromTo("#por", {{ opacity: 0, x: 80, scale: 0.9 }}, {{ opacity: 1, x: 0, scale: 1, duration: 0.6, ease: "back.out(1.4)" }}, 0.8);
      }}
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""

    index = f"""<!doctype html>
<html lang="en"><head><meta charset="UTF-8" /><meta name="viewport" content="width={w}, height={h}" />
<script src="https://cdn.jsdelivr.net/npm/gsap@3.12.5/dist/gsap.min.js"></script>
<style>*{{margin:0;padding:0;box-sizing:border-box;}} html,body{{width:{w}px;height:{h}px;overflow:hidden;background:#000;}} #root{{position:relative;width:100%;height:100%;}}</style></head>
<body><div id="root" data-composition-id="main" data-start="0" data-duration="{dur}" data-width="{w}" data-height="{h}">
<div id="scene" data-composition-id="scene" data-composition-src="compositions/scene.html" data-start="0" data-duration="{dur}" data-track-index="1" data-width="{w}" data-height="{h}"></div></div>
<script>window.__timelines=window.__timelines||{{}};window.__timelines["main"]=gsap.timeline({{paused:true}});</script></body></html>"""
    return index, scene


def _build_headline_slam_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Style 3: Kinetic typography stat slam + sweeping highlight bar + portrait slide-in."""
    stat = html.escape(_lbl(cfg.get("sticky") or cfg.get("title") or "KEY UPDATE", 44).upper())
    sub = html.escape(_lbl(cfg.get("after_label") or cfg.get("title") or "KEY FINDING", 50).upper())
    lines = [html.escape(_lbl(x, 56)) for x in (cfg.get("lines") or []) if str(x).strip()][:2]
    sub_line = lines[0] if lines else "OFFICIAL INVESTIGATION UPDATE"
    portrait_uri = _img_to_data_uri(cfg.get("portrait_path", ""))
    por_html = f'<img id="por" src="{portrait_uri}" />' if portrait_uri else ""

    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 25% 50%, #1e1b4b 0%, #090d16 68%, #020617 100%); font-family: 'Inter', sans-serif; color: #f8fafc; }}
#glow {{ position: absolute; left: -120px; top: 180px; width: 780px; height: 780px; border-radius: 50%; background: radial-gradient(circle, rgba(56,189,248,0.22) 0%, rgba(0,0,0,0) 70%); }}
#wrap {{ position: absolute; left: 130px; top: 230px; width: 1220px; }}
#kicker {{ display: inline-block; padding: 10px 26px; border-radius: 999px; background: rgba(251,191,36,0.16); border: 2px solid #fbbf24; color: #fbbf24; font-size: 24px; font-weight: 800; letter-spacing: 0.1em; margin-bottom: 28px; opacity: 0; }}
#stat {{ font-size: 132px; font-weight: 900; line-height: 1.02; color: #ffffff; text-shadow: 0 18px 40px rgba(0,0,0,0.65); opacity: 0; }}
#bar {{ width: 0px; height: 10px; border-radius: 5px; background: linear-gradient(90deg, #38bdf8, #fbbf24); margin: 28px 0; }}
#sub {{ font-size: 46px; font-weight: 800; color: #38bdf8; opacity: 0; }}
#desc {{ font-size: 32px; font-weight: 600; color: #cbd5e1; margin-top: 16px; opacity: 0; }}
#por {{ position: absolute; right: 90px; bottom: 0; height: 760px; filter: drop-shadow(0 25px 50px rgba(0,0,0,0.85)); opacity: 0; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="glow"></div>
    <div id="wrap">
      <div id="kicker">VERIFIED BREAKDOWN</div>
      <div id="stat">{stat}</div>
      <div id="bar"></div>
      <div id="sub">{sub}</div>
      <div id="desc">{sub_line}</div>
    </div>
    {por_html}
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#kicker", {{ y: -25, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.4, ease: "power2.out" }}, 0.1);
      tl.fromTo("#stat", {{ scale: 1.35, y: 40, opacity: 0 }}, {{ scale: 1.0, y: 0, opacity: 1, duration: 0.55, ease: "back.out(1.4)" }}, 0.25);
      tl.to("#bar", {{ width: "760px", duration: 0.65, ease: "power3.out" }}, 0.55);
      tl.fromTo("#sub", {{ x: -40, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.45, ease: "power2.out" }}, 0.75);
      tl.fromTo("#desc", {{ y: 20, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.45, ease: "power2.out" }}, 1.0);
      if (document.querySelector("#por")) {{
        tl.fromTo("#por", {{ x: 110, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.7, ease: "power3.out" }}, 0.4);
      }}
      tl.to("#wrap", {{ x: 24, duration: DUR - 1.2, ease: "sine.inOut" }}, 1.2);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_timeline_steps_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Style 4: 3D animated roadmap / milestone nodes lighting up sequentially left-to-right."""
    headline = html.escape(_lbl(cfg.get("title") or "KEY STEPS", 46).upper())
    raw_lines = [str(x).strip() for x in (cfg.get("lines") or []) if str(x).strip()][:3]
    while len(raw_lines) < 3:
        raw_lines.append(["VERIFY DETAILS", "CHECK ELIGIBILITY", "ACT EARLY"][len(raw_lines)])
    cards_html = "\n".join(
        f'<div class="node" id="n{i}"><div class="num">0{i+1}</div><div class="txt">{html.escape(_lbl(ln, 48).upper())}</div></div>'
        for i, ln in enumerate(raw_lines)
    )

    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: linear-gradient(135deg, #060b16 0%, #0f172a 55%, #082f49 100%); font-family: 'Inter', sans-serif; color: #f8fafc; }}
#hdr {{ position: absolute; left: 130px; top: 150px; font-size: 56px; font-weight: 900; color: #fbbf24; letter-spacing: 0.04em; opacity: 0; }}
#track {{ position: absolute; left: 180px; top: 470px; width: 0px; height: 8px; border-radius: 4px; background: linear-gradient(90deg, #38bdf8, #34d399, #fbbf24); }}
#row {{ position: absolute; left: 130px; top: 340px; width: 1660px; display: flex; gap: 44px; }}
.node {{ flex: 1; background: rgba(15,23,42,0.92); border: 2px solid rgba(56,189,248,0.5); border-radius: 24px; padding: 36px 32px; box-shadow: 0 28px 60px rgba(0,0,0,0.6); opacity: 0; }}
.num {{ width: 72px; height: 72px; border-radius: 50%; background: #38bdf8; color: #090d16; font-size: 32px; font-weight: 900; display: flex; align-items: center; justify-content: center; margin-bottom: 24px; }}
.txt {{ font-size: 32px; font-weight: 800; line-height: 1.35; color: #f8fafc; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="hdr">{headline}</div>
    <div id="track"></div>
    <div id="row">{cards_html}</div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#hdr", {{ y: -30, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.45, ease: "power2.out" }}, 0.1);
      tl.to("#track", {{ width: "1520px", duration: 1.6, ease: "power2.inOut" }}, 0.3);
      [0, 1, 2].forEach((i) => {{
        tl.fromTo("#n" + i, {{ y: 70, scale: 0.88, opacity: 0 }}, {{ y: 0, scale: 1, opacity: 1, duration: 0.55, ease: "back.out(1.5)" }}, 0.35 + i * 0.45);
      }});
      tl.to("#row", {{ scale: 1.03, duration: DUR - 1.8, ease: "sine.inOut" }}, 1.8);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_alert_scanner_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Style 5: Dark investigative alert / myth-vs-fact scanner with sweeping laser & stamp slam."""
    badge = html.escape(_lbl(cfg.get("before_label") or "CRITICAL ALERT", 44).upper())
    headline = html.escape(_lbl(cfg.get("sticky") or cfg.get("title") or "VERIFY SOURCE", 46).upper())
    sub = html.escape(_lbl(cfg.get("after_label") or "OFFICIAL RECORD", 50).upper())

    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 45%, #3b0a0a 0%, #090d16 70%, #020617 100%); font-family: 'Inter', sans-serif; color: #f8fafc; }}
#scan {{ position: absolute; left: 0; top: 0; width: 100%; height: 6px; background: linear-gradient(90deg, transparent, #ef4444, transparent); box-shadow: 0 0 28px #ef4444; opacity: 0.85; }}
#box {{ position: absolute; left: 210px; top: 240px; width: 1500px; padding: 64px 72px; border-radius: 28px; background: rgba(15,23,42,0.9); border: 3px solid #ef4444; box-shadow: 0 36px 90px rgba(0,0,0,0.8); opacity: 0; }}
#badge {{ display: inline-block; padding: 12px 28px; border-radius: 12px; background: #ef4444; color: #ffffff; font-size: 26px; font-weight: 900; letter-spacing: 0.08em; margin-bottom: 30px; }}
#main {{ font-size: 64px; font-weight: 900; line-height: 1.15; color: #ffffff; margin-bottom: 24px; }}
#sub {{ font-size: 36px; font-weight: 700; color: #fbbf24; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="box">
      <div id="badge">{badge}</div>
      <div id="main">{headline}</div>
      <div id="sub">{sub}</div>
    </div>
    <div id="scan"></div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#box", {{ scale: 1.18, opacity: 0 }}, {{ scale: 1.0, opacity: 1, duration: 0.5, ease: "back.out(1.6)" }}, 0.15);
      tl.fromTo("#scan", {{ top: "220px" }}, {{ top: "820px", duration: 1.8, ease: "sine.inOut", repeat: 1, yoyo: true }}, 0.3);
      tl.to("#box", {{ scale: 1.03, duration: DUR - 0.8, ease: "sine.inOut" }}, 0.8);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _wrap_index_html(dur: float, w: int, h: int) -> str:
    return f"""<!doctype html>
<html lang="en"><head><meta charset="UTF-8" /><meta name="viewport" content="width={w}, height={h}" />
<script src="https://cdn.jsdelivr.net/npm/gsap@3.12.5/dist/gsap.min.js"></script>
<style>*{{margin:0;padding:0;box-sizing:border-box;}} html,body{{width:{w}px;height:{h}px;overflow:hidden;background:#000;}} #root{{position:relative;width:100%;height:100%;}}</style></head>
<body><div id="root" data-composition-id="main" data-start="0" data-duration="{dur}" data-width="{w}" data-height="{h}">
<div id="scene" data-composition-id="scene" data-composition-src="compositions/scene.html" data-start="0" data-duration="{dur}" data-track-index="1" data-width="{w}" data-height="{h}"></div></div>
<script>window.__timelines=window.__timelines||{{}};window.__timelines["main"]=gsap.timeline({{paused:true}});</script></body></html>"""


def _build_news_clipping_zoom_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Style 6: Vox/Johnny Harris 3D angled editorial document with yellow highlighter sweep."""
    kicker = html.escape(_lbl(cfg.get("title") or "INVESTIGATION FILE", 48).upper())
    highlight_txt = html.escape(_lbl(cfg.get("sticky") or cfg.get("after_label") or "KEY DEVELOPMENT", 48).upper())
    raw_lines = [str(x).strip() for x in (cfg.get("lines") or []) if str(x).strip()][:3]
    body1 = html.escape(_lbl(raw_lines[0], 62)) if raw_lines else "OFFICIAL POLICY DOCUMENT REVIEW"
    body2 = html.escape(_lbl(raw_lines[1], 62)) if len(raw_lines) > 1 else "DIRECT IMPACT ON APPLICANTS & FAMILIES"

    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 45%, #1e293b 0%, #090d16 72%, #020617 100%); font-family: 'Georgia', serif; }}
#view {{ position: absolute; inset: 0; perspective: 1350px; display: flex; align-items: center; justify-content: center; }}
#doc {{ width: 1280px; background: #f5f0e1; color: #1c1917; padding: 68px 76px; border-radius: 6px; box-shadow: 0 45px 110px rgba(0,0,0,0.8); transform-style: preserve-3d; }}
#pub {{ font-family: 'Inter', sans-serif; font-size: 22px; font-weight: 900; letter-spacing: 0.14em; color: #b91c1c; border-bottom: 3px solid #1c1917; padding-bottom: 14px; margin-bottom: 28px; }}
#hl-wrap {{ position: relative; display: inline-block; margin-bottom: 26px; }}
#hl-bg {{ position: absolute; left: -10px; right: -10px; top: 6px; bottom: 4px; background: #fde047; transform-origin: left center; transform: scaleX(0); z-index: 0; border-radius: 4px; }}
#hl-txt {{ position: relative; z-index: 1; font-size: 62px; font-weight: 900; line-height: 1.15; font-family: 'Inter', sans-serif; }}
.p {{ font-size: 32px; line-height: 1.55; color: #44403c; margin-top: 14px; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="view">
      <div id="doc">
        <div id="pub">{kicker}</div>
        <div id="hl-wrap"><div id="hl-bg"></div><div id="hl-txt">{highlight_txt}</div></div>
        <div class="p">{body1}</div>
        <div class="p">{body2}</div>
      </div>
    </div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#doc", {{ rotationX: 16, rotationY: -12, scale: 0.86, opacity: 0 }}, {{ rotationX: 4, rotationY: 2, scale: 1.0, opacity: 1, duration: 0.9, ease: "power3.out" }}, 0);
      tl.to("#hl-bg", {{ scaleX: 1, duration: 0.85, ease: "power2.inOut" }}, 0.75);
      tl.to("#doc", {{ rotationX: 0, rotationY: -3, scale: 1.08, duration: DUR - 0.95, ease: "sine.inOut" }}, 0.95);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_live_chart_3d_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Style 7: 3D glowing animated SVG line chart with pulsing data node."""
    is_down = bool(cfg.get("trend_down", False))
    c_line = "#ef4444" if is_down else "#38bdf8"
    c_glow = "rgba(239,68,68,0.35)" if is_down else "rgba(56,189,248,0.35)"
    pts = "80,140 280,190 480,230 680,320 880,390 1080,440" if is_down else "80,430 280,360 480,310 680,220 880,170 1080,95"
    end_x, end_y = (1080, 440) if is_down else (1080, 95)
    headline = html.escape(_lbl(cfg.get("sticky") or cfg.get("title") or "TREND DATA", 44).upper())
    sub = html.escape(_lbl(cfg.get("after_label") or "LIVE IMPACT METRIC", 48).upper())

    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 45%, #0f172a 0%, #050814 75%, #02040a 100%); font-family: 'Inter', sans-serif; color: #f8fafc; }}
#view {{ position: absolute; inset: 0; perspective: 1300px; display: flex; align-items: center; justify-content: center; }}
#panel {{ width: 1460px; padding: 54px 64px; border-radius: 28px; background: rgba(15,23,42,0.88); border: 2px solid {c_line}; box-shadow: 0 40px 100px rgba(0,0,0,0.8); }}
#hdr {{ display: flex; justify-content: space-between; align-items: baseline; margin-bottom: 24px; }}
#ttl {{ font-size: 58px; font-weight: 900; color: {c_line}; }}
#sub {{ font-size: 28px; font-weight: 800; color: #fbbf24; letter-spacing: 0.06em; }}
#chart {{ width: 100%; height: 480px; background-image: linear-gradient(rgba(148,163,184,0.12) 1px, transparent 1px), linear-gradient(90deg, rgba(148,163,184,0.12) 1px, transparent 1px); background-size: 80px 80px; border-radius: 16px; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="view">
      <div id="panel">
        <div id="hdr"><div id="ttl">{headline}</div><div id="sub">{sub}</div></div>
        <svg id="chart" viewBox="0 0 1160 500">
          <polyline id="pline" fill="none" stroke="{c_line}" stroke-width="10" stroke-linecap="round" stroke-linejoin="round" pathLength="1" stroke-dasharray="1" stroke-dashoffset="1" points="{pts}" style="filter:drop-shadow(0 0 16px {c_glow})" />
          <circle id="dot" cx="{end_x}" cy="{end_y}" r="16" fill="#ffffff" stroke="{c_line}" stroke-width="6" opacity="0" />
        </svg>
      </div>
    </div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#panel", {{ rotationX: 12, rotationY: -8, scale: 0.9, opacity: 0 }}, {{ rotationX: 2, rotationY: 2, scale: 1.0, opacity: 1, duration: 0.7, ease: "power3.out" }}, 0);
      tl.to("#pline", {{ strokeDashoffset: 0, duration: 1.8, ease: "power2.inOut" }}, 0.35);
      tl.fromTo("#dot", {{ scale: 0, opacity: 0 }}, {{ scale: 1.2, opacity: 1, duration: 0.35, ease: "back.out(2)" }}, 2.05);
      tl.to("#panel", {{ rotationY: -2, scale: 1.04, duration: DUR - 0.75, ease: "sine.inOut" }}, 0.75);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_myth_vs_fact_split_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Style 8: Split-screen Myth dim/strike vs glowing Official Fact pop-in."""
    myth_txt = html.escape(_lbl(cfg.get("before_label") or "UNVERIFIED RUMOR", 46).upper())
    fact_txt = html.escape(_lbl(cfg.get("after_label") or cfg.get("sticky") or "OFFICIAL FACT", 46).upper())

    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: #050814; font-family: 'Inter', sans-serif; color: #f8fafc; }}
#wrap {{ position: absolute; inset: 0; display: flex; align-items: center; justify-content: center; gap: 54px; padding: 0 110px; }}
.card {{ flex: 1; padding: 54px 48px; border-radius: 28px; min-height: 400px; display: flex; flex-direction: column; justify-content: center; }}
#myth {{ background: rgba(69,10,10,0.65); border: 3px solid #ef4444; opacity: 0; }}
#fact {{ background: rgba(6,78,59,0.72); border: 3px solid #34d399; box-shadow: 0 30px 90px rgba(16,185,129,0.28); opacity: 0; }}
.tag {{ font-size: 24px; font-weight: 900; letter-spacing: 0.1em; margin-bottom: 22px; }}
.txt {{ font-size: 46px; font-weight: 900; line-height: 1.25; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="wrap">
      <div class="card" id="myth">
        <div class="tag" style="color:#f87171">✗ MYTH / RUMOR</div>
        <div class="txt" style="text-decoration:line-through;color:#fca5a5">{myth_txt}</div>
      </div>
      <div class="card" id="fact">
        <div class="tag" style="color:#34d399">✓ OFFICIAL FACT</div>
        <div class="txt" style="color:#ffffff">{fact_txt}</div>
      </div>
    </div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#myth", {{ x: -80, opacity: 0 }}, {{ x: 0, opacity: 0.72, duration: 0.5, ease: "power2.out" }}, 0.15);
      tl.fromTo("#fact", {{ x: 90, scale: 0.88, opacity: 0 }}, {{ x: 0, scale: 1.04, opacity: 1, duration: 0.6, ease: "back.out(1.6)" }}, 0.65);
      tl.to("#fact", {{ scale: 1.08, duration: DUR - 1.3, ease: "sine.inOut" }}, 1.25);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_person_spotlight_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Style 9: 3D split stage featuring a real Wikipedia person portrait + kinetic statement card."""
    name = html.escape(_lbl(cfg.get("pola_b_label") or cfg.get("title") or "OFFICIAL UPDATE", 44).upper())
    point = html.escape(_lbl(cfg.get("sticky") or cfg.get("after_label") or "KEY STATEMENT", 48).upper())
    lines = [html.escape(_lbl(x, 56)) for x in (cfg.get("lines") or []) if str(x).strip()][:2]
    sub = lines[0] if lines else "VERIFIED POLICY ANNOUNCEMENT"
    portrait_uri = _img_to_data_uri(cfg.get("portrait_path", ""))
    por_html = f'<img id="por" src="{portrait_uri}" />' if portrait_uri else ""

    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 75% 45%, #1e3a8a 0%, #090d16 68%, #020617 100%); font-family: 'Inter', sans-serif; color: #f8fafc; }}
#card {{ position: absolute; left: 120px; top: 270px; width: 1020px; padding: 54px 58px; border-radius: 26px; background: rgba(15,23,42,0.9); border-left: 10px solid #fbbf24; box-shadow: 0 36px 90px rgba(0,0,0,0.75); opacity: 0; }}
#name {{ font-size: 26px; font-weight: 900; letter-spacing: 0.1em; color: #38bdf8; margin-bottom: 18px; }}
#pt {{ font-size: 60px; font-weight: 900; line-height: 1.15; color: #ffffff; margin-bottom: 20px; }}
#sub {{ font-size: 32px; font-weight: 600; color: #cbd5e1; }}
#por {{ position: absolute; right: 90px; bottom: 0; height: 860px; filter: drop-shadow(0 28px 60px rgba(0,0,0,0.85)); opacity: 0; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="card">
      <div id="name">{name}</div>
      <div id="pt">{point}</div>
      <div id="sub">{sub}</div>
    </div>
    {por_html}
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#card", {{ x: -90, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.6, ease: "power3.out" }}, 0.15);
      if (document.querySelector("#por")) {{
        tl.fromTo("#por", {{ x: 100, scale: 0.94, opacity: 0 }}, {{ x: 0, scale: 1.0, opacity: 1, duration: 0.7, ease: "power3.out" }}, 0.25);
      }}
      tl.to("#card", {{ x: 18, duration: DUR - 0.8, ease: "sine.inOut" }}, 0.8);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_countdown_checklist_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Style 10: 3-step Action Plan checklist with animated green checkmarks drawing sequentially."""
    headline = html.escape(_lbl(cfg.get("title") or "ACTION PLAN", 46).upper())
    raw_lines = [str(x).strip() for x in (cfg.get("lines") or []) if str(x).strip()][:3]
    while len(raw_lines) < 3:
        raw_lines.append(["CHECK YOUR ELIGIBILITY", "PREPARE DOCUMENTS EARLY", "VERIFY OFFICIAL RULES"][len(raw_lines)])
    rows_html = "\n".join(
        f'<div class="item" id="it{i}"><div class="chk" id="ck{i}">✓</div><div class="lbl">{html.escape(_lbl(ln, 54).upper())}</div></div>'
        for i, ln in enumerate(raw_lines)
    )

    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: linear-gradient(145deg, #060b16 0%, #0f172a 60%, #064e3b 100%); font-family: 'Inter', sans-serif; color: #f8fafc; }}
#hdr {{ position: absolute; left: 160px; top: 140px; font-size: 54px; font-weight: 900; color: #34d399; letter-spacing: 0.05em; opacity: 0; }}
#list {{ position: absolute; left: 160px; top: 260px; width: 1600px; display: flex; flex-direction: column; gap: 34px; }}
.item {{ display: flex; align-items: center; gap: 34px; background: rgba(15,23,42,0.9); border: 2px solid rgba(52,211,153,0.45); border-radius: 22px; padding: 34px 42px; opacity: 0; }}
.chk {{ width: 68px; height: 68px; border-radius: 50%; background: #34d399; color: #052e16; font-size: 38px; font-weight: 900; display: flex; align-items: center; justify-content: center; transform: scale(0); }}
.lbl {{ font-size: 38px; font-weight: 800; color: #ffffff; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="hdr">{headline}</div>
    <div id="list">{rows_html}</div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#hdr", {{ y: -25, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.4, ease: "power2.out" }}, 0.1);
      [0, 1, 2].forEach((i) => {{
        tl.fromTo("#it" + i, {{ x: -60, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.45, ease: "power2.out" }}, 0.35 + i * 0.55);
        tl.to("#ck" + i, {{ scale: 1, duration: 0.35, ease: "back.out(2)" }}, 0.55 + i * 0.55);
      }});
      tl.to("#list", {{ scale: 1.02, duration: DUR - 2.0, ease: "sine.inOut" }}, 2.0);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _gather_visual_uris(cfg: dict, count: int = 4) -> list:
    """Return `count` image data URIs from cfg['images'] / portrait_path (zero text)."""
    uris = []
    for p in (cfg.get("images") or []):
        u = _img_to_data_uri(str(p or ""))
        if u:
            uris.append(u)
    if not uris and cfg.get("portrait_path"):
        u = _img_to_data_uri(str(cfg["portrait_path"]))
        if u:
            uris.append(u)
    if not uris:
        svg = '<svg xmlns="http://www.w3.org/2000/svg" width="640" height="360"><defs><linearGradient id="g" x1="0" y1="0" x2="1" y2="1"><stop offset="0%" stop-color="#0f172a"/><stop offset="100%" stop-color="#1e293b"/></linearGradient></defs><rect width="640" height="360" fill="url(#g)"/></svg>'
        uris.append("data:image/svg+xml;base64," + base64.b64encode(svg.encode()).decode("ascii"))
    while len(uris) < count:
        uris.append(uris[len(uris) % len(uris)])
    return uris[:count]


def _build_visual_orbit_3d_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Visual 1: 3D rotating floating glassmorphic photo frames with cyan/amber rim glow."""
    imgs = _gather_visual_uris(cfg, 3)
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 42%, #0f1f3d 0%, #060a14 70%, #02040a 100%); }}
#grid {{ position: absolute; inset: -100px; background-image: linear-gradient(rgba(56,189,248,0.08) 1px, transparent 1px), linear-gradient(90deg, rgba(56,189,248,0.08) 1px, transparent 1px); background-size: 72px 72px; transform: perspective(900px) rotateX(62deg) translateY(260px); opacity: 0.65; }}
#stage {{ position: absolute; inset: 0; perspective: 1500px; transform-style: preserve-3d; display: flex; align-items: center; justify-content: center; gap: 48px; }}
.card {{ width: 520px; height: 340px; border-radius: 20px; overflow: hidden; position: relative; background: #0f172a; border: 3px solid rgba(56,189,248,0.75); box-shadow: 0 32px 70px rgba(0,0,0,0.85), 0 0 36px rgba(56,189,248,0.28); transform-style: preserve-3d; }}
.card.mid {{ width: 620px; height: 400px; border-color: rgba(251,191,36,0.88); box-shadow: 0 38px 90px rgba(0,0,0,0.92), 0 0 46px rgba(251,191,36,0.32); }}
.card img {{ width: 100%; height: 100%; object-fit: cover; }}
.sheen {{ position: absolute; inset: 0; background: linear-gradient(125deg, rgba(255,255,255,0.22) 0%, rgba(255,255,255,0) 45%); pointer-events: none; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="grid"></div>
    <div id="stage">
      <div class="card" id="c1"><img src="{imgs[0]}" /><div class="sheen"></div></div>
      <div class="card mid" id="c2"><img src="{imgs[1]}" /><div class="sheen"></div></div>
      <div class="card" id="c3"><img src="{imgs[2]}" /><div class="sheen"></div></div>
    </div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#c1", {{ rotationY: -45, x: -160, z: -180, opacity: 0 }}, {{ rotationY: 22, x: 0, z: -60, opacity: 1, duration: 0.9, ease: "power3.out" }}, 0);
      tl.fromTo("#c2", {{ rotationY: 25, scale: 0.78, y: 70, opacity: 0 }}, {{ rotationY: -6, scale: 1.0, y: 0, opacity: 1, duration: 0.95, ease: "power3.out" }}, 0.1);
      tl.fromTo("#c3", {{ rotationY: 48, x: 160, z: -180, opacity: 0 }}, {{ rotationY: -24, x: 0, z: -60, opacity: 1, duration: 0.9, ease: "power3.out" }}, 0.15);
      tl.to("#c1", {{ rotationY: 8, y: -18, duration: DUR - 1.0, ease: "sine.inOut" }}, 0.95);
      tl.to("#c2", {{ rotationY: 10, scale: 1.07, duration: DUR - 1.0, ease: "sine.inOut" }}, 0.95);
      tl.to("#c3", {{ rotationY: -10, y: 18, duration: DUR - 1.0, ease: "sine.inOut" }}, 0.95);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_visual_filmstrip_3d_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Visual 2: Angled 3D cinema filmstrip of real scene frames gliding across the screen."""
    imgs = _gather_visual_uris(cfg, 4)
    frames_html = "\n".join(f'<div class="cell"><img src="{u}" /></div>' for u in imgs)
    holes_html = "".join('<span class="hole"></span>' for _ in range(28))
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 50%, #172554 0%, #050811 75%); perspective: 1400px; }}
#strip {{ position: absolute; left: -120px; top: 240px; display: flex; gap: 28px; padding: 48px 36px; background: rgba(15,23,42,0.95); border-top: 4px solid #38bdf8; border-bottom: 4px solid #fbbf24; box-shadow: 0 40px 100px rgba(0,0,0,0.9); transform: rotateY(-12deg) rotateZ(-4deg); transform-style: preserve-3d; }}
.cell {{ width: 580px; height: 420px; border-radius: 12px; overflow: hidden; border: 2px solid rgba(248,250,252,0.22); flex-shrink: 0; }}
.cell img {{ width: 100%; height: 100%; object-fit: cover; }}
.perf {{ position: absolute; left: 0; right: 0; height: 18px; display: flex; justify-content: space-around; pointer-events: none; }}
.perf.top {{ top: 14px; }}
.perf.bot {{ bottom: 14px; }}
.hole {{ width: 26px; height: 14px; border-radius: 4px; background: #020617; border: 1px solid rgba(148,163,184,0.35); }}
#beam {{ position: absolute; inset: 0; background: linear-gradient(110deg, rgba(56,189,248,0) 35%, rgba(251,191,36,0.16) 50%, rgba(56,189,248,0) 65%); pointer-events: none; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="strip">
      <div class="perf top">{holes_html}</div>
      {frames_html}
      <div class="perf bot">{holes_html}</div>
    </div>
    <div id="beam"></div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#strip", {{ x: 180, rotationY: -18, rotationZ: -6, scale: 0.92 }}, {{ x: -720, rotationY: 12, rotationZ: -2, scale: 1.04, duration: DUR, ease: "sine.inOut" }}, 0);
      tl.fromTo("#beam", {{ x: -600 }}, {{ x: 700, duration: DUR, ease: "none" }}, 0);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_visual_red_string_board_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Visual 3: Pure-visual detective corkboard with brass-pinned photos & animated red threads."""
    imgs = _gather_visual_uris(cfg, 4)
    k = dur / 4.0
    pins = [[330, 175], [960, 165], [1480, 260], [640, 620], [1220, 660]]
    strings = [[0, 1, 0.3], [1, 2, 0.7], [0, 3, 1.1], [3, 4, 1.5], [1, 4, 1.9], [2, 4, 2.2]]
    strings_svg = "\n".join(
        f'<path id="rs{i}" class="rstr" pathLength="1" d="M{pins[a][0]} {pins[a][1]} Q{(pins[a][0]+pins[b][0])//2} {(pins[a][1]+pins[b][1])//2 + 36} {pins[b][0]} {pins[b][1]}"/>'
        for i, (a, b, _) in enumerate(strings)
    )
    pins_html = "\n".join(f'<div class="bpin" style="left:{px-12}px;top:{py-12}px"></div>' for px, py in pins)
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: #0c0907; perspective: 1300px; }}
#board {{ position: absolute; inset: -40px; background: radial-gradient(circle at 50% 45%, #5c432c 0%, #2a1d13 65%, #0c0806 100%); transform-style: preserve-3d; }}
.pframe {{ position: absolute; width: 410px; height: 290px; padding: 14px 14px 34px; background: #f3efe6; box-shadow: 0 22px 45px rgba(0,0,0,0.65); }}
.pframe img {{ width: 100%; height: 100%; object-fit: cover; }}
#p1 {{ left: 160px; top: 150px; transform: rotate(-4deg); }}
#p2 {{ left: 770px; top: 130px; transform: rotate(3deg); }}
#p3 {{ left: 1300px; top: 220px; transform: rotate(-3deg); }}
#p4 {{ left: 460px; top: 550px; transform: rotate(2.5deg); }}
#rsvg {{ position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }}
.rstr {{ fill: none; stroke: #dc2626; stroke-width: 5; stroke-linecap: round; filter: drop-shadow(0 4px 6px rgba(0,0,0,0.6)); stroke-dasharray: 1; stroke-dashoffset: 1; }}
.bpin {{ position: absolute; width: 24px; height: 24px; border-radius: 50%; background: radial-gradient(circle at 35% 30%, #fde047, #b45309); box-shadow: 0 4px 10px rgba(0,0,0,0.75); }}
#spot {{ position: absolute; inset: 0; background: radial-gradient(circle at 50% 45%, rgba(255,230,180,0.12) 0%, rgba(0,0,0,0.62) 85%); pointer-events: none; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="board">
      <div class="pframe" id="p1"><img src="{imgs[0]}" /></div>
      <div class="pframe" id="p2"><img src="{imgs[1]}" /></div>
      <div class="pframe" id="p3"><img src="{imgs[2]}" /></div>
      <div class="pframe" id="p4"><img src="{imgs[3]}" /></div>
      <svg id="rsvg" viewBox="0 0 {w} {h}">{strings_svg}</svg>
      {pins_html}
    </div>
    <div id="spot"></div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#board", {{ scale: 1.18, x: -90, y: -40, rotationZ: -2 }}, {{ scale: 1.0, x: 40, y: 15, rotationZ: 1.5, duration: DUR, ease: "sine.inOut" }}, 0);
      {"".join(f'tl.to("#rs{i}", {{ strokeDashoffset: 0, duration: 0.55, ease: "power2.out" }}, {round(t0 * k, 3)});' for i, (_, _, t0) in enumerate(strings))}
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_visual_radar_network_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Visual 4: Tactical radar sweep, pulsing rings & 3 glowing photo nodes linked by arcs."""
    imgs = _gather_visual_uris(cfg, 3)
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 50%, #0b1930 0%, #030712 80%); }}
#mgrid {{ position: absolute; inset: 0; background-image: linear-gradient(rgba(56,189,248,0.08) 1px, transparent 1px), linear-gradient(90deg, rgba(56,189,248,0.08) 1px, transparent 1px); background-size: 64px 64px; }}
.ring {{ position: absolute; left: 50%; top: 50%; transform: translate(-50%, -50%); border-radius: 50%; border: 2px solid rgba(56,189,248,0.32); }}
#r1 {{ width: 380px; height: 380px; }}
#r2 {{ width: 680px; height: 680px; border-color: rgba(251,191,36,0.28); }}
#r3 {{ width: 980px; height: 980px; }}
#sweep {{ position: absolute; left: 50%; top: 50%; width: 980px; height: 980px; transform: translate(-50%, -50%); border-radius: 50%; background: conic-gradient(from 0deg, rgba(56,189,248,0.28) 0deg, rgba(56,189,248,0) 65deg); }}
#arcs {{ position: absolute; inset: 0; width: 100%; height: 100%; }}
.arc {{ fill: none; stroke: #fbbf24; stroke-width: 4; stroke-dasharray: 1; stroke-dashoffset: 1; filter: drop-shadow(0 0 10px #fbbf24); }}
.node {{ position: absolute; width: 220px; height: 220px; border-radius: 50%; overflow: hidden; border: 4px solid #38bdf8; box-shadow: 0 0 38px rgba(56,189,248,0.55); transform: scale(0.75); opacity: 0; }}
.node img {{ width: 100%; height: 100%; object-fit: cover; }}
#n1 {{ left: 320px; top: 240px; }}
#n2 {{ left: 850px; top: 430px; border-color: #fbbf24; box-shadow: 0 0 42px rgba(251,191,36,0.6); }}
#n3 {{ left: 1360px; top: 220px; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="mgrid"></div>
    <div class="ring" id="r1"></div><div class="ring" id="r2"></div><div class="ring" id="r3"></div>
    <div id="sweep"></div>
    <svg id="arcs" viewBox="0 0 {w} {h}">
      <path id="a1" class="arc" pathLength="1" d="M 430 350 Q 680 180 960 540" />
      <path id="a2" class="arc" pathLength="1" d="M 960 540 Q 1220 220 1470 330" />
    </svg>
    <div class="node" id="n1"><img src="{imgs[0]}" /></div>
    <div class="node" id="n2"><img src="{imgs[1]}" /></div>
    <div class="node" id="n3"><img src="{imgs[2]}" /></div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.to("#sweep", {{ rotation: 360, duration: DUR, ease: "none" }}, 0);
      tl.fromTo(["#r1", "#r2", "#r3"], {{ scale: 0.85, opacity: 0.35 }}, {{ scale: 1.08, opacity: 0.85, stagger: 0.15, duration: DUR, ease: "sine.inOut" }}, 0);
      tl.to("#n1", {{ scale: 1.0, opacity: 1, duration: 0.5, ease: "back.out(1.6)" }}, 0.15);
      tl.to("#a1", {{ strokeDashoffset: 0, duration: 0.75, ease: "power2.out" }}, 0.45);
      tl.to("#n2", {{ scale: 1.08, opacity: 1, duration: 0.5, ease: "back.out(1.6)" }}, 0.85);
      tl.to("#a2", {{ strokeDashoffset: 0, duration: 0.75, ease: "power2.out" }}, 1.15);
      tl.to("#n3", {{ scale: 1.0, opacity: 1, duration: 0.5, ease: "back.out(1.6)" }}, 1.5);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_visual_magnify_sweep_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Visual 5: 3D angled photo frame with sweeping magnifying lens & warm rim light."""
    imgs = _gather_visual_uris(cfg, 2)
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 45%, #1e293b 0%, #050811 78%); perspective: 1400px; }}
#frame {{ position: absolute; left: 260px; top: 140px; width: 1400px; height: 800px; border-radius: 22px; overflow: hidden; border: 3px solid rgba(251,191,36,0.55); box-shadow: 0 40px 100px rgba(0,0,0,0.88); }}
#frame img {{ width: 100%; height: 100%; object-fit: cover; filter: brightness(0.75) contrast(1.08); }}
#lens {{ position: absolute; left: 420px; top: 280px; width: 340px; height: 340px; border-radius: 50%; overflow: hidden; border: 6px solid #38bdf8; box-shadow: 0 20px 60px rgba(0,0,0,0.85), 0 0 36px rgba(56,189,248,0.5); }}
#lens img {{ width: 1400px; height: 800px; object-fit: cover; transform: scale(1.22); }}
#sweep {{ position: absolute; inset: 0; background: linear-gradient(120deg, rgba(255,255,255,0) 35%, rgba(251,191,36,0.18) 50%, rgba(255,255,255,0) 65%); pointer-events: none; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="frame"><img src="{imgs[0]}" /></div>
    <div id="lens"><img src="{imgs[1]}" /></div>
    <div id="sweep"></div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#frame", {{ rotationY: -10, scale: 0.94 }}, {{ rotationY: 6, scale: 1.03, duration: DUR, ease: "sine.inOut" }}, 0);
      tl.fromTo("#lens", {{ x: -80, y: 60, scale: 0.85 }}, {{ x: 680, y: -40, scale: 1.08, duration: DUR, ease: "power1.inOut" }}, 0);
      tl.fromTo("#sweep", {{ x: -800 }}, {{ x: 800, duration: DUR, ease: "none" }}, 0);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_map_flight_route_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Visual 6: 3D dark map grid, glowing amber route trajectory, pulsing pins & circular landmark insets."""
    imgs = _gather_visual_uris(cfg, 2)
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(ellipse at 50% 42%, #0c1d36 0%, #050a14 72%, #02040a 100%); perspective: 1500px; }}
#world {{ position: absolute; inset: -120px; transform: rotateX(46deg) rotateZ(-6deg); transform-style: preserve-3d; background-image: linear-gradient(rgba(56,189,248,0.09) 1px, transparent 1px), linear-gradient(90deg, rgba(56,189,248,0.09) 1px, transparent 1px); background-size: 68px 68px; }}
#mapsvg {{ position: absolute; inset: 0; width: 100%; height: 100%; opacity: 0.72; }}
.coast {{ fill: rgba(15,35,66,0.65); stroke: rgba(56,189,248,0.48); stroke-width: 2.2; }}
#routesvg {{ position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }}
#arc {{ fill: none; stroke: #fbbf24; stroke-width: 6; stroke-linecap: round; stroke-dasharray: 1; stroke-dashoffset: 1; filter: drop-shadow(0 0 18px rgba(251,191,36,0.9)); }}
.pin {{ position: absolute; width: 28px; height: 28px; border-radius: 50%; background: #fbbf24; box-shadow: 0 0 28px #fbbf24, 0 0 60px rgba(251,191,36,0.6); transform: translate(-50%, -50%) scale(0); }}
.pulse {{ position: absolute; width: 96px; height: 96px; border-radius: 50%; border: 3px solid #38bdf8; transform: translate(-50%, -50%) scale(0.3); opacity: 0; }}
#pinA, #puA {{ left: 480px; top: 640px; }}
#pinB, #puB {{ left: 1440px; top: 470px; }}
.inset {{ position: absolute; width: 310px; height: 310px; border-radius: 50%; overflow: hidden; border: 4px solid #38bdf8; box-shadow: 0 28px 65px rgba(0,0,0,0.88), 0 0 38px rgba(56,189,248,0.45); opacity: 0; transform: scale(0.7); }}
.inset.dest {{ border-color: #fbbf24; box-shadow: 0 28px 65px rgba(0,0,0,0.88), 0 0 42px rgba(251,191,36,0.52); }}
.inset img {{ width: 100%; height: 100%; object-fit: cover; }}
#inA {{ left: 250px; top: 190px; }}
#inB {{ left: 1320px; top: 110px; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="world">
      <svg id="mapsvg" viewBox="0 0 1920 1080">
        <path class="coast" d="M180,520 Q320,420 520,470 T780,620 Q620,760 360,720 Z" />
        <path class="coast" d="M880,280 Q1140,210 1480,310 T1740,560 Q1520,690 1180,610 T910,430 Z" />
        <path class="coast" d="M1120,680 Q1340,650 1510,790 Q1380,930 1160,860 Z" />
      </svg>
    </div>
    <div class="pulse" id="puA"></div><div class="pulse" id="puB"></div>
    <div class="pin" id="pinA"></div><div class="pin" id="pinB"></div>
    <svg id="routesvg" viewBox="0 0 {w} {h}">
      <path id="arc" pathLength="1" d="M 480 640 Q 950 220 1440 470" />
    </svg>
    <div class="inset" id="inA"><img src="{imgs[0]}" /></div>
    <div class="inset dest" id="inB"><img src="{imgs[1]}" /></div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#world", {{ scale: 0.94, rotationZ: -8 }}, {{ scale: 1.08, rotationZ: -3, duration: DUR, ease: "sine.inOut" }}, 0);
      tl.to("#pinA", {{ scale: 1.0, duration: 0.35, ease: "back.out(2)" }}, 0.1);
      tl.to("#puA", {{ scale: 1.5, opacity: 0.85, duration: 0.6, ease: "power2.out" }}, 0.15);
      tl.to("#inA", {{ scale: 1.0, opacity: 1, y: -14, duration: 0.55, ease: "back.out(1.5)" }}, 0.25);
      tl.to("#arc", {{ strokeDashoffset: 0, duration: 1.35, ease: "power2.inOut" }}, 0.45);
      tl.to("#pinB", {{ scale: 1.0, duration: 0.35, ease: "back.out(2)" }}, 1.55);
      tl.to("#puB", {{ scale: 1.6, opacity: 0.9, duration: 0.65, ease: "power2.out" }}, 1.6);
      tl.to("#inB", {{ scale: 1.0, opacity: 1, y: -14, duration: 0.55, ease: "back.out(1.5)" }}, 1.7);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_split_versus_duel_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Visual 7: Diagonal glowing laser split-screen duel with cyan vs crimson-amber 3D panels."""
    imgs = _gather_visual_uris(cfg, 2)
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: #04070f; perspective: 1400px; }}
.half {{ position: absolute; inset: 0; overflow: hidden; }}
#leftHalf {{ clip-path: polygon(0 0, 56% 0, 44% 100%, 0 100%); background: radial-gradient(circle at 30% 50%, #0c2d48 0%, #040812 80%); }}
#rightHalf {{ clip-path: polygon(56% 0, 100% 0, 100% 100%, 44% 100%); background: radial-gradient(circle at 70% 50%, #3b1018 0%, #09050a 80%); }}
.pbox {{ position: absolute; width: 640px; height: 680px; top: 200px; border-radius: 26px; overflow: hidden; box-shadow: 0 36px 85px rgba(0,0,0,0.9); }}
.pbox img {{ width: 100%; height: 100%; object-fit: cover; }}
#boxL {{ left: 170px; border: 4px solid #38bdf8; box-shadow: 0 30px 80px rgba(0,0,0,0.88), 0 0 48px rgba(56,189,248,0.45); }}
#boxR {{ right: 170px; border: 4px solid #f59e0b; box-shadow: 0 30px 80px rgba(0,0,0,0.88), 0 0 48px rgba(239,68,68,0.45); }}
#slash {{ position: absolute; inset: 0; width: 100%; height: 100%; pointer-events: none; }}
#beamLine {{ stroke: #fbbf24; stroke-width: 8; stroke-dasharray: 1; stroke-dashoffset: 1; filter: drop-shadow(0 0 22px #fbbf24) drop-shadow(0 0 44px #ef4444); }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div class="half" id="leftHalf"><div class="pbox" id="boxL"><img src="{imgs[0]}" /></div></div>
    <div class="half" id="rightHalf"><div class="pbox" id="boxR"><img src="{imgs[1]}" /></div></div>
    <svg id="slash" viewBox="0 0 {w} {h}">
      <line id="beamLine" pathLength="1" x1="{int(w*0.56)}" y1="0" x2="{int(w*0.44)}" y2="{h}" />
    </svg>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#boxL", {{ x: -220, rotationY: 22, scale: 0.86, opacity: 0 }}, {{ x: 0, rotationY: 10, scale: 1.0, opacity: 1, duration: 0.75, ease: "power3.out" }}, 0.05);
      tl.fromTo("#boxR", {{ x: 220, rotationY: -22, scale: 0.86, opacity: 0 }}, {{ x: 0, rotationY: -10, scale: 1.0, opacity: 1, duration: 0.75, ease: "power3.out" }}, 0.15);
      tl.to("#beamLine", {{ strokeDashoffset: 0, duration: 0.45, ease: "power4.out" }}, 0.35);
      tl.to("#boxL", {{ scale: 1.05, y: -14, duration: DUR - 0.85, ease: "sine.inOut" }}, 0.8);
      tl.to("#boxR", {{ scale: 1.05, y: 14, duration: DUR - 0.85, ease: "sine.inOut" }}, 0.8);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_evidence_phone_waveform_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Visual 8: 3D floating glassmorphic smartphone with pulsing waveform & parallax media card."""
    imgs = _gather_visual_uris(cfg, 2)
    heights = [34, 62, 95, 48, 118, 84, 140, 66, 112, 152, 92, 58, 128, 146, 76, 108, 60, 124, 86, 44]
    bars_html = "".join(f'<span class="wbar" id="wb{i}" style="height:{bh}px"></span>' for i, bh in enumerate(heights))
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 48%, #10203b 0%, #050811 74%, #020409 100%); perspective: 1500px; display: flex; align-items: center; justify-content: center; }}
#phone {{ width: 470px; height: 860px; border-radius: 54px; background: linear-gradient(160deg, rgba(15,23,42,0.95), rgba(7,11,22,0.98)); border: 4px solid rgba(56,189,248,0.72); box-shadow: 0 50px 110px rgba(0,0,0,0.92), 0 0 55px rgba(56,189,248,0.28); transform-style: preserve-3d; position: relative; padding: 36px 28px; display: flex; flex-direction: column; justify-content: space-between; }}
#notch {{ width: 130px; height: 22px; border-radius: 12px; background: #020617; margin: 0 auto; border: 1px solid rgba(148,163,184,0.25); }}
#mediaCard {{ width: 520px; height: 340px; border-radius: 24px; overflow: hidden; border: 3px solid #fbbf24; box-shadow: 0 32px 70px rgba(0,0,0,0.85), 0 0 40px rgba(251,191,36,0.42); position: absolute; left: -25px; top: 150px; transform: translateZ(95px); }}
#mediaCard img {{ width: 100%; height: 100%; object-fit: cover; }}
#wave {{ display: flex; align-items: center; justify-content: center; gap: 9px; height: 180px; margin-top: 410px; padding: 20px; border-radius: 22px; background: rgba(15,23,42,0.78); border: 2px solid rgba(56,189,248,0.35); transform: translateZ(45px); }}
.wbar {{ width: 11px; border-radius: 6px; background: linear-gradient(180deg, #fbbf24, #38bdf8); box-shadow: 0 0 12px rgba(56,189,248,0.55); }}
#pip {{ position: absolute; right: -210px; bottom: 130px; width: 250px; height: 250px; border-radius: 28px; overflow: hidden; border: 3px solid #38bdf8; box-shadow: 0 28px 60px rgba(0,0,0,0.85); transform: translateZ(130px); }}
#pip img {{ width: 100%; height: 100%; object-fit: cover; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="phone">
      <div id="notch"></div>
      <div id="mediaCard"><img src="{imgs[0]}" /></div>
      <div id="wave">{bars_html}</div>
      <div id="pip"><img src="{imgs[1]}" /></div>
    </div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#phone", {{ rotationY: -34, rotationX: 16, scale: 0.82, opacity: 0 }}, {{ rotationY: 16, rotationX: 6, scale: 1.0, opacity: 1, duration: 0.85, ease: "power3.out" }}, 0);
      tl.to("#phone", {{ rotationY: -12, rotationX: 2, duration: DUR - 0.9, ease: "sine.inOut" }}, 0.85);
      tl.fromTo("#mediaCard", {{ z: 10, scale: 0.88, opacity: 0 }}, {{ z: 105, scale: 1.04, opacity: 1, duration: 0.7, ease: "back.out(1.6)" }}, 0.25);
      tl.fromTo("#pip", {{ x: 90, opacity: 0, scale: 0.75 }}, {{ x: 0, opacity: 1, scale: 1.0, duration: 0.65, ease: "back.out(1.5)" }}, 0.55);
      tl.fromTo(".wbar", {{ scaleY: 0.25 }}, {{ scaleY: 1.25, stagger: {{ each: 0.04, yoyo: true, repeat: 5 }}, duration: 0.32, ease: "sine.inOut" }}, 0.2);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_scale_impact_grid_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Visual 9: Vox-style 10x10 3D micro-cube grid lighting up to the exact spoken ratio."""
    raw_ratio = float(cfg.get("ratio", 0.78))
    lit_n = max(8, min(96, int(round(raw_ratio * 100))))
    cells_html = "".join(
        f'<div class="cube {"lit" if i < lit_n else "dim"}" id="cb{i}"></div>'
        for i in range(100)
    )
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 45%, #0e1e38 0%, #040812 76%, #010308 100%); perspective: 1400px; display: flex; align-items: center; justify-content: center; }}
#mat {{ display: grid; grid-template-columns: repeat(10, 88px); grid-template-rows: repeat(10, 62px); gap: 16px; padding: 42px; border-radius: 28px; background: rgba(10,18,34,0.72); border: 2px solid rgba(56,189,248,0.28); box-shadow: 0 45px 110px rgba(0,0,0,0.9); transform-style: preserve-3d; }}
.cube {{ border-radius: 12px; background: rgba(30,41,59,0.55); border: 2px solid rgba(71,85,105,0.4); }}
.cube.lit {{ background: linear-gradient(135deg, #38bdf8 0%, #fbbf24 100%); border-color: #fde68a; box-shadow: 0 0 22px rgba(56,189,248,0.65), 0 0 34px rgba(251,191,36,0.35); opacity: 0.18; transform: scale(0.72); }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="mat">{cells_html}</div>
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#mat", {{ rotationX: 34, rotationZ: -10, scale: 0.86, opacity: 0 }}, {{ rotationX: 20, rotationZ: 4, scale: 1.02, opacity: 1, duration: DUR, ease: "power2.out" }}, 0);
      tl.to(".cube.lit", {{ opacity: 1, scale: 1.0, stagger: 0.018, duration: 0.35, ease: "back.out(1.7)" }}, 0.2);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_threejs_globe_flight_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Three.js 1: 3D rotating Earth globe with glowing cyan wireframe, beacons & amber 3D arc."""
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 48%, #0a192f 0%, #030712 80%); }}
#gl {{ position: absolute; inset: 0; width: 100%; height: 100%; display: block; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <canvas id="gl" width="{w}" height="{h}"></canvas>
  </div>
  <script src="https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.min.js"></script>
  <script>
    (function () {{
      const DUR = {dur};
      const canvas = document.getElementById("gl");
      const renderer = new THREE.WebGLRenderer({{ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true }});
      renderer.setSize({w}, {h}, false);
      const scene3 = new THREE.Scene();
      const camera = new THREE.PerspectiveCamera(42, {w} / {h}, 0.1, 100);
      camera.position.set(0, 1.1, 4.6);

      const globeGrp = new THREE.Group();
      scene3.add(globeGrp);

      const sphereGeo = new THREE.SphereGeometry(1.55, 42, 30);
      const sphereMat = new THREE.MeshBasicMaterial({{ color: 0x071326 }});
      globeGrp.add(new THREE.Mesh(sphereGeo, sphereMat));

      const wireGeo = new THREE.WireframeGeometry(new THREE.SphereGeometry(1.56, 26, 18));
      const wireMat = new THREE.LineBasicMaterial({{ color: 0x38bdf8, transparent: true, opacity: 0.35 }});
      globeGrp.add(new THREE.LineSegments(wireGeo, wireMat));

      const rimGeo = new THREE.RingGeometry(1.62, 1.67, 64);
      const rimMat = new THREE.MeshBasicMaterial({{ color: 0x38bdf8, side: THREE.DoubleSide, transparent: true, opacity: 0.35 }});
      const rim = new THREE.Mesh(rimGeo, rimMat);
      scene3.add(rim);

      function llToVec(lat, lon, r) {{
        const phi = (90 - lat) * (Math.PI / 180);
        const theta = (lon + 180) * (Math.PI / 180);
        return new THREE.Vector3(-r * Math.sin(phi) * Math.cos(theta), r * Math.cos(phi), r * Math.sin(phi) * Math.sin(theta));
      }}
      const pA = llToVec(51.5, -0.1, 1.58);
      const pB = llToVec(13.08, 80.27, 1.58);
      const mid = pA.clone().add(pB).multiplyScalar(0.5).normalize().multiplyScalar(2.35);
      const curve = new THREE.QuadraticBezierCurve3(pA, mid, pB);
      const arcGeo = new THREE.TubeGeometry(curve, 48, 0.024, 8, false);
      const arcMat = new THREE.MeshBasicMaterial({{ color: 0xfbbf24 }});
      const arcMesh = new THREE.Mesh(arcGeo, arcMat);
      globeGrp.add(arcMesh);

      const bGeo = new THREE.SphereGeometry(0.06, 16, 16);
      const bMat = new THREE.MeshBasicMaterial({{ color: 0xfbbf24 }});
      const b1 = new THREE.Mesh(bGeo, bMat); b1.position.copy(pA); globeGrp.add(b1);
      const b2 = new THREE.Mesh(bGeo, bMat); b2.position.copy(pB); globeGrp.add(b2);

      const proxy = {{ p: 0 }};
      function renderFrame() {{
        const t = proxy.p;
        globeGrp.rotation.y = -0.85 + t * 1.15;
        globeGrp.rotation.x = 0.22 - t * 0.12;
        camera.position.z = 4.6 - t * 0.75;
        camera.lookAt(0, 0, 0);
        rim.lookAt(camera.position);
        arcGeo.setDrawRange(0, Math.max(12, Math.floor(Math.min(1, t * 1.35) * arcGeo.index.count)));
        renderer.render(scene3, camera);
      }}
      renderFrame();

      const tl = gsap.timeline({{ paused: true, onUpdate: renderFrame }});
      tl.to(proxy, {{ p: 1, duration: DUR, ease: "power1.inOut" }}, 0);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_threejs_city_flythrough_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Zero-Text Three.js 2: Low-angle 3D architectural city wireframe flythrough with glowing amber hero tower."""
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 35%, #0f2442 0%, #030712 78%); }}
#gl {{ position: absolute; inset: 0; width: 100%; height: 100%; display: block; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <canvas id="gl" width="{w}" height="{h}"></canvas>
  </div>
  <script src="https://cdn.jsdelivr.net/npm/three@0.160.0/build/three.min.js"></script>
  <script>
    (function () {{
      const DUR = {dur};
      const canvas = document.getElementById("gl");
      const renderer = new THREE.WebGLRenderer({{ canvas, antialias: true, alpha: true, preserveDrawingBuffer: true }});
      renderer.setSize({w}, {h}, false);
      const scene3 = new THREE.Scene();
      scene3.fog = new THREE.FogExp2(0x030712, 0.045);
      const camera = new THREE.PerspectiveCamera(48, {w} / {h}, 0.1, 100);

      const grid = new THREE.GridHelper(40, 40, 0x38bdf8, 0x1e293b);
      scene3.add(grid);

      const bodyMat = new THREE.MeshBasicMaterial({{ color: 0x0b162c, transparent: true, opacity: 0.85 }});
      const edgeMat = new THREE.LineBasicMaterial({{ color: 0x38bdf8, transparent: true, opacity: 0.68 }});
      const heroBodyMat = new THREE.MeshBasicMaterial({{ color: 0x451a03, transparent: true, opacity: 0.92 }});
      const heroEdgeMat = new THREE.LineBasicMaterial({{ color: 0xfbbf24 }});

      for (let gx = -4; gx <= 4; gx++) {{
        for (let gz = -4; gz <= 4; gz++) {{
          const isHero = (gx === 0 && gz === 0);
          const bh = isHero ? 6.2 : (1.2 + ((Math.abs(gx * 7 + gz * 13) % 7) * 0.55));
          const bw = isHero ? 1.55 : 1.15;
          const geo = new THREE.BoxGeometry(bw, bh, bw);
          const mesh = new THREE.Mesh(geo, isHero ? heroBodyMat : bodyMat);
          mesh.position.set(gx * 2.1, bh / 2, gz * 2.1);
          scene3.add(mesh);
          const edges = new THREE.LineSegments(new THREE.EdgesGeometry(geo), isHero ? heroEdgeMat : edgeMat);
          edges.position.copy(mesh.position);
          scene3.add(edges);
        }}
      }}

      const proxy = {{ p: 0 }};
      function renderFrame() {{
        const t = proxy.p;
        const ang = -0.85 + t * 1.25;
        const rad = 11.5 - t * 4.8;
        camera.position.set(Math.sin(ang) * rad, 5.8 - t * 2.2, Math.cos(ang) * rad);
        camera.lookAt(0, 2.4, 0);
        renderer.render(scene3, camera);
      }}
      renderFrame();

      const tl = gsap.timeline({{ paused: true, onUpdate: renderFrame }});
      tl.to(proxy, {{ p: 1, duration: DUR, ease: "power1.inOut" }}, 0);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _iso_node_labels(cfg: dict) -> list:
    """Return up to 3 clean script-synced node labels (empty strings omitted — zero filler text)."""
    raw = [x for x in (cfg.get("node_labels") or []) if str(x).strip()]
    return [html.escape(_lbl(x, 24).upper()) for x in raw[:3]]


def _build_anatomy_iso_system_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Anatomy-style isometric 3D glass server/processor pipeline with glowing circuit pulses & script-synced labels."""
    lbls = _iso_node_labels(cfg)
    p1 = f'<div class="npill" id="np1">{lbls[0]}</div>' if len(lbls) > 0 else ""
    p2 = f'<div class="npill gold" id="np2">{lbls[1]}</div>' if len(lbls) > 1 else ""
    p3 = f'<div class="npill" id="np3">{lbls[2]}</div>' if len(lbls) > 2 else ""
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 45%, #0c1d38 0%, #050914 74%, #02040a 100%); font-family: 'Inter', sans-serif; }}
#igrid {{ position: absolute; inset: -160px; background-image: linear-gradient(rgba(56,189,248,0.08) 1px, transparent 1px), linear-gradient(90deg, rgba(56,189,248,0.08) 1px, transparent 1px); background-size: 64px 64px; transform: perspective(1000px) rotateX(58deg) rotateZ(-45deg); opacity: 0.7; }}
#svgiso {{ position: absolute; inset: 0; width: 100%; height: 100%; }}
.pipe {{ fill: none; stroke: rgba(56,189,248,0.32); stroke-width: 10; stroke-linecap: round; }}
.pulse {{ fill: none; stroke: #fbbf24; stroke-width: 6; stroke-linecap: round; stroke-dasharray: 0.18 0.82; stroke-dashoffset: 1; filter: drop-shadow(0 0 12px #fbbf24); }}
.cube-top {{ fill: rgba(56,189,248,0.22); stroke: #38bdf8; stroke-width: 2.5; }}
.cube-left {{ fill: rgba(15,23,42,0.86); stroke: #38bdf8; stroke-width: 2; }}
.cube-right {{ fill: rgba(30,41,59,0.88); stroke: rgba(56,189,248,0.65); stroke-width: 2; }}
.core {{ fill: rgba(251,191,36,0.32); stroke: #fbbf24; stroke-width: 2.5; }}
.npill {{ position: absolute; padding: 12px 24px; border-radius: 999px; background: rgba(8,14,28,0.92); border: 2px solid #38bdf8; color: #f8fafc; font-size: 24px; font-weight: 800; letter-spacing: 0.06em; box-shadow: 0 14px 35px rgba(0,0,0,0.75); opacity: 0; transform: translate(-50%, 0); max-width: 340px; white-space: nowrap; overflow: hidden; }}
.npill.gold {{ border-color: #fbbf24; color: #fde68a; }}
#np1 {{ left: 460px; top: 690px; }}
#np2 {{ left: 960px; top: 360px; }}
#np3 {{ left: 1460px; top: 690px; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="igrid"></div>
    <svg id="svgiso" viewBox="0 0 {w} {h}">
      <path class="pipe" d="M 460 540 L 710 395 L 960 540 L 1210 395 L 1460 540" />
      <path class="pulse" id="pl1" pathLength="1" d="M 460 540 L 710 395 L 960 540 L 1210 395 L 1460 540" />
      <g id="n1" transform="translate(460,540)">
        <polygon class="cube-top" points="0,-110 120,-42 0,26 -120,-42" />
        <polygon class="cube-left" points="-120,-42 0,26 0,136 -120,68" />
        <polygon class="cube-right" points="120,-42 0,26 0,136 120,68" />
      </g>
      <g id="n2" transform="translate(960,540)">
        <polygon class="core" points="0,-135 145,-52 0,32 -145,-52" />
        <polygon class="cube-left" points="-145,-52 0,32 0,162 -145,78" />
        <polygon class="cube-right" points="145,-52 0,32 0,162 145,78" />
      </g>
      <g id="n3" transform="translate(1460,540)">
        <polygon class="cube-top" points="0,-110 120,-42 0,26 -120,-42" />
        <polygon class="cube-left" points="-120,-42 0,26 0,136 -120,68" />
        <polygon class="cube-right" points="120,-42 0,26 0,136 120,68" />
      </g>
    </svg>
    {p1}{p2}{p3}
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#n1", {{ y: -40, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.55, ease: "back.out(1.4)" }}, 0.05);
      tl.fromTo("#n2", {{ y: -50, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.6, ease: "back.out(1.4)" }}, 0.25);
      tl.fromTo("#n3", {{ y: -40, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.55, ease: "back.out(1.4)" }}, 0.45);
      tl.to("#pl1", {{ strokeDashoffset: -1.4, duration: DUR - 0.3, ease: "none" }}, 0.2);
      tl.to("#n2", {{ y: -14, duration: DUR - 0.9, ease: "sine.inOut", yoyo: true, repeat: 1 }}, 0.85);
      if (document.querySelector("#np1")) tl.to("#np1", {{ opacity: 1, y: -8, duration: 0.4 }}, 0.3);
      if (document.querySelector("#np2")) tl.to("#np2", {{ opacity: 1, y: -8, duration: 0.4 }}, 0.55);
      if (document.querySelector("#np3")) tl.to("#np3", {{ opacity: 1, y: -8, duration: 0.4 }}, 0.8);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_anatomy_iso_flow_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Anatomy-style isometric 3D economic/budget flow reservoir splitting glowing streams & script-synced labels."""
    lbls = _iso_node_labels(cfg)
    p1 = f'<div class="fpill gold" id="fp1">{lbls[0]}</div>' if len(lbls) > 0 else ""
    p2 = f'<div class="fpill" id="fp2">{lbls[1]}</div>' if len(lbls) > 1 else ""
    p3 = f'<div class="fpill green" id="fp3">{lbls[2]}</div>' if len(lbls) > 2 else ""
    scene = f"""<template>
  <style>
#scene-root {{ position: absolute; inset: 0; overflow: hidden; background: radial-gradient(circle at 50% 40%, #1a1f36 0%, #050812 75%, #020409 100%); font-family: 'Inter', sans-serif; }}
#igrid {{ position: absolute; inset: -160px; background-image: linear-gradient(rgba(251,191,36,0.07) 1px, transparent 1px), linear-gradient(90deg, rgba(251,191,36,0.07) 1px, transparent 1px); background-size: 68px 68px; transform: perspective(1000px) rotateX(58deg) rotateZ(-45deg); opacity: 0.65; }}
#svgflow {{ position: absolute; inset: 0; width: 100%; height: 100%; }}
.stream {{ fill: none; stroke: rgba(56,189,248,0.28); stroke-width: 12; stroke-linecap: round; }}
.fdot {{ fill: none; stroke: #38bdf8; stroke-width: 7; stroke-linecap: round; stroke-dasharray: 0.22 0.78; stroke-dashoffset: 1; filter: drop-shadow(0 0 12px #38bdf8); }}
.fdot.amb {{ stroke: #fbbf24; filter: drop-shadow(0 0 12px #fbbf24); }}
.vault-top {{ fill: rgba(251,191,36,0.28); stroke: #fbbf24; stroke-width: 3; }}
.vault-l {{ fill: rgba(30,27,18,0.88); stroke: #fbbf24; stroke-width: 2.2; }}
.vault-r {{ fill: rgba(45,38,22,0.88); stroke: rgba(251,191,36,0.7); stroke-width: 2.2; }}
.chamber-top {{ fill: rgba(56,189,248,0.22); stroke: #38bdf8; stroke-width: 2.5; }}
.chamber-l {{ fill: rgba(15,23,42,0.88); stroke: #38bdf8; stroke-width: 2; }}
.chamber-r {{ fill: rgba(30,41,59,0.88); stroke: rgba(56,189,248,0.65); stroke-width: 2; }}
.fpill {{ position: absolute; padding: 12px 24px; border-radius: 999px; background: rgba(8,14,28,0.92); border: 2px solid #38bdf8; color: #f8fafc; font-size: 24px; font-weight: 800; letter-spacing: 0.06em; box-shadow: 0 14px 35px rgba(0,0,0,0.75); opacity: 0; transform: translate(-50%, 0); max-width: 340px; white-space: nowrap; overflow: hidden; }}
.fpill.gold {{ border-color: #fbbf24; color: #fde68a; }}
.fpill.green {{ border-color: #34d399; color: #a7f3d0; }}
#fp1 {{ left: 960px; top: 145px; }}
#fp2 {{ left: 490px; top: 780px; }}
#fp3 {{ left: 1430px; top: 780px; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div id="igrid"></div>
    <svg id="svgflow" viewBox="0 0 {w} {h}">
      <path class="stream" d="M 960 400 L 720 510 L 490 620" />
      <path class="stream" d="M 960 400 L 1200 510 L 1430 620" />
      <path class="fdot amb" id="fd1" pathLength="1" d="M 960 400 L 720 510 L 490 620" />
      <path class="fdot" id="fd2" pathLength="1" d="M 960 400 L 1200 510 L 1430 620" />
      <g id="v0" transform="translate(960,340)">
        <polygon class="vault-top" points="0,-105 140,-28 0,48 -140,-28" />
        <polygon class="vault-l" points="-140,-28 0,48 0,168 -140,92" />
        <polygon class="vault-r" points="140,-28 0,48 0,168 140,92" />
      </g>
      <g id="v1" transform="translate(490,630)">
        <polygon class="chamber-top" points="0,-78 105,-22 0,34 -105,-22" />
        <polygon class="chamber-l" points="-105,-22 0,34 0,118 -105,62" />
        <polygon class="chamber-r" points="105,-22 0,34 0,118 105,62" />
      </g>
      <g id="v2" transform="translate(1430,630)">
        <polygon class="chamber-top" points="0,-78 105,-22 0,34 -105,-22" />
        <polygon class="chamber-l" points="-105,-22 0,34 0,118 -105,62" />
        <polygon class="chamber-r" points="105,-22 0,34 0,118 105,62" />
      </g>
    </svg>
    {p1}{p2}{p3}
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      tl.fromTo("#v0", {{ y: -45, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.55, ease: "back.out(1.4)" }}, 0.05);
      tl.fromTo("#v1", {{ y: 35, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.55, ease: "back.out(1.4)" }}, 0.3);
      tl.fromTo("#v2", {{ y: 35, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.55, ease: "back.out(1.4)" }}, 0.45);
      tl.to(["#fd1", "#fd2"], {{ strokeDashoffset: -1.4, duration: DUR - 0.3, ease: "none" }}, 0.2);
      if (document.querySelector("#fp1")) tl.to("#fp1", {{ opacity: 1, y: -6, duration: 0.4 }}, 0.25);
      if (document.querySelector("#fp2")) tl.to("#fp2", {{ opacity: 1, y: -6, duration: 0.4 }}, 0.55);
      if (document.querySelector("#fp3")) tl.to("#fp3", {{ opacity: 1, y: -6, duration: 0.4 }}, 0.75);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _find_ffmpeg_bin_dir(work_dir: str) -> str:
    bin_dir = os.path.join(work_dir, "_bin")
    os.makedirs(bin_dir, exist_ok=True)
    ff_dst = os.path.join(bin_dir, "ffmpeg.exe" if os.name == "nt" else "ffmpeg")
    fp_dst = os.path.join(bin_dir, "ffprobe.exe" if os.name == "nt" else "ffprobe")

    if not shutil.which("ffmpeg") and not os.path.exists(ff_dst):
        try:
            import imageio_ffmpeg
            shutil.copy2(imageio_ffmpeg.get_ffmpeg_exe(), ff_dst)
        except Exception:
            pass
    if not shutil.which("ffprobe") and not os.path.exists(fp_dst):
        for cand_dir in (HERE, os.path.join(HERE, "node_modules", "ffprobe-static")):
            if os.path.exists(os.path.join(HERE, "node_modules", "ffprobe-static")):
                try:
                    fp_src = subprocess.check_output(
                        'node -e "console.log(require(\'ffprobe-static\').path)"',
                        cwd=HERE, shell=True, text=True,
                    ).strip()
                    if fp_src and os.path.exists(fp_src):
                        shutil.copy2(fp_src, fp_dst)
                        break
                except Exception:
                    pass
    return bin_dir


# ---------------------------------------------------------------------------
# Sarhoon-style Tamil HTML/CSS/SVG + GSAP HyperFrames Cards (with Diagonal Wipe)
# ---------------------------------------------------------------------------

_TAMIL_CARD_SVGS = {
    "doc": '<svg viewBox="0 0 24 24"><path d="M14 2H6a2 2 0 0 0-2 2v16a2 2 0 0 0 2 2h12a2 2 0 0 0 2-2V8z"/><path d="M14 2v6h6"/><line x1="8" y1="13" x2="16" y2="13"/><line x1="8" y1="17" x2="13" y2="17"/></svg>',
    "user": '<svg viewBox="0 0 24 24"><circle cx="12" cy="8" r="4"/><path d="M5 20c0-4 3.1-7 7-7s7 3 7 7"/></svg>',
    "clock": '<svg viewBox="0 0 24 24"><circle cx="12" cy="12" r="9"/><polyline points="12 7 12 12 15 14"/></svg>',
    "truck": '<svg viewBox="0 0 24 24"><rect x="1" y="6" width="15" height="10" rx="2"/><path d="M16 10h4l3 3v3h-7z"/><circle cx="5.5" cy="18" r="2"/><circle cx="18.5" cy="18" r="2"/></svg>',
    "shield": '<svg viewBox="0 0 24 24"><path d="M12 3l7 3v5c0 5-3.5 8.5-7 10-3.5-1.5-7-5-7-10V6l7-3z"/></svg>',
    "pound": '<svg viewBox="0 0 24 24"><path d="M17 7a4 4 0 0 0-7-2.6C8.8 5.6 9 7.8 9 10v7H6m3 0h8M6 12h7"/></svg>',
    "check": '<svg viewBox="0 0 24 24"><polyline points="20 6 9 17 4 12"/></svg>',
}


def _sarhoon_base_css() -> str:
    return (
        "* { box-sizing: border-box; margin: 0; padding: 0; }\n"
        "#scene-root {\n"
        "  position: absolute; inset: 0; overflow: hidden;\n"
        "  background-color: #0E2238;\n"
        "  background-image:\n"
        "    radial-gradient(ellipse 60% 55% at 50% 52%, rgba(37, 99, 235, 0.25), transparent 75%),\n"
        "    linear-gradient(to right, rgba(255,255,255,0.09) 1px, transparent 1px),\n"
        "    linear-gradient(to bottom, rgba(255,255,255,0.09) 1px, transparent 1px);\n"
        "  background-size: 100% 100%, 40px 40px, 40px 40px;\n"
        "  font-family: 'Noto Sans Tamil', 'Noto Sans Tamil UI', 'Nirmala UI', sans-serif;\n"
        "  display: flex; flex-direction: column; align-items: center; justify-content: center;\n"
        "}\n"
        ".ott-badge { position: absolute; top: 44px; left: 64px; display: flex; align-items: center; gap: 14px; z-index: 10; }\n"
        ".ott-bar { width: 8px; height: 42px; background: #FACC15; border-radius: 4px; }\n"
        ".ott-txt { background: rgba(9,23,40,0.88); color: #fff; padding: 8px 20px; border-radius: 10px; font-size: 22px; font-weight: 700; border: 1px solid rgba(255,255,255,0.14); }\n"
        "#wipe-wrap { position: absolute; inset: 0; pointer-events: none; z-index: 50; overflow: hidden; }\n"
        ".wipe-band { position: absolute; top: -60px; bottom: -60px; width: 280px; transform: skewX(-18deg); }\n"
        ".wb0 { background: #FACC15; left: -1480px; }\n"
        ".wb1 { background: #0E2238; left: -1204px; }\n"
        ".wb2 { background: #FFF9E8; left: -928px; }\n"
        ".wb3 { background: #EF4444; left: -652px; }\n"
    )


def _sarhoon_wipe_html() -> str:
    return (
        '<div id="wipe-wrap">'
        '<div class="wipe-band wb0"></div>'
        '<div class="wipe-band wb1"></div>'
        '<div class="wipe-band wb2"></div>'
        '<div class="wipe-band wb3"></div>'
        '</div>'
    )


def _sarhoon_wipe_js() -> str:
    return (
        'tl.fromTo(".wipe-band", { x: 0 }, { x: 3850, duration: 0.42, ease: "power2.inOut" }, 0.0);\n'
        'tl.fromTo(".wipe-band", { x: 0 }, { x: 3850, duration: 0.42, ease: "power2.inOut" }, Math.max(0.5, DUR - 0.44));\n'
    )


def _build_tamil_comparison_cards_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Sarhoon-style 1-2 stacked cream comparison math cards with red/green pills & diagonal wipe."""
    title = html.escape(_lbl(cfg.get("title") or "ஒப்பீடு", 42))
    subtitle = html.escape(_lbl(cfg.get("subtitle") or "", 56))
    raw_cards = cfg.get("cards") if isinstance(cfg.get("cards"), list) and cfg.get("cards") else [cfg]
    cards_html = []
    for idx, c in enumerate(raw_cards[:2]):
        if not isinstance(c, dict):
            continue
        lb = html.escape(_lbl(c.get("left_badge") or "பழைய விதி", 22))
        lv = html.escape(_lbl(c.get("left_value") or "", 18))
        ls = html.escape(_lbl(c.get("left_sub") or "", 32))
        rb = html.escape(_lbl(c.get("right_badge") or "புதிய நிலை", 22))
        rv = html.escape(_lbl(c.get("right_value") or "", 18))
        rs = html.escape(_lbl(c.get("right_sub") or "", 32))
        dl = html.escape(_lbl(c.get("delta") or "மாற்றம்", 14))
        ds = html.escape(_lbl(c.get("delta_sub") or "", 16))
        cards_html.append(
            f'<div class="card" id="cc{idx}">'
            f'  <div class="side"><div class="pill red">{lb}</div><div class="val red">{lv}</div><div class="sub">{ls}</div></div>'
            f'  <div class="arrow">→</div>'
            f'  <div class="side"><div class="pill green">{rb}</div><div class="val green">{rv}</div><div class="sub">{rs}</div></div>'
            f'  <div class="delta">{dl}<span>{ds}</span></div>'
            f'</div>'
        )
    sub_el = f"<p>{subtitle}</p>" if subtitle else ""
    scene = f"""<template>
  <style>
{_sarhoon_base_css()}
    .hdr {{ text-align: center; margin-bottom: 42px; opacity: 0; }}
    .hdr h1 {{ font-size: 56px; font-weight: 800; color: #FFFFFF; }}
    .hdr p {{ font-size: 26px; font-weight: 600; color: #BAE6FD; margin-top: 10px; }}
    .stack {{ width: 1420px; display: flex; flex-direction: column; gap: 36px; }}
    .card {{ background: #FFF9E8; border-radius: 28px; padding: 36px 52px; box-shadow: 0 22px 48px rgba(0,0,0,0.38); display: flex; align-items: center; justify-content: space-between; border: 2px solid rgba(255,255,255,0.65); opacity: 0; }}
    .side {{ flex: 1; display: flex; flex-direction: column; gap: 16px; }}
    .pill {{ display: inline-block; width: fit-content; padding: 9px 26px; border-radius: 999px; font-size: 24px; font-weight: 800; color: #fff; }}
    .pill.red {{ background: #DC2626; }}
    .pill.green {{ background: #16A34A; }}
    .val {{ font-size: 66px; font-weight: 900; line-height: 1.05; }}
    .val.red {{ color: #B91C1C; }}
    .val.green {{ color: #15803D; }}
    .sub {{ font-size: 26px; font-weight: 700; color: #475569; }}
    .arrow {{ font-size: 64px; font-weight: 900; color: #64748B; padding: 0 42px; }}
    .delta {{ background: #0E2238; color: #FACC15; font-size: 32px; font-weight: 900; padding: 20px 36px; border-radius: 22px; text-align: center; min-width: 240px; box-shadow: 0 10px 24px rgba(0,0,0,0.28); }}
    .delta span {{ display: block; font-size: 20px; color: #CBD5E1; font-weight: 700; margin-top: 4px; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div class="ott-badge"><div class="ott-bar"></div><div class="ott-txt">THE ONE TECHIE TAMIL</div></div>
    <div class="hdr" id="hdr"><h1>{title}</h1>{sub_el}</div>
    <div class="stack">{''.join(cards_html)}</div>
    {_sarhoon_wipe_html()}
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      {_sarhoon_wipe_js()}
      tl.fromTo("#hdr", {{ y: -24, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.4, ease: "power2.out" }}, 0.28);
      document.querySelectorAll(".card").forEach((el, i) => {{
        tl.fromTo(el, {{ y: 36, opacity: 0, scale: 0.96 }}, {{ y: 0, opacity: 1, scale: 1, duration: 0.5, ease: "back.out(1.2)" }}, 0.48 + i * 0.95);
      }});
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_tamil_bar_compare_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Sarhoon-style coral-red vs green rising bar chart + giant yellow impact callout & diagonal wipe."""
    title = html.escape(_lbl(cfg.get("title") or "நேரடி ஒப்பீடு", 42))
    subtitle = html.escape(_lbl(cfg.get("subtitle") or "", 56))
    ll = html.escape(_lbl(cfg.get("left_label") or "முன்பு", 18))
    lv = html.escape(_lbl(cfg.get("left_value") or "", 14))
    rl = html.escape(_lbl(cfg.get("right_label") or "இப்போது", 18))
    rv = html.escape(_lbl(cfg.get("right_value") or "", 14))
    l_ratio = max(0.18, min(1.0, float(cfg.get("left_ratio", 0.92) or 0.92)))
    r_ratio = max(0.10, min(1.0, float(cfg.get("right_ratio", 0.20) or 0.20)))
    ib = html.escape(_lbl(cfg.get("impact_big") or rv or lv or "NEW", 12))
    isub = html.escape(_lbl(cfg.get("impact_sub") or "", 18))
    inote = html.escape(_lbl(cfg.get("impact_note") or "", 28))
    lh_px = int(420 * l_ratio)
    rh_px = int(420 * r_ratio)
    sub_el = f"<p>{subtitle}</p>" if subtitle else ""
    note_el = f'<div class="note">{inote}</div>' if inote else ""

    scene = f"""<template>
  <style>
{_sarhoon_base_css()}
    .hdr {{ text-align: center; margin-bottom: 48px; opacity: 0; }}
    .hdr h1 {{ font-size: 58px; font-weight: 800; color: #FFFFFF; }}
    .hdr p {{ font-size: 26px; font-weight: 600; color: #BAE6FD; margin-top: 10px; }}
    .main {{ display: flex; align-items: flex-end; gap: 140px; padding: 0 80px; }}
    .chart {{ display: flex; align-items: flex-end; gap: 110px; border-bottom: 6px solid rgba(255,255,255,0.88); padding: 0 60px; height: 500px; }}
    .col {{ display: flex; flex-direction: column; align-items: center; justify-content: flex-end; height: 100%; position: relative; }}
    .bar-val {{ font-size: 52px; font-weight: 900; color: #fff; margin-bottom: 16px; opacity: 0; }}
    .bar-val.sm {{ color: #CBD5E1; font-size: 44px; }}
    .bar {{ width: 220px; border-radius: 20px 20px 0 0; box-shadow: 0 18px 40px rgba(0,0,0,0.35); transform-origin: bottom center; }}
    .bar.red {{ height: {lh_px}px; background: linear-gradient(180deg, #F87171, #DC2626); }}
    .bar.green {{ height: {rh_px}px; background: linear-gradient(180deg, #4ADE80, #16A34A); }}
    .lbl {{ position: absolute; bottom: -66px; font-size: 36px; font-weight: 800; color: #F8FAFC; white-space: nowrap; }}
    .impact {{ background: rgba(9, 23, 40, 0.78); border: 3px solid rgba(250, 204, 21, 0.70); border-radius: 32px; padding: 50px 70px; text-align: center; box-shadow: 0 24px 54px rgba(0,0,0,0.42); margin-bottom: 56px; opacity: 0; }}
    .impact .big {{ font-size: 136px; font-weight: 900; color: #FACC15; line-height: 0.95; }}
    .impact .unit {{ font-size: 52px; font-weight: 800; color: #FACC15; margin-top: 8px; }}
    .impact .note {{ font-size: 28px; font-weight: 700; color: #E2E8F0; margin-top: 18px; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div class="ott-badge"><div class="ott-bar"></div><div class="ott-txt">THE ONE TECHIE TAMIL</div></div>
    <div class="hdr" id="hdr"><h1>{title}</h1>{sub_el}</div>
    <div class="main">
      <div class="chart">
        <div class="col"><div class="bar-val" id="bv0">{lv}</div><div class="bar red" id="br0"></div><div class="lbl">{ll}</div></div>
        <div class="col"><div class="bar-val sm" id="bv1">{rv}</div><div class="bar green" id="br1"></div><div class="lbl">{rl}</div></div>
      </div>
      <div class="impact" id="imp"><div class="big">{ib}</div><div class="unit">{isub}</div>{note_el}</div>
    </div>
    {_sarhoon_wipe_html()}
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      {_sarhoon_wipe_js()}
      tl.fromTo("#hdr", {{ y: -22, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.4, ease: "power2.out" }}, 0.28);
      tl.fromTo("#br0", {{ scaleY: 0 }}, {{ scaleY: 1, duration: 0.75, ease: "power3.out" }}, 0.42);
      tl.fromTo("#br1", {{ scaleY: 0 }}, {{ scaleY: 1, duration: 0.55, ease: "power3.out" }}, 0.72);
      tl.fromTo("#bv0", {{ y: 14, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.35 }}, 1.05);
      tl.fromTo("#bv1", {{ y: 14, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.35 }}, 1.18);
      tl.fromTo("#imp", {{ scale: 0.72, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.5, ease: "back.out(1.6)" }}, 1.35);
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_tamil_checklist_pills_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Sarhoon-style compact 3-4 item cream checklist with yellow SVG icon square & coral-red '+'."""
    title = html.escape(_lbl(cfg.get("title") or "முக்கியப் புள்ளிகள்", 40))
    subtitle = html.escape(_lbl(cfg.get("subtitle") or "", 52))
    raw_items = [x for x in (cfg.get("items") or []) if str(x).strip()][:4]
    icon_cycle = ("doc", "user", "clock", "truck")
    pills_html = []
    for idx, item in enumerate(raw_items):
        if isinstance(item, dict):
            ik = str(item.get("icon") or icon_cycle[idx % len(icon_cycle)]).lower()
            lbl_s = html.escape(_lbl(item.get("text") or item.get("label") or "", 30))
        else:
            ik = icon_cycle[idx % len(icon_cycle)]
            lbl_s = html.escape(_lbl(str(item), 30))
        svg = _TAMIL_CARD_SVGS.get(ik, _TAMIL_CARD_SVGS["check"])
        pills_html.append(
            f'<div class="pill" id="cp{idx}">'
            f'  <div class="icon-box">{svg}</div>'
            f'  <div class="txt">{lbl_s}</div>'
            f'  <div class="plus">+</div>'
            f'</div>'
        )
    sub_el = f"<p>{subtitle}</p>" if subtitle else ""
    step_s = max(0.35, min(0.65, (dur - 1.4) / max(1, len(pills_html))))

    scene = f"""<template>
  <style>
{_sarhoon_base_css()}
    .hdr {{ text-align: center; margin-bottom: 48px; opacity: 0; }}
    .hdr h1 {{ font-size: 58px; font-weight: 800; color: #FACC15; }}
    .hdr p {{ font-size: 26px; font-weight: 600; color: #BAE6FD; margin-top: 10px; }}
    .list {{ width: 1220px; display: flex; flex-direction: column; gap: 28px; }}
    .pill {{ display: flex; align-items: center; background: #FFF9E8; border-radius: 26px; overflow: hidden; height: 130px; box-shadow: 0 18px 42px rgba(0,0,0,0.36); opacity: 0; }}
    .icon-box {{ width: 138px; height: 100%; background: #FACC15; display: flex; align-items: center; justify-content: center; flex-shrink: 0; }}
    .icon-box svg {{ width: 58px; height: 58px; stroke: #0E2238; fill: none; stroke-width: 2.6; stroke-linecap: round; stroke-linejoin: round; }}
    .txt {{ flex: 1; padding: 0 42px; font-size: 44px; font-weight: 800; color: #0F172A; }}
    .plus {{ width: 110px; text-align: center; font-size: 58px; font-weight: 900; color: #EF4444; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div class="ott-badge"><div class="ott-bar"></div><div class="ott-txt">THE ONE TECHIE TAMIL</div></div>
    <div class="hdr" id="hdr"><h1>{title}</h1>{sub_el}</div>
    <div class="list">{''.join(pills_html)}</div>
    {_sarhoon_wipe_html()}
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      {_sarhoon_wipe_js()}
      tl.fromTo("#hdr", {{ y: -22, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.38, ease: "power2.out" }}, 0.28);
      document.querySelectorAll(".pill").forEach((el, i) => {{
        tl.fromTo(el, {{ x: -55, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.42, ease: "power3.out" }}, 0.48 + i * {step_s:.2f});
      }});
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def _build_tamil_document_stamp_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Sarhoon-style official cream document card with non-overlapping tilted yellow stamp & diagonal wipe."""
    title = html.escape(_lbl(cfg.get("title") or "அதிகாரப்பூர்வ அறிவிப்பு", 42))
    subtitle = html.escape(_lbl(cfg.get("subtitle") or "", 52))
    doc_header = html.escape(_lbl(cfg.get("doc_header") or title, 48))
    doc_code = html.escape(_lbl(cfg.get("doc_code") or "OFFICIAL NOTICE", 20))
    stamp = html.escape(_lbl(cfg.get("stamp") or "முக்கியம்!", 16))
    rows_html = []
    for idx, f in enumerate((cfg.get("fields") or [])[:4]):
        if not isinstance(f, dict):
            continue
        k = html.escape(_lbl(f.get("label") or "", 26))
        v = html.escape(_lbl(f.get("value") or "", 36))
        rows_html.append(f'<div class="row" id="dr{idx}"><div class="k">{k}</div><div class="v">{v}</div></div>')
    sub_el = f"<p>{subtitle}</p>" if subtitle else ""
    step_s = max(0.32, min(0.55, (dur - 1.8) / max(1, len(rows_html))))
    stamp_at = max(1.1, min(dur - 1.2, 0.52 + len(rows_html) * step_s + 0.25))

    scene = f"""<template>
  <style>
{_sarhoon_base_css()}
    .hdr {{ text-align: center; margin-bottom: 34px; opacity: 0; }}
    .hdr h1 {{ font-size: 56px; font-weight: 800; color: #FFFFFF; }}
    .hdr p {{ font-size: 25px; font-weight: 600; color: #BAE6FD; margin-top: 8px; }}
    .doc {{ position: relative; width: 1280px; background: #FAF6EB; border-radius: 26px; box-shadow: 0 28px 60px rgba(0,0,0,0.46); overflow: hidden; }}
    .doc-top {{ background: #1E3A5F; color: #fff; padding: 28px 54px; font-size: 32px; font-weight: 800; display: flex; justify-content: space-between; align-items: center; }}
    .doc-top span {{ font-size: 22px; color: #FACC15; }}
    .doc-body {{ padding: 34px 58px 46px; }}
    .row {{ border-bottom: 2px solid #CBD5E1; padding: 22px 430px 22px 0; opacity: 0; }}
    .row:last-child {{ border-bottom: none; }}
    .k {{ font-size: 24px; font-weight: 700; color: #64748B; margin-bottom: 8px; }}
    .v {{ font-size: 38px; font-weight: 800; color: #0F172A; }}
    .stamp {{ position: absolute; right: 52px; bottom: 44px; transform: rotate(-10deg); background: #FACC15; color: #0E2238; font-size: 50px; font-weight: 900; padding: 24px 42px; border-radius: 22px; border: 8px solid #0E2238; outline: 4px solid rgba(185, 28, 28, 0.85); outline-offset: -16px; box-shadow: 0 18px 34px rgba(0,0,0,0.34); opacity: 0; }}
  </style>
  <div id="scene-root" data-composition-id="scene" data-width="{w}" data-height="{h}" data-layout-allow-overflow>
    <div class="ott-badge"><div class="ott-bar"></div><div class="ott-txt">THE ONE TECHIE TAMIL</div></div>
    <div class="hdr" id="hdr"><h1>{title}</h1>{sub_el}</div>
    <div class="doc" id="doc">
      <div class="doc-top"><div>{doc_header}</div><span>{doc_code}</span></div>
      <div class="doc-body">{''.join(rows_html)}</div>
      <div class="stamp" id="st">{stamp}</div>
    </div>
    {_sarhoon_wipe_html()}
  </div>
  <script>
    (function () {{
      const DUR = {dur};
      const tl = gsap.timeline({{ paused: true }});
      {_sarhoon_wipe_js()}
      tl.fromTo("#hdr", {{ y: -22, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.38, ease: "power2.out" }}, 0.28);
      tl.fromTo("#doc", {{ y: 30, opacity: 0 }}, {{ y: 0, opacity: 1, duration: 0.42, ease: "power2.out" }}, 0.34);
      document.querySelectorAll(".row").forEach((el, i) => {{
        tl.fromTo(el, {{ x: -24, opacity: 0 }}, {{ x: 0, opacity: 1, duration: 0.38, ease: "power2.out" }}, 0.56 + i * {step_s:.2f});
      }});
      tl.fromTo("#st", {{ scale: 1.8, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.42, ease: "back.out(1.5)" }}, {stamp_at:.2f});
      tl.set({{}}, {{}}, DUR - 0.001);
      window.__timelines = window.__timelines || {{}};
      window.__timelines["scene"] = tl;
    }})();
  </script>
</template>"""
    return _wrap_index_html(dur, w, h), scene


def render_hyperframes_clip(
    style: str,
    cfg: dict,
    out_mp4: str,
    duration: float = 5.0,
    width: int = 1920,
    height: int = 1080,
) -> bool:
    """Render a HyperFrames HTML+GSAP motion-graphic MP4 clip; returns True on success, False if unavailable."""
    if not shutil.which("node"):
        return False
    dur = max(3.5, min(9.0, float(duration)))
    work_dir = tempfile.mkdtemp(prefix="hf_clip_")
    try:
        os.makedirs(os.path.join(work_dir, "compositions"), exist_ok=True)
        os.makedirs(os.path.join(work_dir, "assets"), exist_ok=True)
        with open(os.path.join(work_dir, "hyperframes.json"), "w", encoding="utf-8") as f:
            json.dump({"paths": {"blocks": "compositions", "components": "compositions/components", "assets": "assets"}}, f)

        if style == "tamil_comparison_cards":
            index_html, scene_html = _build_tamil_comparison_cards_html(cfg, dur, width, height)
        elif style == "tamil_bar_compare":
            index_html, scene_html = _build_tamil_bar_compare_html(cfg, dur, width, height)
        elif style == "tamil_checklist_pills":
            index_html, scene_html = _build_tamil_checklist_pills_html(cfg, dur, width, height)
        elif style == "tamil_document_stamp":
            index_html, scene_html = _build_tamil_document_stamp_html(cfg, dur, width, height)
        elif style == "visual_orbit_3d":
            index_html, scene_html = _build_visual_orbit_3d_html(cfg, dur, width, height)
        elif style == "visual_filmstrip_3d":
            index_html, scene_html = _build_visual_filmstrip_3d_html(cfg, dur, width, height)
        elif style == "visual_red_string_board":
            index_html, scene_html = _build_visual_red_string_board_html(cfg, dur, width, height)
        elif style == "visual_radar_network":
            index_html, scene_html = _build_visual_radar_network_html(cfg, dur, width, height)
        elif style == "visual_magnify_sweep":
            index_html, scene_html = _build_visual_magnify_sweep_html(cfg, dur, width, height)
        elif style == "map_flight_route":
            index_html, scene_html = _build_map_flight_route_html(cfg, dur, width, height)
        elif style == "split_versus_duel":
            index_html, scene_html = _build_split_versus_duel_html(cfg, dur, width, height)
        elif style == "evidence_phone_waveform":
            index_html, scene_html = _build_evidence_phone_waveform_html(cfg, dur, width, height)
        elif style == "scale_impact_grid":
            index_html, scene_html = _build_scale_impact_grid_html(cfg, dur, width, height)
        elif style == "threejs_globe_flight":
            index_html, scene_html = _build_threejs_globe_flight_html(cfg, dur, width, height)
        elif style == "threejs_city_flythrough":
            index_html, scene_html = _build_threejs_city_flythrough_html(cfg, dur, width, height)
        elif style == "anatomy_iso_system":
            index_html, scene_html = _build_anatomy_iso_system_html(cfg, dur, width, height)
        elif style == "anatomy_iso_flow":
            index_html, scene_html = _build_anatomy_iso_flow_html(cfg, dur, width, height)
        elif style == "kinetic_compare":
            index_html, scene_html = _build_kinetic_compare_html(cfg, dur, width, height)
        elif style == "headline_slam":
            index_html, scene_html = _build_headline_slam_html(cfg, dur, width, height)
        elif style == "timeline_steps":
            index_html, scene_html = _build_timeline_steps_html(cfg, dur, width, height)
        elif style == "alert_scanner":
            index_html, scene_html = _build_alert_scanner_html(cfg, dur, width, height)
        elif style == "news_clipping_zoom":
            index_html, scene_html = _build_news_clipping_zoom_html(cfg, dur, width, height)
        elif style == "live_chart_3d":
            index_html, scene_html = _build_live_chart_3d_html(cfg, dur, width, height)
        elif style == "myth_vs_fact_split":
            index_html, scene_html = _build_myth_vs_fact_split_html(cfg, dur, width, height)
        elif style == "person_spotlight":
            index_html, scene_html = _build_person_spotlight_html(cfg, dur, width, height)
        elif style == "countdown_checklist":
            index_html, scene_html = _build_countdown_checklist_html(cfg, dur, width, height)
        else:
            with open(os.path.join(work_dir, "assets", "cork.svg"), "w", encoding="utf-8") as f:
                f.write(_svg_cork())
            with open(os.path.join(work_dir, "assets", "paper.svg"), "w", encoding="utf-8") as f:
                f.write(_svg_paper())
            with open(os.path.join(work_dir, "assets", "photo-a.svg"), "w", encoding="utf-8") as f:
                f.write(_svg_photo_placeholder("#334155", "#0f172a", str(cfg.get("pola_a_label") or "EVIDENCE")))
            with open(os.path.join(work_dir, "assets", "photo-b.svg"), "w", encoding="utf-8") as f:
                f.write(_svg_photo_placeholder("#475569", "#1e293b", str(cfg.get("pola_b_label") or "KEY FIGURE")))
            index_html, scene_html = _build_detective_board_html(cfg, dur, width, height)

        with open(os.path.join(work_dir, "index.html"), "w", encoding="utf-8") as f:
            f.write(index_html)
        with open(os.path.join(work_dir, "compositions", "scene.html"), "w", encoding="utf-8") as f:
            f.write(_inject_fit_script(scene_html))

        env = os.environ.copy()
        bin_dir = _find_ffmpeg_bin_dir(work_dir)
        env["PATH"] = bin_dir + os.pathsep + env.get("PATH", "")
        env["PUPPETEER_EXECUTABLE_PATH"] = env.get("PUPPETEER_EXECUTABLE_PATH", "")
        env["PRODUCER_LOW_MEMORY_MODE"] = "true"

        local_hf = os.path.join(HERE, "node_modules", ".bin", "hyperframes.cmd" if os.name == "nt" else "hyperframes")
        if os.path.exists(local_hf):
            cmd = [local_hf, "render", "--format", "mp4", "--fps", "30", "--output", os.path.abspath(out_mp4)]
            res = subprocess.run(cmd, cwd=work_dir, env=env, capture_output=True, text=True, timeout=240)
        else:
            cmd = f'npx --yes hyperframes@0.9.104 render --format mp4 --fps 30 --output "{os.path.abspath(out_mp4)}"'
            res = subprocess.run(cmd, cwd=work_dir, env=env, shell=True, capture_output=True, text=True, timeout=240)

        if res.returncode != 0:
            print(f"Note: HyperFrames exit={res.returncode}: {(res.stderr or res.stdout)[-400:]}")
        return res.returncode == 0 and os.path.exists(out_mp4) and os.path.getsize(out_mp4) > 10000
    except Exception as e:
        print(f"Note: HyperFrames render skipped ({e})")
        return False
    finally:
        shutil.rmtree(work_dir, ignore_errors=True)

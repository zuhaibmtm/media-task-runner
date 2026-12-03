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
    lbl = html.escape(label[:22])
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
    title = html.escape(str(cfg.get("title") or "INVESTIGATION FILE")[:32].upper())
    raw_lines = [str(x).strip() for x in (cfg.get("lines") or []) if str(x).strip()][:5]
    if not raw_lines:
        raw_lines = ["STATUS: VERIFIED UPDATE", "SOURCE: OFFICIAL DATA"]
    sticky_txt = html.escape(str(cfg.get("sticky") or "KEY FACT")[:18].upper())
    pola_a_lbl = html.escape(str(cfg.get("pola_a_label") or "EVIDENCE A")[:22].upper())
    pola_b_lbl = html.escape(str(cfg.get("pola_b_label") or "KEY FIGURE")[:22].upper())
    portrait_uri = _img_to_data_uri(cfg.get("portrait_path", ""))

    k = dur / 4.0
    cam_keys = [
        {"t": 0.0, "cx": 700, "cy": 520, "s": 0.72, "rx": 28, "rz": -6},
        {"t": round(1.1 * k, 3), "cx": 410, "cy": 430, "s": 1.38, "rx": 20, "rz": -2, "ease": "power2.inOut"},
        {"t": round(2.7 * k, 3), "cx": 1000, "cy": 580, "s": 1.48, "rx": 18, "rz": 2, "ease": "sine.inOut"},
        {"t": round(dur, 3), "cx": 700, "cy": 520, "s": 0.86, "rx": 25, "rz": -4, "ease": "power2.inOut"},
    ]
    lines_html = "\n".join(f'          <div class="ln">{html.escape(ln[:34])}</div>' for ln in raw_lines)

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


def _build_headline_slam_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    """Style 3: Kinetic typography stat slam + sweeping highlight bar + portrait slide-in."""
    stat = html.escape(str(cfg.get("sticky") or cfg.get("title") or "KEY UPDATE")[:22].upper())
    sub = html.escape(str(cfg.get("after_label") or cfg.get("title") or "VERIFIED DATA")[:36].upper())
    lines = [html.escape(str(x)[:42]) for x in (cfg.get("lines") or []) if str(x).strip()][:2]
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
    headline = html.escape(str(cfg.get("title") or "KEY STEPS")[:32].upper())
    raw_lines = [str(x).strip() for x in (cfg.get("lines") or []) if str(x).strip()][:3]
    while len(raw_lines) < 3:
        raw_lines.append(["VERIFY DETAILS", "CHECK ELIGIBILITY", "ACT EARLY"][len(raw_lines)])
    cards_html = "\n".join(
        f'<div class="node" id="n{i}"><div class="num">0{i+1}</div><div class="txt">{html.escape(ln[:34].upper())}</div></div>'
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
    badge = html.escape(str(cfg.get("before_label") or "CRITICAL ALERT")[:24].upper())
    headline = html.escape(str(cfg.get("sticky") or cfg.get("title") or "VERIFY SOURCE")[:32].upper())
    sub = html.escape(str(cfg.get("after_label") or "OFFICIAL RECORD")[:36].upper())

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


def _build_kinetic_compare_html(cfg: dict, dur: float, w: int = 1920, h: int = 1080) -> tuple:
    headline = html.escape(str(cfg.get("title") or "KEY COMPARISON")[:34].upper())
    before_lbl = html.escape(str(cfg.get("before_label") or "PREVIOUS RULE")[:28].upper())
    after_lbl = html.escape(str(cfg.get("after_label") or "NEW REALITY")[:28].upper())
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
            <div class="tag" style="color:#38bdf8">BEFORE • BASELINE</div>
            <div class="val">{before_lbl}</div>
            <div class="track"><div class="fill" id="f1" style="background:#38bdf8"></div></div>
          </div>
          <div class="card" id="c2" style="border-color:{accent}">
            <div class="tag" style="color:{accent}">AFTER • NEW REALITY</div>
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
    stat = html.escape(str(cfg.get("sticky") or cfg.get("title") or "KEY UPDATE")[:22].upper())
    sub = html.escape(str(cfg.get("after_label") or cfg.get("title") or "VERIFIED DATA")[:36].upper())
    lines = [html.escape(str(x)[:42]) for x in (cfg.get("lines") or []) if str(x).strip()][:2]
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
    headline = html.escape(str(cfg.get("title") or "KEY STEPS")[:32].upper())
    raw_lines = [str(x).strip() for x in (cfg.get("lines") or []) if str(x).strip()][:3]
    while len(raw_lines) < 3:
        raw_lines.append(["VERIFY DETAILS", "CHECK ELIGIBILITY", "ACT EARLY"][len(raw_lines)])
    cards_html = "\n".join(
        f'<div class="node" id="n{i}"><div class="num">0{i+1}</div><div class="txt">{html.escape(ln[:34].upper())}</div></div>'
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
    badge = html.escape(str(cfg.get("before_label") or "CRITICAL ALERT")[:24].upper())
    headline = html.escape(str(cfg.get("sticky") or cfg.get("title") or "VERIFY SOURCE")[:32].upper())
    sub = html.escape(str(cfg.get("after_label") or "OFFICIAL RECORD")[:36].upper())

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
    dur = max(3.5, min(8.0, float(duration)))
    work_dir = tempfile.mkdtemp(prefix="hf_clip_")
    try:
        os.makedirs(os.path.join(work_dir, "compositions"), exist_ok=True)
        os.makedirs(os.path.join(work_dir, "assets"), exist_ok=True)
        with open(os.path.join(work_dir, "hyperframes.json"), "w", encoding="utf-8") as f:
            json.dump({"paths": {"blocks": "compositions", "components": "compositions/components", "assets": "assets"}}, f)

        if style == "kinetic_compare":
            index_html, scene_html = _build_kinetic_compare_html(cfg, dur, width, height)
        elif style == "headline_slam":
            index_html, scene_html = _build_headline_slam_html(cfg, dur, width, height)
        elif style == "timeline_steps":
            index_html, scene_html = _build_timeline_steps_html(cfg, dur, width, height)
        elif style == "alert_scanner":
            index_html, scene_html = _build_alert_scanner_html(cfg, dur, width, height)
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
            f.write(scene_html)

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

#!/usr/bin/env python3
"""infographic_canvas.py - Fast pure-RGB Rimaz-style motion infographic engine (1920x1080).

Renders 5 broadcast-grade motion graphic screens at >25 fps on standard CPU runners:
1. Editorial Disclaimer Card (0:00 - 0:02.5)
2. Official Briefing Dossier Card with live yellow highlighter sweep
3. Full-Widescreen Animated Data Dashboard (3 counting stat cards + 3-node flow + split bar + 5-point neon timeline)
4. 2-Column Comparison Board (Before vs. After / Affected vs. Safe)
5. 4-Point Key Takeaways / Action Checklist Summary Grid

Note: All dynamic Tamil script subtitles are rendered strictly via native FFmpeg HarfBuzz ASS.
Canvas labels use crisp Latin/numeric typography with automatic text truncation & fit guards.
"""
import functools
import math
import os
import re
import textwrap
from PIL import Image, ImageDraw, ImageFilter, ImageFont

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.dirname(HERE)


@functools.lru_cache(maxsize=64)
def load_canvas_font(size: int, bold: bool = True):
    """Cross-platform clean UI font loader (Windows + Ubuntu GitHub Actions)."""
    candidates = [
        r"C:\Windows\Fonts\segoeuib.ttf" if bold else r"C:\Windows\Fonts\segoeui.ttf",
        r"C:\Windows\Fonts\arialbd.ttf" if bold else r"C:\Windows\Fonts\arial.ttf",
        "/usr/share/fonts/truetype/noto/NotoSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/noto/NotoSans-Regular.ttf",
        "/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf" if bold else "/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf",
        os.path.join(HERE, "assets", "fonts", "NirmalaB.ttf"),
    ]
    for p in candidates:
        if os.path.exists(p):
            try:
                return ImageFont.truetype(p, size)
            except Exception:
                continue
    return ImageFont.load_default()


def blend_col(fg: tuple, bg: tuple, alpha_0_1: float) -> tuple:
    a = max(0.0, min(1.0, float(alpha_0_1)))
    return (
        int(fg[0] * a + bg[0] * (1.0 - a)),
        int(fg[1] * a + bg[1] * (1.0 - a)),
        int(fg[2] * a + bg[2] * (1.0 - a)),
    )


def _strip_non_ascii_clean(txt: str, max_len: int = 80) -> str:
    """Keep clean printable ASCII + common currency/punctuation so Latin UI fonts never render boxes."""
    if not txt:
        return ""
    cleaned = re.sub(r"[^\x20-\x7E£€₹•–—‘’“”%]", " ", str(txt))
    cleaned = " ".join(cleaned.split()).strip()
    if len(cleaned) > max_len:
        cleaned = cleaned[: max_len - 1].rstrip() + "…"
    return cleaned


def _fit_text(draw: ImageDraw.ImageDraw, txt: str, max_px: int, start_size: int, min_size: int = 16, bold: bool = True):
    for sz in range(start_size, min_size - 1, -2):
        f = load_canvas_font(sz, bold=bold)
        w = draw.textbbox((0, 0), txt, font=f)[2]
        if w <= max_px:
            return f, txt
    f = load_canvas_font(min_size, bold=bold)
    while len(txt) > 6 and draw.textbbox((0, 0), txt + "…", font=f)[2] > max_px:
        txt = txt[:-2].rstrip()
    return f, (txt + "…" if txt else "")


def _animate_stat_str(raw_val: str, progress: float) -> str:
    """Smoothly count up leading/embedded numbers (e.g. '89' -> '00..89', '68%' -> '0%..68%', '£1200' -> '£0..£1200')."""
    s = _strip_non_ascii_clean(raw_val, 10) or "01"
    m = re.match(r"^([£$€₹+]?)(\d{1,4})([%KMB+xX]?)$", s.replace(",", ""))
    if not m:
        return s[:6]
    pre, digits, suf = m.group(1), m.group(2), m.group(3)
    target = int(digits)
    p = max(0.0, min(1.0, progress))
    cur = int(round(target * (1.0 - (1.0 - p) ** 2)))
    if target == 1 and p > 0.1:
        cur = 1
    if len(digits) == 2 and not pre and not suf and target < 100:
        return f"{cur:02d}"
    return f"{pre}{cur}{suf}"


def ken_burns_rgb(img: Image.Image, progress: float, w: int = 1920, h: int = 1080, z0: float = 1.01, z1: float = 1.08, pan_x: float = 0.02) -> Image.Image:
    p = max(0.0, min(1.0, float(progress)))
    ease = p * p * (3.0 - 2.0 * p)
    z = z0 + (z1 - z0) * ease
    cw = w / z
    ch = h / z
    cx = (w * 0.5) + pan_x * (ease - 0.5) * w
    cy = h * 0.5
    x0 = max(0.0, min(w - cw, cx - cw * 0.5))
    y0 = max(0.0, min(h - ch, cy - ch * 0.5))
    return img.transform((w, h), Image.EXTENT, (x0, y0, x0 + cw, y0 + ch), Image.BILINEAR)


# ---------------------------------------------------------------------------
# 1. Editorial Disclaimer Card (0.0 - 2.5s)
# ---------------------------------------------------------------------------
def render_disclaimer_frame(t: float, w: int = 1920, h: int = 1080) -> Image.Image:
    im = Image.new("RGB", (w, h), (8, 12, 18))
    d = ImageDraw.Draw(im)
    d.rounded_rectangle([210, 230, w - 210, h - 230], radius=22, fill=(14, 20, 30), outline=(210, 38, 38), width=3)
    f_hdr = load_canvas_font(48, bold=True)
    f_bdy = load_canvas_font(29, bold=False)
    f_sub = load_canvas_font(23, bold=True)

    hdr = "DISCLAIMER"
    hw = d.textbbox((0, 0), hdr, font=f_hdr)[2]
    d.text(((w - hw) // 2, 302), hdr, font=f_hdr, fill=(239, 68, 68))
    line_w = int(min(1.0, max(0.0, t) / 0.45) * 420)
    d.rectangle([(w - line_w) // 2, 370, (w + line_w) // 2, 374], fill=(239, 68, 68))

    lines = [
        "This video is created strictly for informational and educational purposes.",
        "All facts and figures are sourced from publicly available official reports and news.",
        "This content does not constitute legal, financial, or immigration advice.",
        "Please verify official guidance or consult a qualified professional before acting.",
    ]
    y = 428
    for ln in lines:
        lw = d.textbbox((0, 0), ln, font=f_bdy)[2]
        d.text(((w - lw) // 2, y), ln, font=f_bdy, fill=(226, 232, 240))
        y += 62

    tag = "THE ONE TECHIE TAMIL  •  INVESTIGATIVE EXPLAINER"
    tw = d.textbbox((0, 0), tag, font=f_sub)[2]
    d.text(((w - tw) // 2, 755), tag, font=f_sub, fill=(56, 189, 248))
    return im


# ---------------------------------------------------------------------------
# 2. Official Case / News Briefing Dossier with Live Yellow Highlighter
# ---------------------------------------------------------------------------
def render_dossier_highlight_frame(bg_dark: Image.Image, elapsed: float, dur: float, cfg: dict, w: int = 1920, h: int = 1080) -> Image.Image:
    im = ken_burns_rgb(bg_dark, elapsed / max(0.2, dur), w, h, z0=1.01, z1=1.08, pan_x=0.03)
    d = ImageDraw.Draw(im)

    slide = min(1.0, max(0.0, elapsed / 0.42))
    ease = 1.0 - (1.0 - slide) ** 3
    oy = int((1.0 - ease) * 34)
    card_bg = (10, 18, 30)

    d.rounded_rectangle([180, 165 + oy, w - 180, 815 + oy], radius=24, fill=card_bg, outline=(56, 189, 248), width=3)

    badge = _strip_non_ascii_clean(cfg.get("badge") or "OFFICIAL BRIEFING  •  VERIFIED REPORT", 44).upper()
    f_tag = load_canvas_font(21, bold=True)
    bw = d.textbbox((0, 0), badge, font=f_tag)[2] + 48
    d.rounded_rectangle([235, 215 + oy, 235 + bw, 265 + oy], radius=13, fill=(220, 38, 38))
    d.text((259, 226 + oy), badge, font=f_tag, fill=(255, 255, 255))

    heading = _strip_non_ascii_clean(cfg.get("heading") or "KEY FACTUAL BREAKDOWN & TIMELINE", 62).upper()
    f_hdr, heading_fit = _fit_text(d, heading, w - 480, 40, min_size=26, bold=True)
    d.text((235, 298 + oy), heading_fit, font=f_hdr, fill=(255, 255, 255))
    d.line([(235, 366 + oy), (w - 235, 366 + oy)], fill=(51, 65, 85), width=2)

    quote_raw = _strip_non_ascii_clean(cfg.get("highlight_quote") or "Confirmed official details vs social media claims", 82)
    quote_txt = f"“{quote_raw}”"
    f_q, quote_fit = _fit_text(d, quote_txt, w - 510, 33, min_size=22, bold=True)
    qw = d.textbbox((0, 0), quote_fit, font=f_q)[2] + 34

    hl_prog = max(0.0, min(1.0, (elapsed - 0.55) / 0.85))
    hl_w = int(qw * (hl_prog * hl_prog * (3.0 - 2.0 * hl_prog)))
    if hl_w > 4:
        d.rounded_rectangle([232, 408 + oy, 232 + hl_w, 470 + oy], radius=8, fill=(250, 204, 21))

    q_col = (10, 15, 25) if hl_prog > 0.45 else (248, 250, 252)
    d.text((248, 417 + oy), quote_fit, font=f_q, fill=q_col)

    bullets = list(cfg.get("bullets") or [])[:3]
    f_body = load_canvas_font(25, bold=False)
    by = 522 + oy
    for idx, b in enumerate(bullets):
        b_clean = "•  " + _strip_non_ascii_clean(b, 78)
        _, b_fit = _fit_text(d, b_clean, w - 490, 25, min_size=19, bold=False)
        bp = max(0.0, min(1.0, (elapsed - (1.05 + idx * 0.50)) / 0.38))
        if bp > 0.02:
            d.text((248, by), b_fit, font=f_body, fill=blend_col((203, 213, 225), card_bg, bp))
        by += 72

    return im


# ---------------------------------------------------------------------------
# 3. Full-Widescreen Animated Data Dashboard
# ---------------------------------------------------------------------------
def make_dashboard_base(cfg: dict, w: int = 1920, h: int = 1080) -> Image.Image:
    im = Image.new("RGB", (w, h), (7, 15, 24))
    d = ImageDraw.Draw(im)
    for gx in range(80, w - 70, 95):
        d.line([(gx, 125), (gx, 865)], fill=(16, 30, 44), width=1)
    for gy in range(145, 865, 90):
        d.line([(80, gy), (w - 80, gy)], fill=(16, 30, 44), width=1)

    pill = _strip_non_ascii_clean(cfg.get("pill") or "THE ONE TECHIE  •  DATA BREAKDOWN", 44).upper()
    f_pill = load_canvas_font(21, bold=True)
    pw = d.textbbox((0, 0), pill, font=f_pill)[2] + 56
    d.rounded_rectangle([84, 48, 84 + pw, 96], radius=24, fill=(10, 48, 64), outline=(56, 189, 248), width=2)
    d.text((112, 59), pill, font=f_pill, fill=(125, 211, 252))

    title = _strip_non_ascii_clean(cfg.get("title") or "CORE NUMBERS, SYSTEM FLOW & TIMELINE", 68).upper()
    f_t, title_fit = _fit_text(d, title, w - 170, 40, min_size=26, bold=True)
    d.text((84, 110), title_fit, font=f_t, fill=(255, 255, 255))
    d.rounded_rectangle([84, 682, w - 84, 856], radius=18, fill=(11, 20, 34), outline=(55, 68, 88), width=2)
    return im


def render_data_dashboard_frame(dash_base: Image.Image, elapsed: float, cfg: dict, w: int = 1920, h: int = 1080) -> Image.Image:
    im = dash_base.copy()
    d = ImageDraw.Draw(im)
    bg_c = (7, 15, 24)

    f_lbl = load_canvas_font(24, bold=True)
    f_sm = load_canvas_font(19, bold=False)

    palette = [(56, 189, 248), (52, 211, 153), (251, 113, 133)]
    t_appears = [0.15, 0.85, 1.65]
    stats = list(cfg.get("stats") or [])[:3]

    for idx, st_obj in enumerate(stats):
        t_ap = t_appears[idx]
        prog = max(0.0, min(1.0, (elapsed - t_ap) / 0.45))
        if prog <= 0.02:
            continue
        col = palette[idx % 3]
        num_str = _animate_stat_str(str(st_obj.get("num", f"0{idx+1}")), (elapsed - t_ap) / 0.80)
        hdr = _strip_non_ascii_clean(st_obj.get("label") or f"KEY METRIC {idx+1}", 34).upper()
        sub = _strip_non_ascii_clean(st_obj.get("sub") or "", 48)

        cy = 194 + idx * 156
        ox = int((1.0 - prog) * -42)
        c_fill = blend_col((15, 26, 42), bg_c, prog)
        c_out = blend_col(col, bg_c, prog)
        d.rounded_rectangle([84 + ox, cy, 935 + ox, cy + 134], radius=18, fill=c_fill, outline=c_out, width=2)
        d.rounded_rectangle([84 + ox, cy, 100 + ox, cy + 134], radius=6, fill=c_out)

        f_num, num_fit = _fit_text(d, num_str, 135, 50, min_size=28, bold=True)
        d.text((122 + ox, cy + 26), num_fit, font=f_num, fill=c_out)

        f_h, hdr_fit = _fit_text(d, hdr, 640, 24, min_size=18, bold=True)
        d.text((268 + ox, cy + 25), hdr_fit, font=f_h, fill=blend_col((255, 255, 255), c_fill, prog))
        _, sub_fit = _fit_text(d, sub, 640, 19, min_size=15, bold=False)
        d.text((268 + ox, cy + 68), sub_fit, font=f_sm, fill=blend_col((180, 198, 218), c_fill, prog))

    # Right Panel: 3-Node Flow + Proportion Bar
    r_prog = max(0.0, min(1.0, (elapsed - 1.2) / 0.55))
    if r_prog > 0.02:
        p_bg = blend_col((13, 24, 39), bg_c, r_prog)
        d.rounded_rectangle([985, 194, w - 84, 642], radius=20, fill=p_bg, outline=blend_col((71, 85, 105), bg_c, r_prog), width=2)
        ftitle = _strip_non_ascii_clean(cfg.get("flow_title") or "HOW THE PROCESS UNFOLDED", 42).upper()
        d.text((1025, 224), ftitle, font=f_lbl, fill=blend_col((251, 191, 36), p_bg, r_prog))

        fnodes = list(cfg.get("flow_nodes") or [])[:3]
        xs = [1028, 1304, 1580]
        ncols = [(56, 189, 248), (251, 191, 36), (251, 113, 133)]
        for ni, nobj in enumerate(fnodes):
            np_i = max(0.0, min(1.0, (elapsed - (1.55 + ni * 0.65)) / 0.42))
            if np_i <= 0.02:
                continue
            nx, ny = xs[ni], 308
            n_bg = blend_col((19, 34, 54), p_bg, np_i)
            n_col = blend_col(ncols[ni], p_bg, np_i)
            d.rounded_rectangle([nx, ny, nx + 232, ny + 124], radius=14, fill=n_bg, outline=n_col, width=2)
            nt = _strip_non_ascii_clean(nobj.get("title") or f"STEP {ni+1}", 18).upper()
            ns = _strip_non_ascii_clean(nobj.get("sub") or "", 24)
            f_nt, nt_fit = _fit_text(d, nt, 200, 22, min_size=16, bold=True)
            d.text((nx + 16, ny + 24), nt_fit, font=f_nt, fill=n_col)
            _, ns_fit = _fit_text(d, ns, 200, 18, min_size=14, bold=False)
            d.text((nx + 16, ny + 68), ns_fit, font=f_sm, fill=blend_col((203, 213, 225), n_bg, np_i))
            if ni < len(fnodes) - 1 and elapsed > (1.85 + ni * 0.65):
                ax0, ax1 = nx + 236, xs[ni + 1] - 6
                ay = ny + 62
                d.line([(ax0, ay), (ax1, ay)], fill=(251, 191, 36), width=4)
                d.polygon([(ax1, ay), (ax1 - 10, ay - 7), (ax1 - 10, ay + 7)], fill=(251, 191, 36))

        b_prog = max(0.0, min(1.0, (elapsed - 2.2) / 1.0))
        sp_lbl = _strip_non_ascii_clean(cfg.get("split_label") or "IMPACT & COVERAGE BREAKDOWN", 54).upper()
        d.text((1028, 486), sp_lbl, font=f_sm, fill=blend_col((226, 232, 240), p_bg, r_prog))
        d.rounded_rectangle([1028, 528, 1796, 572], radius=12, fill=(30, 41, 59))
        try:
            pct = max(12, min(88, int(float(cfg.get("split_pct", 68)))))
        except Exception:
            pct = 68
        w_left = int(768 * (pct / 100.0) * b_prog)
        if w_left > 12:
            d.rounded_rectangle([1028, 528, 1028 + w_left, 572], radius=12, fill=(52, 211, 153))
        if elapsed > 3.0:
            d.rounded_rectangle([1028 + int(768 * (pct / 100.0)) + 6, 528, 1796, 572], radius=10, fill=(251, 113, 133))
            sr_txt = _strip_non_ascii_clean(cfg.get("split_right") or "Secondary / High-Risk", 28)
            rw = d.textbbox((0, 0), sr_txt, font=f_sm)[2]
            d.text((1796 - rw, 586), sr_txt, font=f_sm, fill=(251, 113, 133))
        sl_txt = _strip_non_ascii_clean(cfg.get("split_left") or f"{pct}% Primary Group", 32)
        d.text((1028, 586), sl_txt, font=f_sm, fill=(52, 211, 153))

    # Bottom Full-Width Neon Timeline
    tl_items = list(cfg.get("timeline") or [])[:5]
    while len(tl_items) < 5:
        tl_items.append({"date": f"Phase {len(tl_items)+1}", "label": ""})
    t_prog = max(0.0, min(1.0, (elapsed - 0.4) / 3.2))
    pts = [(185, 810), (575, 782), (960, 732), (1345, 746), (1715, 714)]
    n_seg = len(pts) - 1
    max_f = t_prog * n_seg
    for si in range(n_seg):
        if max_f <= si:
            break
        seg_p = min(1.0, max_f - si)
        x0, y0 = pts[si]
        x1, y1 = pts[si + 1]
        xe = int(x0 + (x1 - x0) * seg_p)
        ye = int(y0 + (y1 - y0) * seg_p)
        d.line([(x0, y0), (xe, ye)], fill=(120, 62, 96), width=9)
        d.line([(x0, y0), (xe, ye)], fill=(251, 191, 36), width=4)
    for pi, ((px, py), tobj) in enumerate(zip(pts, tl_items)):
        if max_f >= pi - 0.1:
            d.ellipse([px - 9, py - 9, px + 9, py + 9], fill=(56, 189, 248), outline=(255, 255, 255), width=2)
            dt_str = _strip_non_ascii_clean(tobj.get("date") or f"Step {pi+1}", 16)
            dw = d.textbbox((0, 0), dt_str, font=f_sm)[2]
            d.text((px - dw // 2, py + 14), dt_str, font=f_sm, fill=(251, 191, 36))

    return im


# ---------------------------------------------------------------------------
# 4. Two-Column Comparison Board (Before vs. After / Affected vs. Safe)
# ---------------------------------------------------------------------------
def render_comparison_split_frame(bg_dark: Image.Image, elapsed: float, cfg: dict, w: int = 1920, h: int = 1080) -> Image.Image:
    im = bg_dark.copy()
    d = ImageDraw.Draw(im)

    title = _strip_non_ascii_clean(cfg.get("title") or "WHAT CHANGES vs WHAT STAYS PROTECTED", 64).upper()
    f_hdr, title_fit = _fit_text(d, title, w - 200, 42, min_size=28, bold=True)
    tw = d.textbbox((0, 0), title_fit, font=f_hdr)[2]
    d.text(((w - tw) // 2, 88), title_fit, font=f_hdr, fill=(255, 255, 255))

    cols = [
        (130, _strip_non_ascii_clean(cfg.get("left_header") or "AFFECTED / CHANGING", 32).upper(), cfg.get("left_points") or [], (251, 113, 133), 0.15),
        (995, _strip_non_ascii_clean(cfg.get("right_header") or "SAFE / EXEMPT", 32).upper(), cfg.get("right_points") or [], (52, 211, 153), 0.45),
    ]
    f_col = load_canvas_font(28, bold=True)
    f_pt = load_canvas_font(23, bold=False)

    for cx, chdr, pts_list, col, t_ap in cols:
        p = max(0.0, min(1.0, (elapsed - t_ap) / 0.45))
        if p <= 0.02:
            continue
        oy = int((1.0 - p) * 32)
        c_bg = (12, 22, 36)
        d.rounded_rectangle([cx, 175 + oy, cx + 795, 825 + oy], radius=22, fill=c_bg, outline=col, width=3)
        d.rounded_rectangle([cx + 28, 205 + oy, cx + 767, 272 + oy], radius=14, fill=col)
        _, ch_fit = _fit_text(d, chdr, 700, 28, min_size=20, bold=True)
        d.text((cx + 50, 220 + oy), ch_fit, font=f_col, fill=(10, 15, 25))

        ry = 318 + oy
        for r_idx, pt in enumerate(list(pts_list)[:3]):
            rp = max(0.0, min(1.0, (elapsed - (t_ap + 0.35 + r_idx * 0.40)) / 0.35))
            if rp > 0.02:
                d.rounded_rectangle([cx + 32, ry, cx + 763, ry + 138], radius=14, fill=(18, 32, 50), outline=(45, 62, 85), width=2)
                wrapped = textwrap.wrap(_strip_non_ascii_clean(pt, 95), width=42)[:2]
                ty = ry + (46 if len(wrapped) == 1 else 28)
                for ln in wrapped:
                    d.text((cx + 56, ty), ln, font=f_pt, fill=blend_col((241, 245, 249), (18, 32, 50), rp))
                    ty += 38
            ry += 162

    return im


# ---------------------------------------------------------------------------
# 5. Four-Point Key Takeaways / Practical Action Grid
# ---------------------------------------------------------------------------
def render_takeaways_grid_frame(bg_blurred: Image.Image, elapsed: float, takeaways: list, heading: str = "4 KEY TAKEAWAYS & ACTION PLAN", w: int = 1920, h: int = 1080) -> Image.Image:
    im = bg_blurred.copy()
    d = ImageDraw.Draw(im)
    f_hdr, h_fit = _fit_text(d, _strip_non_ascii_clean(heading, 56).upper(), w - 200, 42, min_size=28, bold=True)
    hw = d.textbbox((0, 0), h_fit, font=f_hdr)[2]
    d.text(((w - hw) // 2, 88), h_fit, font=f_hdr, fill=(251, 191, 36))

    palette = [(56, 189, 248), (52, 211, 153), (251, 191, 36), (251, 113, 133)]
    coords = [(160, 192), (990, 192), (160, 492), (990, 492)]
    f_card = load_canvas_font(27, bold=True)
    f_sub = load_canvas_font(22, bold=False)

    items = list(takeaways or [])[:4]
    while len(items) < 4:
        items.append({"title": f"Key Takeaway #{len(items)+1}", "desc": "Verified official guidance & practical next steps."})

    for idx, (item, (cx, cy)) in enumerate(zip(items, coords)):
        prog = max(0.0, min(1.0, (elapsed - idx * 0.24) / 0.40))
        if prog <= 0.02:
            continue
        col = palette[idx % 4]
        oy = int((1.0 - prog) * 32)
        d.rounded_rectangle([cx, cy + oy, cx + 770, cy + 245 + oy], radius=20, fill=(12, 20, 34), outline=col, width=3)
        d.rounded_rectangle([cx + 28, cy + 28 + oy, cx + 102, cy + 92 + oy], radius=14, fill=col)
        d.text((cx + 44, cy + 36 + oy), f"0{idx+1}", font=f_card, fill=(10, 15, 25))

        t_clean = _strip_non_ascii_clean(item.get("title") or f"Point {idx+1}", 36)
        f_ct, t_fit = _fit_text(d, t_clean, 610, 27, min_size=20, bold=True)
        d.text((cx + 124, cy + 40 + oy), t_fit, font=f_ct, fill=(255, 255, 255))

        desc_lines = textwrap.wrap(_strip_non_ascii_clean(item.get("desc") or "", 92), width=46)[:2]
        dy = cy + 122 + oy
        for ln in desc_lines:
            d.text((cx + 32, dy), ln, font=f_sub, fill=(203, 213, 225))
            dy += 36

    return im


# ---------------------------------------------------------------------------
# Deterministic Fallback Builder (Guarantees Valid Data for Any Issue)
# ---------------------------------------------------------------------------
def ensure_infographic_data(meta_payload: dict) -> dict:
    """Merge LLM-generated `infographic_data` with safe topic-aware fallbacks derived from `fact_callouts` & `scenes`."""
    raw = meta_payload.get("infographic_data")
    if not isinstance(raw, dict):
        raw = {}

    title_en = _strip_non_ascii_clean(meta_payload.get("title", "").split("|")[0], 54) or "DEEP DIVE EXPLAINER"
    left_h = _strip_non_ascii_clean(meta_payload.get("thumbnail_left_text", "KEY UPDATE"), 26).upper()
    callouts = [_strip_non_ascii_clean(x, 48) for x in (meta_payload.get("fact_callouts") or []) if _strip_non_ascii_clean(x, 48)]
    scenes = meta_payload.get("scenes") or []
    stamps = [_strip_non_ascii_clean(s.get("stamp", ""), 36) for s in scenes if isinstance(s, dict)]

    while len(callouts) < 6:
        callouts.append(stamps[len(callouts) % len(stamps)] if stamps else f"VERIFIED FACT #{len(callouts)+1}")
    while len(stamps) < 6:
        stamps.append(f"PART {len(stamps)+1}")

    in_tag = _strip_non_ascii_clean(raw.get("in_this_video_tag") or left_h or stamps[0], 26).upper()

    dos_in = raw.get("dossier") if isinstance(raw.get("dossier"), dict) else {}
    dossier = {
        "badge": dos_in.get("badge") or f"{left_h or 'OFFICIAL'}  •  BRIEFING",
        "heading": dos_in.get("heading") or stamps[0] or title_en,
        "highlight_quote": dos_in.get("highlight_quote") or callouts[0],
        "bullets": (dos_in.get("bullets") or [callouts[1], callouts[2], callouts[3]])[:3],
    }

    dash_in = raw.get("dashboard") if isinstance(raw.get("dashboard"), dict) else {}
    raw_stats = dash_in.get("stats") if isinstance(dash_in.get("stats"), list) else []
    default_stats = [
        {"num": "01", "label": stamps[1], "sub": callouts[1]},
        {"num": "02", "label": stamps[2], "sub": callouts[2]},
        {"num": "03", "label": stamps[3], "sub": callouts[3]},
    ]
    merged_stats = (raw_stats + default_stats)[:3]

    raw_nodes = dash_in.get("flow_nodes") if isinstance(dash_in.get("flow_nodes"), list) else []
    default_nodes = [
        {"title": "TRIGGER", "sub": stamps[0][:22]},
        {"title": "IMPACT", "sub": stamps[2][:22]},
        {"title": "OUTCOME", "sub": stamps[4][:22]},
    ]
    merged_nodes = (raw_nodes + default_nodes)[:3]

    raw_tl = dash_in.get("timeline") if isinstance(dash_in.get("timeline"), list) else []
    default_tl = [{"date": f"Stage {i+1}", "label": stamps[i][:16]} for i in range(5)]
    merged_tl = (raw_tl + default_tl)[:5]

    dashboard = {
        "pill": dash_in.get("pill") or f"THE ONE TECHIE  •  {left_h or 'ANALYSIS'}",
        "title": dash_in.get("title") or "KEY NUMBERS, PROCESS & TIMELINE",
        "stats": merged_stats,
        "flow_title": dash_in.get("flow_title") or "CORE MECHANISM & SEQUENCE",
        "flow_nodes": merged_nodes,
        "split_label": dash_in.get("split_label") or "CONFIRMED SCOPE vs SECONDARY IMPACT",
        "split_pct": dash_in.get("split_pct", 68),
        "split_left": dash_in.get("split_left") or "Primary Impacted Scope",
        "split_right": dash_in.get("split_right") or "Exempt / Secondary",
        "timeline": merged_tl,
    }

    comp_in = raw.get("comparison") if isinstance(raw.get("comparison"), dict) else {}
    comparison = {
        "title": comp_in.get("title") or "WHAT CHANGED vs WHAT STAYS SAFE",
        "left_header": comp_in.get("left_header") or "KEY RISKS / CHANGES",
        "left_points": (comp_in.get("left_points") or [callouts[0], callouts[1], callouts[3]])[:3],
        "right_header": comp_in.get("right_header") or "SAFEGUARDS / EXEMPTIONS",
        "right_points": (comp_in.get("right_points") or [callouts[2], callouts[4], callouts[5]])[:3],
    }

    tk_in = raw.get("takeaways") if isinstance(raw.get("takeaways"), list) else []
    default_tk = [
        {"title": stamps[0][:32], "desc": callouts[0]},
        {"title": stamps[2][:32], "desc": callouts[2]},
        {"title": stamps[4][:32], "desc": callouts[4]},
        {"title": stamps[5][:32], "desc": callouts[5]},
    ]
    takeaways = (tk_in + default_tk)[:4]

    return {
        "in_this_video_tag": in_tag,
        "dossier": dossier,
        "dashboard": dashboard,
        "comparison": comparison,
        "takeaways": takeaways,
    }


# ---------------------------------------------------------------------------
# Depth-Layered Behind-the-Host Infotainment Renderers (Layer 2 of 3)
# ---------------------------------------------------------------------------

def _ease_out_cubic(p: float) -> float:
    p = max(0.0, min(1.0, float(p)))
    return 1.0 - (1.0 - p) ** 3


def render_behind_host_neon_chart(
    base_rgb: Image.Image,
    elapsed: float,
    seg_dur: float,
    label: str = "TREND",
    trend_down: bool = False,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Reference Style 2: Translucent glowing neon dual-line chart layered behind host head & shoulders."""
    alpha_in = _ease_out_cubic(elapsed / 0.45)
    draw_prog = _ease_out_cubic(elapsed / 1.85)
    if alpha_in <= 0.01:
        return base_rgb

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    # Subtle translucent grid behind shoulders (y: 250..810, x: 140..1780)
    gx0, gy0, gx1, gy1 = int(w * 0.08), int(h * 0.24), int(w * 0.92), int(h * 0.76)
    grid_a = int(42 * alpha_in)
    for col_i in range(13):
        x = gx0 + int((gx1 - gx0) * col_i / 12.0)
        od.line([(x, gy0), (x, gy1)], fill=(120, 220, 255, grid_a), width=1)
    for row_i in range(7):
        y = gy0 + int((gy1 - gy0) * row_i / 6.0)
        od.line([(gx0, y), (gx1, y)], fill=(120, 220, 255, grid_a), width=1)

    # Generate smooth dual-line data points spanning across the frame
    if trend_down:
        pts1_norm = [0.22, 0.28, 0.25, 0.40, 0.36, 0.58, 0.53, 0.72, 0.68, 0.85]
        pts2_norm = [0.35, 0.42, 0.38, 0.52, 0.49, 0.67, 0.63, 0.79, 0.76, 0.91]
        c1 = (248, 113, 113)  # Coral Red
        c2 = (251, 191, 36)   # Amber
    else:
        pts1_norm = [0.84, 0.72, 0.78, 0.61, 0.66, 0.48, 0.54, 0.35, 0.41, 0.16]
        pts2_norm = [0.90, 0.82, 0.86, 0.74, 0.78, 0.64, 0.68, 0.52, 0.56, 0.30]
        c1 = (56, 189, 248)   # Neon Cyan
        c2 = (52, 211, 153)   # Neon Emerald

    def _build_poly(norms):
        pts = []
        n = len(norms)
        for idx, nv in enumerate(norms):
            px = gx0 + int((gx1 - gx0) * (idx / float(n - 1)))
            py = gy0 + int((gy1 - gy0) * nv)
            pts.append((px, py))
        return pts

    def _slice_poly(pts, prog):
        if len(pts) < 2 or prog <= 0.0:
            return []
        total_segs = len(pts) - 1
        f_idx = prog * total_segs
        whole = int(f_idx)
        frac = f_idx - whole
        out = pts[: whole + 1]
        if whole < total_segs and frac > 0.0:
            x0, y0 = pts[whole]
            x1, y1 = pts[whole + 1]
            out.append((int(x0 + (x1 - x0) * frac), int(y0 + (y1 - y0) * frac)))
        return out

    poly1 = _slice_poly(_build_poly(pts1_norm), draw_prog)
    poly2 = _slice_poly(_build_poly(pts2_norm), draw_prog)

    # Glow pass
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for poly, col in ((poly1, c1), (poly2, c2)):
        if len(poly) >= 2:
            gd.line(poly, fill=(*col, int(190 * alpha_in)), width=16)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=9))
    overlay = Image.alpha_composite(overlay, glow)
    od = ImageDraw.Draw(overlay)

    # Crisp core neon lines + endpoint arrow/dot
    for poly, col in ((poly1, c1), (poly2, c2)):
        if len(poly) >= 2:
            od.line(poly, fill=(*col, int(235 * alpha_in)), width=5)
            od.line(poly, fill=(255, 255, 255, int(200 * alpha_in)), width=2)
            ex, ey = poly[-1]
            od.ellipse([ex - 8, ey - 8, ex + 8, ey + 8], fill=(255, 255, 255, int(245 * alpha_in)))

    # Crisp floating side metric tag on left/right (outside host head silhouette)
    clean_lbl = _strip_non_ascii_clean(label, 28).upper()
    if clean_lbl and alpha_in > 0.2:
        f_tag = load_canvas_font(26, bold=True)
        tw = od.textbbox((0, 0), clean_lbl, font=f_tag)[2]
        tx, ty = gx0 + 18, gy0 + 16
        od.rounded_rectangle(
            [tx - 14, ty - 10, tx + tw + 18, ty + 38],
            radius=10,
            fill=(8, 16, 30, int(185 * alpha_in)),
            outline=(*c1, int(210 * alpha_in)),
            width=2,
        )
        od.text((tx, ty), clean_lbl, font=f_tag, fill=(248, 250, 252, int(240 * alpha_in)))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


def render_behind_host_big_stat(
    base_rgb: Image.Image,
    elapsed: float,
    big_text: str,
    sub_text: str = "",
    accent_color: tuple = (239, 68, 68),
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Reference Style 3: Giant 3D-extruded stat/number typography framed cleanly beside & behind host."""
    alpha_in = _ease_out_cubic(elapsed / 0.35)
    if alpha_in <= 0.01:
        return base_rgb

    txt = _strip_non_ascii_clean(big_text, 26).upper() or "KEY UPDATE"
    parts = txt.split()
    if len(parts) >= 2:
        left_txt = parts[0]
        right_txt = " ".join(parts[1:])
        if len(left_txt) <= 2 and len(parts) >= 3:
            left_txt = " ".join(parts[:2])
            right_txt = " ".join(parts[2:])
    else:
        left_txt = txt
        right_txt = _strip_non_ascii_clean(sub_text, 20).upper() or "KEY FACT"

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    # Place giant 3D stat on left wing (x: 80..740) and bold context on right wing (x: 1180..1840)
    # so zero characters are blocked by the host's head while slightly tucking behind shoulders
    f_left, left_txt = _fit_text(od, left_txt, 660, 210, min_size=88, bold=True)
    f_right, right_txt = _fit_text(od, right_txt, 640, 145, min_size=64, bold=True)

    bl = od.textbbox((0, 0), left_txt, font=f_left)
    lw, lh = bl[2] - bl[0], bl[3] - bl[1]
    lx = max(70, 740 - lw)
    ly = int(h * 0.28)

    br = od.textbbox((0, 0), right_txt, font=f_right)
    rw, rh = br[2] - br[0], br[3] - br[1]
    rx = 1180
    ry = int(h * 0.32)

    a_fill = int(245 * alpha_in)
    a_shad = int(185 * alpha_in)

    for depth in range(10, 0, -2):
        od.text((lx + depth, ly + depth), left_txt, font=f_left, fill=(10, 12, 20, a_shad))
    od.text((lx, ly), left_txt, font=f_left, fill=(*accent_color, a_fill))

    for depth in range(8, 0, -2):
        od.text((rx + depth, ry + depth), right_txt, font=f_right, fill=(10, 12, 20, a_shad))
    od.text((rx, ry), right_txt, font=f_right, fill=(248, 250, 252, a_fill))

    if sub_text and len(parts) >= 2:
        sub_u = _strip_non_ascii_clean(sub_text, 24).upper()
        f_sub, sub_u = _fit_text(od, sub_u, 620, 38, min_size=22, bold=True)
        od.text((rx + 4, ry + br[3] + 18), sub_u, font=f_sub, fill=(251, 191, 36, int(235 * alpha_in)))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


def render_behind_host_neon_box(
    base_rgb: Image.Image,
    elapsed: float,
    headline: str,
    sub_text: str = "",
    border_color: tuple = (56, 189, 248),
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Reference Style 1: Glowing neon rounded callout/CTA box passing behind host with readable left/right wings."""
    alpha_in = _ease_out_cubic(elapsed / 0.38)
    if alpha_in <= 0.01:
        return base_rgb

    title_u = _strip_non_ascii_clean(headline, 24).upper() or "KEY UPDATE"
    sub_u = _strip_non_ascii_clean(sub_text, 28).upper() or "THE ONE TECHIE"

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    bx0, by0, bx1, by1 = int(w * 0.06), int(h * 0.30), int(w * 0.94), int(h * 0.54)
    # Soft outer neon glow
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.rounded_rectangle([bx0, by0, bx1, by1], radius=34, outline=(*border_color, int(220 * alpha_in)), width=18)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=14))
    overlay = Image.alpha_composite(overlay, glow)
    od = ImageDraw.Draw(overlay)

    od.rounded_rectangle(
        [bx0, by0, bx1, by1],
        radius=34,
        fill=(12, 18, 30, int(185 * alpha_in)),
        outline=(255, 255, 255, int(245 * alpha_in)),
        width=6,
    )

    # Left wing (x: 155..730) & Right wing (x: 1200..1765) so zero letters hide behind host's face
    f_main, title_u = _fit_text(od, title_u, 560, 68, min_size=34, bold=True)
    bm = od.textbbox((0, 0), title_u, font=f_main)
    mh = bm[3] - bm[1]
    my = by0 + ((by1 - by0) - mh) // 2 - 6
    od.text((bx0 + 48, my), title_u, font=f_main, fill=(255, 255, 255, int(245 * alpha_in)))

    f_sub, sub_u = _fit_text(od, sub_u, 540, 44, min_size=26, bold=True)
    bs = od.textbbox((0, 0), sub_u, font=f_sub)
    sw, sh = bs[2] - bs[0], bs[3] - bs[1]
    sy = by0 + ((by1 - by0) - sh) // 2 - 4
    od.text((bx1 - 48 - sw, sy), sub_u, font=f_sub, fill=(*border_color, int(245 * alpha_in)))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


def render_behind_host_layer(
    base_rgb: Image.Image,
    host_graphic: dict,
    elapsed: float,
    seg_dur: float,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Dispatch depth-layered infotainment graphic behind Masked Studio Host."""
    if not host_graphic:
        return base_rgb
    mode = host_graphic.get("mode", "big_stat")
    title = host_graphic.get("title", "")
    sub = host_graphic.get("sub", "")
    if mode == "neon_chart":
        return render_behind_host_neon_chart(
            base_rgb,
            elapsed,
            seg_dur,
            label=title or sub or "TREND DATA",
            trend_down=bool(host_graphic.get("trend_down", False)),
            w=w,
            h=h,
        )
    if mode == "neon_box":
        return render_behind_host_neon_box(
            base_rgb,
            elapsed,
            headline=title or "KEY TAKEAWAY",
            sub_text=sub,
            w=w,
            h=h,
        )
    return render_behind_host_big_stat(
        base_rgb,
        elapsed,
        big_text=title or "KEY UPDATE",
        sub_text=sub,
        accent_color=tuple(host_graphic.get("color", (239, 68, 68))),
        w=w,
        h=h,
    )

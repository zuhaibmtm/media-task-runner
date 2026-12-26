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


QA_EVENTS = []


def reset_qa_events():
    QA_EVENTS.clear()


def get_qa_events() -> list:
    return list(QA_EVENTS)


def _log_qa(kind: str, detail: str):
    if len(QA_EVENTS) < 500:
        QA_EVENTS.append({"kind": kind, "detail": detail})


def _fit_text(draw: ImageDraw.ImageDraw, txt: str, max_px: int, start_size: int, min_size: int = 16, bold: bool = True):
    max_px = max(40, int(max_px))
    for sz in range(start_size, min_size - 1, -2):
        f = load_canvas_font(sz, bold=bold)
        w = draw.textbbox((0, 0), txt, font=f)[2]
        if w <= max_px:
            return f, txt
    f = load_canvas_font(min_size, bold=bold)
    orig = txt
    while len(txt) > 6 and draw.textbbox((0, 0), txt + "…", font=f)[2] > max_px:
        txt = txt[:-2].rstrip()
    _log_qa("truncated", f"'{orig}' -> '{txt}…' (max_px={max_px})")
    return f, (txt + "…" if txt else "")


def _fit_text_wrapped(
    draw: ImageDraw.ImageDraw,
    txt: str,
    max_px: int,
    start_size: int,
    min_size: int = 16,
    max_lines: int = 2,
    bold: bool = True,
):
    """Fit text into max_px by shrinking first, then wrapping up to max_lines on word boundaries before truncating."""
    max_px = max(40, int(max_px))
    words = str(txt or "").split()
    if not words:
        return load_canvas_font(start_size, bold=bold), [""]
    # 1) Try single-line down to 65% of start_size
    mid_sz = max(min_size, int(start_size * 0.65))
    for sz in range(start_size, mid_sz - 1, -2):
        f = load_canvas_font(sz, bold=bold)
        if draw.textbbox((0, 0), txt, font=f)[2] <= max_px:
            return f, [txt]
    # 2) Try wrapping up to max_lines from start_size down to min_size
    if max_lines > 1 and len(words) >= 2:
        for sz in range(start_size, min_size - 1, -2):
            f = load_canvas_font(sz, bold=bold)
            lines, cur = [], ""
            ok = True
            for w_tok in words:
                cand = f"{cur} {w_tok}".strip()
                if draw.textbbox((0, 0), cand, font=f)[2] <= max_px:
                    cur = cand
                else:
                    if cur:
                        lines.append(cur)
                    cur = w_tok
                    if draw.textbbox((0, 0), cur, font=f)[2] > max_px:
                        ok = False
                        break
            if ok and cur:
                lines.append(cur)
            if ok and len(lines) <= max_lines:
                return f, lines
    f, s_fit = _fit_text(draw, txt, max_px, mid_sz, min_size=min_size, bold=bold)
    return f, [s_fit]


def _animate_stat_str(raw_val: str, progress: float) -> str:
    """Smoothly count up leading/embedded numbers (e.g. '89' -> '00..89', '68%' -> '0%..68%', '£1200' -> '£0..£1200')."""
    s = _strip_non_ascii_clean(raw_val, 10) or "01"
    m = re.match(r"^([£$€₹+]?)(\d{1,4})([%KMB+xX]?)$", s.replace(",", ""))
    if not m:
        return s[:6]
    pre, digits, suf = m.group(1), m.group(2), m.group(3)
    target = int(digits)
    p = max(0.0, min(1.0, progress))
    if target >= 5:
        ease_p = 0.80 + 0.20 * (1.0 - (1.0 - p) ** 2)
    else:
        ease_p = 1.0 - (1.0 - p) ** 2
    cur = int(round(target * ease_p))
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


def _wing_bounds(host_cam: int, w: int) -> tuple:
    """Return (left_x0, left_x1, right_x0, right_x1) safe zones outside the host's head/shoulder silhouette."""
    s = w / 1920.0
    if host_cam in (2, 4):
        # Tighter left wing ceiling (580px) ensures 8-14 char words never slide behind host's ear/shoulder
        return (int(72 * s), int(580 * s), int(1340 * s), w - int(72 * s))
    return (int(72 * s), int(560 * s), int(1340 * s), w - int(72 * s))


def render_behind_host_neon_chart(
    base_rgb: Image.Image,
    elapsed: float,
    seg_dur: float,
    label: str = "TREND",
    trend_down: bool = False,
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Style 1: Translucent glowing neon dual-line chart with data nodes & glass header behind host."""
    alpha_in = _ease_out_cubic(elapsed / 0.45)
    draw_prog = _ease_out_cubic(elapsed / 1.85)
    if alpha_in <= 0.01:
        return base_rgb

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    # Subtle translucent grid behind shoulders
    gx0, gy0, gx1, gy1 = int(w * 0.07), int(h * 0.23), int(w * 0.93), int(h * 0.77)
    grid_a = int(46 * alpha_in)
    for col_i in range(13):
        x = gx0 + int((gx1 - gx0) * col_i / 12.0)
        od.line([(x, gy0), (x, gy1)], fill=(120, 220, 255, grid_a), width=1)
    for row_i in range(7):
        y = gy0 + int((gy1 - gy0) * row_i / 6.0)
        od.line([(gx0, y), (gx1, y)], fill=(120, 220, 255, grid_a), width=1)

    if trend_down:
        pts1_norm = [0.22, 0.28, 0.25, 0.40, 0.36, 0.58, 0.53, 0.72, 0.68, 0.86]
        pts2_norm = [0.35, 0.42, 0.38, 0.52, 0.49, 0.67, 0.63, 0.79, 0.76, 0.92]
        c1 = (248, 113, 113)
        c2 = (251, 191, 36)
        badge_txt = "DOWNWARD TREND"
    else:
        pts1_norm = [0.84, 0.72, 0.78, 0.61, 0.66, 0.48, 0.54, 0.35, 0.41, 0.16]
        pts2_norm = [0.90, 0.82, 0.86, 0.74, 0.78, 0.64, 0.68, 0.52, 0.56, 0.30]
        c1 = (56, 189, 248)
        c2 = (52, 211, 153)
        badge_txt = "LIVE DATA TREND"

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

    # Translucent area fill under primary trend line
    if len(poly1) >= 2:
        area_poly = poly1 + [(poly1[-1][0], gy1), (poly1[0][0], gy1)]
        od.polygon(area_poly, fill=(*c1, int(34 * alpha_in)))

    # Glow pass
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    for poly, col in ((poly1, c1), (poly2, c2)):
        if len(poly) >= 2:
            gd.line(poly, fill=(*col, int(195 * alpha_in)), width=16)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=9))
    overlay = Image.alpha_composite(overlay, glow)
    od = ImageDraw.Draw(overlay)

    # Crisp neon lines + vertex nodes
    for poly, col in ((poly1, c1), (poly2, c2)):
        if len(poly) >= 2:
            od.line(poly, fill=(*col, int(235 * alpha_in)), width=5)
            od.line(poly, fill=(255, 255, 255, int(205 * alpha_in)), width=2)
            for vx, vy in poly[:-1]:
                od.ellipse([vx - 5, vy - 5, vx + 5, vy + 5], fill=(*col, int(235 * alpha_in)), outline=(255, 255, 255, int(220 * alpha_in)), width=1)
            ex, ey = poly[-1]
            od.ellipse([ex - 9, ey - 9, ex + 9, ey + 9], fill=(255, 255, 255, int(250 * alpha_in)), outline=(*c1, int(255 * alpha_in)), width=2)

    # Clean glassmorphic header card in upper-left safe zone
    clean_lbl = _strip_non_ascii_clean(label, 28).upper()
    if clean_lbl and alpha_in > 0.2:
        f_tag = load_canvas_font(26, bold=True)
        f_sub = load_canvas_font(16, bold=True)
        tw = od.textbbox((0, 0), clean_lbl, font=f_tag)[2]
        cw = max(290, tw + 44)
        cx, cy = gx0 + 14, gy0 - 16
        od.rounded_rectangle(
            [cx, cy, cx + cw, cy + 76],
            radius=14,
            fill=(8, 16, 30, int(205 * alpha_in)),
            outline=(*c1, int(220 * alpha_in)),
            width=2,
        )
        od.text((cx + 18, cy + 12), badge_txt, font=f_sub, fill=(*c1, int(240 * alpha_in)))
        od.text((cx + 18, cy + 34), clean_lbl, font=f_tag, fill=(248, 250, 252, int(245 * alpha_in)))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


def render_behind_host_big_stat(
    base_rgb: Image.Image,
    elapsed: float,
    big_text: str,
    sub_text: str = "",
    accent_color: tuple = (239, 68, 68),
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Style 2: Giant 3D-extruded stat on left wing + crisp label & frosted pill on right wing (zero overlap)."""
    alpha_in = _ease_out_cubic(elapsed / 0.35)
    if alpha_in <= 0.01:
        return base_rgb

    txt = _strip_non_ascii_clean(big_text, 28).upper()
    if not txt or txt == "KEY UPDATE":
        return base_rgb
    parts = txt.split()
    if len(parts) >= 2 and host_cam in (2, 4) and not sub_text:
        # Stack 2-word titles vertically in the wide left studio wing (never clips on narrow right edge!)
        left_txt = f"{parts[0]}\n{' '.join(parts[1:])}"
        right_txt = ""
    elif len(parts) >= 2:
        left_txt = parts[0]
        right_txt = " ".join(parts[1:])
        if len(left_txt) <= 2 and len(parts) >= 3:
            left_txt = " ".join(parts[:2])
            right_txt = " ".join(parts[2:])
    else:
        left_txt = txt
        right_txt = _strip_non_ascii_clean(sub_text, 20).upper()

    # Count-up animation on numeric left_txt (e.g. 23% -> 0%..23%)
    if any(ch.isdigit() for ch in left_txt) and elapsed < 1.1:
        m_num = re.match(r"^([£$€₹+]?)(\d{1,4})([%KMB+xX]?)$", left_txt.replace(",", ""))
        if m_num:
            left_txt = _animate_stat_str(left_txt, _ease_out_cubic(elapsed / 1.0))

    s = w / 1920.0
    lx0, lx1, rx0, rx1 = _wing_bounds(host_cam, w)
    edge_pad = max(84, int(96 * s))
    lx0 = max(edge_pad, lx0)
    rx1 = min(w - edge_pad, rx1)
    l_max_w = max(120, lx1 - lx0)
    r_max_w = max(120, rx1 - rx0)

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    left_max_pt = int(128 * s) if len(left_txt.replace("\n", "")) >= 8 else int(185 * s)
    f_left, left_lines = _fit_text_wrapped(od, left_txt, l_max_w - int(24 * s), left_max_pt, min_size=max(16, int(20 * s)), max_lines=2, bold=True)
    f_right, right_lines = _fit_text_wrapped(od, right_txt, r_max_w - int(24 * s), int(112 * s), min_size=max(16, int(20 * s)), max_lines=2, bold=True)
    left_txt_draw = "\n".join(left_lines)
    right_txt_draw = "\n".join(right_lines)

    bl = od.multiline_textbbox((0, 0), left_txt_draw, font=f_left, spacing=int(8 * s))
    lw = bl[2] - bl[0]
    lx = max(edge_pad, min(lx1 - lw - int(8 * s), lx0 + max(0, (l_max_w - lw) // 2))) - bl[0]
    lx = max(edge_pad, lx)
    ly = int(h * 0.25)

    br = od.multiline_textbbox((0, 0), right_txt_draw, font=f_right, spacing=int(8 * s))
    rw = br[2] - br[0]
    # Never let right wing text overflow past (w - edge_pad) even for long words like RECONNAISSANCE
    max_rx_right = w - edge_pad - rw - int(10 * s)
    if max_rx_right < rx0:
        # Re-fit tightly to available right-wing width down to 14px
        avail_rw = max(80, w - edge_pad - rx0 - int(12 * s))
        f_right, right_lines = _fit_text_wrapped(od, right_txt, avail_rw, int(96 * s), min_size=14, max_lines=2, bold=True)
        right_txt_draw = "\n".join(right_lines)
        br = od.multiline_textbbox((0, 0), right_txt_draw, font=f_right, spacing=int(8 * s))
        rw = br[2] - br[0]
        max_rx_right = w - edge_pad - rw - int(10 * s)
    rx = max(int(edge_pad), min(rx0, max_rx_right)) - br[0]
    ry = int(h * 0.27)

    a_fill = int(248 * alpha_in)
    a_shad = int(190 * alpha_in)

    # 3D extruded left stat
    for depth in range(10, 0, -2):
        od.multiline_text((lx + depth, ly + depth), left_txt_draw, font=f_left, fill=(10, 12, 20, a_shad), spacing=int(8 * s))
    od.multiline_text((lx, ly), left_txt_draw, font=f_left, fill=(*accent_color, a_fill), spacing=int(8 * s))

    # 3D extruded right headline (skipped when a behind-host cutout occupies the right wing or right_txt is empty)
    if sub_text != "__HIDE_RIGHT__" and right_txt:
        for depth in range(8, 0, -2):
            od.multiline_text((rx + depth, ry + depth), right_txt_draw, font=f_right, fill=(10, 12, 20, a_shad), spacing=int(8 * s))
        od.multiline_text((rx, ry), right_txt_draw, font=f_right, fill=(248, 250, 252, a_fill), spacing=int(8 * s))

        # Clean frosted pill strictly BELOW right_txt using br[3] + 28px clearance (only when real sub_text exists)
        pill_label = _strip_non_ascii_clean(sub_text, 34).upper() if (sub_text and len(parts) >= 2) else ""
        if pill_label:
            f_sub, pill_label = _fit_text(od, pill_label, r_max_w - int(44 * s), max(16, int(30 * s)), min_size=max(14, int(18 * s)), bold=True)
            bs = od.textbbox((0, 0), pill_label, font=f_sub)
            sw = bs[2] - bs[0]
            py0 = ry + br[3] + int(28 * s)
            pw = min(r_max_w, sw + int(40 * s))
            pill_h = max(34, int(52 * s))
            od.rounded_rectangle(
                [rx, py0, rx + pw, py0 + pill_h],
                radius=max(8, int(12 * s)),
                fill=(10, 16, 30, int(215 * alpha_in)),
                outline=(251, 191, 36, int(225 * alpha_in)),
                width=2,
            )
            od.text((rx + int(20 * s), py0 + max(6, int(11 * s))), pill_label, font=f_sub, fill=(251, 191, 36, int(245 * alpha_in)))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


def render_behind_host_neon_box(
    base_rgb: Image.Image,
    elapsed: float,
    headline: str,
    sub_text: str = "",
    border_color: tuple = (56, 189, 248),
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Style 3: Glowing neon rounded banner passing behind host with clean left/right wings."""
    alpha_in = _ease_out_cubic(elapsed / 0.38)
    if alpha_in <= 0.01:
        return base_rgb

    title_u = _strip_non_ascii_clean(headline, 24).upper() or "KEY UPDATE"
    sub_u = _strip_non_ascii_clean(sub_text, 26).upper() or "THE ONE TECHIE"

    lx0, lx1, rx0, rx1 = _wing_bounds(host_cam, w)
    bx0, bx1 = int(w * 0.05), int(w * 0.95)
    tmp_ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    tmp_d = ImageDraw.Draw(tmp_ov)

    l_w = max(320, lx1 - (bx0 + 44))
    f_main, title_u = _fit_text(tmp_d, title_u, l_w, 72, min_size=28, bold=True)
    bm = tmp_d.textbbox((0, 0), title_u, font=f_main)
    mh = bm[3] - bm[1]

    r_w = max(320, (bx1 - 44) - rx0)
    f_sub, sub_u = _fit_text(tmp_d, sub_u, r_w, 46, min_size=24, bold=True)
    bs = tmp_d.textbbox((0, 0), sub_u, font=f_sub)
    sw, sh = bs[2] - bs[0], bs[3] - bs[1]

    # Fit neon box height tightly to the rendered text height instead of a fixed tall rectangle
    box_h = max(132, max(mh, sh) + 64)
    cy = int(h * 0.42)
    by0, by1 = cy - box_h // 2, cy + box_h // 2

    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    glow = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow)
    gd.rounded_rectangle([bx0, by0, bx1, by1], radius=28, outline=(*border_color, int(220 * alpha_in)), width=16)
    glow = glow.filter(ImageFilter.GaussianBlur(radius=12))
    overlay = Image.alpha_composite(overlay, glow)
    od = ImageDraw.Draw(overlay)

    od.rounded_rectangle(
        [bx0, by0, bx1, by1],
        radius=28,
        fill=(12, 18, 30, int(195 * alpha_in)),
        outline=(255, 255, 255, int(245 * alpha_in)),
        width=5,
    )

    my = by0 + (box_h - mh) // 2 - bm[1]
    od.text((bx0 + 44, my), title_u, font=f_main, fill=(255, 255, 255, int(248 * alpha_in)))

    sy = by0 + (box_h - sh) // 2 - bs[1]
    od.text((bx1 - 44 - sw, sy), sub_u, font=f_sub, fill=(*border_color, int(248 * alpha_in)))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


def render_behind_host_bar_compare(
    base_rgb: Image.Image,
    elapsed: float,
    title: str,
    sub_text: str = "",
    trend_down: bool = False,
    before_pct: float = 0.48,
    after_pct: float = None,
    before_header: str = "BEFORE",
    after_header: str = "AFTER",
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Style 4: Animated Before vs. After horizontal comparison bars on left & right wings."""
    alpha_in = _ease_out_cubic(elapsed / 0.40)
    bar_prog = _ease_out_cubic(elapsed / 1.35)
    if alpha_in <= 0.01:
        return base_rgb

    s = w / 1920.0
    lx0, lx1, rx0, rx1 = _wing_bounds(host_cam, w)
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    # Left card: BEFORE (height fitted tightly around header + label + bar)
    cy0 = int(h * 0.30)
    cy1 = cy0 + int(194 * s)
    lw = lx1 - lx0
    pad = max(14, int(22 * s))
    od.rounded_rectangle(
        [lx0, cy0, lx1, cy1],
        radius=max(10, int(18 * s)),
        fill=(10, 18, 34, int(215 * alpha_in)),
        outline=(56, 189, 248, int(210 * alpha_in)),
        width=2,
    )
    f_hdr = load_canvas_font(max(14, int(22 * s)), bold=True)
    f_lbl, lbl_l = _fit_text(od, _strip_non_ascii_clean(sub_text or before_header, 34).upper(), lw - 2 * pad, max(20, int(40 * s)), max(14, int(20 * s)), True)
    od.text((lx0 + pad, cy0 + int(20 * s)), str(before_header or "BEFORE").upper(), font=f_hdr, fill=(56, 189, 248, int(240 * alpha_in)))
    od.text((lx0 + pad, cy0 + int(54 * s)), lbl_l, font=f_lbl, fill=(248, 250, 252, int(245 * alpha_in)))

    bar_x0, bar_y0 = lx0 + pad, cy0 + int(126 * s)
    bar_w = lw - 2 * pad
    bar_h = max(20, int(34 * s))
    od.rounded_rectangle([bar_x0, bar_y0, bar_x0 + bar_w, bar_y0 + bar_h], radius=10, fill=(30, 41, 59, int(220 * alpha_in)))
    b_ratio = max(0.08, min(1.0, float(before_pct or 0.48)))
    fill_l = max(16, int(bar_w * b_ratio * bar_prog))
    od.rounded_rectangle([bar_x0, bar_y0, bar_x0 + fill_l, bar_y0 + bar_h], radius=10, fill=(56, 189, 248, int(240 * alpha_in)))

    # Right card: AFTER
    rw = rx1 - rx0
    c_right = (239, 68, 68) if trend_down else (52, 211, 153)
    od.rounded_rectangle(
        [rx0, cy0, rx1, cy1],
        radius=max(10, int(18 * s)),
        fill=(10, 18, 34, int(215 * alpha_in)),
        outline=(*c_right, int(220 * alpha_in)),
        width=2,
    )
    f_lbl_r, lbl_r = _fit_text(od, _strip_non_ascii_clean(title or after_header, 34).upper(), rw - 2 * pad, max(20, int(40 * s)), max(14, int(20 * s)), True)
    od.text((rx0 + pad, cy0 + int(20 * s)), str(after_header or "AFTER").upper(), font=f_hdr, fill=(*c_right, int(245 * alpha_in)))
    od.text((rx0 + pad, cy0 + int(56 * s)), lbl_r, font=f_lbl_r, fill=(248, 250, 252, int(248 * alpha_in)))

    bar_rx0 = rx0 + pad
    bar_rw = rw - 2 * pad
    od.rounded_rectangle([bar_rx0, bar_y0, bar_rx0 + bar_rw, bar_y0 + bar_h], radius=10, fill=(30, 41, 59, int(220 * alpha_in)))
    pct_r = max(0.08, min(1.0, float(after_pct))) if after_pct is not None else (0.24 if trend_down else 0.88)
    fill_r = max(16, int(bar_rw * pct_r * bar_prog))
    od.rounded_rectangle([bar_rx0, bar_y0, bar_rx0 + fill_r, bar_y0 + bar_h], radius=10, fill=(*c_right, int(245 * alpha_in)))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


def render_behind_host_key_bullets(
    base_rgb: Image.Image,
    elapsed: float,
    title: str,
    sub_text: str = "",
    bullets: list = None,
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Style 5: Staggered frosted glass insight cards for real bullets only (never pads with filler)."""
    s = w / 1920.0
    lx0, lx1, rx0, rx1 = _wing_bounds(host_cam, w)
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    raw_b = [str(x).strip() for x in (bullets or []) if str(x).strip()]
    b_list = [_strip_non_ascii_clean(x, 38).upper() for x in dict.fromkeys(raw_b)][:3]
    if not b_list and title:
        b_list = [_strip_non_ascii_clean(title, 38).upper()]
    if not b_list:
        return base_rgb

    palette = [(56, 189, 248), (251, 191, 36), (52, 211, 153)]
    if host_cam in (2, 4):
        slots = [
            (lx0, int(h * 0.19), lx1 - lx0),
            (lx0, int(h * 0.31), lx1 - lx0),
            (lx0, int(h * 0.43), lx1 - lx0),
        ]
    else:
        slots = [
            (lx0, int(h * 0.20), lx1 - lx0),
            (rx0, int(h * 0.26), rx1 - rx0),
            (lx0, int(h * 0.44), lx1 - lx0),
        ]
    f_num = load_canvas_font(max(16, int(26 * s)), bold=True)
    card_h = max(56, int(88 * s))
    badge_d = max(32, int(48 * s))
    for i, txt in enumerate(b_list):
        cx, cy, cw = slots[i]
        col = palette[i % len(palette)]
        delay = i * 0.45
        p = _ease_out_cubic((elapsed - delay) / 0.40)
        if p <= 0.02:
            continue
        slide_x = int((1.0 - p) * (-40 if cx == lx0 else 40))
        x_draw = max(16, min(w - cw - 16, cx + slide_x))
        od.rounded_rectangle(
            [x_draw, cy, x_draw + cw, cy + card_h],
            radius=max(10, int(16 * s)),
            fill=(10, 18, 34, int(215 * p)),
            outline=(*col, int(225 * p)),
            width=2,
        )
        bx = x_draw + max(10, int(16 * s))
        by = cy + (card_h - badge_d) // 2
        od.ellipse([bx, by, bx + badge_d, by + badge_d], fill=(*col, int(235 * p)))
        od.text((bx + max(6, int(9 * s)), by + max(5, int(9 * s))), f"{i + 1:02d}", font=f_num, fill=(10, 14, 24, int(250 * p)))
        tx0 = bx + badge_d + max(10, int(16 * s))
        f_txt, txt_fit = _fit_text(od, txt, (x_draw + cw - 14) - tx0, max(18, int(28 * s)), min_size=max(13, int(15 * s)), bold=True)
        od.text((tx0, cy + max(16, int(28 * s))), txt_fit, font=f_txt, fill=(248, 250, 252, int(245 * p)))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


def render_behind_host_myth_fact(
    base_rgb: Image.Image,
    elapsed: float,
    myth_text: str,
    fact_text: str,
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Style 6: MYTH (Red) vs FACT (Emerald) rumor-busting cards behind host."""
    p_m = _ease_out_cubic(elapsed / 0.38)
    p_f = _ease_out_cubic((elapsed - 0.35) / 0.38)
    if p_m <= 0.01:
        return base_rgb

    lx0, lx1, rx0, rx1 = _wing_bounds(host_cam, w)
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)
    f_hdr = load_canvas_font(22, bold=True)

    m_u = _strip_non_ascii_clean(myth_text or "RUMOR CLAIM", 28).upper()
    f_u = _strip_non_ascii_clean(fact_text or "VERIFIED TRUTH", 28).upper()

    if host_cam in (2, 4):
        m_box = [lx0, int(h * 0.20), lx1, int(h * 0.39)]
        f_box = [lx0, int(h * 0.43), lx1, int(h * 0.62)]
    else:
        m_box = [lx0, int(h * 0.25), lx1, int(h * 0.54)]
        f_box = [rx0, int(h * 0.25), rx1, int(h * 0.54)]

    # Myth Card (Coral Red)
    od.rounded_rectangle(m_box, radius=18, fill=(26, 12, 18, int(222 * p_m)), outline=(239, 68, 68, int(235 * p_m)), width=3)
    od.rounded_rectangle([m_box[0], m_box[1], m_box[0] + 12, m_box[3]], radius=6, fill=(239, 68, 68, int(245 * p_m)))
    od.text((m_box[0] + 28, m_box[1] + 20), "MYTH  •  RUMOR", font=f_hdr, fill=(248, 113, 113, int(245 * p_m)))
    fm, m_u = _fit_text(od, m_u, (m_box[2] - m_box[0]) - 54, 34, 20, True)
    od.text((m_box[0] + 28, m_box[1] + 64), m_u, font=fm, fill=(255, 255, 255, int(245 * p_m)))

    # Fact Card (Emerald)
    if p_f > 0.02:
        od.rounded_rectangle(f_box, radius=18, fill=(10, 26, 22, int(222 * p_f)), outline=(52, 211, 153, int(235 * p_f)), width=3)
        od.rounded_rectangle([f_box[0], f_box[1], f_box[0] + 12, f_box[3]], radius=6, fill=(52, 211, 153, int(245 * p_f)))
        od.text((f_box[0] + 28, f_box[1] + 20), "FACT  •  OFFICIAL", font=f_hdr, fill=(52, 211, 153, int(245 * p_f)))
        ff, f_u = _fit_text(od, f_u, (f_box[2] - f_box[0]) - 54, 34, 20, True)
        od.text((f_box[0] + 28, f_box[1] + 64), f_u, font=ff, fill=(255, 255, 255, int(248 * p_f)))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


def render_behind_host_warning_alert(
    base_rgb: Image.Image,
    elapsed: float,
    warning_title: str,
    sub_text: str = "",
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Style 7: Pulsing Amber/Red AVOID THIS MISTAKE warning frame behind host."""
    alpha_in = _ease_out_cubic(elapsed / 0.35)
    if alpha_in <= 0.01:
        return base_rgb
    pulse = 0.75 + 0.25 * math.sin(elapsed * 5.0)
    lx0, lx1, rx0, rx1 = _wing_bounds(host_cam, w)
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    od = ImageDraw.Draw(overlay)

    bx0, by0, bx1, by1 = int(w * 0.05), int(h * 0.29), int(w * 0.95), int(h * 0.55)
    od.rounded_rectangle(
        [bx0, by0, bx1, by1],
        radius=28,
        fill=(28, 14, 12, int(205 * alpha_in)),
        outline=(251, 191, 36, int(240 * alpha_in * pulse)),
        width=5,
    )
    f_hdr = load_canvas_font(22, bold=True)
    w_u = _strip_non_ascii_clean(warning_title or "AVOID THIS MISTAKE", 26).upper()
    s_u = _strip_non_ascii_clean(sub_text or "VERIFY OFFICIAL SOURCE", 26).upper()

    od.text((bx0 + 44, by0 + 28), "!  CRITICAL WARNING", font=f_hdr, fill=(251, 191, 36, int(245 * alpha_in)))
    if host_cam in (2, 4):
        f_m, w_u = _fit_text(od, w_u, max(320, lx1 - (bx0 + 44)), 50, 26, True)
        od.text((bx0 + 44, by0 + 68), w_u, font=f_m, fill=(255, 255, 255, int(248 * alpha_in)))
        f_s, s_u = _fit_text(od, s_u, max(320, lx1 - (bx0 + 44)), 30, 18, True)
        od.text((bx0 + 44, by0 + 134), s_u, font=f_s, fill=(248, 113, 113, int(245 * alpha_in)))
    else:
        f_m, w_u = _fit_text(od, w_u, max(320, lx1 - (bx0 + 44)), 52, 26, True)
        od.text((bx0 + 44, by0 + 70), w_u, font=f_m, fill=(255, 255, 255, int(248 * alpha_in)))
        r_w = max(320, (bx1 - 44) - rx0)
        f_s, s_u = _fit_text(od, s_u, r_w, 36, 20, True)
        bs = od.textbbox((0, 0), s_u, font=f_s)
        od.text((bx1 - 44 - (bs[2] - bs[0]), by0 + 76), s_u, font=f_s, fill=(248, 113, 113, int(245 * alpha_in)))

    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


_CUTOUT_CACHE = {}


def _load_cutout_rgba(path: str):
    """Load and cache an RGBA cutout image (returns None if missing/invalid)."""
    if not path or not os.path.exists(path):
        return None
    if path not in _CUTOUT_CACHE:
        try:
            im = Image.open(path).convert("RGBA")
            bbox = im.getbbox()
            if bbox:
                im = im.crop(bbox)
            _CUTOUT_CACHE[path] = im
        except Exception:
            _CUTOUT_CACHE[path] = None
    return _CUTOUT_CACHE[path]


def _composite_cutout_in_wing(
    overlay: Image.Image,
    cutout_path: str,
    local_elapsed: float,
    duration: float,
    side: str = "left",
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Composite a transparent PNG cutout into left or right behind-host wing with 0.25s pop-in/out."""
    if local_elapsed < 0.0 or local_elapsed > duration:
        return overlay
    im = _load_cutout_rgba(cutout_path)
    if im is None:
        return overlay

    pop_in = _ease_out_cubic(local_elapsed / 0.25)
    fade_out = _ease_out_cubic((duration - local_elapsed) / 0.25) if local_elapsed > (duration - 0.25) else 1.0
    alpha_f = min(pop_in, fade_out)
    if alpha_f <= 0.02:
        return overlay

    scale_f = 0.85 + 0.15 * pop_in
    lx0, lx1, rx0, rx1 = _wing_bounds(host_cam, w)
    wx0, wx1 = (rx0, rx1) if side == "right" else (lx0, lx1)

    max_w = max(220, int((wx1 - wx0) * 0.90))
    max_h = int(h * 0.46)
    iw, ih = im.size
    fit_s = min(max_w / max(1, iw), max_h / max(1, ih)) * scale_f
    nw, nh = max(8, int(iw * fit_s)), max(8, int(ih * fit_s))
    resized = im.resize((nw, nh), Image.LANCZOS)

    r, g, b, a = resized.split()
    if alpha_f < 0.99:
        a = a.point(lambda p: int(p * alpha_f))
    resized = Image.merge("RGBA", (r, g, b, a))

    # Anchor cleanly in the top-left or top-right corner (well above chair & shoulders)
    px = (wx1 - nw - 16) if side == "right" else (wx0 + 16)
    py = int(h * 0.10)

    shadow_alpha = a.point(lambda p: int(p * 0.42))
    shadow = Image.merge("RGBA", (
        Image.new("L", (nw, nh), 8),
        Image.new("L", (nw, nh), 12),
        Image.new("L", (nw, nh), 22),
        shadow_alpha,
    )).filter(ImageFilter.GaussianBlur(radius=10))
    overlay.alpha_composite(shadow, (max(0, px + 8), max(0, py + 10)))
    overlay.alpha_composite(resized, (max(0, px), max(0, py)))
    return overlay


def render_behind_host_cutout(
    base_rgb: Image.Image,
    elapsed: float,
    cutout_path: str,
    duration: float = 3.2,
    side: str = "left",
    label: str = "",
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Style 7: Keyword-triggered transparent cutout standing behind the host's shoulder."""
    overlay = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    overlay = _composite_cutout_in_wing(overlay, cutout_path, elapsed, duration, side=side, host_cam=host_cam, w=w, h=h)
    if label:
        od = ImageDraw.Draw(overlay)
        lx0, lx1, rx0, rx1 = _wing_bounds(host_cam, w)
        wx0, wx1 = (rx0, rx1) if side == "right" else (lx0, lx1)
        f_lbl = load_canvas_font(22, bold=True)
        lbl_u = _strip_non_ascii_clean(label, 24).upper()
        if lbl_u:
            tw = od.textbbox((0, 0), lbl_u, font=f_lbl)[2]
            bx = wx0 + max(0, ((wx1 - wx0) - (tw + 32)) // 2)
            by = int(h * 0.58)
            od.rounded_rectangle([bx, by, bx + tw + 32, by + 40], radius=10, fill=(10, 16, 30, 215), outline=(56, 189, 248, 220), width=2)
            od.text((bx + 16, by + 9), lbl_u, font=f_lbl, fill=(248, 250, 252, 245))
    return Image.alpha_composite(base_rgb.convert("RGBA"), overlay).convert("RGB")


def render_behind_host_studio_neon(
    base_rgb: Image.Image,
    elapsed: float,
    seg_dur: float = 2.8,
    left_label: str = "THE\nONE",
    right_label: str = "TECHIE\nTAMIL",
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Borderless glowing studio-wall neon channel sign with slide-out reveal, light sweep, and spark bars."""
    alpha_in = _ease_out_cubic(elapsed / 0.35)
    if alpha_in <= 0.01:
        return base_rgb

    s = w / 1920.0
    lx0, lx1, rx0, rx1 = _wing_bounds(host_cam, w)
    l_max_w = lx1 - lx0
    r_max_w = rx1 - rx0

    # Slide-out from behind the host's shoulders (0.0s -> 0.48s)
    slide_p = _ease_out_cubic(min(1.0, elapsed / 0.48))
    slide_off = int(52 * s * (1.0 - slide_p))

    # Gentle LED breathing + neon power-on flicker + smooth shimmer phase
    prog = min(1.0, max(0.0, elapsed / max(0.6, seg_dur)))
    pulse = 0.80 + 0.20 * math.sin(elapsed * 5.2)
    flicker = 1.0
    if 0.08 <= elapsed <= 0.36 and int(elapsed * 30) % 3 == 0:
        flicker = 0.58

    glow_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    gd = ImageDraw.Draw(glow_layer)
    text_layer = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    td = ImageDraw.Draw(text_layer)

    # Left Wing: "THE ONE" in warm amber/gold neon (slides left out from behind host)
    l_clean = "\n".join(ln.strip() for ln in str(left_label or "THE\nONE").split("\n") if ln.strip())
    f_left, l_fit = _fit_text_wrapped(
        td, l_clean.replace("\n", " "), l_max_w - int(48 * s), int(112 * s),
        min_size=max(24, int(36 * s)), max_lines=2, bold=True,
    )
    l_draw = "\n".join(l_fit)
    bl = td.multiline_textbbox((0, 0), l_draw, font=f_left, spacing=int(10 * s))
    lw = bl[2] - bl[0]
    lx = lx0 + max(0, (l_max_w - int(24 * s) - lw) // 2) + slide_off
    ly = int(h * 0.30)

    # Right Wing: "TECHIE TAMIL" in electric cyan/white neon (shifted +30px right away from host hair)
    r_clean = "\n".join(ln.strip() for ln in str(right_label or "TECHIE\nTAMIL").split("\n") if ln.strip())
    f_right, r_fit = _fit_text_wrapped(
        td, r_clean.replace("\n", " "), max(120, r_max_w - int(76 * s)), int(98 * s),
        min_size=max(22, int(32 * s)), max_lines=2, bold=True,
    )
    r_draw = "\n".join(r_fit)
    br = td.multiline_textbbox((0, 0), r_draw, font=f_right, spacing=int(10 * s))
    rw = br[2] - br[0]
    rx_floor = rx0 + int(52 * s)
    rx = min(w - int(72 * s) - rw, rx_floor + max(0, (rx1 - rx_floor - rw) // 2)) - slide_off
    rx = max(rx_floor, rx)
    ry = int(h * 0.30)

    # Soft studio-wall neon bloom (blurred)
    a_bloom_l = int(225 * alpha_in * pulse * flicker)
    a_bloom_r = int(225 * alpha_in * pulse * flicker)
    gd.multiline_text((lx, ly), l_draw, font=f_left, fill=(251, 191, 36, a_bloom_l), spacing=int(10 * s), align="center")
    gd.multiline_text((rx, ry), r_draw, font=f_right, fill=(56, 189, 248, a_bloom_r), spacing=int(10 * s), align="center")
    glow_layer = glow_layer.filter(ImageFilter.GaussianBlur(radius=max(8, int(20 * s))))

    # Subtle dark backing shadow for crisp contrast against studio bokeh
    a_shad = int(185 * alpha_in)
    for d_px in (4, 2):
        td.multiline_text((lx + d_px, ly + d_px), l_draw, font=f_left, fill=(8, 12, 22, a_shad), spacing=int(10 * s), align="center")
        td.multiline_text((rx + d_px, ry + d_px), r_draw, font=f_right, fill=(8, 12, 22, a_shad), spacing=int(10 * s), align="center")

    # Crisp neon core text
    a_core = int(240 * alpha_in * flicker)
    td.multiline_text((lx, ly), l_draw, font=f_left, fill=(254, 243, 199, a_core), spacing=int(10 * s), align="center")
    td.multiline_text((rx, ry), r_draw, font=f_right, fill=(240, 249, 255, a_core), spacing=int(10 * s), align="center")

    # Animated sleek accent bars strictly BELOW both wings + traveling glowing spark orb
    bar_p = _ease_out_cubic(min(1.0, elapsed / 0.55))
    bar_h = max(3, int(5 * s))
    bar_y_l = ly + bl[3] + int(18 * s)
    bar_y_r = ry + br[3] + int(18 * s)
    l_bw = int(lw * 0.78 * bar_p)
    r_bw = int(rw * 0.78 * bar_p)
    orb_p = (elapsed / max(0.8, seg_dur * 0.85)) % 1.0
    r_orb = max(5, int(8 * s))
    if l_bw > 6:
        bx_l = lx + (lw - l_bw) // 2
        td.rounded_rectangle([bx_l, bar_y_l, bx_l + l_bw, bar_y_l + bar_h], radius=bar_h, fill=(251, 191, 36, int(225 * alpha_in)))
        ox_l = bx_l + int(l_bw * orb_p)
        oy_l = bar_y_l + bar_h // 2
        td.ellipse([ox_l - r_orb, oy_l - r_orb, ox_l + r_orb, oy_l + r_orb], fill=(255, 251, 235, int(245 * alpha_in)))
    if r_bw > 6:
        bx_r = rx + (rw - r_bw) // 2
        td.rounded_rectangle([bx_r, bar_y_r, bx_r + r_bw, bar_y_r + bar_h], radius=bar_h, fill=(56, 189, 248, int(225 * alpha_in)))
        ox_r = bx_r + int(r_bw * orb_p)
        oy_r = bar_y_r + bar_h // 2
        td.ellipse([ox_r - r_orb, oy_r - r_orb, ox_r + r_orb, oy_r + r_orb], fill=(240, 249, 255, int(245 * alpha_in)))

    # Animated light-sweep highlight gliding across the wings
    sweep_x = int((-0.15 + 1.30 * prog) * w)
    sweep_w = int(160 * s)
    sweep = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sd = ImageDraw.Draw(sweep)
    sd.polygon(
        [
            (sweep_x - sweep_w, int(h * 0.24)),
            (sweep_x, int(h * 0.24)),
            (sweep_x - int(60 * s), int(h * 0.52)),
            (sweep_x - sweep_w - int(60 * s), int(h * 0.52)),
        ],
        fill=(255, 255, 255, int(65 * alpha_in)),
    )
    sweep = sweep.filter(ImageFilter.GaussianBlur(radius=max(8, int(18 * s))))

    out = Image.alpha_composite(base_rgb.convert("RGBA"), glow_layer)
    out = Image.alpha_composite(out, text_layer)
    out = Image.alpha_composite(out, sweep)
    return out.convert("RGB")


def render_behind_host_floating_card(
    base_rgb: Image.Image,
    elapsed: float,
    title: str,
    sub_text: str = "",
    accent_color: tuple = (250, 204, 21),
    host_cam: int = 2,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Animated translucent dark-navy floating card in the wide left studio wing behind/beside Cam 2."""
    p = _ease_out_cubic(elapsed / 0.38)
    if p <= 0.01:
        return base_rgb

    t_clean = _strip_non_ascii_clean(title, 28).upper()
    s_clean = _strip_non_ascii_clean(sub_text, 44)
    if not t_clean:
        return base_rgb

    s = w / 1920.0
    lx0, lx1, _rx0, _rx1 = _wing_bounds(host_cam, w)
    x0 = max(int(64 * s), lx0)
    card_w = min(int(480 * s), max(int(300 * s), lx1 - x0 - int(18 * s)))
    card_h = int(240 * s) if s_clean else int(170 * s)
    x_slide = int((1.0 - p) * -70 * s)
    y_bob = int(math.sin(elapsed * 2.4) * 3 * s)
    cx0 = x0 + x_slide
    cy0 = int(h * 0.24) + y_bob
    cx1 = cx0 + card_w
    cy1 = cy0 + card_h

    ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    sh = Image.new("RGBA", (w, h), (0, 0, 0, 0))
    ImageDraw.Draw(sh).rounded_rectangle(
        [cx0 + int(6 * s), cy0 + int(10 * s), cx1 + int(6 * s), cy1 + int(10 * s)],
        radius=int(24 * s),
        fill=(0, 0, 0, int(130 * p)),
    )
    ov = Image.alpha_composite(ov, sh.filter(ImageFilter.GaussianBlur(radius=max(6, int(12 * s)))))

    od = ImageDraw.Draw(ov)
    od.rounded_rectangle([cx0, cy0, cx1, cy1], radius=int(24 * s), fill=(14, 34, 56, int(232 * p)), outline=(*accent_color[:3], int(230 * p)), width=max(2, int(3 * s)))
    od.rounded_rectangle([cx0 + int(18 * s), cy0 + int(16 * s), cx0 + int(120 * s), cy0 + int(24 * s)], radius=int(4 * s), fill=(*accent_color[:3], int(255 * p)))

    f_title, t_lines = _fit_text_wrapped(od, t_clean, card_w - int(44 * s), int(54 * s), min_size=max(20, int(24 * s)), max_lines=2, bold=True)
    od.multiline_text((cx0 + int(22 * s), cy0 + int(42 * s)), "\n".join(t_lines), font=f_title, fill=(255, 255, 255, int(255 * p)), spacing=int(6 * s))

    if s_clean:
        f_sub, s_lines = _fit_text_wrapped(od, s_clean, card_w - int(44 * s), int(28 * s), min_size=max(16, int(18 * s)), max_lines=2, bold=False)
        od.multiline_text((cx0 + int(22 * s), cy0 + int(146 * s)), "\n".join(s_lines), font=f_sub, fill=(186, 230, 253, int(245 * p)), spacing=int(4 * s))

    return Image.alpha_composite(base_rgb.convert("RGBA"), ov).convert("RGB")


def render_behind_host_layer(
    base_rgb: Image.Image,
    host_graphic: dict,
    elapsed: float,
    seg_dur: float,
    host_cam: int = 1,
    w: int = 1920,
    h: int = 1080,
) -> Image.Image:
    """Composite only spoken-word entity cutouts behind Masked Studio Host (zero background keyword text)."""
    if not host_graphic or not isinstance(host_graphic, dict):
        return base_rgb
    out_rgb = base_rgb
    if host_graphic.get("mode") == "cutout_pop":
        out_rgb = render_behind_host_cutout(
            base_rgb,
            elapsed,
            cutout_path=host_graphic.get("cutout_path", ""),
            duration=float(host_graphic.get("cutout_dur", 3.5)),
            side=host_graphic.get("cutout_side", "left"),
            label=host_graphic.get("title", ""),
            host_cam=host_cam,
            w=w,
            h=h,
        )
    elif host_graphic.get("mode") == "neon_chart":
        chart_lbl = "" if host_graphic.get("no_label") else str(host_graphic.get("title") or host_graphic.get("sub") or "").strip()
        out_rgb = render_behind_host_neon_chart(
            base_rgb,
            elapsed,
            seg_dur,
            label=chart_lbl,
            trend_down=bool(host_graphic.get("trend_down", False)),
            host_cam=host_cam,
            w=w,
            h=h,
        )
    elif host_graphic.get("mode") == "floating_card":
        out_rgb = render_behind_host_floating_card(
            base_rgb,
            elapsed,
            title=str(host_graphic.get("title") or ""),
            sub_text=str(host_graphic.get("sub") or ""),
            accent_color=tuple(host_graphic.get("color", (250, 204, 21))),
            host_cam=host_cam,
            w=w,
            h=h,
        )
    elif host_graphic.get("mode") == "studio_neon":
        out_rgb = render_behind_host_studio_neon(
            base_rgb,
            elapsed,
            seg_dur,
            left_label=str(host_graphic.get("left_label") or "THE\nONE"),
            right_label=str(host_graphic.get("right_label") or "TECHIE\nTAMIL"),
            host_cam=host_cam,
            w=w,
            h=h,
        )
    elif host_graphic.get("mode") == "big_stat":
        bg_title = str(host_graphic.get("title") or "").strip()
        if bg_title and bg_title.upper() != "KEY UPDATE":
            cutouts_list = host_graphic.get("cutouts") or []
            has_right_cutout = any(
                co.get("side", "left") == "right" and float(co.get("offset", 0.0)) <= elapsed <= float(co.get("offset", 0.0)) + float(co.get("dur", 3.2))
                for co in cutouts_list
            )
            out_rgb = render_behind_host_big_stat(
                base_rgb,
                elapsed,
                big_text=bg_title,
                sub_text="__HIDE_RIGHT__" if has_right_cutout else str(host_graphic.get("sub") or "").strip(),
                accent_color=tuple(host_graphic.get("color", (56, 189, 248))),
                host_cam=host_cam,
                w=w,
                h=h,
            )

    cutouts = host_graphic.get("cutouts") or []
    if cutouts:
        ov = Image.new("RGBA", (w, h), (0, 0, 0, 0))
        has_any = False
        for co in cutouts:
            c_st = float(co.get("offset", 0.0))
            c_dur = float(co.get("dur", 3.2))
            if c_st <= elapsed <= c_st + c_dur:
                ov = _composite_cutout_in_wing(
                    ov,
                    co.get("path", ""),
                    elapsed - c_st,
                    c_dur,
                    side=co.get("side", "left"),
                    host_cam=host_cam,
                    w=w,
                    h=h,
                )
                has_any = True
        if has_any:
            out_rgb = Image.alpha_composite(out_rgb.convert("RGBA"), ov).convert("RGB")
    return out_rgb

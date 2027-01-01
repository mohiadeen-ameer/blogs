#!/usr/bin/env python3
"""Make the images for a blog post: banner cover, square thumbnail and charts.

Setup once:   cd tools && npm install          (installs the official Simple Icons logos)
Make images:  python3 tools/post_images.py <slug>      (or: all)

Each post has its own entry in POSTS below. Output goes to posts/img/<slug>/:
  cover.svg   1200x400 banner shown at the top of the post page ("cover" in posts.json)
  thumb.svg   240x240 square shown on the post list ("thumb" in posts.json)
  <name>.svg  charts, added to the post as <figure><img ...></figure>

Rules (see AGENTS.md, "Post images"):
  - Real brand logos only (Simple Icons). No stock photos, no drawn illustrations.
  - Numbers on covers and charts must come from the post itself. Label demo or
    illustrative numbers as such in the chart note.
  - Every post gets its own accent colors, cover and thumbnail. Never reuse an
    image or a cover/thumbnail design from another post.
  - The thumbnail is a different picture from the cover, not a shrunken copy.
"""
import json, os, subprocess, sys
from html import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
TOOLS = os.path.join(ROOT, "tools")
FONT = "Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif"
MONO = "ui-monospace,'JetBrains Mono',Menlo,monospace"
_icons = {}


def icon(slug):
    """SVG path of an official Simple Icons logo, e.g. 'apachekafka'."""
    if slug not in _icons:
        js = ("const s=require('simple-icons');const k='si'+process.argv[1].charAt(0).toUpperCase()+process.argv[1].slice(1);"
              "if(!s[k]){console.error('No Simple Icon named '+process.argv[1]);process.exit(1)}console.log(s[k].path)")
        _icons[slug] = subprocess.check_output(["node", "-e", js, slug], cwd=TOOLS, text=True).strip()
    return _icons[slug]


def _defs(a1, a2, glow):
    return (f'<defs><linearGradient id="bg" x1="0" y1="0" x2="1" y2="1"><stop offset="0" stop-color="{glow[0]}"/>'
            f'<stop offset=".6" stop-color="#0d1024"/><stop offset="1" stop-color="{glow[1]}"/></linearGradient>'
            f'<radialGradient id="glow" cx=".78" cy=".3" r=".6"><stop offset="0" stop-color="{a1}" stop-opacity=".30"/>'
            f'<stop offset="1" stop-color="{a1}" stop-opacity="0"/></radialGradient>'
            f'<linearGradient id="acc" x1="0" y1="0" x2="0" y2="1"><stop offset="0" stop-color="{a1}"/><stop offset="1" stop-color="{a2}"/></linearGradient>'
            f'<linearGradient id="acch" x1="0" y1="0" x2="1" y2="0"><stop offset="0" stop-color="{a1}"/><stop offset="1" stop-color="{a2}"/></linearGradient></defs>')


def _logo(slug, color, x, y, size, rx=None):
    rx = rx if rx is not None else size * .24
    pad = size * .2
    sc = (size - 2 * pad) / 24
    return (f'<g transform="translate({x:.0f},{y:.0f})"><rect width="{size}" height="{size}" rx="{rx:.0f}" fill="#fff" fill-opacity=".06" stroke="#fff" stroke-opacity=".13"/>'
            f'<g transform="translate({pad:.1f},{pad:.1f}) scale({sc:.3f})" fill="{color}"><path d="{icon(slug)}"/></g></g>')


# ---------- right-hand panels for covers (each takes the panel box x, y, w, h) ----------

def panel_bars(bars, label):
    """Vertical bars with values, e.g. [('acks=0', 27), ...]."""
    def draw(x, y, w, h):
        mx = max(v for _, v in bars); bw = 56; gap = 26
        tw = len(bars) * bw + (len(bars) - 1) * gap; bx = x + (w - tw) / 2; base = y + h - 70
        out = []
        for i, (name, v) in enumerate(bars):
            bh = (h - 140) * v / mx; xx = bx + i * (bw + gap)
            out.append(f'<rect x="{xx:.0f}" y="{base - bh:.0f}" width="{bw}" height="{bh:.0f}" rx="8" fill="url(#acc)" opacity="{1 - i * .2:.2f}"/>'
                       f'<text x="{xx + bw / 2:.0f}" y="{base - bh - 10:.0f}" text-anchor="middle" font-size="18" font-weight="700" fill="#e6e8f5">{escape(str(v))}</text>'
                       f'<text x="{xx + bw / 2:.0f}" y="{base + 24:.0f}" text-anchor="middle" font-size="14" fill="#8a8fa8" font-family="{MONO}">{escape(name)}</text>')
        out.append(f'<text x="{x + w / 2:.0f}" y="{base + 56:.0f}" text-anchor="middle" font-size="13" fill="#8a8fa8" letter-spacing="1.5">{escape(label)}</text>')
        return "".join(out)
    return draw


def panel_hbars(rows, label):
    """Horizontal bars: rows of (name, low, high, shown text). Use low == high for a single value."""
    def draw(x, y, w, h):
        mx = max(r[2] for r in rows); lw = 100; cw = w - lw - 40; rh = 92; top = y + (h - len(rows) * rh) / 2
        out = []
        for i, (name, lo, hi, txt) in enumerate(rows):
            yy = top + i * rh
            out.append(f'<text x="{x + lw:.0f}" y="{yy + 18:.0f}" font-size="15" fill="#a9adc6" font-family="{MONO}">{escape(name)}</text>'
                       f'<text x="{x + w - 40:.0f}" y="{yy + 18:.0f}" text-anchor="end" font-size="18" font-weight="700" fill="#eef0fa">{escape(txt)}</text>'
                       f'<rect x="{x + lw:.0f}" y="{yy + 30:.0f}" width="{cw:.0f}" height="34" rx="9" fill="#fff" fill-opacity=".05"/>'
                       f'<rect x="{x + lw:.0f}" y="{yy + 30:.0f}" width="{cw * lo / mx:.0f}" height="34" rx="9" fill="url(#acch)"/>')
            if hi > lo:
                out.append(f'<rect x="{x + lw + cw * lo / mx - 9:.0f}" y="{yy + 30:.0f}" width="{cw * (hi - lo) / mx + 9:.0f}" height="34" rx="9" fill="url(#acch)" opacity=".45"/>')
        out.append(f'<text x="{x + lw:.0f}" y="{top + len(rows) * rh + 22:.0f}" font-size="13" fill="#8a8fa8" letter-spacing="1.5">{escape(label)}</text>')
        return "".join(out)
    return draw


def panel_formula(main, parts, label):
    """A big formula with a small legend, e.g. 'L = λ × W'."""
    def draw(x, y, w, h):
        cx = x + w / 2
        out = [f'<rect x="{x + 20:.0f}" y="{y + 60:.0f}" width="{w - 40:.0f}" height="{h - 120:.0f}" rx="22" fill="#fff" fill-opacity=".04" stroke="#fff" stroke-opacity=".10"/>',
               f'<text x="{cx:.0f}" y="{y + 168:.0f}" text-anchor="middle" font-size="62" font-weight="750" letter-spacing="-1" fill="url(#acch)">{escape(main)}</text>']
        for i, p in enumerate(parts):
            out.append(f'<text x="{cx:.0f}" y="{y + 222 + i * 30:.0f}" text-anchor="middle" font-size="19" fill="#c9ccdf" font-family="{MONO}">{escape(p)}</text>')
        out.append(f'<text x="{cx:.0f}" y="{y + h - 30:.0f}" text-anchor="middle" font-size="13" fill="#8a8fa8" letter-spacing="1.5">{escape(label)}</text>')
        return "".join(out)
    return draw


def panel_logos(logos, label):
    """A row of large logos, e.g. the three browsers."""
    def draw(x, y, w, h):
        size = 96; gap = 22; tw = len(logos) * size + (len(logos) - 1) * gap; x0 = x + (w - tw) / 2
        out = [_logo(s, c, x0 + i * (size + gap), y + h / 2 - size / 2 - 14, size) for i, (s, c) in enumerate(logos)]
        out.append(f'<text x="{x + w / 2:.0f}" y="{y + h / 2 + size / 2 + 30:.0f}" text-anchor="middle" font-size="13" fill="#8a8fa8" letter-spacing="1.5">{escape(label)}</text>')
        return "".join(out)
    return draw


def panel_stat(big, small, label):
    """One big real number with a caption, e.g. '60+' / 'legacy Java apps'."""
    def draw(x, y, w, h):
        cx = x + w / 2
        return (f'<text x="{cx:.0f}" y="{y + h / 2 + 30:.0f}" text-anchor="middle" font-size="120" font-weight="800" letter-spacing="-4" fill="url(#acch)">{escape(big)}</text>'
                f'<text x="{cx:.0f}" y="{y + h / 2 + 70:.0f}" text-anchor="middle" font-size="20" fill="#c9ccdf">{escape(small)}</text>'
                f'<text x="{cx:.0f}" y="{y + h - 30:.0f}" text-anchor="middle" font-size="13" fill="#8a8fa8" letter-spacing="1.5">{escape(label)}</text>')
    return draw


def panel_before_after(rows, label):
    """Before → after pairs: rows of (what, before, after)."""
    def draw(x, y, w, h):
        rh = 88; top = y + (h - len(rows) * rh) / 2 - 14; mid = x + w * .47
        out = []
        for i, (what, b, a) in enumerate(rows):
            yy = top + i * rh
            if i:
                out.append(f'<path d="M{x + 20:.0f} {yy:.0f}H{x + w - 20:.0f}" stroke="#fff" stroke-opacity=".10"/>')
            out.append(f'<text x="{x + 20:.0f}" y="{yy + 28:.0f}" font-size="14" fill="#8a8fa8" font-family="{MONO}">{escape(what)}</text>'
                       f'<text x="{x + 20:.0f}" y="{yy + 66:.0f}" font-size="30" font-weight="700" fill="{spec_red}">{escape(b)}</text>'
                       f'<path d="M{mid - 22:.0f} {yy + 56:.0f}h34m-8 -7l8 7l-8 7" fill="none" stroke="#8a8fa8" stroke-width="2.5" stroke-linecap="round" stroke-linejoin="round"/>'
                       f'<text x="{mid + 36:.0f}" y="{yy + 66:.0f}" font-size="30" font-weight="700" fill="{spec_green}">{escape(a)}</text>')
        out.append(f'<text x="{x + 20:.0f}" y="{top + len(rows) * rh + 32:.0f}" font-size="13" fill="#8a8fa8" letter-spacing="1.5">{escape(label)}</text>')
        return "".join(out)
    spec_red, spec_green = "#fb8a8a", "#4ade9f"
    return draw


def panel_staircase(n, big, label):
    """n short steps, each starting where the last one ended: sequential waits adding up."""
    def draw(x, y, w, h):
        sw = (w - 40) / n; out = []
        for i in range(n):
            out.append(f'<rect x="{x + 20 + i * sw:.1f}" y="{y + 84 + i * 15:.0f}" width="{sw - 4:.1f}" height="10" rx="4" fill="url(#acch)" opacity="{.45 + .55 * i / (n - 1):.2f}"/>')
        out.append(f'<text x="{x + 20:.0f}" y="{y + 274:.0f}" font-size="46" font-weight="750" letter-spacing="-1" fill="#f2f3fb">{escape(big)}</text>'
                   f'<text x="{x + 20:.0f}" y="{y + 318:.0f}" font-size="13" fill="#8a8fa8" letter-spacing="1.5">{escape(label)}</text>')
        return "".join(out)
    return draw


def cover(spec, out):
    W, H = 1200, 400
    a1, a2 = spec["accent"]
    grid = "".join(f'<path d="M{x} 0V{H}"/>' for x in range(0, W, 40)) + "".join(f'<path d="M0 {y}H{W}"/>' for y in range(0, H, 40))
    logos = "".join(_logo(s, c, 80 + i * 76, 92, 60, 14) for i, (s, c) in enumerate(spec["logos"]))
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="{FONT}">{_defs(a1, a2, spec["bg"])}'
           f'<rect width="{W}" height="{H}" fill="url(#bg)"/><rect width="{W}" height="{H}" fill="url(#glow)"/>'
           f'<g stroke="#fff" stroke-opacity=".035">{grid}</g>{logos}'
           f'<text x="80" y="226" font-size="{spec.get("title_size", 52)}" font-weight="750" letter-spacing="-1.5" fill="#f2f3fb">{escape(spec["title"])}</text>'
           f'<text x="80" y="270" font-size="22" fill="#a9adc6">{escape(spec["subtitle"])}</text>'
           f'<rect x="80" y="300" width="64" height="4" rx="2" fill="url(#acch)"/>'
           f'{spec["panel"](760, 0, 400, H)}</svg>')
    open(out, "w").write(svg)


# ---------- hand-drawn covers (Excalidraw-like sketch, Virgil font) ----------

def _virgil_subset(text):
    """Base64 WOFF2 of the Virgil font, cut down to the characters used, for embedding in an SVG."""
    import base64, io
    from fontTools import subset
    from fontTools.ttLib import TTFont
    f = TTFont(os.path.join(TOOLS, "fonts", "Virgil-Regular.woff2"))
    sub = subset.Subsetter(subset.Options()); sub.populate(text=text + " "); sub.subset(f)
    f.flavor = "woff2"; buf = io.BytesIO(); f.save(buf)
    return base64.b64encode(buf.getvalue()).decode()


def sketch_cover(spec, out):
    """spec["sketch"]: {"shapes": [...], "labels": [(x, y, text, size, color), ...]} drawn on the right of the banner.
    Shapes: rect {x,y,w,h,fill}, cylinder {x,y,w,h,fill}, arrow {points:[[x,y],...], dash?}. Colors from the diagram palette."""
    W, H = 1200, 400
    a1, a2 = spec["accent"]
    sk = spec["sketch"]
    shapes = subprocess.check_output(["node", os.path.join(TOOLS, "sketch.js")], input=json.dumps({"seed": sk.get("seed", 7), "shapes": sk["shapes"]}), text=True)
    texts = [spec["title"], spec["subtitle"]] + [l[2] for l in sk["labels"]]
    font = _virgil_subset("".join(texts))
    labels = []
    for (x, y, t, size, color) in sk["labels"]:
        for k, line in enumerate(t.split("\n")):
            labels.append(f'<text x="{x}" y="{y + k * size * 1.15:.0f}" text-anchor="middle" font-size="{size}" fill="{color}">{escape(line)}</text>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}">'
           f'<style>@font-face{{font-family:V;src:url(data:font/woff2;base64,{font}) format("woff2")}}text{{font-family:V,"Comic Sans MS",cursive}}</style>'
           f'{_defs(a1, a2, spec["bg"])}<rect width="{W}" height="{H}" fill="url(#bg)"/><rect width="{W}" height="{H}" fill="url(#glow)"/>'
           f'<text x="70" y="190" font-size="{spec.get("title_size", 56)}" fill="#f2f3fb">{escape(spec["title"])}</text>'
           f'<text x="72" y="236" font-size="22" fill="#a9adc6">{escape(spec["subtitle"])}</text>'
           f'<path d="M72 268 q30 -6 60 0 t60 0" fill="none" stroke="url(#acch)" stroke-width="4" stroke-linecap="round"/>'
           f'{shapes}{"".join(labels)}</svg>')
    open(out, "w").write(svg)


# ---------- thumbnails: a different picture from the cover ----------

def thumb(spec, out):
    S = 240
    a1, a2 = spec["accent"]
    kind = spec["thumb"]["kind"]
    t = spec["thumb"]
    body = []
    if kind == "logos-bars":          # logos on top, small bars below
        n = len(t["logos"]); size = 72 if n > 1 else 96; gap = 14; x0 = (S - (n * size + (n - 1) * gap)) / 2
        body += [_logo(s, c, x0 + i * (size + gap), 40, size, 18) for i, (s, c) in enumerate(t["logos"])]
        mx = max(t["bars"]); bw = 26; g = 12; bx = (S - (len(t["bars"]) * bw + (len(t["bars"]) - 1) * g)) / 2
        for i, v in enumerate(t["bars"]):
            h = 62 * v / mx
            body.append(f'<rect x="{bx + i * (bw + g):.0f}" y="{204 - h:.0f}" width="{bw}" height="{h:.0f}" rx="5" fill="url(#acc)" opacity="{1 - i * .2:.2f}"/>')
    elif kind == "ring":              # one logo inside a loop arrow
        import math
        r = 82; start = -60; sweep = 290
        def pt(a): return 120 + r * math.cos(math.radians(a)), 120 + r * math.sin(math.radians(a))
        (x1, y1), (x2, y2) = pt(start), pt(start + sweep)
        body.append(f'<path d="M{x1:.1f} {y1:.1f} A{r} {r} 0 1 1 {x2:.1f} {y2:.1f}" fill="none" stroke="url(#acch)" stroke-width="10" stroke-linecap="round"/>')
        e = math.radians(start + sweep); tx, ty = -math.sin(e), math.cos(e); nx, ny = math.cos(e), math.sin(e)
        hx, hy = x2 + tx * 14, y2 + ty * 14
        body.append(f'<path d="M{hx - tx * 20 + nx * 14:.1f} {hy - ty * 20 + ny * 14:.1f} L{hx:.1f} {hy:.1f} L{hx - tx * 20 - nx * 14:.1f} {hy - ty * 20 - ny * 14:.1f}" fill="none" stroke="{a2}" stroke-width="10" stroke-linecap="round" stroke-linejoin="round"/>')
        s, c = t["logos"][0]
        body.append(_logo(s, c, 76, 76, 88, 22))
    elif kind == "dots":              # one logo above a pool of connection dots, some in use
        s, c = t["logos"][0]
        body.append(_logo(s, c, 82, 26, 76, 18))
        cols, rows, used = 8, 4, t["used"]
        for r in range(rows):
            for k in range(cols):
                i = r * cols + k
                on = i < used
                body.append(f'<circle cx="{43 + k * 22}" cy="{132 + r * 22}" r="7.5" fill="{a1 if on else "#ffffff"}" fill-opacity="{1 if on else .12}"/>')
    elif kind == "stack":             # one big logo with a row of small logos under it
        s, c = t["logos"][0]
        body.append(_logo(s, c, 72, 30, 96, 24))
        small = t["logos"][1:]; size = 46; gap = 12; x0 = (S - (len(small) * size + (len(small) - 1) * gap)) / 2
        body += [_logo(s2, c2, x0 + i * (size + gap), 158, size, 12) for i, (s2, c2) in enumerate(small)]
    elif kind == "path":              # from-logo, arrow, to-logo
        (s1, c1), (s2, c2) = t["logos"][:2]
        body.append(_logo(s1, c1, 26, 82, 76, 18))
        body.append(_logo(s2, c2, 138, 82, 76, 18))
        body.append(f'<path d="M108 120 h24 m-8 -8 l8 8 -8 8" fill="none" stroke="{a2}" stroke-width="5" stroke-linecap="round" stroke-linejoin="round"/>')
        if t.get("caption"):
            body.append(f'<text x="120" y="200" text-anchor="middle" font-size="22" font-weight="800" fill="url(#acch)" font-family="{FONT}">{escape(t["caption"])}</text>')
    elif kind == "calm":              # one logo above an incident line that spikes, then goes flat
        s, c = t["logos"][0]
        body.append(_logo(s, c, 76, 26, 88, 21))
        body.append(f'<path d="M24 196 H38 L50 142 L62 196 H70 L82 152 L94 196 H102 L112 168 L122 196 H206" fill="none" stroke="url(#acch)" stroke-width="8" stroke-linecap="round" stroke-linejoin="round"/>'
                    f'<circle cx="208" cy="196" r="9" fill="{a2}"/>')
    elif kind == "return":            # one logo above a path that goes out and comes back
        s, c = t["logos"][0]
        body.append(_logo(s, c, 76, 26, 88, 21))
        body.append(f'<path d="M44 148 H166 a24 24 0 0 1 0 48 H62 m18 -17 l-18 17 18 17" fill="none" stroke="url(#acch)" stroke-width="9" stroke-linecap="round" stroke-linejoin="round"/>')
    else:
        raise SystemExit("unknown thumb kind " + kind)
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {S} {S}">{_defs(a1, a2, spec["bg"])}'
           f'<rect width="{S}" height="{S}" fill="url(#bg)"/><rect width="{S}" height="{S}" fill="url(#glow)"/>{"".join(body)}</svg>')
    open(out, "w").write(svg)


# ---------- charts ----------

def hbar_chart(c, out):
    """Horizontal bar chart. c: title, sub, rows [(label, value, shown, color)], note,
    optional width, scale, minrows, limit (value, label) drawn as a dashed line."""
    W = c.get("width", 880); fs = c.get("scale", 1.0); rows = c["rows"]; n = max(len(rows), c.get("minrows", 0))
    extra = int(26 * fs) if c.get("limit") else 0
    rh = int(58 * fs); top = int(96 * fs) + extra; H = top + n * rh + int(50 * fs); top += (n - len(rows)) * rh // 2
    reserve = int((24 + 11 * max(len(r[2]) for r in rows)) * fs)
    mx = max([r[1] for r in rows] + [c["limit"][0] if c.get("limit") else 0]); lw = int(c.get("label_width", 170) * fs); cw = W - lw - reserve
    out_ = []
    for i, (lab, v, disp, col) in enumerate(rows):
        y = top + i * rh; w = max(cw * v / mx, 8)
        out_.append(f'<text x="{lw - 16}" y="{y + 26 * fs:.0f}" text-anchor="end" font-size="{17 * fs:.0f}" fill="#c9ccdf" font-family="{MONO}">{escape(lab)}</text>'
                    f'<rect x="{lw}" y="{y + 6 * fs:.0f}" width="{cw}" height="{30 * fs:.0f}" rx="7" fill="#fff" fill-opacity=".04"/>'
                    f'<rect x="{lw}" y="{y + 6 * fs:.0f}" width="{w:.0f}" height="{30 * fs:.0f}" rx="7" fill="{col}"/>'
                    f'<text x="{lw + w + 12:.0f}" y="{y + 27 * fs:.0f}" font-size="{18 * fs:.0f}" font-weight="700" fill="#eef0fa">{escape(disp)}</text>')
    if c.get("limit"):
        v, lab = c["limit"]; x = lw + cw * v / mx
        out_.append(f'<path d="M{x:.0f} {top - 4} V{top + len(rows) * rh}" stroke="#f87171" stroke-width="2.5" stroke-dasharray="6 5"/>'
                    f'<text x="{x:.0f}" y="{top - 12}" text-anchor="middle" font-size="{14 * fs:.0f}" font-weight="700" fill="#f87171">{escape(lab)}</text>')
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {H}" font-family="{FONT}"><rect width="{W}" height="{H}" fill="#12142a"/>'
           f'<text x="32" y="{44 * fs:.0f}" font-size="{22 * fs:.0f}" font-weight="700" fill="#eef0fa">{escape(c["title"])}</text>'
           f'<text x="32" y="{70 * fs:.0f}" font-size="{15 * fs:.0f}" fill="#8a8fa8">{escape(c["sub"])}</text>{"".join(out_)}'
           f'<text x="32" y="{H - 22 * fs:.0f}" font-size="{13 * fs:.0f}" fill="#8a8fa8">{escape(c["note"])}</text></svg>')
    open(out, "w").write(svg)


# ---------- one entry per post ----------
V, T, A, G, B, R = "#8b85ff", "#2dd4bf", "#f59e0b", "#4ade80", "#60a5fa", "#f87171"

POSTS = {
    "rescuing-a-10-year-old-java-app": {
        "title": "Rescue Before Rewrite", "subtitle": "A 10-year-old Java app, fixed on the same servers",
        "accent": ("#fb7185", "#34d399"), "bg": ("#2b0f18", "#06231c"),
        "logos": [("openjdk", "#ffffff"), ("postgresql", "#ffffff"), ("timescale", "#FDB515"), ("apachekafka", "#ffffff")],
        "panel": panel_before_after([("incidents / month", "23+", "0"), ("batch job", "7 hours", "< 15 min"), ("concurrent users", "5–30", "500+")], "SAME SERVER SIZE, BEFORE AND AFTER"),
        "thumb": {"kind": "calm", "logos": [("openjdk", "#ffffff")]},
        "charts": {
            "wan": {"title": "The same 50,000 calls, near and far", "sub": "Time spent only waiting on the network, one call after another",
                    "rows": [("WAN, 100 ms", 5000, "~1.4 hours", "#fb7185"), ("LAN, 1 ms", 50, "50 seconds", "#34d399")],
                    "note": "Calculated: calls × round trip. WAN round trips were 80–120 ms; 100 ms is used here."},
        },
    },
    "inside-a-kafka-benchmark": {
        "title": "Inside a Kafka Benchmark", "subtitle": "Throughput, latency and durability",
        "accent": (V, T), "bg": ("#14123a", "#0a1a22"),
        "logos": [("apachekafka", "#ffffff"), ("kubernetes", "#326CE5")],
        "panel": panel_bars([("acks=0", 27), ("acks=1", 17), ("acks=all", 6)], "PRODUCE MB/S · 300 B MESSAGES"),
        "thumb": {"kind": "logos-bars", "logos": [("apachekafka", "#ffffff"), ("kubernetes", "#326CE5")], "bars": [27, 17, 6]},
        "charts": {
            "durability": {"title": "The cost of durability", "sub": "Producer throughput by acks setting, 300-byte messages",
                           "rows": [("acks=0", 27, "27 MB/s", V), ("acks=1", 17, "17 MB/s", T), ("acks=all", 6, "6 MB/s", A)],
                           "note": "Demo numbers from the talk: 4 brokers in Docker on a laptop. The shape matters, not the absolute values."},
            "linger": {"title": "linger.ms: 0 → 5 ms", "sub": "Producer requests sent, same workload",
                       "rows": [("linger=0", 2800, "~2,800", A), ("linger=5", 1100, "~1,100", T)],
                       "note": "Fewer, fuller batches. p99 latency improved dramatically.", "width": 600, "scale": 1.15, "minrows": 4},
            "producers": {"title": "90 → 900 producers", "sub": "Latency relative to 90 producers",
                          "rows": [("median, 90", 1.0, "1×", V), ("median, 900", 1.6, "1.6×", V), ("p99, 90", 1.0, "1×", A), ("p99, 900", 3.0, "3×", A)],
                          "note": "Smaller batches per producer, request bursts, brokers near 100% CPU.", "width": 600, "scale": 1.15},
        },
    },
    "kafka-performance-playbook": {
        "title": "Benchmarking Kafka", "subtitle": "Measure, tune one thing, re-run",
        "accent": (A, "#fb7185"), "bg": ("#2a1708", "#1a0d1c"),
        "logos": [("apachekafka", "#ffffff"), ("kubernetes", "#326CE5"), ("prometheus", "#E6522C")],
        "panel": panel_hbars([("produce", 135, 135, "~135 MB/s"), ("consume", 400, 600, "400–600 MB/s")], "3 BROKERS · RULE OF THUMB"),
        "thumb": {"kind": "ring", "logos": [("apachekafka", "#ffffff")]},
        "charts": {
            "capacity": {"title": "Producers set the pace, consumers have headroom", "sub": "Rule-of-thumb capacity for a 3-broker cluster with TLS",
                         "rows": [("produce", 135, "~135 MB/s", A), ("consume, low", 400, "400 MB/s", "#fb7185"), ("consume, high", 600, "600 MB/s", "#fb7185")],
                         "note": "~45 MB/s produce per broker; consumers run 3–5x faster. A floor from the talk, not a promise: measure your own.", "label_width": 190},
        },
    },
    "connection-pool-sizing": {
        "title": "Pool Sizing", "subtitle": "Little's Law and the traps that drain your database",
        "accent": (G, B), "bg": ("#08261b", "#0b1530"),
        "logos": [("springboot", "#6DB33F"), ("postgresql", "#ffffff")],
        "panel": panel_formula("L = λ × W", ["100 req/s × 0.2 s", "= 20 connections"], "LITTLE'S LAW · WORKED EXAMPLE"),
        "thumb": {"kind": "dots", "logos": [("postgresql", "#ffffff")], "used": 20},
        "charts": {
            "transactional": {"title": "The @Transactional trap", "sub": "Connections needed at 100 requests per second",
                              "rows": [("naive W=10ms", 1, "1 connection", G), ("real W=190ms", 19, "19 connections", R)],
                              "note": "Two 5 ms queries plus a 180 ms API call inside the transaction: 19× under-provisioned.", "label_width": 200},
            "multiplier": {"title": "The autoscaling multiplier", "sub": "maxPoolSize = 50 per pod, database allows 500 connections",
                           "rows": [("10 pods", 500, "500", G), ("20 pods", 1000, "1,000", R)],
                           "limit": (500, "DB limit 500"),
                           "note": "The budget was divided by today's pod count. The autoscaler doubled the pods, and the connections with them."},
        },
    },
    "playwright-container": {
        "title": "Playwright in Docker", "subtitle": "Three browsers, nothing to install but Docker",
        "accent": (B, "#a78bfa"), "bg": ("#0b1a3a", "#160f2e"),
        "logos": [("docker", "#2496ED")],
        "panel": panel_logos([("googlechrome", "#ffffff"), ("firefoxbrowser", "#FF7139"), ("safari", "#ffffff")], "CHROMIUM · FIREFOX · WEBKIT"),
        "thumb": {"kind": "stack", "logos": [("docker", "#2496ED"), ("googlechrome", "#ffffff"), ("firefoxbrowser", "#FF7139"), ("safari", "#ffffff")]},
        "charts": {},
    },
    "journey-to-cloud": {
        "title": "Journey to Cloud", "subtitle": "60+ Java apps, on-prem to Azure",
        "accent": (T, B), "bg": ("#062424", "#0b1533"),
        "logos": [("jenkins", "#ffffff"), ("docker", "#2496ED"), ("kubernetes", "#326CE5")],
        "panel": panel_stat("60+", "legacy Java apps modernized", "~$800 / MONTH SAVED ON DB LICENSING"),
        "sketch": {
            "shapes": [
                {"type": "rect", "x": 560, "y": 62, "w": 170, "h": 78, "fill": "#4f46e5", "stroke": "#a5b4fc"},
                {"type": "arrow", "points": [[738, 101], [800, 101]]},
                {"type": "rect", "x": 808, "y": 62, "w": 150, "h": 78, "fill": "#0f766e", "stroke": "#5eead4"},
                {"type": "arrow", "points": [[966, 101], [1022, 101]]},
                {"type": "rect", "x": 1030, "y": 62, "w": 120, "h": 78, "fill": "#15803d", "stroke": "#86efac"},
                {"type": "cylinder", "x": 560, "y": 240, "w": 110, "h": 96, "fill": "#334155", "stroke": "#94a3b8"},
                {"type": "arrow", "points": [[678, 288], [716, 288]]},
                {"type": "cylinder", "x": 724, "y": 240, "w": 130, "h": 96, "fill": "#334155", "stroke": "#94a3b8"},
                {"type": "cylinder", "x": 900, "y": 240, "w": 96, "h": 96, "fill": "#334155", "stroke": "#94a3b8"},
                {"type": "arrow", "points": [[1004, 288], [1046, 288]]},
                {"type": "cylinder", "x": 1054, "y": 240, "w": 96, "h": 96, "fill": "#334155", "stroke": "#94a3b8"},
            ],
            "labels": [
                (645, 95, "WebSphere\n→ Liberty", 22, "#fff"),
                (883, 95, "Docker +\nJenkins", 22, "#fff"),
                (1090, 108, "AKS", 26, "#fff"),
                (615, 300, "MSSQL", 22, "#fff"),
                (789, 300, "PostgreSQL", 20, "#fff"),
                (948, 300, "NAS", 22, "#fff"),
                (1102, 300, "ADLS", 22, "#fff"),
                (707, 216, "database", 18, "#cbd5e1"),
                (1025, 216, "files", 18, "#cbd5e1"),
            ],
        },
        "thumb": {"kind": "path", "logos": [("docker", "#2496ED"), ("kubernetes", "#326CE5")], "caption": "60+ apps"},
        "charts": {
            "java-heap": {"title": "Heap in use", "sub": "JConsole, end of the test run",
                          "rows": [("Java 8", 1700, "1.7 GB", A), ("Java 17", 749, "749 MB", T), ("Java 21", 614, "614 MB", T)],
                          "note": "One app, same code, same integration tests.", "width": 600, "scale": 1.15, "label_width": 110},
            "java-cpu": {"title": "CPU", "sub": "JConsole, last reading of the test run",
                         "rows": [("Java 8", 6.9, "6.9%", A), ("Java 17", 9.5, "9.5%", A), ("Java 21", 1.8, "1.8%", T)],
                         "note": "A single reading per run, so treat it as a hint.", "width": 600, "scale": 1.15, "label_width": 110},
        },
    },
    "one-app-back-on-prem": {
        "title": "Back On-Prem", "subtitle": "Why one app left the cloud, and the rest stayed",
        "accent": ("#ff6b6b", "#a78bfa"), "bg": ("#2a0d16", "#170f33"),
        "logos": [("kubernetes", "#326CE5"), ("redhatopenshift", "#EE0000")],
        "panel": panel_staircase(10, "40 × 20 ms", "= 800 MS PER PAGE · ILLUSTRATIVE"),
        "thumb": {"kind": "return", "logos": [("redhatopenshift", "#EE0000")]},
        "charts": {
            "chatty": {"title": "Why chatty apps hurt in the cloud", "sub": "Extra time per page when each database round trip gets 20 ms slower",
                       "rows": [("1 call", 20, "+20 ms", T), ("10 calls", 200, "+200 ms", A), ("40 calls", 800, "+800 ms", R)],
                       "note": "Illustrative: sequential calls pay the extra round trip every time, 40 × 20 ms ≈ 800 ms."},
        },
    },
}


def make(slug):
    spec = POSTS[slug]
    d = os.path.join(ROOT, "posts", "img", slug); os.makedirs(d, exist_ok=True)
    (sketch_cover if spec.get("sketch") else cover)(spec, os.path.join(d, "cover.svg"))
    thumb(spec, os.path.join(d, "thumb.svg"))
    for name, c in spec.get("charts", {}).items():
        hbar_chart(c, os.path.join(d, name + ".svg"))
    print("wrote", os.path.relpath(d, ROOT))


if __name__ == "__main__":
    if len(sys.argv) != 2 or (sys.argv[1] != "all" and sys.argv[1] not in POSTS):
        raise SystemExit("usage: post_images.py <slug>|all\nposts: " + ", ".join(POSTS))
    for s in (POSTS if sys.argv[1] == "all" else [sys.argv[1]]):
        make(s)

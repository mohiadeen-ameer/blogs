#!/usr/bin/env python3
"""Diagrams for posts/rescuing-a-10-year-old-java-app.md.
Run: python3 tools/rescue_diagrams.py

One visual rule: grey is structure, red is where it hurt, green is what changed.
Drawn 680 wide with large text so labels stay readable on a phone."""
import os
from html import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
OUT = os.path.join(ROOT, "posts", "img", "rescuing-a-10-year-old-java-app")
FONT = "Inter,-apple-system,BlinkMacSystemFont,'Segoe UI',sans-serif"
W = 680
INK, SUB, LINE, BOX = "#eef0fa", "#a3a8c0", "#4a4f70", "#1b1e38"
RED, GREEN = "#fb7185", "#34d399"


def text(x, y, s, size=17, fill=INK, weight=400, anchor="start"):
    return f'<text x="{x}" y="{y}" font-size="{size}" fill="{fill}" font-weight="{weight}" text-anchor="{anchor}">{escape(s)}</text>'


def rect(x, y, w, h, fill=BOX, stroke=LINE, rx=6, dash="", sw=1.5):
    d = f' stroke-dasharray="{dash}"' if dash else ""
    return f'<rect x="{x}" y="{y}" width="{w}" height="{h}" rx="{rx}" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"{d}/>'


def line(d, stroke=SUB, sw=2, arrow=True, dash=""):
    m = {SUB: "g", RED: "r", GREEN: "k"}[stroke]
    return (f'<path d="{d}" fill="none" stroke="{stroke}" stroke-width="{sw}"' + (f' stroke-dasharray="{dash}"' if dash else "")
            + (f' marker-end="url(#{m})"' if arrow else "") + "/>")


def node(x, y, w, h, title, sub="", stroke=LINE):
    cx = x + w / 2
    if not sub:
        return rect(x, y, w, h, stroke=stroke) + text(cx, y + h / 2 + 6, title, 17, INK, 600, "middle")
    return rect(x, y, w, h, stroke=stroke) + text(cx, y + h / 2 - 4, title, 17, INK, 600, "middle") + text(cx, y + h / 2 + 18, sub, 15, SUB, 400, "middle")


def save(name, h, title, body, out=OUT):
    marks = "".join(f'<marker id="{i}" viewBox="0 0 10 10" refX="9" refY="5" markerWidth="6" markerHeight="6" orient="auto-start-reverse"><path d="M0 0L10 5L0 10z" fill="{c}"/></marker>'
                    for i, c in (("g", SUB), ("r", RED), ("k", GREEN)))
    hatch = f'<pattern id="h" width="8" height="8" patternUnits="userSpaceOnUse" patternTransform="rotate(45)"><rect width="8" height="8" fill="{RED}" fill-opacity=".18"/><path d="M0 0V8" stroke="{RED}" stroke-width="3"/></pattern>'
    svg = (f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 {W} {h}" font-family="{FONT}"><defs>{marks}{hatch}</defs>'
           f'<rect width="{W}" height="{h}" fill="#12142a"/>{text(30, 44, title, 22, INK, 700)}{"".join(body)}</svg>')
    open(os.path.join(out, name + ".svg"), "w").write(svg)


def waves():
    b = [f'<path d="M44 96V416" stroke="{LINE}" stroke-width="2"/>']
    rows = [("Wave 1", "Days 1–3", "Stop the outages", ["Close every connection", "Pool size 10 → 150", "5-minute query timeout"], RED),
            ("Wave 2", "Weeks 1–4", "Fix the causes", ["App moves next to the database", "Batch starts when the file lands", "One table → monthly chunks", "8-year retention rule"], "#fbbf24"),
            ("Wave 3", "Months 1–6", "Stop it coming back", ["Parallel record processing", "Kafka for file uploads", "Modular monolith", "CI/CD, tests and scanning"], GREEN)]
    y = 76
    for w, when, goal, items, c in rows:
        h = 42 + len(items) * 26
        b += [f'<circle cx="44" cy="{y + 20}" r="8" fill="#12142a" stroke="{c}" stroke-width="4"/>',
              text(70, y + 26, w, 19, INK, 700), text(70, y + 50, when, 16, SUB), text(232, y + 26, goal, 19, INK, 700)]
        b += [text(232, y + 54 + i * 26, t, 17, SUB) for i, t in enumerate(items)]
        y += h + 36
    save("waves", y - 4, "Three waves, in order of urgency", b)


def cascade():
    steps = [("A user runs a date-range report", "on a table with 2.4 million rows", 1),
             ("The index doesn't fit in memory", "~5 GB, so Postgres keeps going to disk", 1),
             ("The query keeps its connection", "for 20 minutes or more", 2),
             ("Other requests use up the pool", "10 connections, then everyone queues", 10),
             ("Waiting threads fill the heap", "each one holding on to its request", 10),
             ("Out of memory", "one bad report, full outage", 10)]
    b = [text(650, 76, "connections in use", 15, SUB, 400, "end")]
    y = 92
    for i, (t, s, used) in enumerate(steps):
        last = i == len(steps) - 1
        b.append(rect(30, y, 430, 66, "#3a1524" if last else BOX, RED if last else LINE))
        b += [text(52, y + 29, t, 18, INK, 600), text(52, y + 52, s, 16, "#f3b6c0" if last else SUB)]
        for k in range(10):
            on = k < used
            b.append(f'<rect x="{510 + (k % 5) * 28}" y="{y + 9 + (k // 5) * 26}" width="21" height="21" rx="3" fill="{RED if on else "none"}" stroke="{RED if on else LINE}" stroke-width="1.5"/>')
        if not last:
            b.append(line(f"M245 {y + 66}V{y + 90}"))
        y += 92
    b.append(text(30, y + 8, "Squares show a pool of 10. The fill is illustrative; the sequence is what happened.", 15, SUB))
    save("cascade", y + 30, "How one slow report took everyone down", b)


def schedule():
    def X(h): return 40 + h * 30          # hours after 4 PM
    b = []
    for h, l in ((0, "4 PM"), (4, "8 PM"), (8, "12 AM"), (12, "4 AM"), (16, "8 AM"), (20, "12 PM")):
        b += [f'<path d="M{X(h)} 92V402" stroke="{LINE}" stroke-opacity=".6"/>', text(X(h), 80, l, 15, SUB, 400, "middle")]
    def lane(y, name):
        b.append(text(40, y, name, 17, INK, 700))
    lane(122, "Before: fixed 11 PM start")
    b += [rect(X(7), 136, 210, 36, "#4a2030", RED, 4), text(X(7) + 105, 160, "batch, 7 hours", 16, INK, 600, "middle"),
          rect(X(14), 136, 120, 36, "url(#h)", RED, 4), text(X(14) - 8, 200, "bad nights ran to 9–10 AM", 15, RED, 600, "end") ,
          rect(X(16), 182, 120, 36, "#2a2e50", SUB, 4), text(X(18) + 30, 206, "users", 16, INK, 600, "middle"),
          f'<rect x="{X(16)}" y="130" width="60" height="94" fill="none" stroke="{RED}" stroke-width="2" stroke-dasharray="5 4"/>',
          text(X(18), 246, "deadlocks", 15, RED, 700, "end")]
    lane(290, "After: starts when the file arrives")
    b += [rect(X(0), 304, 360, 36, "none", GREEN, 4, "5 5"), f'<rect x="{X(0)}" y="304" width="8" height="36" rx="2" fill="{GREEN}"/>',
          text(X(0) + 20, 328, "under 15 min, in a 12-hour window", 16, INK, 600),
          rect(X(16), 350, 120, 36, "#2a2e50", SUB, 4), text(X(16) + 60, 374, "users", 16, INK, 600, "middle")]
    b.append(text(40, 428, "Times in PST. Bars are to scale.", 15, SUB))
    save("schedule", 450, "When the batch ran, and who it ran into", b)


def chunks():
    b = [text(30, 84, "Before: every operation hits the whole table", 17, INK, 700)]
    for x, l in ((110, "INSERT"), (340, "REPORT"), (570, "DELETE")):
        b += [text(x, 116, l, 16, RED, 700, "middle"), line(f"M{x} 124V150", RED)]
    b += [rect(30, 154, 620, 66, "#3a1524", RED), text(340, 182, "batch_data: 2.4 million rows, one table", 17, INK, 600, "middle"),
          text(340, 205, "~5 GB index, mostly on disk", 16, "#f3b6c0", 400, "middle")]
    b.append(text(30, 272, "After: each one touches only its own months", 17, INK, 700))
    base, n, w, g = 430, 12, 42, 10.5
    def cx(i): return 30 + i * (w + g)
    for i in range(n):
        raw = i >= n - 3; active = i == n - 1; old = i == 0; read = i in (4, 5, 6)
        h = 84 if raw else 22
        b.append(rect(round(cx(i), 1), base - h, w, h, "#173a38" if active else ("#2c3157" if read else BOX), GREEN if active or read else LINE, 3, "4 4" if old else ""))
    c = lambda i: round(cx(i) + w / 2, 1)
    b += [text(c(0) - 21, 346, "RETENTION", 16, GREEN, 700), text(c(0) - 21, 366, "drops a month", 15, SUB), line(f"M{c(0)} 376V402", GREEN),
          text(c(5), 346, "REPORT", 16, GREEN, 700, "middle"), text(c(5), 366, "reads 3 months", 15, SUB, 400, "middle"),
          line(f"M{c(4)} 394V384H{c(6)}V394", GREEN, 2, False),
          text(c(11) + 21, 308, "INSERT", 16, GREEN, 700, "end"), line(f"M{c(11)} 316V342", GREEN)]
    b += [line(f"M{cx(0)} 442V450H{cx(8) + w}V442", SUB, 1.5, False), text((cx(0) + cx(8) + w) / 2, 474, "older than 3 months: compressed", 16, SUB, 400, "middle"),
          line(f"M{cx(9)} 442V450H{cx(11) + w}V442", SUB, 1.5, False), text((cx(9) + cx(11) + w) / 2, 474, "recent: raw rows", 16, SUB, 400, "middle")]
    b.append(text(30, 512, "One block = one month. Twelve drawn for space.", 15, SUB))
    save("chunks", 534, "One big table, cut into months", b)


def upload():
    b = [text(30, 86, "Before: the request waits for the whole file", 17, INK, 700)]
    def lab(y, t): return text(30, y, t, 16, SUB)
    b += [lab(126, "User"), rect(130, 106, 400, 30, "url(#h)", RED, 4), text(544, 127, "timeout", 16, RED, 700),
          lab(172, "App"), rect(130, 152, 520, 30, "#2a2e50", SUB, 4), text(390, 173, "reading and inserting rows", 16, INK, 600, "middle"),
          text(130, 212, "The user retries, and the same file is processed twice.", 16, RED)]
    b.append(f'<path d="M30 240H650" stroke="{LINE}"/>')
    b += [text(30, 276, "After: the request only hands the file over", 17, INK, 700),
          lab(316, "User"), rect(130, 296, 44, 30, "#173a38", GREEN, 4), text(186, 317, "202 Accepted", 16, GREEN, 700),
          lab(362, "Kafka"), rect(152, 342, 44, 30, "#173a38", GREEN, 4), text(208, 363, "file-upload-events", 16, SUB),
          lab(408, "Consumer"), rect(196, 388, 400, 30, "#2a2e50", SUB, 4), text(396, 409, "reading and inserting rows", 16, INK, 600, "middle"),
          line("M163 326V340", GREEN), line("M185 372V403H194", GREEN),
          line("M596 403H622V312H610", GREEN), text(602, 317, "done, user notified", 16, GREEN, 700, "end")]
    b += [line("M130 444H650", SUB, 1.5), text(650, 468, "time", 15, SUB, 400, "end"), text(30, 468, "Not to scale.", 15, SUB)]
    save("upload", 490, "What happens when someone uploads a file", b)


def architecture():
    b = [text(30, 86, "Before", 17, INK, 700),
         node(30, 104, 120, 60, "Users"), node(30, 186, 120, 60, "Files"),
         node(220, 130, 160, 90, "Java app", "data center West"), node(490, 130, 160, 90, "PostgreSQL", "data center East"),
         line("M150 134H185V158H218"), line("M150 216H185V192H218"),
         line("M380 175H488", RED, 3), text(435, 162, "WAN", 16, RED, 700, "middle"), text(435, 200, "80–120 ms", 16, RED, 600, "middle"),
         text(570, 244, "one table, never trimmed", 15, SUB, 400, "middle"),
         f'<path d="M30 272H650" stroke="{LINE}"/>',
         text(30, 308, "After", 17, INK, 700),
         node(30, 341, 120, 60, "Users"), node(220, 326, 160, 90, "Java app", "data center East", GREEN), node(490, 326, 160, 90, "PostgreSQL", "data center East", GREEN),
         line("M150 371H218"), line("M380 371H488", GREEN, 3), text(435, 358, "LAN", 16, GREEN, 700, "middle"), text(435, 396, "< 1 ms", 16, GREEN, 600, "middle"),
         node(30, 490, 120, 60, "Files"), node(190, 490, 140, 60, "Azure Function", "file arrives", GREEN), node(370, 490, 100, 60, "Kafka", "topic", GREEN), node(510, 490, 140, 60, "Consumer", "writes rows", GREEN),
         line("M150 520H188"), line("M330 520H368"), line("M470 520H508"), line("M570 490V418"),
         text(556, 444, "monthly chunks,", 15, SUB, 400, "end"), text(556, 464, "compressed after 3 months", 15, SUB, 400, "end")]
    save("architecture", 580, "The system, before and after", b)


if __name__ == "__main__":
    os.makedirs(OUT, exist_ok=True)
    for f in (waves, cascade, schedule, chunks, upload, architecture):
        f()
    print("wrote diagrams to", os.path.relpath(OUT, ROOT))

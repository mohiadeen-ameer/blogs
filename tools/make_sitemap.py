#!/usr/bin/env python3
"""Rebuild sitemap.xml from posts.json. Run after adding, changing or publishing a post:
    python3 tools/make_sitemap.py
Drafts are left out. lastmod is the date of the last commit that touched the page."""
import json, os, subprocess
from xml.sax.saxutils import escape

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
BASE = "https://mohiadeen-ameer.com/blogs/"


def last_commit(*paths):
    out = subprocess.run(["git", "log", "-1", "--format=%cs", "--", *paths], cwd=ROOT, capture_output=True, text=True).stdout.strip()
    return out or None


posts = [p for p in json.load(open(os.path.join(ROOT, "posts.json"))) if not p.get("draft")]
urls = [(BASE, last_commit("index.html", "posts.json")), (BASE + "about.html", last_commit("about.html"))]
for p in posts:
    urls.append((BASE + "post.html?p=" + p["slug"], last_commit("posts/" + p["slug"] + ".md") or p["date"]))

lines = ['<?xml version="1.0" encoding="UTF-8"?>', '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">']
for loc, mod in urls:
    lines.append("  <url><loc>" + escape(loc) + "</loc>" + ("<lastmod>" + mod + "</lastmod>" if mod else "") + "</url>")
lines.append("</urlset>")
open(os.path.join(ROOT, "sitemap.xml"), "w").write("\n".join(lines) + "\n")
print("sitemap.xml:", len(urls), "URLs")

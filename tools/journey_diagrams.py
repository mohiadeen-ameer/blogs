#!/usr/bin/env python3
"""Diagrams for posts/journey-to-cloud.md and posts/one-app-back-on-prem.md.
Run: python3 tools/journey_diagrams.py   (same style and helpers as rescue_diagrams.py)"""
import os
from rescue_diagrams import ROOT, INK, SUB, LINE, BOX, RED, GREEN, text, rect, line, node, save

JOURNEY = os.path.join(ROOT, "posts", "img", "journey-to-cloud")
ONPREM = os.path.join(ROOT, "posts", "img", "one-app-back-on-prem")


def rule(y):
    return f'<path d="M30 {y}H650" stroke="{LINE}"/>'


def route():
    rows = [("Build", "Scripts, JARs in /lib", "Maven and Git"),
            ("Release", "Manual deployments", "Jenkins with security gates"),
            ("App server", "WebSphere", "Open Liberty"),
            ("Java", "8", "17, then 21"),
            ("Runtime", "On-prem servers", "Docker on AKS"),
            ("Database", "SQL Server", "PostgreSQL"),
            ("Files", "NAS share", "Azure Data Lake Storage")]
    b = [text(150, 84, "On-prem", 16, SUB, 600), text(408, 84, "Azure", 16, GREEN, 600)]
    y = 100
    for what, old, new in rows:
        b += [rule(y), text(30, y + 34, what, 16, SUB), text(150, y + 34, old, 17, INK),
              line(f"M352 {y + 28}H390", GREEN), text(408, y + 34, new, 17, INK, 600)]
        y += 54
    save("route", y + 10, "What moved, layer by layer", b, JOURNEY)


def pipeline():
    b = [node(30, 76, 180, 56, "Git checkout"), node(250, 76, 180, 56, "Maven build"), node(470, 76, 180, 56, "JUnit tests"),
         line("M210 104H248"), line("M430 104H468"), line("M560 132V170H340V190")]
    gates = [("OWASP check", "Any known CVEs in our libraries?"), ("Nexus IQ", "Do the libraries meet policy?"),
             ("SonarQube", "Is the new code good enough?"), ("WhiteHat", "Any security holes in our own code?"),
             ("Image scan", "Is the Docker image clean?")]
    b += [rect(30, 194, 620, 232, "#16193a", GREEN), text(52, 224, "Security and quality gates", 17, GREEN, 700)]
    for i, (n, q) in enumerate(gates):
        b += [text(52, 260 + i * 36, n, 17, INK, 600), text(210, 260 + i * 36, q, 17, SUB)]
    b += [line("M340 426V452"), node(200, 456, 280, 60, "Approval", "a person, with a change number"),
          line("M340 516V542"), node(200, 546, 280, 60, "Artifactory", "every version kept"),
          line("M340 606V632", GREEN), node(200, 636, 280, 56, "Production", stroke=GREEN),
          line("M200 664H115V576H198", RED, 2, True, "6 5"), text(30, 548, "roll back to the", 15, RED, 600), text(30, 568, "last good one", 15, RED, 600)]
    save("pipeline", 716, "From commit to production", b, JOURNEY)


def platform():
    b = [node(30, 130, 110, 60, "Users"), node(30, 262, 110, 60, "Pipeline", "Helm"),
         rect(186, 76, 464, 276, "#16193a", LINE), text(206, 104, "AKS", 17, INK, 700), text(250, 104, "pod-to-pod traffic denied by default", 15, SUB),
         node(206, 130, 110, 60, "Service")]
    b += [line("M140 160H204"), line("M316 160H368")]
    b += [rect(372, 122, 258, 76, "#12142a", LINE, 6, "5 4")]
    for i in range(3):
        b.append(node(384 + i * 80, 134, 74, 52, "Liberty", stroke=GREEN))
    b += [node(372, 262, 258, 60, "ConfigMaps and Secrets", "as environment variables"), line("M501 262V200"), line("M140 292H184")]
    b += [line("M260 352V398"), line("M418 352V398"), line("M576 352V398"),
          node(190, 402, 140, 60, "PostgreSQL", "data"), node(348, 402, 140, 60, "ADLS", "files"), node(506, 402, 144, 60, "Grafana", "metrics and logs")]
    save("platform", 486, "One app, running on AKS", b, JOURNEY)


def hops():
    b = [text(30, 86, "On-prem: everything in one network", 17, INK, 700),
         node(30, 104, 130, 64, "Users", "intranet"), node(275, 104, 130, 64, "App"), node(520, 104, 130, 64, "Data"),
         line("M160 136H273", GREEN), line("M405 136H518", GREEN), rule(198),
         text(30, 234, "On AKS: two trips across the WAN", 17, INK, 700),
         node(30, 290, 130, 64, "Users", "intranet"), node(275, 290, 130, 64, "App", "Azure", RED), node(520, 290, 130, 64, "Data", "on-prem"),
         line("M160 322H273", RED, 3), line("M405 322H518", RED, 3),
         text(217, 308, "WAN", 15, RED, 700, "middle"), text(462, 308, "WAN", 15, RED, 700, "middle"),
         text(217, 268, "every click", 15, SUB, 400, "middle"), text(462, 268, "every query", 15, SUB, 400, "middle"), rule(388),
         text(30, 424, "On OpenShift: back in one network, still on Kubernetes", 17, INK, 700),
         node(30, 442, 130, 64, "Users", "intranet"), node(275, 442, 130, 64, "App", "OpenShift", GREEN), node(520, 442, 130, 64, "Data", "on-prem"),
         line("M160 474H273", GREEN), line("M405 474H518", GREEN)]
    save("hops", 532, "Where the app sat, and what each request crossed", b, ONPREM)


if __name__ == "__main__":
    route(); pipeline(); platform(); hops()
    print("wrote journey diagrams")

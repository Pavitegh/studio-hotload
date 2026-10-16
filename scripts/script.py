#!/usr/bin/env python3
"""Step 2: one readable script of everything that was said, across every file.

  $PY script.py <work>/media.json

Each group's words come from its best audio (the separate mic if there is one), placed on the
group's reference clock, so a line's times are the same for every angle in that group.
Writes <work>/script.md (read this to decide the edit) and <work>/script.json (every word:
group, s, e on the reference clock, global index). Flags repeated lines both inside one file
(restarts) and across files (the same line recorded again in another take): by default the
later attempt is the keeper, the way people re-record.
"""
import re
import sys
from pathlib import Path

from shared import THE, load, save

sys.path.insert(0, str(THE))
from retakes import find_restarts  # noqa: E402

media = load(sys.argv[1])
work = Path(media["work"])
clips = {c["id"]: c for c in media["clips"]}

words, md = [], []
for g in media["groups"]:
    voice = clips[g["voice"]]
    off = next(m["offset"] for m in g["members"] if m["clip"] == voice["id"])
    ws = load(voice["words"])["words"] if voice.get("words") else []
    angles = ", ".join(g["angles"]) or "audio only"
    md.append(f"## {g['id']}  ({clips[g['reference']]['duration']:.1f}s · angles: {angles} · voice: {voice['id']})\n")
    line, prev_e = [], None
    for w in ws:
        item = {"i": len(words), "group": g["id"], "w": w["w"], "s": round(w["s"] + off, 3), "e": round(w["e"] + off, 3)}
        if line and (item["s"] - prev_e > 0.6):
            md.append(f"- [{line[0]['s']:.2f}-{line[-1]['e']:.2f}] {' '.join(x['w'] for x in line)}  `#{line[0]['i']}-{line[-1]['i']}`")
            md.append(f"  - ~ pause {item['s'] - prev_e:.1f}s ~")
            line = []
        words.append(item)
        line.append(item)
        prev_e = item["e"]
        if re.search(r"[.?!]$", w["w"]):
            md.append(f"- [{line[0]['s']:.2f}-{line[-1]['e']:.2f}] {' '.join(x['w'] for x in line)}  `#{line[0]['i']}-{line[-1]['i']}`")
            line = []
    if line:
        md.append(f"- [{line[0]['s']:.2f}-{line[-1]['e']:.2f}] {' '.join(x['w'] for x in line)}  `#{line[0]['i']}-{line[-1]['i']}`")
    md.append("")

# restarts and cross-file repeats on one virtual clock (groups laid end to end, 10 s apart)
virtual, base = [], 0.0
for g in media["groups"]:
    gw = [w for w in words if w["group"] == g["id"]]
    for w in gw:
        virtual.append({"w": w["w"], "s": w["s"] + base, "e": w["e"] + base})
    base += clips[g["reference"]]["duration"] + 10
hits = find_restarts(virtual, lookback=400)
md.append("## Repeated lines\n")
if not hits:
    md.append("None found. Still read the script: a reworded retake can slip through.\n")
for a, b in hits:
    wa, wb = words[a], words[b]
    where = "same file (restart)" if wa["group"] == wb["group"] else f"another take ({wa['group']} -> {wb['group']})"
    md.append(f"- {where}: earlier `#{a}` {wa['group']} {wa['s']:.2f}s \"{' '.join(w['w'] for w in words[a:b])[:70]}\""
              f" -> later `#{b}` {wb['group']} {wb['s']:.2f}s \"{' '.join(w['w'] for w in words[b:b + 10])[:70]}...\"")

save(work / "script.json", {"words": words})
(work / "script.md").write_text("# Script\n\nTimes are on each group's reference clock. `#n` = word index in script.json.\n\n"
                                + "\n".join(md) + "\n")
print("\n".join(md))
print(f"-> {work}/script.md")

#!/usr/bin/env python3
"""Step 6: render the final video with Studio's own engine, then check it.

  $PY render.py <project dir or name> <out.mp4> [--quality delivery|draft] [--fast]

Uses the same `hyperframes` the Studio app bundles (so the render matches Studio's export),
renders from a temporary mirror of the project (the project's own folders are left alone),
at low priority with two Chrome workers, then runs talking-head-edit's qa.py on the result:
black frames and edges, first frame, HDR output, audio/video length, loudness and true peak.
Studio's own Export button renders the same project; use whichever is handier.
"""
import argparse
import html
import json
import re
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from shared import APP_OWNED, COOL, PY, STUDIO_HOME, THE, hyperframes

ap = argparse.ArgumentParser()
ap.add_argument("project")
ap.add_argument("out")
ap.add_argument("--quality", default="delivery", choices=["delivery", "draft", "looks"])
ap.add_argument("--fast", action="store_true", help="auto workers instead of 2")
args = ap.parse_args()
proj = Path(args.project).expanduser()
proj = proj if proj.is_absolute() else STUDIO_HOME / args.project
out = Path(args.out).expanduser().resolve()
out.parent.mkdir(parents=True, exist_ok=True)
env = {**os.environ, "HYPERFRAMES_SKIP_SKILLS": "1"}


def keep_chosen_angle_only(mirror):
    """In the render copy only: drop every angle a multicam card is not showing, so the render
    decodes one camera per section instead of all of them. The Studio project keeps them all."""
    index = (mirror / "index.html").read_text()
    count = 0
    for m in re.finditer(r'<div[^>]*\bid="(?:el-)?(cut-[^"]+)"[^>]*>', index):     # "el-" before 0.8.200
        cid, tag = m.group(1), m.group(0)
        vals = re.search(r"data-variable-values=(\"([^\"]*)\"|'([^']*)')", tag)
        card = mirror / "compositions" / f"{cid}.html"
        if not vals or not card.exists():
            continue
        angle = json.loads(html.unescape(vals.group(2) or vals.group(3))).get("angle")
        text = card.read_text()
        rule = re.search(r"@container style\(--angle: " + re.escape(str(angle)) + r"\) \{ #\S+ #(\S+) \{", text)
        if not rule:
            continue
        keep = rule.group(1)
        lines = text.splitlines(keepends=True)
        out = [l for l in lines if "<video " not in l or f'id="{keep}"' in l]
        if len(out) < len(lines):
            card.write_text("".join(out))
            count += 1
    return count


with tempfile.TemporaryDirectory() as tmp:
    mirror = Path(tmp) / proj.name
    mirror.mkdir()
    for p in proj.iterdir():
        if p.name in APP_OWNED:
            continue
        if p.is_dir() and p.name == "assets":
            (mirror / "assets").mkdir()
            for a in p.iterdir():
                os.symlink(a.resolve(), mirror / "assets" / a.name)
        elif p.is_dir():
            shutil.copytree(p, mirror / p.name)
        else:
            shutil.copy2(p, mirror / p.name)
    trimmed = keep_chosen_angle_only(mirror)
    if trimmed:
        print(f"rendering only the chosen angle in {trimmed} multicam card(s)")
    cmd = COOL + hyperframes() + ["render", str(mirror), "-o", str(out), "-q", args.quality] + ([] if args.fast else ["-w", "2"])
    res = subprocess.run(cmd, capture_output=True, text=True, env=env)
    log = res.stdout + res.stderr
    print("\n".join(l for l in log.splitlines() if any(k in l for k in ("rendered in", "HDR", "SDR", "rror"))))
    if res.returncode:
        raise SystemExit(log[-3000:])

qa = out.parent / f"{out.stem}-qa"
subprocess.run([str(PY), str(THE / "qa.py"), str(out), "--out", str(qa)])
print(f"-> {out}\n   look at {qa}/first.jpg and {qa}/sheet.jpg before calling it done")

#!/usr/bin/env python3
"""Check a hot-loaded Studio project with Studio's own engine, without touching it.

  $PY check.py <project dir or name> [--at 1.5,6,11] [--out <dir>]

`hyperframes check` writes reports into the project's .hyperframes folder, which belongs to the
app, so this runs on a temporary mirror (HTML copied, assets linked). Prints the check summary,
the timeline rows, and with --at saves snapshot frames (and a contact sheet) to --out.
"""
import argparse
import os
import shutil
import subprocess
import tempfile
from pathlib import Path

from shared import APP_OWNED, STUDIO_HOME, hyperframes

ap = argparse.ArgumentParser()
ap.add_argument("project")
ap.add_argument("--at")
ap.add_argument("--out")
args = ap.parse_args()
proj = Path(args.project).expanduser()
proj = proj if proj.is_absolute() else STUDIO_HOME / args.project
env = {**os.environ, "HYPERFRAMES_SKIP_SKILLS": "1"}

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
    hf = hyperframes()
    res = subprocess.run(hf + ["check", str(mirror)], capture_output=True, text=True, env=env)
    lines = [l for l in (res.stdout + res.stderr).splitlines()
             if any(k in l for k in ("error(s)", "✗", "⚠", "Check passed", "Check failed"))]
    print("\n".join(lines) or (res.stdout + res.stderr)[-2000:])
    print(subprocess.run(hf + ["timeline", str(mirror)], capture_output=True, text=True, env=env).stdout)
    if args.at:
        out = Path(args.out or proj.parent / f"{proj.name}-snapshots").expanduser()
        r = subprocess.run(hf + ["snapshot", str(mirror), "--at", args.at, "--no-end", "--describe", "false", "-o", str(out)],
                           capture_output=True, text=True, env=env)
        print(f"snapshots -> {out}" if r.returncode == 0 else r.stdout[-1500:] + r.stderr[-1500:])

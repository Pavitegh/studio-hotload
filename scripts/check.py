#!/usr/bin/env python3
"""Check a hot-loaded Studio project with Studio's own engine, without touching it.

  $PY check.py <project dir or name> [--at 1.5,6,11] [--out <dir>]

`hyperframes check --json` is the gate (lint, runtime, layout, contrast, craft in one run; the
old lint/validate/inspect are folded into it). It writes reports into the project's .hyperframes
folder, which belongs to the app, so this runs on a temporary mirror (HTML copied, assets
linked). Prints every error and warning, the timeline rows, and with --at saves snapshot frames
(and a contact sheet) to --out. Exits 1 when check reports an error.
"""
import argparse
import json
import os
import shutil
import subprocess
import sys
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
    res = subprocess.run(hf + ["check", str(mirror), "--json"], capture_output=True, text=True, env=env)
    try:
        rep = json.loads(res.stdout[res.stdout.index("{"):])
    except ValueError:
        sys.exit("check did not return JSON:\n" + (res.stdout + res.stderr)[-2000:])
    errors = 0
    for part in ("lint", "runtime", "layout", "motion", "contrast", "craft"):
        for f in (rep.get(part) or {}).get("findings", []):
            if f.get("severity") not in ("error", "warning"):
                continue
            errors += f["severity"] == "error"
            where = Path(f.get("sourceFile") or f.get("file") or "").name or f.get("selector") or ""
            print(f"  {f['severity']:7} {part}/{f.get('code')} {where}: {f.get('message', '')[:240]}")
            if f.get("fixHint"):
                print(f"          fix: {f['fixHint'][:240]}")
    if rep.get("browserSkipped"):
        print("  browser checks did not run (fix the lint errors first): layout and contrast are unchecked")
    print(f"check {'passed' if rep.get('ok') else 'FAILED'}: {errors} error(s)")
    print(subprocess.run(hf + ["timeline", str(mirror)], capture_output=True, text=True, env=env).stdout)
    if args.at:
        out = Path(args.out or proj.parent / f"{proj.name}-snapshots").expanduser()
        r = subprocess.run(hf + ["snapshot", str(mirror), "--at", args.at, "--no-end", "--describe", "false", "-o", str(out)],
                           capture_output=True, text=True, env=env)
        print(f"snapshots -> {out}" if r.returncode == 0 else r.stdout[-1500:] + r.stderr[-1500:])
    sys.exit(0 if rep.get("ok") else 1)

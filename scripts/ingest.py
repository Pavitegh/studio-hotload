#!/usr/bin/env python3
"""Step 1: understand a footage dump (takes, angles, separate mic audio, b-roll, images).

  $PY ingest.py <footage folder> [--work <dir>] [--language en] [--no-transcribe]

For every media file: probe it, make an SDR copy of HDR video (iPhone HLG), transcribe it
(word-timed, via talking-head-edit), and find which files recorded the SAME moment by matching
their sound. Those form a group: one take seen from several angles, plus any separate mic.

Writes <work>/media.json (default work dir: <footage>/_hotload):
  clips:  id, path, src (what the project uses), kind video|audio|image, duration, size, fps,
          has_audio, hdr, created, words (path to words.json)
  groups: id, members [{clip, offset}], reference, angles [video clip ids], voice (best audio)
          offset = where the member's t=0 falls on the reference clip's clock (seconds)
Prints one line per group so you can check the grouping before deciding anything.
"""
import argparse
import re
import subprocess
from pathlib import Path

import numpy as np

from shared import AUDIO_EXT, IMAGE_EXT, PY, THE, VIDEO_EXT, is_hdr, probe, run, save

ap = argparse.ArgumentParser()
ap.add_argument("footage")
ap.add_argument("--work")
ap.add_argument("--language")
ap.add_argument("--no-transcribe", action="store_true")
ap.add_argument("--min-confidence", type=float, default=15, help="sound match needed to call two files one take")
args = ap.parse_args()

root = Path(args.footage).expanduser().resolve()
work = Path(args.work).expanduser().resolve() if args.work else root / "_hotload"
(work / "media").mkdir(parents=True, exist_ok=True)

files = sorted(p for p in root.rglob("*") if p.is_file() and not any(
    part.startswith((".", "_hotload")) for part in p.relative_to(root).parts)
    and p.suffix.lower() in VIDEO_EXT | AUDIO_EXT | IMAGE_EXT)

clips = []
for n, f in enumerate(files, 1):
    cid = f"c{n:02d}_" + re.sub(r"[^A-Za-z0-9]+", "-", f.stem)[:28].strip("-")
    kind = "video" if f.suffix.lower() in VIDEO_EXT else "audio" if f.suffix.lower() in AUDIO_EXT else "image"
    c = {"id": cid, "path": str(f), "src": str(f), "kind": kind}
    if kind != "image":
        info = probe(f, "stream=codec_type,width,height,r_frame_rate,color_transfer:format=duration:format_tags=creation_time")
        streams = info.get("streams", [])
        v = next((s for s in streams if s.get("codec_type") == "video"), None)
        c["duration"] = round(float(info["format"]["duration"]), 3)
        c["created"] = info["format"].get("tags", {}).get("creation_time", "")
        c["has_audio"] = any(s.get("codec_type") == "audio" for s in streams)
        if v and kind == "video":
            c["size"] = [v["width"], v["height"]]
            c["fps"] = v["r_frame_rate"]
            c["hdr"] = is_hdr(f)
            if c["hdr"]:                                   # HDR layers break Studio's alpha path
                sdr = work / "media" / f"{cid}.mov"
                if not sdr.exists():
                    run([PY, THE / "to_sdr.py", f, sdr], capture_output=True)
                c["src"] = str(sdr)
        if c["has_audio"] and not args.no_transcribe:
            out = work / "clips" / cid
            if not (out / "words.json").exists():
                cmd = [PY, THE / "transcribe.py", f, "--out", out] + (["--language", args.language] if args.language else [])
                run(cmd, capture_output=True)
            c["words"] = str(out / "words.json")
    clips.append(c)
    print(f"  {cid}: {kind} {c.get('duration', '')}s{' HDR->SDR' if c.get('hdr') else ''}", flush=True)


# ---- group files that recorded the same moment, by matching their sound ----
RATE = 8000


def pcm(path, limit=600):
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-t", str(limit), "-i", path, "-vn", "-ac", "1",
                                   "-ar", str(RATE), "-f", "s16le", "-"])
    x = np.frombuffer(raw, np.int16).astype(np.float32)
    return (x - x.mean()) / (x.std() + 1e-9)


def match(a, b):
    """offset (s) of b's start on a's clock, and a confidence score."""
    n = 1 << int(np.ceil(np.log2(len(a) + len(b))))
    corr = np.fft.irfft(np.fft.rfft(a, n) * np.conj(np.fft.rfft(b, n)), n)
    lag = int(np.argmax(corr))
    if lag > n // 2:
        lag -= n
    return lag / RATE, float(corr.max() / (np.abs(corr).mean() + 1e-9))


sound = [c for c in clips if c.get("has_audio")]
sig = {c["id"]: pcm(c["path"]) for c in sound}
parent = {c["id"]: c["id"] for c in sound}
edges = {}


def find(x):
    while parent[x] != x:
        x = parent[x]
    return x


for i, a in enumerate(sound):
    for b in sound[i + 1:]:
        off, conf = match(sig[a["id"]], sig[b["id"]])
        if conf >= args.min_confidence:
            edges[(a["id"], b["id"])] = off
            parent[find(b["id"])] = find(a["id"])

by_root = {}
for c in sound:
    by_root.setdefault(find(c["id"]), []).append(c)
groups = []
cl = {c["id"]: c for c in clips}
for members in by_root.values():
    videos = [m for m in members if m["kind"] == "video"]
    ref = max(videos or members, key=lambda m: m["duration"])
    offsets = {ref["id"]: 0.0}
    changed = True
    while changed:                                    # walk the match graph out from the reference
        changed = False
        for (a, b), off in edges.items():
            if a in offsets and b not in offsets:
                offsets[b] = round(offsets[a] + off, 3); changed = True
            elif b in offsets and a not in offsets:
                offsets[a] = round(offsets[b] - off, 3); changed = True
    mics = [m for m in members if m["kind"] == "audio"]
    groups.append({"id": f"g{len(groups) + 1}", "reference": ref["id"],
                   "members": [{"clip": m["id"], "offset": offsets.get(m["id"], 0.0)} for m in members],
                   "angles": [m["id"] for m in videos],
                   "voice": (max(mics, key=lambda m: m["duration"]) if mics else ref)["id"],
                   "created": min((m.get("created") or "~") for m in members)})
groups.sort(key=lambda g: g["created"])
for n, g in enumerate(groups, 1):
    g["id"] = f"g{n}"
silent = [c["id"] for c in clips if c["kind"] != "image" and not c.get("has_audio")]
images = [c["id"] for c in clips if c["kind"] == "image"]

save(work / "media.json", {"footage": str(root), "work": str(work), "clips": clips, "groups": groups,
                           "b_roll": silent, "images": images})
print(f"\n{len(clips)} files -> {len(groups)} takes/groups, {len(silent)} silent b-roll, {len(images)} images")
for g in groups:
    ref = cl[g["reference"]]
    parts = ", ".join(f"{m['clip']}@{m['offset']:+.2f}s" for m in g["members"])
    print(f"  {g['id']}: {ref['duration']:.1f}s  angles={len(g['angles'])}  voice={g['voice']}  [{parts}]")
print(f"-> {work}/media.json")

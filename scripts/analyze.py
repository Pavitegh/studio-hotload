#!/usr/bin/env python3
"""The evidence for Claude's editing judgement: voice noise, camera angles, zoom moments.

  $PY analyze.py <edit.json> --voice     # before hot-load: noise floor, hum, SNR per take -> denoise
  $PY analyze.py <edit.json> --angles    # before hot-load: every angle of every section, stills + metrics
  $PY analyze.py <edit.json> --zooms     # after the first hot-load: emphasis moments -> zoom plan

Writes into <work>/analysis/: voice.json, angles/<section>.jpg + angles.json, zooms.json.
These are measurements, not decisions: Claude looks at the sheets, reads the numbers, decides,
writes the decision into edit.json with a one-line reason, and tells the user.
"""
import argparse
import json
import re
import subprocess
from pathlib import Path

import numpy as np

from shared import COOL, envelope, load, save, speech_threshold

ap = argparse.ArgumentParser()
ap.add_argument("edit")
ap.add_argument("--voice", action="store_true")
ap.add_argument("--angles", action="store_true")
ap.add_argument("--zooms", action="store_true")
args = ap.parse_args()

EDIT = Path(args.edit).expanduser().resolve()
E = load(EDIT)
M = load(Path(E.get("media") or EDIT.parent / "media.json"))
WORK = Path(M["work"])
OUT = WORK / "analysis"
OUT.mkdir(parents=True, exist_ok=True)
CLIPS = {c["id"]: c for c in M["clips"]}
GROUPS = {g["id"]: g for g in M["groups"]}


def offset(group, clip):
    return next(m["offset"] for m in GROUPS[group]["members"] if m["clip"] == clip)


def pcm(path, rate=16000):
    raw = subprocess.check_output(["ffmpeg", "-v", "error", "-i", str(path), "-map", "0:a:0", "-ac", "1",
                                   "-ar", str(rate), "-f", "s16le", "-"])
    return np.frombuffer(raw, np.int16).astype(np.float32) / 32768


# ------------------------------------------------------------------ voice
if args.voice:
    report = {}
    for gid in dict.fromkeys(s["group"] for s in E["sections"]):
        clip = GROUPS[gid]["voice"]
        db = envelope(CLIPS[clip]["path"])
        thr, floor, speech = speech_threshold(db)
        x = pcm(CLIPS[clip]["path"])
        hop = 160
        quiet = np.repeat(db < floor + 4, hop)[:len(x)]          # room tone between words
        hum = 0.0
        if quiet.sum() > 16000:
            q = x[:len(quiet)][quiet][:16000 * 20]
            spec = np.abs(np.fft.rfft(q * np.hanning(len(q))))
            f = np.fft.rfftfreq(len(q), 1 / 16000)
            band = lambda lo, hi: spec[(f >= lo) & (f < hi)].sum()
            hum = float(10 * np.log10((band(45, 65) + band(95, 125) + 1e-9) / (band(150, 4000) / 20 + 1e-9)))
        snr = speech - floor
        if floor < -60 and snr > 35 and hum < 6:
            rec, strength, why = False, 0, "quiet room: denoise would only risk artefacts"
        else:
            strength = 24 if snr < 20 else 18 if snr < 30 else 12
            rec = True
            why = (f"room tone at {floor:.0f} dBFS, speech {snr:.0f} dB above it"
                   + (", mains hum present" if hum >= 6 else ""))
        report[gid] = {"voice": clip, "floor_db": round(floor, 1), "speech_db": round(speech, 1),
                       "snr_db": round(snr, 1), "hum_db": round(hum, 1), "denoise": rec, "strength": strength, "why": why}
        print(f"{gid} ({clip}): floor {floor:.1f} dBFS, speech {speech:.1f}, SNR {snr:.1f} dB, hum {hum:+.1f} dB"
              f" -> {'denoise ' + str(strength) + ' dB' if rec else 'no denoise'} ({why})")
    save(OUT / "voice.json", report)
    print(f"-> {OUT}/voice.json (hotload uses it when voice.denoise is \"auto\")")


# ------------------------------------------------------------------ angles
def frames(src, start, dur, n=6, w=270, h=480):
    """n gray+colour frames spread over [start, start+dur]."""
    ts = [start + dur * (i + 0.5) / n for i in range(n)]
    out = []
    for t in ts:
        raw = subprocess.check_output(COOL + ["ffmpeg", "-v", "error", "-ss", f"{max(0, t):.3f}", "-i", src, "-frames:v", "1",
                                              "-vf", f"scale={w}:{h}", "-f", "rawvideo", "-pix_fmt", "rgb24", "-"])
        out.append(np.frombuffer(raw, np.uint8).reshape(h, w, 3).astype(np.float32))
    return out


if args.angles:
    report = {}
    (OUT / "angles").mkdir(exist_ok=True)
    for s in E["sections"]:
        g, a, b = s["group"], s["from"], s["to"]
        rows, info = [], []
        for clip in GROUPS[g]["angles"]:
            c, off = CLIPS[clip], offset(g, clip)
            if a - off < -0.05 or b - off > c["duration"] + 0.05:
                continue
            fr = frames(c["src"], a - off, b - a)
            gray = [f.mean(2) for f in fr]
            lap = [np.var(gr[1:-1, 1:-1] * 4 - gr[:-2, 1:-1] - gr[2:, 1:-1] - gr[1:-1, :-2] - gr[1:-1, 2:]) for gr in gray]
            m = {"angle": clip, "sharpness": round(float(np.median(lap)), 1),
                 "brightness": round(float(np.mean([gr.mean() for gr in gray])), 1),
                 "clipped_pct": round(float(np.mean([(gr > 250).mean() for gr in gray]) * 100), 2),
                 "dark_pct": round(float(np.mean([(gr < 12).mean() for gr in gray]) * 100), 2),
                 "motion": round(float(np.mean([np.abs(gray[i + 1] - gray[i]).mean() for i in range(len(gray) - 1)])), 2)}
            info.append(m)
            rows.append(np.concatenate([fr[0], fr[len(fr) // 2], fr[-1]], 1))
        for v in s.get("virtual", []):
            info.append({"angle": v["id"], "virtual_of": v["of"], "zoom": v.get("zoom", 1.5),
                         "note": "crop-in of a real camera: softer, but a free extra shot size"})
        if rows:
            sheet = np.concatenate(rows, 0).clip(0, 255).astype(np.uint8)
            path = OUT / "angles" / f"{s['id']}.jpg"
            subprocess.run(["ffmpeg", "-y", "-v", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s",
                            f"{sheet.shape[1]}x{sheet.shape[0]}", "-i", "-", "-q:v", "3", str(path)],
                           input=sheet.tobytes(), check=True)
        report[s["id"]] = {"group": g, "from": a, "to": b, "sheet_rows_top_to_bottom": [m["angle"] for m in info if "sharpness" in m],
                           "angles": info}
        best = max((m for m in info if "sharpness" in m), key=lambda m: m["sharpness"] - 3 * m["clipped_pct"], default=None)
        print(f"{s['id']} ({b - a:.1f}s): " + "; ".join(
            f"{m['angle']} sharp {m['sharpness']} bright {m['brightness']} clip {m['clipped_pct']}% motion {m['motion']}"
            for m in info if "sharpness" in m) + (f"  | sharpest+cleanest: {best['angle']}" if best else ""))
    save(OUT / "angles.json", report)
    print(f"-> {OUT}/angles/<section>.jpg: one row per angle (start | middle | end), rows in the order printed. LOOK at them.")


# ------------------------------------------------------------------ zooms
if args.zooms:
    tl = WORK / "timeline.json"
    vw = WORK / "voice" / "voice-cut.wav"
    if not tl.exists() or not vw.exists():
        raise SystemExit("run hotload.py once first: zooms are planned on the cut's own timeline")
    words = load(tl)["words"]
    db = envelope(vw)
    peak = lambda w: float(db[int(w["s"] / 0.01):max(int(w["s"] / 0.01) + 1, int(w["e"] / 0.01))].max())
    stop = set("a an and are as at be but by for from had has have he her his i i'm if in into is it its it's just me "
               "my of on or our she so than that the their them then there they this to too up us was we what when "
               "which who will with you your how".split())
    filler = set("hi hey hello guys okay ok so like yeah yes um uh well right anyway basically actually".split())
    by_sec = {}
    for w in words:
        by_sec.setdefault(w["section"], []).append(w)
    secs = {s["id"]: s for s in E["sections"]}
    starts, t = {}, 0.0
    for w in words:
        starts.setdefault(w["section"], w["s"])
    plan, cands = {}, []
    for sid, ws in by_sec.items():
        peaks = [peak(w) for w in ws]
        med = float(np.median(peaks))
        sec_start = min(w["s"] for w in ws)
        for i, w in enumerate(ws):
            raw = re.sub(r"[^\w']", "", w["w"])
            core = raw.lower()
            local, sec_dur = w["s"] - sec_start, max(x["e"] for x in ws) - sec_start
            if not core or core in stop or core in filler or local < 0.4 or local > sec_dur - 0.5:
                continue                       # zoom on meaning, not on loud fillers or right at a cut
            reasons, score = [], 0.0
            if peaks[i] - med >= 4:
                reasons.append(f"stressed (+{peaks[i] - med:.0f} dB)"); score += 1.5
            acronym = raw.isupper() and 2 <= len(raw) <= 5
            if len(core) >= 6 or core.isdigit() or acronym:
                reasons.append("acronym" if acronym else "number" if core.isdigit() else "key word"); score += 1.5
            if w["w"].strip(",.!?") != w["w"] and w["w"].endswith(("!", "?")):
                reasons.append("exclamation/question"); score += 1
            nxt = ws[i + 1]["s"] - w["e"] if i + 1 < len(ws) else 0
            if nxt > 0.35 and re.search(r"[.!?]$", w["w"]):
                reasons.append("punchline before a pause"); score += 1.5
            if score >= 1.5:
                cands.append({"section": sid, "word": w["w"], "i": w["i"], "t": w["s"], "local": round(w["s"] - sec_start, 2),
                              "score": score, "why": ", ".join(reasons)})
        # plan: strongest moments, >= 2.5 s apart; snap in on the word, ease back out 1.2-2 s later or
        # at the next sentence start; long calm stretches get a slow push instead
        picks, last = [], -9.0
        for c in sorted((c for c in cands if c["section"] == sid), key=lambda c: -c["score"]):
            if all(abs(c["t"] - p["t"]) >= 2.5 for p in picks):
                picks.append(c)
        picks.sort(key=lambda c: c["t"])
        dur = max(w["e"] for w in ws) - sec_start
        zooms = []
        for c in picks[:max(1, int(dur // 3))]:
            zin = max(0.0, c["local"] - 0.04)
            zooms.append({"at": round(zin, 2), "scale": 1.15 if c["score"] >= 3 else 1.1, "dur": 0.12, "ease": "power2.out",
                          "why": c["why"] + f" on '{c['word']}'"})
            back = next((w["s"] - sec_start for w in ws if w["s"] - sec_start > zin + 1.2 and re.search(r"[.!?,]$", by_sec[sid][max(0, by_sec[sid].index(w) - 1)]["w"])), None)
            back = min(back if back is not None else zin + 1.8, dur - 0.1)
            if back > zin + 0.6:
                zooms.append({"at": round(back, 2), "scale": 1.0, "dur": 0.25, "ease": "power2.inOut", "why": "back out on the next thought"})
        if not zooms and dur > 5:
            zooms.append({"at": 0, "scale": 1.06, "dur": round(dur, 2), "ease": "sine.inOut", "why": "slow push through a long calm line"})
        plan[sid] = zooms
    save(OUT / "zooms.json", {"candidates": cands, "plan": plan})
    for sid, zs in plan.items():
        print(f"{sid}: " + ("; ".join(f"{z['at']:.2f}s x{z['scale']} ({z['why']})" for z in zs) or "no zoom"))
    print(f"-> {OUT}/zooms.json. A proposal: keep, move or drop each one, then copy into the section's \"zooms\"\n"
          f"   (drop the \"why\" keys or keep them; hotload ignores them).")

#!/usr/bin/env python3
"""Step 4: generate every card of the edit straight into a live HyperFrames Studio project.

  $PY hotload.py <edit.json> [--force] [--no-sync]

edit.json (format in references/edit-list.md) is the single source of truth. Every decision in
it becomes one card in Studio:
  cut-<id>      one per section: every synced angle of that moment, an "angle" setting picks the
                one on screen (multicam), optional background blur, zoom keyframes
  cutout-<id>   the speaker cut out (transparent), for graphics that sit behind the head
  graphics      title / name / bubble / chip / steps / videocard templates, texts and colours as
                Studio settings
  captions      one track, words timed from the cut, names corrected
  voice         best mic, cut to the same edges as the picture, cleaned, levelled, Studio fx rack
  music, sfx, b-roll

Hot-load rules:
- Re-runnable. Only files whose content changed are written, so Studio reloads only those.
- Studio wins first: angle / blur choices, card timing and card settings changed in Studio are
  read back from the project into edit.json before anything is regenerated (--no-sync skips).
- A card file someone edited by hand (in Studio or with Studio's Claude) is not overwritten;
  it is reported. --force overwrites.
- App-owned folders (.hyperframes, .thumbnails, renders, caches) are never touched.
"""
import argparse
import hashlib
import html
import json
import os
import re
import shutil
import subprocess
import sys
from pathlib import Path

from shared import (APP_OWNED, COOL, PY, SKILL, STUDIO_HOME, THE, envelope, load, run, save,
                    speech_threshold, write_if_changed)

ap = argparse.ArgumentParser()
ap.add_argument("edit")
ap.add_argument("--force", action="store_true")
ap.add_argument("--no-sync", action="store_true")
args = ap.parse_args()

EDIT = Path(args.edit).expanduser().resolve()
E = load(EDIT)
M = load(Path(E.get("media") or EDIT.parent / "media.json").expanduser())
WORK = Path(M["work"])
CLIPS = {c["id"]: c for c in M["clips"]}
GROUPS = {g["id"]: g for g in M["groups"]}
SCRIPT = load(WORK / "script.json")["words"]
FMT = {"width": 1080, "height": 1920, "fps": 30, **E.get("format", {})}
W, H = FMT["width"], FMT["height"]
proj = Path(E["project"]).expanduser()
PROJ = proj if proj.is_absolute() else STUDIO_HOME / E["project"]
STATE_F = WORK / "hotload-state.json"
STATE = load(STATE_F) if STATE_F.exists() else {"files": {}, "cache": {}}
for _k in ("labels", "label_history"):         # hosts were "el-<id>" before HyperFrames 0.8.200
    STATE[_k] = {h[3:] if h.startswith("el-") else h: v for h, v in STATE.get(_k, {}).items()}
written, kept, skipped, undone = [], [], [], []


def r3(x):
    return round(float(x), 3)


def lab(text):
    """A clip name for Studio's timeline (data-label), safe inside an attribute."""
    text = re.sub(r"\s+", " ", str(text)).strip()
    return html.escape(text if len(text) <= 64 else text[:63] + "…", quote=True)


def clip_label(clip_id):
    return clip_id.split("_", 1)[-1]


def angle_name(group, x, long=True):
    """'Camera 2 · B-cam', or for a crop-in angle 'Camera 1 close-up · A-cam'. Cameras are
    numbered per take in file order, so the same camera keeps its number across sections."""
    base = x["src"].split("/", 1)[1].rsplit(".", 1)[0]
    n = sorted(GROUPS[group]["angles"]).index(base) + 1 if base in GROUPS[group]["angles"] else "?"
    vname = x.get("vlabel") or ("close-up" if str(x["id"]).lower().startswith("close") else x["id"])
    kind = f" {vname}" if "zoom" in x else ""
    if not long:
        return f"Camera {n}{kind} ({clip_label(base)})"
    return f"Camera {n}{kind} · {clip_label(base)}"


def offset(group, clip):
    return next(m["offset"] for m in GROUPS[group]["members"] if m["clip"] == clip)


def slug(s):
    return re.sub(r"[^a-z0-9-]+", "-", str(s).lower()).strip("-")


# ---------------------------------------------------------------- project + sync-back
def scaffold():
    if PROJ.exists():
        return
    PROJ.mkdir(parents=True)
    for f in ["hyperframes.json", "package.json"]:
        shutil.copy2(SKILL / "studio-template" / f, PROJ / f)
    stamp = __import__("datetime").datetime.now(__import__("datetime").timezone.utc).isoformat()
    (PROJ / "project.json").write_text(json.dumps({"name": PROJ.name, "createdAt": stamp, "engine": "claude",
                                                   "createdBy": "studio-hotload"}, indent=2))
    (PROJ / "meta.json").write_text(json.dumps({"id": PROJ.name, "name": PROJ.name, "createdAt": stamp}, indent=2))
    print(f"created Studio project {PROJ}")


def host_attrs(index_html, host_id):
    """A scene host's timing, name and settings. A host's id is its composition id; projects
    hot-loaded before HyperFrames 0.8.200 still carry the old "el-" prefix until rewritten."""
    m = re.search(r'<div[^>]*(?<![\w-])id="(?:el-)?' + re.escape(host_id) + r'"[^>]*>', index_html)
    if not m:
        return None
    tag = m.group(0)
    get = lambda a: (re.search(a + r"=(\"([^\"]*)\"|'([^']*)')", tag) or [None, None, None, None])
    out = {}
    for a in ["data-start", "data-duration"]:
        g = get(a)
        if g[0]:
            out[a] = float(g[2] if g[2] is not None else g[3])
    lb = get("data-label")
    if lb[0]:
        out["label"] = html.unescape(lb[2] if lb[2] is not None else lb[3])
    g = get("data-variable-values")
    if g[0]:
        try:
            out["vars"] = json.loads(html.unescape(g[2] if g[2] is not None else g[3]))
        except ValueError:
            print(f"  warning: could not read the settings on {host_id} in index.html; keeping edit.json's")
    return out


def sync_back():
    """Read choices made in Studio back into edit.json before regenerating."""
    idx = PROJ / "index.html"
    if args.no_sync or not idx.exists():
        return
    text, notes = idx.read_text(), []
    labels = STATE.get("labels", {})

    ours = STATE.get("label_history", {})

    def renamed(host_id, item, a):
        """A name counts as the user's only if hotload never wrote it (an undo in Studio brings
        back hotload's own older names; those are not renames). Compared as written into the
        HTML: lab() shortens long names, so the stored full name never matches them verbatim."""
        shown = lambda t: html.unescape(lab(t))
        if a and a.get("label") and labels.get(host_id) and a["label"] != shown(labels[host_id]) \
                and a["label"] not in {shown(x) for x in ours.get(host_id, [])}:
            notes.append(f"{item['id']} renamed: {a['label']}")
            item["label"] = a["label"]

    for s in E["sections"]:
        a = host_attrs(text, f"cut-{slug(s['id'])}")
        renamed(f"cut-{slug(s['id'])}", s, a)
        if a and a.get("vars"):
            for k in ("angle", "blur"):
                if k in a["vars"] and a["vars"][k] != s.get(k, None if k == "angle" else False):
                    notes.append(f"{s['id']} {k}: {s.get(k)} -> {a['vars'][k]}")
                    s[k] = a["vars"][k]
    for g in E.get("graphics", []):
        a = host_attrs(text, slug(g["id"]))
        if not a:
            continue
        renamed(slug(g["id"]), g, a)
        last = STATE.get("hosts", {}).get(g["id"], {})
        for key, attr in (("at", "data-start"), ("dur", "data-duration")):
            if attr in a and last.get(attr) is not None and abs(a[attr] - last[attr]) > 0.005:
                notes.append(f"{g['id']} {key}: -> {a[attr]:.2f}s")
                g[key] = r3(a[attr])
        if a.get("vars") and last.get("vars") is not None and a["vars"] != last["vars"]:
            notes.append(f"{g['id']} settings: {a['vars']}")
            g["vars"] = a["vars"]
    # the voice track's volume and effects rack, as set in Studio
    m = re.search(r'<audio[^>]*(?<![\w-])id="voice"[^>]*>', text)
    if m:
        get = lambda a: re.search(a + r"=(\"([^\"]*)\"|'([^']*)')", m.group(0))
        V0 = E.setdefault("voice", {})
        g = get("data-volume")
        if g and abs(float(g.group(2) or g.group(3)) - float(V0.get("volume", 1))) > 1e-4:
            notes.append(f"voice volume: {V0.get('volume', 1)} -> {g.group(2) or g.group(3)}")
            V0["volume"] = float(g.group(2) or g.group(3))
        g = get("data-fx-chain")
        if g and STATE.get("voice_fx") is not None:
            try:
                chain = json.loads(html.unescape(g.group(2) or g.group(3)))
            except ValueError:
                chain = None
            if chain is not None and chain != STATE["voice_fx"]:
                notes.append("voice effects rack: kept Studio's")
                V0["fx_chain"] = chain
    if notes:
        save(EDIT, E)
        print("picked up from Studio:\n  " + "\n  ".join(notes))


# ---------------------------------------------------------------- media helpers
def place(src, name):
    """Put a media file into the project's assets (hard link when possible: no extra space)."""
    dst = PROJ / "assets" / name
    dst.parent.mkdir(parents=True, exist_ok=True)
    if dst.exists() and dst.stat().st_size == Path(src).stat().st_size:
        return f"assets/{name}"
    if dst.exists():
        dst.unlink()
    try:
        os.link(src, dst)
    except OSError:
        shutil.copy2(src, dst)
    return f"assets/{name}"


HF_ID = re.compile(r' data-hf-id="[^"]*"')


class _Canon(__import__("html.parser").parser.HTMLParser):
    """Reduces HTML to what it means: tags, sorted attributes (minus Studio's data-hf-id),
    text with whitespace collapsed. Studio re-serializes files it opens (quoting, <meta>
    vs <meta />, empty attributes, doctype case); none of that should look like an edit."""
    def __init__(self):
        super().__init__(convert_charrefs=True)
        self.out = []

    def handle_starttag(self, tag, attrs):
        self.out.append(("<", tag, tuple(sorted((k, v or "") for k, v in attrs if k != "data-hf-id"))))

    handle_startendtag = handle_starttag

    def handle_endtag(self, tag):
        if tag not in ("meta", "link", "br", "img", "source", "input"):
            self.out.append(("/", tag))

    def handle_data(self, data):
        t = re.sub(r"\s+", " ", data).strip()
        if t:
            self.out.append(("t", t))


def fingerprint(text):
    """Hash of what the HTML means (see _Canon), so Studio opening a project or stamping its
    ids never looks like a hand edit, while a real change to the content does."""
    c = _Canon()
    c.feed(text)
    return hashlib.sha1(repr(c.out).encode()).hexdigest()


def keep_studio_ids(old, new):
    """Carry Studio's data-hf-id stamps over to the same elements (matched by id) in the new
    text, so Studio's history and comments stay attached to them."""
    stamps = {}
    for tag in re.findall(r"<[a-z][^>]*>", old):
        i, h = re.search(r'(?<![\w-])id="([^"]+)"', tag), re.search(r'data-hf-id="([^"]+)"', tag)
        if i and h:
            stamps[i.group(1)] = h.group(1)
            if i.group(1).startswith("el-"):          # a host renamed to its composition id
                stamps.setdefault(i.group(1)[3:], h.group(1))

    def stamp(m):
        tag = m.group(0)
        i = re.search(r'(?<![\w-])id="([^"]+)"', tag)
        if not i or i.group(1) not in stamps or "data-hf-id=" in tag:
            return tag
        return re.sub(r"^<([a-z][\w-]*)", lambda t: f'<{t.group(1)} data-hf-id="{stamps[i.group(1)]}"', tag)
    return re.sub(r"<[a-z][^>]*>", stamp, new) if stamps else new


DESIGN = (1080, 1920)          # the card templates and the caption track are laid out in these pixels


def design_fit(text):
    """On a canvas smaller or larger than DESIGN with the same shape (e.g. 720x1280), draw the
    scene root's contents on a DESIGN-sized stage scaled to the canvas, so every position, size
    and animation lands where it does at 1080x1920. Settings (top, size) stay in design pixels."""
    k = W / DESIGN[0]
    if (W, H) == DESIGN or abs(H / DESIGN[1] - k) > 1e-3:
        return text
    m = re.search(r'<div[^>]*(?<![\w-])id="root"[^>]*>', text)
    if not m:
        return text
    depth = 1
    for t in re.finditer(r"<div\b|</div>", text[m.end():]):
        depth += 1 if t.group(0) == "<div" else -1
        if depth == 0:
            close = m.end() + t.start()
            break
    else:
        return text
    stage = (f'<div class="hf-stage" style="position:absolute;left:0;top:0;width:{DESIGN[0]}px;height:{DESIGN[1]}px;'
             f'transform:scale({k:.6f});transform-origin:0 0">')
    return text[:m.end()] + stage + text[m.end():close] + "</div>" + text[close:]


def write(rel, text, card=True):
    """write_if_changed, but never over a file someone edited since we last wrote it."""
    path = PROJ / rel
    if path.parts[len(PROJ.parts)] in APP_OWNED:
        sys.exit(f"refusing to write into app-owned {rel}")
    old = path.read_text() if path.exists() else ""
    if STATE.get("fp") != 2 and old:            # state from before meaning-based fingerprints
        STATE["files"][rel] = fingerprint(old)
    last = STATE["files"].get(rel)
    if card and old and last and fingerprint(old) != last and not args.force:
        (undone if fingerprint(old) in STATE.get("history", {}).get(rel, []) else skipped).append(rel)
        return
    text = keep_studio_ids(old, text)
    if fingerprint(old) == fingerprint(text) and old:
        kept.append(rel)
    elif write_if_changed(path, text):
        written.append(rel)
    else:
        kept.append(rel)
    STATE["files"][rel] = fingerprint(path.read_text())
    hist = STATE.setdefault("history", {}).setdefault(rel, [])
    if STATE["files"][rel] not in hist:
        hist[:] = (hist + [STATE["files"][rel]])[-30:]


ENV = {}


def env_of(clip):
    if clip not in ENV:
        db = envelope(CLIPS[clip]["path"])
        ENV[clip] = (db, db >= speech_threshold(db)[0])
    return ENV[clip]


def snap(sec):
    """Move the section's edges onto the real start/end of speech (on the group's ref clock)."""
    g, a, b = sec["group"], sec["from"], sec["to"]
    voice = GROUPS[g]["voice"]
    off = offset(g, voice)
    db, loud = env_of(voice)
    hop, last = 0.01, len(db) - 1
    gw = [w for w in SCRIPT if w["group"] == g]
    inside = lambda w: a - 0.02 <= w["s"] and w["e"] <= b + 0.02
    prev = [w["e"] for w in gw if w["e"] <= a + 0.001 and not inside(w)]
    nxt = [w["s"] for w in gw if w["s"] >= b - 0.001 and not inside(w)]
    lo = max(prev) + 0.02 if prev else -1e9
    hi = min(nxt) - 0.02 if nxt else 1e9
    j = max(0, int((a - off) / hop))
    while j > 0 and loud[j - 1] and (j - 1) * hop + off > max(lo, a - 0.3):
        j -= 1
    k = min(last, int((b - off) / hop))
    while k < last and loud[k] and (k + 1) * hop + off < min(hi, b + 0.4):
        k += 1
    return r3(max(lo, j * hop + off - 0.06)), r3(min(hi, k * hop + off + 0.10))


# ---------------------------------------------------------------- 1. sections (multicam cards)
scaffold()
sync_back()
for d in ("assets", "compositions"):
    (PROJ / d).mkdir(exist_ok=True)

LABELS = {}
timeline, words_out, hosts = 0.0, [], {k: [] for k in ("cut", "behind", "cutout", "broll", "front", "captions", "audio")}
SECS = []
for s in E["sections"]:
    g = s["group"]
    a, b = snap(s) if s.get("snap", True) else (s["from"], s["to"])
    dur = r3(b - a)
    angles = []
    for clip in GROUPS[g]["angles"]:
        c, off = CLIPS[clip], offset(g, clip)
        if a - off >= -0.05 and b - off <= c["duration"] + 0.05:
            angles.append({"id": clip, "src": place(c["src"], f"{clip}{Path(c['src']).suffix.lower()}"),
                           "start": r3(max(0, a - off))})
    for v in s.get("virtual", []):
        base = next((x for x in angles if x["id"] == v["of"]), None)
        if base:
            angles.append({**base, "id": v["id"], "zoom": v.get("zoom", 1.5), "x": v.get("x", 0), "y": v.get("y", -6),
                           "vlabel": v.get("label")})
    if not angles:
        sys.exit(f"section {s['id']}: no angle covers {a:.2f}-{b:.2f} in {g}")
    pick = s.get("angle") or angles[0]["id"]
    if pick not in [x["id"] for x in angles]:
        print(f"  {s['id']}: angle {pick} does not cover this section, using {angles[0]['id']}")
        pick = angles[0]["id"]
    s["angle"] = pick
    cid = f"cut-{slug(s['id'])}"
    # background: original | blur | dim | color | image | video. Anything but "original" needs the
    # speaker cut out (the cut-out card sits above graphics-behind, which sit above this card).
    bg = s.get("background") or {}
    mode = bg.get("mode", "original")
    if mode == "blur":
        s["blur"] = True
    if mode not in ("original", "blur") or (mode == "blur" and bg.get("cutout", True)):
        s["cutout"] = True
    bg_el, bg_css = "", ""
    if mode == "dim":
        bg_el = f'<div id="{cid}-bg" data-label="Background: dimmed"></div>'
        bg_css = f"background: rgba(0,0,0,{bg.get('amount', 0.55)});"
    elif mode == "color":
        bg_el = f'<div id="{cid}-bg" data-label="{lab("Background: " + bg.get("color", "#0B0C0F"))}"></div>'
        bg_css = f"background: {bg.get('color', '#0B0C0F')};"
    elif mode in ("image", "video"):
        src_path = Path(bg["src"]).expanduser()
        src_path = src_path if src_path.is_absolute() else Path(M["footage"]) / src_path
        if not src_path.exists():
            sys.exit(f"section {s['id']}: background file not found: {src_path}")
        rel = place(src_path, f"bg-{slug(src_path.stem)}{src_path.suffix.lower()}")
        name = lab("Background: " + src_path.stem)
        if mode == "image":
            bg_el = f'<img id="{cid}-bg" data-label="{name}" src="{rel}" alt="" />'
        else:
            bg_el = (f'<video id="{cid}-bg" class="clip" data-label="{name}" src="{rel}" muted playsinline data-start="0" '
                     f'data-duration="{dur}" data-media-start="{bg.get("from", 0)}" data-track-index="1"></video>')
        bg_css = "object-fit: cover;" + (f" filter: blur({bg['blur']}px);" if bg.get("blur") else "")
    opts = [{"value": x["id"], "label": angle_name(g, x)} for x in angles]
    variables = [{"id": "angle", "type": "enum", "label": "Angle", "default": pick, "options": opts},
                 {"id": "blur", "type": "boolean", "label": "Blur background", "default": bool(s.get("blur"))}]
    vids, rules = [], []
    for x in angles:
        base = next(v for v in angles if v["src"] == x["src"] and v["start"] == x["start"] and "zoom" not in v) if "zoom" in x else x
        vid = f"{cid}-{slug(base['id'])}"
        if x is base:                       # one <video> per real angle; virtual angles reuse it, zoomed
            vids.append(f'          <video id="{vid}" class="clip" data-label="{lab(angle_name(g, x))}" src="{x["src"]}" muted playsinline data-start="0" '
                        f'data-duration="{dur}" data-media-start="{x["start"]}" data-track-index="0"></video>')
        tf = f" transform: translate({x['x']}%, {x['y']}%) scale({x['zoom']}); transform-origin: 50% 30%;" if "zoom" in x else ""
        # two ids in the selector so it outranks the hide-all rule
        rules.append(f"        @container style(--angle: {x['id']}) {{ #{cid}-cam #{vid} {{ opacity: 1;{tf} }} }}")
    zooms = "\n".join(f'          tl.to("#{cid}-cam", {{ scale: {z["scale"]}, duration: {z.get("dur", 0.12)}, '
                      f'ease: "{z.get("ease", "power2.out")}" }}, {z["at"]});' for z in s.get("zooms", []))
    # The Blur setting stays a CSS filter so it switches live in Studio. HyperFrames' own blur
    # (data-color-grading) renders a <video> inside a scene file black on 0.8.200 (tested).
    write(f"compositions/{cid}.html", f"""<!doctype html>
<html data-composition-variables='{html.escape(json.dumps(variables), quote=True)}'>
  <head><meta charset="UTF-8" /></head>
  <body>
    <template>
      <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
      <style>
        #root {{ position: absolute; inset: 0; background: #000; overflow: hidden; }}
        #{cid}-cam {{ position: absolute; inset: 0; transform-origin: 50% 32%; }}
        #{cid}-cam video {{ position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; opacity: 0; }}
{chr(10).join(rules)}
        @container style(--blur: true) {{ #{cid}-cam video {{ filter: blur(16px); }} }}
        #{cid}-cam #{cid}-bg {{ position: absolute; inset: 0; width: 100%; height: 100%; opacity: 1; {bg_css} }}
      </style>
      <div id="root" data-composition-id="{cid}" data-width="{W}" data-height="{H}">
        <div id="{cid}-cam" data-layout-allow-overflow>
{chr(10).join(vids)}
          {bg_el}
        </div>
      </div>
      <script>
        (function () {{
          var tl = gsap.timeline({{ paused: true }});
          tl.set("#{cid}-cam", {{ scale: 1 }}, 0);
{zooms}
          window.__timelines = window.__timelines || {{}};
          window.__timelines["{cid}"] = tl;
        }})();
      </script>
    </template>
  </body>
</html>
""")
    said = " ".join(w["w"] for w in SCRIPT if w["group"] == g and a - 0.02 <= w["s"] and w["e"] <= b + 0.05).split()
    quote = " ".join(said[:6]) + ("…" if len(said) > 6 else "")
    pick_label = next(angle_name(g, x, long=False) for x in angles if x["id"] == pick)
    line_label = f"{len(SECS) + 1}. \"{quote}\""
    s_label = s.get("label") or f"{pick_label} · {line_label}"          # camera first
    LABELS[cid] = s_label
    hosts["cut"].append(f'      <div id="{cid}" class="scene" data-label="{lab(s_label)}" data-composition-id="{cid}" data-composition-src="compositions/{cid}.html" '
                        f'data-start="{r3(timeline)}" data-duration="{dur}" data-track-index="0" data-track-kind="video" '
                        f'data-width="{W}" data-height="{H}" data-variable-values=\'{html.escape(json.dumps({"angle": pick, "blur": bool(s.get("blur"))}), quote=True)}\' '
                        f'style="position:absolute;inset:0;z-index:0"></div>')
    for w in SCRIPT:
        if w["group"] == g and a - 0.02 <= w["s"] and w["e"] <= b + 0.05:
            words_out.append({"i": len(words_out), "w": w["w"], "s": r3(timeline + w["s"] - a),
                              "e": r3(timeline + min(w["e"], b) - a), "section": s["id"]})
    SECS.append({**s, "a": a, "b": b, "dur": dur, "out": r3(timeline), "angles": angles, "cid": cid, "label": s_label, "line_label": line_label})
    timeline += dur
TOTAL = r3(timeline)
save(WORK / "timeline.json", {"duration": TOTAL, "words": words_out})
(WORK / "timeline.md").write_text("# Output timeline words (use wN to anchor cards)\n\n" + " ".join(
    f"w{w['i']}:{w['w']}@{w['s']:.2f}" for w in words_out) + "\n")


def at(v):
    """A time on the output timeline: a number, or 'wN' = start of output word N ('wN.e' = its end)."""
    if isinstance(v, (int, float)):
        return float(v)
    m = re.fullmatch(r"w(\d+)(\.e)?", str(v))
    if not m:
        sys.exit(f"bad time {v!r}: use seconds or wN / wN.e (see {WORK}/timeline.md)")
    w = words_out[int(m.group(1))]
    return w["e"] if m.group(2) else w["s"]


# ---------------------------------------------------------------- 2. cut-outs
for s in SECS:
    if not s.get("cutout"):
        continue
    x = next(v for v in s["angles"] if v["id"] == s["angle"])
    base = x["src"].split("/", 1)[1].rsplit(".", 1)[0]          # the real clip behind a virtual angle
    replaced = (s.get("background") or {}).get("mode") in ("color", "image", "video")
    choke = int((s.get("background") or {}).get("choke", 1 if replaced else 0))
    key = f"{base}:{x['start']}:{s['dur']}:choke{choke}:dc{int(replaced)}"
    out = WORK / "cutouts" / slug(f"{s['id']}-{base}")
    if STATE["cache"].get(f"cutout-{s['id']}") != key or not (out / "cutout.webm").exists():
        out.mkdir(parents=True, exist_ok=True)
        span = out / "span.mp4"
        run(COOL + ["ffmpeg", "-y", "-v", "error", "-ss", x["start"], "-i", CLIPS[base]["src"], "-t", s["dur"], "-an",
                    "-c:v", "h264_videotoolbox", "-q:v", "75", "-pix_fmt", "yuv420p", span])
        print(f"  cut-out {s['id']} ({s['dur']:.1f}s) ...", flush=True)
        if (out / "matte.mp4").exists():
            (out / "matte.mp4").unlink()          # hybrid mattes are cached separately; only re-merge
        run([PY, THE / "matte.py", span, "--out", out, "--blur", "0", "--choke", choke]
            + (["--decontaminate"] if replaced else []), capture_output=True)
        STATE["cache"][f"cutout-{s['id']}"] = key
    src = place(out / "cutout.webm", f"cutout-{slug(s['id'])}.webm")
    cid = f"cutout-{slug(s['id'])}"
    tf = f' style="transform: translate({x["x"]}%, {x["y"]}%) scale({x["zoom"]}); transform-origin: 50% 30%"' if "zoom" in x else ""
    zooms = "\n".join(f'          tl.to("#{cid}-cam", {{ scale: {z["scale"]}, duration: {z.get("dur", 0.12)}, '
                      f'ease: "{z.get("ease", "power2.out")}" }}, {z["at"]});' for z in s.get("zooms", []))
    write(f"compositions/{cid}.html", f"""<!doctype html>
<html>
  <head><meta charset="UTF-8" /></head>
  <body>
    <template>
      <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
      <style>
        #root {{ position: absolute; inset: 0; overflow: hidden; }}
        #{cid}-cam {{ position: absolute; inset: 0; transform-origin: 50% 32%; }}
        #{cid}-cam video {{ position: absolute; inset: 0; width: 100%; height: 100%; object-fit: cover; }}
      </style>
      <div id="root" data-composition-id="{cid}" data-width="{W}" data-height="{H}">
        <div id="{cid}-cam" data-layout-allow-overflow>
          <video id="{cid}-v" class="clip" data-label="Speaker cut-out" src="{src}" muted playsinline data-layout-allow-occlusion data-start="0" data-duration="{s['dur']}" data-media-start="0" data-track-index="0"{tf}></video>
        </div>
      </div>
      <script>
        (function () {{
          var tl = gsap.timeline({{ paused: true }});
          tl.set("#{cid}-cam", {{ scale: 1 }}, 0);
{zooms}
          window.__timelines = window.__timelines || {{}};
          window.__timelines["{cid}"] = tl;
        }})();
      </script>
    </template>
  </body>
</html>
""")
    hosts["cutout"].append(f'      <div id="{cid}" class="scene" data-label="{lab("Cut-out · " + s["line_label"])}" data-composition-id="{cid}" data-composition-src="compositions/{cid}.html" '
                           f'data-start="{s["out"]}" data-duration="{s["dur"]}" data-track-index="2" data-track-kind="video" '
                           f'data-width="{W}" data-height="{H}" style="position:absolute;inset:0;z-index:2"></div>')


# ---------------------------------------------------------------- 3. voice
V = {"denoise": "auto", "lufs": -14, "fx": True, **E.get("voice", {})}
if V["denoise"] == "auto":                    # decided by analyze.py --voice (measured noise floor / hum)
    vr = WORK / "analysis" / "voice.json"
    if vr.exists():
        rep = load(vr)
        used = [rep[g] for g in dict.fromkeys(s["group"] for s in SECS) if g in rep]
        V["denoise"] = any(r["denoise"] for r in used)
        V.setdefault("strength", max([r["strength"] for r in used if r["denoise"]] or [0]))
        print(f"  voice: {'denoise ' + str(V['strength']) + ' dB' if V['denoise'] else 'no denoise'} "
              f"(measured: {'; '.join(r['why'] for r in used)})")
    else:
        print("  voice: denoise 'auto' but no analysis yet; run analyze.py --voice. Not denoising.")
        V["denoise"] = False
vkey = json.dumps([[s["group"], GROUPS[s["group"]]["voice"], s["a"], s["b"]] for s in SECS] + [V["denoise"], V.get("strength"), V["lufs"]])
voice_wav = WORK / "voice" / "voice.wav"
if STATE["cache"].get("voice") != vkey or not voice_wav.exists():
    voice_wav.parent.mkdir(parents=True, exist_ok=True)
    parts, f = [], []
    for n, s in enumerate(SECS):
        clip = GROUPS[s["group"]]["voice"]
        off = offset(s["group"], clip)
        parts += ["-i", CLIPS[clip]["path"]]
        d = s["dur"]
        f.append(f"[{n}:a:0]atrim={max(0, s['a'] - off):.3f}:{s['b'] - off:.3f},asetpts=PTS-STARTPTS,"
                 f"aresample=48000,pan=mono|c0=c0,apad=whole_dur={d:.3f},atrim=0:{d:.3f},"
                 f"afade=t=in:d=0.015,afade=t=out:st={max(0, d - 0.015):.3f}:d=0.015[a{n}]")
    f.append("".join(f"[a{n}]" for n in range(len(SECS))) + f"concat=n={len(SECS)}:v=0:a=1[v]")
    raw = voice_wav.parent / "voice-cut.wav"
    run(["ffmpeg", "-y", "-v", "error"] + parts + ["-filter_complex", ";".join(f), "-map", "[v]", "-c:a", "pcm_s16le", raw])
    run([PY, THE / "voice.py", raw, voice_wav, "--lufs", V["lufs"]]
        + (["--denoise", "--strength", V.get("strength") or 18] if V["denoise"] else []),
        capture_output=True)
    STATE["cache"]["voice"] = vkey
vsrc = place(voice_wav, "voice.wav")
fx = {"version": 1, "nodes": [
    {"type": "highpass", "id": "n1", "label": "Remove Rumble", "params": {"frequency": 80, "q": 0.707, "poles": "2"}},
    {"type": "peaking", "id": "n2", "label": "Reduce Mud", "params": {"frequency": 250, "gain": -3, "q": 1.2}},
    {"type": "peaking", "id": "n3", "label": "Add Clarity", "params": {"frequency": 3000, "gain": 2.5, "q": 1}},
    {"type": "limiter", "id": "n4", "label": "Peak Ceiling", "params": {"limit": -1.5, "attack": 5, "release": 50, "level_out": 0}}]}
fx = V.get("fx_chain") or fx                  # a rack changed in Studio (read back by sync_back)
STATE["voice_fx"] = fx if V["fx"] else None
fx_attr = f' data-fx-chain="{html.escape(json.dumps(fx), quote=True)}"' if V["fx"] else ""
vsources = ", ".join(dict.fromkeys(clip_label(GROUPS[s["group"]]["voice"]) for s in SECS))
vlabel = f"Voice · {vsources} ({'denoised, ' if V['denoise'] else ''}cleaned, {V['lufs']} LUFS)"
hosts["audio"].append(f'      <audio id="voice" class="clip" data-label="{lab(vlabel)}" src="{vsrc}" data-start="0" data-duration="{TOTAL}" data-track-index="6" data-volume="{V.get("volume", 1)}"{fx_attr}></audio>')

# ---------------------------------------------------------------- 4. captions (one track)
C = {"on": True, "max_words": 3, "max_chars": 16, "gap": 0.3, "fix": {}, "skip": [], "accent_words": None,
     "style": {}, **E.get("captions", {})}
if C["on"] and words_out:
    st = {"size": 92, "color": "#FFFFFF", "accent": "#3DFF8A", **C["style"]}
    if "bottom" not in st:      # captions are placed by their bottom edge, inside the 9:16 text band
        # (y 168-1330, hyperframes types/vertical.md); an older "top" meant the first line's top edge
        st["bottom"] = min(1330, round(st["top"] + st["size"] * 1.02)) if "top" in st else 1300
    st.pop("top", None)
    skip = [(at(x), at(y)) for x, y in C["skip"]]
    clean = lambda w: re.sub(r"^[^\w']+|[^\w']+$", "", w)
    stop = set("a an and are as at be but by for from had has have he her his i i'm if in into is it its it's just me "
               "my of on or our she so than that the their them then there they this to too up us was we what when "
               "which who will with you your".split())
    accent = {x.lower() for x in C["accent_words"]} if C["accent_words"] is not None else None
    groups, cur = [], []
    for w in words_out:
        if any(x <= w["s"] < y for x, y in skip):
            if cur:
                groups.append(cur); cur = []
            continue
        if cur and (len(cur) >= C["max_words"] or w["section"] != cur[-1]["section"] or w["s"] - cur[-1]["e"] > C["gap"]
                    or len(" ".join(clean(x["w"]) for x in cur + [w])) > C["max_chars"] or re.search(r"[.?!,;:]$", cur[-1]["w"])):
            groups.append(cur); cur = []
        cur.append(w)
    if cur:
        groups.append(cur)
    data = []
    for gi, g in enumerate(groups):
        end = g[-1]["e"] + 0.35
        if gi + 1 < len(groups):
            end = min(end, groups[gi + 1][0]["s"])
        ws = []
        for k, w in enumerate(g):
            t = clean(w["w"])
            t = C["fix"].get(t, t)
            hl = (t.lower() in accent) if accent is not None else (t.lower() not in stop and (len(t) >= 6 or (t.isupper() and 2 <= len(t) <= 5)))
            ws.append({"id": f"caption-word-{gi}-{k}", "text": t.upper(), "start": w["s"], "end": w["e"], "highlight": hl})
        if accent is None and sum(x["highlight"] for x in ws) > 1:      # auto: one key word per caption
            best = max((x for x in ws if x["highlight"]), key=lambda x: len(x["text"]))
            for x in ws:
                x["highlight"] = x is best
        data.append({"id": f"caption-group-{gi}", "start": g[0]["s"], "end": r3(max(end, g[0]["s"] + 0.25)),
                     "text": " ".join(x["text"] for x in ws), "words": ws})
    cvars = [{"id": "size", "type": "number", "label": "Size", "default": st["size"], "min": 40, "max": 160, "unit": "px"},
             {"id": "color", "type": "color", "label": "Colour", "default": st["color"]},
             {"id": "accent", "type": "color", "label": "Key word colour", "default": st["accent"]},
             {"id": "bottom", "type": "number", "label": "Bottom edge from top", "default": st["bottom"], "min": 400, "max": 1330, "unit": "px"}]
    # every caption group is written into the HTML with a stable id (Studio's caption editor and
    # caption-overrides.json address them by id); the script only times them
    groups_html = "\n".join(
        f'          <div id="{g["id"]}" class="caption-group">' + "".join(
            f'<span id="{w["id"]}" class="caption-word{" k" if w["highlight"] else ""}">'
            f'{html.escape(w["text"] + (" " if k < len(g["words"]) - 1 else ""), quote=False)}</span>'
            for k, w in enumerate(g["words"])) + "</div>" for g in data)
    cues = json.dumps([[g["id"], g["start"], g["end"]] for g in data])
    write("compositions/captions.html", design_fit(f"""<!doctype html>
<html data-composition-variables='{html.escape(json.dumps(cvars), quote=True)}'>
  <head><meta charset="UTF-8" /></head>
  <body>
    <template id="captions-template">
      <link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@700;800;900&display=block" rel="stylesheet" />
      <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
      <style>
        #root {{ position: absolute; inset: 0; pointer-events: none; }}
        #cap {{ position: absolute; inset: 0; }}
        .caption-group {{ position: absolute; left: 90px; right: 90px; bottom: calc(100% - var(--bottom, {st['bottom']}) * 1px);
                         text-align: center; opacity: 0; transform-origin: 50% 100%;
                         font-family: Montserrat, sans-serif; font-weight: 900; font-size: calc(var(--size, {st['size']}) * 1px);
                         line-height: 1.02; color: var(--color, {st['color']}); letter-spacing: -1px; }}
        .caption-word {{ -webkit-text-stroke: 3px rgba(0,0,0,.55); paint-order: stroke fill;
                        text-shadow: 0 6px 18px rgba(0,0,0,.7), 0 0 4px rgba(0,0,0,.8); }}
        .caption-word.k {{ color: var(--accent, {st['accent']}); }}
      </style>
      <div id="root" data-composition-id="captions" data-width="{W}" data-height="{H}" data-duration="{TOTAL}">
        <div id="cap">
{groups_html}
        </div>
      </div>
      <script>
        (function () {{
          var T = {cues};
          var tl = gsap.timeline({{ paused: true }});
          T.forEach(function (c) {{
            var el = document.getElementById(c[0]);
            tl.fromTo(el, {{ scale: 0.85, opacity: 0 }}, {{ scale: 1, opacity: 1, duration: 0.12, ease: "back.out(2)" }}, c[1]);
            tl.set(el, {{ opacity: 0, visibility: "hidden" }}, c[2]);
          }});
          tl.to({{}}, {{ duration: {TOTAL} }}, 0);
          window.__timelines = window.__timelines || {{}};
          window.__timelines["captions"] = tl;
        }})();
      </script>
    </template>
  </body>
</html>
"""))
    if not (PROJ / "caption-overrides.json").exists():
        (PROJ / "caption-overrides.json").write_text("[]\n")
    hosts["captions"].append(f'      <div id="captions" class="scene" data-label="Captions ({len(data)})" data-composition-id="captions" data-composition-src="compositions/captions.html" '
                             f'data-start="0" data-duration="{TOTAL}" data-track-index="5" data-track-kind="captions" '
                             f'data-width="{W}" data-height="{H}" style="position:absolute;inset:0;z-index:5"></div>')

# ---------------------------------------------------------------- 5. graphics cards
# defaults per template: ("s", x) seconds after the card starts, ("end", x) seconds before it ends,
# ("frac", x) a fraction of its length. Override any of them in edit.json "times" (seconds or wN).
DEFAULT_TIMES = {"title": {"ACCENT_AT": ("frac", 0.8), "OUT": ("end", 0.45)}, "name": {"OUT": ("end", 0.3)},
                 "bubble": {"IN": ("s", 0.2), "POP": ("frac", 0.6), "OUT": ("end", 0.35)}, "chip": {"IN": ("s", 0.1)},
                 "steps": {"BADGE": ("frac", 0.5), "OUT": ("end", 0.45)}, "videocard": {"PULSE": ("frac", 0.5), "OUT": ("end", 0.4)}}
STATE.setdefault("hosts", {})
gids = [slug(g["id"]) for g in E.get("graphics", [])]
for gid in gids:                 # a card's host id is its composition id, unique on the page
    if gids.count(gid) > 1 or gid in ("root", "main", "captions", "voice", "music") or re.match(r"(cut|cutout|broll|sfx)-", gid):
        sys.exit(f"graphic id {gid!r} is already used (by another graphic, a section, the captions or a sound): rename it in edit.json")
for g in E.get("graphics", []):
    tpl = SKILL / "cards" / f"{g['card']}.html"
    if not tpl.exists():
        sys.exit(f"graphic {g['id']}: no card template {g['card']} (have: {', '.join(p.stem for p in (SKILL / 'cards').glob('*.html'))})")
    start = at(g["at"])
    dur = at(g["until"]) - start if "until" in g else float(g.get("dur", 2))
    gid = slug(g["id"])
    text = tpl.read_text().replace("__ID__", gid).replace("__W__", str(W)).replace("__H__", str(H))
    times = {**DEFAULT_TIMES.get(g["card"], {}), **g.get("times", {})}
    for k, v in times.items():
        if isinstance(v, tuple):
            kind, x = v
            local = x if kind == "s" else dur - x if kind == "end" else dur * x
        elif isinstance(v, str):
            local = at(v) - start                              # anchored to a word
        else:
            local = v
        text = text.replace(f"__{k}__", f"{max(0, min(dur, local)):.3f}")
    text = re.sub(r"<!--.*?-->\n?", "", text, flags=re.S)
    write(f"compositions/{gid}.html", design_fit(text))
    m = re.search(r"data-composition-variables='([^']*)'", tpl.read_text())
    v = {d["id"]: d.get("default") for d in json.loads(m.group(1))} if m else {}
    v.update(g.get("vars", {}))
    names = {"title": f"Title: {v.get('text', '')} {v.get('accent_text', '')}", "name": f"Name card: {v.get('name', '')}",
             "bubble": f"Comment bubble: {v.get('tag', '')} {v.get('word', '')}", "chip": f"CTA chip: {v.get('label', '')} {v.get('word', '')}",
             "steps": f"Steps: {v.get('step1', '')} → {v.get('step2', '')} → {v.get('step3', '')}", "videocard": "Video card"}
    g_label = g.get("label") or names.get(g["card"], f"{g['card'].title()}: {g['id']}")
    LABELS[gid] = g_label
    z, layer = (1, "behind") if g.get("layer", "front") == "behind" else (4, "front")
    vals = g.get("vars", {})
    vv = f" data-variable-values='{html.escape(json.dumps(vals), quote=True)}'" if vals else ""
    hosts[layer].append(f'      <div id="{gid}" class="scene" data-label="{lab(g_label)}" data-composition-id="{gid}" data-composition-src="compositions/{gid}.html" '
                        f'data-start="{r3(start)}" data-duration="{r3(dur)}" data-track-index="{1 if layer == "behind" else 4}" '
                        f'data-track-kind="graphics" data-width="{W}" data-height="{H}"{vv} style="position:absolute;inset:0;z-index:{z}"></div>')
    STATE["hosts"][g["id"]] = {"data-start": r3(start), "data-duration": r3(dur), "vars": vals}

# ---------------------------------------------------------------- 6. b-roll, music, sfx
for n, x in enumerate(E.get("broll", [])):
    c = CLIPS[x["clip"]]
    src = place(c["src"], f"{x['clip']}{Path(c['src']).suffix.lower()}")
    hosts["broll"].append(f'      <video id="broll-{n + 1}" class="clip" data-label="{lab(x.get("label") or "B-roll: " + clip_label(x["clip"]))}" src="{src}" muted playsinline data-start="{r3(at(x["at"]))}" '
                          f'data-duration="{x.get("dur", 2)}" data-media-start="{x.get("from", 0)}" data-track-index="3" '
                          f'style="position:absolute;inset:0;width:100%;height:100%;object-fit:cover;z-index:3"></video>')
footage = Path(M["footage"])
mu = E.get("music")
if mu:
    src = place(footage / mu["file"], "music" + Path(mu["file"]).suffix.lower())
    speech, cur = [], None
    for w in words_out:
        if cur and w["s"] - cur[1] < 0.6:
            cur[1] = w["e"]
        else:
            cur = [w["s"], w["e"]]; speech.append(cur)
    duck, pts = mu.get("duck", 0.35), [{"t": 0, "v": 1}]
    for s0, s1 in speech:
        pts += [{"t": r3(max(0, s0 - 0.25)), "v": 1}, {"t": r3(s0), "v": duck}, {"t": r3(s1), "v": duck}, {"t": r3(s1 + 0.3), "v": 1}]
    lane = {"version": 1, "lanes": [{"target": "volume", "points": pts}]}
    hosts["audio"].append(f'      <audio id="music" class="clip" data-label="{lab(mu.get("label") or "Music: " + Path(mu["file"]).stem + " (ducked)")}" src="{src}" data-start="0" data-duration="{TOTAL}" data-track-index="7" '
                          f'data-volume="{mu.get("volume", 0.3)}" data-automation="{html.escape(json.dumps(lane), quote=True)}"></audio>')
for n, x in enumerate(E.get("sfx", [])):
    src = place(footage / x["file"], f"sfx-{n + 1}" + Path(x["file"]).suffix.lower())
    hosts["audio"].append(f'      <audio id="sfx-{n + 1}" class="clip" data-label="{lab(x.get("label") or "SFX: " + Path(x["file"]).stem)}" src="{src}" data-start="{r3(at(x["at"]))}" data-duration="{x.get("dur", 1)}" '
                          f'data-track-index="{8 + n}" data-volume="{x.get("volume", 0.5)}"></audio>')

# ---------------------------------------------------------------- 7. the page and the notes
order = ["cut", "behind", "cutout", "broll", "front", "captions", "audio"]
labels = {"cut": "picture: one card per section, all angles inside", "behind": "graphics behind the speaker",
          "cutout": "the speaker, cut out", "broll": "b-roll", "front": "graphics in front",
          "captions": "captions: one track", "audio": "sound"}
body = "\n".join(f"      <!-- {labels[k]} -->\n" + "\n".join(hosts[k]) for k in order if hosts[k])
write("index.html", f"""<!doctype html>
<html lang="en" data-resolution="{'portrait' if H > W else 'landscape'}">
  <head>
    <meta charset="UTF-8" />
    <meta name="viewport" content="width={W}, height={H}" />
    <link href="https://fonts.googleapis.com/css2?family=Montserrat:wght@700;800;900&display=block" rel="stylesheet" />
    <script src="https://cdn.jsdelivr.net/npm/gsap@3.14.2/dist/gsap.min.js"></script>
    <style>
      * {{ margin: 0; padding: 0; box-sizing: border-box; }}
      html, body {{ margin: 0; width: {W}px; height: {H}px; overflow: hidden; background: #000; }}
      #root {{ position: relative; width: 100%; height: 100%; overflow: hidden; }}
    </style>
  </head>
  <body>
    <div id="root" data-composition-id="main" data-start="0" data-duration="{TOTAL}" data-width="{W}" data-height="{H}">
{body}
    </div>
    <script>
      const tl = gsap.timeline({{ paused: true }});
      window.__timelines["main"] = tl;
    </script>
  </body>
</html>
""", card=False)

rows = "\n".join(f"| {s['id']} | {s['out']:.2f}-{s['out'] + s['dur']:.2f}s | {s['group']} {s['a']:.2f}-{s['b']:.2f} | {s['angle']} "
                 f"({len(s['angles'])} angles) | {'cut-out' if s.get('cutout') else ''} {'blur' if s.get('blur') else ''} | {s.get('note', '')} |"
                 for s in SECS)
gl = "\n".join(f"| {g['id']} | {g['card']} | {g.get('layer', 'front')} | {html.escape(json.dumps(g.get('vars', {})))} |"
               for g in E.get("graphics", []))
write("STORYBOARD.md", f"""# {E.get('title', PROJ.name)}

Hot-loaded by the studio-hotload skill from `{EDIT}` ({TOTAL:.2f}s, {W}x{H}).
That edit list is the source of truth. To change the cut, the angles or the cards structurally,
edit it and re-run `hotload.py`; it reads changes made here in Studio first (angle and blur
settings, card timing, card settings), so they are kept. Card files edited by hand are not
overwritten.

## Picture: sections (each card holds every synced angle; its Angle setting picks one)
| Section | Time | Source | Angle | Layers | Note |
|---|---|---|---|---|---|
{rows}

## Graphics
| Card | Template | Layer | Settings |
|---|---|---|---|
{gl}

## Sound
Voice: best mic per take, cut on the same edges as the picture, levelled to {V['lufs']} LUFS
{'(denoised) ' if V['denoise'] else ''}with an editable effects rack (Remove Rumble, Reduce Mud, Add Clarity, Peak Ceiling).
""", card=False)
# ---------------------------------------------------------------- 8. routing for Studio's own Claude
# Studio's Claude reads the project's CLAUDE.md. A marked block tells it to make edits through this
# skill, so "remove background noise" or "use camera 2 here" takes the same tested path as here.
CMD = f'"{PY}" "{SKILL / "scripts"}'
route = f"""<!-- studio-hotload:start (rewritten by every hot-load; edit outside these markers) -->
## This project is hot-loaded by the studio-hotload skill

It was built from footage by the `studio-hotload` skill. Its source of truth is the edit list
`{EDIT}`. Make structural and sound changes there and re-run the hot-load; it keeps every change
made in Studio (angles, card timing and settings, names) and never overwrites a hand-edited card.

    {CMD}/hotload.py" "{EDIT}"

How to handle common requests in this project:
- **Remove background noise / clean the voice / hiss / hum**: set `"voice": {{"denoise": true,
  "strength": 18}}` in the edit list (24 for a noisy room, 12 for light), re-run the hot-load.
  It rebuilds the Voice track with DeepFilterNet, in sync, at -14 LUFS. Do not try EQ or a gate
  for this; they cannot remove noise under speech.
- **Switch camera for a section**: change that section card's Angle setting, or set the section's
  `"angle"` in the edit list. Re-run the hot-load if the section has a cut-out (it is rebuilt for
  the new camera).
- **Zoom in / out somewhere**: add `{{"at": <seconds into the section>, "scale": 1.12}}` and a
  later `{{"scale": 1.0}}` to that section's `"zooms"`, or run
  `{CMD}/analyze.py" "{EDIT}" --zooms` for a proposal; re-run the hot-load.
- **Use another take, cut or reorder lines**: edit `"sections"` (times from
  `{WORK}/script.md`), re-run the hot-load.
- **Graphics**: edit `"graphics"` (anchors from `{WORK}/timeline.md`) or change a card's
  settings in Studio's Variables panel.
Do not render or start servers from here; Studio does both.
<!-- studio-hotload:end -->
"""
cm = PROJ / "CLAUDE.md"
cur = cm.read_text() if cm.exists() else ""
if "<!-- studio-hotload:start" in cur:
    cur = re.sub(r"<!-- studio-hotload:start.*?<!-- studio-hotload:end -->\n?", "", cur, flags=re.S)
if write_if_changed(cm, cur.rstrip() + ("\n\n" if cur.strip() else "") + route):
    written.append("CLAUDE.md")

STATE["labels"] = LABELS
for k, v in LABELS.items():
    hist = STATE.setdefault("label_history", {}).setdefault(k, [])
    if v not in hist:
        hist[:] = (hist + [v])[-30:]
STATE["fp"] = 2
save(STATE_F, STATE)
save(EDIT, E)
print(f"{len(SECS)} sections, {TOTAL:.2f}s -> {PROJ}")
print(f"  wrote {len(written)}: {', '.join(written) or '-'}")
print(f"  unchanged {len(kept)}")
if skipped:
    print(f"  NOT overwritten (edited by hand since last hot-load; --force to replace): {', '.join(skipped)}")
if undone:
    print(f"  NOT overwritten (undone in Studio back to an earlier hot-load; ask the user, then --force "
          f"to re-apply): {', '.join(undone)}")
print(f"  timeline words for anchoring cards: {WORK}/timeline.md")

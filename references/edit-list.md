# edit.json — the edit list

One file decides the whole edit. `hotload.py` turns every entry into a card in the Studio
project. Times in `sections` are on the group's reference clock (as in `script.md`); every other
time is on the output timeline: seconds, or `wN` = the start of output word N (`wN.e` = its end),
listed in `<work>/timeline.md` after the first hot-load. The example below is annotated; the real
file is plain JSON (no comments).

```jsonc
{
 "title": "Edit videos with AI",
 "project": "Edit videos with AI",            // Studio project name (~/.hyperframes-studio/<name>) or a path
 "format": {"width": 1080, "height": 1920, "fps": 30},

 "sections": [                                  // the cut, in order; one multicam card each
  {"id": "s01", "group": "g1", "from": 1.21, "to": 3.42,
   "angle": "c03_A-cam",                        // which angle shows (a clip id, or a virtual angle id)
   "virtual": [{"id": "close", "of": "c03_A-cam", "zoom": 1.5, "y": 0, "label": "close-up"}],   // optional crop-in angles
   "blur": true,                                // portrait-mode background (pair with cutout)
   "background": {"mode": "image", "src": "backgrounds/studio.png"},
                                                // original | blur | dim ("amount": 0.55) | color ("color": "#0E2A1F")
                                                // | image ("src") | video ("src", "from", "blur": px);
                                                // anything but original turns the cut-out on. Replaced
                                                // backgrounds clean the old room's colour off the hair
                                                // edges automatically ("choke": 0-3 to tune the edge)
   "cutout": true,                              // speaker cut out on its own card, for behind-graphics
   "zooms": [{"at": 0.9, "scale": 1.12, "dur": 0.12}, {"at": 2.1, "scale": 1.0, "dur": 0.25}],
                                                // section-local seconds; analyze.py --zooms proposes them
   "snap": true,                                // move edges onto the real speech (default)
   "note": "intro"}
 ],

 "voice": {"denoise": "auto", "lufs": -14, "fx": true},  // "auto" = decided by analyze.py --voice;
                                                          // or true + "strength": 12|18|24, or false

 "captions": {"on": true, "max_words": 3, "max_chars": 16, "gap": 0.3,
              "fix": {"Simranji": "Simranjeet"},          // misheard words -> confirmed spelling
              "skip": [["w2", "w7.e"]],                    // no captions here (name card shows)
              "accent_words": null,                        // null = auto key word; or ["AI", "workflow"]
              "style": {"size": 92, "color": "#FFFFFF", "accent": "#3DFF8A", "top": 1272}},

 "graphics": [                                  // template cards from cards/
  {"id": "title", "card": "title", "layer": "behind", "at": 0, "until": "w19",
   "vars": {"text": "EDIT WITH", "accent_text": "AI"},
   "times": {"ACCENT_AT": "w18", "OUT": "w19"}}
 ],

 "broll":  [{"clip": "c02_space", "at": "w30", "dur": 2, "from": 0}],     // covers the speaker
 "music":  {"file": "music/bed.mp3", "volume": 0.3, "duck": 0.35},       // file relative to the footage folder
 "sfx":    [{"file": "sfx/whoosh.wav", "at": "w19", "volume": 0.5}]
}
```

## Cards and their settings (editable in Studio's Variables panel)

| Card | Settings | Times (card-local, override in "times") |
|---|---|---|
| `title` | text, accent_text, accent, size | ACCENT_AT (default 80% in), OUT (0.45 s before end) |
| `name` | name, accent, top | OUT (0.3 s before end) |
| `bubble` | tag, word, accent | IN (0.2 s), POP (60%), OUT (0.35 s before end) |
| `chip` | label, word, accent, top | IN (0.1 s) |
| `steps` | step1, step2, step3, badge, accent | BADGE (50%), OUT (0.45 s before end) |
| `videocard` | accent | PULSE (50%), OUT (0.4 s before end) |
| section `cut-*` | angle (every synced angle + virtual ones), blur | zooms from edit.json |

Cameras are numbered per take in file order and named everywhere as `Camera 2 · B-cam` (a crop-in
angle: `Camera 1 close-up · A-cam`): in the section names, the angle rows inside each section and
the Angle dropdown. Name a virtual angle with `"label"`; give any card its own name with `"label"`.
| `captions` | size, color, accent, top | from the words |

`layer`: `behind` = between the background and the cut-out (needs `cutout` on that section to
read as behind the head), `front` = above the speaker. A `times` value that is a word anchor
(`w22`) is converted to card-local time for you.

## Adding a card template

Copy one in `cards/`. Rules: everything inside `<template>`; ids prefixed `__ID__-`; root
`<div id="__ID__-root" data-composition-id="__ID__" data-width="__W__" data-height="__H__">`;
settings declared on `<html data-composition-variables=...>` and used through `data-var-text`
or `var(--name)` in CSS (so Studio edits apply live); colours never animated by GSAP (stack two
copies and fade instead); timing placeholders `__NAME__` filled from "times"; text that sits
behind the speaker carries `data-layout-allow-occlusion`. Add its defaults to `DEFAULT_TIMES`
in `hotload.py`, then run `check.py`.

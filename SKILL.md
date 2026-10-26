---
name: studio-hotload
description: Edits a folder of raw footage (several takes, several camera angles, a separate mic, b-roll) into a short-form video built as cards in a live HyperFrames Studio project, so the user opens Studio and every edit is already there to change by hand. Sorts the dump and syncs angles and mic by their sound, transcribes everything into one script, flags repeated takes across files, proposes an edit list (best take per line, angle per section, cuts snapped to the speech, graphics pinned to spoken words), then hot-loads it — one multicam card per section with an Angle setting to switch cameras, speaker cut-out, cleaned and levelled voice with an effects rack, one caption track, title, name, call-to-action, steps and video cards with editable texts and colours, music ducked under the voice — and re-runs keep changes made in Studio. Renders the final video with Studio's own engine and checks it. Use whenever the user gives a footage folder or dump to edit, mentions multiple angles, multicam, takes or retakes across files, wants the edit loaded into HyperFrames Studio, wants every edit as cards or layers they can change, or asks to hot-load, rebuild or re-render a Studio project from footage. For a single already-recorded clip with no Studio, talking-head-edit also works.
---

# Studio hot-load

Turns a footage dump into a Studio project where every edit decision is a card. The edit list
(`edit.json`) is the single source of truth; `hotload.py` writes cards from it into the live
project, and Studio redraws as files change. Nothing is built elsewhere and converted.

## Rules that shape everything

**Two approvals.** The user approves the edit list (step 3) before anything is built, and the
final render (step 6). Everything between is visible and changeable in Studio.

**Every card has a name.** Each section, angle, cut-out, graphic, caption track and sound gets a
`data-label` that Studio shows on its timeline (e.g. `2. "I'm here to teach you…" · B-cam`,
`Title: EDIT WITH AI`, `Voice · lav-mic (cleaned, -14 LUFS)`). A name set in edit.json
(`"label"`) or renamed in Studio is kept.

**Studio wins.** Before regenerating, `hotload.py` reads back what the user changed in Studio
(a section's Angle or Blur setting, a card dragged or retimed, a card's settings) into
edit.json. A card file edited by hand is never overwritten without `--force`. Edits are detected by what the
HTML means, not its bytes: Studio re-serializes every file it opens and stamps `data-hf-id`
on elements, and neither counts as an edit; those ids are carried over into rewritten files so
Studio's history and comments stay attached. Never write into
the project's app-owned folders (`.hyperframes`, `.thumbnails`, `.claude`, `renders`, caches).

**One editor at a time.** Do not hot-load while Studio's Claude is mid-run on the same project.
Inside Studio (Studio's Claude loads this skill too) do not start servers or render: Studio does
both; use `check.py` and leave the render to Studio's Export button or to step 6 run from outside.

**The editing judgement is Claude's job, not the user's.** Three things are decided by Claude on
every video, from evidence, without being asked, and each decision is shown with a one-line
reason: a clean voice (step 3a), the camera for every section (step 3b), and where to zoom in and
out (step 4a). The user approves or overrides; they should never have to request these.

**Keep the computer cool.** Heavy work (transcription, cut-outs, renders) runs at low priority,
one job at a time, in the background when long. Say how long each heavy step will take.

**Reuses talking-head-edit.** Transcription, HDR->SDR, cut-out, voice clean-up and the QA
checks are talking-head-edit's tested scripts; that skill must be installed (it shares the
venv). If it is missing, say so and stop.

**HyperFrames rules the syntax (tested with CLI 0.8.200).** This skill drives the order of
work; the HyperFrames skills are the authority on the HTML: `hyperframes` (the contract in its
SKILL.md; `references/format.md` for scenes and attributes, `captions.md`, `overlays.md` for
cards over a talking head, `motion.md` for punch-ins, `types/vertical.md` for 9:16),
`hyperframes-cli` (`check --json` is the gate; `lint`, `validate` and `inspect` are old
aliases) and `media-use` (`references/mixing.md` for volume, fades, ducking and the effects
rack). `hotload.py` already writes what they require, and a hand-made card must too: every card
is a scene file in `compositions/` with its styles, markup and scripts inside `<template>`, its
root `<div id="root">` styled as `#root`, and its host id equal to its `data-composition-id` and
timeline key; media paths are root-relative (`assets/…`); every `<video>` is `muted` (the voice
is its own `<audio>`); hosts carry `data-track-kind` (`graphics`, `captions`, or `video` for the
picture cards); every word sits in the 9:16 band y 168-1330 (captions end at y 1300). One
deliberate exception: a section's Blur setting is a CSS blur on the footage, so it switches live
in Studio. HyperFrames says to use its media treatment instead, but on 0.8.200 a treated
`<video>` inside a scene file renders black (tested). To the user, Studio is the HyperFrames
desktop app; this skill says Studio for short.

## Paths

```bash
S=~/.claude/skills/studio-hotload/scripts
PY=~/.talking-head-edit/venv/bin/python
```

Work files go to `<footage>/_hotload/` (media.json, script.md, edit.json, timeline.md, cut-outs,
voice). The Studio project lives in `~/.hyperframes-studio/<project name>/`.

## Timing (Apple M4, low priority, ~17 s of footage in 5 files)

| Step | Time |
|---|---|
| ingest (probe, HDR->SDR, transcribe 5 files, sync) | ~20 s |
| script | <1 s |
| first hot-load with 2 cut-outs | ~55 s (cut-outs dominate: ~6x real time each) |
| re-hot-load after a change | <1 s unless a cut-out or the voice must be rebuilt |
| check with 6 snapshots | ~40 s |
| final render, delivery quality, 2 workers | ~4.5 min for 17 s (render.py decodes only the chosen angle; draft quality is faster) |

## Workflow

### 0. Setup

`bash ~/.claude/skills/talking-head-edit/scripts/setup.sh` (once). Studio must be installed
(hyperframes.dev); the render and check use the `hyperframes` it bundles, else
`npx hyperframes@0.8.200`. If setup reports the HyperFrames skills missing, or retired ones
(`hyperframes-core`, `hyperframes-studio`, `embedded-captions`, …) still installed, follow
talking-head-edit's step 0: install the four core skills (`hyperframes`, `hyperframes-cli`,
`hyperframes-registry`, `media-use`) and remove the retired ones, after asking.

### 1. Ingest the dump

```bash
$PY $S/ingest.py "<footage folder>" --language en
```

Prints one line per group: files that recorded the same moment (angles + mic) with their sync
offsets, and the chosen voice source (a separate mic beats a camera). Check it with the user:
"g1 = A-cam + B-cam (+1.50 s) + lav mic; g2 = take two; 1 silent b-roll". A file in the wrong
group or a missing angle is fixed here (rename/move files, `--min-confidence`), not later.

### 2. Read the script

```bash
$PY $S/script.py "<footage>/_hotload/media.json"
```

`script.md` lists every line of every group on its reference clock, pauses, and repeated lines
(a restart inside a file, or the same line recorded again in another take; the later attempt is
usually the keeper). Confirm proper names with the user.

### 3. Write the edit list (approval)

Write `<footage>/_hotload/edit.json` per `references/edit-list.md`:
- **Sections:** the kept takes in order. `from`/`to` = first/last kept word on the group clock
  (from script.md). One section per beat where the angle could change.
- **Angles:** propose one per section with a reason (wide for set-up lines, close-up for the
  key line or punchline, switch on a new thought; avoid switching inside a sentence). Offer a
  virtual close-up (`virtual`) when there is only one camera.
- **Background** per section (`"background"`): original, blur, dim, a brand colour, an image or a
  video behind the speaker; anything but original cuts the speaker out. Dim or blur hides edge
  flaws best; a replaced background shows hair edges, so check a close snapshot of the hairline.
- Leave graphics for after the first hot-load (they anchor to output words).

#### 3a. Voice: measure, then clean (Claude's call)

```bash
$PY $S/analyze.py "<footage>/_hotload/edit.json" --voice
```

It measures each take's voice source: room tone (noise floor), speech level, the gap between them
(SNR) and mains hum. Leave `"voice": {"denoise": "auto"}` (the default) and the hot-load applies
the recommendation: no denoise in a quiet room (floor below -60 dBFS, SNR over 35 dB, no hum);
otherwise DeepFilterNet at 12 dB (light, SNR 30+), 18 dB (normal) or 24 dB (noisy, SNR under 20).
Override only with a reason (e.g. music in the room you want kept). Claude cannot hear the
result: tell the user what was done and why, and ask them to listen once for a processed sound.

#### 3b. Angles: look, then choose (Claude's call)

```bash
$PY $S/analyze.py "<footage>/_hotload/edit.json" --angles
```

For every section it saves `analysis/angles/<section>.jpg` (one row per camera: start, middle,
end) and prints sharpness, brightness, clipped highlights and motion per camera. **Look at every
sheet** and choose per section, using in order:
1. The face: eyes visible and in focus, not blocked by a hand or mic, not cut by the frame edge.
2. Technical: sharpest, no blown highlights or crushed blacks (the numbers back up the eye).
3. Story: wide for set-up and context, close-up for the key line, a number, a punchline or
   emotion; change camera on a new thought, never inside a sentence; avoid the same camera for
   more than ~8 s when another is good; a hand gesture that matters needs the angle showing it.
4. One camera only: use a virtual close-up (`virtual`) for the key lines.
Write `"angle"` per section and keep the one-line reason in `"note"`.

Show the user a short table (section, time, line, camera, why, voice decision) and **wait for approval**.

### 4. Hot-load

```bash
$PY $S/hotload.py "<footage>/_hotload/edit.json"
```

Creates the Studio project if needed and writes the section, cut-out, voice and caption cards.

#### 4a. Zooms: find the moments (Claude's call)

```bash
$PY $S/analyze.py "<footage>/_hotload/edit.json" --zooms
```

It finds stressed content words, key words, acronyms and numbers, and punchlines before a pause,
ignoring fillers and the first 0.4 s / last 0.5 s of a section (a cut is already a change), and
proposes per section: snap in (x1.10-1.15, 0.12 s) on the moment, ease back out (0.25 s) on the
next thought, at least 2.5 s between zooms, about one per 3 s at most; a slow push (x1.06) through
a long calm line with nothing to punch. Treat it as a draft: keep the zooms that land on meaning,
drop ones that fight a graphic or a camera change, add one where the script has an obvious beat
it missed. Copy the result into each section's `"zooms"` and hot-load again.

Then read `<footage>/_hotload/timeline.md` (output words `wN:word@time`), add the graphics to
edit.json anchored to words (`"at": "w19"`, `"until": "w23"`, `"times": {"POP": "w22"}`) and
captions `skip` where a name card shows, and hot-load again. Check before telling the user:

```bash
$PY $S/check.py "<project name>" --at 0.6,5.6,9.6 --out "<footage>/_hotload/snapshots"
```

It runs `hyperframes check --json` on a mirror of the project and prints every error and warning
with its fix; it exits 1 on an error. 0 errors required; weigh each warning (a `line_unread` on a
card that leaves too fast is a timing note for edit.json, not a defect). **Look** at the contact
sheet: the right angle in each section, the head in front of behind-graphics, captions readable
and spelled right, nothing over the face, no word above y 168 or below y 1330 of the 9:16 frame
(the platform's own UI covers those). Then tell the user to open the project in Studio (close and
reopen it if it was already open).

**Getting the project into Studio's list.** Studio lists only projects it created or imported
(its own recents file), not every folder in `~/.hyperframes-studio`. Two ways, pick one:
- Hot-load into a project Studio made: the user clicks **New project** in Studio, and edit.json
  `"project"` is set to that project's name (e.g. "Untitled"). hotload.py overwrites its starter
  page. Ask before using an existing project that already has work in it.
- Or let hotload.py create the folder, then the user imports it once: Studio sidebar →
  **Import projects** → pick it. After that it stays listed and later hot-loads show up live.
Never edit Studio's own recents file.

### 5. The user refines in Studio

They can switch a section's camera (select the section card, change **Angle** in the Variables
panel), toggle Blur, drag or retime cards, edit card texts and colours, trim and split, adjust
the voice's effects rack, or ask Studio's Claude. For a structural change (another take, a new
section, a new card) edit edit.json and re-run hotload; it keeps their Studio changes and
reports any hand-edited file it left alone. If a section's angle changes and it has a cut-out,
re-run hotload so the cut-out is rebuilt for the new angle.

### 6. Final render (approval)

```bash
$PY $S/render.py "<project name>" "<footage>/exports/final.mp4"
```

Same engine as Studio's Export, then the QA report (black frames/edges, first frame, HDR,
audio/video length, loudness, true peak). Look at `final-qa/sheet.jpg`. Send the file with what
was checked and the reminder that Claude cannot watch motion or hear the mix.

## What this will not do

- Watch or listen: the final check of motion and sound is the user's.
- Separate two people in one shot (cut-outs treat everyone as one foreground).
- Keep a cut-out in step with an angle switched in Studio until hotload is re-run.
- Make up likenesses of real people, or use unlicensed media.

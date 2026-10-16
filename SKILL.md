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

**Keep the computer cool.** Heavy work (transcription, cut-outs, renders) runs at low priority,
one job at a time, in the background when long. Say how long each heavy step will take.

**Reuses talking-head-edit.** Transcription, HDR->SDR, cut-out, voice clean-up and the QA
checks are talking-head-edit's tested scripts; that skill must be installed (it shares the
venv). If it is missing, say so and stop.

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
(hyperframes.dev); the render and check use the `hyperframes` it bundles, else `npx hyperframes`.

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
- **Cut-out + blur** on sections that will have graphics behind the head.
- Leave graphics for after the first hot-load (they anchor to output words).

Show the user a short table (section, time, line, angle, why) and **wait for approval**.

### 4. Hot-load

```bash
$PY $S/hotload.py "<footage>/_hotload/edit.json"
```

Creates the Studio project if needed and writes the section, cut-out, voice and caption cards.
Then read `<footage>/_hotload/timeline.md` (output words `wN:word@time`), add the graphics to
edit.json anchored to words (`"at": "w19"`, `"until": "w23"`, `"times": {"POP": "w22"}`) and
captions `skip` where a name card shows, and hot-load again. Check before telling the user:

```bash
$PY $S/check.py "<project name>" --at 0.6,5.6,9.6 --out "<footage>/_hotload/snapshots"
```

0 errors required. **Look** at the contact sheet: the right angle in each section, the head in
front of behind-graphics, captions readable and spelled right, nothing over the face. Then tell
the user to open the project in Studio (close and reopen it if it was already open).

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

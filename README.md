# studio-hotload

A [Claude Code](https://claude.com/claude-code) skill that edits a folder of raw footage into a
short-form video built as **cards in a live [HyperFrames Studio](https://www.hyperframes.dev/)
project**. You open Studio and every edit is already there: one card per section with every
camera angle inside (switch with a setting), the speaker cut out, the voice cleaned and levelled,
captions on one track, graphics with editable texts and colours. Change anything in Studio; the
next hot-load keeps your changes.

## Flow

| Step | What happens | You approve |
|---|---|---|
| 1. Ingest | Probe every file, HDR to SDR, transcribe, group files that recorded the same moment by their sound (angles + mic), find the best voice | the grouping |
| 2. Script | Every line of every take on one clock, repeated takes flagged across files | names |
| 3. Edit list | `edit.json`: best take per line, angle per section, cuts snapped to the speech | ✅ |
| 4. Hot-load | Every decision becomes a card in the Studio project; re-runs read Studio changes back first | |
| 5. Refine | In Studio, by hand or with Studio's Claude | |
| 6. Render | Studio's own engine + automatic checks | ✅ |

## Cards

- **Section (multicam):** every synced angle of that moment, plus optional virtual close-ups;
  an **Angle** setting picks the one on screen, **Blur** gives a portrait-mode background.
- **Cut-out:** the speaker with a transparent background, so graphics can sit behind the head.
- **Voice:** the best mic, cut on the same edges as the picture, levelled to -14 LUFS, with
  Studio's effects rack (rumble, mud, clarity, ceiling); optional noise removal.
- **Captions:** one track, timed to the words, names corrected, size/colours/position as settings.
- **Graphics:** title, name, comment bubble, call-to-action chip, steps, video card.
- **B-roll, music** (ducked under the voice), **sound effects**.

## Requirements

- macOS on Apple Silicon, HyperFrames Studio app
- The [talking-head-edit](https://github.com/Pavitegh/talking-head-edit) skill, installed and
  set up (this skill reuses its transcription, cut-out, voice and QA scripts and its venv)
- HyperFrames CLI 0.8.200 (the one Studio bundles, else `npx hyperframes@0.8.200`) and its
  current skills: `hyperframes`, `hyperframes-cli`, `hyperframes-registry`, `media-use`

## Install

```bash
git clone https://github.com/Pavitegh/studio-hotload ~/.claude/skills/studio-hotload
```

## Use

Put everything you shot in one folder (takes, angles, mic files, b-roll, `music/`, `sfx/`),
open Claude Code and say "edit this footage into Studio", or run `/studio-hotload`.

A project the skill creates appears in Studio after a one-time **Import projects** (Studio
sidebar). Or make a **New project** in Studio first and tell Claude its name; it loads into that.

## Layout

```
SKILL.md                  the workflow Claude follows
references/edit-list.md   edit.json format, card settings, adding a card template
cards/                    graphics card templates (Studio sub-compositions with settings)
studio-template/          files a new Studio project starts with
scripts/
  ingest.py               sort, convert, transcribe, sync the footage dump
  script.py               one script of every take, repeated lines flagged
  hotload.py              edit.json -> cards in the live Studio project (two-way)
  check.py                Studio's checker + snapshots on a mirror of the project
  render.py               final render with Studio's engine + QA
  shared.py               paths; reuse of talking-head-edit
```

## Limits

Claude sees stills, transcripts and measurements, not motion or sound. `render.py` decodes only
the chosen angle of each multicam card; Studio's own Export decodes them all, so it is slower.
A cut-out follows the angle chosen at the last hot-load.

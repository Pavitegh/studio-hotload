"""Shared paths for studio-hotload. The heavy lifting (transcription, HDR->SDR, cut-out, voice,
QA) is done by talking-head-edit's tested scripts; this skill reuses them, never copies them.

Run every .py here with talking-head-edit's venv:  ~/.talking-head-edit/venv/bin/python
"""
import json
import os
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
SKILL = HERE.parent
THE = Path(os.environ.get("TALKING_HEAD_EDIT_SKILL", Path.home() / ".claude/skills/talking-head-edit")) / "scripts"
if not (THE / "common.py").exists():
    sys.exit(f"talking-head-edit not found at {THE}: install it first (studio-hotload reuses its scripts)")
sys.path.insert(0, str(THE))
from common import COOL, PY, duration, envelope, is_hdr, probe, speech_threshold, video_info  # noqa: E402,F401

STUDIO_HOME = Path(os.environ.get("HYPERFRAMES_STUDIO_HOME", Path.home() / ".hyperframes-studio"))
APP_HF = Path.home() / "Library/Application Support/HyperFrames/agent-cli/bin/hyperframes"
HF_VERSION = "0.8.200"          # the CLI these scripts and cards are tested with (studio-template pins it too)
APP_OWNED = {".hyperframes", ".thumbnails", ".claude", "renders", ".transcode-cache", ".waveform-cache"}
VIDEO_EXT = {".mp4", ".mov", ".m4v", ".mkv", ".webm", ".avi", ".mts"}
AUDIO_EXT = {".wav", ".mp3", ".m4a", ".aac", ".flac", ".aif", ".aiff", ".caf"}
IMAGE_EXT = {".png", ".jpg", ".jpeg", ".webp", ".heic"}


def hyperframes():
    """The CLI Studio itself uses (same engine version as the app), else npx at the tested version."""
    return [str(APP_HF)] if APP_HF.exists() else ["npx", "-y", f"hyperframes@{HF_VERSION}"]


def run(cmd, **kw):
    return subprocess.run([str(c) for c in cmd], check=True, **kw)


def load(path):
    return json.loads(Path(path).read_text())


def save(path, data):
    Path(path).parent.mkdir(parents=True, exist_ok=True)
    Path(path).write_text(json.dumps(data, indent=1, ensure_ascii=False) + "\n")


def write_if_changed(path, text):
    """Hot-load primitive: Studio reloads on every write, so only touch files that changed."""
    path = Path(path)
    if path.exists() and path.read_text() == text:
        return False
    path.parent.mkdir(parents=True, exist_ok=True)
    tmp = path.with_suffix(path.suffix + ".tmp")
    tmp.write_text(text)
    tmp.replace(path)
    return True

"""Speaker labels and names (docs/research/meeting-detection.md section 5).

Labels per transcript segment: "Me" when the microphone was active for at least half of the segment
(intervals that Rust writes to mic_activity.json in the recording folder), else the diarization label
("Speaker N", batch STT with diarize on), else "Others" when the recording has microphone activity
data, else no label. The user gives names to labels per meeting (meetings.speaker_names, JSON).

Routes: GET/PUT /meetings/{id}/speakers, GET /meetings/{id}/speakers/clip, POST /meetings/{id}/speakers/library.
"""

import asyncio
import json
import logging
import sqlite3
import tempfile
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException, Request, Response
from pydantic import BaseModel

from . import speaker_library
from . import (
    transcription_jobs as jobs,  # module import: transcription_jobs imports this module too
)
from .db import transaction
from .deps import get_db
from .stt import SttError

log = logging.getLogger(__name__)
router = APIRouter()

ME = "Me"
OTHERS = "Others"
MIC_ACTIVITY_FILE = "mic_activity.json"
CLIP_MAX_S = 30.0
SAMPLE_MIN_S = 1.0  # the shortest chunk the library takes
MAX_SAMPLES = 10


def load_mic_intervals(folder: str | Path | None) -> list[tuple[float, float]] | None:
    """The microphone-activity intervals (s) of a recording; None when the folder has no valid file."""
    if not folder:
        return None
    try:
        data = json.loads((Path(folder) / MIC_ACTIVITY_FILE).read_text())
        return [(float(a), float(b)) for a, b in data["intervals"]]
    except (OSError, ValueError, KeyError, TypeError):
        return None


def label(start: float | None, end: float | None, diarized: str | None,
          intervals: list[tuple[float, float]] | None) -> str | None:
    if intervals is not None and start is not None and end is not None:
        if end <= start:
            if any(a <= start <= b for a, b in intervals):
                return ME
        elif sum(max(0.0, min(end, b) - max(start, a)) for a, b in intervals) * 2 >= end - start:
            return ME
    if diarized:
        return diarized
    return OTHERS if intervals is not None else None


def load_names(db: sqlite3.Connection, meeting_id: str) -> dict[str, str]:
    row = db.execute("SELECT speaker_names FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
    try:
        names = json.loads(row["speaker_names"]) if row and row["speaker_names"] else {}
    except ValueError:
        return {}
    return names if isinstance(names, dict) else {}


def display(speaker: str | None, names: dict[str, str]) -> str | None:
    return names.get(speaker, speaker) if speaker else None


def _meeting(db: sqlite3.Connection, meeting_id: str) -> sqlite3.Row:
    row = db.execute("SELECT id, folder_path FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Meeting not found: {meeting_id}")
    return row


def _audio(folder: str | None) -> Path | None:
    try:
        return jobs.find_audio_file(Path(folder)) if folder else None
    except jobs.JobError:
        return None


def _chunks(rows: list[sqlite3.Row]) -> list[dict]:
    return [{"start": r["audio_start_time"], "end": r["audio_end_time"], "text": r["transcript"]} for r in rows
            if r["audio_start_time"] is not None and r["audio_end_time"] is not None
            and r["audio_end_time"] > r["audio_start_time"]]


def speakers_of(db: sqlite3.Connection, meeting_id: str) -> dict:
    m = _meeting(db, meeting_id)
    rows = db.execute(
        "SELECT speaker, transcript, audio_start_time, audio_end_time FROM transcripts WHERE meeting_id = ? AND speaker IS NOT NULL"
        " ORDER BY audio_start_time ASC", (meeting_id,)).fetchall()
    by_label: dict[str, list[sqlite3.Row]] = {}
    for r in rows:
        by_label.setdefault(r["speaker"], []).append(r)
    names = load_names(db, meeting_id)
    return {
        "has_audio": _audio(m["folder_path"]) is not None,
        "speakers": [{"label": k, "name": names.get(k, k), "segments": len(v), "chunks": _chunks(v)}
                     for k, v in by_label.items()],
    }


@router.get("/meetings/{meeting_id}/speakers")
def get_speakers(meeting_id: str, db=Depends(get_db)):
    return speakers_of(db, meeting_id)


class SpeakerNames(BaseModel):
    names: dict[str, str]


@router.put("/meetings/{meeting_id}/speakers")
def set_speakers(meeting_id: str, body: SpeakerNames, db=Depends(get_db)):
    """Replaces the names. An empty name or the label itself removes the name; several labels may share one."""
    _meeting(db, meeting_id)
    labels = {r[0] for r in db.execute(
        "SELECT DISTINCT speaker FROM transcripts WHERE meeting_id = ? AND speaker IS NOT NULL", (meeting_id,))}
    unknown = set(body.names) - labels
    if unknown:
        raise HTTPException(400, f"Unknown speaker: {min(unknown)}")
    names = {k: v.strip()[:100] for k, v in body.names.items() if v.strip() and v.strip() != k}
    with transaction(db):
        db.execute("UPDATE meetings SET speaker_names = ? WHERE id = ?", (json.dumps(names) if names else None, meeting_id))
    return speakers_of(db, meeting_id)


async def cut_clip(request_app, audio: Path, start: float, seconds: float) -> bytes:
    """16 kHz mono WAV of `seconds` from `start`."""
    try:
        ffmpeg = jobs.ffmpeg_binary(request_app)
    except jobs.JobError as e:
        raise HTTPException(500, str(e)) from None
    with tempfile.TemporaryDirectory() as tmp:
        out = Path(tmp) / "clip.wav"  # a file, not a pipe: ffmpeg writes the real lengths into the WAV header
        proc = await asyncio.create_subprocess_exec(
            ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-ss", f"{start:.3f}", "-t",
            f"{seconds:.3f}", "-i", str(audio), "-vn", "-ac", "1", "-ar", "16000", "-f", "wav", str(out),
            stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.DEVNULL,
        )
        await proc.wait()
        data = out.read_bytes() if proc.returncode == 0 and out.exists() else b""
    if not data:
        log.warning("ffmpeg clip failed with code %s", proc.returncode)
        raise HTTPException(500, "The audio sample could not be cut.")
    return data


@router.get("/meetings/{meeting_id}/speakers/clip")
async def speaker_clip(meeting_id: str, start: float, end: float, request: Request, db=Depends(get_db)):
    """A WAV part of the meeting audio (at most 30 s) to play in the Name Speakers dialog."""
    audio = _audio(_meeting(db, meeting_id)["folder_path"])
    if audio is None:
        raise HTTPException(404, "This meeting has no audio file")
    if start < 0 or end <= start:
        raise HTTPException(400, "The clip needs 0 <= start < end")
    return Response(await cut_clip(request.app, audio, start, min(end - start, CLIP_MAX_S)), media_type="audio/wav")


class LibrarySave(BaseModel):
    labels: list[str]
    start: float
    end: float
    name: str


@router.post("/meetings/{meeting_id}/speakers/library")
async def save_to_library(meeting_id: str, body: LibrarySave, request: Request, db=Depends(get_db)):
    """Adds a chunk (at most 30 s) of the labels' audio as a sample of the named library speaker."""
    m = _meeting(db, meeting_id)
    rows = db.execute(
        "SELECT speaker, audio_start_time, audio_end_time FROM transcripts WHERE meeting_id = ? AND speaker IS NOT NULL",
        (meeting_id,)).fetchall()
    unknown = set(body.labels) - {r["speaker"] for r in rows}
    if unknown or not body.labels:
        raise HTTPException(400, f"Unknown speaker: {min(unknown)}" if unknown else "Choose a speaker.")
    name = speaker_library.valid_name(body.name)
    audio = _audio(m["folder_path"])
    if audio is None:
        raise HTTPException(404, "This meeting has no audio file")
    start, end = body.start, body.end
    inside = any(r["speaker"] in body.labels and r["audio_start_time"] is not None and r["audio_end_time"] is not None
                 and r["audio_start_time"] - 0.01 <= start and end <= r["audio_end_time"] + 0.01 for r in rows)
    if start < 0 or end - start < SAMPLE_MIN_S or not inside:
        raise HTTPException(400, "Choose a part of at least 1 second of this speaker's lines.")
    try:
        cfg = speaker_library.stt_config(db)
        match = next((s for s in await speaker_library.list_speakers(cfg)
                      if (s.get("name") or "").strip().casefold() == name.casefold()), None)
        if match and len(match.get("samples", [])) >= MAX_SAMPLES:
            raise HTTPException(400, f"{match['name']} already has {MAX_SAMPLES} samples. Remove one in Settings → Speakers.")
        clip = await cut_clip(request.app, audio, start, min(end - start, CLIP_MAX_S))
        speaker = match or await speaker_library.create_speaker(cfg, name)
        try:
            sample = await speaker_library.add_sample(cfg, speaker["id"], clip)
        except SttError:
            if not match:  # do not leave the empty speaker we just made
                try:
                    await speaker_library.delete_speaker(cfg, speaker["id"])
                except SttError as e:
                    log.warning("Library: the empty new speaker was not removed (%s)", e.kind)
            raise
    except SttError as e:
        raise speaker_library.http_error(e) from e
    name = speaker["name"] if match else name  # the library's own spelling
    names = load_names(db, meeting_id) | dict.fromkeys(body.labels, name)
    with transaction(db):
        db.execute("UPDATE meetings SET speaker_names = ? WHERE id = ?", (json.dumps(names), meeting_id))
    return {"speaker_id": speaker["id"], "sample_id": sample["id"], "name": name}

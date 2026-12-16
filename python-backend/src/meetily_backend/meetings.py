"""Meetings, transcripts, search and export. The JSON shapes are the ones of the former Rust api_* commands."""

import json
import sqlite3
import uuid
from datetime import datetime

from fastapi import APIRouter, Depends, HTTPException
from fastapi.responses import PlainTextResponse
from pydantic import BaseModel, Field

from . import speakers
from .db import now, to_rfc3339, transaction
from .deps import get_db

router = APIRouter()


class Segment(BaseModel):
    text: str
    timestamp: str
    audio_start_time: float | None = None
    audio_end_time: float | None = None
    duration: float | None = None
    speaker: str | None = Field(None, max_length=100)  # live: "Speaker N" from /v1/listen/speakers
    speaker_name: str | None = Field(None, max_length=100)  # live: the speaker library name of that voice


class NewMeeting(BaseModel):
    meeting_title: str
    transcripts: list[Segment]
    folder_path: str | None = None
    keep_title: bool = False


class Rename(BaseModel):
    title: str


def _transcript(row: sqlite3.Row, names: dict[str, str]) -> dict:
    t = {"id": row["id"], "text": row["transcript"], "timestamp": row["timestamp"]}
    for key in ("audio_start_time", "audio_end_time", "duration", "speaker"):
        if row[key] is not None:
            t[key] = row[key]
    if row["speaker"]:
        t["speaker_name"] = speakers.display(row["speaker"], names)
    return t


def _meeting_row(db: sqlite3.Connection, meeting_id: str) -> sqlite3.Row:
    row = db.execute(
        "SELECT id, title, created_at, updated_at, folder_path FROM meetings WHERE id = ?", (meeting_id,)
    ).fetchone()
    if row is None:
        raise HTTPException(404, f"Meeting not found: {meeting_id}")
    return row


def _ordered_transcripts(db: sqlite3.Connection, meeting_id: str, limit: int = -1, offset: int = 0) -> list[sqlite3.Row]:
    return db.execute(
        "SELECT * FROM transcripts WHERE meeting_id = ? ORDER BY audio_start_time ASC LIMIT ? OFFSET ?",
        (meeting_id, limit, offset),
    ).fetchall()


@router.get("/meetings")
def list_meetings(db=Depends(get_db)):
    rows = db.execute("SELECT id, title FROM meetings ORDER BY created_at DESC").fetchall()
    return [{"id": r["id"], "title": r["title"]} for r in rows]


@router.post("/meetings")
def create_meeting(body: NewMeeting, db=Depends(get_db)):
    meeting_id = f"meeting-{uuid.uuid4()}"
    created = now()
    mic = speakers.load_mic_intervals(body.folder_path)
    labels = [speakers.label(s.audio_start_time, s.audio_end_time, s.speaker, mic) for s in body.transcripts]
    # The last library name of each label wins: the service matches a voice after 10 s of speech, and the name
    # holds for the earlier lines of that voice too. A line labeled "Me" (microphone) keeps "Me".
    names = {lab: s.speaker_name.strip() for s, lab in zip(body.transcripts, labels)
             if lab and lab == s.speaker and s.speaker_name and s.speaker_name.strip()}
    with transaction(db):  # the meeting and all its segments, or nothing
        db.execute(
            "INSERT INTO meetings (id, title, created_at, updated_at, folder_path, keep_title, speaker_names)"
            " VALUES (?, ?, ?, ?, ?, ?, ?)",
            (meeting_id, body.meeting_title, created, created, body.folder_path, body.keep_title,
             json.dumps(names) if names else None),
        )
        db.executemany(
            "INSERT INTO transcripts (id, meeting_id, transcript, timestamp, audio_start_time, audio_end_time, duration, speaker)"
            " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
            [
                (f"transcript-{uuid.uuid4()}", meeting_id, s.text, s.timestamp, s.audio_start_time, s.audio_end_time, s.duration,
                 lab)
                for s, lab in zip(body.transcripts, labels)
            ],
        )
    return {"status": "success", "message": "Transcript saved successfully", "meeting_id": meeting_id}


@router.get("/meetings/{meeting_id}")
def get_meeting(meeting_id: str, db=Depends(get_db)):
    m = _meeting_row(db, meeting_id)
    rows = db.execute("SELECT * FROM transcripts WHERE meeting_id = ?", (meeting_id,)).fetchall()
    names = speakers.load_names(db, meeting_id)
    return {
        "id": m["id"],
        "title": m["title"],
        "created_at": to_rfc3339(m["created_at"]),
        "updated_at": to_rfc3339(m["updated_at"]),
        "transcripts": [_transcript(r, names) for r in rows],
    }


@router.get("/meetings/{meeting_id}/metadata")
def get_metadata(meeting_id: str, db=Depends(get_db)):
    m = _meeting_row(db, meeting_id)
    meta = {"id": m["id"], "title": m["title"], "created_at": to_rfc3339(m["created_at"]), "updated_at": to_rfc3339(m["updated_at"])}
    if m["folder_path"] is not None:
        meta["folder_path"] = m["folder_path"]
    return meta


@router.get("/meetings/{meeting_id}/transcripts")
def get_transcripts(meeting_id: str, limit: int, offset: int = 0, db=Depends(get_db)):
    total = db.execute("SELECT COUNT(*) FROM transcripts WHERE meeting_id = ?", (meeting_id,)).fetchone()[0]
    rows = _ordered_transcripts(db, meeting_id, limit, offset)
    names = speakers.load_names(db, meeting_id)
    return {"transcripts": [_transcript(r, names) for r in rows], "total_count": total, "has_more": offset + len(rows) < total}


@router.patch("/meetings/{meeting_id}")
def rename_meeting(meeting_id: str, body: Rename, db=Depends(get_db)):
    if db.execute("UPDATE meetings SET title = ?, updated_at = ? WHERE id = ?", (body.title, now(), meeting_id)).rowcount == 0:
        raise HTTPException(404, f"No meeting found with id {meeting_id}")
    return {"message": "Meeting title saved successfully"}


@router.delete("/meetings/{meeting_id}")
def delete_meeting(meeting_id: str, db=Depends(get_db)):
    with transaction(db):
        _meeting_row(db, meeting_id)
        for table in ("transcript_chunks", "summary_processes", "meeting_notes", "transcripts"):
            db.execute(f"DELETE FROM {table} WHERE meeting_id = ?", (meeting_id,))
        db.execute("DELETE FROM meetings WHERE id = ?", (meeting_id,))
    return {"status": "success", "message": "Meeting deleted successfully"}


def _clock(seconds: float | None, fallback: str) -> str:
    if seconds is None:
        return fallback  # old transcripts have no audio time: wall-clock timestamp
    mins, secs = divmod(int(seconds), 60)
    return f"[{mins:02d}:{secs:02d}]"


def _who(speaker: str | None, names: dict[str, str]) -> str:
    return f"{speakers.display(speaker, names)}: " if speaker else ""


@router.get("/meetings/{meeting_id}/export", response_class=PlainTextResponse)
def export_meeting(meeting_id: str, db=Depends(get_db)):
    """The transcript as Markdown, ordered by recording time."""
    m = _meeting_row(db, meeting_id)
    date = datetime.fromisoformat(to_rfc3339(m["created_at"])).date().isoformat()
    names = speakers.load_names(db, meeting_id)
    lines = [f"{_clock(r['audio_start_time'], r['timestamp'])} {_who(r['speaker'], names)}{r['transcript']}  "
             for r in _ordered_transcripts(db, meeting_id)]
    body = f"# Transcript of the Meeting: {m['id']} - {m['title']}\n\n## Date: {date}\n\n" + "\n".join(lines)
    return PlainTextResponse(body, media_type="text/markdown; charset=utf-8")


def _match_context(text: str, query: str) -> str:
    i = text.lower().find(query.lower())
    if i < 0:
        return text[:200]
    start, end = max(0, i - 100), min(len(text), i + len(query) + 100)
    return ("..." if start > 0 else "") + text[start:end] + ("..." if end < len(text) else "")


@router.get("/search")
def search(q: str, db=Depends(get_db)):
    if not q.strip():
        return []
    rows = db.execute(
        "SELECT m.id, m.title, t.transcript, t.timestamp FROM meetings m JOIN transcripts t ON m.id = t.meeting_id"
        " WHERE LOWER(t.transcript) LIKE ?",
        (f"%{q.lower()}%",),
    ).fetchall()
    return [
        {"id": r["id"], "title": r["title"], "matchContext": _match_context(r["transcript"], q), "timestamp": r["timestamp"]}
        for r in rows
    ]

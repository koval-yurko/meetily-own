"""Audio import and re-transcription through the batch STT (model-interfaces.md section 3).

The shared ffmpeg (--ffmpeg-path) converts the file to 16 kHz mono Opus parts of 2 hours or less.
A part goes to POST /v1/audio/transcriptions (section 3.2), or, for a recording over 2 hours with
speakers, to POST /v1beta/interactions with the speakers of the part before (section 3.3). Segment
times get the part's start time. The job writes the meeting and its transcripts (this process owns the tables, refactor-plan
rule 4), then transcripts.json and metadata.json in the meeting folder.

1 job at a time (the service decodes 1 file at a time). Progress: Server-Sent Events.
Routes: POST /imports, POST /retranscriptions, GET /transcriptions/{job}/events,
POST /transcriptions/{job}/cancel.
"""

import asyncio
import json
import logging
import shutil
import tempfile
import uuid
from dataclasses import dataclass, field
from datetime import UTC, datetime
from pathlib import Path

import httpx
from fastapi import APIRouter, Depends, HTTPException, Request
from fastapi.responses import StreamingResponse
from pydantic import BaseModel

from . import speakers, stt
from .db import now, transaction
from .deps import get_db
from .stt import BatchSTT, SttError, SttSegment
from .stt_settings import _language, load_config

log = logging.getLogger(__name__)
router = APIRouter()

PART_SECONDS = 7200  # section 3.2: at most 2 hours per request; 1 request hears all voices together
LIBRARY_OPUS_BITRATE = "16k"  # with a speaker library the parts are smaller: the voice vectors go in the request too
OPUS_BITRATE = "20k"  # 2 h are about 18 MB: under the 25 MB upload limit and the 20 MB limit of a chunk
AUDIO_EXTENSIONS = ("mp4", "m4a", "wav", "mp3", "flac", "ogg", "aac", "mkv", "webm", "wma")  # audio/constants.rs
AUDIO_NAMES = ("audio.mp4", "audio.m4a", "audio.wav", "audio.mp3", "audio.flac", "audio.ogg", "recording.mp4",
               "audio.mkv", "audio.webm", "audio.wma")
IMPORT_JOB = "import"


def recordings_dir() -> Path:
    """The default recordings folder of the Rust app on macOS (recording_preferences.rs)."""
    return Path.home() / "Movies" / "meetily-own-recordings"


def sanitize_filename(name: str) -> str:
    """As audio_processing.rs sanitize_filename."""
    return "".join("_" if c in '/\\:*?"<>|' or not c.isprintable() else c for c in name).strip()


def new_folder(path: Path) -> Path:
    """Creates `path`, or `path_2`, `path_3`, ... when it exists: an import never writes into, or
    (on failure) deletes, the folder of another meeting with the same name and minute."""
    candidate, n = path, 1
    while True:
        try:
            candidate.mkdir()
            return candidate
        except FileExistsError:
            n += 1
            candidate = path.with_name(f"{path.name}_{n}")


def find_audio_file(folder: Path) -> Path:
    for name in AUDIO_NAMES:
        if (folder / name).exists():
            return folder / name
    for path in sorted(folder.iterdir()) if folder.is_dir() else []:
        if path.suffix.lower().lstrip(".") in AUDIO_EXTENSIONS:
            return path
    raise JobError(f"No audio file found in: {folder}")


class JobError(Exception):
    pass


# --- audio -------------------------------------------------------------------------------------


def ffmpeg_binary(request_app) -> str:
    path = getattr(request_app.state, "ffmpeg_path", None)
    if path and Path(path).exists():
        return str(path)
    found = shutil.which("ffmpeg")  # dev runs and tests; the app passes --ffmpeg-path
    if not found:
        raise JobError("FFmpeg was not found. Reinstall the app.")
    return found


async def split_to_parts(ffmpeg: str, source: Path, workdir: Path, bitrate: str = OPUS_BITRATE) -> list[tuple[Path, float, float]]:
    """(part, start s, duration s) of 16 kHz mono Opus parts of PART_SECONDS or less.

    shortcut: the parts are cut at fixed 2-hour marks, not at silence, so a word on a mark can
    be split; cut at silence if users report broken words there."""
    proc = await asyncio.create_subprocess_exec(
        ffmpeg, "-nostdin", "-hide_banner", "-loglevel", "error", "-y", "-i", str(source), "-vn", "-ac", "1",
        "-ar", "16000", "-c:a", "libopus", "-b:a", bitrate, "-f", "segment", "-segment_time", str(PART_SECONDS),
        "-reset_timestamps", "1", "-segment_list", str(workdir / "parts.csv"), "-segment_list_type", "csv",
        str(workdir / "part%04d.ogg"),
        stdout=asyncio.subprocess.DEVNULL, stderr=asyncio.subprocess.PIPE,
    )
    _, stderr = await proc.communicate()
    if proc.returncode != 0:
        log.warning("ffmpeg failed with code %s", proc.returncode)  # stderr may name the file: not logged
        raise JobError("The audio file could not be decoded. " + stderr.decode(errors="replace").strip()[-200:])
    parts = []
    list_file = workdir / "parts.csv"
    for line in (list_file.read_text().splitlines() if list_file.exists() else []):
        name, start, end = line.rsplit(",", 2)  # ffmpeg writes the start and end time of each part
        parts.append((workdir / name, float(start), float(end) - float(start)))
    if not parts or parts[-1][1] + parts[-1][2] <= 0:
        raise JobError("The audio file has no audio.")
    return parts


@dataclass
class Job:
    id: str  # IMPORT_JOB or the meeting id
    task: asyncio.Task | None = None
    listeners: list[asyncio.Queue] = field(default_factory=list)
    last: dict | None = None
    done: bool = False

    def publish(self, event: dict) -> None:
        self.last = event
        if event["type"] != "progress":
            self.done = True
        for q in self.listeners:
            q.put_nowait(event)

    def progress(self, stage: str, percent: int, message: str) -> None:
        event = {"type": "progress", "stage": stage, "progress_percentage": percent, "message": message}
        if self.id != IMPORT_JOB:
            event["meeting_id"] = self.id
        self.publish(event)


def merge_library(carry: dict, library: list[dict]) -> dict:
    """The carry plus the library voices it lacks. A carry entry counts by its id, else its label;
    an entry with neither blocks nothing. A library entry without id is never added."""
    have = {k.get("id") or k.get("label") for k in carry["known_speakers"]} - {None}
    return {**carry, "known_speakers": carry["known_speakers"] + [k for k in library if k.get("id") and k["id"] not in have]}


async def transcribe_audio(job: Job, ffmpeg: str, source: Path, cfg, batch: BatchSTT,
                           start: int, end: int, use_library: bool = True) -> tuple[list[SttSegment], float, dict[str, str]]:
    """Progress from `start` to `end` percent; returns the segments in file time, the duration and
    the library names of the speakers ("Speaker N" -> name)."""
    job.progress("decoding", start, "Converting the audio file...")
    carry, library_names, library_known = None, {}, []  # the carry holds voice vectors: memory only, never logged
    if cfg.diarize and use_library:
        try:
            configure, library_names = await stt.speaker_library(cfg)
            library_known = configure["known_speakers"]
            if library_known:
                carry = {"known_speakers": configure["known_speakers"], "embedding_model": configure["embedding_model"]}
        except (SttError, httpx.HTTPError, ValueError, KeyError, AttributeError, TypeError) as e:
            log.warning("Batch: no speaker library (%s)", type(e).__name__)
    with_library = carry is not None
    with tempfile.TemporaryDirectory(prefix="meetily-stt-") as tmp:
        parts = await split_to_parts(ffmpeg, source, Path(tmp), LIBRARY_OPUS_BITRATE if carry else OPUS_BITRATE)
        duration = parts[-1][1] + parts[-1][2]
        segments: list[SttSegment] = []
        numbers: dict[str, str] = {}  # gateway label (spk_1) -> "Speaker N", the same in all parts
        names: dict[str, str] = {}
        for i, (path, offset, _) in enumerate(parts):
            percent = start + 5 + (end - start - 5) * i // len(parts)
            job.progress("transcribing", percent, f"Transcribing part {i + 1} of {len(parts)}..."
                         if len(parts) > 1 else "Transcribing...")
            if cfg.diarize and (len(parts) > 1 or carry):  # over 2 hours or a library: the voices go on from part to part
                if i and carry:  # the answer lists only the voices heard in the part before: add the library voices it lacks
                    carry = merge_library(carry, library_known)
                try:
                    found, carry = await batch.transcribe_chunk(path, cfg, carry)
                except SttError as e:
                    if i or not with_library or e.kind != "bad_request":
                        raise
                    log.warning("Batch: the service refused the speaker library; going on without names")
                    return await transcribe_audio(job, ffmpeg, source, cfg, batch, start, end, use_library=False)
            else:
                found = await batch.transcribe_file(path, cfg)
            for s in found:
                speaker = numbers.setdefault(s.speaker, f"Speaker {len(numbers) + 1}") if s.speaker else None
                if speaker and s.speaker.startswith("known:") and s.speaker[6:] in library_names:
                    names[speaker] = library_names[s.speaker[6:]]
                segments.append(SttSegment(s.text, s.start_s + offset, s.end_s + offset, s.confidence, speaker))
    log.info("Batch transcription: %d parts, %.0f s, %d segments", len(parts), duration, len(segments))
    return segments, duration, names


def _rows(segments: list[SttSegment], mic_intervals: list[tuple[float, float]] | None = None) -> list[dict]:
    stamp = now()
    return [{"id": f"transcript-{uuid.uuid4()}", "text": s.text, "timestamp": stamp, "audio_start_time": s.start_s,
             "audio_end_time": s.end_s, "duration": s.end_s - s.start_s,
             "speaker": speakers.label(s.start_s, s.end_s, s.speaker, mic_intervals)} for s in segments]


def _insert_transcripts(db, meeting_id: str, rows: list[dict]) -> None:
    db.executemany(
        "INSERT INTO transcripts (id, meeting_id, transcript, timestamp, audio_start_time, audio_end_time, duration, speaker)"
        " VALUES (?, ?, ?, ?, ?, ?, ?, ?)",
        [(r["id"], meeting_id, r["text"], r["timestamp"], r["audio_start_time"], r["audio_end_time"], r["duration"],
          r["speaker"]) for r in rows],
    )


def _write_json(path: Path, value: dict) -> None:
    tmp = path.with_name(f".{path.name}.tmp")
    tmp.write_text(json.dumps(value, indent=2))
    tmp.replace(path)


def write_transcripts_json(folder: Path, rows: list[dict]) -> None:
    """The format of audio/common.rs write_transcripts_json."""
    _write_json(folder / "transcripts.json", {
        "version": "1.0", "last_updated": datetime.now(UTC).isoformat(), "total_segments": len(rows),
        "segments": [{**{k: r[k] for k in ("id", "text", "timestamp", "audio_start_time", "audio_end_time", "duration")},
                      "sequence_id": i} for i, r in enumerate(rows)],
    })


class Jobs:
    def __init__(self, db, batch: BatchSTT | None = None):
        self.db = db
        self.batch = batch or BatchSTT()
        self.jobs: dict[str, Job] = {}

    def busy(self) -> bool:
        return any(not j.done for j in self.jobs.values())

    def start(self, job_id: str, work) -> Job:
        if self.busy():
            raise HTTPException(409, "An import or a re-transcription is already running")
        job = Job(job_id)
        self.jobs[job_id] = job
        job.task = asyncio.get_running_loop().create_task(self._run(job, work))
        return job

    async def _run(self, job: Job, work) -> None:
        try:
            job.publish({"type": "complete", **await work(job)})
        except asyncio.CancelledError:
            job.publish({"type": "error", "error": "Cancelled", "cancelled": True})
        except (SttError, JobError) as e:
            log.warning("Transcription job failed: %s", getattr(e, "kind", "job"))
            job.publish({"type": "error", "error": str(e), "kind": getattr(e, "kind", None)})
        except Exception:
            log.exception("Transcription job failed")
            job.publish({"type": "error", "error": "The transcription failed because of an internal error."})


def _jobs(request: Request) -> Jobs:
    return request.app.state.transcription_jobs


def _stt_config(db, language: str | None):
    cfg = load_config(db).config()
    if language is not None:
        cfg.language = _language(language)
    return cfg


class ImportRequest(BaseModel):
    source_path: str
    title: str
    language: str | None = None  # None: the language of the STT settings; "auto": detect


class RetranscribeRequest(BaseModel):
    meeting_id: str
    language: str | None = None


@router.post("/imports", status_code=202)
async def start_import(body: ImportRequest, request: Request, db=Depends(get_db)):
    source = Path(body.source_path)
    if not source.is_file():
        raise HTTPException(400, f"Source file not found: {source}")
    title = body.title.strip() or source.stem
    try:
        cfg = _stt_config(db, body.language)
    except SttError as e:
        raise HTTPException(400, str(e)) from None
    jobs = _jobs(request)
    ffmpeg = ffmpeg_binary(request.app)

    async def work(job: Job) -> dict:
        job.progress("copying", 5, "Creating meeting folder...")
        base = recordings_dir()
        base.mkdir(parents=True, exist_ok=True)
        folder = new_folder(base / f"{sanitize_filename(title)}_{datetime.now(UTC).strftime('%Y-%m-%d_%H-%M')}")
        try:
            job.progress("copying", 10, "Copying audio file...")
            dest = folder / f"audio{source.suffix.lower() or '.mp4'}"
            await asyncio.to_thread(shutil.copyfile, source, dest)
            segments, duration, names = await transcribe_audio(job, ffmpeg, dest, cfg, jobs.batch, 15, 85)
            job.progress("saving", 85, "Creating meeting...")
            rows = _rows(segments)
            meeting_id = f"meeting-{uuid.uuid4()}"
            conn = jobs.db.connect()
            try:
                with transaction(conn):
                    t = now()
                    conn.execute("INSERT INTO meetings (id, title, created_at, updated_at, folder_path, speaker_names)"
                                 " VALUES (?, ?, ?, ?, ?, ?)",
                                 (meeting_id, title, t, t, str(folder), json.dumps(names) if names else None))
                    _insert_transcripts(conn, meeting_id, rows)
            finally:
                conn.close()
        except BaseException:
            shutil.rmtree(folder, ignore_errors=True)  # a failed or cancelled import leaves no folder
            raise
        job.progress("saving", 90, "Writing transcript files...")
        write_transcripts_json(folder, rows)
        t = now()
        _write_json(folder / "metadata.json", {
            "version": "1.0", "meeting_id": meeting_id, "meeting_name": title, "created_at": t, "completed_at": t,
            "duration_seconds": duration, "audio_file": dest.name, "transcript_file": "transcripts.json",
            "status": "completed", "source": "import",
        })
        job.progress("complete", 100, "Import complete")
        return {"meeting_id": meeting_id, "title": title, "segments_count": len(rows), "duration_seconds": duration}

    jobs.start(IMPORT_JOB, work)
    return {"job_id": IMPORT_JOB}


@router.post("/retranscriptions", status_code=202)
async def start_retranscription(body: RetranscribeRequest, request: Request, db=Depends(get_db)):
    row = db.execute("SELECT folder_path FROM meetings WHERE id = ?", (body.meeting_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Meeting not found: {body.meeting_id}")
    if not row["folder_path"]:
        raise HTTPException(400, "This meeting has no recording folder")
    folder = Path(row["folder_path"])
    try:
        audio = find_audio_file(folder)
        cfg = _stt_config(db, body.language)
    except (JobError, SttError) as e:
        raise HTTPException(400, str(e)) from None
    jobs = _jobs(request)
    ffmpeg = ffmpeg_binary(request.app)
    meeting_id = body.meeting_id

    async def work(job: Job) -> dict:
        segments, duration, names = await transcribe_audio(job, ffmpeg, audio, cfg, jobs.batch, 5, 80)
        job.progress("saving", 80, "Saving transcripts...")
        rows = _rows(segments, speakers.load_mic_intervals(folder))
        conn = jobs.db.connect()
        try:
            # New diarization numbers belong to other voices: keep only the names of "Me" and "Others",
            # and add the library names of the new numbers.
            kept = {k: v for k, v in speakers.load_names(conn, meeting_id).items() if k in (speakers.ME, speakers.OTHERS)}
            kept.update(names)
            with transaction(conn):  # the old transcript stays when anything fails
                conn.execute("DELETE FROM transcripts WHERE meeting_id = ?", (meeting_id,))
                _insert_transcripts(conn, meeting_id, rows)
                conn.execute("UPDATE meetings SET updated_at = ?, speaker_names = ? WHERE id = ?",
                             (now(), json.dumps(kept) if kept else None, meeting_id))
        finally:
            conn.close()
        job.progress("saving", 90, "Writing transcript files...")
        write_transcripts_json(folder, rows)
        meta_path, t = folder / "metadata.json", now()
        try:
            meta = json.loads(meta_path.read_text())
        except (OSError, ValueError):
            meta = {"version": "1.0", "meeting_id": meeting_id, "created_at": t, "completed_at": t,
                    "audio_file": audio.name, "source": "retranscription"}
        meta.update({"duration_seconds": duration, "retranscribed_at": t, "status": "completed",
                     "transcript_file": "transcripts.json"})
        meta.pop("detected_summary_language", None)  # the transcript changed: detect again
        _write_json(meta_path, meta)
        job.progress("complete", 100, "Retranscription complete")
        return {"meeting_id": meeting_id, "segments_count": len(rows), "duration_seconds": duration,
                "language": cfg.language}

    jobs.start(meeting_id, work)
    return {"job_id": meeting_id}


@router.get("/transcriptions/{job_id}/events")
async def job_events(job_id: str, request: Request):
    """Server-Sent Events: progress, then 1 `complete` or `error` event; the stream then ends."""
    job = _jobs(request).jobs.get(job_id)
    if job is None:
        raise HTTPException(404, "No such transcription job")
    queue: asyncio.Queue = asyncio.Queue()
    job.listeners.append(queue)
    if job.last:
        queue.put_nowait(job.last)

    async def events():
        try:
            while True:
                try:
                    event = await asyncio.wait_for(queue.get(), timeout=15)
                except TimeoutError:
                    yield ": keep-alive\n\n"
                    continue
                yield f"data: {json.dumps(event)}\n\n"
                if event["type"] != "progress":
                    return
        finally:
            if queue in job.listeners:
                job.listeners.remove(queue)

    return StreamingResponse(events(), media_type="text/event-stream", headers={"Cache-Control": "no-cache"})


@router.post("/transcriptions/{job_id}/cancel")
def cancel_job(job_id: str, request: Request):
    job = _jobs(request).jobs.get(job_id)
    if job is None or job.done:
        return {"cancelled": False}
    job.task.cancel()
    return {"cancelled": True}


def setup(app, db) -> None:
    app.state.transcription_jobs = Jobs(db)

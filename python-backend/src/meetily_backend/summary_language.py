"""Summary language per meeting (in <meeting folder>/metadata.json) and transcript language detection.
Ported from the Rust summary/metadata.rs and summary/language_detection.rs."""

import json
import os
import threading
import uuid
from pathlib import Path

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel

from .deps import get_db

router = APIRouter()

SUMMARY_LANGUAGE = "summary_language"
DETECTED_SUMMARY_LANGUAGE = "detected_summary_language"
MIN_MEANINGFUL_CHARS = 20
MIN_PROBABILITY = 0.5  # langdetect probability below this counts as low confidence

LANGUAGE_NAMES = {
    "en": "English", "zh": "Chinese", "de": "German", "es": "Spanish", "ru": "Russian", "ko": "Korean",
    "fr": "French", "ja": "Japanese", "pt": "Portuguese", "it": "Italian", "nl": "Dutch", "pl": "Polish",
    "ar": "Arabic", "hi": "Hindi", "ta": "Tamil", "tr": "Turkish", "vi": "Vietnamese", "th": "Thai",
    "id": "Indonesian", "sv": "Swedish", "cs": "Czech", "da": "Danish", "fi": "Finnish", "el": "Greek",
    "he": "Hebrew", "hu": "Hungarian", "no": "Norwegian", "ro": "Romanian", "uk": "Ukrainian",
}
_write_lock = threading.Lock()


def _normalise(code: str) -> str:
    code = code.strip().lower().replace("_", "-")
    return "zh" if code == "zh-cn" else code


def language_name(code: str | None) -> str | None:
    """The English language name for a prompt ("in Spanish"), or None for an unknown code."""
    if not code:
        return None
    code = _normalise(code)
    if code == "zh-tw":
        return "Traditional Chinese"
    return LANGUAGE_NAMES.get(code.split("-")[0])


def supported_code(raw: str) -> str:
    if language_name(raw) is None:
        raise ValueError(f"Unsupported summary language: {raw}")
    code = _normalise(raw)
    return code if code == "zh-tw" else code.split("-")[0]


def read_field(folder: Path, field: str) -> str | None:
    path = folder / "metadata.json"
    if not path.exists():
        return None
    value = json.loads(path.read_text()).get(field)
    return supported_code(value) if isinstance(value, str) and value.strip() else None


def write_field(folder: Path, field: str, language: str | None) -> None:
    path = folder / "metadata.json"
    with _write_lock:
        data = json.loads(path.read_text()) if path.exists() else {}
        if not isinstance(data, dict):
            raise ValueError("metadata.json: the root value must be a JSON object")
        if language:
            data[field] = supported_code(language)
        else:
            data.pop(field, None)
        tmp = folder / f".metadata.json.{uuid.uuid4()}.tmp"
        tmp.write_text(json.dumps(data, indent=2, ensure_ascii=False))
        os.replace(tmp, path)  # atomic: a crash never leaves a half-written metadata.json


def meeting_folder(db, meeting_id: str) -> Path | None:
    row = db.execute("SELECT folder_path FROM meetings WHERE id = ?", (meeting_id,)).fetchone()
    if row is None:
        raise HTTPException(404, f"Meeting not found: {meeting_id}")
    folder = (row["folder_path"] or "").strip()
    return Path(folder) if folder else None


def detect(texts: list[str]) -> dict:
    """The dominant supported language, weighted by letters per text: {language, reason}."""
    from langdetect import DetectorFactory, LangDetectException, detect_langs

    DetectorFactory.seed = 0  # deterministic results
    weights: dict[str, int] = {}
    seen = low = unsupported = False
    for text in texts:
        text = text.strip()
        letters = sum(c.isalpha() for c in text)
        if letters < MIN_MEANINGFUL_CHARS:
            continue
        seen = True
        try:
            best = detect_langs(text)[0]
        except LangDetectException:
            low = True
            continue
        if best.prob < MIN_PROBABILITY:
            low = True
            continue
        if language_name(best.lang) is None:
            unsupported = True
            continue
        code = supported_code(best.lang)
        weights[code] = weights.get(code, 0) + letters
    if not weights:
        reason = "empty" if not seen else "low_confidence" if low or not unsupported else "unsupported"
        return {"language": None, "reason": reason}
    ranked = sorted(weights.items(), key=lambda kv: kv[1], reverse=True)
    if len(ranked) > 1 and ranked[0][1] == ranked[1][1]:
        return {"language": None, "reason": "tie"}
    return {"language": ranked[0][0], "reason": "detected"}


def _preference(db, meeting_id: str, field: str, value: str | None = None, write: bool = False) -> dict:
    folder = meeting_folder(db, meeting_id)
    if folder is None:
        return {"language": None, "storage": "local_fallback"}  # the frontend keeps it in localStorage
    try:
        if write:
            write_field(folder, field, value)
        return {"language": read_field(folder, field), "storage": "metadata"}
    except (ValueError, OSError) as e:
        raise HTTPException(400, str(e)) from None


class SummaryLanguage(BaseModel):
    summary_language: str | None = None


class DetectedLanguage(BaseModel):
    detected_summary_language: str | None = None


class DetectRequest(BaseModel):
    transcript_texts: list[str]


@router.get("/meetings/{meeting_id}/summary-language")
def get_summary_language(meeting_id: str, db=Depends(get_db)):
    return _preference(db, meeting_id, SUMMARY_LANGUAGE)


@router.put("/meetings/{meeting_id}/summary-language")
def save_summary_language(meeting_id: str, body: SummaryLanguage, db=Depends(get_db)):
    return _preference(db, meeting_id, SUMMARY_LANGUAGE, body.summary_language, write=True)


@router.get("/meetings/{meeting_id}/detected-summary-language")
def get_detected_language(meeting_id: str, db=Depends(get_db)):
    return _preference(db, meeting_id, DETECTED_SUMMARY_LANGUAGE)


@router.put("/meetings/{meeting_id}/detected-summary-language")
def save_detected_language(meeting_id: str, body: DetectedLanguage, db=Depends(get_db)):
    return _preference(db, meeting_id, DETECTED_SUMMARY_LANGUAGE, body.detected_summary_language, write=True)


@router.post("/summary-language/detect")
def detect_language(body: DetectRequest):
    return detect(body.transcript_texts)

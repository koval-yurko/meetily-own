"""Model and transcription settings: the `settings` and `transcript_settings` tables (row id '1').

The JSON shapes are the ones of the former Rust api_* commands. The LLM settings and its key
(macOS keychain) are in llm_settings.py.
"""

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .deps import get_db

router = APIRouter(prefix="/settings")

DEFAULT_PARAKEET_MODEL = "parakeet-tdt-0.6b-v3-int8"  # frontend/src-tauri/src/config.rs

# Provider -> API key column. None: the provider needs no key.
TRANSCRIPT_KEYS = {
    "localWhisper": "whisperApiKey",
    "parakeet": None,
    "deepgram": "deepgramApiKey",
    "elevenLabs": "elevenLabsApiKey",
    "groq": "groqApiKey",
    "openai": "openaiApiKey",
}


class Camel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class ModelConfig(Camel):
    provider: str
    model: str
    whisper_model: str = Field(alias="whisperModel")
    ollama_endpoint: str | None = Field(None, alias="ollamaEndpoint")


class TranscriptConfig(Camel):
    provider: str
    model: str
    api_key: str | None = Field(None, alias="apiKey")


def _column(table: dict, provider: str) -> str | None:
    if provider not in table:
        raise HTTPException(400, f"Invalid provider: {provider}")
    return table[provider]


def _transcript_key(db, provider: str) -> str | None:
    col = _column(TRANSCRIPT_KEYS, provider)
    row = db.execute(f'SELECT "{col}" FROM transcript_settings WHERE id = \'1\'').fetchone() if col else None
    return row[0] if row else None


@router.get("/model")
def get_model_config(db=Depends(get_db)):
    row = db.execute("SELECT provider, model, whisperModel, ollamaEndpoint FROM settings LIMIT 1").fetchone()
    if row is None:
        return None
    return {
        "provider": row["provider"],
        "model": row["model"],
        "whisperModel": row["whisperModel"],
        "ollamaEndpoint": row["ollamaEndpoint"],
    }


@router.put("/model")
def save_model_config(body: ModelConfig, db=Depends(get_db)):
    db.execute(
        "INSERT INTO settings (id, provider, model, whisperModel, ollamaEndpoint) VALUES ('1', ?, ?, ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET provider = excluded.provider, model = excluded.model,"
        " whisperModel = excluded.whisperModel, ollamaEndpoint = excluded.ollamaEndpoint",
        (body.provider, body.model, body.whisper_model, body.ollama_endpoint),
    )
    return {"status": "success", "message": "Model configuration saved successfully"}


@router.get("/transcript")
def get_transcript_config(db=Depends(get_db)):
    row = db.execute("SELECT provider, model FROM transcript_settings LIMIT 1").fetchone()
    if row is None:
        return {"provider": "parakeet", "model": DEFAULT_PARAKEET_MODEL, "apiKey": None}
    return {"provider": row["provider"], "model": row["model"], "apiKey": _transcript_key(db, row["provider"])}


@router.put("/transcript")
def save_transcript_config(body: TranscriptConfig, db=Depends(get_db)):
    db.execute(
        "INSERT INTO transcript_settings (id, provider, model) VALUES ('1', ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET provider = excluded.provider, model = excluded.model",
        (body.provider, body.model),
    )
    if body.api_key and (col := _column(TRANSCRIPT_KEYS, body.provider)):
        db.execute(f'UPDATE transcript_settings SET "{col}" = ? WHERE id = \'1\'', (body.api_key,))
    return {"status": "success", "message": "Transcript configuration saved successfully"}


@router.get("/transcript/api-key/{provider}")
def get_transcript_api_key(provider: str, db=Depends(get_db)):
    return _transcript_key(db, provider) or ""


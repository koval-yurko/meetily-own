"""Summary-model and transcription settings: the `settings` and `transcript_settings` tables (row id '1').

The JSON shapes are the ones of the former Rust api_* commands. Phase 3 moves the API keys to the keychain.
"""

import json

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from .deps import get_db

router = APIRouter(prefix="/settings")

DEFAULT_PARAKEET_MODEL = "parakeet-tdt-0.6b-v3-int8"  # frontend/src-tauri/src/config.rs

# Provider -> API key column. None: the provider needs no key.
SUMMARY_KEYS = {
    "openai": "openaiApiKey",
    "claude": "anthropicApiKey",
    "ollama": "ollamaApiKey",
    "groq": "groqApiKey",
    "openrouter": "openRouterApiKey",
    "builtin-ai": None,
}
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
    api_key: str | None = Field(None, alias="apiKey")
    ollama_endpoint: str | None = Field(None, alias="ollamaEndpoint")


class TranscriptConfig(Camel):
    provider: str
    model: str
    api_key: str | None = Field(None, alias="apiKey")


class CustomOpenAIConfig(Camel):
    endpoint: str
    api_key: str | None = Field(None, alias="apiKey")
    model: str
    max_tokens: int | None = Field(None, alias="maxTokens", ge=1)
    temperature: float | None = Field(None, ge=0.0, le=2.0)
    top_p: float | None = Field(None, alias="topP", ge=0.0, le=1.0)


def _column(table: dict, provider: str) -> str | None:
    if provider not in table:
        raise HTTPException(400, f"Invalid provider: {provider}")
    return table[provider]


def _custom_openai(db) -> dict | None:
    row = db.execute("SELECT customOpenAIConfig FROM settings WHERE id = '1'").fetchone()
    return json.loads(row[0]) if row and row[0] else None


def _summary_key(db, provider: str) -> str | None:
    if provider == "custom-openai":
        return (_custom_openai(db) or {}).get("apiKey")
    col = _column(SUMMARY_KEYS, provider)
    row = db.execute(f'SELECT "{col}" FROM settings WHERE id = \'1\'').fetchone() if col else None
    return row[0] if row else None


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
        "apiKey": _summary_key(db, row["provider"]),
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
    # custom-openai keeps its key in customOpenAIConfig.
    if body.api_key and body.provider != "custom-openai" and (col := _column(SUMMARY_KEYS, body.provider)):
        db.execute(
            f"INSERT INTO settings (id, provider, model, whisperModel, \"{col}\") VALUES ('1', 'openai', 'gpt-4o-2024-11-20', 'large-v3', ?)"
            f' ON CONFLICT(id) DO UPDATE SET "{col}" = excluded."{col}"',
            (body.api_key,),
        )
    return {"status": "success", "message": "Model configuration saved successfully"}


@router.get("/api-key/{provider}")
def get_api_key(provider: str, db=Depends(get_db)):
    return _summary_key(db, provider) or ""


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


@router.get("/custom-openai")
def get_custom_openai_config(db=Depends(get_db)):
    return _custom_openai(db)


@router.put("/custom-openai")
def save_custom_openai_config(body: CustomOpenAIConfig, db=Depends(get_db)):
    endpoint, model = body.endpoint.strip(), body.model.strip()
    if not endpoint:
        raise HTTPException(400, "Endpoint URL is required")
    if not model:
        raise HTTPException(400, "Model name is required")
    if not endpoint.startswith(("http://", "https://")):
        raise HTTPException(400, "Endpoint must start with http:// or https://")
    config = {
        "endpoint": endpoint,
        "apiKey": body.api_key if body.api_key and body.api_key.strip() else None,
        "model": model,
        "maxTokens": body.max_tokens,
        "temperature": body.temperature,
        "topP": body.top_p,
    }
    db.execute(
        "INSERT INTO settings (id, provider, model, whisperModel, customOpenAIConfig) VALUES ('1', 'custom-openai', ?, 'large-v3', ?)"
        " ON CONFLICT(id) DO UPDATE SET customOpenAIConfig = excluded.customOpenAIConfig",
        (model, json.dumps(config)),
    )
    return {"status": "success", "message": "Custom OpenAI configuration saved successfully"}

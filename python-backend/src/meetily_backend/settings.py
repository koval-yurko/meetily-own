"""Model settings: the `settings` table (row id '1'), in the JSON shape of the former Rust api_* command.
The LLM settings and its key (macOS keychain) are in llm_settings.py; the STT settings
(`transcript_settings`) are in stt_settings.py.
"""

from fastapi import APIRouter, Depends
from pydantic import BaseModel, ConfigDict, Field

from .deps import get_db

router = APIRouter(prefix="/settings")


class Camel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class ModelConfig(Camel):
    provider: str
    model: str
    whisper_model: str = Field(alias="whisperModel")
    ollama_endpoint: str | None = Field(None, alias="ollamaEndpoint")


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

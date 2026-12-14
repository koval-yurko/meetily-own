"""Model settings: the `settings` table (row id '1'), in the JSON shape of the former Rust api_* command.
The LLM settings and its key (macOS keychain) are in llm_settings.py; the STT settings
(`transcript_settings`) are in stt_settings.py.
"""

from fastapi import APIRouter, Depends

from .deps import get_db

router = APIRouter(prefix="/settings")


@router.get("/model")
def get_model_config(db=Depends(get_db)):
    """Provider and model for Rust analytics; /settings/llm writes them."""
    row = db.execute("SELECT provider, model FROM settings LIMIT 1").fetchone()
    return None if row is None else {"provider": row["provider"], "model": row["model"]}

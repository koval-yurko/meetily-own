"""STT settings (model-interfaces.md section 7): gateway URL, language and diarize in
`transcript_settings.sttConfig` (provider 'stt-b'), the API key in the macOS keychain.
Routes /settings/stt and /stt/test.

Dev and tests (not the frozen release build): STT_BASE_URL / STT_STREAM_API_KEY / STT_LANGUAGE /
STT_DIARIZE override the settings (section 9). An empty variable counts as not set. The log names
the source, never a value.
"""

import json
import logging
import sqlite3
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import keychain
from .deps import get_db
from .llm_settings import _env
from .stt import SttConfig, SttError, check_connection

log = logging.getLogger(__name__)
router = APIRouter()

PROVIDER = "stt-b"
MODEL = "whisper-turbo-diar"  # the `model` the service gives in /v1beta/interactions answers
# The STT-B gateway from the service spec (also in .env.example); the user can change it.
DEFAULT_BASE_URL = "https://stt-b.kovalchuk.win"
# The earlier default: a stored copy of it moves to DEFAULT_BASE_URL.
OLD_DEFAULT_BASE_URL = "https://stt-b-whisper-turbo-fastapi-727725416031.europe-west1.gateway.dev/modal"


@dataclass
class SttSettings:
    base_url: str
    api_key: str | None
    language: str | None  # None: auto-detect
    diarize: bool
    source: str = "settings"

    def config(self) -> SttConfig:
        if not self.api_key:
            raise SttError("auth", "No transcription API key is set. Add it in Settings → Transcription.")
        return SttConfig(self.base_url, self.api_key, self.language, self.diarize)


def _language(value: str | None) -> str | None:
    value = (value or "").strip().lower()
    return None if value in ("", "auto", "multi", "auto-translate") else value


def _stored(db: sqlite3.Connection) -> dict:
    row = db.execute("SELECT sttConfig FROM transcript_settings WHERE id = '1'").fetchone()
    if not row or not row["sttConfig"]:
        return {}
    try:
        return json.loads(row["sttConfig"])
    except ValueError:
        return {}


def load_config(db: sqlite3.Connection) -> SttSettings:
    stored = _stored(db)
    env = {k: _env(k) for k in ("STT_BASE_URL", "STT_STREAM_API_KEY", "STT_LANGUAGE", "STT_DIARIZE")}
    settings = SttSettings(
        base_url=env["STT_BASE_URL"] or (stored.get("baseUrl") if stored.get("baseUrl") != OLD_DEFAULT_BASE_URL else None)
        or DEFAULT_BASE_URL,
        api_key=env["STT_STREAM_API_KEY"] or keychain.get(keychain.STT_ACCOUNT),
        language=_language(env["STT_LANGUAGE"] or stored.get("language")),
        diarize=(env["STT_DIARIZE"] or str(stored.get("diarize", False))).lower() == "true",
        source="env" if any(env.values()) else "settings",
    )
    log.info("STT settings source: %s", settings.source)
    return settings


class Camel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class SttSettingsBody(Camel):
    base_url: str = Field(alias="baseUrl")
    api_key: str | None = Field(None, alias="apiKey")  # None: keep the stored key; "": delete it
    language: str | None = None  # "auto" or None: auto-detect
    diarize: bool = False


class Connection(Camel):
    base_url: str | None = Field(None, alias="baseUrl")
    api_key: str | None = Field(None, alias="apiKey")


def _check_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "The gateway URL must start with https:// (or http:// for a local server)")
    return url


@router.get("/settings/stt")
def get_stt_settings(db=Depends(get_db)):
    s = load_config(db)
    return {"baseUrl": s.base_url, "hasApiKey": bool(s.api_key), "language": s.language or "auto",
            "diarize": s.diarize, "source": s.source}


@router.put("/settings/stt")
def save_stt_settings(body: SttSettingsBody, db=Depends(get_db)):
    config = {**_stored(db), "baseUrl": _check_url(body.base_url), "language": _language(body.language),
              "diarize": body.diarize}
    if body.api_key is not None:
        try:
            if body.api_key.strip():
                keychain.set(keychain.STT_ACCOUNT, body.api_key.strip())
            else:
                keychain.delete(keychain.STT_ACCOUNT)
        except Exception:
            log.warning("Keychain write failed")
            raise HTTPException(500, "Could not save the API key in the macOS keychain") from None
    db.execute(
        "INSERT INTO transcript_settings (id, provider, model, sttConfig) VALUES ('1', ?, ?, ?)"
        " ON CONFLICT(id) DO UPDATE SET provider = excluded.provider, model = excluded.model, sttConfig = excluded.sttConfig",
        (PROVIDER, MODEL, json.dumps(config)),
    )
    return {"status": "success", "message": "Transcription settings saved"}


@router.post("/stt/test")
async def test_stt(body: Connection, db=Depends(get_db)):
    """The form's values, with the saved settings and key for the fields it leaves empty."""
    saved = load_config(db)
    base_url = _check_url(body.base_url) if body.base_url and body.base_url.strip() else saved.base_url
    api_key = body.api_key.strip() if body.api_key and body.api_key.strip() else saved.api_key
    if not api_key:
        return {"ok": False, "kind": "auth", "message": "Enter the API key first."}
    r = await check_connection(SttConfig(base_url, api_key, saved.language))
    return {"ok": r.ok, "kind": r.kind, "message": r.message}

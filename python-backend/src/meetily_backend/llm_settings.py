"""LLM settings: base URL, model and options in `settings.customOpenAIConfig` (provider 'custom-openai'),
the API key in the macOS keychain. Routes /settings/llm, /llm/models and /llm/test.

Dev and tests (not the frozen release build): CLAUDE_OCP_URL / CLAUDE_OCP_KEY / CLAUDE_OCP_MODEL /
CLAUDE_OCP_CONTEXT_TOKENS override the settings (model-interfaces.md section 9). An empty variable
counts as not set. The log names the source, never a value.
"""

import json
import logging
import os
import sqlite3
import sys
from dataclasses import dataclass

from fastapi import APIRouter, Depends, HTTPException
from pydantic import BaseModel, ConfigDict, Field

from . import keychain
from .deps import get_db
from .llm import LlmError, OpenAICompatLLM, check_connection

log = logging.getLogger(__name__)
router = APIRouter()

PROVIDER = "custom-openai"
DEFAULT_CONTEXT_TOKENS = 100_000  # model-interfaces.md 4.2, Claude models
# Plain-text key columns of earlier versions: their providers are gone (Phase 3).
OLD_KEY_COLUMNS = ("groqApiKey", "openaiApiKey", "anthropicApiKey", "ollamaApiKey", "openRouterApiKey", "geminiApiKey")


@dataclass
class LlmConfig:
    base_url: str | None
    model: str | None
    api_key: str | None
    max_tokens: int | None = None
    temperature: float | None = None
    top_p: float | None = None
    context_tokens: int = DEFAULT_CONTEXT_TOKENS
    source: str = "settings"

    def client(self) -> OpenAICompatLLM:
        if not self.base_url or not self.model:
            raise LlmError("bad_request", "No LLM is set up. Set the base URL and the model in Settings → Summary.")
        return OpenAICompatLLM(self.base_url, self.api_key, self.model)


def _env(name: str) -> str | None:
    if getattr(sys, "frozen", False):
        return None  # release builds use Settings and the keychain only
    return os.environ.get(name, "").strip() or None


def _stored(db: sqlite3.Connection) -> dict:
    row = db.execute("SELECT provider, customOpenAIConfig FROM settings WHERE id = '1'").fetchone()
    if not row or row["provider"] != PROVIDER or not row["customOpenAIConfig"]:
        return {}
    try:
        return json.loads(row["customOpenAIConfig"])
    except ValueError:
        return {}


def load_config(db: sqlite3.Connection) -> LlmConfig:
    stored = _stored(db)
    env = {k: _env(f"CLAUDE_OCP_{k}") for k in ("URL", "KEY", "MODEL", "CONTEXT_TOKENS")}
    config = LlmConfig(
        base_url=env["URL"] or stored.get("endpoint"),
        model=env["MODEL"] or stored.get("model"),
        api_key=env["KEY"] or keychain.get(keychain.LLM_ACCOUNT),
        max_tokens=stored.get("maxTokens"),
        temperature=stored.get("temperature"),
        top_p=stored.get("topP"),
        context_tokens=int(env["CONTEXT_TOKENS"] or stored.get("contextTokens") or DEFAULT_CONTEXT_TOKENS),
        source="env" if any(env.values()) else "settings",
    )
    log.info("LLM settings source: %s", config.source)
    return config


def move_keys_to_keychain(db: sqlite3.Connection) -> None:
    """Runs after the migrations: earlier versions stored LLM keys in plain text in `settings`.
    The custom-openai key moves to the keychain; the keys of removed providers are deleted."""
    row = db.execute("SELECT customOpenAIConfig FROM settings WHERE id = '1'").fetchone()
    if row is None:
        return
    config = {}
    if row["customOpenAIConfig"]:
        try:
            config = json.loads(row["customOpenAIConfig"])
        except ValueError:
            pass
    if key := config.pop("apiKey", None):
        try:
            keychain.set(keychain.LLM_ACCOUNT, key)
        except Exception:
            # Keep the key in the database; the next start tries again.
            log.warning("Could not move the LLM API key to the keychain", exc_info=False)
            return
        db.execute("UPDATE settings SET customOpenAIConfig = ? WHERE id = '1'", (json.dumps(config),))
        log.info("Moved the LLM API key from the database to the keychain")
    columns = {r[1] for r in db.execute("PRAGMA table_info(settings)")}
    sets = ", ".join(f'"{c}" = NULL' for c in OLD_KEY_COLUMNS if c in columns)
    db.execute(f"UPDATE settings SET {sets} WHERE id = '1'")


class Camel(BaseModel):
    model_config = ConfigDict(populate_by_name=True)


class LlmSettings(Camel):
    base_url: str = Field(alias="baseUrl")
    model: str
    api_key: str | None = Field(None, alias="apiKey")  # None: keep the stored key; "": delete it
    max_tokens: int | None = Field(None, alias="maxTokens", ge=1)
    temperature: float | None = Field(None, ge=0.0, le=2.0)
    top_p: float | None = Field(None, alias="topP", ge=0.0, le=1.0)


class Connection(Camel):
    base_url: str | None = Field(None, alias="baseUrl")
    api_key: str | None = Field(None, alias="apiKey")
    model: str | None = None


def _check_url(url: str) -> str:
    url = url.strip().rstrip("/")
    if not url.startswith(("http://", "https://")):
        raise HTTPException(400, "The base URL must start with http:// or https://")
    return url


@router.get("/settings/llm")
def get_llm_settings(db=Depends(get_db)):
    c = load_config(db)
    return {
        "baseUrl": c.base_url,
        "model": c.model,
        "hasApiKey": bool(c.api_key),
        "maxTokens": c.max_tokens,
        "temperature": c.temperature,
        "topP": c.top_p,
        "source": c.source,
    }


@router.put("/settings/llm")
def save_llm_settings(body: LlmSettings, db=Depends(get_db)):
    base_url, model = _check_url(body.base_url), body.model.strip()
    if not model:
        raise HTTPException(400, "Choose a model")
    config = {
        **_stored(db),  # keeps contextTokens and other fields this form does not show
        "endpoint": base_url,
        "model": model,
        "maxTokens": body.max_tokens,
        "temperature": body.temperature,
        "topP": body.top_p,
    }
    config.pop("apiKey", None)
    if body.api_key is not None:
        try:
            if body.api_key.strip():
                keychain.set(keychain.LLM_ACCOUNT, body.api_key.strip())
            else:
                keychain.delete(keychain.LLM_ACCOUNT)
        except Exception:
            log.warning("Keychain write failed")
            raise HTTPException(500, "Could not save the API key in the macOS keychain") from None
    db.execute(
        "INSERT INTO settings (id, provider, model, whisperModel, customOpenAIConfig) VALUES ('1', ?, ?, 'large-v3', ?)"
        " ON CONFLICT(id) DO UPDATE SET provider = excluded.provider, model = excluded.model,"
        " customOpenAIConfig = excluded.customOpenAIConfig",
        (PROVIDER, model, json.dumps(config)),
    )
    return {"status": "success", "message": "LLM settings saved"}


def _client_for(body: Connection, db) -> OpenAICompatLLM:
    """The form's values, with the saved settings and key for the fields it leaves empty."""
    saved = load_config(db)
    base_url = _check_url(body.base_url) if body.base_url and body.base_url.strip() else saved.base_url
    if not base_url:
        raise HTTPException(400, "Enter the base URL first")
    api_key = body.api_key.strip() if body.api_key and body.api_key.strip() else saved.api_key
    return OpenAICompatLLM(base_url, api_key, (body.model or "").strip() or saved.model or "")


@router.post("/llm/models")
async def list_llm_models(body: Connection, db=Depends(get_db)):
    try:
        return {"models": await _client_for(body, db).list_models()}
    except LlmError as e:
        raise HTTPException(502, str(e)) from None


@router.post("/llm/test")
async def test_llm(body: Connection, db=Depends(get_db)):
    r = await check_connection(_client_for(body, db))
    return {"ok": r.ok, "kind": r.kind, "message": r.message, "streaming": r.streaming}

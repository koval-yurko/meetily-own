"""The speaker library lives in the STT service; these calls and routes proxy it (x-api-key, no Bearer).

Never log response bodies of /v1beta/speakers/known: they hold voice vectors.
"""

import sqlite3
from typing import Annotated
from urllib.parse import quote

import httpx
from fastapi import APIRouter, Depends, HTTPException, Response
from pydantic import BaseModel

from . import stt_settings
from .deps import get_db
from .stt import LIBRARY_TIMEOUT, SttConfig, SttError, _raise_for

router = APIRouter()
Db = Annotated[sqlite3.Connection, Depends(get_db)]


def _q(value: str) -> str:
    if value in ("", ".", ".."):  # quote() keeps dots: a dot segment would leave the speakers path
        raise HTTPException(400, "Unknown speaker or sample id.")
    return quote(value, safe="")


async def _call(cfg: SttConfig, method: str, path: str, headers: dict | None = None, **kw) -> httpx.Response:
    headers = {**(headers or {}), **({"x-api-key": cfg.api_key} if cfg.api_key else {})}
    async with httpx.AsyncClient(timeout=LIBRARY_TIMEOUT) as client:
        try:
            r = await client.request(method, cfg.base_url.rstrip("/") + "/v1beta/speakers" + path, headers=headers, **kw)
        except httpx.TimeoutException as e:
            raise SttError("timeout") from e
        except httpx.HTTPError as e:
            raise SttError("transient") from e
    _raise_for(r, "library")
    return r


async def list_speakers(cfg: SttConfig) -> list[dict]:
    return (await _call(cfg, "GET", "")).json().get("speakers", [])


async def create_speaker(cfg: SttConfig, name: str) -> dict:
    return (await _call(cfg, "POST", "", json={"name": name})).json()


async def rename_speaker(cfg: SttConfig, speaker_id: str, name: str) -> None:
    await _call(cfg, "PUT", f"/{_q(speaker_id)}", json={"name": name})


async def delete_speaker(cfg: SttConfig, speaker_id: str) -> None:
    await _call(cfg, "DELETE", f"/{_q(speaker_id)}")


async def delete_sample(cfg: SttConfig, speaker_id: str, sample_id: str) -> None:
    await _call(cfg, "DELETE", f"/{_q(speaker_id)}/samples/{_q(sample_id)}")


async def sample_audio(cfg: SttConfig, speaker_id: str, sample_id: str) -> bytes:
    return (await _call(cfg, "GET", f"/{_q(speaker_id)}/samples/{_q(sample_id)}/audio")).content


async def add_sample(cfg: SttConfig, speaker_id: str, clip: bytes) -> dict:
    headers = {"content-type": "audio/wav"}
    return (await _call(cfg, "POST", f"/{_q(speaker_id)}/samples", content=clip, headers=headers)).json()["sample"]


def valid_name(name: str) -> str:
    name = name.strip()
    if not 1 <= len(name) <= 40:
        raise HTTPException(400, "A speaker name has 1 to 40 characters.")
    return name


def http_error(e: SttError) -> HTTPException:
    return HTTPException(400 if e.kind == "bad_request" else 502, str(e))


def stt_config(db: sqlite3.Connection) -> SttConfig:
    try:
        return stt_settings.load_config(db).config()
    except SttError as e:
        raise http_error(e) from e


class NameBody(BaseModel):
    name: str


@router.get("/speaker-library")
async def get_library(db: Db):
    try:
        listed = await list_speakers(stt_config(db))
        return {"speakers": [{"id": s["id"], "name": s.get("name") or "", "samples": [
            {k: x.get(k) for k in ("id", "seconds", "created")} for x in s.get("samples", [])]} for s in listed]}
    except SttError as e:
        raise http_error(e) from e


@router.put("/speaker-library/{speaker_id}")
async def rename(speaker_id: str, body: NameBody, db: Db):
    name = valid_name(body.name)
    try:
        await rename_speaker(stt_config(db), speaker_id, name)
    except SttError as e:
        raise http_error(e) from e
    return {"ok": True}


@router.delete("/speaker-library/{speaker_id}")
async def remove(speaker_id: str, db: Db):
    try:
        await delete_speaker(stt_config(db), speaker_id)
    except SttError as e:
        raise http_error(e) from e
    return {"ok": True}


@router.delete("/speaker-library/{speaker_id}/samples/{sample_id}")
async def remove_sample(speaker_id: str, sample_id: str, db: Db):
    try:
        await delete_sample(stt_config(db), speaker_id, sample_id)
    except SttError as e:
        raise http_error(e) from e
    return {"ok": True}


@router.get("/speaker-library/{speaker_id}/samples/{sample_id}/audio")
async def audio(speaker_id: str, sample_id: str, db: Db):
    try:
        data = await sample_audio(stt_config(db), speaker_id, sample_id)
    except SttError as e:
        raise http_error(e) from e
    return Response(data, media_type="audio/wav")

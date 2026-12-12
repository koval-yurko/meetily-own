import logging
import hmac
from pathlib import Path

from fastapi import Depends, FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import (
    __version__,
    llm_settings,
    meetings,
    settings,
    stt_settings,
    summary,
    summary_language,
    transcribe,
    transcription_jobs,
)
from .db import Database, DatabaseNotReady
from .deps import get_db

# The WebView origins of the Tauri app: the bundled app (macOS) and `tauri dev` (devUrl in tauri.conf.json).
TAURI_ORIGINS = ["tauri://localhost", "http://localhost:3118"]


def create_app(token: str, data_dir: Path | None = None, ffmpeg_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="Meetily-Own backend", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.data_dir = data_dir
    app.state.ffmpeg_path = ffmpeg_path
    app.state.db = Database(data_dir)
    app.state.token = token  # WS /transcribe checks it itself: the http middleware does not run for WebSockets
    fail_interrupted = summary.setup(app, app.state.db)
    transcription_jobs.setup(app, app.state.db)

    def after_migrate(conn):
        llm_settings.move_keys_to_keychain(conn)
        fail_interrupted(conn)

    app.state.db.after_migrate = after_migrate
    try:
        app.state.db.connect().close()  # run the migrations at start when the file exists
    except DatabaseNotReady:
        pass  # first launch: the migrations run on the first request after the app creates the file
    except Exception:
        # Keep /health up; each database request then returns the error (500) instead of a restart loop.
        logging.getLogger(__name__).exception("Database migration failed")
    expected = f"Bearer {token}".encode()

    @app.middleware("http")
    async def require_token(request: Request, call_next):
        given = request.headers.get("authorization", "").encode()
        if not hmac.compare_digest(given, expected):
            return JSONResponse({"detail": "unauthorized"}, status_code=401)
        return await call_next(request)

    # Added last, so it runs first: CORS preflight requests carry no token.
    app.add_middleware(
        CORSMiddleware,
        allow_origins=TAURI_ORIGINS,
        allow_methods=["*"],
        allow_headers=["authorization", "content-type"],
    )

    @app.get("/health")
    async def health():
        return {"status": "ok", "version": __version__}

    @app.post("/database/migrate")
    def migrate_database(db=Depends(get_db)):
        """The Rust app calls this after it creates or imports the database file."""
        return {"status": "ok"}

    app.include_router(meetings.router)
    app.include_router(settings.router)
    app.include_router(llm_settings.router)
    app.include_router(summary.router)
    app.include_router(summary_language.router)
    app.include_router(stt_settings.router)
    app.include_router(transcribe.router)
    app.include_router(transcription_jobs.router)

    return app

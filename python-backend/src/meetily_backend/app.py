import hmac
from pathlib import Path

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.responses import JSONResponse

from . import __version__

# The WebView origins of the Tauri app: the bundled app (macOS) and `tauri dev` (devUrl in tauri.conf.json).
TAURI_ORIGINS = ["tauri://localhost", "http://localhost:3118"]


def create_app(token: str, data_dir: Path | None = None, ffmpeg_path: Path | None = None) -> FastAPI:
    app = FastAPI(title="Meetily-Own backend", version=__version__, docs_url=None, redoc_url=None, openapi_url=None)
    app.state.data_dir = data_dir
    app.state.ffmpeg_path = ffmpeg_path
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

    return app

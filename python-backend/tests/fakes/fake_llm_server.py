"""An OpenAI-compatible LLM server for tests (model-interfaces.md section 8): GET /v1/models and
POST /v1/chat/completions with a fixed summary. Runs on a real port, so the app's HTTP client
is tested at the production boundary."""

import json
import socket
import threading
import time

import uvicorn
from fastapi import FastAPI, Request
from fastapi.responses import JSONResponse, StreamingResponse

GOOD_KEY = "good-key"
MODEL = "fake-model"
SUMMARY = "# Weekly budget sync\n\n**Summary**\n\nThe team agreed to ship the budget report on Friday."
TRANSLATED = "# Wöchentliche Budgetrunde\n\n**Zusammenfassung**\n\nDas Team liefert den Bericht am Freitag."


def make_app() -> FastAPI:
    app = FastAPI()
    app.state.streaming = True  # False: refuse stream: true with 400, as some servers do
    app.state.requests = []  # (system prompt, stream) of each chat request
    app.state.delay = 0.0

    def auth_error(request: Request):
        if request.headers.get("authorization") != f"Bearer {GOOD_KEY}":
            return JSONResponse({"error": {"message": "invalid api key"}}, status_code=401)

    @app.get("/v1/models")
    async def models(request: Request):
        if err := auth_error(request):
            return err
        return {"object": "list", "data": [{"id": MODEL}, {"id": "other-model"}]}

    @app.post("/v1/chat/completions")
    async def chat(request: Request):
        if err := auth_error(request):
            return err
        body = await request.json()
        system = body["messages"][0]["content"]
        app.state.requests.append((system, body.get("stream", False)))
        if app.state.delay:
            time.sleep(app.state.delay)
        text = TRANSLATED if "translator" in system else SUMMARY
        if body.get("max_tokens") == 1:
            text = "OK"
        if not body.get("stream"):
            return {"choices": [{"message": {"role": "assistant", "content": text}, "finish_reason": "stop"}],
                    "usage": {"prompt_tokens": 0, "completion_tokens": 0}}
        if not app.state.streaming:
            return JSONResponse({"error": {"message": "stream is not supported"}}, status_code=400)

        def events():
            for i in range(0, len(text), 10):
                yield f"data: {json.dumps({'choices': [{'delta': {'content': text[i:i + 10]}, 'finish_reason': None}]})}\n\n"
            yield f"data: {json.dumps({'choices': [{'delta': {}, 'finish_reason': 'stop'}]})}\n\n"
            yield "data: [DONE]\n\n"

        return StreamingResponse(events(), media_type="text/event-stream")

    return app


class FakeLlmServer:
    def __init__(self):
        self.app = make_app()
        with socket.socket() as s:
            s.bind(("127.0.0.1", 0))
            self.port = s.getsockname()[1]
        self.url = f"http://127.0.0.1:{self.port}/v1"
        self.server = uvicorn.Server(uvicorn.Config(self.app, host="127.0.0.1", port=self.port, log_level="warning"))
        self.thread = threading.Thread(target=self.server.run, daemon=True)

    def __enter__(self):
        self.thread.start()
        while not self.server.started:
            time.sleep(0.01)
        return self

    def __exit__(self, *exc):
        self.server.should_exit = True
        self.thread.join(5)

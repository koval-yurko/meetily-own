"""LLM interface (docs/architecture/model-interfaces.md section 4) and its 1 adapter:
an OpenAI-compatible chat client (POST {base_url}/chat/completions, Authorization: Bearer).

Errors are LlmError with a kind from section 5. Logs carry the kind, the HTTP status and the
time, never prompts, transcript text or keys.
"""

import asyncio
import json
import logging
import time
from collections.abc import AsyncIterator, Awaitable, Callable
from dataclasses import dataclass, field
from typing import Literal

import httpx

log = logging.getLogger(__name__)

ErrorKind = Literal["auth", "rate_limit", "transient", "timeout", "bad_request", "quota"]
RETRY_KINDS = ("rate_limit", "transient", "timeout")
RETRY_DELAYS = (1.0, 2.0, 4.0)  # section 5: backoff 1 s, 2 s, 4 s; max 3 retries

COMPLETE_TIMEOUT = httpx.Timeout(120.0, connect=10.0)  # section 6: 120 s non-streaming
STREAM_TIMEOUT = httpx.Timeout(30.0, connect=10.0)  # 30 s without a delta
TEST_TIMEOUT = httpx.Timeout(10.0)  # "Test connection"

MESSAGES: dict[str, str] = {
    "auth": "The LLM service refused the API key. Check the API key in Settings.",
    "rate_limit": "The LLM service is busy (rate limit). Try again in a minute.",
    "quota": "Provider quota exceeded.",
    "transient": "The LLM service is not reachable. Check the base URL and the network.",
    "timeout": "The LLM service did not answer in time.",
    "bad_request": "The LLM service refused the request.",
}


class LlmError(Exception):
    def __init__(self, kind: ErrorKind, message: str | None = None, status: int | None = None):
        self.kind, self.status = kind, status
        super().__init__(message or MESSAGES[kind])


@dataclass
class LlmRequest:
    system: str
    messages: list[dict]  # [{"role": "user" | "assistant", "content": str}]
    max_tokens: int | None = None  # None: the endpoint's default (the Rust client sent it only when set)
    temperature: float | None = None
    top_p: float | None = None


@dataclass
class LlmResult:
    text: str
    input_tokens: int | None = None  # the own endpoint reports 0: treated as unknown
    output_tokens: int | None = None
    finish_reason: Literal["stop", "length", "other"] = "stop"


def _finish(reason: str | None) -> Literal["stop", "length", "other"]:
    return reason if reason in ("stop", "length") else "other"  # type: ignore[return-value]


def _kind_for_status(status: int, body: str) -> ErrorKind:
    if status in (401, 403):
        return "auth"
    if status == 402 or "quota" in body.lower() or "insufficient_quota" in body:
        return "quota"
    if status == 429:
        return "rate_limit"
    if status in (408, 504):
        return "timeout"
    if status >= 500:
        return "transient"
    return "bad_request"


def _error_detail(body: str) -> str:
    """A short reason from an OpenAI-style error body, for bad_request messages."""
    try:
        err = json.loads(body).get("error")
        text = err.get("message") if isinstance(err, dict) else err
    except (ValueError, AttributeError):
        text = None
    return str(text or body)[:200].strip()


class OpenAICompatLLM:
    """The own endpoint (CLAUDE_OCP_URL) or any OpenAI-compatible server. base_url ends with /v1."""

    def __init__(self, base_url: str, api_key: str | None, model: str, transport: httpx.AsyncBaseTransport | None = None):
        self.base_url = base_url.rstrip("/")
        self.model = model
        self._headers = {"Authorization": f"Bearer {api_key}"} if api_key else {}
        self._transport = transport
        self.streaming: bool | None = None  # None: not tried yet; False: the endpoint does not stream

    def _client(self, timeout: httpx.Timeout) -> httpx.AsyncClient:
        return httpx.AsyncClient(base_url=self.base_url, headers=self._headers, timeout=timeout, transport=self._transport)

    def _body(self, req: LlmRequest, stream: bool) -> dict:
        body: dict = {
            "model": self.model,
            "messages": [{"role": "system", "content": req.system}, *req.messages],
            "stream": stream,
        }
        for key, value in (("max_tokens", req.max_tokens), ("temperature", req.temperature), ("top_p", req.top_p)):
            if value is not None:
                body[key] = value
        return body

    async def _send(self, call: Callable[[], Awaitable[httpx.Response]], what: str) -> httpx.Response:
        started = time.monotonic()
        try:
            response = await call()
        except httpx.TimeoutException:
            log.warning("LLM %s: timeout after %.1f s", what, time.monotonic() - started)
            raise LlmError("timeout") from None
        except httpx.TransportError as e:
            log.warning("LLM %s: transient (%s) after %.1f s", what, type(e).__name__, time.monotonic() - started)
            raise LlmError("transient") from None
        if response.status_code >= 400:
            body = (await response.aread()).decode(errors="replace")
            kind = _kind_for_status(response.status_code, body)
            log.warning("LLM %s: %s, HTTP %s after %.1f s", what, kind, response.status_code, time.monotonic() - started)
            message = f"{MESSAGES[kind]} (HTTP {response.status_code}: {_error_detail(body)})" if kind == "bad_request" else None
            raise LlmError(kind, message, response.status_code)
        log.info("LLM %s: HTTP %s after %.1f s", what, response.status_code, time.monotonic() - started)
        return response

    async def list_models(self, timeout: httpx.Timeout = TEST_TIMEOUT) -> list[str]:
        async with self._client(timeout) as c:
            response = await self._send(lambda: c.get("/models"), "models")
        try:
            return sorted(m["id"] for m in response.json()["data"])
        except (ValueError, KeyError, TypeError):
            raise LlmError("bad_request", "The base URL does not answer like an OpenAI-compatible API (GET /models).") from None

    async def complete(self, req: LlmRequest, timeout: httpx.Timeout = COMPLETE_TIMEOUT) -> LlmResult:
        async with self._client(timeout) as c:
            response = await self._send(lambda: c.post("/chat/completions", json=self._body(req, False)), "completion")
        return self._parse_completion(response)

    @staticmethod
    def _parse_completion(response: httpx.Response) -> LlmResult:
        try:
            data = response.json()
            choice = data["choices"][0]
            usage = data.get("usage") or {}
            return LlmResult(
                text=choice["message"].get("content") or "",
                input_tokens=usage.get("prompt_tokens") or None,
                output_tokens=usage.get("completion_tokens") or None,
                finish_reason=_finish(choice.get("finish_reason")),
            )
        except (ValueError, KeyError, IndexError, TypeError, AttributeError):
            raise LlmError("bad_request", "The LLM service sent an answer that is not a chat completion.") from None

    async def stream(self, req: LlmRequest, timeout: httpx.Timeout = STREAM_TIMEOUT) -> AsyncIterator[str]:
        """Text deltas. Sets self.finish_reason at the end. An endpoint that ignores stream: true
        and sends 1 JSON completion yields its whole text once."""
        self.finish_reason: Literal["stop", "length", "other"] = "other"
        async with self._client(timeout) as c:
            request = c.build_request("POST", "/chat/completions", json=self._body(req, True))
            response = await self._send(lambda: c.send(request, stream=True), "stream")
            try:
                if "text/event-stream" not in response.headers.get("content-type", ""):
                    await response.aread()
                    result = self._parse_completion(response)
                    self.finish_reason = result.finish_reason
                    yield result.text
                    return
                async for line in response.aiter_lines():
                    if not line.startswith("data:"):
                        continue
                    payload = line[5:].strip()
                    if payload == "[DONE]":
                        break
                    try:
                        choice = json.loads(payload)["choices"][0]
                    except (ValueError, KeyError, IndexError, TypeError):
                        continue  # keep-alive or usage-only chunks
                    if choice.get("finish_reason"):
                        self.finish_reason = _finish(choice["finish_reason"])
                    if delta := (choice.get("delta") or {}).get("content"):
                        yield delta
            except httpx.TimeoutException:
                raise LlmError("timeout") from None
            except httpx.TransportError:
                raise LlmError("transient") from None
            finally:
                await response.aclose()

    async def generate(self, req: LlmRequest, on_delta: Callable[[int], None] | None = None) -> LlmResult:
        """Streams when the endpoint supports it (progress per delta), else 1 completion.
        Retries rate_limit/transient/timeout with backoff (section 5)."""
        for attempt in range(len(RETRY_DELAYS) + 1):
            try:
                if self.streaming is False:
                    return await self.complete(req)
                parts: list[str] = []
                chars = 0
                try:
                    async for delta in self.stream(req):
                        parts.append(delta)
                        chars += len(delta)
                        if on_delta:
                            on_delta(chars)
                except LlmError as e:
                    if e.kind != "bad_request" or self.streaming:
                        raise
                    self.streaming = False  # this endpoint refuses stream: true; use plain completions from now on
                    log.info("LLM endpoint does not support streaming; using completions")
                    return await self.complete(req)
                self.streaming = True
                return LlmResult(text="".join(parts), finish_reason=self.finish_reason)
            except LlmError as e:
                if e.kind not in RETRY_KINDS or attempt == len(RETRY_DELAYS):
                    raise
                log.info("LLM %s; retry %d in %.0f s", e.kind, attempt + 1, RETRY_DELAYS[attempt])
                await asyncio.sleep(RETRY_DELAYS[attempt])
        raise AssertionError("unreachable")


@dataclass
class ConnectionResult:
    ok: bool
    message: str
    kind: str | None = None
    streaming: bool | None = None
    models: list[str] = field(default_factory=list)


async def check_connection(llm: OpenAICompatLLM) -> ConnectionResult:
    """Section 7: GET /models, then a 1-token prompt with stream: true (plain completion if refused)."""
    try:
        models = await llm.list_models()
        if llm.model and models and llm.model not in models:
            return ConnectionResult(False, f"The model '{llm.model}' is not in the list of this endpoint.", "bad_request", models=models)
        req = LlmRequest(system="Reply with OK.", messages=[{"role": "user", "content": "OK?"}], max_tokens=1)
        try:
            async for _ in llm.stream(req, TEST_TIMEOUT):
                pass
            streaming = True
        except LlmError as e:
            if e.kind != "bad_request":
                raise
            await llm.complete(req, TEST_TIMEOUT)
            streaming = False
        return ConnectionResult(True, f"Connected. {len(models)} models available.", streaming=streaming, models=models)
    except LlmError as e:
        return ConnectionResult(False, str(e), e.kind)

import subprocess
import sys
import time

import pytest
from fastapi.testclient import TestClient

from meetily_backend import __version__
from meetily_backend.app import create_app
from meetily_backend.server import parse_args, pid_alive

TOKEN = "t0ken"
client = TestClient(create_app(TOKEN))
AUTH = {"Authorization": f"Bearer {TOKEN}"}


def test_health_returns_version():
    r = client.get("/health", headers=AUTH)
    assert r.status_code == 200
    assert r.json() == {"status": "ok", "version": __version__}


@pytest.mark.parametrize("headers", [{}, {"Authorization": "Bearer wrong"}, {"Authorization": TOKEN}])
def test_token_required(headers):
    assert client.get("/health", headers=headers).status_code == 401
    assert client.get("/nope", headers=headers).status_code == 401


def test_cors_allows_tauri_origin_only():
    pre = {"Access-Control-Request-Method": "GET", "Access-Control-Request-Headers": "authorization"}
    ok = client.options("/health", headers={"Origin": "tauri://localhost", **pre})
    assert ok.status_code == 200
    assert ok.headers["access-control-allow-origin"] == "tauri://localhost"
    bad = client.options("/health", headers={"Origin": "https://evil.example", **pre})
    assert "access-control-allow-origin" not in bad.headers


def test_token_from_env(monkeypatch):
    monkeypatch.setenv("MEETILY_BACKEND_TOKEN", "fromenv")
    assert parse_args(["--port", "1"]).token == "fromenv"


def test_version_fast_path():
    out = subprocess.run([sys.executable, "-m", "meetily_backend.server", "--version"], capture_output=True, text=True)
    assert out.returncode == 0
    assert out.stdout.strip() == __version__


def test_watchdog_exits_when_parent_stops(tmp_path):
    parent = subprocess.Popen([sys.executable, "-c", "import time; time.sleep(60)"])
    code = f"from meetily_backend.server import watch_parent; watch_parent({parent.pid}, 0.05); print('not reached')"
    child = subprocess.Popen([sys.executable, "-c", code])
    time.sleep(0.3)
    assert child.poll() is None
    parent.kill()
    parent.wait()
    assert child.wait(timeout=5) == 0
    assert not pid_alive(parent.pid)

import asyncio
import inspect

import keyring
import pytest
from keyring.backend import KeyringBackend
from keyring.errors import PasswordDeleteError


class MemoryKeyring(KeyringBackend):
    """Tests never touch the real macOS keychain."""

    priority = 1

    def __init__(self):
        super().__init__()
        self.items: dict[tuple[str, str], str] = {}

    def get_password(self, service, username):
        return self.items.get((service, username))

    def set_password(self, service, username, password):
        self.items[(service, username)] = password

    def delete_password(self, service, username):
        if self.items.pop((service, username), None) is None:
            raise PasswordDeleteError()


@pytest.fixture(autouse=True)
def memory_keyring(monkeypatch):
    ring = MemoryKeyring()
    keyring.set_keyring(ring)
    for name in ("URL", "KEY", "MODEL", "CONTEXT_TOKENS"):
        monkeypatch.delenv(f"CLAUDE_OCP_{name}", raising=False)  # a developer's .env must not change the tests
    for name in ("STT_STREAM_API_KEY", "STT_BASE_URL", "STT_LANGUAGE", "STT_DIARIZE"):
        monkeypatch.delenv(name, raising=False)
    return ring


@pytest.hookimpl(tryfirst=True)
def pytest_pyfunc_call(pyfuncitem):
    """Runs `async def` tests with asyncio.run (no pytest plugin needed)."""
    if inspect.iscoroutinefunction(pyfuncitem.obj):
        args = {name: pyfuncitem.funcargs[name] for name in pyfuncitem._fixtureinfo.argnames}
        asyncio.run(pyfuncitem.obj(**args))
        return True

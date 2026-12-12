"""API keys in the macOS keychain (model-interfaces.md section 7). The database keeps no keys."""

import keyring
from keyring.errors import PasswordDeleteError

SERVICE = "work.kovalchuk.yurii.meetily-own-preview"  # the app identifier in tauri.conf.json
LLM_ACCOUNT = "llm-api-key"
STT_ACCOUNT = "stt-api-key"


def get(account: str) -> str | None:
    return keyring.get_password(SERVICE, account) or None


def set(account: str, value: str) -> None:
    keyring.set_password(SERVICE, account, value)


def delete(account: str) -> None:
    try:
        keyring.delete_password(SERVICE, account)
    except PasswordDeleteError:
        pass  # nothing stored

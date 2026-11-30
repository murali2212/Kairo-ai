"""API key lookup for voice providers. Values are never logged or returned
in errors; only the key *name* appears in messages."""

from __future__ import annotations

import os
from typing import Callable, Mapping

SecretLookup = Callable[[str], "str | None"]

KEYRING_SERVICE = "kairo"
ENV_NAMES = {
    "deepgram": "DEEPGRAM_API_KEY",
    "elevenlabs": "ELEVENLABS_API_KEY",
    "cartesia": "CARTESIA_API_KEY",
    "openai": "OPENAI_API_KEY",
}


def default_lookup(provider: str) -> str | None:
    """Environment variable first, then the OS keychain (``keyring``)."""
    env = ENV_NAMES.get(provider, f"{provider.upper()}_API_KEY")
    value = os.environ.get(env)
    if value:
        return value
    try:
        import keyring

        return keyring.get_password(KEYRING_SERVICE, provider) or None
    except Exception:  # keyring missing or no backend
        return None


def mapping_lookup(keys: Mapping[str, str]) -> SecretLookup:
    return lambda provider: keys.get(provider) or None


class MissingKey(RuntimeError):
    def __init__(self, provider: str) -> None:
        super().__init__(f"no API key configured for {provider}")
        self.provider = provider


def require(lookup: SecretLookup, provider: str) -> str:
    value = lookup(provider)
    if not value:
        raise MissingKey(provider)
    return value


__all__ = ["MissingKey", "SecretLookup", "default_lookup", "mapping_lookup", "require"]

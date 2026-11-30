"""API-key vault.

Keys live in the OS keychain through ``keyring`` (Windows Credential Manager,
service name ``"kairo"``, one entry per provider), never in config files. An
in-memory backend serves tests and ``fake=True``. Values are handled as
:class:`Secret`, whose ``repr``/``str`` never show the key; nothing here logs a
key.
"""

from __future__ import annotations

import logging
import os
from typing import Mapping, Protocol

from kairo.models.catalog import PROVIDERS, resolve_provider

logger = logging.getLogger(__name__)

SERVICE = "kairo"


class Secret:
    """Opaque wrapper around a key. Call :meth:`reveal` only at the HTTP edge."""

    __slots__ = ("_value",)

    def __init__(self, value: str) -> None:
        self._value = value

    def reveal(self) -> str:
        return self._value

    def __repr__(self) -> str:
        return "Secret('***')"

    __str__ = __repr__

    def __eq__(self, other: object) -> bool:
        return isinstance(other, Secret) and other._value == self._value

    def __hash__(self) -> int:
        return hash(("Secret", self._value))

    def __bool__(self) -> bool:
        return bool(self._value)


class VaultBackend(Protocol):
    def get(self, provider: str) -> str | None: ...

    def set(self, provider: str, key: str) -> None: ...

    def delete(self, provider: str) -> bool: ...


class MemoryBackend:
    """Process-local backend for tests and fake mode."""

    def __init__(self, initial: Mapping[str, str] | None = None) -> None:
        self._data = dict(initial or {})

    def get(self, provider: str) -> str | None:
        return self._data.get(provider)

    def set(self, provider: str, key: str) -> None:
        self._data[provider] = key

    def delete(self, provider: str) -> bool:
        return self._data.pop(provider, None) is not None

    def __repr__(self) -> str:
        return f"MemoryBackend(providers={sorted(self._data)})"


class KeyringBackend:
    """OS keychain via ``keyring`` (Credential Manager on Windows)."""

    def __init__(self, service: str = SERVICE) -> None:
        import keyring  # lazy: optional dependency

        self._keyring = keyring
        self.service = service

    def get(self, provider: str) -> str | None:
        try:
            return self._keyring.get_password(self.service, provider)
        except Exception as exc:  # noqa: BLE001 - backend errors must not leak keys
            logger.warning(
                "keychain read failed for %s: %s", provider, type(exc).__name__
            )
            return None

    def set(self, provider: str, key: str) -> None:
        self._keyring.set_password(self.service, provider, key)

    def delete(self, provider: str) -> bool:
        try:
            self._keyring.delete_password(self.service, provider)
        except Exception as exc:  # noqa: BLE001 - PasswordDeleteError when absent
            logger.debug("keychain delete for %s: %s", provider, type(exc).__name__)
            return False
        return True

    def __repr__(self) -> str:
        return f"KeyringBackend(service={self.service!r})"


class KeyVault:
    """Provider-keyed secrets on top of a backend."""

    def __init__(self, backend: VaultBackend | None = None) -> None:
        self.backend: VaultBackend = backend if backend is not None else MemoryBackend()

    @classmethod
    def default(cls) -> "KeyVault":
        """Keychain-backed vault; falls back to memory if ``keyring`` is missing."""
        try:
            return cls(KeyringBackend())
        except ImportError:
            logger.warning("keyring is not installed; API keys will not persist")
            return cls(MemoryBackend())

    def get(self, provider: str) -> Secret | None:
        value = self.backend.get(provider)
        return Secret(value) if value else None

    def has(self, provider: str) -> bool:
        return self.get(provider) is not None

    def set(self, provider: str, key: str | Secret) -> None:
        value = key.reveal() if isinstance(key, Secret) else key
        value = value.strip()
        if not value:
            raise ValueError("empty API key")
        self.backend.set(provider, value)
        logger.info("stored API key for %s", provider)

    def delete(self, provider: str) -> bool:
        removed = self.backend.delete(provider)
        if removed:
            logger.info("removed API key for %s", provider)
        return removed

    def import_env(
        self, env: Mapping[str, str] | None = None, *, overwrite: bool = False
    ) -> list[str]:
        """Copy keys from environment variables (``OPENAI_API_KEY`` ...).

        Returns the providers imported. Existing keys are kept unless
        ``overwrite``.
        """
        env = os.environ if env is None else env
        imported: list[str] = []
        for name in PROVIDERS:
            spec = resolve_provider(name, env=env)
            if spec is None or not spec.key_name:
                continue
            for var in (spec.key_name, *spec.alt_env):
                value = (env.get(var) or "").strip()
                if not value:
                    continue
                if overwrite or not self.has(name):
                    self.backend.set(name, value)
                    imported.append(name)
                break
        if imported:
            logger.info(
                "imported API keys from environment for %s", ", ".join(imported)
            )
        return imported

    def __repr__(self) -> str:
        return f"KeyVault({type(self.backend).__name__})"


__all__ = ["KeyVault", "KeyringBackend", "MemoryBackend", "SERVICE", "Secret"]

"""Secret redaction for prompts and the audit log.

Reuses the platform redactors (``kairo.security.credential_stripper`` and
``kairo.security.scanner.SecretScanner``) and adds key-name redaction for
structured arguments (``{"api_key": ...}``). The platform modules are
imported lazily because importing ``kairo.security`` costs ~50 ms.
"""

from __future__ import annotations

import re
import threading
from typing import Any, Callable

REDACTED = "[REDACTED]"
MAX_STRING = 2000
_SECRET_KEYS = re.compile(
    r"(?:pass(?:word|wd|phrase)?|pwd|secret|token|api[_-]?key|apikey|^auth$|authorization|credential"
    r"|private[_-]?key|session[_-]?key|cookie|bearer)",
    re.IGNORECASE,
)
_INLINE = re.compile(
    r"""(?i)((?:password|passwd|pwd|token|secret|api[_-]?key|authorization)\s*[=:]\s*)"""
    r"""(['"]?)[^\s'";]{4,}\2"""
)
_lock = threading.Lock()
_redactors: list[Callable[[str], str]] | None = None


def _load() -> list[Callable[[str], str]]:
    global _redactors
    with _lock:
        if _redactors is None:
            from kairo.security.credential_stripper import CredentialStripper
            from kairo.security.scanner import SecretScanner

            _redactors = [CredentialStripper().strip, SecretScanner().redact]
    return _redactors


def warm() -> None:
    """Import the platform redactors now (call at start-up, off the hot path)."""
    _load()


def redact_text(text: str, *, limit: int | None = MAX_STRING) -> str:
    """Redact secrets inside free text and cap its length (``limit=None``: no cap,
    for text a person must see in full, such as a confirmation prompt)."""
    for fn in _redactors or _load():
        text = fn(text)
    text = _INLINE.sub(lambda m: m.group(1) + REDACTED, text)
    if limit is not None and len(text) > limit:
        text = text[:limit] + f"...[+{len(text) - limit} chars]"
    return text


def redact_value(value: Any, *, key: str = "", depth: int = 0) -> Any:
    """Return a JSON-safe, redacted copy of *value*."""
    if key and _SECRET_KEYS.search(key):
        return REDACTED
    if depth > 6:
        return "[...]"
    if isinstance(value, str):
        return redact_text(value)
    if value is None or isinstance(value, (bool, int, float)):
        return value
    if isinstance(value, dict):
        return {
            str(k): redact_value(v, key=str(k), depth=depth + 1)
            for k, v in list(value.items())[:100]
        }
    if isinstance(value, (list, tuple, set, frozenset)):
        return [redact_value(v, depth=depth + 1) for v in list(value)[:100]]
    if isinstance(value, bytes):
        return f"[{len(value)} bytes]"
    return redact_text(repr(value))


__all__ = ["REDACTED", "redact_text", "redact_value", "warm"]

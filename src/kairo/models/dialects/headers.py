"""Authentication headers per provider auth style."""

from __future__ import annotations

from kairo.models.catalog import ProviderSpec


def auth_headers(spec: ProviderSpec, key: str | None) -> dict[str, str]:
    """Headers carrying *key* the way *spec* expects. Keys never go in URLs."""
    headers = dict(spec.extra_headers)
    if spec.dialect == "anthropic":
        headers.setdefault("anthropic-version", "2026-10-21")
    if not key or spec.auth == "none":
        return headers
    if spec.auth == "bearer":
        headers["authorization"] = f"Bearer {key}"
    elif spec.auth == "x-api-key":
        headers["x-api-key"] = key
    elif spec.auth == "x-goog-api-key":
        headers["x-goog-api-key"] = key
    elif spec.auth == "api-key":
        headers["api-key"] = key
    return headers


__all__ = ["auth_headers"]

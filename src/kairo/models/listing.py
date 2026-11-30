"""Model listing and key validation through each provider's models endpoint.

* OpenAI-compatible: ``GET {base}/models`` -> ``data[].id``
* Anthropic: ``GET /v1/models?limit=1000`` -> ``data[].id`` (paginated by
  ``has_more``/``last_id``)
* Gemini: ``GET {base}/models?pageSize=1000`` -> ``models[].name`` (filtered to
  ``generateContent`` models, ``models/`` prefix removed; ``nextPageToken``)
* Ollama: ``GET {origin}/api/tags`` -> ``models[].name``

A models call is authenticated and cheap, so it doubles as the key check
(:func:`validate_key`) and as the connection prewarm.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

import httpx

from kairo.models.catalog import ProviderSpec, origin_of
from kairo.models.dialects.headers import auth_headers
from kairo.models.errors import ModelError, ProviderUnavailable, error_for_status
from kairo.models.transport import TRANSPORT_ERRORS, error_detail, scrub

_MAX_PAGES = 20


@dataclass(slots=True)
class KeyCheck:
    """``ok`` is True (accepted), False (rejected) or None (could not tell)."""

    provider: str
    ok: bool | None
    status: int | None = None
    message: str = ""


def models_url(spec: ProviderSpec) -> str | None:
    if not spec.base_url or spec.models_endpoint == "none":
        return None
    if spec.models_endpoint == "ollama":
        return f"{origin_of(spec.base_url)}/api/tags"
    if spec.models_endpoint == "anthropic":
        return f"{spec.base_url}/v1/models"
    return f"{spec.base_url}/models"


def parse_models(spec: ProviderSpec, data: Any) -> tuple[list[str], dict[str, Any]]:
    """Model ids in one page, plus the query params for the next page ({} = done)."""
    if not isinstance(data, dict):
        return [], {}
    if spec.models_endpoint == "ollama":
        return [
            str(m.get("name")) for m in data.get("models") or [] if m.get("name")
        ], {}
    if spec.models_endpoint == "gemini":
        ids = [
            str(m["name"]).removeprefix("models/")
            for m in data.get("models") or []
            if m.get("name")
            and "generateContent"
            in (m.get("supportedGenerationMethods") or ["generateContent"])
        ]
        token = data.get("nextPageToken")
        return ids, ({"pageToken": token} if token else {})
    ids = [
        str(m["id"])
        for m in data.get("data") or []
        if isinstance(m, dict) and m.get("id")
    ]
    if (
        spec.models_endpoint == "anthropic"
        and data.get("has_more")
        and data.get("last_id")
    ):
        return ids, {"after_id": data["last_id"]}
    return ids, {}


async def list_models(
    spec: ProviderSpec, key: str | None, client: httpx.AsyncClient
) -> list[str]:
    """All model ids the provider serves for this key (sorted, de-duplicated)."""
    url = models_url(spec)
    if url is None:
        return sorted(spec.known_models)
    params: dict[str, Any] = {}
    if spec.models_endpoint == "anthropic":
        params["limit"] = 1000
    elif spec.models_endpoint == "gemini":
        params["pageSize"] = 1000
    found: list[str] = []
    for _ in range(_MAX_PAGES):
        data = await _get_json(spec, key, client, url, params)
        ids, nxt = parse_models(spec, data)
        found.extend(ids)
        if not nxt:
            break
        params.update(nxt)
    return sorted(set(found))


async def validate_key(
    spec: ProviderSpec, key: str, client: httpx.AsyncClient
) -> KeyCheck:
    """Make one cheap authenticated call. Never raises; never echoes the key."""
    url = models_url(spec)
    if url is None:
        # No models endpoint (e.g. Perplexity): a 1-token completion is the
        # cheapest authenticated call.
        url = f"{spec.base_url}/chat/completions"
        body = {
            "model": spec.known_models[0] if spec.known_models else "default",
            "max_tokens": 1,
            "messages": [{"role": "user", "content": "hi"}],
        }
        req = client.build_request(
            "POST", url, json=body, headers=auth_headers(spec, key)
        )
    else:
        params = {"limit": 1} if spec.models_endpoint == "anthropic" else {}
        req = client.build_request(
            "GET", url, params=params, headers=auth_headers(spec, key)
        )
    try:
        resp = await client.send(req)
    except TRANSPORT_ERRORS as exc:
        return KeyCheck(
            spec.name, None, None, f"could not reach {spec.label}: {type(exc).__name__}"
        )
    if resp.is_success:
        return KeyCheck(spec.name, True, resp.status_code, "key accepted")
    detail = scrub(error_detail(resp.content), key)
    if resp.status_code in (401, 403):
        return KeyCheck(
            spec.name,
            False,
            resp.status_code,
            f"{spec.label} rejected the key ({resp.status_code})",
        )
    return KeyCheck(
        spec.name,
        None,
        resp.status_code,
        f"{spec.label} answered {resp.status_code}: {detail}",
    )


async def _get_json(
    spec: ProviderSpec,
    key: str | None,
    client: httpx.AsyncClient,
    url: str,
    params: dict[str, Any],
) -> Any:
    try:
        resp = await client.get(url, params=params, headers=auth_headers(spec, key))
    except TRANSPORT_ERRORS as exc:
        raise ProviderUnavailable(
            f"{type(exc).__name__} talking to {spec.label}"
        ) from exc
    if not resp.is_success:
        raise error_for_status(resp.status_code, scrub(error_detail(resp.content), key))
    try:
        return resp.json()
    except ValueError as exc:
        raise ModelError(f"{spec.label} returned a non-JSON model list") from exc


__all__ = ["KeyCheck", "list_models", "models_url", "parse_models", "validate_key"]

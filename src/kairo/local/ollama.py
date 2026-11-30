"""Minimal async client for the Ollama HTTP API (github.com/ollama/ollama,
docs/api.md): ``/api/version``, ``/api/tags``, ``/api/ps``, ``/api/pull``
(NDJSON progress stream) and non-streaming ``/api/generate`` for benchmarks."""

from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, AsyncIterator

import httpx

DEFAULT_HOST = "http://localhost:11434"


class OllamaError(Exception):
    """Ollama is unreachable or returned an error."""


@dataclass(slots=True)
class PullProgress:
    status: str
    digest: str = ""
    total: int = 0
    completed: int = 0

    @property
    def percent(self) -> float | None:
        return round(100.0 * self.completed / self.total, 1) if self.total else None


def default_host() -> str:
    host = os.environ.get("OLLAMA_HOST", "").strip()
    if not host:
        return DEFAULT_HOST
    return host if host.startswith("http") else f"http://{host}"


class OllamaClient:
    def __init__(
        self,
        base_url: str | None = None,
        *,
        transport: httpx.AsyncBaseTransport | None = None,
        timeout: float = 10.0,
    ) -> None:
        self.base_url = (base_url or default_host()).rstrip("/")
        self._client = httpx.AsyncClient(
            base_url=self.base_url,
            transport=transport,
            timeout=httpx.Timeout(timeout, connect=3.0),
        )

    async def _json(self, method: str, path: str, **kw: Any) -> Any:
        try:
            resp = await self._client.request(method, path, **kw)
        except httpx.HTTPError as exc:
            raise OllamaError(
                f"Ollama not reachable at {self.base_url}: {type(exc).__name__}"
            ) from exc
        if not resp.is_success:
            raise OllamaError(
                f"Ollama {path} returned HTTP {resp.status_code}: {resp.text[:200]}"
            )
        return resp.json()

    async def version(self) -> str:
        return str((await self._json("GET", "/api/version")).get("version", ""))

    async def tags(self) -> list[dict[str, Any]]:
        return list((await self._json("GET", "/api/tags")).get("models") or [])

    async def installed(self) -> list[str]:
        return [str(m.get("name")) for m in await self.tags() if m.get("name")]

    async def ps(self) -> list[dict[str, Any]]:
        return list((await self._json("GET", "/api/ps")).get("models") or [])

    async def generate(
        self, model: str, prompt: str, *, num_predict: int = 64, timeout: float = 300.0
    ) -> dict[str, Any]:
        body = {
            "model": model,
            "prompt": prompt,
            "stream": False,
            "options": {"num_predict": num_predict, "temperature": 0},
        }
        return dict(
            await self._json("POST", "/api/generate", json=body, timeout=timeout)
        )

    async def pull(self, model: str) -> AsyncIterator[PullProgress]:
        """Stream download progress; raises ``OllamaError`` on failure."""
        try:
            async with self._client.stream(
                "POST",
                "/api/pull",
                json={"model": model, "stream": True},
                timeout=httpx.Timeout(None, connect=3.0),
            ) as resp:
                if not resp.is_success:
                    await resp.aread()
                    raise OllamaError(f"pull {model}: HTTP {resp.status_code}")
                async for line in resp.aiter_lines():
                    if not line.strip():
                        continue
                    try:
                        msg = json.loads(line)
                    except json.JSONDecodeError:
                        continue
                    if msg.get("error"):
                        raise OllamaError(f"pull {model}: {msg['error']}")
                    yield PullProgress(
                        str(msg.get("status", "")),
                        str(msg.get("digest", "")),
                        int(msg.get("total") or 0),
                        int(msg.get("completed") or 0),
                    )
        except httpx.HTTPError as exc:
            raise OllamaError(f"pull {model}: {type(exc).__name__}") from exc

    async def aclose(self) -> None:
        await self._client.aclose()


__all__ = [
    "DEFAULT_HOST",
    "OllamaClient",
    "OllamaError",
    "PullProgress",
    "default_host",
]

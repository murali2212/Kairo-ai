"""Shared helpers for model-layer tests (no network: httpx.MockTransport)."""

from __future__ import annotations

import json
from typing import Any, Callable, Iterable

import httpx
import pytest

from kairo.assistant.interfaces import ChatEvent, ChatMessage
from kairo.models import build_model_hub
from kairo.models.accounting import UsageLedger
from kairo.models.clock import VirtualClock
from kairo.models.config import ModelConfig
from kairo.models.vault import KeyVault, MemoryBackend


class ChunkStream(httpx.AsyncByteStream):
    """Response body delivered in chunks, optionally dying mid-stream."""

    def __init__(self, chunks: Iterable[bytes], fail: Exception | None = None) -> None:
        self._chunks = list(chunks)
        self._fail = fail

    async def __aiter__(self):  # type: ignore[override]
        for c in self._chunks:
            yield c
        if self._fail is not None:
            raise self._fail

    async def aclose(self) -> None:
        return None


def sse(*events: Any, event_names: Iterable[str] | None = None) -> bytes:
    """Encode events as SSE. Dicts become JSON; strings are sent verbatim."""
    names = list(event_names or [])
    out = []
    for i, ev in enumerate(events):
        data = ev if isinstance(ev, str) else json.dumps(ev, ensure_ascii=False)
        head = f"event: {names[i]}\n" if i < len(names) and names[i] else ""
        out.append(f"{head}data: {data}\n\n")
    return "".join(out).encode("utf-8")


def split_bytes(body: bytes, size: int) -> list[bytes]:
    return [body[i : i + size] for i in range(0, len(body), size)]


Handler = Callable[[httpx.Request], httpx.Response]


def make_hub(
    handler: Handler,
    *,
    keys: dict[str, str] | None = None,
    roles: dict[str, list[str]] | None = None,
    clock: Any = None,
    tmp_path: Any = None,
):  # noqa: ANN201
    vault = KeyVault(
        MemoryBackend(
            keys
            if keys is not None
            else {
                "openai": "sk-test-openai-123456",
                "anthropic": "sk-ant-test-123456",
                "google": "AIza-test-123456",
                "groq": "gsk-test-123456",
            }
        )
    )
    hub = build_model_hub(
        config_path=(tmp_path / "kairo.toml") if tmp_path else None,
        vault=vault,
        transport=httpx.MockTransport(handler),
        clock=clock,
        import_env=False,
        ledger=UsageLedger(":memory:"),
    )
    if tmp_path is None:
        hub.config.path = None
    if roles is not None:
        hub.config.roles.update(roles)
    return hub


async def collect(agen) -> list[ChatEvent]:  # noqa: ANN001
    return [ev async for ev in agen]


def user(text: str, **kw: Any) -> list[ChatMessage]:
    return [ChatMessage("system", "be brief"), ChatMessage("user", text, **kw)]


@pytest.fixture
def vclock() -> VirtualClock:
    return VirtualClock()


@pytest.fixture
def fake_hub(vclock: VirtualClock):  # noqa: ANN201
    hub = build_model_hub(fake=True, clock=vclock)
    hub.config = ModelConfig()
    return hub

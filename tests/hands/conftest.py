"""Fixtures: a fresh simulated desktop and a tool router over its providers."""

from __future__ import annotations

from typing import Any

import pytest

from kairo.assistant.contracts import UNDO_ARG, Action, ActionResult
from kairo.hands import build_providers
from kairo.hands.fake import FakeDesktop


class Hands:
    """Routes actions to the provider that owns each tool, like the executor."""

    def __init__(self, desk: FakeDesktop, **kw: Any) -> None:
        self.desk = desk
        self.providers = build_providers(platform="fake", sim=desk, **kw)
        self.routes = {s.name: p for p in self.providers for s in p.specs()}

    async def run(self, tool: str, **args: Any) -> ActionResult:
        return await self.routes[tool].run(Action(tool=tool, args=args))

    async def undo(self, result: ActionResult) -> ActionResult:
        assert result.undo is not None, result
        token = result.undo
        return await self.routes[token.tool].run(
            Action(tool=token.tool, args={UNDO_ARG: token.data})
        )


@pytest.fixture
def desk() -> FakeDesktop:
    return FakeDesktop()


@pytest.fixture
def hands(desk: FakeDesktop) -> Hands:
    return Hands(desk)

"""New tools from an installed repo become usable without restarting Kairo."""

from __future__ import annotations

import sys
import types

import pytest

from kairo.assistant import daemon
from kairo.assistant.contracts import Action, ActionResult, ActionSpec, RiskLevel
from kairo.assistant.daemon import build_kairo
from kairo.assistant.tools import ToolRegistry


class DynamicProvider:
    """Like kairo.extend's ExtensionToolsProvider: specs re-read on each call."""

    def __init__(self) -> None:
        self.names: list[str] = []

    def specs(self):  # type: ignore[no-untyped-def]
        return [ActionSpec(n, "extension tool", RiskLevel.L2) for n in self.names]

    async def run(self, action: Action) -> ActionResult:
        return ActionResult(ok=True, message=f"ran {action.tool}")


def test_refresh_adds_and_drops_tools_for_that_provider_only() -> None:
    reg = ToolRegistry()
    ext, other = DynamicProvider(), DynamicProvider()
    other.names = ["ext.other.run"]
    reg.register(other)
    reg.register(ext)
    ext.names = ["ext.hello.run", "ext.hello.echo"]
    assert sorted(reg.refresh(ext)) == ["ext.hello.echo", "ext.hello.run"]
    assert reg.provider_for("ext.hello.run") is ext
    assert reg.spec_for("ext.hello.echo").risk == RiskLevel.L2
    ext.names = ["ext.hello.run"]  # one tool removed
    reg.refresh(ext)
    assert reg.provider_for("ext.hello.echo") is None
    assert reg.provider_for("ext.other.run") is other  # untouched


@pytest.mark.asyncio
async def test_core_refreshes_extension_tools_on_extend_changed(monkeypatch) -> None:  # type: ignore[no-untyped-def]
    dyn = DynamicProvider()
    mod = types.ModuleType("kairo.extend")
    mod.build_providers = lambda **kw: [dyn]  # type: ignore[attr-defined]
    monkeypatch.setitem(sys.modules, "kairo.extend", mod)
    monkeypatch.setattr(daemon, "_logged_missing", set())
    k = build_kairo(fake=True, config={"ipc": False})
    await k.start()
    try:
        assert k.registry.provider_for("ext.hello.run") is None
        dyn.names = ["ext.hello.run"]  # the repo finished installing
        k.bus.publish("extend.changed", {"capabilities": []})
        await k.bus.drain()
        assert k.registry.provider_for("ext.hello.run") is dyn
    finally:
        await k.stop()

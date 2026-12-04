"""Tool providers for ``models.*`` and ``keys.*`` (see ``TOOL_CATALOG``).

``keys.request`` never handles a key: it publishes ``ui.open_dashboard`` and
``ui.key_request`` so the dashboard opens its secure entry box; the key later
arrives through the UI ``keys.set`` call -> ``Hub.set_key``.
"""

from __future__ import annotations

import asyncio
import logging
import time
from typing import Any, Mapping, Sequence

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    UNDO_ARG,
    Action,
    ActionResult,
    ActionSpec,
    Topic,
    new_id,
)
from kairo.models.aliases import PROVIDER_WORDS, normalize
from kairo.models.catalog import PROVIDERS
from kairo.models.hub import Hub, Publish
from kairo.models.switcher import ModelSwitcher, SwitchResult

logger = logging.getLogger(__name__)

KEY_REQUEST_TOPIC = Topic.KEY_REQUEST.value
TOOLS = (
    "models.switch",
    "models.use_local",
    "models.use_cloud",
    "models.list",
    "keys.request",
    "keys.remove",
)


def provider_from_text(text: str) -> str | None:
    """ "OpenAI", "my claude key", "gemini" -> catalog provider name."""
    drop = {"key", "keys", "api", "my", "the", "a", "an", "for"}
    t = " ".join(w for w in normalize(text).split() if w not in drop)
    if t in PROVIDERS:
        return t
    for word in sorted(PROVIDER_WORDS, key=len, reverse=True):
        if f" {word} " in f" {t} ":
            return PROVIDER_WORDS[word]
    return None


class ModelsProvider:
    """Implements the models and keys tools on top of a :class:`Hub`."""

    def __init__(
        self,
        hub: Hub,
        *,
        switcher: ModelSwitcher | None = None,
        publish: Publish | None = None,
    ) -> None:
        self.hub = hub
        self.switcher = switcher or ModelSwitcher(hub)
        self.publish = publish or hub.publish

    def specs(self) -> Sequence[ActionSpec]:
        return [TOOL_CATALOG[n] for n in TOOLS]

    async def run(self, action: Action) -> ActionResult:
        t0 = time.perf_counter()
        try:
            result = await self._run(action)
        except Exception as exc:  # noqa: BLE001 - tools report, never raise
            logger.warning("%s failed: %s", action.tool, type(exc).__name__)
            result = ActionResult(False, "That didn't work.", error=str(exc)[:200])
        result.elapsed_ms = (time.perf_counter() - t0) * 1000.0
        return result

    async def _run(self, action: Action) -> ActionResult:
        args = action.args
        if UNDO_ARG in args and action.tool.startswith("models."):
            return _result(self.switcher.restore(dict(args[UNDO_ARG])))
        if action.tool == "models.switch":
            target = str(args.get("target", "")).strip()
            if not target:
                return ActionResult(
                    False, "Which model should I switch to?", error="missing target"
                )
            role = str(args.get("role") or "all")
            return _result(await self.switcher.switch(target, role))
        if action.tool == "models.use_local":
            return _result(await self.switcher.use_local())
        if action.tool == "models.use_cloud":
            return _result(await self.switcher.use_cloud())
        if action.tool == "models.list":
            return await self._list()
        if action.tool == "keys.request":
            return await self._request_key(str(args.get("provider", "")))
        if action.tool == "keys.remove":
            return self._remove_key(str(args.get("provider", "")))
        return ActionResult(False, "Unknown models tool.", error=action.tool)

    async def _list(self) -> ActionResult:
        installed = await self.switcher.installed_local()
        providers = {
            name: {
                "label": spec.label,
                "local": spec.local,
                "has_key": self.hub.vault.has(name) if spec.key_name else None,
            }
            for name, spec in PROVIDERS.items()
        }
        roles = self.hub.current()
        summary = ", ".join(f"{r}: {c[0]}" for r, c in roles.items() if c)
        return ActionResult(
            True,
            f"Current models: {summary}.",
            output={
                "roles": roles,
                "providers": providers,
                "installed_local": installed,
            },
        )

    async def _request_key(self, text: str) -> ActionResult:
        if "".join(normalize(text).split()).startswith(("elevenlabs", "11labs")):
            await self._publish(Topic.OPEN_DASHBOARD.value, {})
            await self._publish(
                KEY_REQUEST_TOPIC,
                {
                    "id": new_id("keyreq_"),
                    "provider": "elevenlabs",
                    "label": "ElevenLabs",
                    "replace": self.hub.vault.has("elevenlabs"),
                },
            )
            return ActionResult(
                True,
                "I've opened a secure box on the dashboard for your ElevenLabs key.",
                output={"provider": "elevenlabs"},
            )
        provider = provider_from_text(text)
        if provider is None:
            return ActionResult(
                False,
                "Which provider's key should I add?",
                error=f"unknown provider {text!r}",
            )
        spec = PROVIDERS[provider]
        if not spec.key_name:
            return ActionResult(False, f"{spec.label} runs locally and needs no key.")
        request_id = new_id("keyreq_")
        await self._publish(Topic.OPEN_DASHBOARD.value, {})
        await self._publish(
            KEY_REQUEST_TOPIC,
            {
                "id": request_id,
                "provider": provider,
                "label": spec.label,
                "replace": self.hub.vault.has(provider),
            },
        )
        return ActionResult(
            True,
            f"I've opened a secure box on the dashboard for your {spec.label} key.",
            output={"provider": provider, "request_id": request_id},
        )

    def _remove_key(self, text: str) -> ActionResult:
        provider = provider_from_text(text)
        if provider is None:
            return ActionResult(
                False,
                "Which provider's key should I remove?",
                error=f"unknown provider {text!r}",
            )
        label = PROVIDERS[provider].label
        if not self.hub.remove_key(provider):
            return ActionResult(True, f"There was no {label} key stored.")
        return ActionResult(True, f"Removed the {label} key.")

    async def _publish(self, topic: str, payload: Mapping[str, Any]) -> None:
        if self.publish is None:
            return
        out = self.publish(topic, payload)
        if asyncio.iscoroutine(out):
            await out


def _result(res: SwitchResult) -> ActionResult:
    output: dict[str, Any] = {"roles": res.roles}
    if res.needs_key:
        output["needs_key"] = res.needs_key
    return ActionResult(
        res.ok,
        res.message,
        output=output,
        undo=res.undo,
        error="" if res.ok else res.message,
    )


__all__ = ["KEY_REQUEST_TOPIC", "ModelsProvider", "TOOLS", "provider_from_text"]

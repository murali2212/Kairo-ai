"""Switch models by voice/text: "switch to local", "use Claude for hard tasks",
"go back to cloud", "gpt-4o", "ollama:qwen3:8b".

The switcher resolves a phrase with :func:`kairo.models.aliases.parse_target`,
checks the provider has a key (otherwise it refuses with a helpful message and
changes nothing), applies the new chains to the hub, persists them to
``kairo.toml``, and returns an undo token holding the previous chains.
"""

from __future__ import annotations

import logging
import re
from dataclasses import dataclass, field
from typing import Any, Awaitable, Callable, Mapping, Sequence

from kairo.assistant.contracts import UndoToken
from kairo.models.aliases import Target, parse_target
from kairo.models.catalog import (
    CHAT_ROLES,
    DEFAULT_ROLES,
    PROVIDERS,
    default_model_for,
    parse_ref,
)
from kairo.models.errors import ModelError

logger = logging.getLogger(__name__)

LocalInventory = Callable[[], Awaitable[list[str]]]

_EMBED = re.compile(r"embed|bge|nomic|minilm|e5-|mxbai|snowflake-arctic-embed")
_VISION = re.compile(r"vl\b|vl[:\-]|vision|llava|gemma3|minicpm-v|moondream|qwen2\.5vl")
_CODER = re.compile(r"coder|code")
_SIZE = re.compile(r"(\d+(?:\.\d+)?)b\b")
_ROLE_TEXT = {
    "all": "everything",
    "fast": "quick tasks",
    "smart": "hard tasks",
    "code": "coding",
    "vision": "vision",
}


@dataclass(slots=True)
class SwitchResult:
    ok: bool
    message: str
    roles: dict[str, list[str]] = field(default_factory=dict)  # new chains
    undo: UndoToken | None = None
    needs_key: str = ""  # provider whose key is missing


def _size(model: str) -> float:
    m = _SIZE.search(model.lower())
    return float(m.group(1)) if m else 7.0


def pick_local(installed: Sequence[str], role: str, family: str = "") -> str | None:
    """Best installed local ``provider:model`` for a role (None if none fits)."""
    pool = [r for r in installed if not _EMBED.search(r.lower())]
    if family:
        pool = [r for r in pool if parse_ref(r).model.lower().startswith(family)]
    if not pool:
        return None
    vision = [r for r in pool if _VISION.search(r.lower())]
    text = [r for r in pool if r not in vision] or pool
    if role == "vision":
        return max(vision, key=_size) if vision else None
    if role == "code":
        coders = [r for r in text if _CODER.search(r.lower())]
        return max(coders or text, key=_size)
    if role == "fast":
        small = [r for r in text if _size(r) <= 9.0]
        return max(small, key=_size) if small else min(text, key=_size)
    return max(text, key=_size)


class ModelSwitcher:
    def __init__(self, hub: Any, *, local_models: LocalInventory | None = None) -> None:
        self.hub = hub
        self._local_models = local_models

    async def installed_local(self) -> list[str]:
        """Installed local models as ``provider:model`` (Ollama inventory)."""
        try:
            if self._local_models is not None:
                return list(await self._local_models())
            return [f"ollama:{m}" for m in await self.hub.list_models("ollama")]
        except (ModelError, OSError, ValueError) as exc:
            logger.info("local model inventory unavailable: %s", exc)
            return []

    # ----------------------------------------------------------- public API
    async def switch(self, target: str, role: str = "all") -> SwitchResult:
        t = parse_target(target, role)
        if t.kind == "local":
            return await self.use_local(provider=t.local_provider)
        if t.kind == "cloud":
            return await self.use_cloud()
        if t.kind == "unknown":
            return SwitchResult(
                False,
                f"I don't know a model called '{t.text}'. Try a name like Claude, "
                "GPT, Gemini, Llama, or 'provider:model'.",
            )
        wants_local = bool(t.family) or t.provider == "ollama"
        installed = await self.installed_local() if wants_local else []
        return self._apply_model(t, installed)

    async def use_local(self, *, provider: str = "") -> SwitchResult:
        installed = await self.installed_local()
        if provider:
            installed = [r for r in installed if r.startswith(f"{provider}:")]
        if not installed:
            return SwitchResult(
                False,
                "No local models are installed yet. Run 'kairo local recommend' and "
                "'kairo local install' (or 'ollama pull qwen3:8b'), then try again.",
            )
        before = self._chat_chains()
        new: dict[str, list[str]] = {}
        for role in CHAT_ROLES:
            primary = pick_local(installed, role)
            backup = pick_local(installed, "fast")
            chain = [r for r in (primary, backup) if r]
            new[role] = list(dict.fromkeys(chain))
        cloud_before = dict(self.hub.config.cloud_roles)
        if any(not self._is_local(r) for c in before.values() for r in c):
            self.hub.config.cloud_roles = before
        self.hub.set_chains(new)
        note = "" if new["vision"] else " No local vision model is installed."
        return SwitchResult(
            True,
            f"Switched to local models: {self._short(new['fast'])} for quick tasks, "
            f"{self._short(new['smart'])} for hard tasks.{note}",
            new,
            self._undo("models.use_local", before, cloud_before, "local models"),
        )

    async def use_cloud(self) -> SwitchResult:
        before = self._chat_chains()
        saved = {r: c for r, c in self.hub.config.cloud_roles.items() if c}
        source = saved or {r: DEFAULT_ROLES[r] for r in CHAT_ROLES}
        new = {r: [x for x in source.get(r, []) if self._usable(x)] for r in CHAT_ROLES}
        if not any(not self._is_local(x) for c in new.values() for x in c):
            return SwitchResult(
                False,
                "No cloud API keys are set up yet. Say 'add my OpenAI key' (or "
                "Anthropic, Google, Groq...) and I'll open the secure key box.",
            )
        new = {r: c for r, c in new.items() if c}
        self.hub.set_chains(new)
        cloud_before = dict(self.hub.config.cloud_roles)
        return SwitchResult(
            True,
            f"Back on cloud models: {self._short(new.get('fast', []))} for quick "
            f"tasks, {self._short(new.get('smart', []))} for hard tasks.",
            self._chat_chains(),
            self._undo("models.use_cloud", before, cloud_before, "cloud models"),
        )

    def restore(self, data: Mapping[str, Any]) -> SwitchResult:
        """Undo: put back the chains (and cloud snapshot) from an undo token."""
        roles = {
            str(k): [str(x) for x in v] for k, v in dict(data.get("roles", {})).items()
        }
        if "cloud_roles" in data:
            self.hub.config.cloud_roles = {
                str(k): list(v) for k, v in dict(data["cloud_roles"]).items()
            }
        self.hub.set_chains(roles)
        return SwitchResult(True, "Restored the previous models.", self._chat_chains())

    # ------------------------------------------------------------ internals
    def _apply_model(self, t: Target, installed: list[str]) -> SwitchResult:
        roles = list(CHAT_ROLES) if t.role == "all" else [t.role]
        local_pick = None
        if t.family:
            local_pick = {r: pick_local(installed, r, t.family) for r in roles}
            if not any(local_pick.values()):
                local_pick = None
        if t.provider == "ollama" and t.model and f"ollama:{t.model}" not in installed:
            if installed:
                return SwitchResult(
                    False,
                    f"{t.model} is not installed in Ollama. Run 'ollama pull "
                    f"{t.model}' first.",
                )
        refs: dict[str, str] = {}
        if local_pick:
            refs = {r: ref for r, ref in local_pick.items() if ref}
        else:
            if not t.provider:
                return SwitchResult(
                    False, f"No local {t.family} model is installed. Pull one first."
                )
            spec = self.hub.provider(t.provider)
            if spec is None:
                return SwitchResult(False, f"Unknown provider '{t.provider}'.")
            if spec.needs_key and not self.hub.vault.has(spec.name):
                return SwitchResult(
                    False,
                    f"I don't have a {spec.label} API key yet. Say 'add my "
                    f"{spec.label} key' and I'll open the secure key box.",
                    needs_key=spec.name,
                )
            for role in roles:
                model = t.model or default_model_for(t.provider, role)
                if not model:
                    model = self._model_in_chains(t.provider)
                if not model:
                    return SwitchResult(
                        False,
                        f"Tell me which {spec.label} model to use, e.g. "
                        f"'{spec.name}:<model name>'.",
                    )
                if role == "vision" and not spec.supports_vision(model):
                    continue
                refs[role] = f"{t.provider}:{model}"
        if not refs:
            return SwitchResult(False, "That model can't handle images.")
        before = self._chat_chains()
        new = {
            r: list(dict.fromkeys([ref, *before.get(r, [])])) for r, ref in refs.items()
        }
        self.hub.set_chains(new)
        first = next(iter(refs.values()))
        label = self._short([first])
        scope = _ROLE_TEXT[t.role]
        return SwitchResult(
            True,
            f"Now using {label} for {scope}.",
            new,
            self._undo(
                "models.switch",
                before,
                dict(self.hub.config.cloud_roles),
                f"{label} for {scope}",
            ),
        )

    def _chat_chains(self) -> dict[str, list[str]]:
        cur = self.hub.current()
        return {r: list(cur.get(r, [])) for r in CHAT_ROLES}

    def _model_in_chains(self, provider: str) -> str | None:
        for chain in self.hub.current().values():
            for ref in chain:
                if ref.startswith(f"{provider}:"):
                    return parse_ref(ref).model
        return None

    def _is_local(self, ref: str) -> bool:
        try:
            spec = PROVIDERS.get(parse_ref(ref).provider)
        except ValueError:
            return False
        return spec is None or spec.local

    def _usable(self, ref: str) -> bool:
        try:
            spec = self.hub.provider(parse_ref(ref).provider)
        except ValueError:
            return False
        return spec is not None and (
            not spec.needs_key or self.hub.vault.has(spec.name)
        )

    @staticmethod
    def _short(chain: Sequence[str]) -> str:
        return chain[0] if chain else "nothing"

    @staticmethod
    def _undo(
        tool: str,
        before: dict[str, list[str]],
        cloud_before: dict[str, list[str]],
        what: str,
    ) -> UndoToken:
        return UndoToken(
            tool=tool,
            data={"roles": before, "cloud_roles": cloud_before},
            description=f"switch back from {what}",
        )


__all__ = ["ModelSwitcher", "SwitchResult", "pick_local"]

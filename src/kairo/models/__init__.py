"""Kairo model layer: any API key, any local model (spec 6.4, 6.14).

Public entry points (imports stay lazy so ``import kairo.models`` is cheap):

* :func:`build_model_hub` -> :class:`kairo.models.hub.Hub` (``ModelHub``)
* :func:`build_providers` -> ``ToolProvider`` for ``models.*`` / ``keys.*``
* :func:`set_key` -> store a key from the dashboard's secure entry box
* :func:`tools_from_catalog` -> LLM function definitions for canonical tools
"""

from __future__ import annotations

import logging
from pathlib import Path
from typing import TYPE_CHECKING, Any, Sequence

if TYPE_CHECKING:
    import httpx

    from kairo.models.accounting import UsageLedger
    from kairo.models.clock import Clock
    from kairo.models.hub import Hub, Publish
    from kairo.models.vault import KeyVault

logger = logging.getLogger(__name__)

_active_hub: "Hub | None" = None


def build_model_hub(
    *,
    config_path: str | Path | None = None,
    vault: "KeyVault | None" = None,
    transport: "httpx.AsyncBaseTransport | None" = None,
    fake: bool = False,
    publish: "Publish | None" = None,
    clock: "Clock | None" = None,
    ledger: "UsageLedger | None" = None,
    import_env: bool = True,
) -> "Hub":
    """Build the model hub.

    ``fake=True``: scripted :class:`~kairo.models.fake.FakeModel` backend
    (``hub.fake``), in-memory vault pre-filled with dummy keys, in-memory
    usage ledger, no network, and config persisted only if ``config_path``
    is given. Otherwise: chains from ``kairo.toml`` (``[models]``), keys from
    the OS keychain (env vars imported once), HTTP via pooled ``httpx`` clients
    (``transport`` is the test seam), usage in ``model_usage.sqlite`` next to
    the config file.
    """
    global _active_hub
    from kairo.models.accounting import UsageLedger
    from kairo.models.catalog import PROVIDERS
    from kairo.models.clock import Clock
    from kairo.models.config import ModelConfig, default_config_path
    from kairo.models.hub import Hub
    from kairo.models.vault import KeyVault, MemoryBackend

    clock = clock or Clock()
    if fake:
        from kairo.models.fake import FakeBackend, FakeModel

        config = ModelConfig.load(config_path) if config_path else ModelConfig()
        if vault is None:
            dummy = {n: f"fake-key-{n}" for n, p in PROVIDERS.items() if p.needs_key}
            vault = KeyVault(MemoryBackend(dummy))
        model = FakeModel(clock)
        hub = Hub(
            config=config,
            vault=vault,
            backend=FakeBackend(model),
            ledger=ledger or UsageLedger(":memory:"),
            clock=clock,
            publish=publish,
            fake=model,
        )
    else:
        from kairo.models.transport import ClientPool, HttpBackend

        path = Path(config_path) if config_path else default_config_path()
        config = ModelConfig.load(path)
        if vault is None:
            vault = KeyVault.default()
            if import_env:
                vault.import_env()
        pool = ClientPool(transport)
        hub = Hub(
            config=config,
            vault=vault,
            backend=HttpBackend(pool),
            ledger=ledger or UsageLedger(path.parent / "model_usage.sqlite"),
            clock=clock,
            pool=pool,
            publish=publish,
        )
    _active_hub = hub
    return hub


def build_providers(
    *,
    hub: Any = None,
    publish: "Publish | None" = None,
    fake: bool = False,
    config_path: str | Path | None = None,
) -> list[Any]:
    """``ToolProvider`` list for models.* and keys.* tools.

    Uses *hub* when it is a Kairo model hub (the daemon passes the one it
    built); otherwise builds one.
    """
    from kairo.models.hub import Hub
    from kairo.models.providers import ModelsProvider

    if not isinstance(hub, Hub):
        hub = _active_hub if isinstance(_active_hub, Hub) else None
    if hub is None:
        hub = build_model_hub(fake=fake, publish=publish, config_path=config_path)
    if publish is not None and hub.publish is None:
        hub.publish = publish
    return [ModelsProvider(hub, publish=publish)]


async def set_key(provider: str, key: str) -> dict[str, Any]:
    """Validate and store a key from the dashboard (UI ``keys.set``).

    Delegates to the active hub when one was built in this process; otherwise
    validates with a short-lived client and stores in the OS keychain. Raises
    ``ValueError`` when the provider rejects the key. Never logs the key.
    """
    if _active_hub is not None:
        return await _active_hub.set_key(provider, key)
    from kairo.models.accounting import UsageLedger
    from kairo.models.config import ModelConfig
    from kairo.models.hub import Hub
    from kairo.models.transport import ClientPool, HttpBackend
    from kairo.models.vault import KeyVault

    pool = ClientPool()
    hub = Hub(
        config=ModelConfig(),
        vault=KeyVault.default(),
        backend=HttpBackend(pool),
        ledger=UsageLedger(":memory:"),
        pool=pool,
    )
    try:
        return await hub.set_key(provider, key)
    finally:
        await hub.aclose()


def tools_from_catalog(names: Sequence[str] | None = None) -> list[dict[str, Any]]:
    from kairo.models.tools import tools_from_catalog as _impl

    return _impl(names)


__all__ = ["build_model_hub", "build_providers", "set_key", "tools_from_catalog"]

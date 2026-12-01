"""Kairo self-extension: "install this repo and use it" (spec section 6.14).

Entry points
------------
``build_providers(...)``
    The ``extend.*`` ToolProvider plus the provider for tools that installed
    extensions add (``ext.<name>.run`` command wrappers and
    ``ext.<name>.<mcp tool>``). Both kinds of ``ext.*`` tools are always L2.
``list_capabilities(root=None)``
    What every installed extension lets Kairo do (MCP tool names and schemas,
    skill names, commands, Kairo tool names). The brain adds these to its tool
    list; ``ExtensionToolsProvider.specs()`` gives the matching ActionSpecs.

Flow: ``extend.inspect_repo`` (L0) fetches a snapshot without running any of
its code and returns a ``RepoReport`` and an ``InstallPlan`` with a spoken
explanation. ``extend.install_repo`` (L2, confirmed by Guardian) executes that
plan into ``<data dir>/extensions/<name>/`` and registers MCP servers in the
platform MCP config and skills in the platform skills folder. After an install
or removal the provider publishes ``extend.changed`` with the capabilities.
"""

from __future__ import annotations

from pathlib import Path
from typing import TYPE_CHECKING, Any

if TYPE_CHECKING:
    from kairo.assistant.contracts import ToolProvider
    from kairo.extend.github import HttpClient
    from kairo.extend.planner import PlanOptions
    from kairo.extend.runner import CommandRunner
    from kairo.extend.types import ExtensionCapabilities


def _root(root: Path | str | None) -> Path:
    if root is not None:
        return Path(root)
    from kairo.core.paths import get_data_dir

    return get_data_dir()


def build_providers(
    *,
    root: Path | str | None = None,
    runner: CommandRunner | None = None,
    fake: bool = False,
    publish: Any = None,
    http: HttpClient | None = None,
    plan_options: PlanOptions | None = None,
    allow_file_urls: bool = False,
    lock_timeout: float = 600.0,
) -> list[ToolProvider]:
    """Build the extend providers.

    ``allow_file_urls`` accepts ``file://`` repositories and exists for tests
    only. ``http=None`` uses anonymous GitHub API calls (metadata and the
    tarball fallback) in production.
    """
    if fake:
        from kairo.extend.fake import FakeExtendProvider

        return [FakeExtendProvider()]
    from kairo.extend.fetch import SourceFetcher
    from kairo.extend.github import HttpxClient
    from kairo.extend.inspector import Inspector
    from kairo.extend.installer import Installer
    from kairo.extend.provider import ExtendProvider, ExtensionToolsProvider
    from kairo.extend.runner import SubprocessRunner
    from kairo.extend.store import ExtendPaths

    paths = ExtendPaths(_root(root))
    run = runner if runner is not None else SubprocessRunner()
    fetcher = SourceFetcher(
        paths.cache,
        run,
        allow_file_urls=allow_file_urls,
        http=http if http is not None else HttpxClient(),
    )
    inspector = Inspector(
        paths, fetcher, plan_options=plan_options, allow_file_urls=allow_file_urls
    )
    installer = Installer(paths, inspector, fetcher, run, lock_timeout=lock_timeout)
    return [
        ExtendProvider(installer, publish=publish),
        ExtensionToolsProvider(paths, run),
    ]


def list_capabilities(root: Path | str | None = None) -> list[ExtensionCapabilities]:
    """Capabilities of every installed extension (reads ``extension.json`` files)."""
    from kairo.extend.provider import capabilities_from_records
    from kairo.extend.store import ExtendPaths

    return capabilities_from_records(ExtendPaths(_root(root)))


__all__ = ["build_providers", "list_capabilities"]

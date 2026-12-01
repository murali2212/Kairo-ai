"""Deterministic, side-effect-free ``extend.*`` provider for tests (``fake=True``).

URLs are validated with the real parser. Nothing is downloaded, written or
run: installs live in memory and report one fake command per extension.
"""

from __future__ import annotations

import hashlib
from typing import Any, Sequence

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    UNDO_ARG,
    Action,
    ActionResult,
    ActionSpec,
    UndoToken,
)
from kairo.extend.provider import EXTEND_TOOLS
from kairo.extend.types import ExtensionCapabilities
from kairo.extend.urls import RepoUrlError, parse_repo_url, slugify


class FakeExtendProvider:
    def __init__(self) -> None:
        self.installed: dict[str, dict[str, Any]] = {}

    def specs(self) -> Sequence[ActionSpec]:
        return [TOOL_CATALOG[n] for n in EXTEND_TOOLS]

    def list_capabilities(self) -> list[ExtensionCapabilities]:
        return [
            ExtensionCapabilities.from_dict(r["capabilities"])
            for r in self.installed.values()
        ]

    async def run(self, action: Action) -> ActionResult:
        args = dict(action.args)
        try:
            if action.tool == "extend.inspect_repo":
                ref = parse_repo_url(str(args.get("url", "")))
                name = ref.default_name()
                return ActionResult(
                    True,
                    f"{name} is a repository from {ref.host}. (fake inspection)",
                    output={"report": {"name": name, "url": ref.web_url}, "plan": {}},
                )
            if action.tool == "extend.install_repo":
                if UNDO_ARG in args:
                    self.installed.pop(args[UNDO_ARG]["name"], None)
                    return ActionResult(True, "Uninstalled.")
                ref = parse_repo_url(str(args.get("url", "")))
                name = ref.default_name()
                commit = hashlib.sha1(ref.canonical.encode()).hexdigest()
                caps = ExtensionCapabilities(
                    name=name, commands=[name], tools=[f"ext.{name}.run"]
                )
                self.installed[name] = {
                    "name": name,
                    "url": ref.web_url,
                    "commit": commit,
                    "capabilities": caps.to_dict(),
                }
                return ActionResult(
                    True,
                    f"Done. {name} is installed. I can now use the command {name}.",
                    output={"name": name, "capabilities": caps.to_dict()},
                    undo=UndoToken(
                        "extend.install_repo", {"name": name, "previous": None}
                    ),
                )
            if action.tool == "extend.list":
                names = sorted(self.installed)
                msg = (
                    f"You have {len(names)} extension(s): {', '.join(names)}."
                    if names
                    else "You have no extensions installed."
                )
                return ActionResult(
                    True, msg, output={"extensions": list(self.installed.values())}
                )
            if action.tool == "extend.remove":
                if UNDO_ARG in args:
                    rec = args[UNDO_ARG]["record"]
                    self.installed[rec["name"]] = rec
                    return ActionResult(True, f"Reinstalled {rec['name']}.")
                name = slugify(str(args.get("name", "")))
                rec = self.installed.pop(name, None)
                if rec is None:
                    return ActionResult(
                        False,
                        f"No extension called {name} is installed.",
                        error="not installed",
                    )
                return ActionResult(
                    True,
                    f"Removed {name}.",
                    undo=UndoToken("extend.remove", {"record": rec}),
                )
        except RepoUrlError as exc:
            return ActionResult(
                False, f"That link doesn't work: {exc}.", error=str(exc)
            )
        return ActionResult(
            False, "I can't do that.", error=f"unknown tool {action.tool}"
        )


__all__ = ["FakeExtendProvider"]

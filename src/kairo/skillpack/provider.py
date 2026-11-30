"""``skills.list`` / ``skills.use`` tool provider backed by a :class:`SkillPack`."""

from __future__ import annotations

import asyncio
import difflib
import time
from collections.abc import Sequence
from typing import Any

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    UNDO_ARG,
    Action,
    ActionResult,
    ActionSpec,
)
from kairo.skillpack.pack import SkillEntry, SkillPack

TOOLS = ("skills.list", "skills.use")


def _summary(entry: SkillEntry) -> dict[str, Any]:
    return {
        "name": entry.name,
        "description": entry.description,
        "source": entry.source,
        "bundled": entry.bundled,
    }


class SkillsProvider:
    """Read-only (L0) tools that expose the skill pack to the brain.

    * ``skills.list``: every skill (name, description, source). With an
      optional ``query`` argument, only the best matches, ranked.
    * ``skills.use``: one skill's full instructions plus the absolute folder
      and the relative paths of its scripts, references and assets.
    """

    def __init__(self, pack: SkillPack) -> None:
        self._pack = pack

    @property
    def pack(self) -> SkillPack:
        return self._pack

    def specs(self) -> Sequence[ActionSpec]:
        return [TOOL_CATALOG[name] for name in TOOLS]

    async def run(self, action: Action) -> ActionResult:
        started = time.perf_counter()
        if action.tool not in TOOLS:
            result = ActionResult(ok=False, error=f"unsupported tool: {action.tool}")
        elif UNDO_ARG in action.args:
            result = ActionResult(
                ok=False, error=f"{action.tool} is read-only; there is nothing to undo"
            )
        elif action.tool == "skills.list":
            result = self._list(action.args)
        else:
            result = await asyncio.to_thread(self._use, action.args)
        result.elapsed_ms = (time.perf_counter() - started) * 1000.0
        return result

    def _list(self, args: dict[str, Any]) -> ActionResult:
        query = str(args.get("query", "") or "").strip()
        if query:
            top_k = int(args.get("top_k", 5) or 5)
            matches = self._pack.match(query, top_k=top_k)
            items = [
                {**_summary(self._pack.entries[m.name]), "score": m.score}
                for m in matches
            ]
            return ActionResult(
                ok=True,
                message=f"{len(items)} matching skills.",
                output={"skills": items, "query": query},
            )
        items = [_summary(self._pack.entries[n]) for n in self._pack.names()]
        return ActionResult(
            ok=True, message=f"{len(items)} skills available.", output={"skills": items}
        )

    def _use(self, args: dict[str, Any]) -> ActionResult:
        name = str(args.get("name", "") or "").strip()
        if not name:
            return ActionResult(ok=False, error="skills.use needs a skill 'name'")
        entry = self._pack.get(name)
        if entry is None:
            close = difflib.get_close_matches(name, self._pack.names(), n=3, cutoff=0.5)
            hint = f" Did you mean: {', '.join(close)}?" if close else ""
            return ActionResult(
                ok=False,
                error=f"No skill named '{name}'.{hint}",
                output={"suggestions": close},
            )
        return ActionResult(
            ok=True,
            message=f"Loaded the {entry.name} skill.",
            output={
                **_summary(entry),
                "instructions": entry.body,
                "root": str(entry.path),
                "resources": entry.resources(),
                "allowed_tools": list(entry.allowed_tools),
                "license": entry.license,
            },
        )


__all__ = ["SkillsProvider", "TOOLS"]

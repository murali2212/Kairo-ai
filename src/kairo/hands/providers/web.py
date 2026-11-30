"""``web.*``: open a link or site in the default browser; web search."""

from __future__ import annotations

import asyncio
from typing import Any

from kairo.assistant.contracts import ActionResult
from kairo.hands.api import ErrorCode, HandsError
from kairo.hands.providers.base import Provider, arg_number, arg_str, bad, ok, tool
from kairo.hands.urls import SearchResult, normalize_web_target, parse_search_results


async def platform_web_search(query: str, limit: int) -> list[SearchResult]:
    """Search with the platform ``web_search`` tool (You.com/Tavily/DDG...)."""
    try:
        from kairo.tools.web_search import WebSearchTool
    except ImportError as exc:  # pragma: no cover - part of the platform
        raise HandsError(ErrorCode.UNAVAILABLE, "Web search isn't set up.") from exc

    def run() -> Any:
        return WebSearchTool(max_results=limit).execute(query=query, max_results=limit)

    result = await asyncio.to_thread(run)
    if not result.success:
        raise HandsError(
            ErrorCode.UNAVAILABLE,
            "Web search isn't available right now.",
            detail=str(result.content)[:200],
        )
    return parse_search_results(str(result.content), limit)


class WebProvider(Provider):
    group = "web"

    @tool("web.open")
    async def open(self, args: dict[str, Any]) -> ActionResult:
        raw = arg_str(args, "url")
        try:
            url = normalize_web_target(raw)
        except ValueError as exc:
            raise bad(f"I can't open that: {exc}.") from None
        await self.ctx.call(self.ctx.backend.launcher.open_uri, url)
        host = url.split("://", 1)[1].split("/", 1)[0]
        return ok(f"Opening {host}.", output={"url": url})

    @tool("web.search")
    async def search(self, args: dict[str, Any]) -> ActionResult:
        query = arg_str(args, "query")
        if len(query) > 500:
            raise bad("That search is too long.")
        limit = int(arg_number(args, "limit", lo=1, hi=20) or 5)
        try:
            results = await self.ctx.search(query, limit)
        except HandsError:
            raise
        except Exception as exc:
            raise HandsError(
                ErrorCode.UNAVAILABLE,
                "Web search isn't available right now.",
                detail=repr(exc)[:200],
            ) from exc
        rows = [r.to_dict() for r in results[:limit]]
        if not rows:
            return ok(f"I found nothing for {query}.", output=[])
        return ok(f"Top result: {rows[0]['title']}.", output=rows)


__all__ = ["WebProvider", "platform_web_search"]

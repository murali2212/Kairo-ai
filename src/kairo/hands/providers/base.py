"""Shared provider machinery: context, dispatch, undo routing and arg parsing.

Each provider owns one tool group (``apps``, ``windows``...). Handlers are
methods decorated with :func:`tool`; reversals with :func:`undoer`. ``run``
routes ``Action(args={UNDO_ARG: data})`` to the undoer, converts
:class:`HandsError` into a failed :class:`ActionResult` and stamps
``elapsed_ms``.
"""

from __future__ import annotations

import logging
import re
import time
from dataclasses import dataclass, field
from datetime import datetime
from typing import Any, Awaitable, Callable, ClassVar, Mapping, Optional, Sequence

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    UNDO_ARG,
    Action,
    ActionResult,
    ActionSpec,
    UndoToken,
)
from kairo.hands.api import ErrorCode, HandsBackend, HandsError
from kairo.hands.appindex import CachedAppIndex
from kairo.hands.urls import SearchResult

logger = logging.getLogger(__name__)

SearchFn = Callable[[str, int], Awaitable[list[SearchResult]]]
Handler = Callable[[Any, dict[str, Any]], Awaitable[ActionResult]]


@dataclass(slots=True)
class HandsContext:
    """Everything providers share."""

    backend: HandsBackend
    apps: CachedAppIndex
    search: SearchFn
    state_dir: str  # where undo backups live (in the backend's file system)
    clock: Callable[[], float] = time.time
    now: Callable[[], datetime] = datetime.now
    extras: dict[str, Any] = field(default_factory=dict)

    async def call(self, fn: Callable[..., Any], *args: Any, **kwargs: Any) -> Any:
        return await self.backend.call(fn, *args, **kwargs)


def tool(name: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        fn._hands_tool = name  # type: ignore[attr-defined]
        return fn

    return deco


def undoer(name: str) -> Callable[[Handler], Handler]:
    def deco(fn: Handler) -> Handler:
        fn._hands_undo = name  # type: ignore[attr-defined]
        return fn

    return deco


def ok(
    message: str,
    *,
    output: Any = None,
    undo: Optional[UndoToken] = None,
    verified: Optional[bool] = None,
) -> ActionResult:
    return ActionResult(
        ok=True, message=message, output=output, undo=undo, verified=verified
    )


def fail(code: ErrorCode, message: str, *, output: Any = None) -> ActionResult:
    return ActionResult(ok=False, message=message, error=code.value, output=output)


class Provider:
    """Base ``ToolProvider`` for one Hands tool group."""

    group: ClassVar[str] = ""

    def __init__(self, ctx: HandsContext) -> None:
        self.ctx = ctx
        self._tools: dict[str, Handler] = {}
        self._undoers: dict[str, Handler] = {}
        for attr in dir(type(self)):
            fn = getattr(type(self), attr)
            if name := getattr(fn, "_hands_tool", None):
                self._tools[name] = fn
            if name := getattr(fn, "_hands_undo", None):
                self._undoers[name] = fn
        unknown = [t for t in self._tools if t not in TOOL_CATALOG]
        if unknown:
            raise RuntimeError(f"tools missing from TOOL_CATALOG: {unknown}")

    @property
    def tool_names(self) -> tuple[str, ...]:
        return tuple(sorted(self._tools))

    @property
    def undoable_tools(self) -> tuple[str, ...]:
        return tuple(sorted(self._undoers))

    def specs(self) -> Sequence[ActionSpec]:
        return [TOOL_CATALOG[name] for name in self.tool_names]

    async def run(self, action: Action) -> ActionResult:
        start = time.perf_counter()
        args = dict(action.args or {})
        try:
            if UNDO_ARG in args:
                undo = self._undoers.get(action.tool)
                if undo is None:
                    raise HandsError(
                        ErrorCode.BAD_ARGS, f"{action.tool} can't be undone."
                    )
                data = args[UNDO_ARG]
                if not isinstance(data, Mapping):
                    raise HandsError(ErrorCode.BAD_ARGS, "Bad undo data.")
                result = await undo(self, dict(data))
            else:
                handler = self._tools.get(action.tool)
                if handler is None:
                    raise HandsError(
                        ErrorCode.UNKNOWN_TOOL,
                        f"I can't do {action.tool} here.",
                    )
                result = await handler(self, args)
        except HandsError as exc:
            if exc.detail:
                logger.info("%s failed: %s (%s)", action.tool, exc.message, exc.detail)
            result = fail(exc.code, exc.message, output=exc.data or None)
        except Exception:
            logger.exception("%s crashed", action.tool)
            verb = action.tool.split(".", 1)[-1].replace("_", " ")
            result = fail(ErrorCode.INTERNAL, f"Something went wrong ({verb}).")
        result.elapsed_ms = (time.perf_counter() - start) * 1000.0
        return result

    def token(
        self, tool_name: str, data: dict[str, Any], description: str
    ) -> UndoToken:
        return UndoToken(tool=tool_name, data=data, description=description)


# ---------------------------------------------------------------------------
# Argument parsing (lenient: values come from speech grammars and LLMs)
# ---------------------------------------------------------------------------


def bad(message: str) -> HandsError:
    return HandsError(ErrorCode.BAD_ARGS, message)


def arg_str(args: Mapping[str, Any], name: str, *, required: bool = True) -> str:
    value = args.get(name)
    if value is None or (isinstance(value, str) and not value.strip()):
        if required:
            raise bad(f"I need the {name}.")
        return ""
    if not isinstance(value, (str, int, float)) or isinstance(value, bool):
        raise bad(f"{name} must be text.")
    return str(value).strip()


def arg_text(args: Mapping[str, Any], name: str, *, max_len: int) -> str:
    """Free text (kept verbatim, may be empty only if present)."""
    value = args.get(name)
    if not isinstance(value, str):
        raise bad(f"I need the {name} as text.")
    if len(value) > max_len:
        raise bad(f"That {name} is too long ({len(value)} characters).")
    return value


def arg_bool(args: Mapping[str, Any], name: str) -> Optional[bool]:
    value = args.get(name)
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        return value
    if isinstance(value, (int, float)):
        return bool(value)
    text = str(value).strip().lower()
    if text in ("1", "true", "yes", "on", "y", "mute", "muted"):
        return True
    if text in ("0", "false", "no", "off", "n", "unmute", "unmuted"):
        return False
    raise bad(f"{name} must be true or false.")


def arg_number(
    args: Mapping[str, Any],
    name: str,
    *,
    lo: float,
    hi: float,
    signed: bool = False,
) -> Optional[float]:
    """A number like ``50``, ``"50%"``, ``"+10"``; None when absent."""
    value = args.get(name)
    if value is None or value == "":
        return None
    if isinstance(value, bool):
        raise bad(f"{name} must be a number.")
    if isinstance(value, (int, float)):
        num = float(value)
    else:
        m = re.fullmatch(r"\s*([+-]?\d+(?:\.\d+)?)\s*%?\s*", str(value))
        if not m:
            raise bad(f"{name} must be a number, not {value!r}.")
        num = float(m.group(1))
    if num != num or not (lo <= num <= hi):
        raise bad(f"{name} must be between {lo:g} and {hi:g}.")
    if not signed and num < 0:
        raise bad(f"{name} can't be negative.")
    return num


def arg_list(args: Mapping[str, Any], name: str) -> list[Any]:
    value = args.get(name)
    if isinstance(value, (list, tuple)):
        items = list(value)
    elif isinstance(value, str) and value.strip():
        items = [value]
    else:
        raise bad(f"I need a list of {name}.")
    if not items:
        raise bad(f"I need at least one item in {name}.")
    return items


def human_list(items: Sequence[str]) -> str:
    items = list(items)
    if len(items) <= 1:
        return "".join(items)
    return ", ".join(items[:-1]) + " and " + items[-1]


__all__ = [
    "HandsContext",
    "Provider",
    "SearchFn",
    "arg_bool",
    "arg_list",
    "arg_number",
    "arg_str",
    "arg_text",
    "bad",
    "fail",
    "human_list",
    "ok",
    "tool",
    "undoer",
]

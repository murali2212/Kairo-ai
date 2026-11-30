"""``shell.run``, ``notify.toast`` and ``timer.set`` (in-process timers)."""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass
from typing import Any, Awaitable, Callable, Optional

from kairo.assistant.contracts import ActionResult, new_id
from kairo.hands.api import ErrorCode, HandsError, Notifier, ShellResult
from kairo.hands.providers.base import (
    Provider,
    arg_number,
    arg_str,
    bad,
    fail,
    ok,
    tool,
)

logger = logging.getLogger(__name__)

DEFAULT_TIMEOUT_S = 30.0
MAX_TIMEOUT_S = 300.0
OUTPUT_LIMIT = 64 * 1024
MAX_TIMER_S = 7 * 24 * 3600


class ShellProvider(Provider):
    group = "shell"

    @tool("shell.run")
    async def run_command(self, args: dict[str, Any]) -> ActionResult:
        command = arg_str(args, "command")
        if len(command) > 16_000:
            raise bad("That command is too long.")
        timeout = (
            arg_number(args, "timeout", lo=1, hi=MAX_TIMEOUT_S) or DEFAULT_TIMEOUT_S
        )
        cwd: Optional[str] = None
        raw_cwd = arg_str(args, "cwd", required=False)
        if raw_cwd:
            from kairo.hands.paths import resolve_user_path

            fs = self.ctx.backend.fs
            cwd = resolve_user_path(
                raw_cwd,
                home=await self.ctx.call(fs.home),
                known_folders=await self.ctx.call(fs.known_folders),
                flavor=fs.flavor,
            )
            st = await self.ctx.call(fs.stat, cwd)
            if st is None or not st.is_dir:
                raise HandsError(
                    ErrorCode.NOT_FOUND, "That working folder doesn't exist."
                )
        result: ShellResult = await self.ctx.call(
            self.ctx.backend.shell.run,
            command,
            cwd=cwd,
            timeout=timeout,
            limit=OUTPUT_LIMIT,
        )
        output = {
            "exit_code": result.exit_code,
            "stdout": result.stdout,
            "stderr": result.stderr,
            "timed_out": result.timed_out,
            "truncated": result.truncated,
        }
        if result.timed_out:
            return fail(
                ErrorCode.TIMEOUT, f"It timed out after {timeout:g} s.", output=output
            )
        if result.exit_code != 0:
            first = next(
                (ln.strip() for ln in result.stderr.splitlines() if ln.strip()), ""
            )
            msg = f"It failed (exit code {result.exit_code})"
            res = fail(
                ErrorCode.FAILED,
                msg + (f": {first[:160]}" if first else "."),
                output=output,
            )
            res.verified = True
            return res
        lines = [ln for ln in result.stdout.splitlines() if ln.strip()]
        msg = "Done." if not lines else f"Done: {lines[-1].strip()[:160]}"
        return ok(msg, output=output, verified=True)


class NotifyProvider(Provider):
    group = "notify"

    @tool("notify.toast")
    async def toast(self, args: dict[str, Any]) -> ActionResult:
        title = arg_str(args, "title", required=False) or "Kairo"
        body = arg_str(args, "body", required=False)
        if len(title) > 200 or len(body) > 2000:
            raise bad("That notification is too long.")
        await self.ctx.call(self.ctx.backend.notifier.toast, title, body)
        return ok("Notification shown.", output={"title": title, "body": body})


@dataclass(slots=True)
class Timer:
    id: str
    label: str
    seconds: float
    due_at: float  # wall-clock epoch
    task: Optional[asyncio.Task[None]] = None
    fired: bool = False


Sleep = Callable[[float], Awaitable[None]]
FireHook = Callable[[Timer], Awaitable[None] | None]


class TimerService:
    """In-process asyncio timers that fire a toast (and optional hooks)."""

    def __init__(
        self,
        notifier: Notifier,
        call: Callable[..., Awaitable[Any]],
        *,
        sleep: Sleep = asyncio.sleep,
        clock: Callable[[], float] = time.time,
    ) -> None:
        self._notifier = notifier
        self._call = call
        self._sleep = sleep
        self._clock = clock
        self._timers: dict[str, Timer] = {}
        self.hooks: list[FireHook] = []

    def start(self, seconds: float, label: str) -> Timer:
        timer = Timer(new_id("timer_"), label, seconds, self._clock() + seconds)
        timer.task = asyncio.get_running_loop().create_task(self._run(timer))
        self._timers[timer.id] = timer
        return timer

    def cancel(self, timer_id: str) -> bool:
        timer = self._timers.pop(timer_id, None)
        if timer is None or timer.task is None or timer.fired:
            return False
        timer.task.cancel()
        return True

    def active(self) -> list[Timer]:
        return sorted(
            (t for t in self._timers.values() if not t.fired), key=lambda t: t.due_at
        )

    async def _run(self, timer: Timer) -> None:
        await self._sleep(max(0.0, timer.due_at - self._clock()))
        timer.fired = True
        self._timers.pop(timer.id, None)
        title = timer.label or "Timer"
        try:
            await self._call(self._notifier.toast, title, "Time's up.")
        except Exception:
            logger.warning("timer toast failed", exc_info=True)
        for hook in list(self.hooks):
            try:
                out = hook(timer)
                if asyncio.iscoroutine(out):
                    await out
            except Exception:
                logger.warning("timer hook failed", exc_info=True)


def describe_duration(seconds: float) -> str:
    s = int(round(seconds))
    parts = []
    for unit, size in (("hour", 3600), ("minute", 60), ("second", 1)):
        n, s = divmod(s, size)
        if n:
            parts.append(f"{n} {unit}{'s' if n != 1 else ''}")
    return " ".join(parts[:2]) or "0 seconds"


class TimerProvider(Provider):
    group = "timer"

    def __init__(self, ctx: Any, timers: TimerService) -> None:
        super().__init__(ctx)
        self.timers = timers

    @tool("timer.set")
    async def set_timer(self, args: dict[str, Any]) -> ActionResult:
        seconds = arg_number(args, "seconds", lo=1, hi=MAX_TIMER_S)
        if seconds is None:
            raise bad("How long should the timer be?")
        label = arg_str(args, "label", required=False)[:100]
        timer = self.timers.start(seconds, label)
        what = f"{label} timer" if label else "Timer"
        return ok(
            f"{what} set for {describe_duration(seconds)}.",
            output={"id": timer.id, "due_at": timer.due_at, "label": label},
        )


__all__ = [
    "NotifyProvider",
    "ShellProvider",
    "Timer",
    "TimerProvider",
    "TimerService",
    "describe_duration",
]

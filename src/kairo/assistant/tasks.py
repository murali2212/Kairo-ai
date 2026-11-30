"""Task board: background jobs for the AGENT route (spec 6.7).

Each task runs as its own asyncio task with a status of ``queued``,
``running``, ``needs_you`` (waiting on a confirmation), ``done`` or
``failed``. Every change is published as ``tasks.update``. When a task
finishes, a short completion announcement is spoken, so the owner can keep
talking to Kairo while work runs.
"""

from __future__ import annotations

import asyncio
import logging
import time
from dataclasses import dataclass, field
from enum import Enum
from typing import Any, Awaitable, Callable

from kairo.assistant.bus import EventBus
from kairo.assistant.contracts import Topic, new_id
from kairo.assistant.executor import current_confirm_hook

logger = logging.getLogger(__name__)


class TaskStatus(str, Enum):
    QUEUED = "queued"
    RUNNING = "running"
    NEEDS_YOU = "needs_you"
    DONE = "done"
    FAILED = "failed"

    @property
    def finished(self) -> bool:
        return self in (TaskStatus.DONE, TaskStatus.FAILED)


@dataclass(slots=True)
class Task:
    title: str
    id: str = field(default_factory=lambda: new_id("task_"))
    status: TaskStatus = TaskStatus.QUEUED
    detail: str = ""
    result: str = ""
    error: str = ""
    created: float = field(default_factory=time.time)
    updated: float = field(default_factory=time.time)
    steps: list[str] = field(default_factory=list)

    def payload(self) -> dict[str, Any]:
        return {
            "id": self.id,
            "title": self.title,
            "status": self.status.value,
            "detail": self.detail,
        }


TaskBody = Callable[["Task", Callable[[str], None]], Awaitable[str]]
"""``body(task, progress)`` returns the final result text; ``progress(detail)``
publishes a live step."""

Announcer = Callable[[str], Awaitable[None]]


def _summary(text: str, limit: int = 160) -> str:
    text = " ".join(text.split())
    for stop in (". ", "! ", "? "):
        idx = text.find(stop)
        if 0 < idx < limit:
            return text[: idx + 1]
    return text if len(text) <= limit else text[: limit - 1].rstrip() + "…"


class TaskBoard:
    """Runs and tracks background tasks."""

    def __init__(
        self,
        bus: EventBus,
        *,
        announce: Announcer | None = None,
        max_concurrent: int = 3,
        keep_finished: int = 50,
    ) -> None:
        self._bus = bus
        self._announce = announce
        self._slots = asyncio.Semaphore(max_concurrent)
        self._tasks: dict[str, Task] = {}
        self._runners: dict[str, asyncio.Task[None]] = {}
        self._keep_finished = keep_finished
        self.on_change: Callable[[], None] | None = None

    # -- queries -----------------------------------------------------------
    def get(self, task_id: str) -> Task | None:
        return self._tasks.get(task_id)

    def list(self) -> list[dict[str, Any]]:
        return [t.payload() for t in self._tasks.values()]

    @property
    def active_count(self) -> int:
        return sum(1 for t in self._tasks.values() if not t.status.finished)

    # -- lifecycle ---------------------------------------------------------
    def submit(self, title: str, body: TaskBody) -> Task:
        """Queue a task; it starts as soon as a slot is free."""
        task = Task(title=title.strip() or "Task")
        self._tasks[task.id] = task
        self._set(task, TaskStatus.QUEUED, "Waiting to start")
        self._runners[task.id] = asyncio.get_running_loop().create_task(
            self._run(task, body), name=f"kairo-task:{task.id}"
        )
        self._prune()
        return task

    async def _run(self, task: Task, body: TaskBody) -> None:
        def hook(waiting: bool) -> None:
            if waiting:
                self._set(task, TaskStatus.NEEDS_YOU, "Waiting for your confirmation")
            else:
                self._set(task, TaskStatus.RUNNING, "Continuing")

        def progress(detail: str) -> None:
            task.steps.append(detail)
            if task.status == TaskStatus.RUNNING:
                self._set(task, TaskStatus.RUNNING, detail)

        announcement = ""
        try:
            async with self._slots:
                self._set(task, TaskStatus.RUNNING, "Started")
                token = current_confirm_hook.set(hook)
                try:
                    task.result = await body(task, progress)
                finally:
                    current_confirm_hook.reset(token)
            self._set(task, TaskStatus.DONE, _summary(task.result) or "Done")
            announcement = f"{task.title} is done. {_summary(task.result)}".strip()
        except asyncio.CancelledError:
            task.error = "cancelled"
            self._set(task, TaskStatus.FAILED, "Cancelled")
            raise
        except Exception as exc:
            logger.exception("task %s failed", task.id)
            task.error = f"{type(exc).__name__}: {exc}"
            self._set(task, TaskStatus.FAILED, _summary(str(exc)) or "Failed")
            announcement = f"I couldn't finish {task.title}."
        finally:
            self._runners.pop(task.id, None)
        if announcement and self._announce is not None:
            try:
                await self._announce(announcement)
            except Exception:
                logger.exception("task announcement failed")

    def _set(self, task: Task, status: TaskStatus, detail: str) -> None:
        task.status = status
        task.detail = detail
        task.updated = time.time()
        self._bus.publish(Topic.TASK_UPDATE, task.payload())
        if self.on_change is not None:
            self.on_change()

    def cancel(self, task_id: str) -> bool:
        runner = self._runners.get(task_id)
        if runner is None or runner.done():
            return False
        runner.cancel()
        return True

    async def cancel_all(self) -> int:
        runners = [r for r in self._runners.values() if not r.done()]
        for runner in runners:
            runner.cancel()
        if runners:
            await asyncio.gather(*runners, return_exceptions=True)
        return len(runners)

    async def wait(self, task_id: str, timeout: float | None = None) -> Task:
        """Wait for a task to finish (tests / CLI)."""
        runner = self._runners.get(task_id)
        if runner is not None:
            await asyncio.wait_for(
                asyncio.gather(runner, return_exceptions=True), timeout
            )
        return self._tasks[task_id]

    def _prune(self) -> None:
        finished = [t for t in self._tasks.values() if t.status.finished]
        for task in finished[: max(0, len(finished) - self._keep_finished)]:
            self._tasks.pop(task.id, None)


__all__ = ["Task", "TaskBoard", "TaskBody", "TaskStatus"]

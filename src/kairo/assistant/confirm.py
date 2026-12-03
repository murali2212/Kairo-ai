"""Confirmation broker: asks the owner before consequential actions run.

The executor calls :meth:`ConfirmationBroker.request` when Guardian returns
``Decision.CONFIRM``. The broker publishes ``guardian.confirm_request`` (the
orb/overlay shows a confirm card and the turn manager speaks the prompt) and
waits for one of:

* a click: ``confirm.respond`` over IPC -> :meth:`respond_click`;
* a spoken or typed reply interpreted by the turn manager ->
  :meth:`respond_reply`;
* the timeout, cancellation or panic -> not approved.

Owner gate (spec 6.1 "Voice identity", 6.10 "Voice-ID gate"): when
``needs_voice_or_click`` is set, a *spoken* approval only counts if the
speaker was verified as the owner. Clicks and typed replies (which arrive over
the authenticated local IPC channel) always count. A denial is accepted from
anyone, because refusing is always safe.
"""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass, field
from enum import Enum
from typing import Callable

from kairo.assistant.bus import EventBus
from kairo.assistant.contracts import (
    Action,
    Origin,
    PolicyDecision,
    RiskLevel,
    Topic,
    new_id,
)

logger = logging.getLogger(__name__)


class Outcome(str, Enum):
    APPROVED_CLICK = "approved_click"
    APPROVED_VOICE = "approved_voice"
    APPROVED_TEXT = "approved_text"
    DENIED = "denied"
    TIMEOUT = "timeout"
    CANCELLED = "cancelled"

    @property
    def approved(self) -> bool:
        return self.value.startswith("approved")


class ReplyStatus(str, Enum):
    ACCEPTED = "accepted"  # the reply resolved the confirmation
    UNVERIFIED = "unverified"  # spoken yes from an unverified speaker: ignored
    NO_PENDING = "no_pending"


@dataclass(slots=True)
class PendingConfirmation:
    id: str
    action: Action
    decision: PolicyDecision
    prompt: str
    needs_voice_or_click: bool
    future: asyncio.Future[Outcome] = field(repr=False)

    def payload(self) -> dict[str, object]:
        return {
            "id": self.id,
            "prompt": self.prompt,
            "tool": self.action.tool,
            "level": int(self.decision.level),
            "needs_voice_or_click": self.needs_voice_or_click,
        }


def default_prompt(action: Action, decision: PolicyDecision) -> str:
    if decision.prompt:
        return decision.prompt
    target = ""
    for key in ("name", "app", "path", "paths", "url", "provider", "command", "action"):
        if key in action.args:
            value = action.args[key]
            target = ", ".join(map(str, value)) if isinstance(value, list) else value
            break
    what = action.tool.replace(".", " ").replace("_", " ")
    return f"Should I {what}{' ' + str(target) if target else ''}? Say yes or no."


class ConfirmationBroker:
    """Tracks pending confirmations and resolves them from clicks or replies."""

    def __init__(
        self,
        bus: EventBus,
        *,
        timeout_s: float = 30.0,
        on_change: Callable[[bool], None] | None = None,
    ) -> None:
        self._bus = bus
        self.timeout_s = timeout_s
        self._pending: dict[str, PendingConfirmation] = {}
        self._on_change = on_change

    @property
    def pending(self) -> PendingConfirmation | None:
        """The most recent unresolved confirmation, if any."""
        if not self._pending:
            return None
        return next(reversed(self._pending.values()))

    @property
    def pending_count(self) -> int:
        return len(self._pending)

    async def request(
        self,
        action: Action,
        decision: PolicyDecision,
        *,
        timeout_s: float | None = None,
    ) -> Outcome:
        """Ask for confirmation and wait for the answer."""
        loop = asyncio.get_running_loop()
        pending = PendingConfirmation(
            id=new_id("cfm_"),
            action=action,
            decision=decision,
            prompt=default_prompt(action, decision),
            needs_voice_or_click=(
                decision.level >= RiskLevel.L2
                or action.origin == Origin.VOICE
                # the page that injected the request can also play "yes"
                or action.tainted
            ),
            future=loop.create_future(),
        )
        self._pending[pending.id] = pending
        self._notify()
        self._bus.publish(Topic.CONFIRM_REQUEST, pending.payload())
        wait = self.timeout_s if timeout_s is None else timeout_s
        try:
            outcome = await asyncio.wait_for(asyncio.shield(pending.future), wait)
        except asyncio.TimeoutError:
            outcome = Outcome.TIMEOUT
        except asyncio.CancelledError:
            self._resolve(pending, Outcome.CANCELLED, publish=True)
            raise
        self._resolve(pending, outcome, publish=True)
        return outcome

    def _resolve(
        self, pending: PendingConfirmation, outcome: Outcome, *, publish: bool
    ) -> None:
        if not pending.future.done():
            pending.future.set_result(outcome)
        if self._pending.pop(pending.id, None) is None:
            return
        self._notify()
        if publish:
            self._bus.publish(
                Topic.CONFIRM_RESPONSE,
                {
                    "id": pending.id,
                    "tool": pending.action.tool,
                    "approved": outcome.approved,
                    "outcome": outcome.value,
                },
            )

    def respond_click(self, confirm_id: str, approved: bool) -> bool:
        """A click on the confirm card. Returns False for an unknown/expired id."""
        pending = self._pending.get(confirm_id)
        if pending is None:
            return False
        self._resolve(
            pending,
            Outcome.APPROVED_CLICK if approved else Outcome.DENIED,
            publish=True,
        )
        return True

    def respond_reply(
        self,
        approved: bool,
        *,
        origin: Origin,
        speaker_verified: bool,
        confirm_id: str | None = None,
    ) -> ReplyStatus:
        """A spoken/typed yes or no for the pending (or given) confirmation."""
        pending = self._pending.get(confirm_id) if confirm_id else self.pending
        if pending is None:
            return ReplyStatus.NO_PENDING
        if not approved:
            self._resolve(pending, Outcome.DENIED, publish=True)
            return ReplyStatus.ACCEPTED
        if origin == Origin.VOICE:
            if pending.needs_voice_or_click and not speaker_verified:
                logger.info("ignored unverified spoken approval for %s", pending.id)
                return ReplyStatus.UNVERIFIED
            self._resolve(pending, Outcome.APPROVED_VOICE, publish=True)
            return ReplyStatus.ACCEPTED
        if origin == Origin.TEXT:
            self._resolve(pending, Outcome.APPROVED_TEXT, publish=True)
            return ReplyStatus.ACCEPTED
        # Remote / agent / replay / routine replies only count for a request
        # from the same origin that does not need the owner gate.
        if origin == pending.action.origin and not pending.needs_voice_or_click:
            self._resolve(pending, Outcome.APPROVED_TEXT, publish=True)
            return ReplyStatus.ACCEPTED
        return ReplyStatus.UNVERIFIED

    def cancel_all(self) -> int:
        """Resolve every pending confirmation as cancelled (panic / cancel)."""
        items = list(self._pending.values())
        for pending in items:
            self._resolve(pending, Outcome.CANCELLED, publish=True)
        return len(items)

    def _notify(self) -> None:
        if self._on_change is not None:
            try:
                self._on_change(bool(self._pending))
            except Exception:
                logger.exception("confirm on_change hook failed")


__all__ = [
    "ConfirmationBroker",
    "Outcome",
    "PendingConfirmation",
    "ReplyStatus",
    "default_prompt",
]

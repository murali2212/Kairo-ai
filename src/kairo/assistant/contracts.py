"""Shared contracts for the Kairo assistant layer.

Every new Kairo subsystem (voice, reflex, router, hands, guardian, models,
eyes, extend, assistant daemon) codes against the types in this module so the
pieces fit together without importing each other's internals.

Rules
-----
* This module is dependency-free (stdlib only) and must stay import-cheap:
  it is on the hot path.
* Changing a field or a tool name here is a cross-team change: update
  ``TOOL_CATALOG`` and the tests in ``tests/assistant/test_contracts.py``.
"""

from __future__ import annotations

import time
import uuid
from dataclasses import dataclass, field
from enum import Enum, IntEnum
from typing import (
    Any,
    Awaitable,
    Callable,
    Mapping,
    Optional,
    Protocol,
    Sequence,
    runtime_checkable,
)

# ---------------------------------------------------------------------------
# Risk and origin
# ---------------------------------------------------------------------------


class RiskLevel(IntEnum):
    """How dangerous an action is (see docs/KAIRO_SPEC.md section 6.10)."""

    L0 = 0  # read-only
    L1 = 1  # reversible
    L2 = 2  # consequential: needs confirmation
    L3 = 3  # forbidden unless the owner unlocks a rule


class Origin(str, Enum):
    """Where a request or action came from."""

    VOICE = "voice"
    TEXT = "text"
    REMOTE = "remote"  # phone / messaging channel
    AGENT = "agent"  # produced by an LLM or agent loop
    REPLAY = "replay"  # learned reflex replay
    ROUTINE = "routine"  # scheduler / trigger / watcher


class Decision(str, Enum):
    ALLOW = "allow"
    CONFIRM = "confirm"
    BLOCK = "block"


class Route(str, Enum):
    """Where the router sends a request."""

    INSTANT = "instant"  # handled by Reflex, no LLM
    EASY = "easy"  # fast model, short answer or one tool call
    SHOW = "show"  # teach me / where is / draw it: vision + overlay
    WORK = "work"  # bounded multi-step with the smart model
    AGENT = "agent"  # long-running agent job on the task board


def new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:12]}"


def now_ms() -> float:
    return time.perf_counter() * 1000.0


# ---------------------------------------------------------------------------
# Actions
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class ActionSpec:
    """Static description of one tool action."""

    name: str  # canonical dotted name, e.g. "windows.place"
    description: str
    risk: RiskLevel
    params: Mapping[str, str] = field(default_factory=dict)  # param -> short type/desc
    replayable: bool = False  # may Reflex learn and replay it without AI?
    undoable: bool = False
    reads_context: bool = False  # depends on "this/that/here" screen state


@dataclass(slots=True)
class Action:
    """One concrete request to do something."""

    tool: str
    args: dict[str, Any] = field(default_factory=dict)
    origin: Origin = Origin.TEXT
    tainted: bool = False  # derived from untrusted content (web, email, files)
    speaker_verified: bool = False  # owner's voice confirmed for this turn
    request_id: str = field(default_factory=lambda: new_id("req_"))
    action_id: str = field(default_factory=lambda: new_id("act_"))


UNDO_ARG = "_undo"
"""Undo convention: to reverse an action whose result carried ``UndoToken(tool, data)``,
the executor calls the provider that owns ``tool`` with
``Action(tool=token.tool, args={UNDO_ARG: token.data})``. Providers must recognise
this argument and perform the reversal instead of the forward action."""


@dataclass(slots=True)
class UndoToken:
    """Enough information for the owner of a tool to reverse an action."""

    tool: str
    data: dict[str, Any]
    description: str = ""


@dataclass(slots=True)
class ActionResult:
    ok: bool
    message: str = ""  # short, user-facing ("Moved Chrome to the left.")
    output: Any = None
    undo: Optional[UndoToken] = None
    verified: Optional[bool] = None  # None = not checkable
    elapsed_ms: float = 0.0
    error: str = ""


@dataclass(slots=True)
class PolicyDecision:
    decision: Decision
    level: RiskLevel
    reason: str = ""
    rule_id: str = ""
    prompt: str = ""  # what to ask the user when decision == CONFIRM


@runtime_checkable
class ToolProvider(Protocol):
    """Anything that can execute actions (Hands modules, models switcher, overlay, extend...)."""

    def specs(self) -> Sequence[ActionSpec]: ...

    async def run(self, action: Action) -> ActionResult: ...


# ---------------------------------------------------------------------------
# Speech / transcript
# ---------------------------------------------------------------------------


@dataclass(frozen=True, slots=True)
class Word:
    text: str
    start_ms: float
    end_ms: float
    confidence: float = 1.0


@dataclass(slots=True)
class Transcript:
    text: str
    is_final: bool
    confidence: float = 1.0
    words: tuple[Word, ...] = ()
    speaker_score: Optional[float] = None  # owner voice similarity (0..1)
    speaker_verified: bool = False
    started_ms: float = 0.0
    ended_ms: float = 0.0
    turn_id: str = field(default_factory=lambda: new_id("turn_"))


# ---------------------------------------------------------------------------
# Reflex / router
# ---------------------------------------------------------------------------


@dataclass(slots=True)
class Intent:
    name: str  # e.g. "windows.place", "models.switch", "math"
    slots: dict[str, Any] = field(default_factory=dict)
    confidence: float = 1.0
    source: str = "grammar"  # grammar | replay | classifier | llm


@dataclass(slots=True)
class ReflexResult:
    """Outcome of the zero-AI fast path for one final transcript."""

    handled: bool
    actions: list[Action] = field(default_factory=list)
    reply: str = ""  # what to say / show when the actions succeed
    intent: Optional[Intent] = None
    replay_key: str = ""  # set when it came from a learned replay
    elapsed_ms: float = 0.0


@dataclass(slots=True)
class RouteDecision:
    route: Route
    model_role: str  # "fast" | "smart" | "vision" | "code"
    reason: str = ""
    expected_ms: float = 0.0  # router's estimate; > 1500 triggers a spoken ack


# ---------------------------------------------------------------------------
# Overlay drawing (Eyes / teach-me / explain-and-draw)
# ---------------------------------------------------------------------------


class DrawKind(str, Enum):
    ARROW = "arrow"
    CIRCLE = "circle"
    BOX = "box"
    HIGHLIGHT = "highlight"
    TEXT = "text"
    PATH = "path"  # freehand / polyline
    CHART = "chart"  # bar / line / pie from data
    DIAGRAM = "diagram"  # nodes + edges
    STEP = "step"  # numbered teach-me callout
    CLEAR = "clear"


@dataclass(slots=True)
class DrawCommand:
    """One drawing instruction for the transparent screen overlay.

    Coordinates are in **virtual-desktop pixels** (Windows coordinates across
    all monitors). ``points`` is a flat list [x1, y1, x2, y2, ...].
    """

    kind: DrawKind
    points: list[float] = field(default_factory=list)
    label: str = ""
    color: str = "#7C5CFF"
    width: float = 4.0
    ttl_ms: int = 0  # 0 = until cleared
    data: dict[str, Any] = field(default_factory=dict)  # chart/diagram payload
    id: str = field(default_factory=lambda: new_id("draw_"))


# ---------------------------------------------------------------------------
# Event bus topics (kairo.assistant.bus) and UI protocol
# ---------------------------------------------------------------------------


class Topic(str, Enum):
    # voice
    WAKE = "voice.wake"
    LISTENING = "voice.listening"
    PARTIAL = "voice.partial"
    FINAL = "voice.final"
    SPEAKING_START = "voice.speaking_start"
    SPEAKING_END = "voice.speaking_end"
    BARGE_IN = "voice.barge_in"  # payload {"heard": str}: the words actually played
    VOICE_LEVEL = "voice.level"  # payload {"level": 0..1}, <= 30 Hz
    VOICE_PROFILE = "voice.profile_changed"  # {"from", "to", "reason"}
    # thinking / acting
    ROUTED = "brain.routed"
    TOKEN = "brain.token"
    ANSWER = "brain.answer"
    ACTION_START = "action.start"
    ACTION_END = "action.end"
    CONFIRM_REQUEST = "guardian.confirm_request"
    CONFIRM_RESPONSE = "guardian.confirm_response"
    BLOCKED = "guardian.blocked"
    PANIC = "guardian.panic"
    # tasks
    TASK_UPDATE = "tasks.update"
    # ui
    ORB_STATE = "ui.orb_state"
    OPEN_DASHBOARD = "ui.open_dashboard"
    KEY_REQUEST = (
        "ui.key_request"  # {id, provider, label, replace}: open the secure key box
    )
    DRAW = "ui.draw"
    MODEL_CHANGED = "models.changed"


class OrbState(str, Enum):
    IDLE = "idle"
    LISTENING = "listening"
    THINKING = "thinking"
    SPEAKING = "speaking"
    WORKING = "working"
    NEEDS_YOU = "needs_you"
    ERROR = "error"


EventHandler = Callable[[str, Mapping[str, Any]], Awaitable[None] | None]


# ---------------------------------------------------------------------------
# Canonical tool catalog
# ---------------------------------------------------------------------------
# Names are the contract between Reflex (which emits actions), the LLM tool
# schema, Guardian (which judges them) and the providers that run them.

L0, L1, L2, L3 = RiskLevel.L0, RiskLevel.L1, RiskLevel.L2, RiskLevel.L3


def _s(
    name: str,
    desc: str,
    risk: RiskLevel,
    params: Mapping[str, str] | None = None,
    *,
    replayable: bool = False,
    undoable: bool = False,
    reads_context: bool = False,
) -> ActionSpec:
    return ActionSpec(
        name, desc, risk, dict(params or {}), replayable, undoable, reads_context
    )


TOOL_CATALOG: dict[str, ActionSpec] = {
    s.name: s
    for s in [
        # apps
        _s(
            "apps.open",
            "Launch or focus an installed app",
            L1,
            {"name": "app name"},
            replayable=True,
            undoable=True,
        ),
        _s(
            "apps.close",
            "Close an app gracefully",
            L1,
            {"name": "app name"},
            replayable=True,
        ),
        _s("apps.list", "List running apps", L0),
        # windows
        _s(
            "windows.place",
            "Move/resize a window: left, right, top, bottom, full, center, or rect; optional monitor",
            L1,
            {
                "app": "app name or 'active'",
                "position": "left|right|top|bottom|full|center|left-third|...",
                "monitor": "optional: laptop|external|other|1|2",
            },
            replayable=True,
            undoable=True,
        ),
        _s(
            "windows.layout",
            "Place several windows at once",
            L1,
            {"items": "list of {app, position, monitor}"},
            replayable=True,
            undoable=True,
        ),
        _s(
            "windows.minimize",
            "Minimize a window",
            L1,
            {"app": "app name or 'active'"},
            replayable=True,
            undoable=True,
        ),
        _s(
            "windows.maximize",
            "Maximize a window",
            L1,
            {"app": "app name or 'active'"},
            replayable=True,
            undoable=True,
        ),
        _s(
            "windows.show_desktop",
            "Show the desktop",
            L1,
            replayable=True,
            undoable=True,
        ),
        _s("windows.list", "List open windows", L0),
        # web / files
        _s(
            "web.open",
            "Open a URL or known site in the default browser",
            L1,
            {"url": "url or site name"},
            replayable=True,
        ),
        _s("web.search", "Search the web and return results", L0, {"query": "text"}),
        _s(
            "files.open_folder",
            "Open a known or named folder in Explorer",
            L1,
            {"name": "Downloads|Documents|path"},
            replayable=True,
        ),
        _s(
            "files.search",
            "Find files by name or content",
            L0,
            {
                "query": "text",
                "folder": "optional",
                "limit": "optional: int",
                "content": "optional: bool",
            },
        ),
        _s("files.open", "Open a file with its default app", L1, {"path": "path"}),
        _s(
            "files.move",
            "Move or rename a file",
            L1,
            {"src": "path", "dest": "path"},
            undoable=True,
        ),
        _s(
            "files.copy",
            "Copy a file",
            L1,
            {"src": "path", "dest": "path"},
            undoable=True,
        ),
        _s(
            "files.write",
            "Create or overwrite a text file",
            L1,
            {"path": "path", "text": "content"},
            undoable=True,
        ),
        _s(
            "files.delete",
            "Send files to the Recycle Bin",
            L2,
            {"paths": "list of paths"},
            undoable=True,
        ),
        # media
        _s(
            "media.control",
            "Play, pause, next, previous",
            L1,
            {"command": "play|pause|toggle|next|previous"},
            replayable=True,
        ),
        _s(
            "media.play",
            "Find and play a song/video/playlist",
            L1,
            {"query": "text", "service": "spotify|youtube|auto"},
            replayable=True,
        ),
        _s("media.now_playing", "What is playing now", L0),
        # system
        _s(
            "system.volume",
            "Set/raise/lower/mute volume",
            L1,
            {"level": "0-100", "delta": "+/-N", "mute": "bool"},
            replayable=True,
            undoable=True,
        ),
        _s(
            "system.brightness",
            "Set/raise/lower screen brightness",
            L1,
            {"level": "0-100", "delta": "+/-N"},
            replayable=True,
            undoable=True,
        ),
        _s(
            "system.toggle",
            "Turn a setting on/off",
            L1,
            {
                "setting": "wifi|bluetooth|dark_mode|night_light|focus|airplane",
                "state": "on|off|toggle",
            },
            replayable=True,
            undoable=True,
        ),
        _s(
            "system.power",
            "Lock, sleep, sign out, restart, shut down",
            L2,
            {"action": "lock|sleep|signout|restart|shutdown"},
        ),
        _s("system.lock", "Lock the PC", L1, replayable=True),
        _s(
            "system.screenshot",
            "Take a screenshot to a file / clipboard",
            L1,
            {"target": "screen|window|region", "region": "optional: x,y,w,h"},
            replayable=True,
        ),
        _s(
            "system.info",
            "Battery, time, date, CPU, memory, disk, network",
            L0,
            {"what": "battery|time|date|..."},
        ),
        _s("clipboard.read", "Read the clipboard", L0),
        _s(
            "clipboard.write",
            "Write text to the clipboard",
            L1,
            {"text": "content"},
            undoable=True,
        ),
        _s(
            "input.type",
            "Type text into the focused field",
            L1,
            {"text": "content"},
            replayable=True,
        ),
        _s(
            "input.hotkey",
            "Press a keyboard shortcut",
            L1,
            {"keys": "e.g. ctrl+s"},
            replayable=True,
        ),
        _s(
            "input.click",
            "Click at a screen point or UI element",
            L1,
            {
                "x": "px",
                "y": "px",
                "element": "uia ref",
                "button": "optional: left|right|middle",
                "count": "optional: int",
            },
            reads_context=True,
        ),
        _s(
            "uia.find",
            "Find UI elements in an app window",
            L0,
            {"app": "app", "query": "name/role", "limit": "optional: int"},
            reads_context=True,
        ),
        _s(
            "uia.invoke",
            "Press/select/set value on a UI element",
            L1,
            {"element": "uia ref", "value": "optional"},
            reads_context=True,
        ),
        _s(
            "shell.run",
            "Run a PowerShell command",
            L2,
            {
                "command": "powershell",
                "cwd": "optional",
                "timeout": "optional: int",
            },
        ),
        _s(
            "notify.toast",
            "Show a Windows notification",
            L1,
            {"title": "text", "body": "text"},
        ),
        _s(
            "timer.set",
            "Set a timer or alarm",
            L1,
            {"seconds": "int", "label": "text"},
            replayable=True,
        ),
        # quick answers (no side effects)
        _s("answer.math", "Evaluate arithmetic", L0, {"expression": "text"}),
        _s(
            "answer.convert",
            "Convert units",
            L0,
            {"value": "number", "from": "unit", "to": "unit"},
        ),
        # screen / overlay
        _s(
            "screen.capture",
            "Capture the screen or active window for the vision model",
            L0,
            {"target": "screen|window"},
            reads_context=True,
        ),
        _s(
            "screen.ocr",
            "Read text on screen",
            L0,
            {"target": "screen|window|region"},
            reads_context=True,
        ),
        _s(
            "overlay.draw",
            "Draw arrows, circles, boxes, labels, charts or diagrams on the screen",
            L0,
            {"commands": "list of DrawCommand"},
        ),
        _s("overlay.clear", "Clear drawings from the screen", L0),
        _s("ui.open_dashboard", "Open the Kairo dashboard", L0),
        # models and keys
        _s(
            "models.switch",
            "Switch the model for a role (or all roles)",
            L1,
            {
                "target": "provider:model or model name",
                "role": "fast|smart|vision|code|all",
            },
            undoable=True,
        ),
        _s("models.use_local", "Switch all roles to local models", L1, undoable=True),
        _s("models.use_cloud", "Switch roles back to cloud models", L1, undoable=True),
        _s("models.list", "List available models and the current roles", L0),
        _s(
            "keys.request",
            "Open a secure prompt to add/replace an API key (never spoken)",
            L1,
            {"provider": "name"},
        ),
        _s("keys.remove", "Delete a stored API key", L2, {"provider": "name"}),
        # self-extension
        _s(
            "extend.inspect_repo",
            "Inspect a GitHub repo: what it is and how Kairo could use it",
            L0,
            {"url": "repo url"},
        ),
        _s(
            "extend.install_repo",
            "Install a GitHub repo as a Kairo tool, skill, or MCP server",
            L2,
            {
                "url": "repo url",
                "commit": "optional: pin to the inspected commit",
                "name": "optional: extension name",
                "allow_scripts": "optional: bool",
                "force": "optional: bool",
            },
        ),
        _s("extend.list", "List installed extensions", L0),
        _s("extend.remove", "Uninstall an extension", L2, {"name": "extension"}),
        # skills
        _s("skills.list", "List available skills", L0),
        _s(
            "skills.use",
            "Load a skill's instructions for the current task",
            L0,
            {"name": "skill"},
        ),
        # assistant control
        _s("assistant.cancel", "Stop what Kairo is doing", L0),
        _s("assistant.undo", "Undo the last action", L1),
    ]
}


def spec_for(tool: str) -> ActionSpec | None:
    return TOOL_CATALOG.get(tool)


def default_risk(tool: str) -> RiskLevel:
    """Unknown tools are treated as consequential."""
    spec = TOOL_CATALOG.get(tool)
    return spec.risk if spec else RiskLevel.L2


__all__ = [
    "Action",
    "ActionResult",
    "ActionSpec",
    "Decision",
    "DrawCommand",
    "DrawKind",
    "EventHandler",
    "Intent",
    "Origin",
    "OrbState",
    "PolicyDecision",
    "ReflexResult",
    "RiskLevel",
    "Route",
    "RouteDecision",
    "TOOL_CATALOG",
    "ToolProvider",
    "Topic",
    "Transcript",
    "UndoToken",
    "Word",
    "default_risk",
    "new_id",
    "now_ms",
    "spec_for",
]

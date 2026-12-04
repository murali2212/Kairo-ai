"""Kairo core assembly: wires every subsystem around the bus (spec section 4).

``build_kairo()`` loads each subsystem by optional import
(``kairo.voice.build_voice``, ``kairo.reflex.build_reflex``,
``kairo.router.build_router``, ``kairo.guardian.build_guardian``,
``kairo.models.build_model_hub`` and ``build_providers()`` from
``kairo.hands``/``models``/``eyes``/``extend``/``skillpack``). A missing or
failing subsystem is logged once and replaced by a safe fallback from
:mod:`kairo.assistant.fallbacks`, and ``health()`` reports it.
"""

from __future__ import annotations

import asyncio
import importlib
import inspect
import logging
import signal
import sys
import time
from dataclasses import dataclass, field, fields
from pathlib import Path
from typing import Any, Callable, Mapping, Sequence

from kairo.assistant.brain import BrainConfig, TurnManager
from kairo.assistant.bus import EventBus
from kairo.assistant.confirm import ConfirmationBroker
from kairo.assistant.contracts import (
    Action,
    ActionResult,
    Origin,
    ToolProvider,
    Topic,
    new_id,
)
from kairo.assistant.executor import Executor
from kairo.assistant.fallbacks import (
    ConservativeGuardian,
    EchoModelHub,
    NullModelHub,
    NullReflex,
    RuleRouter,
    TextVoice,
)
from kairo.assistant.interfaces import (
    GuardianEngine,
    ModelHub,
    ReflexEngine,
    RouterEngine,
    VoiceEngine,
)
from kairo.assistant.ipc import DEFAULT_PORT, IPCServer, jsonable
from kairo.assistant.llm import BrainLoop
from kairo.assistant.observability import Tracer
from kairo.assistant.orb import VOICE_TOPICS, OrbTracker
from kairo.assistant.phrases import PHRASES, Phrases
from kairo.assistant.prompt import SkillMatcher
from kairo.assistant.speech import Speaker
from kairo.assistant.tasks import TaskBoard
from kairo.assistant.tools import ToolRegistry

logger = logging.getLogger(__name__)

# Speech services are not chat models, so the model hub does not know them.
VOICE_KEY_PROVIDERS = ("elevenlabs",)
# The two voices offered in the UI -> voice engine profile names.
VOICE_CHOICES = {"local": "local-cpu", "elevenlabs": "cloud-fast"}

PROVIDER_PACKAGES = ("reflex", "hands", "models", "eyes", "extend", "skillpack")


class KeyStoreUnavailable(RuntimeError):
    """No models key-vault hook is installed."""


@dataclass(slots=True)
class AssistantConfig:
    """Core settings (``[ui]`` / ``[assistant]`` in ``kairo.toml``)."""

    host: str = "127.0.0.1"
    port: int = DEFAULT_PORT
    ipc: bool = True
    voice: bool = True
    orb: bool = True  # start the desktop orb (Windows, when OrbPopup.exe is built)
    # Kairo's own streaming voice engine (kairo.voice). Off until configured: today
    # the desktop orb listens and speaks with Windows speech, and both at once would
    # fight over the mic and speak every reply twice.
    voice_engine: bool = False
    overlay: bool = True  # start the on-screen drawing overlay (Windows, when built)
    confirm_timeout_s: float = 30.0
    tool_timeout_s: float = 20.0
    ack_threshold_ms: float = 1500.0
    history_turns: int = 10
    max_concurrent_tasks: int = 3
    max_steps: dict[str, int] = field(
        default_factory=lambda: {"easy": 3, "show": 5, "work": 8, "agent": 20}
    )
    config_dir: Path | None = None

    @classmethod
    def from_mapping(cls, data: Mapping[str, Any]) -> "AssistantConfig":
        names = {f.name for f in fields(cls)}
        kwargs = {k: v for k, v in data.items() if k in names}
        if "config_dir" in kwargs and kwargs["config_dir"] is not None:
            kwargs["config_dir"] = Path(kwargs["config_dir"]).expanduser()
        unknown = sorted(set(data) - names)
        if unknown:
            logger.warning("ignoring unknown assistant settings: %s", unknown)
        return cls(**kwargs)

    @classmethod
    def load(cls) -> "AssistantConfig":
        """Read ``[assistant]`` and ``[ui] port`` from the Kairo config file."""
        try:
            import tomllib

            from kairo.core.paths import get_config_path

            path = get_config_path()
            data = tomllib.loads(path.read_text("utf-8")) if path.exists() else {}
        except Exception as exc:
            logger.warning("could not read Kairo config: %s", exc)
            data = {}
        merged = dict(data.get("assistant", {}))
        ui = data.get("ui", {})
        if "port" in ui:
            merged.setdefault("port", ui["port"])
        return cls.from_mapping(merged)

    def resolved_config_dir(self) -> Path:
        if self.config_dir is not None:
            return self.config_dir
        from kairo.core.paths import get_config_dir

        return get_config_dir()


# ---------------------------------------------------------------------------
# Optional subsystem loading
# ---------------------------------------------------------------------------

_logged_missing: set[str] = set()


def _call_factory(fn: Callable[..., Any], pool: Mapping[str, Any]) -> Any:
    try:
        params = inspect.signature(fn).parameters
    except (TypeError, ValueError):
        return fn(fake=pool.get("fake", False))
    if any(p.kind is inspect.Parameter.VAR_KEYWORD for p in params.values()):
        return fn(**{k: v for k, v in pool.items() if v is not None or k == "fake"})
    return fn(**{k: v for k, v in pool.items() if k in params})


def load_optional(package: str, factory: str, pool: Mapping[str, Any]) -> Any | None:
    """``kairo.<package>.<factory>(**accepted kwargs)``, or None (logged once)."""
    try:
        module = importlib.import_module(f"kairo.{package}")
        fn = getattr(module, factory)
        return _call_factory(fn, pool)
    except Exception as exc:
        key = f"{package}.{factory}"
        if key not in _logged_missing:
            _logged_missing.add(key)
            level = logging.INFO if isinstance(exc, ImportError) else logging.WARNING
            logger.log(level, "kairo.%s unavailable (%s); using a fallback", key, exc)
        return None


def _voice_settings() -> dict[str, Any]:
    """The ``[voice]`` table of the Kairo config file ({} if absent or unreadable)."""
    try:
        import tomllib

        from kairo.core.paths import get_config_path

        path = get_config_path()
        if not path.exists():
            return {}
        return dict(tomllib.loads(path.read_text("utf-8")).get("voice", {}))
    except Exception as exc:
        logger.warning("could not read [voice] settings: %s", exc)
        return {}


def _with_phrases(voice: dict[str, Any]) -> dict[str, Any]:
    """Varied wake replies, pre-rendered with the other common clips so they
    play at once. Anything the owner set in ``[voice]`` wins."""
    from kairo.voice.config import VoiceConfig

    replies = list(voice.setdefault("wake_replies", list(PHRASES["wake"])))
    clips = list(voice.get("common_clips", VoiceConfig().common_clips))
    extra = [*replies, *PHRASES["action"], *PHRASES["think"]]
    voice["common_clips"] = list(dict.fromkeys([*clips, *extra]))
    return voice


@dataclass(slots=True)
class SubsystemStatus:
    status: str  # real | injected | fallback | disabled
    detail: str = ""


# ---------------------------------------------------------------------------
# Kairo
# ---------------------------------------------------------------------------


class Kairo:
    """The running assistant core. Build with :func:`build_kairo`."""

    def __init__(
        self,
        *,
        config: AssistantConfig,
        bus: EventBus,
        guardian: GuardianEngine,
        reflex: ReflexEngine,
        router: RouterEngine,
        hub: ModelHub,
        voice: VoiceEngine,
        registry: ToolRegistry,
        status: dict[str, SubsystemStatus],
        skills: SkillMatcher | None = None,
    ) -> None:
        self.config = config
        self.bus = bus
        self.guardian = guardian
        self.reflex = reflex
        self.router = router
        self.hub = hub
        self.voice = voice
        self.registry = registry
        self.status = status
        self.tracer = Tracer()
        self.orb = OrbTracker(bus)
        self.broker = ConfirmationBroker(
            bus, timeout_s=config.confirm_timeout_s, on_change=self.orb.set_confirming
        )
        self.executor = Executor(
            bus=bus,
            guardian=guardian,
            registry=registry,
            broker=self.broker,
            default_timeout_s=config.tool_timeout_s,
        )
        self.speaker = Speaker(voice, on_speaking=self.orb.set_speaking)
        self.tasks = TaskBoard(
            bus, announce=self.speaker.say, max_concurrent=config.max_concurrent_tasks
        )
        self.tasks.on_change = lambda: self.orb.set_working(self.tasks.active_count > 0)
        self.loop = BrainLoop(
            hub=hub,
            executor=self.executor,
            registry=registry,
            bus=bus,
            speaker=self.speaker,
            skills=skills,
        )
        self.turns = TurnManager(
            bus=bus,
            executor=self.executor,
            broker=self.broker,
            reflex=reflex,
            router=router,
            guardian=guardian,
            loop=self.loop,
            speaker=self.speaker,
            orb=self.orb,
            tasks=self.tasks,
            tracer=self.tracer,
            config=BrainConfig(
                ack_threshold_ms=config.ack_threshold_ms,
                max_steps=dict(config.max_steps),
                history_turns=config.history_turns,
            ),
        )
        bus.subscribe(VOICE_TOPICS, self.orb.on_voice_event, name="orb.voice")
        self.ipc: IPCServer | None = None
        self.orb_launcher: Any = None
        self.overlay_launcher: Any = None
        self.started_at = 0.0
        self.running = False
        self._stop_event: asyncio.Event | None = None

    # ------------------------------------------------------------ lifecycle
    async def start(self) -> None:
        global _current
        if self.running:
            return
        self.bus.start()
        self._stop_event = asyncio.Event()
        if self.config.voice:
            try:
                self._restore_voice_choice()
                await self.voice.start(self.turns.on_transcript)
            except Exception as exc:
                logger.warning("voice failed to start (%s); text only", exc)
                self.status["voice"] = SubsystemStatus(
                    "fallback", f"start failed: {exc}"
                )
                self.voice = TextVoice()
                self.speaker.voice = self.voice
        if self.config.ipc:
            self.ipc = IPCServer(
                self,
                self.bus,
                config_dir=self.config.resolved_config_dir(),
                host=self.config.host,
                port=self.config.port,
            )
            await self.ipc.start()
            if self.config.orb:
                self._start_orb()
            if self.config.overlay:
                self._start_overlay()
        self.started_at = time.time()
        self.running = True
        _current = self
        logger.info("Kairo core started (%d tools)", len(self.registry.available()))

    async def stop(self) -> None:
        global _current
        if not self.running:
            return
        self.running = False
        await self.tasks.cancel_all()
        self.broker.cancel_all()
        if self.orb_launcher is not None:
            self.orb_launcher.stop()
        if self.overlay_launcher is not None:
            self.overlay_launcher.stop()
        if self.ipc is not None:
            await self.ipc.stop()
        try:
            await self.voice.stop()
        except Exception:
            logger.exception("voice.stop failed")
        await self.bus.close()
        if _current is self:
            _current = None
        if self._stop_event is not None:
            self._stop_event.set()

    def _start_orb(self) -> None:
        from kairo.assistant.orb_launcher import OrbLauncher, find_orb_exe

        assert self.ipc is not None
        launcher = OrbLauncher(
            find_orb_exe(self.config.resolved_config_dir()),
            url=f"http://127.0.0.1:{self.ipc.port}",
            token=self.ipc.token or "",
        )
        if launcher.start():
            self.orb_launcher = launcher
            # Kairo talking on its own (announcements, task results) shows the orb too.
            self.bus.subscribe(Topic.SPEAKING_START, lambda _t, _p: launcher.show())

    def _start_overlay(self) -> None:
        from kairo.assistant.orb_launcher import OrbLauncher, find_overlay_exe

        assert self.ipc is not None
        launcher = OrbLauncher(
            find_overlay_exe(self.config.resolved_config_dir()),
            url=f"http://127.0.0.1:{self.ipc.port}",
            token=self.ipc.token or "",
            start_args=(),
            label="screen overlay",
        )
        if launcher.start():
            self.overlay_launcher = launcher

    def request_stop(self) -> None:
        if self._stop_event is not None:
            self._stop_event.set()

    async def run_forever(self) -> None:
        """Start, wait for SIGINT/SIGTERM (or :meth:`request_stop`), then stop."""
        await self.start()
        loop = asyncio.get_running_loop()
        installed: list[int] = []
        for sig in (signal.SIGINT, signal.SIGTERM):
            try:
                loop.add_signal_handler(sig, self.request_stop)
                installed.append(sig)
            except (NotImplementedError, RuntimeError, ValueError):
                if sys.platform == "win32":  # Proactor loop: plain handler
                    signal.signal(
                        sig, lambda *_: loop.call_soon_threadsafe(self.request_stop)
                    )
        try:
            assert self._stop_event is not None
            await self._stop_event.wait()
        finally:
            for sig in installed:
                loop.remove_signal_handler(sig)
            await self.stop()

    # ------------------------------------------------------------ IPC backend
    def ui_state(self) -> dict[str, Any]:
        return {
            "orb": self.orb.state.value,
            "speaking": bool(getattr(self.voice, "is_speaking", False)),
            "listening": self.orb.listening,
            "tasks": self.tasks.list(),
            "models": self.models_current(),
        }

    def models_current(self) -> dict[str, list[str]]:
        try:
            return {k: list(v) for k, v in self.hub.current().items()}
        except Exception:
            logger.exception("hub.current failed")
            return {}

    def send_text(self, text: str) -> str:
        turn_id = new_id("turn_")
        self.turns.submit(text, origin=Origin.TEXT, turn_id=turn_id)
        return turn_id

    async def ask(self, text: str, *, origin: Origin = Origin.TEXT):  # type: ignore[no-untyped-def]
        """Run one turn to completion and return its ``TurnOutcome``."""
        return await self.turns.handle(text, origin=origin)

    async def listen(self, on: bool) -> None:
        for name in ("listen", "set_listening"):
            fn = getattr(self.voice, name, None)
            if callable(fn):
                out = fn(on)
                if inspect.isawaitable(out):
                    await out
                break
        self.orb.set_listening(on)
        self.bus.publish(Topic.LISTENING, {"on": on})

    async def cancel(self) -> None:
        await self.turns.cancel_current()

    async def panic(self) -> None:
        await self.turns.panic()

    async def run_tool(self, tool: str, args: Mapping[str, Any]) -> ActionResult:
        """Run one catalog tool for the UI (goes through Guardian like everything)."""
        return await self.executor.execute(Action(tool, dict(args), origin=Origin.TEXT))

    async def resume(self) -> None:
        """Clear a panic stop (dashboard or IPC); same as saying 'resume'."""
        await self.turns.resume()

    def confirm_respond(self, confirm_id: str, approved: bool) -> bool:
        return self.broker.respond_click(confirm_id, approved)

    def open_dashboard(self) -> None:
        self.bus.publish(Topic.OPEN_DASHBOARD, {})

    def overlay_event(self, method: str, params: Mapping[str, Any]) -> None:
        self.bus.publish(method, dict(params))

    async def set_key(self, provider: str, key: str) -> None:
        """Forward to the models key vault. The key is never logged or returned."""
        if provider.strip().lower() in VOICE_KEY_PROVIDERS:
            vault = getattr(self.hub, "vault", None)
            if vault is None:
                raise KeyStoreUnavailable("no key vault is installed")
            vault.set(provider.strip().lower(), key.strip())
            return
        hook = getattr(self.hub, "set_key", None)
        if not callable(hook):
            try:
                hook = getattr(importlib.import_module("kairo.models"), "set_key", None)
            except Exception:
                hook = None
        if not callable(hook):
            raise KeyStoreUnavailable("no key vault is installed")
        out = hook(provider, key)
        if inspect.isawaitable(out):
            await out

    # ------------------------------------------------------------ voice
    def voice_status(self) -> dict[str, Any]:
        profiles = getattr(self.voice, "profiles", None)
        if profiles is None:
            return {"current": "", "has_key": False}
        current = profiles.current.name
        ready = profiles.availability().get(VOICE_CHOICES["elevenlabs"], (False, ""))
        return {
            "current": next((k for k, v in VOICE_CHOICES.items() if v == current), ""),
            "has_key": bool(ready[0]),
        }

    async def use_voice(self, choice: str) -> dict[str, Any]:
        use = getattr(self.voice, "use_profile", None)
        if choice not in VOICE_CHOICES or not callable(use):
            return {"ok": False, "message": "Kairo's voice engine is not running."}
        ok, why = await use(VOICE_CHOICES[choice])
        if not ok:
            return {"ok": False, "message": f"Could not switch voice: {why}"}
        try:
            self._voice_choice_path().write_text(choice, encoding="utf-8")
        except OSError as exc:
            logger.warning("could not remember the voice choice: %s", exc)
        label = "ElevenLabs" if choice == "elevenlabs" else "local"
        return {"ok": True, "message": f"Now speaking with the {label} voice."}

    def _voice_choice_path(self) -> Path:
        return self.config.resolved_config_dir() / "voice_choice"

    def _restore_voice_choice(self) -> None:
        profiles = getattr(self.voice, "profiles", None)
        if profiles is None:
            return
        try:
            choice = self._voice_choice_path().read_text("utf-8").strip()
        except OSError:
            return
        name = VOICE_CHOICES.get(choice)
        if name and profiles.availability().get(name, (False, ""))[0]:
            profiles.switch(name, "remembered choice")

    # ------------------------------------------------------------ health
    def health(self) -> dict[str, Any]:
        degraded = [k for k, v in self.status.items() if v.status == "fallback"]
        return {
            "ok": self.running and not getattr(self.guardian, "is_halted", False),
            "running": self.running,
            "halted": bool(getattr(self.guardian, "is_halted", False)),
            "degraded": degraded,
            "subsystems": {k: jsonable(v) for k, v in self.status.items()},
            "tools": len(self.registry.available()),
            "orb": self.orb.state.value,
            "active_turns": self.turns.active_turns,
            "active_tasks": self.tasks.active_count,
            "bus": self.bus.metrics.snapshot(),
            "executor": self.executor.stats.snapshot(),
            "latency": self.tracer.latency_report(),
            "ipc_port": self.ipc.port if self.ipc is not None else None,
            "uptime_s": round(time.time() - self.started_at, 1) if self.running else 0,
        }


_current: Kairo | None = None


def current() -> Kairo | None:
    """The running instance in this process, if any."""
    return _current


def build_kairo(
    *,
    fake: bool = False,
    config: AssistantConfig | Mapping[str, Any] | None = None,
    reflex: ReflexEngine | None = None,
    router: RouterEngine | None = None,
    guardian: GuardianEngine | None = None,
    hub: ModelHub | None = None,
    voice: VoiceEngine | None = None,
    providers: Sequence[ToolProvider] | None = None,
    skills: SkillMatcher | None = None,
    load_subsystems: bool = True,
) -> Kairo:
    """Assemble Kairo. Explicit arguments override optional subsystem loading.

    ``fake=True`` asks every subsystem factory for its deterministic fake and
    uses offline fallbacks (echo model, text voice) where none is installed.
    """
    if config is None:
        cfg = AssistantConfig() if fake else AssistantConfig.load()
    elif isinstance(config, AssistantConfig):
        cfg = config
    else:
        cfg = AssistantConfig.from_mapping(config)
    if fake and not (isinstance(config, Mapping) and "orb" in config):
        cfg.orb = False  # fakes never pop up the real desktop orb unless asked to
    if fake and not (isinstance(config, Mapping) and "overlay" in config):
        cfg.overlay = False  # ...or the screen overlay
    bus = EventBus()
    status: dict[str, SubsystemStatus] = {}
    pool: dict[str, Any] = {"fake": fake, "publish": bus.publish, "bus": bus}

    def pick(
        name: str,
        given: Any,
        package: str,
        factory: str,
        fallback: Any,
        extra: Mapping[str, Any] | None = None,
    ) -> Any:
        if given is not None:
            status[name] = SubsystemStatus("injected")
            return given
        args = {**pool, **(extra or {})}
        built = load_optional(package, factory, args) if load_subsystems else None
        if built is not None:
            status[name] = SubsystemStatus("real")
            return built
        status[name] = SubsystemStatus("fallback", type(fallback).__name__)
        return fallback

    g = pick("guardian", guardian, "guardian", "build_guardian", ConservativeGuardian())
    pool["guardian"] = g
    h = pick(
        "models",
        hub,
        "models",
        "build_model_hub",
        EchoModelHub() if fake else NullModelHub(),
    )
    pool["hub"] = pool["model_hub"] = h
    if load_subsystems and "app_index" not in pool:
        pool["app_index"] = load_optional("hands", "build_app_index", pool)
    # Learned replays/shortcuts and routing corrections persist in the config
    # dir; fakes stay in memory so tests never touch the owner's files.
    state_dir = None if fake else cfg.resolved_config_dir()
    r = pick(
        "reflex",
        reflex,
        "reflex",
        "build_reflex",
        NullReflex(),
        {"store_path": state_dir / "reflex.json" if state_dir else None},
    )
    rt = pick(
        "router",
        router,
        "router",
        "build_router",
        RuleRouter(),
        {
            "store_path": state_dir / "router.json" if state_dir else None,
            "reflex": None if isinstance(r, NullReflex) else r,
        },
    )
    if fake or cfg.voice_engine:
        settings = None if fake else {"config": _with_phrases(_voice_settings())}
        v = pick("voice", voice, "voice", "build_voice", TextVoice(), settings)
    elif voice is not None:
        v = pick("voice", voice, "voice", "build_voice", TextVoice())
    else:
        v = TextVoice()
        status["voice"] = SubsystemStatus(
            "fallback", "voice_engine is off (the desktop orb handles speech)"
        )
    if not cfg.voice:
        status["voice"] = SubsystemStatus("disabled")

    registry = ToolRegistry()
    if providers is not None:
        registry.register_all(providers)
        status["providers"] = SubsystemStatus("injected", f"{len(providers)}")
    if load_subsystems:
        loaded = []
        for package in PROVIDER_PACKAGES:
            got = load_optional(package, "build_providers", pool)
            if got:
                registry.register_all(got)
                loaded.append(package)
                if package == "extend":
                    # Installing/removing a repo changes the tools Kairo can use:
                    # pick them up now instead of after a restart.
                    def _refresh(_t: str, _p: Any, providers: Any = got) -> None:
                        for provider in providers:
                            registry.refresh(provider)

                    bus.subscribe("extend.changed", _refresh)
        status["tools"] = SubsystemStatus(
            "real" if loaded else "fallback", ",".join(loaded) or "built-ins only"
        )
    kairo = Kairo(
        config=cfg,
        bus=bus,
        guardian=g,
        reflex=r,
        router=rt,
        hub=h,
        voice=v,
        registry=registry,
        status=status,
        skills=skills,
    )
    if not fake:
        kairo.turns.config.phrases = Phrases()
    return kairo


__all__ = [
    "AssistantConfig",
    "Kairo",
    "KeyStoreUnavailable",
    "build_kairo",
    "current",
    "load_optional",
]

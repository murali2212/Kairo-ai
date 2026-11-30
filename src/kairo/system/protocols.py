"""Structural protocols for substituting fakes in place of KairoSystem."""

from __future__ import annotations

from typing import TYPE_CHECKING, Any, List, Optional, Protocol

if TYPE_CHECKING:
    from kairo.core.config import KairoConfig
    from kairo.core.events import EventBus
    from kairo.engine._stubs import InferenceEngine
    from kairo.security.capabilities import CapabilityPolicy
    from kairo.sessions.session import SessionStore
    from kairo.tools._stubs import BaseTool
    from kairo.tools.storage._stubs import MemoryBackend
    from kairo.traces.collector import TraceCollector
    from kairo.traces.store import TraceStore


class OrchestratorDeps(Protocol):
    """Minimum surface of KairoSystem that QueryOrchestrator depends on.

    Tests can satisfy this with a lightweight class — no need to construct
    the full KairoSystem dataclass or materialize every subsystem.
    """

    config: KairoConfig
    bus: EventBus
    engine: InferenceEngine
    engine_key: str
    model: str
    agent_name: str
    tools: List[BaseTool]
    memory_backend: Optional[MemoryBackend]
    capability_policy: Optional[CapabilityPolicy]
    rate_limiter: Optional[Any]
    session_store: Optional[SessionStore]
    trace_store: Optional[TraceStore]
    trace_collector: Optional[TraceCollector]  # written by _run_agent

    # Optional attribute (getattr with default) — declared for type clarity.
    _skill_few_shot_examples: Any

"""Learning primitive -- router policies, reward functions, learning."""

from __future__ import annotations

from kairo.learning._stubs import (
    QueryAnalyzer,
    RewardFunction,
    RouterPolicy,
    RoutingContext,
)
from kairo.learning.agents.agent_evolver import AgentConfigEvolver
from kairo.learning.learning_orchestrator import LearningOrchestrator
from kairo.learning.optimize.llm_optimizer import LLMOptimizer
from kairo.learning.optimize.optimizer import OptimizationEngine
from kairo.learning.optimize.store import OptimizationStore
from kairo.learning.routing.complexity import (
    ComplexityQueryAnalyzer,
    score_complexity,
)
from kairo.learning.routing.heuristic_reward import HeuristicRewardFunction
from kairo.learning.routing.router import (
    HeuristicRouter,
    build_routing_context,
)
from kairo.learning.training.data import TrainingDataMiner
from kairo.learning.training.lora import HAS_TORCH, LoRATrainer, LoRATrainingConfig


def ensure_registered() -> None:
    """Ensure all learning policies are registered in RouterPolicyRegistry."""
    from kairo.learning.routing.heuristic_policy import (
        ensure_registered as _reg_heuristic,
    )

    _reg_heuristic()

    from kairo.learning.routing.learned_router import (
        ensure_registered as _reg_learned,
    )

    _reg_learned()

    # Intelligence training (optional deps)
    try:
        import kairo.learning.intelligence  # noqa: F401
    except ImportError:
        pass

    # Orchestrator-specific training (optional deps)
    try:
        import kairo.learning.intelligence.orchestrator  # noqa: F401
    except ImportError:
        pass

    # Agent optimizers (optional deps)
    try:
        import kairo.learning.agents.dspy_optimizer  # noqa: F401
    except ImportError:
        pass
    try:
        import kairo.learning.agents.gepa_optimizer  # noqa: F401
    except ImportError:
        pass
    try:
        import kairo.learning.agents.ace_optimizer  # noqa: F401
    except ImportError:
        pass


__all__ = [
    "AgentConfigEvolver",
    "ComplexityQueryAnalyzer",
    "HAS_TORCH",
    "HeuristicRewardFunction",
    "HeuristicRouter",
    "LLMOptimizer",
    "LearningOrchestrator",
    "LoRATrainer",
    "LoRATrainingConfig",
    "OptimizationEngine",
    "OptimizationStore",
    "QueryAnalyzer",
    "RewardFunction",
    "RouterPolicy",
    "RoutingContext",
    "TrainingDataMiner",
    "build_routing_context",
    "ensure_registered",
    "score_complexity",
]

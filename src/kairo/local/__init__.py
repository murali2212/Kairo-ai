"""Kairo Local: hardware-aware local model setup (spec 6.4, "Kairo Local").

* :func:`scan` -> :class:`HardwareReport`
* :func:`recommend` -> :class:`Recommendation` (tier T0-T3, models per role,
  voice profile)
* :func:`plan_install` / :func:`execute_plan` / :func:`ensure_running` /
  :func:`pull`
* :func:`doctor` -> :class:`DoctorReport`

CLI: ``python -m kairo.local scan|recommend|plan|doctor`` (JSON output).
"""

from __future__ import annotations

from kairo.local.catalog import CATALOG, Recommendation, classify, recommend
from kairo.local.doctor import DoctorReport, doctor
from kairo.local.hardware import GPU, HardwareReport, Probe, scan
from kairo.local.installer import (
    InstallPlan,
    ensure_running,
    execute_plan,
    plan_install,
    pull,
)
from kairo.local.ollama import OllamaClient, OllamaError

__all__ = [
    "CATALOG",
    "DoctorReport",
    "GPU",
    "HardwareReport",
    "InstallPlan",
    "OllamaClient",
    "OllamaError",
    "Probe",
    "Recommendation",
    "classify",
    "doctor",
    "ensure_running",
    "execute_plan",
    "plan_install",
    "pull",
    "recommend",
    "scan",
]

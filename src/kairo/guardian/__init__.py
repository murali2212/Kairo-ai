"""Kairo Guardian: safety and permissions (docs/KAIRO_SPEC.md section 6.10).

Every action is judged by :meth:`Guardian.authorize` (pure, sub-millisecond)
before it runs and recorded with :meth:`Guardian.record` afterwards
(hash-chained audit log + undo journal). ``panic()`` halts everything.

Public API::

    from kairo.guardian import build_guardian, confirmation_satisfied, assess_content

    guardian = build_guardian(rules_path=..., audit_path=..., journal_path=...)
    decision = guardian.authorize(action)
    if decision.decision is Decision.CONFIRM:
        ok = confirmation_satisfied(decision, via_click=..., speaker_verified=...)
"""

from __future__ import annotations

from kairo.guardian.audit import AuditLog, ChainStatus
from kairo.guardian.content import assess_content
from kairo.guardian.engine import Guardian, build_guardian
from kairo.guardian.journal import UndoJournal
from kairo.guardian.policy import confirmation_satisfied
from kairo.guardian.rules import Rule, RulesError, RuleSet, load_rules, parse_rules
from kairo.guardian.shell_risk import ShellVerdict, analyze_shell

__all__ = [
    "AuditLog",
    "ChainStatus",
    "Guardian",
    "Rule",
    "RuleSet",
    "RulesError",
    "ShellVerdict",
    "UndoJournal",
    "analyze_shell",
    "assess_content",
    "build_guardian",
    "confirmation_satisfied",
    "load_rules",
    "parse_rules",
]

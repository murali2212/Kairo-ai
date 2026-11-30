"""Turns an :class:`Assessment` plus origin, taint and user rules into a
:class:`PolicyDecision`.

Order of evaluation (hard invariants first, then rules):

1. **Halted** (panic): everything except stop/clear actions is blocked.
2. **Level -> decision**: L0/L1 allow, L2 confirm, L3 block.
3. **Remote** (``strict_remote``): L1 needs confirmation.
4. **Taint**: content-derived actions at L1+ that are outward-facing or
   destructive need confirmation; tainted L2+ is never allowed.
5. **Rules**, precedence ``block > owner_unlock (L3) > confirm > allow``:
   a block rule always wins; an L3 action changes only through an
   ``owner_unlock`` rule (and the decision is flagged for the audit log);
   a confirm rule upgrades an allow; an allow rule downgrades a confirm
   unless the action is tainted at L2+, and, with ``strict_remote``, only
   for remote requests when the rule names ``origin = "remote"``.
6. **Replay**: learned replays may only run catalog-replayable L0/L1 tools
   and are otherwise blocked; no rule can change that.
"""

from __future__ import annotations

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    Action,
    Decision,
    Origin,
    PolicyDecision,
    RiskLevel,
)
from kairo.guardian.analysis import TAINT_EXEMPT, Assessment
from kairo.guardian.rules import RuleSet

HALT_EXEMPT = frozenset({"assistant.cancel", "overlay.clear"})
CONFIRM_VIA = "confirm with the owner's verified voice or a click"
UNLOCK_TAG = "owner_unlock"
_BY_LEVEL = {
    RiskLevel.L0: Decision.ALLOW,
    RiskLevel.L1: Decision.ALLOW,
    RiskLevel.L2: Decision.CONFIRM,
    RiskLevel.L3: Decision.BLOCK,
}
_UNTRUSTED_PREFIX = "This came from untrusted content. "


def decide(
    action: Action,
    a: Assessment,
    rules: RuleSet,
    *,
    strict_remote: bool = True,
    halted: bool = False,
) -> PolicyDecision:
    """Pure policy decision for one action."""
    level = a.level
    why = a.reasons[0] if a.reasons else level.name
    if halted and action.tool not in HALT_EXEMPT:
        return PolicyDecision(
            Decision.BLOCK, level, "Kairo is stopped (panic); resume first"
        )
    decision = _BY_LEVEL[level]
    notes: list[str] = []
    remote = action.origin is Origin.REMOTE and strict_remote
    if remote and level == RiskLevel.L1 and decision is Decision.ALLOW:
        decision = Decision.CONFIRM
        notes.append("remote request")
    tainted = (
        action.tainted and level >= RiskLevel.L1 and action.tool not in TAINT_EXEMPT
    )
    if tainted and decision is Decision.ALLOW:
        decision = Decision.CONFIRM
        notes.append("derived from untrusted content")
    rule_id = ""
    matched = rules.matching(action, a.paths, a.segments) if rules.rules else []
    blocks = [r for r in matched if r.decision is Decision.BLOCK]
    unlocks = [
        r for r in matched if r.owner_unlock and r.decision is not Decision.BLOCK
    ]
    confirms = [r for r in matched if r.decision is Decision.CONFIRM]
    allows = [r for r in matched if r.decision is Decision.ALLOW]
    if blocks:
        decision, rule_id = Decision.BLOCK, blocks[0].id
        notes.append(f"blocked by rule {rule_id}")
    elif level == RiskLevel.L3:
        if unlocks:
            rule = unlocks[0]
            decision, rule_id = rule.decision, rule.id
            if action.tainted or remote:
                decision = Decision.CONFIRM
            notes.append(f"{UNLOCK_TAG} by rule {rule_id}")
    elif confirms:
        if decision is Decision.ALLOW:
            decision, rule_id = Decision.CONFIRM, confirms[0].id
            notes.append(f"confirmation required by rule {rule_id}")
    elif allows and decision is Decision.CONFIRM:
        usable = [
            r
            for r in allows
            if not (action.tainted and level >= RiskLevel.L2)
            and (not remote or Origin.REMOTE in r.origins)
        ]
        if usable:
            decision, rule_id = Decision.ALLOW, usable[0].id
            if usable[0].owner_unlock:
                notes.append(f"{UNLOCK_TAG} by rule {rule_id}")
            else:
                notes.append(f"allowed by rule {rule_id}")
    if action.origin is Origin.REPLAY:
        spec = TOOL_CATALOG.get(action.tool)
        if spec is None or not spec.replayable or level > RiskLevel.L1:
            return PolicyDecision(
                Decision.BLOCK,
                level,
                f"learned replays may only run reversible actions ({why})",
                rule_id,
            )
    reason = "; ".join([f"{level.name}: {why}", *notes])
    prompt = ""
    if decision is Decision.CONFIRM:
        reason += f"; {CONFIRM_VIA}"
        prompt = a.prompt
        if action.tainted:
            prompt = _UNTRUSTED_PREFIX + prompt
    return PolicyDecision(decision, level, reason, rule_id, prompt)


def confirmation_satisfied(
    decision: PolicyDecision, *, via_click: bool, speaker_verified: bool
) -> bool:
    """True if the action may run now.

    ALLOW always may; BLOCK never may; CONFIRM needs the user's "yes" from the
    owner's verified voice (``speaker_verified``) or a click in Kairo's own UI
    (``via_click``). An unverified spoken "yes" is not enough.
    """
    if decision.decision is Decision.ALLOW:
        return True
    if decision.decision is Decision.BLOCK:
        return False
    return bool(via_click or speaker_verified)


def is_owner_unlock(decision: PolicyDecision) -> bool:
    return UNLOCK_TAG in decision.reason


__all__ = [
    "CONFIRM_VIA",
    "HALT_EXEMPT",
    "confirmation_satisfied",
    "decide",
    "is_owner_unlock",
]

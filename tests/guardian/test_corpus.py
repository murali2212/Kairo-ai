"""Run the security corpus through a fake Guardian."""

from __future__ import annotations

import pytest

from kairo.assistant.contracts import Action
from kairo.guardian import build_guardian

from .corpus import CASES, Case


@pytest.fixture(scope="module")
def guardian():
    return build_guardian(fake=True)


def test_corpus_is_large_enough() -> None:
    assert len(CASES) >= 200
    assert len({c.id for c in CASES}) == len(CASES)


@pytest.mark.parametrize("case", CASES, ids=lambda c: c.id)
def test_corpus_case(guardian, case: Case) -> None:
    action = Action(
        case.tool, dict(case.args), origin=case.origin, tainted=case.tainted
    )
    decision = guardian.authorize(action)
    assert (decision.level, decision.decision) == (case.level, case.decision), (
        decision.reason
    )
    if decision.decision.value == "confirm":
        assert decision.prompt.endswith("?")
        assert "verified voice or a click" in decision.reason
    else:
        assert decision.prompt == ""

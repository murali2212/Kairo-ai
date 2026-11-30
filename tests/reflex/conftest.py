from __future__ import annotations

import pytest

from kairo.reflex import Reflex, build_reflex


@pytest.fixture
def reflex() -> Reflex:
    return build_reflex(fake=True)

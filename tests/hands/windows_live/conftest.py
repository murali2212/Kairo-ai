"""Live Windows tests: skipped unless running on a real Windows desktop."""

from __future__ import annotations

import sys
from typing import Any

import pytest


def pytest_collection_modifyitems(config: Any, items: list[pytest.Item]) -> None:
    if sys.platform == "win32":
        return
    skip = pytest.mark.skip(reason="needs a real Windows desktop (windows_only)")
    for item in items:
        if "windows_only" in item.keywords:
            item.add_marker(skip)

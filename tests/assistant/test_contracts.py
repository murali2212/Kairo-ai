"""Tests for the shared assistant contracts."""

from __future__ import annotations

import subprocess
import sys
import time

from kairo.assistant import contracts as c


def test_catalog_names_are_unique_dotted_and_match_keys() -> None:
    for name, spec in c.TOOL_CATALOG.items():
        assert name == spec.name
        group, _, verb = name.partition(".")
        assert group and verb, name
        assert name == name.lower()


def test_catalog_risk_invariants() -> None:
    # Destructive or outward-facing actions must never be auto-run.
    for must_confirm in (
        "files.delete",
        "shell.run",
        "system.power",
        "extend.install_repo",
        "extend.remove",
        "keys.remove",
    ):
        assert c.TOOL_CATALOG[must_confirm].risk >= c.RiskLevel.L2, must_confirm
    # Nothing that needs confirmation is replayable without AI.
    for spec in c.TOOL_CATALOG.values():
        if spec.replayable:
            assert spec.risk <= c.RiskLevel.L1, spec.name
            assert not spec.reads_context, spec.name


def test_unknown_tool_defaults_to_consequential() -> None:
    assert c.default_risk("does.not_exist") == c.RiskLevel.L2
    assert c.spec_for("does.not_exist") is None
    assert c.default_risk("apps.open") == c.RiskLevel.L1


def test_action_ids_are_unique() -> None:
    ids = {c.Action(tool="apps.open").action_id for _ in range(1000)}
    assert len(ids) == 1000


def test_risk_ordering() -> None:
    assert c.RiskLevel.L0 < c.RiskLevel.L1 < c.RiskLevel.L2 < c.RiskLevel.L3


def test_contracts_import_is_cheap_and_stdlib_only() -> None:
    code = (
        "import sys, time; t=time.perf_counter(); import kairo.assistant.contracts; "
        "print((time.perf_counter()-t)*1000); "
        "print(','.join(m for m in ('numpy','httpx','pydantic','onnxruntime') if m in sys.modules))"
    )
    start = time.perf_counter()
    out = subprocess.run(
        [sys.executable, "-c", code], capture_output=True, text=True, check=True
    )
    assert time.perf_counter() - start < 10
    ms_line, heavy = out.stdout.strip().splitlines() + [""] * (
        2 - len(out.stdout.strip().splitlines())
    )
    assert float(ms_line) < 200, (
        ms_line
    )  # generous: includes kairo/__init__ on a cold interpreter
    assert heavy == "", f"contracts pulled heavy modules: {heavy}"

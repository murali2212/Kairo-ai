"""Tests for ``kairo assistant`` CLI commands."""

from __future__ import annotations

import asyncio
import logging
import socket

import pytest
from click.testing import CliRunner

from kairo.assistant.daemon import AssistantConfig, build_kairo
from kairo.cli import cli
from kairo.cli.assistant_cmd import _send


@pytest.fixture(autouse=True)
def _restore_logging():  # type: ignore[no-untyped-def]
    """The CLI reconfigures global loggers; undo it so other tests are unaffected."""
    names = ("kairo", "kairo.assistant", "kairo.assistant.ipc.ws")
    saved = {
        n: (logging.getLogger(n).level, list(logging.getLogger(n).handlers))
        for n in names
    }
    root = logging.getLogger()
    root_handlers = list(root.handlers)
    root_filters = {h: list(h.filters) for h in root_handlers}
    yield
    for n, (level, handlers) in saved.items():
        lg = logging.getLogger(n)
        lg.setLevel(level)
        lg.handlers[:] = handlers
    root.handlers[:] = root_handlers
    for h, filters in root_filters.items():
        h.filters[:] = filters


def _free_port() -> int:
    with socket.socket() as s:
        s.bind(("127.0.0.1", 0))
        return s.getsockname()[1]


def test_text_repl_fake(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("KAIRO_HOME", str(tmp_path))
    result = CliRunner().invoke(
        cli,
        ["--quiet", "assistant", "run", "--text", "--fake", "--no-ipc"],
        input="hello kairo\nexit\n",
    )
    assert result.exit_code == 0, result.output
    assert "Kairo: (fake fast model) You said: hello kairo" in result.output


def test_send_and_status_when_not_running(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("KAIRO_HOME", str(tmp_path))
    port = str(_free_port())
    runner = CliRunner()
    res = runner.invoke(cli, ["--quiet", "assistant", "send", "hi", "--port", port])
    assert res.exit_code == 1 and "not running" in res.output
    res = runner.invoke(cli, ["--quiet", "assistant", "status", "--port", port])
    assert res.exit_code == 1 and "not running" in res.output


def test_send_against_running_core(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("KAIRO_HOME", str(tmp_path))
    port = _free_port()
    out: dict[str, str] = {}

    async def main() -> None:
        k = build_kairo(
            fake=True,
            config=AssistantConfig(port=port, config_dir=tmp_path),
            load_subsystems=False,
        )
        await k.start()
        try:
            out["answer"] = await _send("ping me", port, 5.0)
        finally:
            await k.stop()

    asyncio.run(main())
    assert out["answer"] == "(fake fast model) You said: ping me"


@pytest.mark.asyncio
async def test_status_output(monkeypatch, tmp_path) -> None:  # type: ignore[no-untyped-def]
    monkeypatch.setenv("KAIRO_HOME", str(tmp_path))
    port = _free_port()
    k = build_kairo(
        fake=True,
        config=AssistantConfig(port=port, config_dir=tmp_path),
        load_subsystems=False,
    )
    await k.start()
    try:
        res = await asyncio.to_thread(
            CliRunner().invoke,
            cli,
            ["--quiet", "assistant", "status", "--port", str(port), "--json"],
        )
        assert res.exit_code == 0, res.output
        assert '"orb": "idle"' in res.output
        res = await asyncio.to_thread(
            CliRunner().invoke,
            cli,
            ["--quiet", "assistant", "status", "--port", str(port)],
        )
        assert "fast: fake:echo" in res.output
    finally:
        await k.stop()

"""``kairo assistant``: run the Kairo core, send it text, show its status."""

from __future__ import annotations

import asyncio
import json
import sys
from typing import Any

import click


@click.group("assistant")
def assistant() -> None:
    """Kairo assistant core (voice, brain, tools, UI protocol)."""


@assistant.command("run")
@click.option("--text", "text_mode", is_flag=True, help="Text REPL instead of audio.")
@click.option("--fake", is_flag=True, help="Use fake subsystems (no OS side effects).")
@click.option(
    "--port", type=int, default=None, help="UI protocol port (default 47821)."
)
@click.option("--no-ipc", is_flag=True, help="Do not start the UI WebSocket server.")
@click.option("--json-logs", is_flag=True, help="Log one JSON object per line.")
def run_cmd(
    text_mode: bool, fake: bool, port: int | None, no_ipc: bool, json_logs: bool
) -> None:
    """Start the Kairo core in the foreground."""
    from kairo.assistant.observability import setup_logging

    setup_logging(json_lines=json_logs)
    try:
        asyncio.run(_run(text_mode, fake, port, not no_ipc))
    except KeyboardInterrupt:
        pass


async def _run(text_mode: bool, fake: bool, port: int | None, ipc: bool) -> None:
    from kairo.assistant.daemon import AssistantConfig, build_kairo
    from kairo.assistant.fallbacks import TextVoice

    config = AssistantConfig() if fake else AssistantConfig.load()
    if port is not None:
        config.port = port
    config.ipc = ipc
    kairo = build_kairo(fake=fake, config=config)
    if kairo.status.get("voice") and kairo.status["voice"].status == "fallback":
        text_mode = True  # no audio subsystem: talk by typing
    if text_mode:
        config.voice = False
        kairo.voice = kairo.speaker.voice = TextVoice(
            lambda s: click.echo(f"Kairo: {s}")
        )
    if not text_mode:
        await kairo.run_forever()
        return
    await kairo.start()
    degraded = [k for k, v in kairo.status.items() if v.status == "fallback"]
    click.echo("Kairo text mode. Type a request, or 'exit' to quit.")
    if degraded:
        click.echo(f"(using fallbacks for: {', '.join(degraded)})")
    try:
        while True:
            try:
                line = await asyncio.to_thread(input, "you> ")
            except EOFError:
                break
            if line.strip().lower() in {"exit", "quit"}:
                break
            if line.strip():
                await kairo.ask(line)
    finally:
        await kairo.stop()


def _client(port: int | None) -> Any:
    from kairo.assistant.daemon import AssistantConfig
    from kairo.assistant.ipc_client import IPCClient

    cfg = AssistantConfig.load()
    return IPCClient(
        port=port or cfg.port, host=cfg.host, config_dir=cfg.resolved_config_dir()
    )


@assistant.command("send")
@click.argument("text")
@click.option("--port", type=int, default=None)
@click.option("--timeout", type=float, default=60.0, show_default=True)
def send_cmd(text: str, port: int | None, timeout: float) -> None:
    """Send TEXT to the running core (as if typed) and print the answer."""
    try:
        answer = asyncio.run(_send(text, port, timeout))
    except (OSError, FileNotFoundError):
        click.echo("Kairo core is not running (start it with: kairo assistant run).")
        sys.exit(1)
    except TimeoutError:
        click.echo("No answer in time.")
        sys.exit(2)
    click.echo(answer)


async def _send(text: str, port: int | None, timeout: float) -> str:
    async with _client(port) as client:
        result = await client.call("assistant.send_text", {"text": text})
        turn_id = result["turn_id"]
        loop = asyncio.get_running_loop()
        deadline = loop.time() + timeout
        while True:
            topic, payload = await client.next_event(
                timeout=max(0.01, deadline - loop.time())
            )
            if topic == "guardian.confirm_request":
                click.echo(f"[confirm] {payload.get('prompt')} (approve in the app)")
            elif topic == "brain.answer" and payload.get("turn_id") == turn_id:
                return str(payload.get("text", ""))


@assistant.command("status")
@click.option("--port", type=int, default=None)
@click.option("--json", "as_json", is_flag=True)
def status_cmd(port: int | None, as_json: bool) -> None:
    """Show the running core's state."""

    async def get() -> Any:
        async with _client(port) as client:
            return await client.call("state.get")

    try:
        state = asyncio.run(get())
    except (OSError, FileNotFoundError):
        click.echo("Kairo core is not running.")
        sys.exit(1)
    if as_json:
        click.echo(json.dumps(state, indent=2))
        return
    click.echo(f"orb: {state.get('orb')}  listening: {state.get('listening')}  ")
    click.echo(
        f"speaking: {state.get('speaking')}  tasks: {len(state.get('tasks', []))}"
    )
    for role, chain in (state.get("models") or {}).items():
        click.echo(f"  {role}: {' -> '.join(chain)}")


__all__ = ["assistant"]

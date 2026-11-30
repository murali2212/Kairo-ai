"""Install plan and execution for local models (Ollama, or llama.cpp's
``llama-server``).

:func:`plan_install` only *describes* the steps (shown to the owner and passed
through Guardian as an L2 confirmation by the caller). :func:`execute_plan`,
:func:`ensure_running` and :func:`pull` really run them through a
:class:`Runner` and :class:`~kairo.local.ollama.OllamaClient`; tests inject
fakes. Nothing here runs at import time.
"""

from __future__ import annotations

import asyncio
import logging
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from typing import Any, AsyncIterator, Callable, Literal, Protocol

from kairo.local.catalog import Recommendation
from kairo.local.ollama import OllamaClient, OllamaError, PullProgress
from kairo.models.clock import Clock

logger = logging.getLogger(__name__)

StepKind = Literal["run", "download", "start", "pull", "configure", "check"]

OLLAMA_WINDOWS_INSTALLER = "https://ollama.com/download/OllamaSetup.exe"
OLLAMA_MAC_APP = "https://ollama.com/download/Ollama.dmg"
OLLAMA_LINUX_SCRIPT = "curl -fsSL https://ollama.com/install.sh | sh"
LLAMACPP_RELEASES = "https://github.com/ggml-org/llama.cpp/releases"


@dataclass(slots=True)
class Step:
    id: str
    kind: StepKind
    title: str
    command: list[str] | None = None
    url: str = ""
    admin: bool = False
    note: str = ""
    model: str = ""


@dataclass(slots=True)
class InstallPlan:
    runtime: str  # ollama | llamacpp
    platform: str
    tier: str
    steps: list[Step] = field(default_factory=list)
    chains: dict[str, list[str]] = field(default_factory=dict)
    download_gb: float = 0.0
    notes: list[str] = field(default_factory=list)

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def plan_install(
    rec: Recommendation,
    *,
    platform: str | None = None,
    runtime: str = "ollama",
    have_ollama: bool | None = None,
    have_winget: bool | None = None,
    which: Callable[[str], str | None] = shutil.which,
) -> InstallPlan:
    """Explicit steps to get the recommended models running locally."""
    platform = platform or sys.platform
    if runtime == "llamacpp":
        return _plan_llamacpp(rec, platform, which)
    have_ollama = which("ollama") is not None if have_ollama is None else have_ollama
    plan = InstallPlan(
        "ollama",
        platform,
        rec.tier,
        chains=rec.chains("ollama"),
        download_gb=rec.download_gb,
        notes=list(rec.notes),
    )
    if not have_ollama:
        if platform == "win32":
            winget = which("winget") is not None if have_winget is None else have_winget
            if winget:
                plan.steps.append(
                    Step(
                        "install-ollama",
                        "run",
                        "Install Ollama with winget",
                        [
                            "winget",
                            "install",
                            "--id",
                            "Ollama.Ollama",
                            "-e",
                            "--accept-source-agreements",
                            "--accept-package-agreements",
                        ],
                        note="Official Ollama package from the winget community repo.",
                    )
                )
            else:
                plan.steps.append(
                    Step(
                        "install-ollama",
                        "download",
                        "Download and run the Ollama installer",
                        url=OLLAMA_WINDOWS_INSTALLER,
                        note="Official installer; no admin rights needed.",
                    )
                )
        elif platform == "darwin":
            plan.steps.append(
                Step(
                    "install-ollama",
                    "download",
                    "Download the Ollama app",
                    url=OLLAMA_MAC_APP,
                    note="Open the .dmg and move Ollama to Applications.",
                )
            )
        else:
            plan.steps.append(
                Step(
                    "install-ollama",
                    "run",
                    "Install Ollama with the official script",
                    ["sh", "-c", OLLAMA_LINUX_SCRIPT],
                    admin=True,
                    note="The script installs a systemd service (uses sudo).",
                )
            )
    plan.steps.append(
        Step(
            "start-ollama",
            "start",
            "Make sure the Ollama server runs",
            ["ollama", "serve"],
        )
    )
    for tag in rec.tags():
        plan.steps.append(
            Step(
                f"pull-{tag}",
                "pull",
                f"Download {tag}",
                ["ollama", "pull", tag],
                model=tag,
            )
        )
    plan.steps.append(
        Step(
            "configure",
            "configure",
            "Write the local role chains to kairo.toml (models.use_local)",
        )
    )
    plan.steps.append(Step("benchmark", "check", "Benchmark tokens/sec (kairo doctor)"))
    if not rec.disk_ok:
        plan.notes.append("free some disk space before pulling models")
    return plan


def _plan_llamacpp(
    rec: Recommendation, platform: str, which: Callable[[str], str | None]
) -> InstallPlan:
    plan = InstallPlan(
        "llamacpp",
        platform,
        rec.tier,
        download_gb=rec.download_gb,
        notes=list(rec.notes),
    )
    if which("llama-server") is None:
        if platform == "win32":
            plan.steps.append(
                Step(
                    "install-llamacpp",
                    "run",
                    "Install llama.cpp with winget",
                    ["winget", "install", "--id", "ggml.llamacpp", "-e"],
                    url=LLAMACPP_RELEASES,
                    note="Or download a CUDA/Vulkan build from the releases page.",
                )
            )
        elif platform == "darwin":
            plan.steps.append(
                Step(
                    "install-llamacpp",
                    "run",
                    "Install llama.cpp",
                    ["brew", "install", "llama.cpp"],
                )
            )
        else:
            plan.steps.append(
                Step(
                    "install-llamacpp",
                    "download",
                    "Download a llama.cpp release build",
                    url=LLAMACPP_RELEASES,
                )
            )
    fast = rec.roles.get("fast")
    if fast is None or not fast.gguf:
        plan.notes.append(
            "no GGUF mapping for the recommended model; pick one on "
            "Hugging Face and pass -hf <repo>:<quant>"
        )
        return plan
    plan.steps.append(
        Step(
            "start-llama-server",
            "start",
            f"Serve {fast.tag} with llama-server",
            [
                "llama-server",
                "-hf",
                fast.gguf,
                "--port",
                "8080",
                "-ngl",
                "99",
                "--jinja",
            ],
            note="Downloads the GGUF on first start; --jinja enables tool calling.",
            model=fast.gguf,
        )
    )
    plan.chains = {"fast": [f"llamacpp:{fast.gguf.split(':')[0]}"]}
    return plan


# ---------------------------------------------------------------------------
# Execution
# ---------------------------------------------------------------------------


class Runner(Protocol):
    async def run(self, cmd: list[str]) -> tuple[int, str]: ...

    def spawn(self, cmd: list[str]) -> None: ...


class SubprocessRunner:
    """Real runner: async subprocesses; ``spawn`` detaches (no console window)."""

    async def run(self, cmd: list[str]) -> tuple[int, str]:
        proc = await asyncio.create_subprocess_exec(
            *cmd, stdout=asyncio.subprocess.PIPE, stderr=asyncio.subprocess.STDOUT
        )
        out, _ = await proc.communicate()
        return int(proc.returncode or 0), out.decode("utf-8", "replace")

    def spawn(self, cmd: list[str]) -> None:
        kw: dict[str, Any] = {
            "stdin": subprocess.DEVNULL,
            "stdout": subprocess.DEVNULL,
            "stderr": subprocess.DEVNULL,
        }
        if sys.platform == "win32":
            kw["creationflags"] = 0x00000008 | 0x08000000  # DETACHED | NO_WINDOW
        else:
            kw["start_new_session"] = True
        subprocess.Popen(cmd, **kw)  # noqa: S603 - fixed argv


async def ensure_running(
    client: OllamaClient,
    *,
    runner: Runner | None = None,
    clock: Clock | None = None,
    timeout: float = 30.0,
    interval: float = 0.5,
) -> bool:
    """True when the server answers; starts ``ollama serve`` once if needed."""
    clock = clock or Clock()
    try:
        await client.version()
        return True
    except OllamaError:
        pass
    if runner is None:
        return False
    runner.spawn(["ollama", "serve"])
    deadline = clock.now() + timeout
    while clock.now() < deadline:
        await clock.sleep(interval)
        try:
            await client.version()
            return True
        except OllamaError:
            continue
    return False


async def pull(model: str, client: OllamaClient) -> AsyncIterator[PullProgress]:
    """Stream ``/api/pull`` progress for *model*."""
    async for p in client.pull(model):
        yield p


@dataclass(slots=True)
class StepResult:
    id: str
    ok: bool
    detail: str = ""


async def execute_plan(
    plan: InstallPlan,
    *,
    runner: Runner,
    client: OllamaClient,
    on_progress: Callable[[str, PullProgress], None] | None = None,
    clock: Clock | None = None,
) -> list[StepResult]:
    """Run an Ollama plan. Stops at the first failed step. ``download`` steps
    are not automated (the owner runs the official installer) and are reported
    as not done. ``configure``/``check`` are left to the caller (models
    switcher, doctor)."""
    results: list[StepResult] = []
    for step in plan.steps:
        if step.kind == "run" and step.command:
            rc, out = await runner.run(step.command)
            results.append(StepResult(step.id, rc == 0, out.strip()[-300:]))
        elif step.kind == "download":
            results.append(StepResult(step.id, False, f"download and run {step.url}"))
        elif step.kind == "start":
            ok = await ensure_running(client, runner=runner, clock=clock)
            results.append(
                StepResult(step.id, ok, "" if ok else "server not reachable")
            )
        elif step.kind == "pull":
            try:
                last = ""
                async for p in pull(step.model, client):
                    last = p.status
                    if on_progress:
                        on_progress(step.model, p)
                results.append(StepResult(step.id, last == "success", last))
            except OllamaError as exc:
                results.append(StepResult(step.id, False, str(exc)))
        else:
            results.append(StepResult(step.id, True, "left to the caller"))
        if not results[-1].ok:
            break
    return results


__all__ = [
    "InstallPlan",
    "Runner",
    "Step",
    "StepResult",
    "SubprocessRunner",
    "ensure_running",
    "execute_plan",
    "plan_install",
    "pull",
]

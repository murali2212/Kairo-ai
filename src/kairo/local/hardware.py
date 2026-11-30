"""Hardware scan for local models: CPU, RAM, disk, GPUs (vendor/model/VRAM),
CUDA and DirectML availability.

Sources, best first:

* NVIDIA: NVML (``pynvml`` from ``nvidia-ml-py``), then ``nvidia-smi`` CSV.
* Windows, all vendors: ``Get-CimInstance Win32_VideoController``. Its
  ``AdapterRAM`` is a uint32 capped at 4 GB, so dedicated VRAM comes from the
  display-class registry value ``HardwareInformation.qwMemorySize`` (REG_QWORD;
  older drivers store ``HardwareInformation.MemorySize`` as DWORD/binary).
* Apple silicon: unified memory (about two thirds usable by the GPU).

Every external call goes through a :class:`Probe` so the parsing is tested from
fixture outputs; nothing here raises on missing tools.
"""

from __future__ import annotations

import json
import logging
import os
import platform
import re
import shutil
import subprocess
import sys
from dataclasses import asdict, dataclass, field
from pathlib import Path
from typing import Any, Callable

logger = logging.getLogger(__name__)

MB = 1024 * 1024
_ADAPTER_RAM_CAP = 0xFFF00000  # values at/above this are the uint32 ceiling
_VENDOR_IDS = {
    "10de": "nvidia",
    "1002": "amd",
    "1022": "amd",
    "8086": "intel",
    "1414": "microsoft",
    "5143": "qualcomm",
}
_INTEGRATED = re.compile(
    r"(uhd|iris|hd graphics|radeon\(tm\) graphics|radeon graphics$|vega \d+ graphics"
    r"|adreno|arc\(tm\) graphics$|780m|760m|680m|890m|880m)",
    re.IGNORECASE,
)

PS_VIDEO = (
    "Get-CimInstance Win32_VideoController | Select-Object Name, AdapterRAM, "
    "DriverVersion, AdapterCompatibility, PNPDeviceID | ConvertTo-Json -Compress"
)
PS_REGISTRY = (
    "Get-ItemProperty -Path 'HKLM:\\SYSTEM\\ControlSet001\\Control\\Class\\"
    "{4d36e968-e325-11ce-bfc1-08002be10318}\\0*' -ErrorAction SilentlyContinue | "
    "Select-Object DriverDesc, 'HardwareInformation.qwMemorySize', "
    "'HardwareInformation.MemorySize' | ConvertTo-Json -Compress"
)
PS_CPU = "(Get-CimInstance Win32_Processor | Select-Object -First 1).Name"


@dataclass(slots=True)
class GPU:
    vendor: str  # nvidia | amd | intel | apple | qualcomm | unknown
    name: str
    vram_mb: int | None  # dedicated VRAM; None = unknown
    driver: str = ""
    source: str = ""  # nvml | nvidia-smi | registry | cim | apple
    integrated: bool = False
    vram_exact: bool = True  # False when only a capped/estimated value is known


@dataclass(slots=True)
class HardwareReport:
    os: str
    arch: str
    cpu: str
    cores_physical: int
    cores_logical: int
    ram_total_mb: int
    ram_available_mb: int
    disk_free_mb: int
    disk_path: str
    gpus: list[GPU] = field(default_factory=list)
    cuda: dict[str, Any] = field(default_factory=lambda: {"available": False})
    directml: dict[str, Any] = field(default_factory=lambda: {"available": False})
    notes: list[str] = field(default_factory=list)

    @property
    def best_gpu(self) -> GPU | None:
        """The GPU with the most dedicated VRAM (discrete preferred)."""
        usable = [g for g in self.gpus if g.vendor != "microsoft"]
        if not usable:
            return None
        return max(usable, key=lambda g: (not g.integrated, g.vram_mb or 0))

    def to_dict(self) -> dict[str, Any]:
        d = asdict(self)
        best = self.best_gpu
        d["best_gpu"] = asdict(best) if best else None
        return d


# ---------------------------------------------------------------------------
# Probe (all side effects)
# ---------------------------------------------------------------------------


def _host_onnx_providers() -> list[str] | None:
    try:
        import onnxruntime  # type: ignore[import-not-found]
    except ImportError:
        return None
    return list(onnxruntime.get_available_providers())


class Probe:
    """Side-effect boundary. Tests replace ``run``/``nvml``/``platform`` etc."""

    def __init__(
        self,
        *,
        sys_platform: str | None = None,
        run: Callable[[list[str]], str | None] | None = None,
        nvml: Any = None,
        psutil_mod: Any = None,
        exists: Callable[[str], bool] | None = None,
        disk_path: str | None = None,
        machine: str | None = None,
        onnx_providers: Callable[[], list[str] | None] | None = None,
    ) -> None:
        self.platform = sys_platform or sys.platform
        # Only consult this Python's onnxruntime when probing this machine; a
        # simulated platform must not see the host's packages.
        self._onnx = onnx_providers or (
            _host_onnx_providers if sys_platform is None else (lambda: None)
        )
        self._run = run
        self._nvml = nvml
        self._psutil = psutil_mod
        self.exists = exists or os.path.exists
        self.disk_path = disk_path or str(Path.home())
        self.machine = machine or platform.machine()

    def run(self, cmd: list[str]) -> str | None:
        if self._run is not None:
            return self._run(cmd)
        if shutil.which(cmd[0]) is None:
            return None
        try:
            out = subprocess.run(  # noqa: S603 - fixed argv, no shell
                cmd, capture_output=True, text=True, timeout=15, check=False
            )
        except (OSError, subprocess.SubprocessError):
            return None
        return out.stdout if out.returncode == 0 else None

    def powershell(self, script: str) -> str | None:
        return self.run(
            ["powershell", "-NoProfile", "-NonInteractive", "-Command", script]
        )

    def onnx_providers(self) -> list[str] | None:
        """ONNX Runtime execution providers, or None if onnxruntime is absent."""
        return self._onnx()

    def nvml(self) -> Any:
        if self._nvml is not None:
            return self._nvml
        try:
            import pynvml
        except ImportError:
            return None
        return pynvml

    def psutil(self) -> Any:
        if self._psutil is not None:
            return self._psutil
        import psutil

        return psutil


# ---------------------------------------------------------------------------
# Parsers (pure)
# ---------------------------------------------------------------------------


def _int(value: str) -> int | None:
    try:
        return int(float(value.strip()))
    except (ValueError, AttributeError):
        return None


def parse_nvidia_smi_csv(text: str) -> list[GPU]:
    """``nvidia-smi --query-gpu=index,name,memory.total,driver_version
    --format=csv,noheader,nounits``."""
    gpus: list[GPU] = []
    for line in text.splitlines():
        parts = [p.strip() for p in line.split(",")]
        if len(parts) < 3 or parts[0].lower() == "index":
            continue
        idx_offset = 1 if parts[0].isdigit() else 0
        name = parts[idx_offset]
        mem = _int(parts[idx_offset + 1]) if len(parts) > idx_offset + 1 else None
        driver = parts[idx_offset + 2] if len(parts) > idx_offset + 2 else ""
        gpus.append(
            GPU(
                "nvidia",
                name,
                mem,
                "" if driver.startswith("[") else driver,
                "nvidia-smi",
                vram_exact=mem is not None,
            )
        )
    return gpus


def parse_cuda_version(text: str) -> str | None:
    m = re.search(r"CUDA Version:\s*([\d.]+)", text or "")
    return m.group(1) if m else None


def _json_list(text: str | None) -> list[dict[str, Any]]:
    if not text or not text.strip():
        return []
    try:
        data = json.loads(text)
    except json.JSONDecodeError:
        return []
    if isinstance(data, dict):
        data = [data]
    return [d for d in data if isinstance(d, dict)] if isinstance(data, list) else []


def vendor_of(name: str, pnp: str = "", compat: str = "") -> str:
    m = re.search(r"VEN_([0-9A-Fa-f]{4})", pnp or "")
    if m and m.group(1).lower() in _VENDOR_IDS:
        return _VENDOR_IDS[m.group(1).lower()]
    text = f"{name} {compat}".lower()
    for word, vendor in (
        ("nvidia", "nvidia"),
        ("geforce", "nvidia"),
        ("quadro", "nvidia"),
        ("radeon", "amd"),
        ("amd", "amd"),
        ("advanced micro", "amd"),
        ("intel", "intel"),
        ("qualcomm", "qualcomm"),
        ("adreno", "qualcomm"),
        ("microsoft", "microsoft"),
    ):
        if word in text:
            return vendor
    return "unknown"


def parse_registry_memory(text: str | None) -> dict[str, int]:
    """DriverDesc -> dedicated VRAM bytes from the display-class registry keys."""
    out: dict[str, int] = {}
    for entry in _json_list(text):
        desc = str(entry.get("DriverDesc") or "").strip()
        if not desc:
            continue
        value = entry.get("HardwareInformation.qwMemorySize")
        if value in (None, "", 0):
            value = entry.get("HardwareInformation.MemorySize")
        size = _bytes_value(value)
        if size:
            out[desc] = max(size, out.get(desc, 0))
    return out


def _bytes_value(value: Any) -> int | None:
    if isinstance(value, bool):
        return None
    if isinstance(value, (int, float)) and value > 0:
        return int(value)
    if isinstance(value, list) and value and all(isinstance(b, int) for b in value):
        return int.from_bytes(bytes(b & 0xFF for b in value), "little") or None
    if isinstance(value, str):
        return _int(value)
    return None


def parse_video_controllers(text: str | None, registry: dict[str, int]) -> list[GPU]:
    gpus: list[GPU] = []
    for c in _json_list(text):
        name = str(c.get("Name") or "").strip()
        if not name:
            continue
        vendor = vendor_of(
            name,
            str(c.get("PNPDeviceID") or ""),
            str(c.get("AdapterCompatibility") or ""),
        )
        if vendor == "microsoft":  # Basic Render / Remote Display adapters
            continue
        reg = registry.get(name)
        ram = c.get("AdapterRAM")
        if reg:
            vram, exact, source = reg // MB, True, "registry"
        elif isinstance(ram, (int, float)) and ram > 0:
            ram_int = int(ram) & 0xFFFFFFFF
            vram, exact, source = ram_int // MB, ram_int < _ADAPTER_RAM_CAP, "cim"
        else:
            vram, exact, source = None, False, "cim"
        gpus.append(
            GPU(
                vendor,
                name,
                vram,
                str(c.get("DriverVersion") or ""),
                source,
                integrated=bool(_INTEGRATED.search(name)),
                vram_exact=exact,
            )
        )
    return gpus


def nvml_gpus(nvml: Any) -> tuple[list[GPU], str | None]:
    """GPUs and the driver's CUDA version via NVML. Empty when NVML fails."""
    try:
        nvml.nvmlInit()
    except Exception as exc:  # noqa: BLE001 - NVMLError_LibraryNotFound et al.
        logger.debug("NVML unavailable: %s", exc)
        return [], None
    gpus: list[GPU] = []
    cuda: str | None = None
    try:
        driver = _text(nvml.nvmlSystemGetDriverVersion())
        try:
            v = int(nvml.nvmlSystemGetCudaDriverVersion())
            cuda = f"{v // 1000}.{(v % 1000) // 10}"
        except Exception:  # noqa: BLE001 - old drivers
            cuda = None
        for i in range(int(nvml.nvmlDeviceGetCount())):
            h = nvml.nvmlDeviceGetHandleByIndex(i)
            mem = nvml.nvmlDeviceGetMemoryInfo(h)
            gpus.append(
                GPU(
                    "nvidia",
                    _text(nvml.nvmlDeviceGetName(h)),
                    int(mem.total) // MB,
                    driver,
                    "nvml",
                )
            )
    except Exception as exc:  # noqa: BLE001
        logger.debug("NVML query failed: %s", exc)
    finally:
        try:
            nvml.nvmlShutdown()
        except Exception:  # noqa: BLE001
            pass
    return gpus, cuda


def _text(value: Any) -> str:
    return value.decode("utf-8", "replace") if isinstance(value, bytes) else str(value)


# ---------------------------------------------------------------------------
# scan
# ---------------------------------------------------------------------------


def _cpu_name(probe: Probe) -> str:
    if probe.platform == "win32":
        out = probe.powershell(PS_CPU)
        if out and out.strip():
            return out.strip().splitlines()[0]
    if probe.platform.startswith("linux"):
        try:
            for line in Path("/proc/cpuinfo").read_text().splitlines():
                if line.startswith("model name"):
                    return line.split(":", 1)[1].strip()
        except OSError:
            pass
    if probe.platform == "darwin":
        out = probe.run(["sysctl", "-n", "machdep.cpu.brand_string"])
        if out and out.strip():
            return out.strip()
    return platform.processor() or "unknown"


def _directml(probe: Probe, gpus: list[GPU]) -> dict[str, Any]:
    if probe.platform != "win32":
        return {"available": False, "reason": "DirectML is Windows-only"}
    provs = probe.onnx_providers()
    if provs is not None:
        return {
            "available": "DmlExecutionProvider" in provs,
            "reason": "onnxruntime",
            "providers": provs,
        }
    root = os.environ.get("SystemRoot", r"C:\Windows")
    has_dll = probe.exists(os.path.join(root, "System32", "DirectML.dll"))
    has_gpu = any(g.vendor in ("nvidia", "amd", "intel", "qualcomm") for g in gpus)
    return {
        "available": bool(has_dll and has_gpu),
        "reason": "DirectML.dll present with a DirectX 12 GPU"
        if has_dll and has_gpu
        else (
            "no DirectML.dll (Windows 10 1903+ needed)"
            if not has_dll
            else "no DirectX 12 GPU found"
        ),
    }


def scan(probe: Probe | None = None) -> HardwareReport:
    """Detect hardware. Never raises for missing tools; see ``notes``."""
    probe = probe or Probe()
    ps = probe.psutil()
    vm = ps.virtual_memory()
    try:
        disk_free = int(ps.disk_usage(probe.disk_path).free) // MB
    except OSError:
        disk_free = 0
    report = HardwareReport(
        os=probe.platform,
        arch=probe.machine,
        cpu=_cpu_name(probe),
        cores_physical=int(ps.cpu_count(logical=False) or 0),
        cores_logical=int(ps.cpu_count(logical=True) or 0),
        ram_total_mb=int(vm.total) // MB,
        ram_available_mb=int(vm.available) // MB,
        disk_free_mb=disk_free,
        disk_path=probe.disk_path,
    )
    gpus: list[GPU] = []
    cuda: str | None = None
    nvml = probe.nvml()
    if nvml is not None:
        gpus, cuda = nvml_gpus(nvml)
    if not gpus:
        out = probe.run(
            [
                "nvidia-smi",
                "--query-gpu=index,name,memory.total,driver_version",
                "--format=csv,noheader,nounits",
            ]
        )
        if out:
            gpus = parse_nvidia_smi_csv(out)
            cuda = parse_cuda_version(probe.run(["nvidia-smi"]) or "")
    if probe.platform == "win32":
        registry = parse_registry_memory(probe.powershell(PS_REGISTRY))
        for g in parse_video_controllers(probe.powershell(PS_VIDEO), registry):
            if g.vendor == "nvidia" and any(x.vendor == "nvidia" for x in gpus):
                continue  # NVML/nvidia-smi already reported it precisely
            gpus.append(g)
            if not g.vram_exact:
                report.notes.append(
                    f"VRAM of {g.name} is uncertain (Win32 AdapterRAM caps at 4 GB)"
                )
    elif probe.platform == "darwin" and probe.machine == "arm64":
        gpus.append(
            GPU(
                "apple",
                "Apple silicon GPU",
                int(report.ram_total_mb * 0.66),
                source="apple",
                integrated=False,
                vram_exact=False,
            )
        )
        report.notes.append("Apple silicon: unified memory, ~66% usable as VRAM")
    report.gpus = gpus
    report.cuda = {
        "available": bool(cuda) and any(g.vendor == "nvidia" for g in gpus),
        "version": cuda,
    }
    report.directml = _directml(probe, gpus)
    if not gpus:
        report.notes.append("no GPU detected: local models will run on the CPU")
    return report


__all__ = [
    "GPU",
    "HardwareReport",
    "PS_REGISTRY",
    "PS_VIDEO",
    "Probe",
    "nvml_gpus",
    "parse_cuda_version",
    "parse_nvidia_smi_csv",
    "parse_registry_memory",
    "parse_video_controllers",
    "scan",
    "vendor_of",
]

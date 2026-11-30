"""Hardware scan parsing from fixture outputs (nvidia-smi CSV, PowerShell JSON,
registry values, NVML mocks) and tier/recommendation tables."""

from __future__ import annotations

import json
import types

import pytest
from hypothesis import given
from hypothesis import strategies as st

from kairo.local.catalog import CATALOG, TIERS, classify, recommend
from kairo.local.hardware import (
    GPU,
    PS_REGISTRY,
    PS_VIDEO,
    HardwareReport,
    Probe,
    nvml_gpus,
    parse_cuda_version,
    parse_nvidia_smi_csv,
    parse_registry_memory,
    parse_video_controllers,
    scan,
    vendor_of,
)

GB = 1024**3

NVIDIA_SMI_CSV = (
    "0, NVIDIA GeForce RTX 4070 Laptop GPU, 8188, 551.86\n"
    "1, NVIDIA RTX A6000, 49140, 551.86\n"
    "bad line\n"
)
NVIDIA_SMI_HEADER = (
    "| NVIDIA-SMI 551.86   Driver Version: 551.86   CUDA Version: 12.4 |"
)

# Get-CimInstance Win32_VideoController | ConvertTo-Json (AdapterRAM capped)
CIM_JSON = json.dumps(
    [
        {
            "Name": "AMD Radeon RX 7900 XTX",
            "AdapterRAM": 4293918720,
            "DriverVersion": "31.0.24027.1012",
            "AdapterCompatibility": "Advanced Micro Devices, Inc.",
            "PNPDeviceID": "PCI\\VEN_1002&DEV_744C&SUBSYS_0E3A1002",
        },
        {
            "Name": "Intel(R) UHD Graphics 770",
            "AdapterRAM": 1073741824,
            "DriverVersion": "31.0.101.4502",
            "AdapterCompatibility": "Intel Corporation",
            "PNPDeviceID": "PCI\\VEN_8086&DEV_4680",
        },
        {
            "Name": "Microsoft Basic Render Driver",
            "AdapterRAM": 0,
            "PNPDeviceID": "ROOT\\BasicRender",
        },
        {
            "Name": "NVIDIA GeForce RTX 3060",
            "AdapterRAM": 4293918720,
            "PNPDeviceID": "PCI\\VEN_10DE&DEV_2503",
        },
    ]
)
REG_JSON = json.dumps(
    [
        {
            "DriverDesc": "AMD Radeon RX 7900 XTX",
            "HardwareInformation.qwMemorySize": 25753026560,
        },
        {
            "DriverDesc": "Intel(R) UHD Graphics 770",
            "HardwareInformation.qwMemorySize": None,
            "HardwareInformation.MemorySize": [0, 0, 0, 8],
        },  # REG_BINARY little-endian
        {"DriverDesc": "", "HardwareInformation.qwMemorySize": 1},
    ]
)


def test_parse_nvidia_smi() -> None:
    gpus = parse_nvidia_smi_csv(NVIDIA_SMI_CSV)
    assert [(g.name, g.vram_mb, g.driver) for g in gpus] == [
        ("NVIDIA GeForce RTX 4070 Laptop GPU", 8188, "551.86"),
        ("NVIDIA RTX A6000", 49140, "551.86"),
    ]
    na = parse_nvidia_smi_csv("0, Tesla T4, [N/A], [N/A]")[0]
    assert na.vram_mb is None and na.driver == "" and not na.vram_exact
    assert parse_cuda_version(NVIDIA_SMI_HEADER) == "12.4"
    assert parse_cuda_version("") is None


def test_registry_beats_capped_adapter_ram() -> None:
    reg = parse_registry_memory(REG_JSON)
    assert reg == {
        "AMD Radeon RX 7900 XTX": 25753026560,
        "Intel(R) UHD Graphics 770": 134217728,
    }
    gpus = {g.name: g for g in parse_video_controllers(CIM_JSON, reg)}
    assert "Microsoft Basic Render Driver" not in gpus
    amd = gpus["AMD Radeon RX 7900 XTX"]
    assert (amd.vendor, amd.vram_mb, amd.source, amd.vram_exact) == (
        "amd",
        24560,
        "registry",
        True,
    )
    intel = gpus["Intel(R) UHD Graphics 770"]
    assert intel.integrated and intel.vendor == "intel"
    nv = gpus["NVIDIA GeForce RTX 3060"]
    assert nv.source == "cim" and not nv.vram_exact and nv.vram_mb == 4095


def test_single_object_json_and_garbage() -> None:
    one = json.dumps({"Name": "AMD Radeon(TM) Graphics", "AdapterRAM": 536870912})
    (g,) = parse_video_controllers(one, {})
    assert g.integrated and g.vram_mb == 512 and g.vram_exact
    assert parse_video_controllers("not json", {}) == []
    assert parse_video_controllers("", {}) == []
    assert parse_registry_memory(None) == {}
    assert parse_registry_memory(
        json.dumps(
            {"DriverDesc": "X", "HardwareInformation.qwMemorySize": "8589934592"}
        )
    ) == {"X": 8589934592}


@pytest.mark.parametrize(
    ("name", "pnp", "vendor"),
    [
        ("GeForce GTX 1650", "", "nvidia"),
        ("Radeon RX 6600", "", "amd"),
        ("Intel Arc A770", "", "intel"),
        ("Mystery", "PCI\\VEN_10DE&DEV_1", "nvidia"),
        ("Qualcomm Adreno X1-85", "", "qualcomm"),
        ("Thing", "", "unknown"),
    ],
)
def test_vendor_of(name: str, pnp: str, vendor: str) -> None:
    assert vendor_of(name, pnp) == vendor


@given(st.text(max_size=200))
def test_parsers_never_raise(text: str) -> None:
    parse_nvidia_smi_csv(text)
    parse_video_controllers(text, {})
    parse_registry_memory(text)


def _nvml(
    fail_init: bool = False, cuda: int | Exception = 12040
) -> types.SimpleNamespace:
    def init() -> None:
        if fail_init:
            raise RuntimeError("NVML Shared Library Not Found")

    def cuda_v() -> int:
        if isinstance(cuda, Exception):
            raise cuda
        return cuda

    return types.SimpleNamespace(
        nvmlInit=init,
        nvmlShutdown=lambda: None,
        nvmlSystemGetDriverVersion=lambda: b"560.94",
        nvmlSystemGetCudaDriverVersion=cuda_v,
        nvmlDeviceGetCount=lambda: 1,
        nvmlDeviceGetHandleByIndex=lambda i: i,
        nvmlDeviceGetName=lambda h: "NVIDIA GeForce RTX 4090",
        nvmlDeviceGetMemoryInfo=lambda h: types.SimpleNamespace(total=24 * GB),
    )


def test_nvml_mock() -> None:
    gpus, cuda = nvml_gpus(_nvml())
    assert cuda == "12.4"
    assert (gpus[0].name, gpus[0].vram_mb, gpus[0].driver) == (
        "NVIDIA GeForce RTX 4090",
        24576,
        "560.94",
    )
    assert nvml_gpus(_nvml(fail_init=True)) == ([], None)
    assert nvml_gpus(_nvml(cuda=RuntimeError("old")))[1] is None


class _PS:
    def __init__(self, total_gb: float = 32, free_gb: float = 200) -> None:
        self.total, self.free = total_gb, free_gb

    def virtual_memory(self):  # noqa: ANN201
        return types.SimpleNamespace(total=int(self.total * GB), available=int(8 * GB))

    def disk_usage(self, path: str):  # noqa: ANN201
        return types.SimpleNamespace(free=int(self.free * GB))

    def cpu_count(self, logical: bool = True) -> int:
        return 16 if logical else 8


def _windows_probe(outputs: dict, *, nvml=None, dll=True) -> Probe:  # noqa: ANN001
    def run(cmd: list[str]) -> str | None:
        key = cmd[-1] if cmd[0] == "powershell" else " ".join(cmd)
        for k, v in outputs.items():
            if k in key:
                return v
        return None

    return Probe(
        sys_platform="win32",
        run=run,
        nvml=nvml,
        psutil_mod=_PS(),
        exists=lambda p: dll and p.endswith("DirectML.dll"),
        disk_path="C:\\",
        machine="AMD64",
    )


def test_scan_windows_amd_via_registry() -> None:
    probe = _windows_probe(
        {
            PS_VIDEO: CIM_JSON,
            PS_REGISTRY: REG_JSON,
            "Win32_Processor": "AMD Ryzen 9 7950X\n",
        },
        nvml=_nvml(fail_init=True),
    )
    hw = scan(probe)
    assert hw.cpu == "AMD Ryzen 9 7950X" and hw.cores_logical == 16
    assert hw.ram_total_mb == 32768 and hw.disk_free_mb == 204800
    assert hw.best_gpu.name == "AMD Radeon RX 7900 XTX"
    assert hw.directml["available"] is True and hw.cuda["available"] is False
    assert any("uncertain" in n for n in hw.notes)  # the RTX 3060 via capped CIM
    assert hw.to_dict()["best_gpu"]["vram_mb"] == 24560
    assert classify(hw)[0] == "T3"


def test_scan_windows_nvidia_nvml_dedupes_cim() -> None:
    probe = _windows_probe({PS_VIDEO: CIM_JSON, PS_REGISTRY: REG_JSON}, nvml=_nvml())
    hw = scan(probe)
    nv = [g for g in hw.gpus if g.vendor == "nvidia"]
    assert len(nv) == 1 and nv[0].source == "nvml"
    assert hw.cuda == {"available": True, "version": "12.4"}


def test_scan_nvidia_smi_fallback_linux_and_no_gpu() -> None:
    def run(cmd: list[str]) -> str | None:
        if cmd[0] == "nvidia-smi":
            return NVIDIA_SMI_CSV if len(cmd) > 1 else NVIDIA_SMI_HEADER
        return None

    hw = scan(
        Probe(
            sys_platform="linux", run=run, nvml=_nvml(fail_init=True), psutil_mod=_PS()
        )
    )
    assert hw.best_gpu.name == "NVIDIA RTX A6000"
    assert hw.cuda["version"] == "12.4" and hw.directml["available"] is False
    bare = scan(
        Probe(
            sys_platform="linux",
            run=lambda c: None,
            nvml=_nvml(fail_init=True),
            psutil_mod=_PS(),
        )
    )
    assert bare.gpus == [] and bare.best_gpu is None
    assert "no GPU detected" in bare.notes[-1]


def test_scan_apple_and_windows_without_dll() -> None:
    mac = scan(
        Probe(
            sys_platform="darwin",
            machine="arm64",
            run=lambda c: None,
            nvml=_nvml(fail_init=True),
            psutil_mod=_PS(total_gb=36),
        )
    )
    assert mac.best_gpu.vendor == "apple" and classify(mac)[0] == "T3"
    win = scan(_windows_probe({}, nvml=_nvml(fail_init=True), dll=False))
    assert (
        win.directml["available"] is False and "DirectML.dll" in win.directml["reason"]
    )


def _hw(
    vram_mb: int | None,
    *,
    integrated: bool = False,
    ram_gb: int = 16,
    disk_gb: int = 100,
    vendor: str = "nvidia",
    os: str = "win32",
) -> HardwareReport:
    gpus = (
        [] if vram_mb is None else [GPU(vendor, "gpu", vram_mb, integrated=integrated)]
    )
    return HardwareReport(
        os,
        "AMD64",
        "cpu",
        8,
        16,
        ram_gb * 1024,
        ram_gb * 512,
        disk_gb * 1024,
        "C:\\",
        gpus,
    )


@pytest.mark.parametrize(
    ("vram_mb", "integrated", "tier"),
    [
        (None, False, "T0"),
        (4096, False, "T0"),
        (2048, True, "T0"),
        (6144, False, "T1"),
        (8188, False, "T1"),
        (12282, False, "T2"),
        (16376, False, "T2"),
        (24564, False, "T3"),
        (49140, False, "T3"),
        (65536, True, "T0"),
    ],
)
def test_tier_table(vram_mb: int | None, integrated: bool, tier: str) -> None:
    assert classify(_hw(vram_mb, integrated=integrated))[0] == tier


@pytest.mark.parametrize("tier", ["T0", "T1", "T2", "T3"])
def test_recommend_per_tier(tier: str) -> None:
    vram = {"T0": None, "T1": 8188, "T2": 16376, "T3": 24564}[tier]
    rec = recommend(_hw(vram))
    assert rec.tier == tier
    assert {r: (m.tag if m else None) for r, m in rec.roles.items()} == TIERS[tier]
    assert rec.voice_profile in (
        "local-cpu",
        "local-gpu-small",
        "local-gpu",
        "local-gpu+talk",
    )
    assert rec.download_gb == round(sum(CATALOG[t].size_gb for t in rec.tags()), 1)
    assert rec.chains()["fast"] == [f"ollama:{TIERS[tier]['fast']}"]
    assert rec.to_dict()["tier"] == tier
    for m in rec.roles.values():
        if m and tier != "T0":
            assert m.size_gb <= max(vram / 1024 + 2, 10)


def test_recommend_notes() -> None:
    rec = recommend(_hw(None, ram_gb=4, disk_gb=1))
    assert not rec.disk_ok and any("RAM" in n for n in rec.notes)
    assert recommend(_hw(8188), tier="T3").reason.startswith("forced T3")
    assert any("AMD" in n for n in recommend(_hw(16376, vendor="amd")).notes)
    assert TIERS["T0"]["smart"] is None and recommend(_hw(None)).chains().keys() == {
        "fast"
    }

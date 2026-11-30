"""Local model catalog (Ollama tags), hardware tiers and recommendations.

Tier table (spec 6.4):

====  =====================  =========  ============  ==========  ==============
Tier  Hardware               fast       smart         vision      voice
====  =====================  =========  ============  ==========  ==============
T0    CPU only, 8-16 GB RAM  3-4B Q4    (cloud)       (cloud)     local CPU
T1    6-8 GB VRAM            7-8B Q4    14B Q4 (slow) 7B VL Q4    local GPU small
T2    12-16 GB VRAM          8B Q5      14B-24B Q4    7B VL       local GPU
T3    24 GB+ VRAM            8B Q8      32B Q4        32B VL Q4   GPU + talk mode
====  =====================  =========  ============  ==========  ==============

Download sizes are approximate (from the Ollama library pages) and are used for
disk-space checks only.
"""

from __future__ import annotations

from dataclasses import asdict, dataclass, field
from typing import Any

from kairo.local.hardware import HardwareReport


@dataclass(frozen=True, slots=True)
class LocalModel:
    tag: str  # Ollama tag
    family: str
    params_b: float
    quant: str
    size_gb: float  # approximate download / VRAM footprint
    vision: bool = False
    coder: bool = False
    gguf: str = ""  # Hugging Face "repo:quant" for llama.cpp's llama-server -hf


CATALOG: dict[str, LocalModel] = {
    m.tag: m
    for m in [
        LocalModel(
            "qwen3:4b", "qwen3", 4, "Q4_K_M", 2.6, gguf="Qwen/Qwen3-4B-GGUF:Q4_K_M"
        ),
        LocalModel("llama3.2:3b", "llama3.2", 3, "Q4_K_M", 2.0),
        LocalModel(
            "qwen3:8b", "qwen3", 8, "Q4_K_M", 5.2, gguf="Qwen/Qwen3-8B-GGUF:Q4_K_M"
        ),
        LocalModel("llama3.1:8b-instruct-q5_K_M", "llama3.1", 8, "Q5_K_M", 5.7),
        LocalModel(
            "qwen3:8b-q8_0", "qwen3", 8, "Q8_0", 8.9, gguf="Qwen/Qwen3-8B-GGUF:Q8_0"
        ),
        LocalModel(
            "qwen3:14b", "qwen3", 14, "Q4_K_M", 9.3, gguf="Qwen/Qwen3-14B-GGUF:Q4_K_M"
        ),
        LocalModel(
            "qwen3:32b", "qwen3", 32, "Q4_K_M", 20.0, gguf="Qwen/Qwen3-32B-GGUF:Q4_K_M"
        ),
        LocalModel("qwen2.5vl:7b", "qwen2.5vl", 7, "Q4_K_M", 6.0, vision=True),
        LocalModel("qwen2.5vl:32b", "qwen2.5vl", 32, "Q4_K_M", 21.0, vision=True),
        LocalModel("qwen2.5-coder:7b", "qwen2.5-coder", 7, "Q4_K_M", 4.7, coder=True),
        LocalModel("qwen2.5-coder:14b", "qwen2.5-coder", 14, "Q4_K_M", 9.0, coder=True),
        LocalModel(
            "qwen2.5-coder:32b", "qwen2.5-coder", 32, "Q4_K_M", 20.0, coder=True
        ),
    ]
}

# role -> tag (None = use cloud for that role)
TIERS: dict[str, dict[str, str | None]] = {
    "T0": {"fast": "qwen3:4b", "smart": None, "vision": None, "code": None},
    "T1": {
        "fast": "qwen3:8b",
        "smart": "qwen3:14b",
        "vision": "qwen2.5vl:7b",
        "code": "qwen2.5-coder:7b",
    },
    "T2": {
        "fast": "llama3.1:8b-instruct-q5_K_M",
        "smart": "qwen3:14b",
        "vision": "qwen2.5vl:7b",
        "code": "qwen2.5-coder:14b",
    },
    "T3": {
        "fast": "qwen3:8b-q8_0",
        "smart": "qwen3:32b",
        "vision": "qwen2.5vl:32b",
        "code": "qwen2.5-coder:32b",
    },
}
VOICE_PROFILES = {
    "T0": "local-cpu",
    "T1": "local-gpu-small",
    "T2": "local-gpu",
    "T3": "local-gpu+talk",
}
# GiB thresholds with slack for reported sizes (a "24 GB" card reports ~23.99 GiB)
_THRESHOLDS = (("T3", 23.0), ("T2", 11.5), ("T1", 5.5))


@dataclass(slots=True)
class Recommendation:
    tier: str
    vram_gb: float
    reason: str
    roles: dict[str, LocalModel | None]
    voice_profile: str
    download_gb: float
    disk_ok: bool
    notes: list[str] = field(default_factory=list)

    def chains(self, provider: str = "ollama") -> dict[str, list[str]]:
        """Role chains for ``[models.roles]`` (cloud roles are left out)."""
        return {r: [f"{provider}:{m.tag}"] for r, m in self.roles.items() if m}

    def tags(self) -> list[str]:
        return list(dict.fromkeys(m.tag for m in self.roles.values() if m))

    def to_dict(self) -> dict[str, Any]:
        return {
            "tier": self.tier,
            "vram_gb": self.vram_gb,
            "reason": self.reason,
            "roles": {r: (asdict(m) if m else None) for r, m in self.roles.items()},
            "voice_profile": self.voice_profile,
            "download_gb": self.download_gb,
            "disk_ok": self.disk_ok,
            "chains": self.chains(),
            "notes": list(self.notes),
        }


def classify(hw: HardwareReport) -> tuple[str, float, str]:
    """(tier, usable VRAM GiB, reason)."""
    gpu = hw.best_gpu
    vram = round((gpu.vram_mb or 0) / 1024, 1) if gpu else 0.0
    if gpu is None or gpu.integrated or vram <= 0:
        return "T0", 0.0, "no dedicated GPU: CPU tier"
    for tier, need in _THRESHOLDS:
        if vram >= need:
            return tier, vram, f"{gpu.name} with {vram} GB VRAM"
    return "T0", vram, f"{gpu.name} has only {vram} GB VRAM (6 GB needed for T1)"


def recommend(hw: HardwareReport, tier: str | None = None) -> Recommendation:
    """Models per role for the machine (or a forced *tier*)."""
    detected, vram, reason = classify(hw)
    tier = tier or detected
    picks = {role: (CATALOG[tag] if tag else None) for role, tag in TIERS[tier].items()}
    download = round(
        sum(
            CATALOG[t].size_gb
            for t in dict.fromkeys(tag for tag in TIERS[tier].values() if tag)
        ),
        1,
    )
    free_gb = hw.disk_free_mb / 1024
    notes: list[str] = []
    disk_ok = free_gb >= download + 2.0
    if not disk_ok:
        notes.append(f"needs ~{download} GB of disk; {free_gb:.1f} GB free")
    ram_gb = hw.ram_total_mb / 1024
    if tier == "T0" and ram_gb < 8:
        notes.append(f"only {ram_gb:.1f} GB RAM: local models will be very slow")
    if tier == "T1" and picks["smart"]:
        notes.append("the 14B smart model partly runs on the CPU on 8 GB cards (slow)")
    if tier == "T0":
        notes.append("smart and vision roles stay on cloud models")
    gpu = hw.best_gpu
    if gpu and gpu.vendor == "amd" and hw.os == "win32":
        notes.append(
            "AMD on Windows: Ollama uses ROCm for supported Radeon cards; "
            "otherwise Vulkan/CPU"
        )
    return Recommendation(
        tier,
        vram,
        reason if tier == detected else f"forced {tier} ({reason})",
        picks,
        VOICE_PROFILES[tier],
        download,
        disk_ok,
        notes,
    )


__all__ = [
    "CATALOG",
    "LocalModel",
    "Recommendation",
    "TIERS",
    "VOICE_PROFILES",
    "classify",
    "recommend",
]

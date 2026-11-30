"""Provider catalog: where each model provider lives and how to talk to it.

Every entry is data, not code: base URL, auth style, the API-key name (also the
environment variable :meth:`KeyVault.import_env` reads), the wire dialect
(``openai`` chat-completions, ``anthropic`` Messages, or ``gemini``
generateContent) and what the provider supports. Model ids in
:data:`DEFAULT_ROLES` are *configurable defaults*, not truths: ``kairo models``
(:func:`kairo.models.listing.list_models`) asks each provider what it serves.

Conventions follow the platform engine layer (``kairo.engine``): OpenAI-style
``<PROVIDER>_API_KEY`` variables, ``OLLAMA_HOST`` for Ollama, and a single
trailing ``/v1`` on OpenAI-compatible base URLs.
"""

from __future__ import annotations

import os
import re
from dataclasses import dataclass, field, replace
from typing import Literal, Mapping

Dialect = Literal["openai", "anthropic", "gemini"]
AuthStyle = Literal["bearer", "x-api-key", "x-goog-api-key", "api-key", "none"]
Vision = Literal["all", "some", "none"]
ModelsEndpoint = Literal["openai", "anthropic", "gemini", "ollama", "none"]

CHAT_ROLES: tuple[str, ...] = ("fast", "smart", "vision", "code")
ROLES: tuple[str, ...] = (*CHAT_ROLES, "embed")

# Model names that usually accept images on providers whose vision support is
# model-dependent (local runtimes, aggregators).
_VISION_HINTS = re.compile(
    r"(vl\b|vl[:\-]|vision|llava|bakllava|moondream|minicpm-v|gemma3|gemma-3|"
    r"llama-4|llama4|pixtral|qwen2\.5vl|qwen3-vl|qwen2-vl|gpt-4o|gpt-4\.1|gpt-5|"
    r"claude|gemini|grok-4|grok-2-vision|granite3\.2-vision|mistral-small3\.[12])",
    re.IGNORECASE,
)


@dataclass(frozen=True, slots=True)
class ProviderSpec:
    """Static description of one model provider."""

    name: str
    label: str
    base_url: str
    dialect: Dialect
    auth: AuthStyle
    key_name: str = ""  # vault entry / env var; "" = no key
    key_required: bool = True
    alt_env: tuple[str, ...] = ()  # extra env vars accepted on import
    tools: bool = True
    vision: Vision = "none"
    local: bool = False
    models_endpoint: ModelsEndpoint = "openai"
    stream_usage: bool = False  # send stream_options.include_usage (openai dialect)
    known_models: tuple[str, ...] = ()  # used when there is no models endpoint
    extra_headers: Mapping[str, str] = field(default_factory=dict)
    host_env: str = ""  # env var that overrides base_url (e.g. OLLAMA_HOST)

    @property
    def needs_key(self) -> bool:
        return bool(self.key_name) and self.key_required

    def supports_vision(self, model: str) -> bool:
        if self.vision == "all":
            return True
        if self.vision == "none":
            return False
        return bool(_VISION_HINTS.search(model))


def _p(
    name: str,
    label: str,
    base_url: str,
    dialect: Dialect,
    auth: AuthStyle,
    key_name: str = "",
    **kw: object,
) -> ProviderSpec:
    return ProviderSpec(name, label, base_url, dialect, auth, key_name, **kw)  # type: ignore[arg-type]


PROVIDERS: dict[str, ProviderSpec] = {
    p.name: p
    for p in [
        _p(
            "openai",
            "OpenAI",
            "https://api.openai.com/v1",
            "openai",
            "bearer",
            "OPENAI_API_KEY",
            vision="all",
            stream_usage=True,
        ),
        _p(
            "anthropic",
            "Anthropic",
            "https://api.anthropic.com",
            "anthropic",
            "x-api-key",
            "ANTHROPIC_API_KEY",
            vision="all",
            models_endpoint="anthropic",
        ),
        _p(
            "google",
            "Google Gemini",
            "https://generativelanguage.googleapis.com/v1beta",
            "gemini",
            "x-goog-api-key",
            "GEMINI_API_KEY",
            alt_env=("GOOGLE_API_KEY",),
            vision="all",
            models_endpoint="gemini",
        ),
        _p(
            "groq",
            "Groq",
            "https://api.groq.com/openai/v1",
            "openai",
            "bearer",
            "GROQ_API_KEY",
            vision="some",
            stream_usage=True,
        ),
        _p(
            "cerebras",
            "Cerebras",
            "https://api.cerebras.ai/v1",
            "openai",
            "bearer",
            "CEREBRAS_API_KEY",
            stream_usage=True,
        ),
        _p(
            "openrouter",
            "OpenRouter",
            "https://openrouter.ai/api/v1",
            "openai",
            "bearer",
            "OPENROUTER_API_KEY",
            vision="some",
            stream_usage=True,
        ),
        _p(
            "deepseek",
            "DeepSeek",
            "https://api.deepseek.com",
            "openai",
            "bearer",
            "DEEPSEEK_API_KEY",
            stream_usage=True,
        ),
        _p(
            "mistral",
            "Mistral",
            "https://api.mistral.ai/v1",
            "openai",
            "bearer",
            "MISTRAL_API_KEY",
            vision="some",
        ),
        _p(
            "xai",
            "xAI",
            "https://api.x.ai/v1",
            "openai",
            "bearer",
            "XAI_API_KEY",
            vision="some",
            stream_usage=True,
        ),
        _p(
            "together",
            "Together AI",
            "https://api.together.xyz/v1",
            "openai",
            "bearer",
            "TOGETHER_API_KEY",
            vision="some",
            stream_usage=True,
        ),
        _p(
            "fireworks",
            "Fireworks AI",
            "https://api.fireworks.ai/inference/v1",
            "openai",
            "bearer",
            "FIREWORKS_API_KEY",
            vision="some",
            stream_usage=True,
        ),
        _p(
            "perplexity",
            "Perplexity",
            "https://api.perplexity.ai",
            "openai",
            "bearer",
            "PERPLEXITY_API_KEY",
            tools=False,
            models_endpoint="none",
            known_models=("sonar", "sonar-pro", "sonar-reasoning-pro"),
        ),
        # Azure OpenAI v1 API: base URL is per resource, set in config:
        # [models.providers.azure-openai] base_url = "https://<res>.openai.azure.com/openai/v1"
        _p(
            "azure-openai",
            "Azure OpenAI",
            "",
            "openai",
            "api-key",
            "AZURE_OPENAI_API_KEY",
            vision="all",
            stream_usage=True,
            host_env="AZURE_OPENAI_ENDPOINT",
        ),
        # Any OpenAI-compatible server; base_url comes from config.
        _p(
            "custom",
            "Custom OpenAI-compatible",
            "",
            "openai",
            "bearer",
            "CUSTOM_API_KEY",
            key_required=False,
            vision="some",
            host_env="CUSTOM_BASE_URL",
        ),
        _p(
            "ollama",
            "Ollama",
            "http://localhost:11434/v1",
            "openai",
            "none",
            vision="some",
            local=True,
            models_endpoint="ollama",
            stream_usage=True,
            host_env="OLLAMA_HOST",
        ),
        _p(
            "lmstudio",
            "LM Studio",
            "http://localhost:1234/v1",
            "openai",
            "none",
            vision="some",
            local=True,
            host_env="LMSTUDIO_HOST",
        ),
        _p(
            "llamacpp",
            "llama.cpp server",
            "http://localhost:8080/v1",
            "openai",
            "bearer",
            "LLAMACPP_API_KEY",
            key_required=False,
            vision="some",
            local=True,
            host_env="LLAMACPP_HOST",
        ),
        _p(
            "vllm",
            "vLLM",
            "http://localhost:8000/v1",
            "openai",
            "bearer",
            "VLLM_API_KEY",
            key_required=False,
            vision="some",
            local=True,
            stream_usage=True,
            host_env="VLLM_HOST",
        ),
    ]
}

LOCAL_PROVIDERS: tuple[str, ...] = tuple(n for n, p in PROVIDERS.items() if p.local)

# Configurable defaults (spec 6.4). Overridden by [models.roles] in kairo.toml.
DEFAULT_ROLES: dict[str, list[str]] = {
    "fast": [
        "groq:llama-3.3-70b-versatile",
        "google:gemini-2.5-flash",
        "ollama:qwen3:8b",
    ],
    "smart": ["anthropic:claude-sonnet-5-5", "openai:gpt-5", "ollama:qwen3:32b"],
    "vision": ["google:gemini-2.5-flash", "openai:gpt-5-mini", "ollama:qwen2.5vl:7b"],
    "code": ["anthropic:claude-sonnet-5-5", "deepseek:deepseek-chat"],
    "embed": ["local:bge-small"],
}

# Time-to-first-output budget per role in ms. A candidate that has not produced
# output within its budget is abandoned for the next one in the chain (spec 2:
# first spoken audio < 500 ms p50 on the cloud profile).
DEFAULT_TTFT_BUDGET_MS: dict[str, float] = {
    "fast": 1500.0,
    "smart": 6000.0,
    "vision": 5000.0,
    "code": 8000.0,
}

# Per-provider default model for a role, used when the user names only a
# provider or family ("use claude", "switch to gemini").
PROVIDER_ROLE_DEFAULTS: dict[str, dict[str, str]] = {
    "anthropic": {
        "fast": "claude-haiku-5-5",
        "smart": "claude-sonnet-5-5",
        "vision": "claude-sonnet-5-5",
        "code": "claude-sonnet-5-5",
    },
    "openai": {
        "fast": "gpt-5-mini",
        "smart": "gpt-5",
        "vision": "gpt-5-mini",
        "code": "gpt-5",
    },
    "google": {
        "fast": "gemini-2.5-flash",
        "smart": "gemini-2.5-pro",
        "vision": "gemini-2.5-flash",
        "code": "gemini-2.5-pro",
    },
    "groq": {"*": "llama-3.3-70b-versatile"},
    "cerebras": {"*": "llama-3.3-70b"},
    "openrouter": {"*": "openrouter/auto"},
    "deepseek": {"*": "deepseek-chat", "smart": "deepseek-reasoner"},
    "mistral": {
        "*": "mistral-large-latest",
        "fast": "mistral-small-latest",
        "code": "codestral-latest",
    },
    "xai": {"*": "grok-4", "fast": "grok-3-mini"},
    "together": {"*": "meta-llama/Llama-3.3-70B-Instruct-Turbo"},
    "fireworks": {"*": "accounts/fireworks/models/llama-v3p3-70b-instruct"},
    "perplexity": {"*": "sonar"},
}


def default_model_for(provider: str, role: str) -> str | None:
    table = PROVIDER_ROLE_DEFAULTS.get(provider, {})
    return table.get(role) or table.get("*")


@dataclass(frozen=True, slots=True)
class ModelRef:
    """A parsed ``provider:model`` reference."""

    provider: str
    model: str

    def __str__(self) -> str:
        return f"{self.provider}:{self.model}"


def parse_ref(ref: str) -> ModelRef:
    """Split ``"provider:model"`` on the first colon (model ids may contain colons,
    e.g. ``"ollama:qwen3:8b"``). Raises ``ValueError`` for malformed refs."""
    provider, sep, model = ref.strip().partition(":")
    if not sep or not provider or not model:
        raise ValueError(f"model reference must look like 'provider:model': {ref!r}")
    return ModelRef(provider.strip().lower(), model.strip())


def resolve_provider(
    name: str,
    overrides: Mapping[str, Mapping[str, object]] | None = None,
    env: Mapping[str, str] | None = None,
) -> ProviderSpec | None:
    """Return the effective spec for *name*, applying config overrides.

    ``overrides`` is the ``[models.providers]`` table. A name that is not in the
    catalog but has a ``base_url`` override becomes an OpenAI-compatible custom
    provider (so several custom endpoints can coexist). The ``host_env``
    variable (e.g. ``OLLAMA_HOST``) overrides the catalog base URL when no
    config override is set.
    """
    env = os.environ if env is None else env
    over = dict((overrides or {}).get(name, {}) or {})
    spec = PROVIDERS.get(name)
    if spec is None:
        if not over.get("base_url"):
            return None
        spec = replace(
            PROVIDERS["custom"],
            name=name,
            label=str(over.get("label", name)),
            key_name=f"{name.upper().replace('-', '_')}_API_KEY",
        )
    changes: dict[str, object] = {}
    base = over.get("base_url")
    if not base and spec.host_env and env.get(spec.host_env):
        base = _host_to_base(spec, env[spec.host_env])
    if base:
        changes["base_url"] = str(base).rstrip("/")
    for key in ("dialect", "auth", "key_name", "label"):
        if key in over:
            changes[key] = str(over[key])
    for key in ("tools", "key_required", "stream_usage"):
        if key in over:
            changes[key] = bool(over[key])
    if "vision" in over:
        changes["vision"] = str(over["vision"])
    if "headers" in over and isinstance(over["headers"], Mapping):
        changes["extra_headers"] = {str(k): str(v) for k, v in over["headers"].items()}
    return replace(spec, **changes) if changes else spec  # type: ignore[arg-type]


def _host_to_base(spec: ProviderSpec, host: str) -> str:
    """Turn a host env value (``OLLAMA_HOST=127.0.0.1:11434``) into a base URL."""
    host = host.strip().rstrip("/")
    if not re.match(r"^https?://", host):
        host = f"http://{host}"
    if spec.dialect == "openai" and spec.name != "azure-openai":
        if not host.endswith("/v1"):
            host = f"{host}/v1"
    return host


def origin_of(base_url: str) -> str:
    """``https://api.groq.com/openai/v1`` -> ``https://api.groq.com``."""
    m = re.match(r"^(https?://[^/]+)", base_url)
    return m.group(1) if m else base_url


__all__ = [
    "CHAT_ROLES",
    "DEFAULT_ROLES",
    "DEFAULT_TTFT_BUDGET_MS",
    "LOCAL_PROVIDERS",
    "PROVIDERS",
    "PROVIDER_ROLE_DEFAULTS",
    "ROLES",
    "ModelRef",
    "ProviderSpec",
    "default_model_for",
    "origin_of",
    "parse_ref",
    "resolve_provider",
]

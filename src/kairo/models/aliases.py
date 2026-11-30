"""Natural-language model targets -> ``provider:model`` (no AI, pure tables).

Used by :class:`kairo.models.switcher.ModelSwitcher`. Resolution order:
local/cloud keywords, exact ``provider:model``, specific aliases ("sonnet",
"gpt-4o", "flash"), families that prefer an installed local model ("llama",
"qwen"), provider names ("claude", "gemini", "groq"), then bare model ids
("claude-sonnet-4-6", "qwen3:8b").
"""

from __future__ import annotations

import re
from dataclasses import dataclass, field

from kairo.models.catalog import CHAT_ROLES, PROVIDERS, parse_ref

ROLE_PATTERNS: list[tuple[str, re.Pattern[str]]] = [
    (
        "all",
        re.compile(r"\bfor (everything|all (tasks|roles|things)|all|every task)\b"),
    ),
    (
        "smart",
        re.compile(
            r"\bfor (the )?(hard|harder|hardest|difficult|complex|tough|big|serious|"
            r"heavy|smart|reasoning|thinking|planning|research)"
            r"( tasks?| stuff| things| problems| questions| work| jobs)?\b"
        ),
    ),
    (
        "code",
        re.compile(
            r"\bfor (coding|code|programming|development|dev|software)"
            r"( tasks?| stuff| work| jobs)?\b"
        ),
    ),
    (
        "vision",
        re.compile(
            r"\bfor (vision|images?|pictures?|photos?|screenshots?|the screen|screen|"
            r"seeing|looking at (things|stuff|the screen))( tasks?| stuff)?\b"
        ),
    ),
    (
        "fast",
        re.compile(
            r"\bfor (quick|fast|simple|easy|small|everyday|chat|chatting|casual|short)"
            r"( tasks?| stuff| things| questions| answers| replies| chats)?\b"
        ),
    ),
]
_AS_ROLE = re.compile(
    r"\bas (my|the) (smart|fast|vision|coding|code|quick) (model|brain)\b"
)
_AS_ROLE_MAP = {"coding": "code", "quick": "fast"}

FILLER = {
    "switch",
    "change",
    "use",
    "using",
    "go",
    "back",
    "move",
    "set",
    "the",
    "to",
    "model",
    "models",
    "please",
    "my",
    "a",
    "an",
    "instead",
    "now",
    "kairo",
    "hey",
    "start",
    "lets",
    "let's",
    "try",
    "with",
    "run",
    "running",
    "llm",
    "ai",
    "brain",
    "over",
    "can",
    "you",
    "i",
    "want",
    "would",
    "like",
    "be",
    "of",
    "everything",
}

LOCAL_WORDS = {
    "local",
    "offline",
    "on device",
    "on-device",
    "device",
    "this pc",
    "my pc",
    "my computer",
    "computer",
    "laptop",
    "private",
    "locally",
    "on my machine",
    "machine",
    "on my laptop",
}
_LOCAL_TOKENS = {"local", "offline", "locally", "laptop", "device", "computer", "pc"}
CLOUD_WORDS = {
    "cloud",
    "online",
    "internet",
    "api",
    "apis",
    "the cloud",
    "remote",
    "cloud models",
}


@dataclass(frozen=True, slots=True)
class Alias:
    provider: str
    model: str | None = None  # None = provider default for the role
    family: str = ""  # prefer an installed local model of this family


# Specific names (checked before families/providers). Keys are normalized text.
SPECIFIC: dict[str, Alias] = {
    "sonnet": Alias("anthropic", "claude-sonnet-5-5"),
    "claude sonnet": Alias("anthropic", "claude-sonnet-5-5"),
    "opus": Alias("anthropic", "claude-opus-5-5"),
    "claude opus": Alias("anthropic", "claude-opus-5-5"),
    "haiku": Alias("anthropic", "claude-haiku-5-5"),
    "claude haiku": Alias("anthropic", "claude-haiku-5-5"),
    "fable": Alias("anthropic", "claude-fable-5-2"),
    "gpt-5": Alias("openai", "gpt-5"),
    "gpt 5": Alias("openai", "gpt-5"),
    "gpt5": Alias("openai", "gpt-5"),
    "gpt-5 mini": Alias("openai", "gpt-5-mini"),
    "gpt-5-mini": Alias("openai", "gpt-5-mini"),
    "gpt 5 mini": Alias("openai", "gpt-5-mini"),
    "gpt-4o": Alias("openai", "gpt-4o"),
    "gpt 4o": Alias("openai", "gpt-4o"),
    "gpt4o": Alias("openai", "gpt-4o"),
    "4o": Alias("openai", "gpt-4o"),
    "gpt-4o mini": Alias("openai", "gpt-4o-mini"),
    "gpt-4o-mini": Alias("openai", "gpt-4o-mini"),
    "4o mini": Alias("openai", "gpt-4o-mini"),
    "gpt-4.1": Alias("openai", "gpt-4.1"),
    "gpt 4.1": Alias("openai", "gpt-4.1"),
    "o3": Alias("openai", "o3"),
    "o3 mini": Alias("openai", "o3-mini"),
    "o3-mini": Alias("openai", "o3-mini"),
    "o4 mini": Alias("openai", "o4-mini"),
    "o4-mini": Alias("openai", "o4-mini"),
    "flash": Alias("google", "gemini-2.5-flash"),
    "gemini flash": Alias("google", "gemini-2.5-flash"),
    "flash lite": Alias("google", "gemini-2.5-flash-lite"),
    "gemini flash lite": Alias("google", "gemini-2.5-flash-lite"),
    "pro": Alias("google", "gemini-2.5-pro"),
    "gemini pro": Alias("google", "gemini-2.5-pro"),
    "r1": Alias("deepseek", "deepseek-reasoner", family="deepseek-r1"),
    "deepseek r1": Alias("deepseek", "deepseek-reasoner", family="deepseek-r1"),
    "reasoner": Alias("deepseek", "deepseek-reasoner"),
    "codestral": Alias("mistral", "codestral-latest"),
    "sonar": Alias("perplexity", "sonar"),
    "sonar pro": Alias("perplexity", "sonar-pro"),
}

# Families: an installed local model wins; otherwise the cloud fallback.
FAMILIES: dict[str, Alias] = {
    "llama": Alias("groq", "llama-3.3-70b-versatile", family="llama"),
    "qwen": Alias("openrouter", "qwen/qwen3-235b-a22b", family="qwen"),
    "mistral": Alias("mistral", None, family="mistral"),
    "mixtral": Alias("mistral", None, family="mixtral"),
    "deepseek": Alias("deepseek", None, family="deepseek"),
    "gemma": Alias("google", "gemma-3-27b-it", family="gemma"),
    "phi": Alias("", None, family="phi"),
}

PROVIDER_WORDS: dict[str, str] = {
    "claude": "anthropic",
    "anthropic": "anthropic",
    "gpt": "openai",
    "chatgpt": "openai",
    "openai": "openai",
    "open ai": "openai",
    "gemini": "google",
    "google": "google",
    "grok": "xai",
    "xai": "xai",
    "x ai": "xai",
    "groq": "groq",
    "cerebras": "cerebras",
    "openrouter": "openrouter",
    "open router": "openrouter",
    "together": "together",
    "fireworks": "fireworks",
    "perplexity": "perplexity",
    "azure": "azure-openai",
    "azure openai": "azure-openai",
    "custom": "custom",
    "ollama": "ollama",
    "lm studio": "lmstudio",
    "lmstudio": "lmstudio",
    "llama.cpp": "llamacpp",
    "llamacpp": "llamacpp",
    "llama cpp": "llamacpp",
    "vllm": "vllm",
}

_MODEL_PREFIXES: list[tuple[str, str]] = [
    ("claude-", "anthropic"),
    ("gpt-", "openai"),
    ("chatgpt-", "openai"),
    ("o1", "openai"),
    ("o3", "openai"),
    ("o4", "openai"),
    ("gemini-", "google"),
    ("grok-", "xai"),
    ("deepseek-", "deepseek"),
    ("mistral-", "mistral"),
    ("magistral-", "mistral"),
    ("ministral-", "mistral"),
    ("sonar", "perplexity"),
]


@dataclass(slots=True)
class Target:
    """What a phrase asks for."""

    kind: str  # "model" | "local" | "cloud" | "unknown"
    role: str = "all"  # fast|smart|vision|code|all
    provider: str = ""
    model: str | None = None  # None = provider default per role
    family: str = ""
    local_provider: str = ""  # "local" restricted to one runtime (ollama...)
    text: str = ""  # cleaned phrase, for messages
    candidates: list[str] = field(default_factory=list)


def normalize(text: str) -> str:
    t = text.lower().strip()
    t = re.sub(r"[“”\"'!?,;()]", " ", t)
    t = re.sub(r"(?<=\w)\.(?=\s|$)", " ", t)  # sentence periods, not "4.1"
    return re.sub(r"\s+", " ", t).strip()


def extract_role(text: str) -> tuple[str | None, str]:
    """(role or None, text without the role phrase)."""
    m = _AS_ROLE.search(text)
    if m:
        role = _AS_ROLE_MAP.get(m.group(2), m.group(2))
        return role, (text[: m.start()] + text[m.end() :]).strip()
    for role, pat in ROLE_PATTERNS:
        m = pat.search(text)
        if m:
            return role, re.sub(
                r"\s+", " ", text[: m.start()] + text[m.end() :]
            ).strip()
    return None, text


def strip_filler(text: str) -> str:
    words = [w for w in text.split(" ") if w and w not in FILLER]
    return " ".join(words)


def _phrase_lookup(text: str, table: dict[str, Alias] | dict[str, str]) -> str | None:
    """Longest table key that appears as a whole phrase in *text*."""
    best = None
    for key in table:
        if re.search(rf"(?<![\w.-]){re.escape(key)}(?![\w-])", text):
            if best is None or len(key) > len(best):
                best = key
    return best


def parse_target(text: str, role: str | None = None) -> Target:
    """Classify a spoken/typed target. *role* (from tool args) wins over a
    role phrase in the text unless it is empty or ``"all"``."""
    t = normalize(text)
    phrase_role, t = extract_role(t)
    chosen = role if role and role != "all" else (phrase_role or role or "all")
    if chosen not in (*CHAT_ROLES, "all"):
        chosen = "all"
    raw = t
    t = strip_filler(t)
    target = Target("unknown", role=chosen, text=t or raw)
    if not t:
        return target
    if t in LOCAL_WORDS or (set(t.split()) & _LOCAL_TOKENS):
        target.kind = "local"
        return target
    if t in CLOUD_WORDS or (set(t.split()) & {"cloud", "online"}):
        target.kind = "cloud"
        return target
    if ":" in t and " " not in t:
        try:
            ref = parse_ref(t)
        except ValueError:
            ref = None
        if ref is not None and (ref.provider in PROVIDERS or ref.provider == "local"):
            target.kind, target.provider, target.model = (
                "model",
                ref.provider,
                ref.model,
            )
            return target
    key = _phrase_lookup(t, SPECIFIC)
    if key:
        a = SPECIFIC[key]
        target.kind, target.provider, target.model = "model", a.provider, a.model
        target.family = a.family
        return target
    key = _phrase_lookup(t, FAMILIES)
    if key and not _phrase_lookup(t, {"llama.cpp": "", "llama cpp": ""}):
        a = FAMILIES[key]
        target.kind, target.provider, target.model = "model", a.provider, a.model
        target.family = a.family
        return target
    key = _phrase_lookup(t, PROVIDER_WORDS)
    if key:
        provider = PROVIDER_WORDS[key]
        target.kind, target.provider = "model", provider
        if PROVIDERS[provider].local:
            target.kind, target.provider = "local", ""
            target.local_provider = provider
        return target
    token = t.split(" ")[0]
    for prefix, provider in _MODEL_PREFIXES:
        if token.startswith(prefix):
            target.kind, target.provider, target.model = "model", provider, token
            return target
    if re.fullmatch(r"[\w.\-/]+:[\w.\-]+", token):  # an Ollama tag like qwen3:8b
        target.kind, target.provider, target.model = "model", "ollama", token
    return target


__all__ = [
    "Alias",
    "FAMILIES",
    "PROVIDER_WORDS",
    "SPECIFIC",
    "Target",
    "extract_role",
    "normalize",
    "parse_target",
    "strip_filler",
]

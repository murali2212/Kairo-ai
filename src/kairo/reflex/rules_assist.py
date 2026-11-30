"""Grammar rules: assistant control, chit-chat, models and keys, self-extension,
quick math and unit conversion."""

from __future__ import annotations

import re

from kairo.reflex.grammar import Ctx, Parse, Step
from kairo.reflex.mathx import spoken_math
from kairo.reflex.text import Utterance
from kairo.reflex.units import parse_conversion

# ----------------------------------------------------------- control / chat

_CANCEL = frozenset(
    "stop|stop it|stop that|cancel|cancel it|cancel that|never mind|nevermind|"
    "never mind that|forget it|forget about it|forget that|leave it|shut up|be quiet|"
    "quiet|abort|that's enough|enough|stop talking|cancel everything|stop everything|"
    "nothing|no stop|hold on|wait stop|stop stop".split("|")
)
_UNDO = frozenset(
    "undo|undo that|undo it|undo the last thing|undo last action|undo the last action|"
    "undo what you did|undo the last command|revert that|reverse that|take that back|"
    "go back to how it was|put it back".split("|")
)
_CLEAR = frozenset(
    "clear the screen|clear screen|clear the drawings|clear drawings|clear the drawing|"
    "remove the drawings|erase the drawings|clear the annotations|clear annotations|"
    "clear the overlay|remove the arrows|clear the arrows|remove the highlights|"
    "clear the highlights|wipe the drawings|clear everything on screen|"
    "clear all drawings|remove all drawings".split("|")
)
_THANKS = {
    **dict.fromkeys(
        "thanks|thank you|thank you so much|thanks a lot|thanks so much|thx|ty|"
        "thank u|thanks man|cheers|many thanks|thank you very much|thanks buddy|"
        "thanks kairo|thank you kairo|ok thanks|okay thanks|ok thank you|"
        "okay thank you|cool thanks|great thanks|perfect thanks|thanks dear|"
        "thanks a ton".split("|"),
        "You're welcome.",
    ),
    **dict.fromkeys(
        "ok|okay|cool|great|nice|perfect|got it|alright|all right|awesome|"
        "good job|well done|nice one|great job|sounds good|fine|good|okay cool|"
        "ok cool|super|fantastic|excellent|brilliant|noted".split("|"),
        "Okay.",
    ),
}


def rule_control(u: Utterance, ctx: Ctx) -> Parse | None:
    t = u.text
    if t in _CANCEL:
        return Parse(
            "assistant.cancel",
            [Step("assistant.cancel")],
            "Okay.",
            deixis_ok=True,
            compoundable=False,
        )
    if t in _UNDO:
        return Parse(
            "assistant.undo",
            [Step("assistant.undo")],
            "Undoing that.",
            deixis_ok=True,
            compoundable=False,
        )
    if t in _CLEAR:
        return Parse("overlay.clear", [Step("overlay.clear")], "Cleared.")
    if t in _THANKS:
        return Parse("chat.ack", [], _THANKS[t], compoundable=False)
    return None


# ---------------------------------------------------------------- models

_MODEL = (
    r"(?:claude(?:\s+(?:sonnet|opus|haiku))?(?:\s+\d+(?:\.\d+)?)?|"
    r"(?:sonnet|opus|haiku)(?:\s+\d+(?:\.\d+)?)?|"
    r"(?:chat\s*)?gpt(?:[\s-]*(?:\d+(?:\.\d+)?\s*o|\d+(?:\.\d+)?|oss))?"
    r"(?:\s+(?:mini|nano|pro|turbo))?|"
    r"o\s?[134](?:\s+(?:mini|pro))?|"
    r"gemini(?:\s+\d+(?:\.\d+)?)?(?:\s+(?:flash lite|flash|pro|lite))?|"
    r"llama(?:\s*\d+(?:\.\d+)?)?|mistral(?:\s+(?:large|small|medium))?|mixtral|"
    r"deep\s?seek(?:\s+(?:r1|v3|chat|coder))?|qwen(?:\s*\d+(?:\.\d+)?)?(?:\s+coder)?|"
    r"grok(?:\s+\d+)?|phi(?:\s*\d+)?|gemma(?:\s*\d+)?|kimi(?:\s+k2)?|"
    r"command\s+r(?:\s+plus)?)"
)
_ROLE_WORD = {
    **dict.fromkeys(
        "hard harder difficult complex heavy smart reasoning thinking deep "
        "serious big".split(),
        "smart",
    ),
    **dict.fromkeys(
        "quick fast simple easy small light chat chatting casual everyday".split(),
        "fast",
    ),
    **dict.fromkeys("coding code programming dev development software".split(), "code"),
    **dict.fromkeys(
        "vision screen image images picture pictures visual seeing "
        "screenshot screenshots photo photos".split(),
        "vision",
    ),
}
_ROLE_RE = "|".join(sorted(_ROLE_WORD, key=len, reverse=True))
_ROLE_PHRASE = (
    rf"(?:(?:the\s+)?(?P<{{g}}>{_ROLE_RE})(?:\s+(?:tasks?|stuff|things|work|questions|"
    r"problems|jobs|requests|mode|answers|replies))?|"
    r"(?P<{g}all>everything|all|all tasks|all of it|anything|default))"
)


def _role_phrase(group: str) -> str:
    return _ROLE_PHRASE.replace("{g}", group)


_SWITCH_RES = (
    re.compile(
        rf"^(?:switch|change|swap|move|set|put)(?:\s+(?:the|my))?(?:\s+(?P<r1>{_ROLE_RE}))?"
        rf"(?:\s+(?:model|ai|brain|llm))?\s+(?:over\s+)?to\s+(?P<model>{_MODEL})"
        rf"(?:\s+model)?(?:\s+for\s+{_role_phrase('r2')})?$"
    ),
    re.compile(
        rf"^use\s+(?P<model>{_MODEL})(?:\s+model)?(?:\s+for\s+{_role_phrase('r2')})?$"
    ),
    re.compile(
        rf"^make\s+(?P<model>{_MODEL})\s+(?:the|my)\s+(?:(?P<r1>{_ROLE_RE})\s+model|"
        r"(?P<r1all>default)(?:\s+model)?)$"
    ),
    re.compile(rf"^(?P<model>{_MODEL})\s+for\s+{_role_phrase('r2')}$"),
)
_LOCAL_RE = re.compile(
    r"^(?:(?:switch|change|go|move|swap)(?:\s+back)?\s+(?:over\s+)?to\s+(?:the\s+)?"
    r"(?:local|offline)(?:\s+(?:models?|mode|ai|llms?))?|use\s+(?:the\s+)?(?:local|offline)"
    r"\s+(?:models?|ai|llms?)(?:\s+only)?|go\s+local|(?:local|offline)\s+mode|"
    r"run\s+(?:everything\s+)?locally|(?:turn\s+on|enable)\s+(?:local|offline)\s+mode|"
    r"use\s+local)$"
)
_CLOUD_RE = re.compile(
    r"^(?:(?:switch|change|go|move|swap)(?:\s+back)?\s+(?:over\s+)?to\s+(?:the\s+)?"
    r"(?:cloud|online)(?:\s+(?:models?|mode|ai))?|use\s+(?:the\s+)?cloud(?:\s+(?:models?|ai))?"
    r"(?:\s+again)?|go\s+back\s+to\s+(?:the\s+)?cloud(?:\s+models?)?|back\s+to\s+(?:the\s+)?"
    r"cloud|cloud\s+mode|(?:turn\s+off|disable)\s+(?:local|offline)\s+mode)$"
)


def model_target(spoken: str) -> str:
    """Spoken model name -> a target string ("gpt 4 o mini" -> "gpt-4o-mini")."""
    s = spoken.strip()
    s = re.sub(r"\bchat\s*gpt\b", "gpt", s)
    s = re.sub(r"\bdeep\s+seek\b", "deepseek", s)
    s = re.sub(r"(\d)\s+o\b", r"\1o", s)
    s = re.sub(r"\bo\s+([134])\b", r"o\1", s)
    s = re.sub(r"^(sonnet|opus|haiku)\b", r"claude \1", s)
    s = re.sub(r"\bgpt\s*-\s*", "gpt ", s)
    return "-".join(s.split())


def rule_models(u: Utterance, ctx: Ctx) -> Parse | None:
    t = u.num
    if _LOCAL_RE.match(t):
        return Parse(
            "models.use_local", [Step("models.use_local")], "Switching to local models."
        )
    if _CLOUD_RE.match(t):
        return Parse(
            "models.use_cloud",
            [Step("models.use_cloud")],
            "Switching back to cloud models.",
        )
    for r in _SWITCH_RES:
        m = r.match(t)
        if not m:
            continue
        d = m.groupdict()
        role_word = d.get("r1") or d.get("r2")
        role = _ROLE_WORD[role_word] if role_word else "all"
        target = model_target(d["model"])
        args = {"target": target, "role": role}
        where = "" if role == "all" else f" for {role} tasks"
        return Parse(
            "models.switch",
            [Step("models.switch", args)],
            f"Switching to {target}{where}.",
            dict(args),
        )
    return None


# ------------------------------------------------------------------ keys

_PROVIDERS = {
    "openai": "openai",
    "open ai": "openai",
    "chatgpt": "openai",
    "chat gpt": "openai",
    "gpt": "openai",
    "anthropic": "anthropic",
    "claude": "anthropic",
    "google": "google",
    "gemini": "google",
    "google ai": "google",
    "google gemini": "google",
    "groq": "groq",
    "grok": "xai",
    "x ai": "xai",
    "xai": "xai",
    "x.ai": "xai",
    "openrouter": "openrouter",
    "open router": "openrouter",
    "deepseek": "deepseek",
    "deep seek": "deepseek",
    "mistral": "mistral",
    "together": "together",
    "together ai": "together",
    "elevenlabs": "elevenlabs",
    "eleven labs": "elevenlabs",
    "11 labs": "elevenlabs",
    "11labs": "elevenlabs",
    "deepgram": "deepgram",
    "deep gram": "deepgram",
    "cohere": "cohere",
    "perplexity": "perplexity",
    "hugging face": "huggingface",
    "huggingface": "huggingface",
    "fireworks": "fireworks",
    "cerebras": "cerebras",
    "azure": "azure",
    "azure openai": "azure",
    "cartesia": "cartesia",
    "assembly ai": "assemblyai",
    "assemblyai": "assemblyai",
}
_PROV_RE = "|".join(sorted((re.escape(p) for p in _PROVIDERS), key=len, reverse=True))
_KEY_NOUN = r"(?:api\s+)?(?:key|token|secret|credentials?|api)"
_KEY_RES = (
    re.compile(
        r"^(?:change|set|update|replace|add|set up|setup|enter|rotate|renew|reset|"
        r"put in|save|store|configure|edit|swap|give you|type in|paste)\s+"
        rf"(?:my\s+|the\s+|a\s+|an\s+|our\s+)?(?:new\s+)?(?P<p>{_PROV_RE})\s+{_KEY_NOUN}$"
    ),
    re.compile(rf"^(?:new|change)\s+(?P<p>{_PROV_RE})\s+{_KEY_NOUN}$"),
    re.compile(
        rf"^(?:i want to|i need to|let me)\s+(?:change|update|add|replace|set)"
        rf"\s+(?:my\s+|the\s+)?(?P<p>{_PROV_RE})\s+{_KEY_NOUN}$"
    ),
)
# Someone saying the key itself: "my openai key is ...".
_KEY_SPOKEN = re.compile(
    rf"^(?:here(?:'s| is)\s+)?(?:my\s+|the\s+)?(?:new\s+)?(?P<p>{_PROV_RE})\s+"
    rf"{_KEY_NOUN}"
    r"(?:\s+(?:is|=|:))?(?:\s+.*)?$"
)
SECRET_REPLY = (
    "I didn't keep that. Never say or type a key in chat. "
    "I've opened the secure key box instead."
)
SECRET_ONLY_REPLY = (
    "That looked like a secret key, so I ignored it. "
    "Use the secure key box in the dashboard to add keys."
)


def rule_keys(u: Utterance, ctx: Ctx) -> Parse | None:
    for r in _KEY_RES:
        m = r.match(u.text)
        if m:
            provider = _PROVIDERS[m.group("p")]
            return Parse(
                "keys.request",
                [Step("keys.request", {"provider": provider})],
                f"Opening the secure box for your {provider} key.",
                {"provider": provider},
                compoundable=False,
            )
    return None


def secret_parse(u: Utterance) -> Parse:
    """Utterance contained something key-like (already redacted from ``u``)."""
    m = _KEY_SPOKEN.match(u.text)
    hit = None
    for r in _KEY_RES:
        hit = hit or r.match(u.text)
    match = hit or m
    if match:
        provider = _PROVIDERS[match.group("p")]
        return Parse(
            "keys.request",
            [Step("keys.request", {"provider": provider})],
            SECRET_REPLY,
            {"provider": provider},
            compoundable=False,
        )
    return Parse("keys.leak_guard", [], SECRET_ONLY_REPLY, compoundable=False)


# -------------------------------------------------------------- extend

_REPO_URL = re.compile(
    r"(?:https?://)?(?:www\.)?github\.com/(?P<o>[A-Za-z0-9][\w.-]*)/(?P<r>[\w.-]+?)"
    r"(?:\.git)?/?(?=$|[\s?#,!]|\.(?:\s|$))",
    re.I,
)
_REPO_BARE = re.compile(
    r"(?<![\w./])(?P<o>[A-Za-z][\w.-]*)/(?P<r>[A-Za-z][\w.-]*)(?![\w/])"
)
_INSTALL = re.compile(
    r"^(?:install|add|set up|setup|get|download|grab|clone)(?:\s+the)?"
    r"(?:\s+(?:repo|repository|tool|skill|mcp server|project))?\s+<repo>"
    r"(?:\s+(?:repo|repository))?(?:\s+(?:and|then)\s+(?:use|start using|try|enable|"
    r"load|run|set up|setup|activate)\s+it)?$"
)
_INSPECT = re.compile(
    r"^(?:what can you do with|what could you do with|what is|what's|whats|what does|"
    r"tell me about|inspect|check out|look at|look into|analy[sz]e|review|"
    r"how (?:can|could|would) you use|can you use|could you use|is)"
    r"(?:\s+(?:this|the))?(?:\s+(?:repo|repository))?\s+<repo>"
    r"(?:\s+(?:do|for|about|useful|safe|safe to install|repo))?$"
)


def find_repo(raw: str, *, allow_bare: bool) -> tuple[str, str] | None:
    """(owner, repo) from a GitHub URL (or bare owner/repo) in raw text."""
    m = _REPO_URL.search(raw)
    if m is None and allow_bare:
        m = _REPO_BARE.search(raw)
    if m is None:
        return None
    repo = m.group("r").removesuffix(".git").rstrip(".")
    return m.group("o"), repo


def rule_extend(u: Utterance, ctx: Ctx) -> Parse | None:
    t = u.text
    if "/" not in t:
        return None
    lowered = _REPO_URL.sub(" <repo> ", t)
    url_form = lowered != t
    if not url_form:
        lowered = _REPO_BARE.sub(" <repo> ", t)
    lowered = " ".join(lowered.split())
    if lowered.count("<repo>") != 1:
        return None
    install = _INSTALL.match(lowered)
    inspect = _INSPECT.match(lowered) if url_form else None
    if not (install or inspect):
        return None
    found = find_repo(u.raw, allow_bare=not url_form) or find_repo(
        t, allow_bare=not url_form
    )
    if found is None:
        return None
    owner, repo = found
    url = f"https://github.com/{owner}/{repo}"
    if install:
        return Parse(
            "extend.install_repo",
            [Step("extend.install_repo", {"url": url})],
            f"Let me check {owner}/{repo} before installing it.",
            {"url": url},
            compoundable=False,
            deixis_ok=True,
        )
    return Parse(
        "extend.inspect_repo",
        [Step("extend.inspect_repo", {"url": url})],
        f"Looking at {owner}/{repo}.",
        {"url": url},
        compoundable=False,
    )


# ---------------------------------------------------------- math / units


def rule_math(u: Utterance, ctx: Ctx) -> Parse | None:
    t = u.num
    conv = parse_conversion(t)
    if conv is not None:
        return Parse(
            "answer.convert",
            [],
            conv.reply,
            {
                "value": conv.value,
                "from": conv.src.key,
                "to": conv.dst.key,
                "result": conv.result,
            },
            compoundable=False,
        )
    if not any(ch.isdigit() for ch in t):
        return None
    ans = spoken_math(t)
    if ans is not None:
        return Parse(
            "answer.math",
            [],
            ans.reply,
            {"expression": ans.expression, "result": ans.text},
            compoundable=False,
        )
    return None


__all__ = [
    "SECRET_ONLY_REPLY",
    "SECRET_REPLY",
    "find_repo",
    "model_target",
    "rule_control",
    "rule_extend",
    "rule_keys",
    "rule_math",
    "rule_models",
    "secret_parse",
]

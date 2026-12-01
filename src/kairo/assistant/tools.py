"""Tool registry, argument validation and LLM tool schemas.

``TOOL_CATALOG`` describes each parameter with a short string ("int",
"0-100", "list of paths", "optional: laptop|external|1|2", ...). This module
turns those descriptions into validation rules and JSON schemas. The catalog
has no explicit "required" flag, so the rules are: every parameter is required
unless its description starts with "optional", it is listed in
:data:`OPTIONAL_PARAMS`, or the tool takes alternatives (:data:`ANY_OF`).
"""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any, Iterable, Mapping, Sequence

from kairo.assistant.contracts import (
    TOOL_CATALOG,
    UNDO_ARG,
    ActionSpec,
    ToolProvider,
)

logger = logging.getLogger(__name__)

BUILTIN_TOOLS = frozenset({"assistant.cancel", "assistant.undo", "ui.open_dashboard"})
"""Tools the executor implements itself."""

OPTIONAL_PARAMS: Mapping[str, frozenset[str]] = {
    "windows.place": frozenset({"app"}),
    "windows.minimize": frozenset({"app"}),
    "windows.maximize": frozenset({"app"}),
    "media.play": frozenset({"service"}),
    "system.toggle": frozenset({"state"}),
    "system.screenshot": frozenset({"target"}),
    "system.info": frozenset({"what"}),
    "screen.capture": frozenset({"target"}),
    "screen.ocr": frozenset({"target"}),
    "timer.set": frozenset({"label"}),
    "notify.toast": frozenset({"body"}),
    "uia.find": frozenset({"app"}),
    "models.switch": frozenset({"role"}),
}
ANY_OF: Mapping[str, tuple[frozenset[str], ...]] = {
    "system.volume": (frozenset({"level", "delta", "mute"}),),
    "system.brightness": (frozenset({"level", "delta"}),),
    "input.click": (frozenset({"x", "element"}),),
}


class ArgumentError(ValueError):
    """Raised when tool arguments do not match the tool's parameters."""


@dataclass(frozen=True, slots=True)
class ParamRule:
    name: str
    kind: str  # int | number | percent | delta | bool | list | text
    required: bool
    description: str


def _kind(desc: str) -> str:
    d = desc.lower().removeprefix("optional:").strip()
    if d == "int":
        return "int"
    if d in {"number", "px"}:
        return "number"
    if d == "0-100":
        return "percent"
    if d == "+/-n":
        return "delta"
    if d == "bool":
        return "bool"
    if d.startswith("list of"):
        return "list"
    return "text"


def param_rules(spec: ActionSpec) -> list[ParamRule]:
    """Validation rules for every parameter of ``spec``."""
    optional = OPTIONAL_PARAMS.get(spec.name, frozenset())
    grouped = set().union(*ANY_OF.get(spec.name, ())) if spec.name in ANY_OF else set()
    rules = []
    for name, desc in spec.params.items():
        required = not (
            desc.lower().startswith("optional")
            or name in optional
            or name in grouped
            # input.click: y travels with x
            or (spec.name == "input.click" and name == "y")
        )
        rules.append(ParamRule(name, _kind(desc), required, desc))
    return rules


def _coerce(rule: ParamRule, value: Any) -> Any:
    kind = rule.kind
    if kind == "int":
        if isinstance(value, bool):
            raise ArgumentError(f"{rule.name} must be an integer")
        if isinstance(value, int):
            return value
        if isinstance(value, float) and value.is_integer():
            return int(value)
        if isinstance(value, str) and value.strip().lstrip("+-").isdigit():
            return int(value.strip())
        raise ArgumentError(f"{rule.name} must be an integer")
    if kind in {"number", "percent"}:
        if isinstance(value, bool):
            raise ArgumentError(f"{rule.name} must be a number")
        if isinstance(value, str):
            try:
                value = float(value.strip().rstrip("%"))
            except ValueError as exc:
                raise ArgumentError(f"{rule.name} must be a number") from exc
        if not isinstance(value, (int, float)):
            raise ArgumentError(f"{rule.name} must be a number")
        if kind == "percent" and not 0 <= value <= 100:
            raise ArgumentError(f"{rule.name} must be between 0 and 100")
        return int(value) if float(value).is_integer() else value
    if kind == "delta":
        if isinstance(value, bool):
            raise ArgumentError(f"{rule.name} must be a signed integer")
        if isinstance(value, (int, float)):
            return int(value)
        if isinstance(value, str):
            v = value.strip().replace(" ", "")
            if v.lstrip("+-").isdigit():
                return int(v)
        raise ArgumentError(f"{rule.name} must be a signed integer like +10 or -5")
    if kind == "bool":
        if isinstance(value, bool):
            return value
        if isinstance(value, str) and value.lower() in {"true", "false", "on", "off"}:
            return value.lower() in {"true", "on"}
        raise ArgumentError(f"{rule.name} must be true or false")
    if kind == "list":
        if isinstance(value, (list, tuple)):
            return list(value)
        if isinstance(value, str) and "path" in rule.description:
            return [value]
        raise ArgumentError(f"{rule.name} must be a list")
    # text
    if isinstance(value, str):
        return value
    if isinstance(value, (int, float)) and not isinstance(value, bool):
        return value
    raise ArgumentError(f"{rule.name} must be text")


def validate_args(spec: ActionSpec, args: Mapping[str, Any]) -> dict[str, Any]:
    """Return normalised arguments, or raise :class:`ArgumentError`."""
    if not isinstance(args, Mapping):
        raise ArgumentError("arguments must be an object")
    if UNDO_ARG in args:
        raise ArgumentError(f"{UNDO_ARG} is reserved for the executor")
    rules = {r.name: r for r in param_rules(spec)}
    unknown = sorted(set(args) - set(rules))
    if unknown:
        raise ArgumentError(
            f"unknown argument(s) for {spec.name}: {', '.join(unknown)}"
        )
    out: dict[str, Any] = {}
    for name, value in args.items():
        if value is None:
            continue
        out[name] = _coerce(rules[name], value)
    missing = [r.name for r in rules.values() if r.required and r.name not in out]
    if missing:
        raise ArgumentError(
            f"missing argument(s) for {spec.name}: {', '.join(missing)}"
        )
    for group in ANY_OF.get(spec.name, ()):
        if not group & set(out):
            raise ArgumentError(f"{spec.name} needs one of: {', '.join(sorted(group))}")
    if spec.name == "input.click" and ("x" in out) != ("y" in out):
        raise ArgumentError("input.click needs both x and y")
    return out


def validate_extension_args(
    spec: ActionSpec, args: Mapping[str, Any]
) -> dict[str, Any]:
    """Looser check for extension tools: object args, no reserved keys."""
    if not isinstance(args, Mapping):
        raise ArgumentError("arguments must be an object")
    if UNDO_ARG in args:
        raise ArgumentError(f"{UNDO_ARG} is reserved for the executor")
    if spec.params:
        unknown = sorted(set(args) - set(spec.params))
        if unknown:
            raise ArgumentError(
                f"unknown argument(s) for {spec.name}: {', '.join(unknown)}"
            )
    return dict(args)


# ---------------------------------------------------------------------------
# Registry
# ---------------------------------------------------------------------------


class ToolRegistry:
    """Maps canonical tool names to the provider that runs them."""

    def __init__(self) -> None:
        self._providers: dict[str, ToolProvider] = {}
        self._extension_specs: dict[str, ActionSpec] = {}

    def register(self, provider: ToolProvider) -> list[str]:
        """Register every spec of ``provider``. Returns the names it now owns."""
        owned = []
        try:
            specs = list(provider.specs())
        except Exception:
            logger.exception("provider %r failed to list specs", provider)
            return owned
        for spec in specs:
            name = spec.name
            if name in BUILTIN_TOOLS:
                continue
            if self._providers.get(name) is provider:
                if name not in TOOL_CATALOG:
                    self._extension_specs[name] = spec  # refreshed spec
                owned.append(name)
                continue
            if name in self._providers:
                logger.warning(
                    "tool %s already provided by %r; ignoring %r",
                    name,
                    type(self._providers[name]).__name__,
                    type(provider).__name__,
                )
                continue
            self._providers[name] = provider
            if name not in TOOL_CATALOG:
                self._extension_specs[name] = spec
            owned.append(name)
        return owned

    def refresh(self, provider: ToolProvider) -> list[str]:
        """Re-read ``provider``'s specs: add tools it now offers, drop ones it
        no longer does (installed/removed extensions). Returns what it owns."""
        try:
            current = {s.name for s in provider.specs()}
        except Exception:
            logger.exception("provider %r failed to list specs", provider)
            return []
        for name, owner in list(self._providers.items()):
            if owner is provider and name not in current:
                del self._providers[name]
                self._extension_specs.pop(name, None)
        return self.register(provider)

    def register_all(self, providers: Iterable[ToolProvider]) -> None:
        for provider in providers:
            self.register(provider)

    def provider_for(self, tool: str) -> ToolProvider | None:
        return self._providers.get(tool)

    def spec_for(self, tool: str) -> ActionSpec | None:
        """Catalog spec (authoritative) or an extension's own spec."""
        return TOOL_CATALOG.get(tool) or self._extension_specs.get(tool)

    def is_extension(self, tool: str) -> bool:
        return tool in self._extension_specs

    def available(self) -> list[str]:
        """Every tool that can run now (registered or built in)."""
        return sorted(set(self._providers) | BUILTIN_TOOLS)

    def __contains__(self, tool: str) -> bool:
        return tool in self._providers or tool in BUILTIN_TOOLS


# ---------------------------------------------------------------------------
# LLM tool schemas
# ---------------------------------------------------------------------------

_FAST_GROUPS = frozenset(
    {
        "apps",
        "windows",
        "web",
        "media",
        "system",
        "clipboard",
        "timer",
        "answer",
        "notify",
        "models",
        "keys",
        "skills",
        "assistant",
        "ui",
        "files",
        "extend",
    }
)
_FAST_EXCLUDE = frozenset(
    {
        "files.move",
        "files.copy",
        "files.write",
        "files.delete",
        "system.power",
        "extend.install_repo",
        "extend.remove",
        "keys.remove",
    }
)
_VISION_GROUPS = frozenset(
    {"screen", "overlay", "uia", "input", "apps", "windows", "web", "skills"}
)


def tools_for_role(role: str, registry: ToolRegistry) -> list[str]:
    """Role-appropriate subset of the tools that can actually run."""
    names = registry.available()
    if role == "fast":
        return [
            n
            for n in names
            if n.split(".", 1)[0] in _FAST_GROUPS
            and n not in _FAST_EXCLUDE
            and not registry.is_extension(n)
        ]
    if role == "vision":
        return [
            n
            for n in names
            if n.split(".", 1)[0] in _VISION_GROUPS
            or n in {"assistant.cancel", "ui.open_dashboard"}
        ]
    return names  # smart / code / agent: everything


def _json_type(rule: ParamRule) -> dict[str, Any]:
    if rule.kind == "int" or rule.kind == "delta":
        return {"type": "integer", "description": rule.description}
    if rule.kind in {"number", "percent"}:
        schema: dict[str, Any] = {"type": "number", "description": rule.description}
        if rule.kind == "percent":
            schema.update(minimum=0, maximum=100)
        return schema
    if rule.kind == "bool":
        return {"type": "boolean", "description": rule.description}
    if rule.kind == "list":
        item = "string" if "path" in rule.description else "object"
        return {
            "type": "array",
            "items": {"type": item},
            "description": rule.description,
        }
    return {"type": "string", "description": rule.description}


def tool_schema(spec: ActionSpec) -> dict[str, Any]:
    """Provider-neutral tool schema; ``ModelHub`` translates it per provider."""
    if spec.name in TOOL_CATALOG:
        rules = param_rules(spec)
    else:
        rules = [ParamRule(n, "text", False, d) for n, d in spec.params.items()]
    return {
        "name": spec.name,
        "description": spec.description,
        "parameters": {
            "type": "object",
            "properties": {r.name: _json_type(r) for r in rules},
            "required": [r.name for r in rules if r.required],
            "additionalProperties": False,
        },
        "risk": int(spec.risk),
    }


def schemas_for(names: Sequence[str], registry: ToolRegistry) -> list[dict[str, Any]]:
    out = []
    for name in names:
        spec = registry.spec_for(name)
        if spec is not None:
            out.append(tool_schema(spec))
    return out


__all__ = [
    "ANY_OF",
    "ArgumentError",
    "BUILTIN_TOOLS",
    "OPTIONAL_PARAMS",
    "ParamRule",
    "ToolRegistry",
    "param_rules",
    "schemas_for",
    "tool_schema",
    "tools_for_role",
    "validate_args",
    "validate_extension_args",
]

"""Kairo skill pack: bundled first-party skills, ranking, and the skills tools.

Public API
----------
* :func:`build_providers` -> ``[SkillsProvider]`` implementing ``skills.list``
  and ``skills.use`` (the assistant daemon loads it automatically).
* :func:`match_skills` -> the top skills for a request, used by
  :mod:`kairo.assistant.prompt` to inject only relevant skills.
* :func:`validate_skill_dir` -> spec and Kairo checks for one skill folder.
"""

from __future__ import annotations

import threading
from pathlib import Path
from typing import Any

from kairo.skillpack.pack import (
    SkillEntry,
    SkillPack,
    bundled_skills_dir,
    user_skills_dir,
)
from kairo.skillpack.provider import SkillsProvider
from kairo.skillpack.ranker import SkillDoc, SkillMatch, SkillRanker
from kairo.skillpack.validate import SkillValidation, validate_skill_dir

_lock = threading.Lock()
_default_pack: SkillPack | None = None


def default_pack() -> SkillPack:
    """The process-wide pack (bundled + user skills), loaded on first use."""
    global _default_pack
    if _default_pack is None:
        with _lock:
            if _default_pack is None:
                _default_pack = SkillPack.load()
    return _default_pack


def set_default_pack(pack: SkillPack | None) -> None:
    """Replace (or with ``None`` reset) the pack used by :func:`match_skills`."""
    global _default_pack
    with _lock:
        _default_pack = pack


def match_skills(
    query: str, top_k: int = 3, *, pack: SkillPack | None = None
) -> list[SkillMatch]:
    """Rank skills for ``query``; best first, at most ``top_k``.

    Each :class:`SkillMatch` carries ``name``, ``score``, ``description``,
    ``short_instructions`` (what the prompt builder injects) and ``path``.
    """
    return (pack or default_pack()).match(query, top_k=top_k)


def build_providers(
    *,
    fake: bool = False,
    skill_dirs: list[str | Path] | None = None,
    include_user: bool | None = None,
    **_: Any,
) -> list[SkillsProvider]:
    """Build the ``skills.*`` tool provider.

    Args:
        fake: Deterministic mode for tests: bundled skills only, never the
            user's installed skills.
        skill_dirs: Extra skill folders scanned after the bundled ones.
        include_user: Scan the user's installed skills (default: ``not fake``).

    The loaded pack also becomes the one :func:`match_skills` uses, so the
    prompt builder and the tools always agree.
    """
    pack = SkillPack.load(
        extra_dirs=[Path(p) for p in (skill_dirs or ())],
        include_user=(not fake) if include_user is None else include_user,
    )
    set_default_pack(pack)
    return [SkillsProvider(pack)]


__all__ = [
    "SkillDoc",
    "SkillEntry",
    "SkillMatch",
    "SkillPack",
    "SkillRanker",
    "SkillValidation",
    "SkillsProvider",
    "build_providers",
    "bundled_skills_dir",
    "default_pack",
    "match_skills",
    "set_default_pack",
    "user_skills_dir",
    "validate_skill_dir",
]

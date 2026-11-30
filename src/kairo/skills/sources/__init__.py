"""Skill source resolvers — Hermes, OpenClaw, generic GitHub."""

from kairo.skills.sources.base import ResolvedSkill, SourceResolver
from kairo.skills.sources.github import GitHubResolver
from kairo.skills.sources.hermes import HERMES_REPO_URL, HermesResolver
from kairo.skills.sources.openclaw import OPENCLAW_REPO_URL, OpenClawResolver

__all__ = [
    "GitHubResolver",
    "HERMES_REPO_URL",
    "HermesResolver",
    "OPENCLAW_REPO_URL",
    "OpenClawResolver",
    "ResolvedSkill",
    "SourceResolver",
]

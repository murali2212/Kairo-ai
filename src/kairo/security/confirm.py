"""Confirmation callbacks for tools that ask before acting (shell, file writes...).

The inherited platform paths (``kairo ask``, background agents on ``kairo serve``)
used to pass ``lambda prompt: True``, silently approving everything that asked
for confirmation. These callbacks fail closed instead.

Kairo's own assistant never uses them: its Executor asks the owner through
Guardian (a click in the chat box, or a verified voice).
"""

from __future__ import annotations

import logging
import sys

logger = logging.getLogger(__name__)


def deny_confirm(prompt: str) -> bool:
    """Unattended runs: nobody is there to approve, so the answer is no."""
    logger.warning("denied (no one to approve): %s", str(prompt)[:200])
    return False


def interactive_confirm(prompt: str) -> bool:
    """Ask on the terminal; deny when there is no terminal (pipes, services)."""
    try:
        if not sys.stdin or not sys.stdin.isatty():
            return deny_confirm(prompt)
        answer = input(f"\n{prompt}\nAllow? [y/N] ")
    except (EOFError, KeyboardInterrupt, OSError):
        return False
    return answer.strip().lower() in {"y", "yes"}


__all__ = ["deny_confirm", "interactive_confirm"]

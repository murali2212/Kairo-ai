"""Simulated Windows desktop: a faithful, deterministic test double for Hands."""

from kairo.hands.fake.backend import fake_backend
from kairo.hands.fake.sim import (
    FakeAppSpec,
    FakeDesktop,
    FakeMediaSession,
    FakeWindow,
    UiaNode,
)
from kairo.hands.fake.vfs import VirtualFS

__all__ = [
    "FakeAppSpec",
    "FakeDesktop",
    "FakeMediaSession",
    "FakeWindow",
    "UiaNode",
    "VirtualFS",
    "fake_backend",
]

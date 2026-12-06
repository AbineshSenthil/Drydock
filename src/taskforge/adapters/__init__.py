"""Pluggable repository adapter layer (Click primary + Zod/JsonCpp stubs)."""

from __future__ import annotations

from .base import HarnessRenderContext, MutationTarget, RepositoryAdapter
from .click_adapter import ClickAdapter
from .registry import get_adapter, list_adapters, register_adapter

__all__ = [
    "ClickAdapter",
    "HarnessRenderContext",
    "MutationTarget",
    "RepositoryAdapter",
    "get_adapter",
    "list_adapters",
    "register_adapter",
]

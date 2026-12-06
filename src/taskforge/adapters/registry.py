"""Adapter registry for TaskForge."""

from __future__ import annotations

from .base import RepositoryAdapter
from .click_adapter import ClickAdapter
from .stubs.jsoncpp_adapter import JsonCppAdapterStub
from .stubs.zod_adapter import ZodAdapterStub

_ADAPTERS: dict[str, RepositoryAdapter] = {
    "click": ClickAdapter(),
    "zod": ZodAdapterStub(),
    "jsoncpp": JsonCppAdapterStub(),
}


def register_adapter(adapter: RepositoryAdapter) -> None:
    _ADAPTERS[adapter.name] = adapter


def get_adapter(name: str) -> RepositoryAdapter:
    if name not in _ADAPTERS:
        available = ", ".join(sorted(_ADAPTERS))
        raise KeyError(f"Unknown repository adapter {name!r}. Available: {available}")
    return _ADAPTERS[name]


def list_adapters() -> list[str]:
    return sorted(_ADAPTERS)

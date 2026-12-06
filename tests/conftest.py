"""Shared pytest fixtures for TaskForge unit and integration tests."""

from __future__ import annotations

from pathlib import Path

import pytest

CLICK_REPO = Path(__file__).resolve().parents[2] / "click"
CLICK_8_5_1_COMMIT = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"


@pytest.fixture(scope="session")
def click_repo_path() -> Path:
    if not (CLICK_REPO / ".git").exists():
        pytest.skip(f"Local Click clone not found at {CLICK_REPO}")
    return CLICK_REPO


@pytest.fixture(scope="session")
def click_base_commit() -> str:
    return CLICK_8_5_1_COMMIT

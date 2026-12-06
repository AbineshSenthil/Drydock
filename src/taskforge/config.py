"""Configuration models and TOML profile loader for TaskForge."""

from __future__ import annotations

import json
import tomllib
import typing as t
from pathlib import Path

from pydantic import BaseModel, Field

from .models.package import HarborRuntimeLock


class HarborSettings(BaseModel):
    version: str = "0.25.0"
    default_verifier_mode: t.Literal["separate", "shared"] = "separate"
    environment_network_mode: t.Literal["no-network", "public", "allowlist"] = "public"
    verifier_network_mode: t.Literal["no-network", "public", "allowlist"] = "public"
    agent_timeout_sec: float = 900.0
    verifier_timeout_sec: float = 300.0
    build_timeout_sec: float = 300.0
    cpus: int = 2
    memory_mb: int = 2048
    storage_mb: int = 4096


class DiversitySettings(BaseModel):
    min_domain_distance: float = 1.0
    min_symbol_jaccard_distance: float = 0.70
    min_mechanism_distance: float = 1.0
    min_surface_jaccard_distance: float = 0.50
    min_semantic_distance: float = 0.65
    min_upstream_novelty_distance: float = 0.75
    min_composite_score: float = 0.80
    max_rejection_retries: int = 4


class ValidationSettings(BaseModel):
    min_mutation_score: float = 0.85
    target_mutation_score: float = 0.90
    max_timeout_ratio: float = 0.15
    max_mutants: int = 40
    docker_workers: int = 4
    random_order_seeds: list[int] = Field(default_factory=lambda: [42, 1337, 9001])
    max_repair_rounds: int = 3
    max_strengthen_rounds: int = 2
    max_counterfactual_rounds: int = 2


class LLMSettings(BaseModel):
    provider: t.Literal["auto", "anthropic", "openai", "gemini", "ollama", "claude_cli", "mock"] = "auto"
    spec_model: str = "claude-sonnet-4-20250514"
    solution_model: str = "claude-sonnet-4-20250514"
    test_model: str = "claude-sonnet-4-20250514"
    auditor_model: str = "claude-sonnet-4-20250514"
    repair_model: str = "claude-sonnet-4-20250514"
    temperature: float = 0.2
    max_budget_usd: float = 12.0
    cache_dir: str = ".taskforge/llm_cache"
    timeout_sec: float = 180.0


class FactoryConfig(BaseModel):
    adapter: str = "click"
    repo_path: str = "../click"
    repo_url: str = "https://github.com/pallets/click.git"
    base_ref: str = "8.5.1"
    base_commit: str = "cf19179e8e2fd54c601378cec9e0d21bb12b6fb1"
    license: str = "BSD-3-Clause"
    task_count: int = 5
    selected_domains: list[str] = Field(default_factory=lambda: ["D1", "D2", "D3", "D4", "D6"])
    harbor: HarborSettings = Field(default_factory=HarborSettings)
    diversity: DiversitySettings = Field(default_factory=DiversitySettings)
    validation: ValidationSettings = Field(default_factory=ValidationSettings)
    llm: LLMSettings = Field(default_factory=LLMSettings)

    def resolve_repo_path(self, config_dir: Path | None = None) -> Path:
        raw = Path(self.repo_path)
        if raw.is_absolute():
            return raw
        if config_dir is not None:
            candidate = (config_dir / raw).resolve()
            if candidate.exists():
                return candidate
        return raw.resolve()


def _deep_merge(base: dict[str, t.Any], override: dict[str, t.Any]) -> dict[str, t.Any]:
    merged = dict(base)
    for k, v in override.items():
        if isinstance(v, dict) and isinstance(merged.get(k), dict):
            merged[k] = _deep_merge(merged[k], v)
        else:
            merged[k] = v
    return merged


def load_config(config_path: Path) -> FactoryConfig:
    """Load a TOML config file, resolving optional single-level `extends` inheritance."""
    path = config_path.resolve()
    data = tomllib.loads(path.read_text(encoding="utf-8"))
    extends = data.pop("extends", None)
    if extends:
        parent_path = (path.parent / extends).resolve()
        parent_data = tomllib.loads(parent_path.read_text(encoding="utf-8"))
        parent_data.pop("extends", None)
        data = _deep_merge(parent_data, data)
    return FactoryConfig.model_validate(data)


def load_runtime_lock(lock_path: Path = Path(".taskforge/runtime_lock.json")) -> HarborRuntimeLock | None:
    if not lock_path.exists():
        return None
    return HarborRuntimeLock.model_validate(json.loads(lock_path.read_text(encoding="utf-8")))


def save_runtime_lock(
    lock: HarborRuntimeLock, lock_path: Path = Path(".taskforge/runtime_lock.json")
) -> Path:
    lock_path.parent.mkdir(parents=True, exist_ok=True)
    lock_path.write_text(lock.model_dump_json(indent=2) + "\n", encoding="utf-8", newline="\n")
    return lock_path

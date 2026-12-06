"""Phase 1 tests: Click AST indexer, upstream anti-collision corpus, and Unix import gate."""

from __future__ import annotations

from pathlib import Path

from taskforge.adapters.click_adapter import ClickAdapter
from taskforge.adapters.registry import get_adapter, list_adapters
from taskforge.git_ops.worktree import LFWorktree


def test_adapter_registry_includes_click_and_stubs() -> None:
    names = list_adapters()
    assert "click" in names
    assert "zod" in names
    assert "jsoncpp" in names
    assert get_adapter("click").name == "click"


def test_click_knowledge_graph_exact_8_5_1_facts(
    click_repo_path: Path, click_base_commit: str
) -> None:
    adapter = ClickAdapter()
    with LFWorktree(click_repo_path, click_base_commit) as wt:
        kg = adapter.build_knowledge_graph(wt, click_repo_path, click_base_commit, "8.5.1")

    assert kg.base_commit == click_base_commit
    assert len(kg.modules) == 17  # 17 .py modules in src/click/ (+ py.typed marker)
    assert len(kg.public_exports) >= 60
    assert "Command" in kg.public_exports
    assert "ParamType" in kg.public_exports

    # Unix-only 26 ALLOWED_IMPORTS (Windows-only time/ctypes/msvcrt must NOT be in it!)
    assert len(kg.allowed_eager_imports_unix) == 26
    assert "time" not in kg.allowed_eager_imports_unix
    assert "ctypes" not in kg.allowed_eager_imports_unix
    assert "msvcrt" not in kg.allowed_eager_imports_unix
    assert "json" not in kg.allowed_eager_imports_unix
    assert "shlex" not in kg.allowed_eager_imports_unix
    assert "re" in kg.allowed_eager_imports_unix
    assert "collections" in kg.allowed_eager_imports_unix
    assert "typing" in kg.allowed_eager_imports_unix

    # Upstream anti-collision corpus captures post-8.5.1 PRs merged to main/stable
    assert len(kg.upstream_corpus.blocked_commits) >= 20
    prs = {c.pr_number for c in kg.upstream_corpus.blocked_commits if c.pr_number}
    assert "3866" in prs or "3877" in prs or "3896" in prs
    assert kg.graph_sha256


def test_unix_allowed_imports_gate_catches_top_level_time_and_allows_lazy_import(
    click_repo_path: Path, click_base_commit: str
) -> None:
    adapter = ClickAdapter()
    with LFWorktree(click_repo_path, click_base_commit) as wt:
        kg = adapter.build_knowledge_graph(wt, click_repo_path, click_base_commit, "8.5.1")
        allowed = set(kg.allowed_eager_imports_unix)

        # Clean baseline passes
        res_clean = adapter.check_unix_allowed_imports(wt, ["src/click/types.py"], allowed)
        assert res_clean.passed is True

        # Inject forbidden top-level `import time` (stealth Windows-pass / Linux-fail trap!)
        types_file = wt / "src" / "click" / "types.py"
        orig = types_file.read_text(encoding="utf-8")
        types_file.write_text("import time\n" + orig, encoding="utf-8", newline="\n")
        res_bad = adapter.check_unix_allowed_imports(wt, ["src/click/types.py"], allowed)
        assert res_bad.passed is False
        assert any("time" in d for d in res_bad.diagnostics)

        # Lazy import inside a function must PASS
        lazy_snippet = "\ndef _lazy_helper() -> float:\n    import time\n    return time.monotonic()\n"
        types_file.write_text(orig + lazy_snippet, encoding="utf-8", newline="\n")
        res_lazy = adapter.check_unix_allowed_imports(wt, ["src/click/types.py"], allowed)
        assert res_lazy.passed is True


def test_click_static_gates_linux_mypy_passes_on_clean_8_5_1(
    click_repo_path: Path, click_base_commit: str
) -> None:
    adapter = ClickAdapter()
    with LFWorktree(click_repo_path, click_base_commit) as wt:
        kg = adapter.build_knowledge_graph(wt, click_repo_path, click_base_commit, "8.5.1")
        results = adapter.run_repo_static_gates(wt, ["src/click/types.py"], kg)

    by_name = {g.gate_name: g for g in results}
    assert by_name["click_unix_allowed_imports"].passed is True
    assert by_name["click_ruff_check"].passed is True
    assert by_name["click_mypy_strict"].passed is True, by_name["click_mypy_strict"].diagnostics
    assert by_name["click_pyright_verifytypes"].passed is True

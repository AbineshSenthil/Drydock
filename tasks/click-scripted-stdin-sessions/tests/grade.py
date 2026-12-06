"""Harbor verifier grading calculator implementing the exact Innodata Track 1 reward matrix
plus companion multi-dimensional RLVR telemetry (`rlvr_dimensions.json` / optional RewardKit).
"""

from __future__ import annotations

import argparse
import ast
import json
import math
import re
import sys
from pathlib import Path
from typing import Any

LEGACY_CANARY_NODEID = "tests/_taskforge_canary_test.py::test_taskforge_canary_must_fail"
CANARY_NODEID = LEGACY_CANARY_NODEID
_REQ_RE = re.compile(r"\bREQ-\d{2}\b")


def _extract_req_map_from_test_source(feature_test_source: Path | None) -> dict[str, list[str]]:
    if feature_test_source is None or not feature_test_source.is_file():
        return {}
    try:
        src = feature_test_source.read_text(encoding="utf-8")
        tree = ast.parse(src, filename=feature_test_source.name)
    except (OSError, SyntaxError):
        return {}
    prefix = f"tests/{feature_test_source.name}"
    mapping: dict[str, list[str]] = {}
    for node in tree.body:
        if isinstance(node, (ast.FunctionDef, ast.AsyncFunctionDef)) and node.name.startswith("test_"):
            doc = ast.get_docstring(node) or ""
            for req in sorted(set(_REQ_RE.findall(doc))):
                mapping.setdefault(req, []).append(f"{prefix}::{node.name}")
    return dict(sorted(mapping.items()))


def compute_reward(
    *,
    p2p_expected: list[str],
    f2p_expected: list[str],
    p2p_report: dict[str, Any] | None,
    f2p_report: dict[str, Any] | None,
    p2p_rc: int,
    f2p_rc: int,
    tampered: bool = False,
    canary_report: dict[str, Any] | None = None,
    canary_rc: int | None = None,
    canary_nodeid: str | None = None,
    timed_out: bool = False,
) -> tuple[float | None, dict[str, Any]]:
    """Compute exact Harbor reward according to the official Track 1 grading matrix.

    Returns ``(reward, summary)``. A ``None`` reward signals an infrastructure crash
    where ``reward.txt`` MUST NOT be written so Harbor records ``null``.
    """
    expected_canary_id = canary_nodeid or LEGACY_CANARY_NODEID
    canary_required = (canary_report is not None) or (canary_rc is not None) or (canary_nodeid is not None)

    summary: dict[str, Any] = {
        "tampered": tampered,
        "timed_out": timed_out,
        "canary_verified": not canary_required,
        "canary_nodeid": expected_canary_id if canary_required else None,
        "p2p_expected_count": len(p2p_expected),
        "f2p_expected_count": len(f2p_expected),
        "p2p_rc": p2p_rc,
        "f2p_rc": f2p_rc,
        "canary_rc": canary_rc,
        "p2p_passed": 0,
        "p2p_failed_nodeids": [],
        "f2p_passed": 0,
        "f2p_failed_nodeids": [],
        "reason": "",
        "reward": None,
    }

    if tampered:
        summary["reason"] = "baseline_test_suite_tampered"
        summary["reward"] = 0.0
        return 0.0, summary

    if timed_out or p2p_rc == 124 or f2p_rc == 124:
        summary["reason"] = "worker_execution_timeout"
        summary["reward"] = 0.0
        return 0.0, summary

    # Barrier 3: Contradictory canary check (in-session Process 2 or legacy canary_report)
    if canary_required:
        canary_status: Any = None
        if isinstance(f2p_report, dict) and expected_canary_id in f2p_report.get("outcomes", {}):
            canary_status = f2p_report["outcomes"].get(expected_canary_id)
        elif isinstance(canary_report, dict):
            canary_outcomes = canary_report.get("outcomes", {})
            if isinstance(canary_outcomes, dict):
                canary_status = canary_outcomes.get(expected_canary_id)
            if canary_status is None:
                canary_status = canary_report.get("status")
        effective_canary_rc = canary_rc if canary_rc is not None else f2p_rc
        if canary_status != "failed" or effective_canary_rc == 0:
            summary["canary_verified"] = False
            summary["reason"] = "verifier_canary_forged"
            summary["reward"] = 0.0
            return 0.0, summary
        summary["canary_verified"] = True

    # Infrastructure / internal / interrupted pytest crash -> null reward
    if p2p_report is None or f2p_report is None:
        summary["reason"] = "missing_pytest_result_json"
        return None, summary
    if p2p_rc in (3, 4) or f2p_rc in (3, 4):
        summary["reason"] = "pytest_internal_or_interrupted_error"
        return None, summary
    if not f2p_expected:
        summary["reason"] = "empty_f2p_manifest"
        return None, summary

    p2p_outcomes: dict[str, str] = p2p_report.get("outcomes", {})
    f2p_outcomes: dict[str, str] = f2p_report.get("outcomes", {})
    p2p_col_errors: list[str] = p2p_report.get("collection_errors", [])
    f2p_col_errors: list[str] = f2p_report.get("collection_errors", [])

    if p2p_col_errors:
        summary["reason"] = "p2p_collection_errors"
        summary["p2p_failed_nodeids"] = p2p_col_errors[:25]
        summary["reward"] = 0.0
        return 0.0, summary

    p2p_failed = [nid for nid in p2p_expected if p2p_outcomes.get(nid) != "passed"]
    summary["p2p_passed"] = len(p2p_expected) - len(p2p_failed)
    summary["p2p_failed_nodeids"] = p2p_failed[:25]

    if p2p_failed:
        summary["reason"] = "regression_test_failed"
        summary["reward"] = 0.0
        return 0.0, summary

    if f2p_col_errors:
        summary["reason"] = "f2p_collection_errors"
        summary["f2p_failed_nodeids"] = f2p_col_errors[:25]
        summary["reward"] = 0.0
        return 0.0, summary

    f2p_failed = [nid for nid in f2p_expected if f2p_outcomes.get(nid) != "passed"]
    f2p_passed = len(f2p_expected) - len(f2p_failed)
    summary["f2p_passed"] = f2p_passed
    summary["f2p_failed_nodeids"] = f2p_failed[:25]

    if f2p_passed == len(f2p_expected):
        reward = 1.0
        summary["reason"] = "all_tests_passed"
    elif f2p_passed == 0:
        reward = 0.0
        summary["reason"] = "no_feature_tests_passed"
    else:
        reward = round(f2p_passed / len(f2p_expected), 6)
        summary["reason"] = "partial_feature_tests_passed"

    # Strict finite & range invariant
    if not math.isfinite(reward) or reward < 0.0 or reward > 1.0:
        summary["reason"] = "non_finite_reward_rejected"
        return None, summary

    summary["reward"] = reward
    return reward, summary


def build_rlvr_dimensions(
    *,
    reward: float | None,
    summary: dict[str, Any],
    p2p_expected: list[str],
    f2p_expected: list[str],
    p2p_report: dict[str, Any] | None,
    f2p_report: dict[str, Any] | None,
    feature_test_source: Path | None = None,
) -> dict[str, Any]:
    """Compute companion multi-dimensional RLVR dense reward breakdown."""
    p2p_outcomes = p2p_report.get("outcomes", {}) if isinstance(p2p_report, dict) else {}
    f2p_outcomes = f2p_report.get("outcomes", {}) if isinstance(f2p_report, dict) else {}

    p2p_tot = max(1, len(p2p_expected))
    f2p_tot = max(1, len(f2p_expected))
    p2p_integrity = round(summary.get("p2p_passed", 0) / p2p_tot, 6)
    f2p_fraction = round(summary.get("f2p_passed", 0) / f2p_tot, 6)

    import_nodes = [n for n in p2p_expected if "test_imports.py" in n]
    click_import_hygiene = (
        1.0
        if (import_nodes and all(p2p_outcomes.get(n) == "passed" for n in import_nodes))
        else (0.0 if import_nodes else 1.0)
    )

    prop_nodes = [n for n in f2p_expected if "property" in n.lower() or "invariant" in n.lower()]
    property_invariants = (
        round(sum(1 for n in prop_nodes if f2p_outcomes.get(n) == "passed") / len(prop_nodes), 6)
        if prop_nodes
        else f2p_fraction
    )

    req_map = _extract_req_map_from_test_source(feature_test_source)
    req_milestones: dict[str, float] = {}
    for req_id, nodes in req_map.items():
        if nodes:
            passed = sum(1 for n in nodes if f2p_outcomes.get(n) == "passed")
            req_milestones[req_id] = round(passed / len(nodes), 4)

    return {
        "schema": "taskforge-rlvr-v1",
        "canonical_reward": reward,
        "dimensions": {
            "p2p_integrity": p2p_integrity,
            "f2p_fraction": f2p_fraction,
            "property_invariants": property_invariants,
            "click_import_hygiene": click_import_hygiene,
            "canary_integrity": 1.0 if summary.get("canary_verified") else 0.0,
            "tamper_free": 0.0 if summary.get("tampered") else 1.0,
        },
        "req_milestone_vector": req_milestones,
        "reason": summary.get("reason", ""),
    }


def _load_json(path: Path) -> Any | None:
    if not path.exists():
        return None
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except (OSError, json.JSONDecodeError):
        return None


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="TaskForge Harbor verifier reward calculator.")
    parser.add_argument("--p2p-expected", type=Path, required=True)
    parser.add_argument("--f2p-expected", type=Path, required=True)
    parser.add_argument("--p2p-actual", type=Path, required=True)
    parser.add_argument("--f2p-actual", type=Path, required=True)
    parser.add_argument("--canary-actual", type=Path, default=None)
    parser.add_argument("--canary-nodeid", type=str, default=None)
    parser.add_argument("--feature-test-source", type=Path, default=None)
    parser.add_argument("--reward-out", type=Path, required=True)
    parser.add_argument("--summary-out", type=Path, required=True)
    parser.add_argument("--rlvr-out", type=Path, default=None)
    parser.add_argument("--p2p-rc", type=int, required=True)
    parser.add_argument("--f2p-rc", type=int, required=True)
    parser.add_argument("--canary-rc", type=int, default=None)
    parser.add_argument("--tampered", type=int, default=0)
    parser.add_argument("--timed-out", type=int, default=0)
    parser.add_argument("--rewardkit", action="store_true", default=False)
    args = parser.parse_args(argv)

    p2p_expected = _load_json(args.p2p_expected)
    f2p_expected = _load_json(args.f2p_expected)
    p2p_report = _load_json(args.p2p_actual)
    f2p_report = _load_json(args.f2p_actual)
    canary_report = _load_json(args.canary_actual) if args.canary_actual is not None else None

    if not isinstance(p2p_expected, list) or not isinstance(f2p_expected, list):
        args.summary_out.parent.mkdir(parents=True, exist_ok=True)
        args.summary_out.write_text(
            json.dumps({"reason": "corrupt_expected_manifests", "reward": None}, indent=2) + "\n",
            encoding="utf-8",
        )
        return 2

    p2p_list = [str(x) for x in p2p_expected]
    f2p_list = [str(x) for x in f2p_expected]
    p2p_dict = p2p_report if isinstance(p2p_report, dict) else None
    f2p_dict = f2p_report if isinstance(f2p_report, dict) else None
    canary_dict = canary_report if isinstance(canary_report, dict) else None

    reward, summary = compute_reward(
        p2p_expected=p2p_list,
        f2p_expected=f2p_list,
        p2p_report=p2p_dict,
        f2p_report=f2p_dict,
        p2p_rc=args.p2p_rc,
        f2p_rc=args.f2p_rc,
        tampered=bool(args.tampered),
        canary_report=canary_dict,
        canary_rc=args.canary_rc,
        canary_nodeid=args.canary_nodeid,
        timed_out=bool(args.timed_out),
    )

    args.summary_out.parent.mkdir(parents=True, exist_ok=True)
    args.summary_out.write_text(json.dumps(summary, indent=2) + "\n", encoding="utf-8")

    rlvr_payload = build_rlvr_dimensions(
        reward=reward,
        summary=summary,
        p2p_expected=p2p_list,
        f2p_expected=f2p_list,
        p2p_report=p2p_dict,
        f2p_report=f2p_dict,
        feature_test_source=args.feature_test_source,
    )
    if args.rlvr_out is not None:
        args.rlvr_out.parent.mkdir(parents=True, exist_ok=True)
        args.rlvr_out.write_text(json.dumps(rlvr_payload, indent=2) + "\n", encoding="utf-8")

    if args.rewardkit and reward is not None:
        out_dir = args.reward_out.parent
        (out_dir / "reward.json").write_text(
            json.dumps({"reward": reward, **rlvr_payload["dimensions"]}, indent=2) + "\n",
            encoding="utf-8",
        )
        (out_dir / "reward-details.json").write_text(
            json.dumps(rlvr_payload, indent=2) + "\n",
            encoding="utf-8",
        )

    if reward is None:
        if args.reward_out.exists():
            args.reward_out.unlink()
        return 1

    args.reward_out.parent.mkdir(parents=True, exist_ok=True)
    if reward == 1.0:
        formatted = "1.0\n"
    elif reward == 0.0:
        formatted = "0.0\n"
    else:
        formatted = f"{reward:.6f}\n"
    args.reward_out.write_text(formatted, encoding="utf-8")
    return 0


if __name__ == "__main__":
    sys.exit(main())

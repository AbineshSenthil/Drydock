"""Minimal zero-dependency pytest plugin recording exact per-nodeid outcomes via private pipe or JSON."""

from __future__ import annotations

import json
import os
from pathlib import Path
from typing import Any

_FAILURE_PRIORITY = {"error", "failed"}


class _NodeIdCollector:
    def __init__(
        self,
        *,
        out_path: Path | None = None,
        out_fd: int | None = None,
        nonce: str | None = None,
    ) -> None:
        self.out_path = out_path
        self.out_fd = out_fd
        self.nonce = nonce or ""
        self.outcomes: dict[str, str] = {}
        self.collection_errors: list[str] = []

    def _record_outcome(self, nodeid: str, status: str) -> None:
        # Duplicate-nodeid failure preservation: once a node fails or errors, never overwrite with passed.
        prev = self.outcomes.get(nodeid)
        if prev in _FAILURE_PRIORITY and status not in _FAILURE_PRIORITY:
            return
        self.outcomes[nodeid] = status

    def pytest_collectreport(self, report: Any) -> None:
        if report.failed:
            self.collection_errors.append(str(report.nodeid))

    def pytest_runtest_logreport(self, report: Any) -> None:
        nodeid = str(report.nodeid)
        wasxfail = hasattr(report, "wasxfail")
        if report.when == "call":
            if report.passed:
                self._record_outcome(nodeid, "xpassed" if wasxfail else "passed")
            elif report.failed:
                self._record_outcome(nodeid, "failed")
            elif report.skipped:
                self._record_outcome(nodeid, "xfailed" if wasxfail else "skipped")
        elif report.when == "setup":
            if report.failed:
                self._record_outcome(nodeid, "error")
            elif report.skipped:
                self._record_outcome(nodeid, "xfailed" if wasxfail else "skipped")
        elif report.when == "teardown" and report.failed:
            self._record_outcome(nodeid, "error")

    def pytest_sessionfinish(self, session: Any, exitstatus: int) -> None:
        payload = {
            "exitstatus": int(exitstatus),
            "collection_errors": self.collection_errors,
            "outcomes": self.outcomes,
        }
        serialized = json.dumps(payload, indent=2, sort_keys=True) + "\n"
        if self.out_fd is not None:
            framed = f"\n__TF_BEGIN_{self.nonce}__\n{serialized}__TF_END_{self.nonce}__\n"
            raw = framed.encode("utf-8")
            written = 0
            while written < len(raw):
                written += os.write(self.out_fd, raw[written:])
            try:
                os.close(self.out_fd)
            except OSError:
                pass
        elif self.out_path is not None:
            self.out_path.parent.mkdir(parents=True, exist_ok=True)
            self.out_path.write_text(serialized, encoding="utf-8")


def pytest_addoption(parser: Any) -> None:
    parser.addoption(
        "--tf-results",
        action="store",
        default=None,
        help="Output JSON path for TaskForge exact nodeid outcomes.",
    )
    parser.addoption(
        "--tf-fd",
        action="store",
        type=int,
        default=None,
        help="Inherited write file descriptor for root-parent private pipe reporting.",
    )
    parser.addoption(
        "--tf-nonce",
        action="store",
        default=None,
        help="Per-run cryptographic boundary nonce for framed pipe reporting.",
    )


def pytest_configure(config: Any) -> None:
    config.addinivalue_line("markers", "req: Requirement traceability tag")
    out_fd = config.getoption("--tf-fd")
    nonce = config.getoption("--tf-nonce")
    out_path = config.getoption("--tf-results")
    if out_fd is not None:
        config.pluginmanager.register(
            _NodeIdCollector(out_fd=int(out_fd), nonce=str(nonce or "")),
            name="taskforge_nodeid_collector",
        )
    elif out_path:
        config.pluginmanager.register(
            _NodeIdCollector(out_path=Path(out_path)),
            name="taskforge_nodeid_collector",
        )

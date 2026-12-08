"""Vercel Python ASGI entrypoint for Drydock's live interactive web prototype."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from taskforge.dashboard.app import create_app  # noqa: E402

app = create_app(
    state_db=Path(tempfile.gettempdir()) / "drydock_state.db",
    tasks_root=ROOT / "tasks",
    evidence_root=ROOT / "evidence",
    knowledge_graph_path=ROOT / ".taskforge" / "knowledge_graph.json",
    examples_root=ROOT / "examples" / "generalization_proof",
)

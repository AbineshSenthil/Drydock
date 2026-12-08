"""Vercel Python ASGI entrypoint for Drydock's live interactive web prototype."""

from __future__ import annotations

import sys
import tempfile
from pathlib import Path
from typing import Any
from urllib.parse import parse_qsl, urlencode

ROOT = Path(__file__).resolve().parent.parent
SRC_DIR = ROOT / "src"
if str(SRC_DIR) not in sys.path:
    sys.path.insert(0, str(SRC_DIR))

from taskforge.dashboard.app import create_app  # noqa: E402

_inner_app = create_app(
    state_db=Path(tempfile.gettempdir()) / "drydock_state.db",
    tasks_root=ROOT / "tasks",
    evidence_root=ROOT / "evidence",
    knowledge_graph_path=ROOT / ".taskforge" / "knowledge_graph.json",
    examples_root=ROOT / "examples" / "generalization_proof",
)


class _VercelPathRestoreASGI:
    """Restore the original request path when Vercel rewrites `/(.*)` -> `/api/index?__path=/$1`."""

    def __init__(self, inner: Any) -> None:
        self._inner = inner

    async def __call__(self, scope: dict[str, Any], receive: Any, send: Any) -> None:
        if scope.get("type") in {"http", "websocket"}:
            path = str(scope.get("path", "/"))
            qs_bytes: bytes = scope.get("query_string", b"")
            if qs_bytes:
                pairs = parse_qsl(qs_bytes.decode("latin-1"), keep_blank_values=True)
                restored: str | None = None
                kept: list[tuple[str, str]] = []
                for k, v in pairs:
                    if k == "__path" and restored is None:
                        restored = v
                    else:
                        kept.append((k, v))
                if restored is not None and path in {"/api/index", "/api/index.py"}:
                    if not restored.startswith("/"):
                        restored = "/" + restored
                    if len(restored) > 1:
                        restored = restored.rstrip("/") or "/"
                    scope = dict(scope)
                    scope["path"] = restored
                    scope["raw_path"] = restored.encode("latin-1")
                    scope["query_string"] = urlencode(kept).encode("latin-1")
            elif path in {"/api/index", "/api/index.py"}:
                scope = dict(scope)
                scope["path"] = "/"
                scope["raw_path"] = b"/"
        await self._inner(scope, receive, send)


app = _VercelPathRestoreASGI(_inner_app)

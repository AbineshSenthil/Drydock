"""Pre-warmed Docker container worker pool for fast parallel mutation & random-order execution."""

from __future__ import annotations

import queue
import subprocess
import tempfile
import uuid
from dataclasses import dataclass
from pathlib import Path
from types import TracebackType

from ..git_ops.patch import write_lf_text


@dataclass(frozen=True)
class ContainerExecResult:
    return_code: int
    stdout: str
    stderr: str
    timed_out: bool = False


class ContainerPool:
    """Manages K pre-warmed, network-isolated Docker containers with guaranteed cleanup."""

    def __init__(self, image_tag: str, workers: int = 4, startup_timeout_sec: float = 30.0) -> None:
        self.image_tag = image_tag
        self.workers = max(1, workers)
        self.startup_timeout_sec = startup_timeout_sec
        self._container_ids: list[str] = []
        self._available: queue.Queue[str] = queue.Queue()

    def __enter__(self) -> ContainerPool:
        prefix = f"taskforge-pool-{uuid.uuid4().hex[:8]}"
        try:
            for idx in range(self.workers):
                name = f"{prefix}-{idx}"
                proc = subprocess.run(
                    [
                        "docker",
                        "run",
                        "-d",
                        "--rm",
                        "--network",
                        "none",
                        "--name",
                        name,
                        self.image_tag,
                        "sleep",
                        "infinity",
                    ],
                    capture_output=True,
                    text=True,
                    encoding="utf-8",
                    errors="replace",
                    timeout=self.startup_timeout_sec,
                    check=False,
                )
                if proc.returncode != 0:
                    raise RuntimeError(
                        f"Failed to start Docker worker {name}: {proc.stderr.strip()}"
                    )
                cid = proc.stdout.strip()
                self._container_ids.append(cid)
                self._available.put(cid)
        except Exception:
            self.close()
            raise
        return self

    def __exit__(
        self,
        exc_type: type[BaseException] | None,
        exc_val: BaseException | None,
        exc_tb: TracebackType | None,
    ) -> None:
        self.close()

    def close(self) -> None:
        for cid in list(self._container_ids):
            subprocess.run(
                ["docker", "rm", "-f", cid],
                capture_output=True,
                text=True,
                timeout=15.0,
                check=False,
            )
        self._container_ids.clear()

    def acquire(self) -> str:
        return self._available.get()

    def release(self, container_id: str) -> None:
        self._available.put(container_id)

    def copy_text_to_container(self, container_id: str, content: str, dest_path: str) -> None:
        with tempfile.TemporaryDirectory(prefix="taskforge_cp_") as tmp:
            tmp_file = Path(tmp) / Path(dest_path).name
            write_lf_text(tmp_file, content)
            proc = subprocess.run(
                ["docker", "cp", str(tmp_file), f"{container_id}:{dest_path}"],
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=20.0,
                check=False,
            )
            if proc.returncode != 0:
                raise RuntimeError(f"docker cp to {dest_path} failed: {proc.stderr.strip()}")

    def exec_in_container(
        self,
        container_id: str,
        command: list[str],
        *,
        workdir: str = "/app",
        env: dict[str, str] | None = None,
        timeout_sec: float = 30.0,
    ) -> ContainerExecResult:
        cmd = ["docker", "exec", "-w", workdir]
        for k, v in (env or {}).items():
            cmd.extend(["-e", f"{k}={v}"])
        cmd.append(container_id)
        cmd.extend(command)
        try:
            proc = subprocess.run(
                cmd,
                capture_output=True,
                text=True,
                encoding="utf-8",
                errors="replace",
                timeout=timeout_sec,
                check=False,
            )
            return ContainerExecResult(
                return_code=proc.returncode,
                stdout=proc.stdout,
                stderr=proc.stderr,
                timed_out=False,
            )
        except subprocess.TimeoutExpired as exc:
            return ContainerExecResult(
                return_code=124,
                stdout=str(exc.stdout or ""),
                stderr=str(exc.stderr or ""),
                timed_out=True,
            )

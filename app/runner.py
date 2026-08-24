"""Builds and executes `mobilerun run ...` as a local subprocess, one run at a time."""

from __future__ import annotations

import asyncio
import os
import re
import signal
import time
import uuid
from dataclasses import dataclass, field
from pathlib import Path
from typing import Literal

from pydantic import BaseModel, Field

from app.config import Settings

RunStatus = Literal["running", "success", "failed", "timeout"]

# Strip terminal colour codes so the stored output is readable JSON.
_ANSI = re.compile(r"\x1b\[[0-9;?]*[a-zA-Z]")

# How much of run.log to echo back through the API.
LOG_TAIL_CHARS = 8000


class RunRequest(BaseModel):
    """A natural-language test to run. Everything but `goal` falls back to .env."""

    goal: str = Field(min_length=1, examples=["Open Settings and enable dark mode"])
    device_serial: str | None = None
    max_steps: int | None = Field(default=None, ge=1)
    vision: bool | None = None
    reasoning: bool | None = None
    model: str | None = None


@dataclass
class RunRecord:
    run_id: str
    goal: str
    command: list[str]
    status: RunStatus = "running"
    exit_code: int | None = None
    duration_seconds: float | None = None
    output: str = ""
    run_dir: str = ""
    started_at: float = field(default_factory=time.time)

    def as_dict(self) -> dict:
        return {
            "run_id": self.run_id,
            "goal": self.goal,
            "status": self.status,
            "exit_code": self.exit_code,
            "duration_seconds": self.duration_seconds,
            "command": self.command,
            "run_dir": self.run_dir,
            "output": self.output,
        }


# POC storage: in-memory only, so history is lost when the API restarts.
RUNS: dict[str, RunRecord] = {}

# Strong references to in-flight tasks, so they are not garbage collected.
_TASKS: set[asyncio.Task] = set()


def build_command(settings: Settings, req: RunRequest) -> list[str]:
    """Build the argv for `mobilerun run`. The goal stays a single element."""
    serial = req.device_serial or settings.droidrun_device_serial
    cmd = [settings.droidrun_cli_bin, "run", req.goal]

    if serial:
        cmd += ["--device", serial]
    cmd += [
        "--provider", settings.droidrun_llm_provider,
        "--model", req.model or settings.droidrun_llm_model,
        "--steps", str(req.max_steps or settings.droidrun_max_steps),
    ]

    # The CLI's boolean flags default to None (meaning "use DroidRun's own
    # config"), so emit an explicit --x/--no-x rather than leaving it to chance.
    vision = settings.droidrun_vision if req.vision is None else req.vision
    cmd.append("--vision" if vision else "--no-vision")

    reasoning = settings.droidrun_reasoning if req.reasoning is None else req.reasoning
    cmd.append("--reasoning" if reasoning else "--no-reasoning")

    if settings.droidrun_use_tcp:
        cmd.append("--tcp")

    return cmd


def _child_env(settings: Settings) -> dict[str, str]:
    env = os.environ.copy()
    # DroidRun's console output is colourised by default; keep the log plain.
    env["NO_COLOR"] = "1"
    env["TERM"] = "dumb"
    if settings.google_api_key:
        env["GOOGLE_API_KEY"] = settings.google_api_key
    return env


def _kill_tree(proc: asyncio.subprocess.Process) -> None:
    """SIGKILL the whole process group — the CLI spawns adb children."""
    try:
        os.killpg(os.getpgid(proc.pid), signal.SIGKILL)
    except (ProcessLookupError, PermissionError):
        proc.kill()


def _read_tail(path: Path) -> str:
    try:
        text = path.read_text(encoding="utf-8", errors="replace")
    except OSError:
        return ""
    text = _ANSI.sub("", text)
    return text[-LOG_TAIL_CHARS:]


async def start_run(settings: Settings, req: RunRequest) -> RunRecord:
    """Register a run and schedule it; returns immediately."""
    run_id = uuid.uuid4().hex[:12]
    run_dir = Path(settings.droidrun_runs_dir).resolve() / run_id
    run_dir.mkdir(parents=True, exist_ok=True)

    record = RunRecord(
        run_id=run_id,
        goal=req.goal,
        command=build_command(settings, req),
        run_dir=str(run_dir),
    )
    RUNS[run_id] = record
    task = asyncio.create_task(_execute(record, settings, run_dir))
    _TASKS.add(task)
    task.add_done_callback(_TASKS.discard)
    return record


async def _execute(record: RunRecord, settings: Settings, run_dir: Path) -> None:
    log_path = run_dir / "run.log"
    started = time.monotonic()
    try:
        with log_path.open("wb") as log:
            proc = await asyncio.create_subprocess_exec(
                *record.command,
                # cwd matters: DroidRun writes trajectories/ relative to it,
                # so each run's artifacts stay in its own directory.
                cwd=run_dir,
                env=_child_env(settings),
                stdout=log,
                stderr=asyncio.subprocess.STDOUT,
                start_new_session=True,
            )
            try:
                exit_code = await asyncio.wait_for(
                    proc.wait(), timeout=settings.droidrun_timeout_seconds
                )
            except asyncio.TimeoutError:
                _kill_tree(proc)
                await proc.wait()
                record.status = "timeout"
                record.exit_code = proc.returncode
            else:
                record.exit_code = exit_code
                record.status = "success" if exit_code == 0 else "failed"
    except FileNotFoundError:
        record.status = "failed"
        log_path.write_text(
            f"DroidRun CLI not found: {record.command[0]!r}. "
            "Install it (`uv tool install mobilerun`) or set DROIDRUN_CLI_BIN "
            "to its absolute path.\n",
            encoding="utf-8",
        )
    except Exception as exc:  # noqa: BLE001 - surface any failure through the API
        record.status = "failed"
        with log_path.open("a", encoding="utf-8") as log:
            log.write(f"\nFailed to run DroidRun: {exc!r}\n")
    finally:
        record.duration_seconds = round(time.monotonic() - started, 2)
        record.output = _read_tail(log_path)

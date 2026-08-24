"""FastAPI app: POST a natural-language test, poll for the result."""

from __future__ import annotations

import shutil
from typing import Annotated

from fastapi import Depends, FastAPI, HTTPException, status

from app.config import Settings, get_settings
from app.runner import RUNS, RunRequest, start_run

app = FastAPI(
    title="MVP-Droidrun POC",
    description="Runs natural-language tests on a local device via the DroidRun CLI.",
    version="0.1.0",
)

SettingsDep = Annotated[Settings, Depends(get_settings)]


@app.get("/health")
def health(settings: SettingsDep) -> dict:
    """Is the service up, and can it actually see the DroidRun CLI?"""
    resolved = shutil.which(settings.droidrun_cli_bin)
    return {
        "status": "ok",
        "cli_bin": settings.droidrun_cli_bin,
        "cli_found": resolved,
        "device_serial": settings.droidrun_device_serial or "(auto)",
        "llm": f"{settings.droidrun_llm_provider}/{settings.droidrun_llm_model}",
        "active_runs": sum(r.status == "running" for r in RUNS.values()),
    }


@app.post("/run", status_code=status.HTTP_202_ACCEPTED)
async def submit_run(req: RunRequest, settings: SettingsDep) -> dict:
    """Start a test. Returns immediately — poll GET /run/{run_id} for the result."""
    record = await start_run(settings, req)
    return {"run_id": record.run_id, "status": record.status, "goal": record.goal}


@app.get("/run/{run_id}")
def get_run(run_id: str) -> dict:
    record = RUNS.get(run_id)
    if record is None:
        raise HTTPException(status_code=404, detail=f"unknown run_id {run_id!r}")
    return record.as_dict()


@app.get("/run")
def list_runs() -> dict:
    runs = sorted(RUNS.values(), key=lambda r: r.started_at, reverse=True)
    return {
        "runs": [
            {"run_id": r.run_id, "goal": r.goal, "status": r.status} for r in runs
        ]
    }


def main() -> None:
    import uvicorn

    settings = get_settings()
    uvicorn.run(app, host=settings.api_host, port=settings.api_port)


if __name__ == "__main__":
    main()

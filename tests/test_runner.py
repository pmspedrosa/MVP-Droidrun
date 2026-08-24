"""Covers argv construction and the full submit -> poll flow against a fake CLI."""

from __future__ import annotations

import os
import time
from pathlib import Path

import pytest
from fastapi.testclient import TestClient

from app.config import Settings
from app.main import app
from app.runner import RUNS, RunRequest, build_command

FAKE_CLI = str(Path(__file__).parent / "fake_mobilerun.py")


def make_settings(**overrides) -> Settings:
    base = dict(
        droidrun_cli_bin="mobilerun",
        droidrun_device_serial="RF8N90ABCDE",
        droidrun_max_steps=25,
        droidrun_llm_provider="GoogleGenAI",
        droidrun_llm_model="gemini-3.7-flash",
        _env_file=None,
    )
    base.update(overrides)
    return Settings(**base)


def test_build_command_defaults():
    cmd = build_command(make_settings(), RunRequest(goal="Open Settings"))
    assert cmd == [
        "mobilerun", "run", "Open Settings",
        "--device", "RF8N90ABCDE",
        "--provider", "GoogleGenAI",
        "--model", "gemini-3.7-flash",
        "--steps", "25",
        "--no-vision",
        "--no-reasoning",
    ]


def test_request_overrides_env_defaults():
    cmd = build_command(
        make_settings(),
        RunRequest(
            goal="Buy a ticket",
            device_serial="emulator-5554",
            max_steps=40,
            vision=True,
            reasoning=True,
            model="gemini-3.7-pro",
        ),
    )
    assert cmd[cmd.index("--device") + 1] == "emulator-5554"
    assert cmd[cmd.index("--steps") + 1] == "40"
    assert cmd[cmd.index("--model") + 1] == "gemini-3.7-pro"
    assert "--vision" in cmd and "--no-vision" not in cmd
    assert "--reasoning" in cmd and "--no-reasoning" not in cmd


def test_tcp_flag_and_auto_device():
    cmd = build_command(
        make_settings(droidrun_device_serial="", droidrun_use_tcp=True),
        RunRequest(goal="Open Chrome"),
    )
    # No serial configured -> let DroidRun pick the only attached device.
    assert "--device" not in cmd
    assert "--tcp" in cmd


def test_goal_is_a_single_argv_element():
    """A natural-language goal must never be split or interpreted by a shell."""
    goal = 'Open Settings; rm -rf / && echo "$(whoami)" | tee /tmp/x'
    cmd = build_command(make_settings(), RunRequest(goal=goal))
    assert cmd.count(goal) == 1
    assert cmd[2] == goal


@pytest.fixture
def client(tmp_path, monkeypatch):
    from app.config import get_settings

    settings = make_settings(
        droidrun_cli_bin=FAKE_CLI,
        droidrun_runs_dir=str(tmp_path / "runs"),
        droidrun_timeout_seconds=30,
    )
    # The fake CLI is exec'd directly, so it needs the executable bit; set it
    # here rather than trusting it to survive however the file was checked out.
    os.chmod(FAKE_CLI, 0o755)

    app.dependency_overrides[get_settings] = lambda: settings
    RUNS.clear()
    # Must be a context manager: that keeps one event loop alive across
    # requests, so the background run task survives between poll calls.
    with TestClient(app) as c:
        yield c, settings
    app.dependency_overrides.clear()


def poll(client, run_id, expected, tries=100):
    for _ in range(tries):
        body = client.get(f"/run/{run_id}").json()
        if body["status"] != "running":
            break
        time.sleep(0.05)
    assert body["status"] == expected, body
    return body


def test_submit_and_poll_success(client, monkeypatch):
    c, _ = client
    monkeypatch.setenv("FAKE_EXIT_CODE", "0")

    resp = c.post("/run", json={"goal": "Open Settings and enable dark mode"})
    assert resp.status_code == 202
    run_id = resp.json()["run_id"]
    assert resp.json()["status"] == "running"

    body = poll(c, run_id, "success")
    assert body["exit_code"] == 0
    assert "Open Settings and enable dark mode" in body["output"]
    assert body["duration_seconds"] is not None
    # The run got its own directory with a log in it.
    assert (Path(body["run_dir"]) / "run.log").exists()


def test_nonzero_exit_is_failed(client, monkeypatch):
    c, _ = client
    monkeypatch.setenv("FAKE_EXIT_CODE", "3")
    run_id = c.post("/run", json={"goal": "Do something impossible"}).json()["run_id"]
    body = poll(c, run_id, "failed")
    assert body["exit_code"] == 3


def test_slow_run_times_out(client, monkeypatch):
    c, settings = client
    monkeypatch.setenv("FAKE_SLEEP", "30")
    settings.droidrun_timeout_seconds = 1
    run_id = c.post("/run", json={"goal": "Take forever"}).json()["run_id"]
    poll(c, run_id, "timeout")


def test_missing_cli_is_reported(client, monkeypatch):
    c, settings = client
    settings.droidrun_cli_bin = "/nonexistent/mobilerun"
    run_id = c.post("/run", json={"goal": "Open Settings"}).json()["run_id"]
    body = poll(c, run_id, "failed")
    assert "not found" in body["output"]


def test_unknown_run_id_is_404(client):
    c, _ = client
    assert c.get("/run/deadbeef").status_code == 404


def test_empty_goal_is_rejected(client):
    c, _ = client
    assert c.post("/run", json={"goal": ""}).status_code == 422


def test_health(client):
    c, _ = client
    body = c.get("/health").json()
    assert body["status"] == "ok"
    assert body["llm"] == "GoogleGenAI/gemini-3.7-flash"

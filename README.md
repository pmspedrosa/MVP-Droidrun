# MVP-Droidrun

A small Python POC: **POST a natural-language test to an HTTP endpoint, and a local
[DroidRun](https://github.com/droidrun/mobilerun) instance runs it on a real device.**

The point is to evaluate whether DroidRun is worth adopting for testing another application —
so it is deliberately minimal: one endpoint to submit a test, one to poll the result.

```
POST /run   {"goal": "Open Settings and enable dark mode"}   ->  202 {"run_id": "..."}
GET  /run/{run_id}                                           ->  status + exit code + output
```

## A note on the name: DroidRun → Mobilerun

The project was renamed. The PyPI package `droidrun` (0.6.17) is now a compatibility shim whose only
dependency is `mobilerun==0.6.17`, and the CLI binary is **`mobilerun`**. Everything here still talks
about DroidRun, but the binary it shells out to is configurable via `DROIDRUN_CLI_BIN`.

DroidRun has no server or REST mode — it only runs as a local CLI on the machine the device is
attached to. This service is that missing HTTP layer: it runs the CLI as a subprocess on the same
machine and exposes the result over HTTP.

## 1. Prepare the device

These steps are DroidRun's, and only need doing once per device.

```bash
# a) Install ADB
sudo apt install adb            # Linux
brew install android-platform-tools   # macOS

# b) On the phone: Settings > About phone > tap "Build number" 7 times,
#    then Developer options > enable "USB debugging". Plug it in and accept
#    the RSA prompt.

# c) Confirm the machine sees it — this prints the serial you need for .env
adb devices
```

## 2. Install the DroidRun CLI

```bash
uv tool install mobilerun          # recommended (isolated tool install)
# or: pip install mobilerun
```

Then install the Portal app on the device and verify the connection:

```bash
mobilerun setup -d <SERIAL>     # downloads + installs the Portal APK
mobilerun ping  -d <SERIAL>     # must succeed before the API can do anything
```

After `setup`, enable the Portal on the phone: **Settings → Accessibility → Droidrun/Mobilerun
Portal**, and grant the overlay permission when prompted. `mobilerun ping` fails until you do.

## 3. Configure and run the API

```bash
git clone https://github.com/pmspedrosa/MVP-Droidrun.git && cd MVP-Droidrun
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt

cp .env.example .env
# edit .env: set DROIDRUN_DEVICE_SERIAL (from `adb devices`)
#            and GOOGLE_API_KEY (https://aistudio.google.com/apikey)

.venv/bin/python -m app.main
```

The API listens on `http://127.0.0.1:8000`. Interactive docs: `http://127.0.0.1:8000/docs`.

## 4. Run a test

```bash
# Is the service up and can it see the CLI and the device?
curl -s localhost:8000/health | jq

# Submit a test — returns immediately, runs take minutes
curl -s -X POST localhost:8000/run \
  -H 'Content-Type: application/json' \
  -d '{"goal": "Open Settings and enable dark mode"}' | jq
# {"run_id": "a2d2b4bee1f2", "status": "running", "goal": "..."}

# Poll for the result
curl -s localhost:8000/run/a2d2b4bee1f2 | jq
```

```json
{
  "run_id": "a2d2b4bee1f2",
  "goal": "Open Settings and enable dark mode",
  "status": "success",
  "exit_code": 0,
  "duration_seconds": 94.2,
  "command": ["mobilerun", "run", "Open Settings and enable dark mode", "--device", "..."],
  "run_dir": "/path/to/runs/a2d2b4bee1f2",
  "output": "...tail of the DroidRun log..."
}
```

`status` is one of `running`, `success`, `failed`, `timeout`.

### Endpoints

| Method | Path | Purpose |
|---|---|---|
| `POST` | `/run` | Start a test. **202** with a `run_id`. |
| `GET` | `/run/{run_id}` | Status and result of one run. **404** if unknown. |
| `GET` | `/run` | All runs this process knows about, newest first. |
| `GET` | `/health` | Service state, resolved CLI path, configured device, LLM. |

### Request body

Only `goal` is required; everything else falls back to the `.env` defaults, so you can override
per test without restarting the service.

```json
{
  "goal": "Search for wireless headphones and open the first result",
  "device_serial": "emulator-5554",
  "max_steps": 40,
  "vision": true,
  "reasoning": true,
  "model": "gemini-3.7-flash"
}
```

- `vision` — also send screenshots to the LLM, not just the accessibility tree.
- `reasoning` — manager/executor planning mode; slower but better on multi-step goals.

### Artifacts

Each run gets its own directory under `DROIDRUN_RUNS_DIR` (default `runs/`), used as the
subprocess working directory. It holds `run.log` (full stdout/stderr) and, if DroidRun is
configured to save them, its `trajectories/` output. The API returns only the tail of the log;
the directory has the rest.

## Development

```bash
.venv/bin/pip install pytest httpx
.venv/bin/python -m pytest
```

The tests need no phone: `tests/fake_mobilerun.py` stands in for the CLI, covering the
submit → poll flow, non-zero exits, timeouts and a missing CLI binary.

## POC limitations

Worth knowing before drawing conclusions from this:

- **Run history is in-memory.** Restarting the API loses it; the `runs/` directories remain.
- **Pass/fail is the CLI's exit code**, nothing cleverer. A run that "succeeds" only means the agent
  finished without erroring — read `output` to see whether it actually did the right thing.
- **No authentication.** Do not expose this beyond localhost as it stands; the endpoint drives a
  real device.
- **No concurrency control.** A phone can only sensibly run one test at a time, and nothing here
  stops you starting two.
- **Single machine.** The API and the device must be on the same host, since it shells out locally.

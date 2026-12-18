# brain-assist

The harness of ERI: the one service the apps (ERI Brain, ERI Chat, ERI Note,
ERI Task), the web chat and the OpenAI-compatible channel talk to. It runs the
orchestrator (model + tools), the voice WebSocket, notifications, background
jobs and ERI Code's server side, and reaches the rest of the stack only over
HTTP (eri-brain-api, eri-rag-api, LiteLLM, the optional integrations). FastAPI,
one process (`uvicorn assist.main:app`, port 8000 in the container).

The contract with the apps is [`docs/brain-assist/SPEC.md`](../docs/brain-assist/SPEC.md):
read the relevant `§` before changing an endpoint, a tool or a wire message,
and change the SPEC in the same commit.

## Layout

- `assist/` — the service (`main.py` wires the routers; `orchestrator.py` the
  turn loop; `tools/` the server tools; `ws.py` the Assist WebSocket;
  `internal.py` the cron jobs and push routes, `/v1/internal/*`).
- `tests/` — pytest; every HTTP call goes through an `httpx.MockTransport`
  (`tests/conftest.py`), no network, no database.
- `presets/` — built-in agents (ERI Agenda, ERI Architect, ERI Posta); `bundles/` — optional example bundles (not in the image).
- `scripts/` — `run-job.sh` (host cron → `/v1/internal/jobs/{name}`),
  importers, benchmarks.
- `ops/` — patches for the optional read-only ops broker (SPEC §12, §15).

## Run the tests

```sh
cd brain-assist
pip install -r requirements-dev.txt
python -m pytest tests -q
```

Same command as CI (`.github/workflows/tests.yml`).

## Configuration

- Service names and shared secrets come from the root `docker-compose.yml`
  (`brain-assist:` block) and the root `.env` (`.env.example` documents it).
- Install-specific values (LiteLLM key, Home Assistant, mail, voice, models)
  go in the env file named by `BRAIN_ASSIST_ENV` (default `./brain-assist.env`);
  `.env.example` lists them under «brain-assist».
- State lives in the `brain-assist-data` volume (`/data`): conversation
  history, notification inbox, preferences, approvals.
- `model-registry.example.json` — template for the model picker's registry.

Hermes is not needed: `brain-assist` replaced it (SPEC §3.1, §14). The
Hermes-compatible push route (§7.3) only keeps old scripts working.

# packages/brain_core

Shared library of the ERI services. **It is not a pip package and not a
volume**: each image copies it at build time (the build context is the repo
root) and imports it from there. Whoever changes it changes all the images below.

| Image | What it copies (Dockerfile) | How it imports it |
|---|---|---|
| `eri-brain-api` | the whole `packages/` → `/app/packages/` | `brain_api/__init__.py`: `sys.path.insert(0, "/app/packages")` |
| `eri-brain-ingest` | the whole `packages/` → `/app/packages/` | `ingest.py`: same `sys.path` |
| `eri-rag-api` | the whole `packages/` → `/app/packages/` | `server.py`: same `sys.path`, then `brain_core.auth`, `brain_core.scopes` |
| `brain-assist` | only `brain_core/instance.py` → `/app/brain_core/` | `assist/instance.py`: `from brain_core import instance` |
| `health-agent`, `finance-agent` | `__init__.py` and `broker.py` → `/app/brain_core/` | credentials broker |

The other services (dashboard, MCP, code-runner…) do not use it.

- `auth/`        actor resolution and authorisation dependencies
- `db/`          versioned migrations and data access
- `connectors/`  one file per external service + auto-discovery registry
- `broker.py`, `connector_crypto.py`  connector credentials broker (SPEC §32)
- `instance.py`  installation settings (assistant name, voice, models, timezone)
- `facts/`, `retrieval/`, `scopes/`  single-key facts, retrieval, scope rules

Tests (as in CI, `tests.yml`): `cd packages && python -m pytest brain_core -q`.

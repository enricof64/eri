# packages/brain_core

Shared library of the ERI services. **It is not a pip package and not a
volume**: each image copies it at build time (the build context is the repo
root) and imports it from there. Whoever changes it changes all the images below.

| Image | What it copies (Dockerfile) | How it imports it |
|---|---|---|
| `eri-brain-api` | the whole `packages/` → `/app/packages/` | `brain_api/__init__.py`: `sys.path.insert(0, "/app/packages")` |
| `eri-brain-ingest` | the whole `packages/` → `/app/packages/` | `ingest.py`: same `sys.path` |
| `eri-rag-api` | the whole `packages/` → `/app/packages/` | `server.py`: same `sys.path`, then `brain_core.auth`, `brain_core.scopes` |
| `eri-core` | the whole `packages/` → `/app/packages/` (and `modules.py` as `/app/brain_modules.py`) | the roles `api`, `rag` and `mcp` import it as their single images do |
| `brain-assist` | a named list of files → `/app/brain_core/` (`instance.py`, `netguard.py`, `dav.py`, `crm_facts.py`, `retention.py`, `rawpaths.py`, `categories.py`, `modules.py`, `addons.py`, `model_roles.py`, and a few more: see the `COPY packages/brain_core/...` lines of its Dockerfile) | `assist/instance.py`: `from brain_core import instance` |
| `eri-mcp` | only `modules.py` → `/app/brain_modules.py` | the module table that decides which tools are advertised |
| `health-agent`, `finance-agent`, `mealie` agent | `__init__.py` and `broker.py` (mealie also `netguard.py`) → `/app/brain_core/` | credentials broker |

The other services (dashboard, code-runner…) do not use it.

- `auth/`        actor resolution and authorisation dependencies
- `db/`          versioned migrations and data access
- `connectors/`  one file per external service + auto-discovery registry
- `broker.py`, `connector_crypto.py`  connector credentials broker (SPEC §32)
- `instance.py`  installation settings (assistant name, voice, models, timezone), and the saved-setting rules: the environment wins and locks a field, guarded fields need a typed confirmation
- `modules.py`, `addons.py`, `categories.py`  the module table (`ERI_MODULES`, add-on manifests; `/v1/capabilities`) and the memory categories
- `facts/`, `retrieval/`, `scopes/`  single-key facts, retrieval, scope rules

Tests (as in CI, `tests.yml`): `cd packages && python -m pytest brain_core -q`.

# packages/brain_core

Libreria condivisa dei servizi di ERI. **Non è un pacchetto pip e non è un
volume**: ogni immagine la copia al build (il contesto di build è la radice del
repo) e la importa da lì. Chi la cambia cambia tutte le immagini qui sotto.

| Immagine | Cosa copia (Dockerfile) | Come la importa |
|---|---|---|
| `mem0-api` | `packages/` intero → `/app/packages/` | `mem0api/__init__.py`: `sys.path.insert(0, "/app/packages")` |
| `mem0-ingest` | `packages/` intero → `/app/packages/` | `ingest.py`: stesso `sys.path` |
| `eri-rag-api` | `packages/` intero → `/app/packages/` | `server.py`: stesso `sys.path`, poi `brain_core.auth`, `brain_core.scopes` |
| `brain-assist` | solo `brain_core/instance.py` → `/app/brain_core/` | `assist/instance.py`: `from brain_core import instance` |
| `health-agent`, `finance-agent` | `__init__.py` e `broker.py` → `/app/brain_core/` | broker delle credenziali |

Gli altri servizi (dashboard, MCP, code-runner…) non la usano.

- `auth/`        risoluzione dell'attore e dipendenze di autorizzazione
- `db/`          migrazioni versionate e accesso ai dati
- `connectors/`  un file per servizio esterno + registry a scoperta automatica
- `broker.py`, `connector_crypto.py`  broker delle credenziali dei connettori (SPEC §32)
- `instance.py`  impostazioni dell'installazione (nome dell'assistente, voce, modelli, fuso)
- `facts/`, `retrieval/`, `scopes/`  fatti a chiave unica, recupero, regole degli scope

Test (come in CI, `tests.yml`): `cd packages && python -m pytest brain_core -q`.

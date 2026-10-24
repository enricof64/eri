# Operating Second Brain

Day-two documentation for a running instance: how to change its version, what
to do when something breaks, and what every setting means. For exposing the
stack safely (reverse proxy, OIDC, backups) read [`../deploy/README.md`](../deploy/README.md) first.

| Document | What it answers | Italiano |
|---|---|---|
| [upgrade.md](upgrade.md) ([it](upgrade.it.md)) | Pinning `SB_TAG`, backing up, upgrading, how migrations run, rolling back. | Pin di `SB_TAG`, backup, aggiornamento, migrazioni e rollback. |
| [troubleshooting.md](troubleshooting.md) ([it](troubleshooting.it.md)) | Symptom, cause and fix for the problems the repo documents, plus how to read the logs. | Sintomo, causa e correzione dei problemi documentati, e come leggere i log. |
| [configuration.md](configuration.md) ([it](configuration.it.md)) | Every variable of `.env.example`, grouped by section, with what it does. | Ogni variabile di `.env.example`, raggruppata per sezione, con la sua funzione. |

Related:

- [`../deploy/README.md`](../deploy/README.md): reverse proxy, OIDC, backup and restore, pinning third-party services.
- [`../install/quickstart.md`](../install/quickstart.md) ([it](../install/quickstart.it.md)): the first installation.
- [`../../.env.example`](../../.env.example): the source of truth for variables.

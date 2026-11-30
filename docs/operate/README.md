# Operating ERI

Day-two documentation for a running instance: how to change its version, what
to do when something breaks, and what every setting means. For exposing the
stack safely (reverse proxy, OIDC, backups) read [`../deploy/README.md`](../deploy/README.md) first.

| Document | What it answers | Italiano |
|---|---|---|
| [upgrade.md](upgrade.md) ([it](upgrade.it.md)) | Pinning `SB_TAG`, backing up, upgrading, how migrations run, rolling back. | Pin di `SB_TAG`, backup, aggiornamento, migrazioni e rollback. |
| [troubleshooting.md](troubleshooting.md) ([it](troubleshooting.it.md)) | Symptom, cause and fix for the problems the repo documents, plus how to read the logs. | Sintomo, causa e correzione dei problemi documentati, e come leggere i log. |
| [configuration.md](configuration.md) ([it](configuration.it.md)) | Every variable of `.env.example`, grouped by section, with what it does. | Ogni variabile di `.env.example`, raggruppata per sezione, con la sua funzione. |
| [mailbox-connect.md](mailbox-connect.md) ([it](mailbox-connect.it.md)) | Each person connecting their own mailbox (Gmail first), what is stored, revoking, what an administrator can and cannot do. | Ogni persona collega la propria casella (prima Gmail), cosa viene salvato, revoca, cosa può e non può fare un amministratore. |
| [apns-setup.md](apns-setup.md) ([it](apns-setup.it.md)) | Push notifications on iPhone: creating the Apple `.p8` key, where it goes on the server, the three variables, a sandbox test, TestFlight and production. | Notifiche push su iPhone: chiave `.p8` di Apple, dove metterla sul server, le tre variabili, prova sandbox, TestFlight e produzione. |
| [notifications.md](notifications.md) ([it](notifications.it.md)) | Which app shows which notification, what the lock screen shows, the three switches and how to roll each back, what to check on a phone. | Quale app mostra quale notifica, cosa mostra il blocco schermo, i tre interruttori e come tornare indietro, cosa controllare su un telefono. |
| [host-scripts.md](host-scripts.md) ([it](host-scripts.it.md)) | The host cron scripts (`scripts/`, `update-graphs.sh`): the one local configuration file, what to put in it, how the drift check works. | Gli script cron dell'host: l'unico file di configurazione locale, cosa metterci, come funziona il controllo di deriva. |
| [publish-eri-cli.md](publish-eri-cli.md) ([it](publish-eri-cli.it.md)) | Publishing a new `eri` CLI release on your server: build, copy the tarball, update `latest.json`, rollback. | Pubblicare una nuova versione della CLI `eri` sul server: build, copia del tarball, `latest.json`, rollback. |
| [image-generation.md](image-generation.md) ([it](image-generation.it.md)) | Turning on `generate_image`: variables, who gets it, limits, costs, serving Qwen-Image-2.1 locally (stable-diffusion.cpp + llama-swap) or a cloud API. | Attivare `generate_image`: variabili, chi la ha, limiti, costi, Qwen-Image-2.1 in locale (stable-diffusion.cpp + llama-swap) o un'API cloud. |
| [temporary-chat.md](temporary-chat.md) ([it](temporary-chat.it.md)) | What a temporary chat keeps, what it turns off, and what ERI cannot promise (LiteLLM, the model's RAM cache, web search). | Cosa conserva una chat temporanea, cosa spegne e cosa ERI non può promettere (LiteLLM, cache in RAM del modello, ricerca web). |
| [memories-from-documents.md](memories-from-documents.md) ([it](memories-from-documents.it.md)) | How documents become memories, the proposals queue, and keeping a folder or a course out of the distiller (`nodistill`). | Come i documenti diventano memorie, la coda delle proposte, e come tenere una cartella o un corso fuori dal distillatore (`nodistill`). |

Related:

- [`../deploy/README.md`](../deploy/README.md): reverse proxy, OIDC, backup and restore, pinning third-party services.
- [`../install/quickstart.md`](../install/quickstart.md) ([it](../install/quickstart.it.md)): the first installation.
- [`../../.env.example`](../../.env.example): the source of truth for variables.

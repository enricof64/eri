# Installazione per piattaforma

*English: [README.md](README.md). In caso di differenze vale la versione inglese.*

I passi di installazione sono gli stessi ovunque: [Quickstart](quickstart.it.md).
Queste pagine aggiungono solo ciò che cambia da una piattaforma all'altra.

| Piattaforma | Pagina | `ERI_HOST_PLATFORM` |
|---|---|---|
| Linux (qualunque distribuzione) | [linux.it.md](linux.it.md) | `generic` (predefinito) |
| macOS (Docker Desktop, OrbStack) | [macos.it.md](macos.it.md) | `generic` (predefinito) |
| Unraid 7.x | [unraid.it.md](unraid.it.md) | `unraid` |

Un solo insieme di immagini (multi-architettura, amd64 e arm64) gira su ogni
piattaforma. Cambiano (a) alcuni percorsi dell'host, che sono variabili in
`.env`, e (b) il profilo di piattaforma qui sotto.

## Profilo di piattaforma (`ERI_HOST_PLATFORM`)

Il profilo conta **solo per ERI Code** (sperimentale, non è in
`docker-compose.yml`): i servizi `code-runner`, `code-hostd` e
`code-docker-proxy`. `code-runner` lo passa alle sandbox, dove cambia solo la
descrizione degli strumenti dell'host. Lo stack di base lo ignora.

- Valori: `generic` (usato quando la variabile manca o è vuota) e `unraid`.
- Regole effettive = regole **core** (valide su qualunque host Linux o macOS) +
  le regole che il profilo **aggiunge**. Nessun profilo toglie una regola core.
- **Valore sconosciuto** (un refuso, una piattaforma non supportata): i servizi
  usano `strict`, cioè core + tutti i profili insieme, e stampano un avviso. Un
  errore non dà mai meno protezioni.
- Le regole stanno in un solo file, [`eri-pi/core/policy/platforms.json`](../../eri-pi/core/policy/platforms.json),
  letto da `code-runner`, `code-docker-proxy` e dal gate del runner; le
  immagini lo copiano al loro interno. Se il file manca i servizi non partono.

| Regola | Core | `generic` aggiunge | `unraid` aggiunge |
|---|---|---|---|
| Alberi che `host_ls` / `host_read` non leggono senza approvazione (oltre alla lista dei segreti per nome) | `/proc`, `/sys`, `/dev` | `/etc/ssh`, `/etc/ssl/private`, `/var/lib/docker` | `/boot/config/ssh`, `/boot/config/ssl` |
| Radici da cui un `find` / `du` / `grep -r` su tutto l'host non parte senza approvazione | `/` | — | `/mnt`, `/mnt/user`, `/mnt/user0`, `/mnt/diskN`, `/mnt/cache`, `/mnt/<nome>pool` |
| Radici di lavoro rifiutate (`CODE_ROOT`, `CODE_FORKS_EXTRA_REPOS`) | `/` | — | `/mnt/user` |
| Percorsi dell'host che `code-docker-proxy` non monta mai | `/boot`, `/etc`, `/proc`, `/sys`, `/dev`, `/run`, `/var/run`, `/var/lib/docker`, `/root`, `/usr`, `/bin`, `/sbin`, `/lib`, `/lib64`, ogni `*.sock` | — | `/mnt/user` |
| Viste della stessa condivisione | — | — | `/mnt/<pool>/x` = `/mnt/user/x`: le cartelle scrivibili dalla sandbox sono protette sotto ogni vista |

**Aggiungere una piattaforma:** un profilo in `platforms.json`, i suoi casi in
`code-runner/tests/test_hostplatform.py`, una pagina qui e la sua riga nella
tabella in alto.

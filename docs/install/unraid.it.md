# Installazione su Unraid

*English: [unraid.md](unraid.md). In caso di differenze vale la versione inglese.*

Unraid 7.x, con il plugin **Docker Compose Manager** (Community
Applications). Stesse immagini e stesso `docker-compose.yml` delle altre
piattaforme.

## Cosa serve

- Unraid 7.x con Docker attivo e il plugin Docker Compose Manager.
- Almeno 6 GB di RAM libera e circa 15 GB su un pool.
- L'endpoint del modello descritto nel [Quickstart](quickstart.it.md).

## Installazione

1. Prepara il `.env`: lancia `./install.sh` da un clone su una macchina Linux
   o macOS e copia il `.env` ottenuto, oppure parti da
   `install/minimal.env.example` e compilalo come spiega il
   [Quickstart](quickstart.it.md).
2. In *Docker → Compose* aggiungi uno stack (es. `eri`), incolla il
   `docker-compose.yml` del repository e metti il `.env` accanto.
3. **Tieni i dati fuori dalla chiavetta USB.** Il Compose Manager tiene la
   cartella dello stack in `/boot/config/plugins/compose.manager/projects/<stack>/`,
   cioè sulla chiavetta. I volumi nominati sono già nello spazio di Docker
   (`docker.img` o la cartella Docker su un pool), ma le cartelle facoltative
   dell'host hanno come valore predefinito una cartella accanto a
   `docker-compose.yml`: in `.env` falle puntare ad appdata su un pool
   (tabella in [linux.it.md](linux.it.md#dove-finiscono-i-dati)):

   ```bash
   SB_UPDATES_DIR=/mnt/cache/appdata/eri/updates
   CONNECTOR_SECRETS_DIR=/mnt/cache/appdata/eri/secrets/connectors
   FINANCE_SECRETS_DIR=/mnt/cache/appdata/eri/secrets/finance
   HEALTH_SECRETS_DIR=/mnt/cache/appdata/eri/secrets/health
   HEALTH_NOOP_DIR=/mnt/cache/appdata/eri/noop
   ```

   Per tutto ciò che fa I/O pesante o parallelo usa il percorso del pool
   (`/mnt/cache/...`, o il nome del tuo pool) e non la user share
   (`/mnt/user/...`): la user share passa dal processo FUSE `shfs`, e l'I/O
   parallelo su di essa ha già bloccato dei server.
4. Avvia lo stack (*Compose Up*) e attiva l'**Autostart**, così riparte dopo
   uno stop dell'array o un riavvio.
5. Apri `http://<server>:8769`.

## ERI Code

Imposta `ERI_HOST_PLATFORM=unraid` su `code-runner`, `code-hostd` e
`code-docker-proxy`. Alle regole core aggiunge (tabella completa in
[Installazione per piattaforma](README.it.md#profilo-di-piattaforma-eri_host_platform)):

- `/boot/config/ssh`, `/boot/config/ssl` e `/etc/ssh` (chiavi SSH e TLS dell'host) non si
  leggono mai senza approvazione;
- un `find` / `du` / `grep -r` su tutto l'host che parte da `/mnt`, dalla user
  share, da un disco, dalla cache o da un pool chiede l'approvazione;
- `/mnt/user` è rifiutata come radice di lavoro e non viene mai montata in una
  sandbox: usa il percorso di un pool, es. `CODE_ROOT=/mnt/cache/projects`;
- `/mnt/<pool>/x` e `/mnt/user/x` valgono come lo stesso file, quindi le
  cartelle scrivibili dalla sandbox sono protette sotto ogni vista.

## Perché niente immagine Unraid né `compose.unraid.yml`

Tutto ciò che è specifico di Unraid è una regola (il profilo `unraid`, scelto
con una variabile) oppure un percorso dell'host (già una variabile in `.env`).
Un'immagine o un file di override separati li duplicherebbero soltanto, e
finirebbero per divergere da quelli provati.

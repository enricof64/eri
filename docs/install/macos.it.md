# Installazione su macOS

*English: [macos.md](macos.md). In caso di differenze vale la versione inglese.*

Mac Apple Silicon e Intel, con Docker Desktop oppure OrbStack.

## Cosa serve

- [Docker Desktop](https://docs.docker.com/desktop/) oppure
  [OrbStack](https://orbstack.dev/), avviato; Docker Compose **2.24 o successivo**.
- Almeno 6 GB di memoria e 4 CPU per Docker (Docker Desktop:
  *Settings → Resources*), circa 15 GB di disco libero, e `git`.
- L'endpoint del modello descritto nel [Quickstart](quickstart.it.md).

## Installazione

Segui il [Quickstart](quickstart.it.md) e le sue note per macOS (immagini per
Apple Silicon, un server di modelli sul Mac stesso, la sospensione del Mac).

## Dove finiscono i dati

Database e indici sono volumi nominati di Docker, dentro la macchina virtuale
Linux di Docker Desktop o OrbStack. Le cartelle facoltative dell'host in
`.env` (`SB_UPDATES_DIR`, `CONNECTOR_SECRETS_DIR`, `FINANCE_SECRETS_DIR`,
`HEALTH_SECRETS_DIR`, `HEALTH_NOOP_DIR`; tabella in [linux.it.md](linux.it.md#dove-finiscono-i-dati))
devono stare in una cartella condivisa con quella VM: la tua cartella utente
lo è già, per esempio `/Users/<tu>/eri/secrets/connectors`.

## ERI Code

Lascia `ERI_HOST_PLATFORM` non impostata (`generic`). L'"host" che vedono i
container e gli strumenti dell'host di ERI Code è la VM Linux, non macOS: le
regole generiche sono quelle giuste.

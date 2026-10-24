# Installazione su Linux

*English: [linux.md](linux.md). In caso di differenze vale la versione inglese.*

Va bene qualunque distribuzione con Docker Engine (amd64 o arm64).

## Cosa serve

- Docker Engine con il plugin compose, Docker Compose **2.24 o successivo**
  (`docker compose version`), e `git`.
- Almeno 6 GB di RAM per Docker e circa 15 GB di disco libero.
- L'endpoint del modello descritto nel [Quickstart](quickstart.it.md).

## Installazione

Segui il [Quickstart](quickstart.it.md): `./install.sh` prepara il profilo
minimo. Il tuo utente deve poter usare `docker` (gruppo `docker`, oppure
Docker rootless).

## Dove finiscono i dati

Database e indici sono **volumi nominati** di Docker (`docker volume ls`).
Alcune cartelle facoltative dell'host sono variabili in `.env`; il valore
predefinito è una cartella accanto a `docker-compose.yml`:

| Variabile | Montata in | Esempio |
|---|---|---|
| `SB_UPDATES_DIR` | `mem0-api` (sola lettura): l'istantanea degli aggiornamenti dei container per *Sistema → Aggiornamenti* | `/srv/eri/updates` |
| `CONNECTOR_SECRETS_DIR` | `mem0-api` (sola lettura): la chiave che cifra le credenziali dei connettori | `/srv/eri/secrets/connectors` |
| `FINANCE_SECRETS_DIR` | `finance-agent` (sola lettura, profilo `finance`) | `/srv/eri/secrets/finance` |
| `HEALTH_SECRETS_DIR` | `health-agent` (sola lettura, profilo `health`) | `/srv/eri/secrets/health` |
| `HEALTH_NOOP_DIR` | `health-agent` (profilo `health`) | `/srv/eri/noop` |

## ERI Code

Lascia `ERI_HOST_PLATFORM` non impostata (`generic`). Le regole che applica
sono in [Installazione per piattaforma](README.it.md#profilo-di-piattaforma-eri_host_platform).

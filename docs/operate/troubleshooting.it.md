[English](troubleshooting.md) · [Indice](README.md)

# Risoluzione dei problemi

Ogni voce è un sintomo, la causa che il repo documenta e la correzione. Ogni voce
viene da un file di questo repository; la fonte è tra parentesi. Se il tuo sintomo
non c'è, leggi prima i log (sotto).

## Leggi lo stato e i log

```bash
docker compose ps                        # stato e salute di ogni servizio
docker compose logs -f mem0-api          # segue un servizio; Ctrl+C per uscire
docker compose logs --tail=200 brain-assist
```

I nomi dei servizi sono le chiavi sotto `services:` in `docker-compose.yml`
(`postgres`, `mem0-api`, `eri-rag-api`, `mem0-mcp`, `brain-assist`,
`mem0-dashboard`, `mem0-ingest` e i servizi dei profili). Hanno un healthcheck
`postgres` (`pg_isready`) e `mem0-api` (`/health` sulla porta 8050). Al primo avvio
`mem0-api` ha 90 secondi di tolleranza, perché crea le tabelle e scalda l'embedder.

## Sintomi

| Sintomo | Causa | Correzione |
|---|---|---|
| `docker compose up` / pull fallisce con `denied` | Le immagini GHCR sono private o non ancora pubblicate | `docker compose build && docker compose up -d`. Non serve un token; ogni servizio ha una sezione `build:`. [README, Quickstart] |
| `the pull failed … building locally instead` (installer) | Immagini private o registro non raggiungibile | Normale. La build locale richiede 5-15 minuti. [quickstart, Risoluzione] |
| `Docker is installed but not running` | Docker Desktop è fermo | Avvialo e aspetta "Engine running". [quickstart] |
| `FAIL chat … HTTP 401` o "refuses the key" | `LLM_API_KEY` sbagliata o scaduta | Correggila nel `.env`, poi `docker compose up -d` (o `./install.sh`). [quickstart] |
| `FAIL chat … HTTP 404` | `LLM_MODEL` non è un modello di quel provider | Correggi `LLM_MODEL`. [quickstart] |
| `FAIL chat … URLError` / `ConnectError` | I container non raggiungono `LLM_BASE_URL`. Controlla VPN o firewall. Per un server sul Mac usa `host.docker.internal` | Rendi l'URL raggiungibile dall'interno dei container. [quickstart] |
| `FAIL embeddings … N dimensions, ERI needs 1024` | `EMBED_MODEL` dà un'altra dimensione | Scegli un modello a 1024 dimensioni prima di usare ERI. Cambiare `EMBED_MODEL` in seguito vuol dire ricalcolare l'intero corpus. [quickstart; `.env.example`, "Modello linguistico"] |
| `not healthy: mem0-api …` | Avvio fallito, oppure il primo avvio è ancora in corso | `docker compose logs mem0-api`. [quickstart] |
| `a postgres-data volume already exists` | Hai cancellato `.env` ma non il database | Ripristina il vecchio `.env`, oppure ricomincia con `docker compose down -v` (cancella tutti i dati). [quickstart] |
| `port already in use` | La porta della dashboard è occupata | Imposta `SB_DASHBOARD_PORT` (predefinita 8769) nel `.env`, e `CORS_ORIGINS` di conseguenza. [quickstart; `docker-compose.yml`, `mem0-dashboard`] |
| Lista dei task vuota; "no task store linked" | Nessun archivio di task collegato | Collega Nextcloud, CalDAV o Vikunja in *Moduli collegati*. [quickstart] |
| Chiunque raggiunga l'API può dichiararsi un altro utente | `BRAIN_TRUST_IDENTITY_HEADER=1` senza un proxy che autentica davanti all'API | Tienilo a `0` finché un proxy non autentica davvero. [`.env.example`, "Nucleo"; README, Quickstart] |
| I dati finiscono sotto un nome che non è il tuo | `BRAIN_DEFAULT_USER` non è il tuo id utente | Impostalo prima di scrivere dati. Cambiarlo dopo non sposta i dati già scritti. [`.env.example`, "Identità"] |
| La scheda chat della dashboard non riesce ad autenticarsi | `ASSIST_PROXY_SECRET` è vuoto | Imposta lo stesso valore casuale (`openssl rand -hex 32`) per dashboard e brain-assist. [`.env.example`, "Web chat"] |
| La scheda AgentMem risponde 403 | `AGENTMEMORY_GATEWAY_SECRET` è vuoto (chiuso per default) | Impostalo. [`.env.example`, "Agent memory"] |
| Le notifiche push sul telefono vengono rifiutate | `NTFY_PUBLIC_BASE` è vuoto, quindi il push è spento (chiuso per default) | Impostalo con il tuo server ntfy/UnifiedPush. [`.env.example`, "Install-specific"] |
| Le notifiche del browser non si attivano (il campanello dice che il server le ha spente) | `WEBPUSH_ENABLED` non è `1`, oppure manca o non è valida la chiave privata VAPID / `WEBPUSH_SUBJECT` (`GET /v1/app/webpush/config` indica il motivo) | Genera le chiavi con `brain-assist/scripts/webpush_vapid.py`, imposta le variabili in `brain-assist.env`, riavvia `brain-assist`. [SPEC §434] |
| Le notifiche su iPhone non arrivano, o l'app non riesce a registrarle | Mancano o non sono valide le variabili `APNS_*` o la chiave `.p8` (`GET /v1/app/push/apns/config` dice il motivo), oppure Apple rifiuta le credenziali | Segui [apns-setup.it.md](apns-setup.it.md); la rotta di registrazione risponde 501 finché il server non è configurato. [SPEC §460] |
| I documenti Paperless non vengono indicizzati | Il proprietario non è in `PAPERLESS_USER_MAP`; `PAPERLESS_UNMATCHED=quarantine` li trattiene | Mappa il proprietario, oppure imposta `PAPERLESS_UNMATCHED` su un utente. [`.env.example`, "Instradamento"] |
| Un container non parte e cita i segreti dei connettori | `CONNECTOR_ENCRYPTION=required` e un segreto è in chiaro o non si decifra | Cifra i segreti come in [backup-restore.md §6.2](../deploy/backup-restore.md#62-enabling-it-on-an-existing-installation), oppure metti `warn` nel frattempo. [`.env.example`, "connector secrets"] |
| Il primo avvio del reranker è lento | Il profilo `rerank` scarica circa 2 GB di pesi | Aspetta. La ricerca funziona anche senza, ma ordina peggio. [README, Quickstart] |
| `migrate.py` esce con 1 e `CHECKSUM DIVERSO` (`[drift]`) | Una migrazione già applicata è stata modificata | Rimetti il file originale. Non modificare le migrazioni rilasciate. `--allow-checksum-drift` serve solo a riparare un ambiente rotto. [`packages/brain_core/db/README.md`] |
| `[missing]` nell'output di `migrate.py` | Una versione nel database non ha più il file su disco: tipico di un downgrade del codice | Usa l'immagine più recente. [`packages/brain_core/db/README.md`] |
| `eri` su macOS: `EHOSTUNREACH` verso un server della LAN | La privacy «Rete locale» di macOS blocca `node` | In *Impostazioni di Sistema → Privacy e sicurezza → Rete locale* spegni e riaccendi il terminale, poi chiudilo con Cmd+Q. [`eri-pi/cli/README.md`] |
| Tutti i dati spariti dopo `docker compose down` | `down -v` cancella i volumi con nome; un `down` semplice li conserva | Ripristina da un dump ([backup-restore.md §5](../deploy/backup-restore.md#5-restore-procedure)). Lo specchio Markdown non si ricostruisce rilanciando l'ingest. [quickstart, Day 2] |

## Se sei ancora bloccato

- Raccogli `docker compose ps` e le ultime 200 righe del log del servizio che fallisce.
- Leggi [`docs/install/quickstart.it.md`](../install/quickstart.it.md) per i messaggi
  dell'installazione guidata (lo mantiene un'altra sezione della documentazione).
- Per tutto ciò che è raggiungibile da fuori della tua LAN, leggi prima
  [`docs/deploy/`](../deploy/README.md) prima di cambiare l'esposizione.

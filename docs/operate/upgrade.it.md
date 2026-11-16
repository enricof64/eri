[English](upgrade.md) · [Indice](README.md)

# Aggiornamenti e rollback

Un aggiornamento ha tre parti: le immagini, lo schema del database e i servizi
che giri fuori da questo stack (LiteLLM, SearXNG, Home Assistant…). Fai prima il
backup, cambia una cosa alla volta e controlla ogni passo. Esegui i comandi nella
cartella che contiene `docker-compose.yml` e `.env`.

## 0. Cosa fa un'installazione nuova, e come la adotta una vecchia

Un `./install.sh` nuovo ora (a) genera la chiave dei connettori, (b) impone
l'autenticazione REST dopo averla provata, (c) fissa `SB_TAG`. Un'installazione
che ha già un database la tocca solo se lo chiedi:

| Hai | Fai |
|---|---|
| uno stack installato prima di questa modifica | backup del database (§2), poi `./install.sh --harden`: crea la chiave (`CONNECTOR_ENCRYPTION=warn`: i segreti già salvati restano in chiaro finché non lanci `migrate`, [backup-restore.md §6.2](../deploy/backup-restore.md)), registra il token di servizio e porta `REST_AUTH_MODE` a `enforce`, oppure torna a `log` |
| `SB_TAG=latest` nel `.env` | `bash install/upgrade.sh` lo fissa al tag del tuo checkout (chiede il backup) |
| un compose tuo (Unraid, Portainer…) | le stesse idee a mano: monta la chiave, registra `BRAIN_REST_TOKEN` come token `internal-services` (scope `all`, senza scadenza) **prima** di mettere `REST_AUTH_MODE=enforce` |

`install/harden.sh` parte in `log`, crea il token `internal-services` (scope
`all`, non scade) tramite l'API, sostituisce `BRAIN_REST_TOKEN` nel `.env`, lo
verifica su `/v1/mcp-tokens/verify`, imposta `enforce`, ricrea mem0-api ed
eri-rag-api e prova con richieste vere (senza token e con token sbagliato 401,
con il token di servizio 200, proxy della dashboard, chiamata di brain-assist,
scrittura/ricerca/cancellazione di una memoria, modalità dentro i container).
Se una prova fallisce rimette `REST_AUTH_MODE=log` ed esce con errore; il token
resta (vale in entrambe le modalità). Un `internal-services` già esistente e
diverso da quello nel `.env` ferma lo script; un `REST_AUTH_MODE` esportato
nella shell scavalca il `.env` (lo script si rifiuta). Chi manda solo
`X-Admin-Token` senza bearer riceve 401 in `enforce`: manda entrambi.

**`--harden` ruota `BRAIN_REST_TOKEN`** (nel `.env` viene sostituito dal token
registrato). Dentro questo progetto compose tutto segue da solo (si ricreano solo i
servizi già accesi). Ciò che sta **fuori** e tiene il valore vecchio riceve 401 appena
l'auth è imposta: gli script cron dell'host che leggono il token da un file
(`BRAIN_ENV_FILE`), gli hook di sessione, il plugin Hermes, un altro compose come
progetto separato (`docker-compose.code.yml`, `contacts`, `matrix`): dai loro il
valore nuovo dal `.env`. Non revocare mai il token `internal-services` dalla dashboard:
ogni chiamata interna darebbe 401 (rimedio: `REST_AUTH_MODE=log` nel `.env`, ricrea
mem0-api, `./install.sh --harden`). `.env.pre-harden` e `.env.pre-upgrade` contengono
tutti i segreti: cancellali quando tutto si è assestato.

**Se `secrets/connectors/connector.key` si perde, si perdono tutte le
credenziali dei connettori salvate.** Copiala a parte dal dump
([backup-restore.md §6.1](../deploy/backup-restore.md)).

## 1. Scegli la versione: `SB_TAG`

`./install.sh` scrive il tag da sé su un'installazione nuova: il tag di release
(`1.4.2`) se il checkout è esattamente `v1.4.2`, altrimenti `sha-<commit>` se
tutte le immagini lo hanno, altrimenti `latest` con un avviso. Con `--build`,
`local-<commit>`. Per spostarti: `git pull` (o `git checkout v1.4.2`) e
`bash install/upgrade.sh` (o `bash install/upgrade.sh 1.4.2`): mostra tag
attuale e di arrivo, stampa il comando di backup, aspetta la tua conferma,
conserva il vecchio `.env` come `.env.pre-upgrade`, scarica e ricrea i servizi.
Non legge né applica migrazioni: lo spiega il §4.

Ogni immagine del progetto usa `${SB_TAG:-latest}` in `docker-compose.yml`. Imposta
`SB_TAG` nel `.env`. I tag che la CI pubblica (`.github/workflows/images.yml`,
passo dei metadati e relativo commento):

| Tag | Pubblicato quando | Usalo per |
|---|---|---|
| `sha-<7 caratteri>` | un push su `main` (solo per i servizi i cui file sono cambiati) | un commit preciso; immutabile |
| `1.4.2`, `1.4`, `1` | un tag `v*`, es. `v1.4.2` (si costruiscono tutti i servizi) | una release; il pin sicuro per aggiornare tutto lo stack |
| `latest` | un push sul ramo predefinito | niente di ciò che deploi: si sposta |
| `pr-<N>` | una pull request | solo test |

Attenzione, dal commento in testa a `images.yml`: dopo un merge ricevono il nuovo
tag `sha-` solo i servizi cambiati; gli altri tengono l'ultimo. Quindi
`SB_TAG=sha-<commit>` potrebbe non esistere per tutti i servizi. Un tag `v*` li
costruisce tutti.

## 2. Fai prima il backup

1. Esporta il database. Sostituisci `mem0` con il tuo `POSTGRES_USER` e `POSTGRES_DB`:

   ```bash
   docker compose exec -T postgres pg_dump -U mem0 mem0 | gzip > "backup-$(date +%Y%m%d-%H%M).sql.gz"
   ```

2. Sappi cosa il dump non copre. `markdown/`, `agentmemory/`, il grafo Kuzu e altro
   non hanno uno script di backup
   ([backup-restore.md §3.1](../deploy/backup-restore.md#31-state-with-no-backup-at-all)).
   Copia tu quei volumi se ti servono.

## 3. Aggiorna

```bash
# nel .env:  SB_TAG=1.4.2        (o sha-<commit>)
docker compose pull
docker compose up -d
docker compose ps                # ogni servizio Up; "healthy" dove c'è un healthcheck
```

`pull` conta: le immagini del progetto usano `pull_policy: missing`, e nel compose
non c'è `pull_policy: always`. Compose non riscarica un tag che ha già, quindi è
`pull` a prendere un tag mobile. Un nuovo valore di `SB_TAG` viene scaricato
comunque da `up`.

L'immagine del database è fissata in `docker-compose.yml`
(`pgvector/pgvector:…-pg16-bookworm@sha256:…`). Passare da PostgreSQL 16 a 17 non
è un aggiornamento sul posto: il file compose dice che serve un dump e un restore.

## 4. Come girano le migrazioni del database

Le modifiche allo schema avvengono in tre modi, tutti nel codice:

- **mem0-api, a ogni avvio.** Le chiamate `ensure_*` in `mem0-api/mem0api/mounts.py`
  applicano gli schemi di spazi (0006), ticket (0007), documenti di
  progetto (0008), binding dei token (0009), sincronizzazione ticket (0010) e
  cestino (0011) quando lo schema manca. Ognuna controlla prima, poi esegue il
  suo file SQL in una transazione e lo registra in `schema_migrations`. Gli schemi
  esistenti non vengono toccati. Anche le funzioni `_ensure_*` di `mem0-api/mem0api/`
  (`CREATE TABLE IF NOT EXISTS`) girano a ogni avvio.
- **Gli archivi SQLite di brain-assist** (cronologia, agenti, skill). Il loro
  runner, `brain-assist/assist/history/migrations.py`, all'apertura dell'archivio
  applica le migrazioni più recenti dell'ultima versione registrata, ognuna in una
  transazione.
- **`packages/brain_core/db/migrate.py`**, un runner versionato per
  `packages/brain_core/db/migrations/`. Con `--dry-run` non scrive nulla e
  elenca ciò che è in sospeso. Il repo dice che non gira all'avvio dei container
  (`mem0-api/mem0api/insights.py`, un commento nel codice di avvio). Se una release aggiunge
  un file a quella cartella, lancia `--dry-run` prima e dopo l'aggiornamento.

Ogni migrazione di `packages/brain_core/db` è **reversibile o dichiara di non
esserlo** (convenzione e cancello CI nel README di quella cartella): ha un
`rollback/NNNN_nome.sql` oppure una riga `-- irreversible: <motivo>`, e un job CI
le applica tutte, annulla le reversibili dalla più recente confrontando lo schema a
ogni passo e le riapplica. `migrate.py` non esegue mai un down; lo esegui tu, con
`scripts/migrate-down.sh` (§5). Leggi l'intestazione di ogni file prima di
eseguirlo: il default di `rollback/0011_trash.sql` cancella i ticket e i commenti
nel cestino. Non coperti: gli store SQLite di brain-assist (storia, agenti, skill)
hanno un runner proprio e nessun down.

## 5. Rollback

Il rollback delle **immagini** è semplice; lo **schema** non viene annullato
automaticamente, e un mem0-api più nuovo **riapplica** le migrazioni dalla 0006 in
poi quando parte. L'ordine conta: ferma mem0-api, annulla lo schema, rimetti il
vecchio `SB_TAG`, poi `up`.

Prima di ogni aggiornamento: il backup del §2, da tenere finché la versione nuova
non ha girato per un po'. Le migrazioni che non si annullano (si torna indietro
con il backup, non con uno script):

| Migrazione | Down | Perché no |
|---|---|---|
| `0001_baseline` | nessuno | lo schema su cui sta tutto il resto; annullarla butta l'intero database |
| `0003_scope_grants` | nessuno | i permessi dati o tolti dopo vivono solo in `brain_scope_grants`; buttare la tabella cambia in silenzio chi legge le memorie di chi |

Tutte le altre (0004-0014) hanno un file in `rollback/`, che la CI prova a
riportare esattamente lo schema precedente. `python3 scripts/migrations_gate.py
--table` stampa la tabella aggiornata.

Il comando, per le ultime N migrazioni (chiede prima il backup):

```bash
bash scripts/migrate-down.sh -n 2 --dry-run          # il piano e il comando di backup esatto
docker compose exec -T postgres pg_dump -U "$POSTGRES_USER" "$POSTGRES_DB" | gzip > "backup-$(date +%Y%m%d-%H%M).sql.gz"
bash scripts/migrate-down.sh -n 2 --backup-file backup-20261116-1200.sql.gz
# poi: il vecchio SB_TAG nel .env, e
docker compose up -d
```

1. Vedi cosa è stato applicato. Se la tabella esiste, elenca le migrazioni e le date:

   ```bash
   docker compose exec -T postgres psql -U mem0 -d mem0 -c "SELECT version, applied_at FROM schema_migrations ORDER BY version;"
   ```

2. Rimetti il `SB_TAG` precedente nel `.env`, poi `docker compose up -d`.
3. Se la release nuova ha applicato una migrazione che le vecchie immagini non
   reggono, esegui `scripts/migrate-down.sh` (sopra), oppure il
   `rollback/NNNN_*.sql` a mano con
   `psql -v ON_ERROR_STOP=1 --single-transaction -f …` (come dice la sua
   intestazione), oppure ripristina il dump del passo 2
   ([backup-restore.md §5.2](../deploy/backup-restore.md#52-restore-the-databases)).
   Un ripristino perde tutto ciò che è stato scritto dopo il dump.
4. Se nella versione nuova hai attivato la cifratura dei connettori
   (`CONNECTOR_KEY_FILE`), decifra prima, come descritto in
   [backup-restore.md §6.4](../deploy/backup-restore.md#64-rollback). Un'immagine
   vecchia manderebbe il testo cifrato come password.

Il repo prova che ogni down ripristina lo schema, non che un'immagine vecchia regga uno schema nuovo. Considerala
una cosa non verificata: tieni il dump finché la versione nuova non ha girato per un
po'.

## 6. Fissa i servizi che usi

LiteLLM e gli altri servizi fuori da questo stack li fissi tu. Usa un tag esatto o
un digest, mai un tag mobile come `main-latest`. Vedi
[deploy/README.md, «Pin the versions of the services you bring»](../deploy/README.md#pin-the-versions-of-the-services-you-bring)
(in inglese).

## 7. Installazioni nate prima del cambio di nome (Jarvis → ERI)

Il progetto si chiamava Jarvis. I nomi dei container, gli alias dei modelli e
gli id salvati nel database restano quelli con cui sono nati: su un server in
funzione non si rinomina nulla. Il codice ora usa nomi `eri-*` come default,
quindi un'installazione i cui servizi hanno ancora i nomi vecchi imposta queste
variabili (il valore è il nome che l'installazione già usa):

| Servizio | Variabile | Valore su un'installazione vecchia |
|---|---|---|
| mem0-api, mem0-mcp, mem0-ingest, brain-assist | `RAG_API_URL` | `http://jarvis-rag-api:8771` |
| mem0-dashboard | `RAG_UPSTREAM` | `http://jarvis-rag-api:8771` |
| mem0-api, eri-rag-api | `EMBED_MODEL` | l'alias di embedding in uso (era `jarvis-embed`) |
| brain-assist | `OPS_RAG_CONTAINER` | `jarvis-rag-api` |
| brain-assist | `BRAIN_AGENT_USER` | `jarvis` (l'id dell'agente nel registro, tolto dalle viste personali dell'app) |
| MCP del codice (e il suo gemello OAuth) | `MCP_SERVER_NAME`, `CODING_DISPLAY_NAME` | `jarvis-coding`, `Jarvis Coding` |
| cron dell'host, `scripts/*.py` | `LLM_MODEL`, `CRON_METRICS_JOB` | `jarvis`, `cron_jarvis` |
| cron dell'host, `update-graphs.sh` | `GRAPHIFY_IMAGE` | `second-brain-jarvis-coding-mcp:local` |

Cosa continua a funzionare senza variabili:

- `HERMES_PUSH_URL` / `HERMES_PUSH_SECRET` si leggono quando `ERI_PUSH_URL` /
  `ERI_PUSH_SECRET` non sono impostate (mem0-api, mem0-ingest e gli script dell'host);
- le `MAIL_JARVIS_*` si leggono quando la `MAIL_AUTOREPLY_*` corrispondente
  non è impostata; il job risponde ancora a `POST /v1/internal/jobs/mail-jarvis`;
  un `/data/mail_jarvis_state.json` esistente resta il file di stato;
- la tabella `jarvis_rag` e i suoi indici, l'id dell'agente salvato nel
  registro e i grant: invariati, nessuna migrazione;
- le immagini ora si pubblicano come `eri-rag-api` ed `eri-coding-mcp` (le
  cartelle del sorgente hanno gli stessi nomi). I pacchetti `jarvis-rag-api` e
  `jarvis-coding-mcp` del registro non ricevono più tag nuovi ma non si
  cancellano: un'installazione fissata a un loro tag `sha-` continua a
  funzionare, e passare a una versione nuova vuol dire cambiare insieme nome
  dell'immagine e tag. Un compose che rinomina il servizio può tenere
  raggiungibile il vecchio hostname con un alias di rete
  (`aliases: [jarvis-rag-api]`) mentre i client si spostano;
- nelle sessioni di ERI Code i server MCP del proprietario ora si chiamano
  `eri-brain` ed `eri-coding` (runner, proxy di egress e politica della sandbox
  cambiano insieme: code-runner, code-egress e l'immagine della sandbox si
  aggiornano insieme);
- la parola di attivazione Android resta quella che conosce il modello KWS
  incluso («Jarvis»); vedi `brain.wakeWord.*` in `apps/brain-android/androidApp/build.gradle.kts`.

## 8. La ricerca web e' spenta se non la configuri

`SEARXNG_URL` e `FIRECRAWL_URL` valevano per default `http://SearXNG:8080` e
`http://firecrawl-api:3002`; ora sono vuoti, e un `SEARXNG_URL` vuoto significa
che ERI non offre affatto gli strumenti web. Se contavi sui vecchi valori,
impostali esplicitamente (in `brain-assist.env`) **prima** di aggiornare, oppure
usa quello incluso: `COMPOSE_PROFILES=search` e
`SEARXNG_URL=http://searxng:8080` (o `./install.sh --with-search`).

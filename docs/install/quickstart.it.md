# Avvio rapido: ERI Brain sul tuo computer (profilo minimo)

*English: [quickstart.md](quickstart.md). In caso di differenze vale la versione inglese.*  
*Note specifiche della piattaforma: [Installa per piattaforma](README.it.md)*

Questa guida installa il **profilo minimo** di ERI Brain su una macchina, con
un comando: un Mac con Docker Desktop, oppure Linux. Il modello linguistico lo
porti tu: **qualsiasi API compatibile OpenAI**, di un fornitore cloud o di un
tuo server. Non servono GPU né modelli in locale.

Tempo: circa 10 minuti se le immagini si scaricano, 15-25 minuti se si
costruiscono sulla tua macchina.

## Core, completo, o un pezzo alla volta

ERI è modulare. Parti dal **core** e aggiungi pezzi; **full** è la scorciatoia
che aggiunge tutti i pezzi che non richiedono niente di tuo.

| | Servizi | Cosa dà |
|---|---|---|
| **core** (predefinito) | `postgres`, `mem0-api`, `eri-rag-api`, `mem0-mcp`, `brain-assist`, `mem0-dashboard`, `mem0-ingest` | Chat con ERI, agenti, skill, timer, memorie, diario, ricerca unificata, ricerca nei documenti che colleghi, server MCP, meteo. **Niente** ricerca web, calendario o archivio di attività, conversione di file: ERI lo dice invece di fallire. |
| **full** (`./install.sh --profile full`) | core + `searxng`, `radicale` + `caldav`, `gotenberg` | core + ricerca web e ricerca approfondita, calendario, «Oggi» e attività (un server CalDAV incluso: Nextcloud non serve; i telefoni si sincronizzano in CalDAV), conversione di file in PDF. I limiti di memoria dei container aggiunti sommano circa 1,9 GB (l'uso reale non è misurato). |
| **custom** (`--profile custom`, o le domande alla prima installazione interattiva) | core + i pezzi che scegli | Uno qualsiasi dei precedenti, più il reranker (`--with-rerank`, ~5 GB, amd64). |

Fuori da `full`, di proposito: l'accesso col tuo provider di identità (`auth`,
serve un provider OIDC), il reranker (circa 5 GB) e tutto ciò che è un servizio
**tuo**: file e note (oggi solo Nextcloud), documenti scansionati (Paperless),
foto (Immich), contatti (Monica), e-mail, Home Assistant, WhatsApp, gli agenti
ricette / finanza / salute, ERI Code. Li colleghi da *Impostazioni → Moduli
collegati*. **Impostazioni → Funzioni** elenca per te ogni riga della tabella
qui sotto: cosa funziona, cosa manca e l'unica cosa da fare.

Rilanciare `./install.sh` mantiene i profili che `.env` ha già
(`COMPOSE_PROFILES`); `--profile core` non spegne mai un pezzo, non aggiunge
niente. Per toglierne uno, modifica `COMPOSE_PROFILES` e lancia
`docker compose --profile <nome> down`.

## Cosa ottieni

Il profilo minimo è il **nucleo**: gli bastano Docker e un endpoint di
modelli. Il resto richiede un **provider** (un servizio tuo, che ogni persona
collega in *Impostazioni → Moduli collegati*) o un **modulo** facoltativo.

| Funzione | Richiede | Provider |
|---|---|---|
| Chat con ERI, agenti, skill, timer | nucleo | — |
| Memorie, diario, ricerca unificata | nucleo | — |
| Ricerca nei documenti (RAG, embedding) | nucleo; i documenti arrivano da una fonte qui sotto | — |
| Server MCP per i client AI | nucleo | — |
| Task (ERI Task, strumenti dei task) | un archivio di task | profilo `calendar` (CalDAV incluso); oppure Nextcloud (CalDAV), qualsiasi server CalDAV, Vikunja |
| Calendario | CalDAV | profilo `calendar` (incluso, Radicale); oppure qualsiasi server CalDAV |
| File, note (ERI Note) | Nextcloud | **oggi: solo Nextcloud** |
| Documenti scansionati / foto / contatti | Paperless-ngx / Immich / Monica | — |
| E-mail | IMAP + SMTP | qualsiasi fornitore di posta |
| WhatsApp | `wa-bridge` | — |
| Casa | Home Assistant | — |
| Ricette / finanze / salute *(sperimentali)* | profilo `chef` / `finance` / `health` + Mealie / Wealthfolio / Open Wearables | — |
| Ricerca web | profilo `search` (SearXNG incluso) o il tuo `SEARXNG_URL` | — |
| Voce | un endpoint STT/TTS | qualsiasi API audio compatibile OpenAI |
| ERI Code *(sperimentale)* | lo stack `code-runner` | — |
| Login per più persone; «Accedi con…» nelle app e nel CLI | profilo `auth` + OIDC | qualsiasi provider OIDC |

**Senza Nextcloud, circa metà delle funzioni per ora non è disponibile.**
I provider sono intercambiabili (`TaskBackend`, connettori, provider OIDC):
Nextcloud è la prima implementazione, e altri provider cloud si possono
aggiungere accanto. Tabella completa e riferimenti:
[README → What you get](../../README.md#what-you-get),
[ADR 0001](../adr/0001-eri-task-backbone.md),
[ADR 0007](../adr/0007-pluggable-sign-in-for-apps-and-cli.md),
[CONTRIBUTING.md](../../CONTRIBUTING.md).

I servizi del profilo minimo:

| Servizio | A cosa serve |
|---|---|
| `mem0-dashboard` | L'interfaccia web (http://localhost:8769), con la scheda **Chat** |
| `brain-assist` | L'assistente (ERI): chat, strumenti, task, promemoria, agenti |
| `mem0-api` | Memorie, diario, utenti, `/v1/ask` |
| `eri-rag-api` | Ricerca nei documenti |
| `mem0-ingest` | Legge a intervalli i servizi collegati (calendario, file…) |
| `mem0-mcp` | Server MCP, per usare le memorie da Claude, Cursor… |
| `postgres` | Il database (pgvector) |

Restano fuori dal profilo minimo, e si aggiungono dopo:

- la ricerca web (`--with-search`: un piccolo SearXNG, solo rete interna, ~512 MB; senza, ERI non ha strumenti web e lo dice invece di fallire);
- calendario e attività senza Nextcloud (`--with-calendar`);
- il reranker (`--with-rerank`);
- il login col tuo provider di identità (`docs/deploy/oidc.md`);
- voce, ricerca web, WhatsApp, gli strumenti di codice (ERI Code);
- gli agenti Chef / Finance / Health (sperimentali, profili del `docker-compose.yml`).

## Cosa serve

1. **Docker.**
   - macOS: [Docker Desktop](https://docs.docker.com/desktop/), avviato.
   - Linux: Docker Engine con il plugin compose.
   - Docker Compose **2.24 o più recente** (`docker compose version`).
2. **Almeno 6 GB di RAM per Docker** e circa 15 GB di disco libero.
3. **git**, per clonare il repository.
4. **Un endpoint compatibile OpenAI** e quattro dati:

   | Cosa | Esempio |
   |---|---|
   | URL base, che finisce con `/v1` | `https://api.example.com/v1` |
   | Chiave API (può essere vuota per un tuo server) | `sk-…` |
   | Nome del modello di chat, come lo chiama il fornitore | `my-chat-model` |
   | Modello di embedding a **1024 dimensioni** | `bge-m3` |

   Esempi di endpoint:

   - un fornitore ospitato (OpenAI, OpenRouter, Groq, Mistral…);
   - un gateway tuo (LiteLLM);
   - un server di modelli tuo (vLLM, `llama-server` di llama.cpp, Ollama).

   L'endpoint deve essere raggiungibile **dai container**, non solo dal
   browser. Se passa da una VPN (Tailscale, WireGuard…), tienila accesa:
   Docker Desktop la usa.

   Prima di scegliere, leggi l'avviso sugli embedding qui sotto.

> **Embedding: 1024 dimensioni, scelte una volta.** ERI salva vettori di
> esattamente 1024 numeri, e il modello non si cambia dopo il primo documento
> indicizzato: andrebbe ricalcolato tutto. Il modello di riferimento è
> `bge-m3`, che molti fornitori non offrono.
>
> - I `text-embedding-3-*` di OpenAI danno 1536 o 3072 dimensioni: non
>   vanno bene.
> - Se il fornitore della chat non ha un modello a 1024, prendi gli embedding
>   da un altro endpoint: `EMBED_BASE_URL` ed `EMBED_API_KEY` nel `.env`.
>   Va bene anche Ollama sul tuo computer, con `ollama pull bge-m3`.
>
> L'installer controlla la dimensione e ti ferma prima di indicizzare
> qualsiasi cosa.

## Installazione

```bash
git clone https://github.com/enricof64/eri.git
cd eri
./install.sh
```

L'installer chiede:

- l'endpoint, la chiave (non si vede mentre la scrivi) e il modello di chat;
- se vuoi, un modello di ragionamento e uno veloce (Invio = lo stesso);
- il modello di embedding;
- cosa installare: core (predefinito), full o custom;
- il tuo id utente, nome ed e-mail;
- il fuso orario (lo rileva da solo).

Poi:

1. scrive `.env` e `brain-assist.env` (permessi 600). I segreti interni li
   genera sulla tua macchina e non li stampa;
2. scarica le immagini, oppure **le costruisce sulla tua macchina** se il
   download viene rifiutato (per esempio finché non sono pubbliche);
3. avvia i sette servizi e aspetta gli health check;
4. esegue le prove finali:
   - la dashboard risponde;
   - brain-assist è sano;
   - il modello di chat risponde;
   - gli embedding hanno 1024 dimensioni;
   - una memoria viene scritta, ritrovata e cancellata;
5. **indurisce** l'installazione nuova (di default; `--no-harden` salta la seconda parte):
   - genera la **chiave dei connettori** in `secrets/connectors/connector.key`
     (modo 600) e fa rifiutare l'avvio a mem0-api senza di essa
     (`CONNECTOR_ENCRYPTION=required`);
   - registra il token di servizio interno, porta l'autenticazione REST da
     `log` a `enforce` (una richiesta senza token valido riceve 401), la prova
     con richieste vere e **torna a `log` da sola** se una prova fallisce;
6. stampa l'indirizzo e i prossimi passi.

Anche le immagini sono fissate: un `.env` nuovo riceve `SB_TAG=<release o tag
sha- di questo checkout>` (con `--build`, `local-<commit>`), non `latest`. Se il
registro non è raggiungibile, o i pacchetti sono privati, ripiega su `latest`
e lo dice.

> [!WARNING]
> **Fai una copia di `secrets/connectors/connector.key`** (fuori da questa
> macchina, non accanto al dump del database). Se si perde, le credenziali
> salvate in *Moduli collegati* (token, password) non si recuperano: le
> reinserisci. Nient'altro è toccato. Dettagli:
> [backup-restore.md §6](../deploy/backup-restore.md).

Se l'ultima riga dell'installer dice che l'autenticazione REST è in modalità
`log`, una richiesta senza token viene solo registrata. Non esporre lo stack
oltre questa macchina finché `./install.sh --harden` non finisce con `enforce`.

Senza domande, per esempio con il preset completo:

```bash
LLM_BASE_URL=https://api.example.com/v1 LLM_API_KEY=sk-... \
LLM_MODEL=my-chat-model EMBED_MODEL=bge-m3 ./install.sh -y --profile full
```

`./install.sh --help` elenca tutte le opzioni: `--profile core|full|custom`, `--build`, `--pull`,
`--with-rerank`, `--with-search`, `--with-calendar`, `--with-convert`, `--lan`, `--skip-smoke`,
`--no-harden`, `--harden` (solo l'indurimento, su uno stack acceso), `--wait`.

## Primi passi

1. Apri **http://localhost:8769**.
2. Nella scheda **Chat**, fai una domanda. Poi dì a ERI qualcosa di te
   ("ricorda che preferisco il tè") e richiedilo in una chat nuova.
3. Collega i tuoi servizi (calendario, file, note) dalle impostazioni della
   dashboard, nei moduli collegati. Ognuno collega i propri.
4. Crea un task ("ricordami domani alle 9 di chiamare il dentista"). Serve
   un archivio di task collegato (Nextcloud o un altro server CalDAV, oppure
   Vikunja): il profilo minimo non ne ha.
5. Riempi un Brain vuoto: **Impostazioni → Importa da un altro assistente**
   ti dà un prompt per ChatGPT, Claude o Gemini e ti lascia controllare ogni
   fatto che torna prima che sia salvato. Nessun modello legge ciò che incolli.

> [!WARNING]
> **Su un'installazione nuova le chat normali non lasciano memorie.** A fine
> conversazione ERI estrae i fatti durevoli, ma `MEMORY_END_SESSION_MODE` è
> `dry_run` di default: scrive solo nel log cosa *salverebbe*. Le memorie
> salvate con lo strumento `remember`, i fatti importati e quelli aggiunti a
> mano si salvano comunque. Per far salvare i fatti alle chat, imposta
> `MEMORY_END_SESSION_MODE=live` nell'ambiente di brain-assist e riavvialo. La
> scheda di primo avvio della dashboard e la pagina di import avvisano quando
> la modalità è `dry_run`.

## Note per macOS

- **Apple Silicon (M1-M4).**
  - L'installer usa le immagini multi-architettura (`SB_TAG=multiarch`)
    quando sono pubblicate.
  - Altrimenti hai due strade. `./install.sh --build` costruisce immagini
    arm64 native: più lento la prima volta, poi il più veloce. Senza,
    Docker Desktop esegue le immagini amd64 in emulazione: funziona, ma è
    più lento.
  - Per l'emulazione attiva *Settings → General → Use Rosetta for
    x86_64/amd64 emulation*.
- **Risorse di Docker Desktop.** Almeno 6 GB di memoria e 4 CPU
  (*Settings → Resources*). L'installer avvisa se ne vede meno.
- **Un server di modelli sul Mac stesso** (Ollama, LM Studio, llama.cpp):
  - dentro un container `localhost` è il container, non il Mac. Usa
    `http://host.docker.internal:<porta>/v1`.
  - L'installer riscrive da solo `localhost` / `127.0.0.1`.
  - Se il server ascolta solo su loopback, fallo ascoltare su tutte le
    interfacce (per Ollama: `OLLAMA_HOST=0.0.0.0`).
- **bash.** macOS ha bash 3.2. `install.sh` è scritto per quella, quindi
  `./install.sh` funziona con la shell di sistema.
- **Stop.** Con il Mac in stop i container si fermano e ripartono al
  risveglio. I job programmati (briefing del mattino, ingest) girano alla
  prima occasione.

## Calendario e attività senza Nextcloud

`./install.sh --with-calendar` (oppure `COMPOSE_PROFILES=calendar` nel `.env` e
poi `./install.sh`) avvia accanto a ERI un piccolo server CalDAV, Radicale, e dà a
ogni persona un account e un calendario chiamato **Personal** che contiene
eventi e attività, come quello di Nextcloud. Il calendario in chat, la vista
«Oggi» e ERI Task funzionano senza nient'altro.

- **Account.** L'installer ne crea uno per ogni persona attiva senza calendario
  (rilancialo dopo aver aggiunto qualcuno). La password è casuale, il server la
  conserva con hash (bcrypt) e il registro la tiene cifrata come collegamento
  *CalDAV* della persona (Impostazioni → Moduli collegati); non viene mai
  stampata. Per usare un telefono, scegli una password tua: Impostazioni →
  Moduli collegati → Calendario (CalDAV), poi cambiala nel server con
  `docker compose exec radicale htpasswd -B /var/lib/radicale/users <il tuo id>`
  e salva lo stesso valore nel collegamento.
- **Telefoni e altre app.** Pubblica prima il server sulla tua rete
  (`SB_CALENDAR_PORT=5233` nel `.env`, poi `docker compose up -d`; leggi
  [docs/deploy/reverse-proxy.md](../deploy/reverse-proxy.md): sono i calendari
  delle persone e in LAN la connessione è HTTP semplice). Poi aggiungi un account
  CalDAV: **DAVx5** su Android, *Impostazioni → Calendario → Account → Aggiungi
  → Altro → CalDAV* su iOS. Server `http://<questa macchina>:5233/dav/<il tuo id>/`,
  il tuo id e la password. Lo stesso calendario compare sul telefono e in ERI.
- **Cos'è.** Radicale (GPL-3.0, container separato, immagine ufficiale), dietro un
  piccolo Caddy che lo serve sotto `/dav/`; il codice CalDAV di `mem0-api` legge
  quell'URL senza modifiche. I dati stanno nel volume `radicale-data`: includilo
  nei backup. Limiti di memoria: 256 MB e 128 MB (l'uso reale non è stato misurato).
- **Cosa non è.** Niente condivisione fra persone, niente calendario web, niente
  inviti per e-mail: servono un server più completo (Nextcloud) o il file dei
  diritti di Radicale, che puoi modificare nel volume.

## Dal giorno dopo

| Voglio… | Fai così |
|---|---|
| vedere lo stato | `docker compose ps` |
| leggere i log | `docker compose logs -f brain-assist` (o un altro servizio) |
| fermare / riavviare | `docker compose stop` / `./install.sh` (avvio + prove) |
| cambiare modello, chiave o endpoint | modifica `.env`, poi `./install.sh` (riallinea `brain-assist.env`). Una variabile esportata nella shell (`LLM_API_KEY`…) vince sul `.env` (l'installer avvisa quando i due valori sono diversi): prima fai `unset` |
| liberare disco dopo una build | `docker builder prune` (la cache di build può occupare diversi GB) |
| aggiornare | `git pull && bash install/upgrade.sh` (mostra il piano, chiede il backup, sposta `SB_TAG`): [guida](../operate/upgrade.it.md) |
| tenere una versione fissa | l'installer fissa già `SB_TAG`; per sceglierne un altro `bash install/upgrade.sh <tag>` |
| indurire un'installazione fatta prima (chiave connettori, auth REST) | `./install.sh --harden` dopo un backup del database |
| aprirlo alla mia rete | prima `docs/deploy/reverse-proxy.md`, poi `./install.sh --lan` |
| fare il backup | `docs/deploy/backup-restore.md` |
| **ripartire da zero (cancella TUTTI i dati)** | `docker compose down -v`, poi cancella `.env` e `brain-assist.env` |

Rilanciare `./install.sh` è sempre sicuro:

- tiene `.env`, i segreti generati, la chiave dei connettori e il database;
- non cambia `SB_TAG` né `REST_AUTH_MODE` (lo fanno `install/upgrade.sh` e `--harden`);
- completa solo ciò che manca;
- riscarica o ricostruisce le immagini e ripete tutte le prove.

## Problemi comuni

| Messaggio | Cosa vuol dire / cosa fare |
|---|---|
| `Docker is installed but not running` | Apri Docker Desktop e aspetta "Engine running". |
| `the pull failed … building locally instead` | Normale finché le immagini sono private o il registro non si raggiunge. La build richiede 5-15 minuti. |
| `FAIL chat … HTTP 401` / `refuses the key` | Chiave sbagliata o scaduta: correggi `LLM_API_KEY` nel `.env`, poi `./install.sh`. |
| `FAIL chat … HTTP 404` | Nome del modello sbagliato per quel fornitore (`LLM_MODEL`). |
| `FAIL chat … URLError` / `ConnectError` | I container non raggiungono l'endpoint. Prova l'URL dal Mac, usa `host.docker.internal` per un server sul Mac, e controlla che VPN o firewall non lo blocchino. |
| `FAIL embeddings … N dimensions, ERI needs 1024` | Scegli un `EMBED_MODEL` a 1024 dimensioni (vedi sopra) **prima** di usare ERI. |
| `not healthy: mem0-api …` | L'installer stampa le ultime righe di log. Il resto lo vedi con `docker compose logs mem0-api`. |
| `a postgres-data volume already exists` | Hai cancellato `.env` ma non il database. Rimetti il vecchio `.env`, oppure riparti da zero (`docker compose down -v`). |
| porta già in uso | Cambia `SB_DASHBOARD_PORT` (es. `127.0.0.1:8780`) nel `.env`, e insieme `CORS_ORIGINS`. |
| `no task store linked` / lista dei task vuota | Nessun archivio di task: collega Nextcloud, CalDAV o Vikunja nei *Moduli collegati*. |
| CLI `eri` su macOS: `EHOSTUNREACH` verso un server della tua rete | È la privacy «Rete locale» di macOS. In *Impostazioni di Sistema → Privacy e sicurezza → Rete locale* spegni e riaccendi l'app del terminale, poi chiudi il terminale con Cmd+Q e riaprilo. |

## Cosa non è verificato

- `install.sh` è provato in CI su una VM Linux pulita. Il workflow
  `install-smoke.yml` costruisce le immagini, usa un endpoint finto compatibile
  OpenAI, lancia l'installer due volte e controlla gli helper con bash 3.2.
- Una prima installazione su un Mac Apple Silicon pulito, seguendo solo
  questa pagina, è riuscita il 2026-10-21: circa 7 minuti, immagini
  costruite in locale, tutte le prove verdi. Quello che ne è uscito è qui.
  Su altro hardware non ci sono ancora resoconti.

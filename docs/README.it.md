# Mappa della documentazione

*English: [README.md](README.md)*

Trova la pagina da ciò che ti serve fare. Ogni link apre il documento che
risponde.

| Devo… | Leggi |
|---|---|
| Installare ERI Brain sul mio computer | [Guida rapida](install/quickstart.it.md) ([en](install/quickstart.md)) |
| Installa su Linux, macOS o Unraid (note sulla piattaforma) | [Installa per piattaforma](install/README.it.md) ([en](install/README.md)) |
| Sapere di che hardware ha bisogno | [Requisiti hardware](#requisiti-hardware) qui sotto |
| Imparare a usarlo | [Usare ERI](guide/using-eri.it.md) |
| Condividere progetti con altre persone | [Spazi e progetti](guide/spaces-and-projects.it.md) |
| Collegare Nextcloud, calendario, posta, Home Assistant o altri servizi | [Moduli](guide/modules/README.md) |
| Sapere quali parti sono stabili e quali sperimentali | [Stabile e sperimentale](#stabile-e-sperimentale) qui sotto |
| Capire come si incastrano le parti | [README: Architecture](../README.md#architecture), [Architettura per sviluppatori](dev/architecture.md) (in inglese) |
| Aggiornare, risolvere un problema, cambiare un'impostazione | [Aggiornamento](operate/upgrade.md), [Risoluzione problemi](operate/troubleshooting.md), [Configurazione](operate/configuration.md) |
| Metterlo su internet o sulla LAN | [Deploy ed esposizione](deploy/README.md) |
| Fare backup e ripristino dei dati | [Backup e ripristino](deploy/backup-restore.md) |
| Contribuire con codice o documentazione | [CONTRIBUTING](../CONTRIBUTING.md), [Guide per sviluppatori](dev/README.md), [AGENTS](../AGENTS.md) |
| Segnalare una vulnerabilità o leggere il modello di sicurezza | [SECURITY](../SECURITY.md), [Sicurezza per sviluppatori](dev/security.md) |
| Controllare la licenza e il codice di terzi | [LICENSE](../LICENSE), [Avvisi di terze parti](../THIRD_PARTY_NOTICES.md) |

## Requisiti hardware

- **Docker:** Docker Desktop su macOS, o Docker Engine con il plugin compose su
  Linux. Docker Compose 2.24 o più recente.
- **Memoria:** almeno 6 GB per Docker. Su Docker Desktop, assegna anche 4 CPU.
- **Disco:** circa 15 GB liberi.
- **GPU:** non serve. Non serve nemmeno un modello locale: funziona un modello
  solo cloud. Il reranker gira su CPU.
- **Modello:** qualunque endpoint compatibile con OpenAI, ospitato o tuo. Il suo
  modello di embedding deve restituire 1024 dimensioni (`bge-m3` è il riferimento).
- **git**, per clonare il repository.

Fonte: [Guida rapida, «What you need»](install/quickstart.md#what-you-need)
(in inglese), [README, Architecture](../README.md#architecture).

## Architettura in breve

Riassunto dei livelli di [docs/dev/architecture.md](dev/architecture.md), che è
solo in inglese.

- **Client:** la dashboard nel browser, le app Android, i client MCP e qualunque
  app LLM che usa strumenti.
- **Edge:** nginx dentro `mem0-dashboard` serve la UI web e inoltra `/api`,
  `/rag` e `/assist`. Un reverse proxy che gestisci tu davanti si occupa di TLS
  e del login.
- **Servizi:**
  - `mem0-api`: persone, token, memorie, journal, `/v1/ask`, connettori.
  - `brain-assist`: l'assistente, con chat, strumenti, agenti, approvazioni,
    pianificazioni.
  - `eri-rag-api`: chunk dei documenti, embedding, ricerca ibrida, reranker.
  - `mem0-ingest`: legge i tuoi connettori su pianificazione.
  - `mem0-mcp` e `eri-coding-mcp`: server MCP per i client AI.
- **Server di strumenti:** agenti come Chef, Finance e Health (**sperimentali**,
  vedi [Stabile e sperimentale](#stabile-e-sperimentale)), o i tuoi. Sono
  servizi HTTP descritti da OpenAPI; ogni chiamata porta l'identità firmata di chi
  chiede.
- **Archiviazione:** PostgreSQL con pgvector tiene memorie, documenti, utenti,
  token e credenziali dei connettori. `brain-assist` tiene i suoi file SQLite in
  `/data`.
- **Modello:** un solo endpoint compatibile con OpenAI serve chat, embedding e,
  se attivi la voce, audio.

## Stabile e sperimentale

**Stabile**: il nucleo, cioè memorie, documenti e ricerca (RAG), journal,
task, chat e assistente, dashboard e app Android. Gli aggiornamenti tengono
funzionanti le loro API e i dati salvati; un cambio incompatibile è descritto
nella [guida all'aggiornamento](operate/upgrade.it.md).

**Sperimentale**: gli agenti **Finance**, **Health** e **Chef**
(`finance-agent`, `health-agent`, `chef-agent`), **ERI Code** e la modalità
offline del telefono. Funzionano e
sono in uso ogni giorno, ma API, nomi degli strumenti e dati salvati possono
cambiare o sparire fra un rilascio e l'altro senza migrazione, e non c'è
garanzia di correttezza. Non usarli per decisioni che contano (soldi, salute)
e tieni una copia tua di quello che ci inserisci. Nella dashboard le sezioni
Finanza e Salute hanno il badge **BETA**: vuol dire la stessa cosa.

Fonte: [README, Stable and experimental](../README.md#stable-and-experimental).

## Licenza

ERI è sotto **AGPL-3.0-only** ([LICENSE](../LICENSE)); le versioni pubblicate
prima del cambio restano MIT per chi le ha già ([testo](../LICENSES/MIT-pre-agpl.txt)).
Se esegui una versione *modificata* e la offri ad altri via rete, devi offrire
loro il sorgente della tua versione. Uso personale, familiare o aziendale senza
modifiche: nessun obbligo. Licenze commerciali: possibili per il codice scritto
dall'autore, si chiedono con la
[richiesta dedicata](https://github.com/enricof64/eri/issues/new?template=commercial-licence.yml).
Per contribuire serve la firma `Signed-off-by` ([CONTRIBUTING.it.md](../CONTRIBUTING.it.md)).
Dettagli e ragioni: [`docs/legal/licensing-notes.md`](legal/licensing-notes.md) (in inglese).


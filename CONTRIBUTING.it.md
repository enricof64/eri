# Contribuire

*Versione inglese: [CONTRIBUTING.md](CONTRIBUTING.md)*

Grazie per essere qui. Questo progetto è un sistema personale in uso, in corso
di trasformazione in qualcosa che chiunque possa installare. Per questo i
contributi più preziosi oggi sono quelli che lo fanno funzionare su una macchina
che non è quella dell'autore.

Lavori con un agente di programmazione (Claude Code, Codex, Cursor…)? Indicagli
[`AGENTS.md`](AGENTS.md): mappa del repo, comandi CI esatti e regole ferree.
Le guide per attività — connettori, tool server, strumenti built-in, Android,
dashboard, test, sicurezza — sono in [`docs/dev/`](docs/dev/README.md) (in
inglese).

## Prime contribuzioni utili

- **Un'installazione su una macchina che non è quella dell'autore, e il
  resoconto di cosa non ha funzionato.** `docker-compose.yml` esiste ed è scritto
  per un clone pulito — volumi con nome, nessun percorso assoluto, tutto guidato
  da `.env.example` — e l'immagine della dashboard contiene tutto l'albero
  statico. Quello che manca è la prova che funzioni: non è mai stato avviato da
  nessuna parte. Un report di primo avvio, anche impietoso, vale più di qualunque
  patch.
- **Un nuovo connettore.** Un file in `packages/brain_core/connectors/`, nessun
  passaggio di registrazione. Leggi prima
  [`packages/brain_core/connectors/CONTRIBUTING.md`](packages/brain_core/connectors/CONTRIBUTING.md)
  (in inglese): contiene un template commentato e le trappole da conoscere.
- **Traduzione e i18n.** Gran parte dell'interfaccia e della documentazione
  inline è in italiano.
- **Test.** Vedi sotto.

## Regole di base

- **Nessuna nuova dipendenza senza una ragione forte.** Standard library e ciò
  che è già incluso nel repo. Un SDK in più per un solo connettore è un punto di
  rottura in più per l'intera ingestione.
- **Commenta il *perché*, non il *cosa*.** Le trappole scoperte con fatica — un
  parametro che un'API omette in silenzio se non lo chiedi, un header che va
  sovrascritto invece di rimosso — vanno accanto al codice che le evita, altrimenti
  qualcuno le "semplificherà" via.
- **Nessun segreto nei log**, mai, e niente `print`.
- **Le librerie non importano i servizi.** Se `brain_core` ha bisogno di qualcosa
  da `server.py` o `ingest.py`, sposta quel codice in `brain_core`.
- **Non committare mai dati personali.** Leggi `.gitignore` prima di aggiungere
  percorsi: esclude le directory dati live, che contengono informazioni personali
  di terzi. Un segreto si può ruotare; i dati altrui, una volta pubblicati, non si
  possono ritirare.

## Sviluppo locale e test

La libreria condivisa ha suite offline: niente rete, niente database, niente
container. Dalla radice del repo:

```bash
python3 -m pytest packages/brain_core/auth/test_auth.py -q
python3 -m pytest packages/brain_core/scopes/test_scopes.py -q
python3 packages/brain_core/connectors/test_registry.py
```

I due servizi con più parti in movimento hanno una suite a loro volta. Simulano
la rete al confine dei moduli, quindi girano ovunque in meno di un secondo:

```bash
python3 -m pytest mem0-ingest/test_ingest.py -q       # la pipeline di ingest
python3 -m pytest eri-rag-api/test_search.py -q    # chunking, RRF, reranking
```

Il set completo di controlli, come lo esegue la CI, è in
[`AGENTS.md`](AGENTS.md) (sezione "Run the checks exactly as CI does"). In breve:

- lint: `ruff check --config .github/ruff.toml .`, `node scripts/i18n-lint.mjs`,
  `node scripts/ui-lint.mjs`;
- dashboard: `node --test mem0-dashboard/tests/*.test.mjs`;
- Python: una suite per directory, ciascuna lanciata dalla propria cartella
  (`cd packages && python -m pytest brain_core -q`, `cd mem0-api && python -m pytest tests -q`, e così via);
- `eri-pi` (Node 22): `npm ci && npm run lint && npm test`;
- `wa-bridge` (Go): `gofmt -l .`, `go vet ./...`, `go test ./... -count=1`.

Ogni nuova funzionalità deve essere testabile allo stesso modo. Se un test per
passare ha bisogno di un servizio attivo, sta testando il servizio, non il codice.

## Integrazione continua (CI)

- **`pr.yml`** parte per ogni PR verso `main`. Prima esegue i controlli veloci
  (`checks.yml`: gitleaks, licenze, versioni fissate, e lint quando la PR tocca
  codice che lo usa). Solo se sono verdi partono `tests.yml`, `images.yml` e le
  app Android toccate. Il controllo richiesto per il merge è un unico job,
  "Checks result".
- Le PR che toccano solo documentazione (`docs/`, `*.md`) saltano lint e test;
  gitleaks gira sempre.
- **Runner.** Ogni job legge `runs-on` dalla variabile di repository `CI_RUNNER`
  (una lista JSON di label). Se non è impostata, i job usano `ubuntu-24.04`.
  **Mai** puntare `CI_RUNNER` a un runner self-hosted su un repository pubblico:
  le PR da fork eseguirebbero il loro codice su quella macchina.
- **Pinned versions.** Nulla che un'immagine o un workflow installa può essere
  "mobile". Dettagli in [`docs/dev/pinning.md`](docs/dev/pinning.md) (in inglese).

Se una CI è rossa, il job scrive un riepilogo con il comando esatto per
riprodurre il problema. Guida completa: [`docs/dev/testing-and-ci.md`](docs/dev/testing-and-ci.md).

## Sicurezza

Se trovi una vulnerabilità — soprattutto se tocca identità, risoluzione degli
scope o gestione delle credenziali — segnalala in privato con il modulo di
GitHub per gli advisory di sicurezza, non con una issue pubblica. Vedi
[SECURITY.md](SECURITY.md).

## Codice di condotta

Il progetto segue il [Contributor Covenant](CODE_OF_CONDUCT.md), versione 2.1.
Vedi [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Pull request

Piccolo e mirato batte grande e completo. Spiega nella descrizione cosa hai
cambiato e perché; se è un cambiamento di comportamento, scrivi com'era prima.

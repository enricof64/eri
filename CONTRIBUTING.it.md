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
  inline è in italiano. Nuove lingue benvenute: vedi [Traduzioni](#traduzioni).
- **Test.** Vedi sotto.

## Traduzioni

Per tradurre ERI non serve Git. Quando il repository sarà pubblico il
programma di traduzione (Weblate) verrà collegato qui; fino ad allora si
modificano direttamente i file. In breve:

- **Dove stanno le stringhe.** `i18n/src/<lingua>/<dominio>.json` (vedi
  [`i18n/README.md`](i18n/README.md), in inglese). Oggi la dashboard web legge
  ancora `mem0-dashboard/locales/*.json`, tenuti allineati.
- **Aggiungere una lingua.** Apri una issue «language: xx» (o chiedilo in
  Weblate); un maintainer la registra come `draft` in `i18n/config.json`. Poi si
  traduce; passo per passo: [`docs/translating.it.md`](docs/translating.it.md).
- **Regole.** Lascia i segnaposto (`{name}`, `#`) identici; leggi la nota di
  contesto; non tradurre le chiavi. **Non si traduce mai:** prompt di sistema e
  descrizioni degli strumenti, ID degli strumenti, codici di errore, nomi di
  prodotto (ERI, Brain, Chat, Note, Task), nomi dei campi API, contenuti
  dell'utente.
- **Soglia di pubblicazione.** Una lingua è mostrata agli utenti al **90%
  tradotta e revisionata**, e al **100%** delle stringhe di sicurezza (errori,
  onboarding, approvazioni). Sotto resta nascosta e ricade sull'inglese.
- **Revisione.** Ogni traduzione è rivista da un secondo madrelingua.
- **Traduzione automatica** ammessa solo come **bozza**, con revisione umana
  prima della pubblicazione.
- **Licenza delle traduzioni.** Inviando una traduzione, da Weblate o con una
  pull request, la contribuisci alle stesse condizioni di ogni altro
  contributo: DCO e **AGPL-3.0-only** (vedi sotto), e confermi che è lavoro tuo.
  I commit di Weblate non hanno `Signed-off-by`: questa frase fa da firma.
- **Controlli prima di una pull request:** `node scripts/i18n-check.mjs` e
  `node scripts/i18n-lint.mjs`.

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
python3 -m pytest mem0-ingest -q                       # la pipeline di ingest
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
  Le PR da fork ripiegano su `ubuntu-24.04` (guardia in ogni `runs-on`, verificata
  da `.github/scripts/runner-guard-check.py`); su un repository pubblico conviene
  comunque non puntare `CI_RUNNER` a un runner self-hosted.
- **Pinned versions.** Nulla che un'immagine o un workflow installa può essere
  "mobile". Dettagli in [`docs/dev/pinning.md`](docs/dev/pinning.md) (in inglese).

Se una CI è rossa, il job scrive un riepilogo con il comando esatto per
riprodurre il problema. Guida completa: [`docs/dev/testing-and-ci.md`](docs/dev/testing-and-ci.md).

### Costo della CI: leggero a ogni push, pesante una volta

**Prima di fare push, lancia `scripts/precheck.sh`.** In pochi secondi e senza rete
esegue solo i controlli che la tua modifica può far diventare rossi (lint, i18n,
numeri di SPEC, privacy-guard, i test toccati, conflitti con `origin/main`);
`--fast` e `--all` sono le varianti più corta e più lunga. Una CI rossa costa
tempo di coda a tutti.

Un push su una PR esegue solo i controlli leggeri. Test, immagini e build
Android partono con l'etichetta `ci:full` (`gh pr edit <N> --add-label ci:full`
quando il ramo è pronto; poi si rifanno a ogni push successivo) oppure a
`ready_for_review`. Finché non partono, lo stato `Full CI` resta in attesa
("full CI not requested"): si unisce solo quando è verde. Di norma chi mantiene il
repository non aggiunge l'etichetta: le PR pronte dello stesso repository si uniscono a
lotti con un treno di merge (una sola CI completa sull'albero unito,
`scripts/merge-train.py`); l'etichetta resta la via manuale per una PR urgente. Dettagli (in inglese):
[`docs/dev/ci-policy.md`](docs/dev/ci-policy.md).

## Sicurezza

Se trovi una vulnerabilità — soprattutto se tocca identità, risoluzione degli
scope o gestione delle credenziali — segnalala in privato con il modulo di
GitHub per gli advisory di sicurezza, non con una issue pubblica. Vedi
[SECURITY.md](SECURITY.md).

## Codice di condotta

Il progetto segue il [Contributor Covenant](CODE_OF_CONDUCT.md), versione 2.1.
Vedi [CODE_OF_CONDUCT.md](CODE_OF_CONDUCT.md).

## Licenza dei contributi: sign-off (DCO) e concessione

ERI è sotto **AGPL-3.0-only** ([LICENSE](LICENSE)). I contributi si accettano a
queste condizioni, e da te serve solo una riga `Signed-off-by`.

1. **Firma ogni commit** con `git commit -s` (aggiunge
   `Signed-off-by: Nome Cognome <tua@email>`; per commit già fatti,
   `git rebase --signoff main`). La firma significa che accetti il
   [Developer Certificate of Origin 1.1](DCO): il lavoro è tuo e puoi
   proporlo, oppure l'hai ricevuto con una licenza open source compatibile.
   Usa il tuo nome vero e l'e-mail dell'autore del commit. La CI lo controlla
   (le pull request del proprietario del repository e dei bot sono esenti).
2. **Il tuo contributo è sotto AGPL-3.0-only**, come il resto di ERI. Il
   copyright resta tuo.
3. **Concessione.** Firmando concedi anche al titolare del copyright indicato
   in [NOTICE](NOTICE), ai suoi successori e a chi da loro riceve una licenza
   (insieme, «i maintainer») una licenza perpetua, mondiale, non esclusiva,
   irrevocabile e gratuita, comprensiva di licenza sui brevetti che puoi
   concedere e che il tuo contributo necessariamente viola, per usare,
   riprodurre, modificare, sublicenziare e distribuire il tuo contributo come
   parte di ERI (a) **nelle app, attraverso gli store** (Apple App Store,
   Google Play, F-Droid e altri), con le condizioni aggiuntive che quegli store
   richiedono, e (b) **con altre licenze, anche commerciali**. Si aggiunge alla
   concessione AGPL del punto 2, non la sostituisce: ciò che è pubblicato in
   AGPL resta disponibile in AGPL.
4. **Se non puoi accettare il punto 3** (per esempio per le regole del tuo
   datore di lavoro), non firmare e dillo nella pull request. Rifiuteremo la
   modifica oppure la riscriveremo noi; il controllo della CI resterà rosso per
   quella pull request e un maintainer può forzarlo per questo motivo.
5. **Contributi sostanziali** (moduli nuovi, grandi riscritture, qualsiasi cosa
   finisca nelle app degli store) potrebbero richiedere un accordo di licenza
   del contributore firmato prima del merge. Lo diremo in revisione, non dopo.

Cosa la firma *non* fa: non trasferisce il copyright e non copre codice che non
hai scritto. Se hai usato uno strumento di IA, sei comunque tu a certificare il
DCO: devi saper spiegare e difendere ogni riga.

Una spiegazione più ampia (perché esiste la concessione, quali progetti fanno
lo stesso, i rischi) è in [`docs/legal/licensing-notes.md`](docs/legal/licensing-notes.md)
(in inglese). Chi esegue una versione modificata di ERI per altri, via rete, ha
un obbligo proprio dell'AGPL: vedi la stessa nota.

### Igiene di commit e pull request (controllata dalla CI)

Il repository e pubblico: messaggi dei commit, titolo e descrizione della PR
restano pubblici per sempre. La CI (`dco-check`) boccia la PR se un commit, il
titolo o la descrizione contengono un link a una sessione Claude, oppure un
trailer `Co-Authored-By:` che nomina Claude o Anthropic; boccia anche un commit
del proprietario del repository il cui indirizzo di autore, committer o
trailer non sia un noreply di GitHub. Un nome di modello o fornitore in
`Assisted-by:` e solo un avviso. Usa esattamente:

```
Signed-off-by: Nome Cognome <tua@email>
Assisted-by: AI
```

Per correggere: `git commit --amend` (ultimo commit) o `git rebase -i`
(reword dei precedenti), poi `git push --force-with-lease` sul tuo ramo della
PR. La storia di `main` non si riscrive mai. Per il testo della PR: modificalo
e rilancia il job.

## Pull request

Piccolo e mirato batte grande e completo. Spiega nella descrizione cosa hai
cambiato e perché; se è un cambiamento di comportamento, scrivi com'era prima.

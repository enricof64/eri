# ERI CLI (`eri`)

English: [eri-cli.md](eri-cli.md)

`eri` porta ERI Code nel terminale. È [Pi](https://github.com/earendil-works/pi) (MIT) con sopra
il livello di ERI: QuERI, i modelli di ERI, la politica di approvazione di ERI Code e la riga di attività.
QuERI è la paperella nell'intestazione. Stesso motore e stesse regole di ERI Code nell'app. Pi resta una dipendenza
non modificata ed è citato da `eri about` (`eri --help` parla solo di `eri`, di proposito: SPEC §481). README completo: [`eri-pi/cli/README.md`](../../../eri-pi/cli/README.md) (in inglese).

## Cosa ti serve

- Node.js 22.19 o più recente (`engines` in `eri-pi/cli/package.json`). Funziona anche su Termux.
- Un modello, da una di tre fonti (vedi «Da dove viene il modello»): un server ERI e un modo per entrare (un pulsante del
  provider, vedi [OIDC](oidc.md), un codice di associazione o un token dalla pagina «Collega l'app»), oppure un modello sul tuo
  computer, oppure una tua chiave API. Il server è facoltativo.

## Installazione

Il pacchetto è `@enricof64/eri`, versione 0.3.2 (`eri-pi/cli/package.json`). Il README lo installa da un
tarball servito dal tuo server ERI, oppure da un file che hai scaricato:

    npm install -g https://<tuo-server>/app/eri/enricof64-eri-0.3.2.tgz
    npm install -g ./enricof64-eri-0.3.2.tgz

Il pacchetto non è ancora pubblicato sul registro npm pubblico: installa il tarball.

## Accesso e uso di base

1. Accedi: `eri login https://<tuo-server>`. Se il server ha un provider, `eri` propone prima «Accedi con <provider>».
   `--provider <id>` ne sceglie uno; `--no-provider` va dritto a incollare il testo del QR o il codice «Collega l'app».
2. Avvia: `eri` (interattivo), oppure `eri -p "…"` per una sola risposta stampata.
3. Aggiorna: `eri update` installa l'ultima release del tuo server ERI.
4. Esci: `eri logout` revoca il token sul server, poi lo dimentica in locale.

Per avere un codice di associazione apri la pagina «Collega l'app» della dashboard.

Se accedi da dentro la sessione con `/login` invece che da `eri login` nel terminale, `eri` propone
l'accesso di ERI (Pocket ID o il provider del server, altrimenti incollare un token), non i provider dei
modelli AI di Pi — e funziona anche prima di un primo `eri login` (ticket interno #48).

## Da dove viene il modello (funziona senza il server ERI)

`eri` parte e funziona anche con il server ERI spento. Le fonti sono tre; `/model` in sessione elenca quelle pronte,
`eri model` le imposta dal terminale (SPEC §776).

1. **Un modello sul tuo computer** (llama.cpp, MLX, Ollama, LM Studio, vLLM: qualsiasi endpoint compatibile OpenAI su localhost o in rete):
   `eri login --local --base-url http://127.0.0.1:8080/v1 --model NOME`, oppure per più modelli: `eri model add-endpoint mio --base-url URL --model ID [--context 32768]`.
2. **Una tua chiave API** di OpenRouter, Anthropic (Claude), Google Gemini, Mistral o OpenAI: imposta la variabile del provider
   (`OPENROUTER_API_KEY`, `ANTHROPIC_API_KEY`, `GEMINI_API_KEY`, `MISTRAL_API_KEY`, `OPENAI_API_KEY`) oppure `/login PROVIDER` in sessione, poi `/model`.
   La chiave non finisce mai in `eri.json`, `models.json`, nella riga di comando o in una trascrizione.
3. **I modelli del server ERI**, solo se c'è rete e hai fatto l'accesso (`eri login SERVER`).

- `eri model` mostra ogni fonte e che cosa le manca; `eri model use server|local|PROVIDER[/MODELLO]` la sceglie come modello di partenza; `/model` in sessione fa lo stesso.
- `eri --model local` / `eri --model server` partono da quella fonte; `eri --model anthropic/MODELLO` è la sintassi del motore.
- Se il modello scelto l'ultima volta non può funzionare adesso (server spento, chiave sparita), `eri` parte con la prima fonte che può (server, modello locale, tuo endpoint, una chiave) e lo dice in una riga. Se non ce n'è nessuna, `eri -p` si ferma con uscita 4 e indica le tre strade.
- Costo: con un modello API con prezzo la riga di stato mostra «≈ $0.0421 in questa sessione»; un modello locale mostra «locale · nessun costo»; un endpoint senza prezzo mostra «prezzo non noto» (daglielo con `--price-in` e `--price-out`, USD per milione di token). I modelli del server ERI mantengono il loro segmento di budget.
- Il consulente resta spento finché non lo accendi e non si interpella da solo.
- Il Brain resta facoltativo: serve rete e accesso, e la fonte del modello non conta.

## Come provarlo

Esegui `eri --help` per le opzioni. Poi esegui `eri -p "ciao"`: dovresti ricevere una risposta dal tuo server.

## Le sessioni del terminale in ERI Chat/Code (sola lettura)

Se il server abilita `CODE_CLI_SYNC=1`, `eri` copia le sue sessioni sul tuo server dopo ogni turno, così le vedi nell'elenco di ERI Code
della dashboard (scheda «Terminale», sola lettura). Prima dell'invio i segreti noti sono oscurati sul tuo computer (variabili d'ambiente,
file `.env`, token, chiavi, file ignorati da git): è un controllo euristico, non una garanzia. Vengono copiate solo le sessioni che usano
i modelli ERI, e non quelle già esistenti prima dell'attivazione.

- `eri sync status` · `eri sync pause|resume` · `eri sync disable|enable` (aggiungi `--here` per la sola cartella: crea `.eri/no-sync`).
- `eri sync purge` cancella dal server tutte le sessioni caricate con questo accesso (se ti sei ricollegato con un altro nome, quelle vecchie restano: cancellale dalla dashboard).
- `eri doctor` controlla versioni, server, token e mirror (esce con 1 se qualcosa non va).

## Scrivere a una sessione del terminale dal web (sola lettura, spento di default)

Se il server imposta anche `CODE_CLI_REMOTE=1`, da ERI Code nel browser (con il tuo accesso del provider di identita'; non ancora dal telefono) puoi scrivere
un messaggio a una sessione `eri` aperta sulla tua macchina. E' in **sola lettura**: il messaggio avvia un turno che puo' leggere il progetto e rispondere, nient'altro
(nessun comando, nessuna modifica, nessuna approvazione da remoto), qualunque sia la modalita' del terminale. Resta spento finche' non lanci `eri remote enable` in quel
terminale e scrivi «si».

- `eri remote enable|disable|status`. La connessione e' in uscita verso il tuo server: sulla macchina non si apre nessuna porta.
- Nella pagina della sessione in ERI Code: il compositore compare solo mentre la sessione e' aperta e collegata; «Revoca questa macchina» lo spegne subito.
- Non ancora verificato con una sessione reale di terminale: vedi SPEC §580.
- `ERI_NO_SYNC=1` lo spegne. Con `ERI_TOKEN` nell'ambiente (CI) è spento, salvo `eri sync enable --ci`.

## Modelli API e budget

La CLI può usare i modelli API (a pagamento) che hai in ERI Brain, passando dal tuo server: la chiave del provider non lascia mai il server.
Il costo entra negli stessi budget mensili di ERI Chat ed ERI Code (compresa la tua quota di una chiave condivisa con te): a budget esaurito la
chiamata viene rifiutata con «budget esaurito». Una chiamata che finisce senza il dato d'uso (stream interrotto, timeout) è contata come
stima, per eccesso.

## Limiti

- Su macOS, la privacy «Rete locale» può bloccare `node` (`EHOSTUNREACH` verso un server in LAN). In Impostazioni
  di sistema → Privacy e sicurezza → Rete locale, disattiva e riattiva l'app del terminale, poi chiudila con Cmd+Q e riaprila.
- Le opzioni di accesso dipendono da cosa offre il server (`GET /v1/auth/providers`).
- Le impostazioni lato server sono nella pagina [OIDC](oidc.md). Questa pagina non tratta le variabili lato client.

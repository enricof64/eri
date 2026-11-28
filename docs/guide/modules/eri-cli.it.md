# ERI CLI (`eri`)

English: [eri-cli.md](eri-cli.md)

`eri` porta ERI Code nel terminale. È [Pi](https://github.com/earendil-works/pi) (MIT) con sopra
il livello di ERI: QuERI, i modelli di ERI, la politica di approvazione di ERI Code e la riga di attività.
QuERI è la paperella nell'intestazione. Stesso motore e stesse regole di ERI Code nell'app. Pi resta una dipendenza
non modificata ed è citato da `eri about` (`eri --help` parla solo di `eri`, di proposito: SPEC §481). README completo: [`eri-pi/cli/README.md`](../../../eri-pi/cli/README.md) (in inglese).

## Cosa ti serve

- Node.js 22.19 o più recente (`engines` in `eri-pi/cli/package.json`). Funziona anche su Termux.
- Un server ERI, e un modo per entrare: un pulsante del provider (vedi [OIDC](oidc.md)), un codice di
  associazione o un token dalla pagina «Collega l'app» della dashboard.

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

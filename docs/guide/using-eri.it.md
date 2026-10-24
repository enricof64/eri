# Usare ERI

*English: [using-eri.md](using-eri.md)*

Questa pagina è il giro di tutto quello che usi ogni giorno. Installa prima con
la [guida rapida](../install/quickstart.it.md). Poi apri la dashboard su
http://localhost:8769. I nomi qui sotto sono quelli del menu della dashboard.

## Chat

La scheda **Chat** è dove parli con ERI. Scrivi nel campo (*Scrivi a ERI…*) e
premi **Invia**; **Ferma** interrompe una risposta. ERI può cercare nelle tue
memorie, nei documenti, nell'agenda e sul web, e usa gli strumenti che colleghi.

- **File:** allega fino a 5 file per messaggio, da 50 MB l'uno. Trascinali
  nella chat per allegarli.
- **Ragiona:** attiva il ragionamento del modello. Il ragionamento compare in
  un blocco a parte, richiudibile.
- **Rigenera** scrive una nuova risposta. Le precedenti restano in *Versioni
  della risposta*.
- **Conversazioni:** si possono rinominare, fissare, archiviare, esportare in
  Markdown, spostare in un progetto o in una nuova chat. Eliminandole vanno nel
  *Cestino*, dove restano per 30 giorni.
- **Voce:** serve un endpoint di riconoscimento e sintesi vocale (qualunque API
  audio compatibile con OpenAI, vedi la [guida rapida](../install/quickstart.it.md)).
- **Briefing del mattino:** dal menu della chat, *ERI Agenda* invia un briefing
  ogni giorno. Scegli orario, giorni e sezioni.

## Agenti, skill e attività pianificate

- **Agenti** (barra laterale: *Agenti*, pulsante *Nuovo agente*): un assistente
  tuo, con proprie istruzioni, modello (*Automatico*, *Veloce*, *Ragionamento*),
  strumenti (*Tutti i miei strumenti*, *Nessuno strumento*, *Solo questi*),
  domande di partenza e documenti di riferimento. *Chi può usarlo* è *Solo io (o
  l'account condiviso)* oppure *Tutti su questo server*. Gli agenti pacchetto
  (Chef, Finanza, Salute) sono sperimentali e richiedono il loro profilo e
  servizio, vedi [moduli](modules/README.md) e
  [stabile e sperimentale](../README.it.md#stabile-e-sperimentale).
- **Skill** (*Studio → Skill*): brevi istruzioni in testo che indicano a ERI
  come lavorare per te. La skill integrata *ADHD / focus* è attiva di default e
  si può disattivare. Puoi importare una skill da un URL GitHub dopo averla letta.
- **Attività pianificate** (barra laterale: *Pianificate*, pulsante *Nuova
  attività*): un prompt che parte a un orario fissato (ogni giorno, alcuni giorni
  della settimana, ogni N ore, o un'espressione cron). *Esegui ora* lo avvia e
  *Storico* elenca le esecuzioni. Gli strumenti che modificano dati chiedono
  comunque la tua approvazione sul telefono.

## Progetti

Nella barra laterale, *Progetti* raggruppa chat correlate. Un progetto ha un
nome, una descrizione, **Istruzioni** (come si comporta ERI nelle sue chat), un
colore e un *Agente predefinito* per le nuove chat. Le sue chat partono con le
istruzioni già applicate. *Cartelle collegate* permette all'assistente di
cercare e leggere i file di certe cartelle Nextcloud, ma solo nelle chat di quel
progetto. Richiede Nextcloud collegato.

## Artefatti

Quando ERI produce una pagina web, un grafico, un diagramma, un'immagine SVG, un
documento, del codice o un PDF, lo apre come **artefatto** in un pannello laterale.
La voce *Artefatti* nella barra laterale li elenca tutti. Ogni artefatto ha le
schede *Anteprima* e *Codice*, *Scarica*, *Apri a tutto schermo* e le versioni
(v1, v2…). Gli artefatti sono output non fidato: trattali come un file preso dal web.

## Memorie e journal

ERI tiene quattro livelli: memorie, documenti, sessioni di codice e journal. I
primi due sono quelli che vedi ogni giorno.

- **Memorie** (scheda *Memorie*): brevi fatti su di te, raggruppati per
  categoria (filtro *Tutte*). Arrivano dai documenti, dagli agenti AI, o li
  aggiungi tu con **+ Memoria**. Ogni memoria ha *Modifica la memoria* ed
  *Elimina la memoria* (con conferma). La sezione *Fatti in conflitto* elenca i
  fatti che hanno più di un valore attivo: decidi tu se sono lo stesso fatto o
  due fatti.
- **Journal** (scheda *Journal*): voci datate dagli agenti, dai digest notturni,
  dal diario vocale, o **Nuova voce**. Filtri: *Ultimi 7 giorni*, *Ultimi 30
  giorni*, *Solo digest*, *Solo vocali*. *Elimina la voce* ne rimuove una.
- **Diario vocale:** dentro la scheda Journal, *Inizia a registrare* oppure
  *Carica un file audio*. La trascrizione avviene sul tuo server: l'audio non
  esce da lì.

## Ricerca

La scheda **Cerca** (*Chiedi al brain…*) fa una domanda a tutti i livelli
insieme. Usa il filtro *Tutti i layer* oppure scegline uno. Ogni risultato ha un
punteggio di pertinenza. Quando il modello scrive una risposta sintetizzata,
elenca le fonti da cui l'ha tratta, e ogni fonte rimanda al risultato.

## Agenda e task

Servono un provider CalDAV. Il default è Nextcloud; va bene qualunque server
CalDAV. Vedi [Nextcloud e CalDAV](modules/nextcloud-caldav.md).

- **Agenda** (scheda *Agenda*): l'agenda settimanale, con viste *Giorno*,
  *Settimana* e *Mese* e **+ Evento**. Tocca un calendario per nasconderlo o
  mostrarlo.
- **Task** (scheda *Task*): la lavagna *Task aperti*, con colonne *In ritardo*,
  *Oggi*, *QUESTA SETTIMANA*, *PIÙ AVANTI* e *Senza data*. Usa **Aggiungi**,
  segna come fatto o elimina. Se non c'è un archivio task collegato, la scheda
  lo dice: collega Nextcloud (o il tuo Vikunja) in *Impostazioni → I miei
  collegamenti*.

## App

Quattro app usano lo stesso server:

- **ERI Brain**: l'app completa, con la vista Oggi e un assistente vocale.
- **ERI Chat**: chat per progetto, con agenti, artefatti e voce.
- **ERI Note**: note sulle tue Note di Nextcloud, offline prima di tutto.
- **ERI Task**: task su CalDAV.

Per associare un telefono, apri *Impostazioni → Collega l'app*. Il codice QR
funziona una volta sola, entro 5 minuti. Nell'app scegli *Scansiona un QR*.
Dettagli e installazione: [app Android](modules/android-apps.md).

## Collegare un client AI (MCP)

ERI Brain espone memorie e strumenti a client AI come Claude Code, l'app Claude
desktop e web, e Cursor. Due endpoint, entrambi con un token bearer che crei
nella dashboard:

| Endpoint | Cosa dà al client |
|---|---|
| `http://<host>:8767/mcp` | Personale: memorie, journal, documenti, contatti, task |
| `http://<host>:8768/mcp` | Codice: journal delle sessioni e grafo del codice |

Un buon client chiama una volta `how_this_brain_works`, all'inizio di una
conversazione `search_memories`, e a fine sessione di sviluppo
`log_coding_session`. Vedi [il README](../../README.md#connecting-an-ai-client).

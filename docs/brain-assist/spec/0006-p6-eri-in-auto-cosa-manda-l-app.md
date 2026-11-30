## 6. P6 «ERI in auto» — cosa manda l'app (2026-10-06, ramo `feat/p6-android-auto`)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Aggiunte **retro-compatibili**, dal lato app; nessuna modifica al server.
- `hello.mode = "car"` quando la conversazione parte dallo schermo di Android Auto.
- `context.mode = "car"` (campo nuovo di `context`, mandato a ogni turno).
  Il server di oggi copia tutte le chiavi di `context` (`ws.py`) e scrive
  «modalità car» nella riga `[Contesto: …]` del turno (`prompt.py`). **Da fare
  lato server** (non in P6): con `mode = car` risposte brevi, niente elenchi,
  niente link, niente richieste di leggere lo schermo.

  > **Superato da §170–§172 (2026-11-06):** l'auto ora è una chiamata vocale di
  > ERI Chat (orb, strumenti del telefono, conferme a voce) e dal 2026-11-07
  > Android Auto sta solo in ERI Chat. Lato server non c'è una regola dedicata a
  > `mode = car`: arriva solo `mode car` nella riga di contesto; lo stile della
  > risposta lo decide il client (§114).
- `device_tools`: stesso elenco e stesso ordine del telefono. In auto `navigate`
  apre sullo schermo dell'auto e `call` passa da Android Auto; il risultato
  testuale lo dice («… sullo schermo dell'auto»).
- Conferme in auto: chieste a voce dall'app (TTS di sistema) con i pulsanti
  Sì/No come alternativa; per il server è la solita attesa dell'`action_result`.


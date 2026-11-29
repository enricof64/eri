# Chat temporanea: cosa non conserva, cosa non può promettere

Una chat temporanea (Android e iOS, ERI Chat e tab Chat di ERI Brain; menu ⋮ → «Chat temporanea») è una conversazione che sparisce
quando finisce. Questa pagina è l'inventario dietro la frase: ogni posto dove una chat potrebbe restare, cosa fa ERI, cosa non
controlla. Contratto: SPEC §713.

Legenda: **non resta da nessuna parte** = ERI lo garantisce e un test lo prova; **dichiarato, non promesso** = fuori dal controllo
di ERI, detto nell'app e qui; **spento** = la funzione non c'è in una chat temporanea.

## Dentro ERI

| Posto | In una chat temporanea |
|---|---|
| Archivio conversazioni, messaggi, ricerca nei messaggi, titoli | **non resta da nessuna parte** (il turno non ha una conversazione) |
| File caricati, tracce (`meta.trace`), metriche vocali, righe di uso del contesto | **non resta da nessuna parte** |
| Memoria di fine conversazione (diario, fatti distillati, `memory_episodes`) | **non resta da nessuna parte** |
| Note, promemoria, posta, scritture nel Second Brain, timer, follow-up, lavori in background | **spento** (solo strumenti di lettura; rifiutati prima dell'handler) |
| Eventi di calendario, task, azioni sulla casa, upload su Paperless / Nextcloud | **ammessi solo dopo un «sì» esplicito** nel messaggio SUCCESSIVO della persona (bozza in memoria, 10 minuti). ERI non conserva nulla della chat, ma l'effetto resta dove è stato fatto. **Un file caricato su Paperless o Nextcloud viene indicizzato dall'ingest del Second Brain e il suo contenuto può rientrare come documento e come memoria distillata**: non usarlo se la chat non deve lasciare tracce |
| File prodotti dallo strumento `python` | **non restano da nessuna parte**: nessuna cartella di appoggio (l'esecuzione non riceve uno scope), i file tornano come artifact in memoria |
| Artifact, immagini (`generate_image`, «Genera immagine»), grafici, file Office | **solo in memoria**: uno store in memoria (nessun file), leggibile dalla sua persona finché vive la sessione della chat, `no-store`, cancellato con la sessione |
| Registro di annullamento, chiavi di idempotenza, turni sospesi, approvazioni | **non resta da nessuna parte** (non gira nulla con effetto) |
| Notifica push a fine turno, `conversation_updated`, rimandi («Riprendi in chat») | **non resta da nessuna parte** (nessun id di conversazione; chiudere la connessione annulla il turno) |
| Log dell'applicazione | **non resta il testo**: una riga di strumento mostra `args="-"`. Il traceback di un errore imprevisto può contenere testo |
| Modelli a pagamento (cloud, BYOK) | **ammessi, nessun avviso nell'app**. Il testo va al provider (vedi sotto). Il registro di spesa tiene token e costo, senza id di conversazione né testo |
| Backup, dashboard, lavori programmati | **non resta da nessuna parte** (negli archivi non c'è nulla da copiare o leggere) |
| Memoria di sessione | la chat vive in UNA sessione in memoria, tolta da «Termina» (`end_session`), da `POST /v1/assist/end`, o `EPHEMERAL_TTL_S` (default **300 s**) dopo l'ultimo uso del socket. Un calo di rete o l'app in background possono riprenderla entro quella finestra |

## Fuori da ERI (dichiarato, non promesso)

- **Modelli cloud / BYOK (rischio accettato dal proprietario)**: con un modello così il testo della chat va al provider, che lo tratta secondo i suoi termini. L'app non lo segnala.

- **LiteLLM** può registrare richieste e risposte (le sue `callbacks`, il suo database): è configurazione di chi gestisce il
  server, non di ERI. Controllala se la promessa ti serve.
- **llama-server / llama-swap** tengono una cache del prompt nella **RAM dell'host** (`--cache-ram`), mai su disco per come la usa
  ERI (non chiede mai il salvataggio degli slot; verificato il 28/11/2026 sull'host di riferimento: `--slot-save-path` c'è, la
  sua cartella no). Il testo di una chat può restare in quella RAM finché il modello non viene scaricato o la cache sostituita.
- **Ricerca web, lettura di URL, ricerca GIF**: la richiesta va a terzi (SearXNG e i siti che interroga). Restano disponibili
  perché sono letture; l'app lo dice.
- **I servizi del Second Brain** (`mem0-api`, `eri-rag-api`) registrano le letture che la chat provoca (`ask_brain`, prefetch).
- **Reverse proxy** (Caddy, tunnel Cloudflare) e **server MCP collegati dalla persona** hanno i loro log.
- **Il telefono**: copia, condivisione, dettatura e apprendimento della tastiera di sistema, screenshot (non bloccati), il backup di sistema (la chat non scrive file).

## Impostazioni

`EPHEMERAL_TTL_S` (default 300, minimo 30): quanto una sessione temporanea resta in memoria dopo l'ultimo uso del suo socket (la finestra per riprendere dopo un calo di rete). Non c'è un interruttore per spegnere la funzione sul server: una chat temporanea può solo *togliere*.

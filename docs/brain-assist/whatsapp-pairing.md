# WhatsApp di ERI — scelta della libreria e associazione (P9)

ERI ha il **suo numero** (una SIM dedicata). Il telefono **primario** è
l'app WhatsApp su un telefono o un emulatore Android che resta acceso;
`wa-bridge` è un **dispositivo associato** di quel numero, come WhatsApp Web.
brain-assist parla solo con `wa-bridge` (HTTP sulla rete docker).

```
telefono primario (telefono o emulatore Android)
        │  «Dispositivi collegati»
        ▼
wa-bridge (whatsmeow, /data/session.db)  ──HTTP──  brain-assist (channels/whatsapp.py)
```

---

## 1. Perché whatsmeow

| | **whatsmeow** (Go) | Baileys (Node) | neonize (Python) |
|---|---|---|---|
| Cos'è | libreria di riferimento di mautrix-whatsapp (bridge Matrix molto usato) | libreria TypeScript | binding Python **di whatsmeow** (libreria Go compilata + ctypes) |
| Stabilità della sessione multi-dispositivo | la più provata: gestisce LID, retry receipt, riconnessione automatica (`EnableAutoReconnect`), stato su sqlite | richiede spesso patch locali che un `npm install` cancella | eredita whatsmeow, ma con un livello in più (FFI) che può restare indietro rispetto a upstream |
| Note vocali, gruppi, menzioni | sì (`AudioMessage` PTT, `ContextInfo.MentionedJID`, `Participant` per le risposte) | sì | sì (via whatsmeow) |
| Licenza | MPL-2.0 (va bene: non modifichiamo la libreria, la usiamo) | MIT | Apache-2.0 (+ MPL-2.0 di whatsmeow dentro) |
| Immagine | binario statico (CGO off, sqlite in Go puro) + ffmpeg | Node + `node_modules` | Python + `.so` Go precompilato per architettura |

**Scelta: whatsmeow in un sidecar Go.** È la base più stabile e più mantenuta,
e neonize sarebbe whatsmeow con un intermediario. Il costo — un servizio in Go
in un repo Python — è piccolo: il bridge sono ~1.000 righe (più ~300 di test) che non contengono
logica di ERI (ruoli, prompt, strumenti stanno tutti in brain-assist) e sono
coperte da `go test` in CI (`checks.yml`, job «wa-bridge tests (Go)»).

Rischi che restano, qualunque libreria:
- il protocollo non è ufficiale: ban possibile se il numero manda messaggi in
  massa (ERI risponde e basta; il segretario ha un limite per mittente);
- **il primario deve restare vivo**: un dispositivo associato senza primario
  acceso viene scollegato dopo circa 14 giorni. Lo stato `logged_out` produce
  un allarme (bridge → ntfy e brain-assist → `notify`).

---

## 2. Prerequisiti

1. **Immagine**: `ghcr.io/<owner>/second-brain/wa-bridge:<tag>`.
2. **Cartella dati** (l'utente del container è uid 10001):

       mkdir -p /srv/second-brain/wa-bridge && chown 10001:10001 /srv/second-brain/wa-bridge && chmod 700 /srv/second-brain/wa-bridge

   `session.db` contiene le chiavi del dispositivo associato: va nel backup,
   e chi lo legge può impersonare il numero di ERI.
3. **Segreto condiviso** `WA_BRIDGE_TOKEN` (≥ 16 caratteri casuali, es.
   `openssl rand -hex 24`) nell'`.env` dello stack e in quello di brain-assist
   (stessa stringa). Facoltativi per l'allarme diretto: `WA_ALERT_NTFY_URL`
   (es. `http://ntfy.example.com/second-brain`) e `WA_ALERT_NTFY_TOKEN`.
4. **Servizio**: `wa-bridge` è nel `docker-compose.yml` principale, profilo
   `whatsapp` (stessa rete di brain-assist, volume `wa-bridge-data`):
   `docker compose --profile whatsapp up -d wa-bridge`. Senza
   sessione il bridge **non si collega** a WhatsApp: resta `logged_out` e lo
   dice (allarme compreso) finché non si fa l'associazione.
5. **brain-assist**: `data/channels.json` (formato in SPEC §8.2,
   `enabled: false` finché il pairing non è fatto) e un token per identità,
   per esempio `WA_TOKEN_ALICE` (`alice+family`), `WA_TOKEN_BOB`
   (`bob+family`), `WA_TOKEN_FAMIGLIA` (`family`), creati dalla dashboard e
   messi nell'`.env` di brain-assist. Per consegnare notifiche su WhatsApp
   anche a un altro utente, aggiungere `"user_id": "bob"` alla sua identità.
   Poi ricreare brain-assist.

---

## 3. Associazione

### 3.1 Telefono primario

1. Accendere il telefono (o l'emulatore) con WhatsApp registrato sul numero
   di ERI. Se chiede di nuovo la verifica: serve l'SMS sulla SIM di ERI.
2. **Togliere i dispositivi collegati vecchi** (Impostazioni → Dispositivi
   collegati) che non servono più, così nessun altro client risponde due volte.

### 3.2 Collegare wa-bridge — con codice (consigliato se il primario non ha una fotocamera)

    docker exec -it wa-bridge wa-bridge pair-code +<numero di ERI>

Stampa un codice di 8 caratteri. Sul primario arriva anche una notifica
«Inserisci il codice…»; altrimenti: WhatsApp → **Dispositivi collegati** →
**Collega un dispositivo** → **Collega con numero di telefono** → digitare il
codice. C'è una finestra di **circa 2 minuti e mezzo** (limite di WhatsApp);
scaduta, si rilancia il comando.

### 3.3 In alternativa — con QR

    docker exec -it wa-bridge wa-bridge qr

Disegna il QR nel terminale (si aggiorna da solo) finché il collegamento non
riesce. Serve un primario con fotocamera.

### 3.4 Verifica

    docker exec wa-bridge wget -qO- 127.0.0.1:3000/health

Deve dire `"state":"connected"`. Poi, in brain-assist, `"enabled": true` in
`channels.json`, ricreare brain-assist, e controllare:

    curl -s localhost:8790/v1/channels/whatsapp/health -H "Authorization: Bearer $TOKEN"

Prove di accettazione (P9 §4.2): DM del proprietario → risposta; DM di un
secondo utente (non vede le memorie del primo); gruppo: niente risposta senza
menzione, risposta con @ERI; nota vocale → testo + nota vocale; un numero
sconosciuto → risposta del segretario e messaggio in
`GET /v1/channels/messages` + notifica al proprietario.

---

## 4. Quando si scollega

- Arriva un avviso «WhatsApp di ERI scollegato» (ntfy dal bridge, notifica
  dell'app da brain-assist). Ripetuto ogni 6 h finché non si risolve.
- Cause tipiche: primario spento da giorni; dispositivo rimosso dal primario;
  un secondo processo con la stessa `session.db` (`StreamReplaced`); versione
  di whatsmeow troppo vecchia (`ClientOutdated` → aggiornare l'immagine).
- Rimedio: rifare §3.2. Il bridge, alla nuova associazione, parte da un
  dispositivo nuovo (le chiavi vecchie non valgono più).
- **Rollback del canale**: `"enabled": false` in `channels.json` e ricreare
  brain-assist; `docker stop wa-bridge`. Nessun dato del Brain dipende dal bridge.

---

## 5. Cosa non fa (ancora)

- Messaggi in uscita non richiesti (compleanni, briefing, push degli script):
  li manda `notify()`; su WhatsApp escono solo per gli utenti con `user_id`
  nella mappa delle identità (l'owner per default) e solo se l'utente ha
  scelto WhatsApp per quella categoria nell'app. Gli allarmi sullo stato di
  WhatsApp vanno **solo** su push.
- La coda in entrata del bridge è in memoria (500 messaggi): se il bridge si
  riavvia mentre brain-assist è giù, i messaggi non letti si perdono (contati
  in `dropped` finché il processo vive). WhatsApp non li riconsegna.
- Le sessioni di conversazione di brain-assist sono in memoria: un deploy di
  brain-assist azzera il contesto delle chat WhatsApp in corso (TTL 6 h).

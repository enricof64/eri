# WhatsApp (wa-bridge)

English: [whatsapp.md](whatsapp.md)

ERI può rispondere su WhatsApp dal suo numero di telefono. Non è una scheda di
«I miei collegamenti»: è un servizio sul server che configura l'amministratore. La guida
completa è [`docs/brain-assist/whatsapp-pairing.md`](../../brain-assist/whatsapp-pairing.md).

## Cosa ci fa ERI

- `wa-bridge` si collega a WhatsApp come dispositivo associato del numero di ERI. brain-assist
  (`channels/whatsapp.py`) parla solo con il bridge, via HTTP sulla rete Docker.
- Ai messaggi diretti ERI risponde. Nei gruppi risponde solo se viene menzionata.
- Alle note vocali risponde con testo e nota vocale.
- Un messaggio da un numero sconosciuto riceve la risposta del segretario, e il proprietario viene avvisato.
- I messaggi in uscita (promemoria, briefing) vanno su WhatsApp solo agli utenti mappati con
  `user_id` che hanno scelto WhatsApp per quella categoria nell'app. Gli allarmi di connessione
  vanno solo come notifica push.

## Cosa ti serve

- Una SIM dedicata a ERI, e un telefono primario o un emulatore Android sempre acceso, con
  WhatsApp registrato su quel numero. Il primario deve restare acceso.
- L'immagine `ghcr.io/<owner>/second-brain/wa-bridge:<tag>` e una cartella dati di proprietà
  dell'utente 10001.
- Un segreto condiviso `WA_BRIDGE_TOKEN` di almeno 16 caratteri casuali, nel `.env` dello stack
  e in quello di brain-assist (stesso valore).

## Impostazione (in breve)

1. Crea la cartella dati (`/srv/second-brain/wa-bridge`, proprietario 10001) e il segreto.
2. Avvia il servizio `wa-bridge`: è nel `docker-compose.yml` principale, profilo `whatsapp`
   (`docker compose --profile whatsapp up -d wa-bridge`), e non pubblica nessuna porta.
3. Associa il numero: `docker exec -it wa-bridge wa-bridge pair-code +<numero di ERI>` (un codice,
   valido circa 2 minuti e mezzo), oppure `docker exec -it wa-bridge wa-bridge qr`.
4. Controlla che l'health del bridge dica `"state":"connected"`. Poi imposta `"enabled": true` per
   WhatsApp in `data/channels.json` di brain-assist e ricrea brain-assist.

## Variabili d'ambiente

- Bridge: `WA_BRIDGE_TOKEN` (obbligatoria), `WA_ALERT_NTFY_URL` e `WA_ALERT_NTFY_TOKEN`
  (facoltative, allarme su ntfy).
- brain-assist: `WA_TOKEN_<NOME>` per ogni identità (per esempio `WA_TOKEN_PERSON1`, associato a
  `person1+family`), creati dalla dashboard.

## Come provarlo

Chiedi lo stato al bridge, poi lo stato del canale in brain-assist:
`curl -s localhost:8790/v1/channels/whatsapp/health -H "Authorization: Bearer $TOKEN"`.
Poi manda un messaggio diretto dal telefono del proprietario: ERI deve rispondere.

## Limiti

- Il protocollo non è ufficiale: il numero può essere bannato se manda messaggi in massa.
- Un dispositivo associato senza primario acceso viene scollegato dopo circa 14 giorni: ripeti il punto 3.
- La coda in entrata del bridge è in memoria (500 messaggi). Se il bridge si riavvia mentre
  brain-assist è giù, i messaggi non letti si perdono.
- Il contesto delle chat è in memoria: un deploy di brain-assist azzera le conversazioni WhatsApp (TTL 6 h).
- Licenza: `THIRD_PARTY_NOTICES.md` §2.1 dice che l'immagine di `wa-bridge` è GPL-3.0 nel complesso
  (per `libsignal`, tramite whatsmeow); la guida di associazione indica whatsmeow come MPL-2.0.

# Paperless-ngx (documenti condivisi)

English: [paperless.md](paperless.md)

Paperless è un connettore **condiviso**: un'istanza e un token per tutta l'installazione.
Lo può modificare solo un amministratore.

## Cosa ci fa ERI

- L'ingest (`ingest_paperless` in `mem0-ingest`) importa il testo che Paperless ha già estratto
  (`content`) da ogni documento. ERI non fa OCR per conto suo.
- Ogni documento viene attribuito a un utente tramite l'instradamento. Da `.env.example`, il
  proprietario viene dalla mappa del proprietario (`PAPERLESS_USER_MAP`), e la regola dei tag
  (`PAPERLESS_TAG_USERS`) è un'eccezione esplicita. Un documento senza corrispondenza va in
  `PAPERLESS_UNMATCHED`, che di default è `quarantine` (non indicizzato).
- Brain-assist può caricare file su Paperless (`paperless_upload` in `brain-assist/assist/attachments.py`).

## Cosa ti serve

- L'URL della tua istanza Paperless-ngx.
- Un **API token** dell'utente Paperless con cui ERI legge. Il repository non dice come crearlo;
  vedi la documentazione di Paperless-ngx.
- Diritti di amministratore in ERI, per modificare il connettore condiviso.

## Impostazione nella dashboard

1. Vai su **Impostazioni → I miei collegamenti** e apri la scheda **Paperless-ngx**. Se non sei
   amministratore, non puoi salvarla.
2. **Instance URL**: l'indirizzo dell'istanza.
3. **API token**: incolla il token. Dopo il salvataggio si vede mascherato.
4. Premi **Salva**. L'instradamento si imposta sul server, con le variabili qui sotto, non su questa scheda.

## Variabili d'ambiente (in alternativa)

Da `.env.example`: `PAPERLESS_URL`, `PAPERLESS_TOKEN`. Instradamento: `PAPERLESS_USER_MAP` (formato
`utente_brain=utente_paperless`), `PAPERLESS_TAG_USERS`, `PAPERLESS_UNOWNED_USER` (documenti senza
proprietario), `PAPERLESS_UNMATCHED` (`quarantine` oppure un utente). Un documento non riconosciuto
non finisce in silenzio a qualcun altro.

## Come provarlo

Non c'è il pulsante **Prova**. Assegna a un documento di prova un tag di instradamento, poi controllalo
dopo la prossima esecuzione dell'ingest.

## Limiti

- Un solo token per tutti: l'accesso lo decide l'instradamento, non il token.
- La regola di instradamento in `brain_core/connectors/paperless.py` (`owner()`) è ancora un TODO.
  Oggi vale l'instradamento delle variabili sul server qui sopra.
- I documenti senza corrispondenza finiscono in quarantena e non vengono indicizzati, a meno che
  `PAPERLESS_UNMATCHED` non indichi un utente.
- I metodi `list()` e `fetch()` del connettore non sono implementati: il lavoro lo fa `ingest_paperless`.

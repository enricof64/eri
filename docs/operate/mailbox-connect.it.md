[English](mailbox-connect.md) · [Indice](README.md)

# Collegare una casella di posta (prima Gmail)

Ogni persona collega le **proprie** caselle in *Impostazioni → Collegamenti → Posta*.
ERI legge e ordina quella posta per lei; non invia mai da una casella personale
di sua iniziativa: prepara la scheda dell'e-mail e la persona preme Invia.

## Per la persona: Gmail, passo per passo

1. Attiva la **verifica in due passaggi** sul tuo account Google (senza, Google
   non offre le password per le app).
2. Apri <https://myaccount.google.com/apppasswords>, dai un nome alla password
   («ERI») e creala: 16 lettere. Copiala (Google la mostra una volta sola; gli
   spazi non contano).
3. In ERI: *Aggiungi casella* → Gmail → incolla il tuo indirizzo e la password
   per le app → **Prova la connessione** → dai un nome alla casella → fatto.

Non usare mai la password normale di Google. La pagina di Google può mancare se
il tuo account usa solo chiavi di sicurezza per la verifica in due passaggi, è
un account di lavoro o scuola gestito da un amministratore, oppure ha la
Protezione avanzata. Cambiare la password di Google revoca tutte le password per
le app.

Stessa procedura per iCloud (password specifica per app su account.apple.com),
Yahoo (password per le app nella pagina di sicurezza dell'account), Fastmail
(Impostazioni → Privacy e sicurezza → password per le app; non nei piani Basic)
e *Altro* (scrivi tu i server IMAP e SMTP; solo TLS).

## Cosa salva e cosa mostra la scheda

- Per persona e per casella, una riga `email:<id>` in `brain_user_services`
  (l'archivio dei connettori che c'era già: nessuna tabella nuova, nessuna
  migrazione): indirizzo, provider, impostazioni dei server e la password per le
  app **cifrata con la chiave dei connettori** (`CONNECTOR_KEY_FILE`, AES-256-GCM
  legata a persona + riga + campo).
- La password non viene mai restituita da nessuna API (l'elenco mostra `…`), mai
  scritta nei log, mai nei prompt, nei risultati degli strumenti o nella
  cronologia della chat. Modificare una casella significa inserire di nuovo la
  password.
- L'indirizzo lo vede solo la proprietaria. Un amministratore che apre il profilo
  vede soltanto il nome, il provider, l'esito dell'ultima prova e un indirizzo
  oscurato, mai un server, un utente o un segreto.
- **Solo la proprietaria collega, modifica o prova una casella**, dalla propria
  sessione. Un amministratore che agisce su un'altra persona, o un token MCP, che ci prova
  riceve `403 mail.owner_only` («ogni persona collega le proprie caselle:
  chiedile di aprire Impostazioni → Collegamenti → Posta») e non viene salvato
  nulla. Per aiutare qualcuno, mettiti accanto a lei nella *sua* sessione. L'unica
  cosa che l'amministratore conserva è **rimuovere** la casella di un membro
  (revoca dell'accesso): cancella il segreto salvato, finisce nel registro
  d'audit (`instance.delete`) e la persona lo vede nel proprio registro delle
  attività. Lei dovrebbe anche revocare la password per le app presso il provider.
- L'esito della prova (ora, riuscita o no, un codice breve) è salvato accanto alla riga.

## Come si revoca

Rimuovi la casella in ERI (cancella il segreto salvato) **e** elimina la password
per le app presso il provider (Google: la stessa pagina delle password per le
app, Rimuovi; Yahoo: cambiare la password principale non la revoca, eliminala
esplicitamente).

## Cosa fa la prova (e cosa no)

Login IMAP più elenco delle capacità, login SMTP, uscita. Non apre una cartella,
non legge né invia messaggi. Il TLS è obbligatorio e verificato (993/465
implicito, 143/587 con STARTTLS obbligatorio); un server senza STARTTLS viene
rifiutato, mai usato in chiaro. Il nome host viene risolto una volta e rifiutato
se un indirizzo non è pubblico (loopback, link-local/metadata, reti private); la
connessione va a quell'IP. Chi ha un server di posta in una rete privata lo
elenca in `MAIL_ALLOW_PRIVATE_CIDRS` (CIDR separati da virgola; loopback e
link-local restano rifiutati). Porte extra: `MAIL_EXTRA_IMAP_PORTS` /
`MAIL_EXTRA_SMTP_PORTS`. Al massimo 8 prove per persona ogni 10 minuti (per processo).

## Note per chi gestisce l'installazione

- Nessuna migrazione: la funzione usa le righe `brain_user_services` e la cifratura
  dei connettori già presenti (`python -m brain_core.connector_crypto status` le
  include). Assicurati che sia distribuita una chiave dei connettori, altrimenti i
  segreti restano in chiaro come per ogni altro connettore.
- Le caselle proprie dell'installazione (il `config.toml` di himalaya: quella
  dell'assistente e quella storica del proprietario) **non** vengono migrate.
  Proposta: per ogni casella storica il proprietario la aggiunge dalla scheda con
  lo stesso nome breve (una casella della scheda vince su una storica con lo
  stesso nome), poi la toglie da `config.toml`; la casella dell'assistente
  (`MAIL_AUTOREPLY_ACCOUNT`) resta lì.
- Aggiungere un provider è una voce in `packages/brain_core/mail_providers.py`
  (host, TLS, passi in it/en, link diretto, suggerimenti d'errore) e il suo test.

## Outlook.com / Microsoft 365: cosa servirà più avanti

Dichiarato nel catalogo (`microsoft`, `auth: ["oauth2"]`, `available: false`), non
costruito. Microsoft non accetta più password né password per le app per
IMAP/SMTP su questi account, quindi serve OAuth. Per costruirlo (tutto da
verificare sulla documentazione attuale di Microsoft prima di scrivere codice):

1. Una **registrazione app in Entra ID** (multi-tenant + account personali), un
   URI di reindirizzamento sull'host della dashboard, un segreto client o un
   certificato nell'archivio dei segreti.
2. Gli ambiti per l'accesso al protocollo (delegati `IMAP.AccessAsUser.All`,
   `SMTP.Send`, `offline_access` sulla risorsa Outlook) **oppure** Microsoft Graph
   (`Mail.ReadWrite`, `Mail.Send`), che sostituirebbe IMAP/SMTP con un altro
   client. Da decidere: la via del protocollo lascia himalaya invariato, Graph
   richiede un nuovo backend di posta.
3. **XOAUTH2** per IMAP/SMTP: il client si autentica con un token di accesso
   (`user=<indirizzo>^Aauth=Bearer <token>^A^A`), i token durano circa un'ora,
   quindi `mail_auth.Credential.refresh()` deve scambiare il token di rinnovo
   salvato con uno nuovo prima di ogni uso. himalaya ha una modalità OAuth 2.0 con
   token da comando; va verificato se la versione attuale può chiamare un gancio
   di rinnovo invece di un segreto statico.
4. Riusare il modello del collegamento Google (SPEC §310): una coppia di rotte
   start/callback, il token di rinnovo cifrato con la cifratura dei connettori,
   righe per persona, funzioni scelte per persona e per account, revoca allo
   scollegamento.
5. Portare `available` a true, aggiungere `oauth2` ai metodi implementati in
   `mail_auth.py` e un test con un finto endpoint dei token.

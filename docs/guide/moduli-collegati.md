# Moduli collegati: come collegare Home Assistant, Jellyfin e gli altri servizi

Quando chiedi qualcosa a ERI («accendi la luce in cucina», «cosa c'è di nuovo su Jellyfin?»,
«aggiungi questo film»), ERI usa **il tuo account** di quel servizio, non quello dell'amministratore. Così
vedi e puoi fare esattamente quello che il tuo account permette, niente di più e niente di meno.

Se un servizio non è collegato, ERI te lo dice («collega il tuo account … nei moduli collegati»)
e non fa nulla al posto tuo.

## Dove si fa

1. Apri la dashboard del Second Brain e accedi con il tuo account.
2. **Impostazioni → I miei collegamenti** (sono i «moduli collegati»).
3. Trova la scheda del servizio, compila i campi e premi **Salva**.
4. Se c'è il pulsante **Prova**, premilo: ti dice se URL e chiave funzionano.

I segreti (token, chiavi, password) non vengono mai mostrati di nuovo: dopo il salvataggio vedi
al massimo le prime 4 lettere (nessuna, se il segreto è corto). Per cambiarli scrivi il valore
nuovo e salva; per toglierli usa **Scollega**. Se l'amministratore ha configurato la chiave dei
connettori, nel database sono salvati **cifrati** (AES-256-GCM), legati alla tua utenza: nemmeno
un backup del database li contiene in chiaro (dettagli: `docs/deploy/backup-restore.md` §6).

> **URL**: di solito lascialo **vuoto**, così ERI usa il servizio di casa. Mettilo solo se usi
> un'altra istanza: funziona solo se l'amministratore l'ha autorizzata.

## Home Assistant (luci, clima, sensori, telecamere)

Ti serve un **token di accesso a lunga durata** del tuo utente Home Assistant:

1. Apri Home Assistant con il **tuo** utente (non quello dell'amministratore).
2. In basso a sinistra clicca sul tuo nome (profilo) → scheda **Sicurezza**.
3. In fondo, **Token di accesso a lunga durata** → **Crea token** → dagli un nome, ad esempio
   «ERI».
4. Copia il token (lo vedi una volta sola) e incollalo in *Moduli collegati → Home Assistant →
   Token di accesso a lunga durata*. URL vuoto. **Salva**, poi **Prova**.

Cosa vedi da ERI dipende da cosa vede il tuo utente in Home Assistant: se l'amministratore ha limitato il
tuo utente ad alcune stanze o dispositivi, ERI vedrà solo quelli.

## Jellyfin (film e serie)

Il modo consigliato è con **utente e password** del tuo account Jellyfin:
*Moduli collegati → Jellyfin → Utente* e *Password*, URL vuoto, **Salva**, **Prova**.
ERI accede come te: vede le tue librerie e ha i tuoi permessi.

In alternativa puoi incollare un **token**. Le «Chiavi API» del pannello di Jellyfin
(Dashboard → Chiavi API) valgono per tutto il server: usale solo se sei amministratrice di
Jellyfin.

## Radarr, Sonarr, SABnzbd, Prowlarr, Deluge, Aurral, slskd, Jellyseerr

Questi servizi non hanno un account per persona: hanno una sola chiave per tutto il servizio.
**Te la deve dare l'amministratore** se vuoi che ERI li usi per te (cercare e aggiungere film o serie,
vedere i download, i torrent…). Incolla la chiave nella scheda del servizio (*Chiave API*, per
Deluge la *Password della web UI*), URL vuoto, **Salva**, **Prova**.

Senza la chiave, gli strumenti di quel servizio semplicemente non sono disponibili per te.

## Navidrome e Audiobookshelf

- **Navidrome** (musica): il tuo utente e la tua password di Navidrome.
- **Audiobookshelf** (audiolibri): Audiobookshelf → Impostazioni → Utenti → il tuo utente →
  copia il **token API**.

## Domande frequenti

- **ERI dice che il servizio ha rifiutato le credenziali.** Il token è scaduto o è stato
  cancellato: creane uno nuovo e aggiornalo nei Moduli collegati.
- **ERI dice «non è fra i dispositivi» o non trova una luce.** Il tuo utente Home Assistant non
  la vede: chiedi all'amministratore di dartene l'accesso in Home Assistant.
- **Nella chat di famiglia di chi sono le credenziali?** Di chi scrive: se scrivi tu, ERI usa i
  tuoi moduli collegati; se scrive un altro membro, i suoi.
- **L'amministratore vede i miei token?** Nella dashboard no: nessuno li rivede in chiaro, nemmeno
  l'amministratore (si vedono solo le prime lettere).

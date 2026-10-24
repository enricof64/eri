# Android store listing — DRAFT

> **Draft for review (#384).** Nothing here is published yet. Store, account
> and final wording are still open. Limits are Google Play's, which are also
> safe for F-Droid: title ≤ 30 characters, short description ≤ 80, full
> description ≤ 4000. Italian first, English second.
>
> Kept in the repo, not in a private note: the texts describe what the code
> does, so they change in the same PR as the code. They can later move to
> `fastlane/metadata/android/<locale>/`, which both F-Droid and Play tooling
> read.

Four apps share one core and one release key:

| Module | Name | Release applicationId |
|---|---|---|
| `androidApp` | ERI Brain | `BrainBuild.FAMILY_ID` |
| `app-chat` | ERI Chat | `FAMILY_ID` + `.chat` |
| `app-notes` | ERI Note | `FAMILY_ID` + `.notes` |
| `app-tasks` | ERI Task | `FAMILY_ID` + `.tasks` |

All four need an **ERI server** that the user runs (self-hosted). Without a
server they cannot do anything useful. The listing must say so in the first
lines, so that nobody installs them expecting a cloud service.

---

## ERI Brain

### Italiano

**Titolo** (9/30)
ERI Brain

**Descrizione breve** (74/80)
Il tuo assistente e la tua memoria, sul tuo server. Niente cloud di terzi.

**Descrizione completa**

ERI Brain è l'app per il telefono di ERI, l'assistente personale che gira sul
**tuo** server. Serve un server ERI già installato (a casa o su un server
tuo): l'app da sola non funziona.

Cosa fa:
• **Assist**: tieni premuto il tasto laterale e parla, ERI risponde sopra
  l'app in cui sei. Timer, sveglie, promemoria, chiamate e messaggi li fa il
  telefono, dopo la tua conferma.
• **Oggi**: impegni, attività e promemoria della giornata in una schermata.
• **Memoria**: ERI ricorda quello che gli chiedi di ricordare e lo ritrova
  quando serve, nei tuoi documenti e nelle tue note.
• **Senza rete**: un modello che gira sul telefono (facoltativo, da scaricare)
  risponde anche offline.
• **In auto**: funziona con Android Auto.
• **Notifiche** con UnifiedPush: nessun servizio Google necessario.

I tuoi dati restano fra il telefono e il tuo server. Niente pubblicità, niente
statistiche d'uso, niente account presso di noi.

Software libero: il codice è pubblico.

### English

**Title** (9/30)
ERI Brain

**Short description** (73/80)
Your assistant and your memory, on your own server. No third-party cloud.

**Full description**

ERI Brain is the phone app for ERI, the personal assistant that runs on
**your** server. You need an ERI server already installed (at home or on a
server you control): the app does nothing on its own.

What it does:
• **Assist**: hold the side button and speak, ERI answers on top of the app
  you are in. Timers, alarms, reminders, calls and messages are done by the
  phone, after you confirm.
• **Today**: the day's events, tasks and reminders on one screen.
• **Memory**: ERI remembers what you ask it to remember and finds it again
  when it matters, across your documents and notes.
• **Offline**: an optional on-device model (a separate download) still
  answers without a network.
• **In the car**: works with Android Auto.
• **Notifications** through UnifiedPush: no Google services needed.

Your data stays between your phone and your server. No ads, no usage
analytics, no account with us.

Free software: the source code is public.

---

## ERI Chat, ERI Note, ERI Task

Same first paragraph and the same privacy paragraph as ERI Brain; only the
middle changes.

| | Italiano | English |
|---|---|---|
| **Chat — title** | ERI Chat | ERI Chat |
| **Chat — short** | Le chat con ERI, per progetto, sul tuo server. (46) | Your chats with ERI, by project, on your own server. (52) |
| **Chat — body** | Cronologia per progetti, file e foto nel messaggio, condividi con ERI da qualunque app, widget sulla schermata Home. | History by project, files and photos in a message, share to ERI from any app, home-screen widgets. |
| **Note — title** | ERI Note | ERI Note |
| **Note — short** | Note che funzionano anche offline, salvate sul tuo server. (58) | Notes that work offline, stored on your own server. (51) |
| **Note — body** | Scrivi anche senza rete, la sincronizzazione arriva dopo. Scrittura a mano e disegni dentro la nota. | Write without a network, sync happens later. Handwriting and drawings inside a note. |
| **Task — title** | ERI Task | ERI Task |
| **Task — short** | Le tue attività, con ERI, sul tuo server. (41) | Your tasks, with ERI, on your own server. (41) |
| **Task — body** | Attività e scadenze del tuo server, aggiunte anche a voce o da ERI. | Tasks and due dates from your server, added by voice or by ERI. |

Check each body against the app's README section before publishing: list only
what is marked **executed** there.

---

## Privacy and data safety

The answers below are what the code does today. They are the basis for the
Play "Data safety" form and for a privacy policy page. **To verify before
submitting:** how Play classifies data sent to a server that the user runs
(see "Open questions").

### Italiano

**Chi riceve i dati.** Solo il server ERI che configuri tu. Noi (gli autori
dell'app) non riceviamo nulla: non esiste un nostro server.

**Cosa resta sul telefono.**
• Il token di accesso, cifrato con una chiave del Keystore di Android (AES-GCM).
• Una copia locale di liste e conversazioni, per usarle senza rete.
• Il modello offline, se lo scarichi.
Il backup automatico di Android è spento: il token non finisce nel cloud di
Google.

**Cosa va al tuo server, e quando.** Quello che scrivi o dici a ERI; i file
che condividi tu; la posizione solo se la chiedi tu o se attivi le funzioni che
la usano; contatti, calendario e registro chiamate solo quando ERI esegue
un'azione che li richiede e tu hai concesso il permesso.

**Terze parti.** Nessuna pubblicità, nessuna statistica d'uso, nessun SDK di
analisi o di crash, nessun servizio Google Play. Fanno eccezione, e vedono solo
l'indirizzo IP:
• la mappa: le tessere vengono da OpenStreetMap;
• il modello offline: si scarica da Hugging Face, solo se lo chiedi;
• le notifiche: passano dal distributore UnifiedPush che scegli tu.

**Cancellare i dati.** «Esci» cancella il token dal telefono. Disinstallare
l'app cancella tutto ciò che è sul telefono. I dati sul server si gestiscono
dal server.

**Sicurezza.** Connessioni cifrate (HTTPS/WSS) verso il server. Le app della
famiglia ERI si scambiano il profilo solo se firmate con la stessa chiave, e
solo dopo il tuo consenso.

### English

**Who receives your data.** Only the ERI server you configure. We, the app's
authors, receive nothing: there is no server of ours.

**What stays on the phone.**
• The access token, encrypted with an Android Keystore key (AES-GCM).
• A local copy of lists and conversations, for offline use.
• The offline model, if you download it.
Android auto-backup is off, so the token never reaches Google's cloud.

**What goes to your server, and when.** What you type or say to ERI; files
you choose to share; your location only when you ask for it or turn on a
feature that uses it; contacts, calendar and call log only when ERI performs
an action that needs them and you granted the permission.

**Third parties.** No ads, no usage analytics, no analytics or crash SDK, no
Google Play services. The exceptions, which only see your IP address:
• the map: tiles come from OpenStreetMap;
• the offline model: downloaded from Hugging Face, only when you ask;
• notifications: delivered by the UnifiedPush distributor you choose.

**Deleting your data.** "Sign out" deletes the token from the phone.
Uninstalling deletes everything on the phone. Data on the server is managed
on the server.

**Security.** Encrypted connections (HTTPS/WSS) to the server. The ERI apps
share a profile with each other only if they are signed with the same key,
and only after you agree.

---

## Open questions (before any submission)

1. **Store.** F-Droid, GitHub Releases + Obtainium, Google Play, or several.
   Play needs a developer account and, for a new personal account, a closed
   test with testers before production.
2. **Restricted permissions on Play.** ERI Brain declares `SEND_SMS`,
   `READ_CALL_LOG`, `CALL_PHONE` and `SYSTEM_ALERT_WINDOW`. Play allows SMS
   and call-log permissions only to apps whose core function needs them (for
   example the default assistant) and asks for a declaration form. Options: a
   Play flavor without them, or F-Droid/GitHub only.
3. **Data safety on Play.** Google counts data sent off the device as
   "collected" unless an exception applies. Check whether data sent to a
   server that the user runs counts. If unsure, declare it as collected,
   encrypted in transit, not shared, deletable.
4. **Package name.** `BrainBuild.FAMILY_ID` is the id of the APKs already
   installed, and it is derived from a private domain. It cannot change
   without a new app. Decide before the first store upload whether the store
   apps keep it or get a new, neutral id (a new id means a new install, not an
   upgrade).
5. **Privacy policy URL.** Play requires a public page. This section can
   become that page.
6. **Screenshots.** With fake data only (see the demo media work), 1080×1920
   or larger, phone and 7"/10" tablet.

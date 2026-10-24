# App Android

English: [android-apps.md](android-apps.md)

| App | Cos'è |
|---|---|
| **ERI Brain** | L'app completa, più l'**Assist**: la pillola vocale sopra l'app che stai usando, con gli strumenti del telefono |
| **ERI Chat** | Chat per progetti sulla cronologia del server, con streaming, allegati e voce |
| **ERI Note** | Note offline-first sulle tue note Nextcloud |
| **ERI Task** | Attività su CalDAV tramite l'API attività del server, offline-first |

Sorgenti e tabella di stato onesta (cosa è stato compilato, testato ed eseguito): [`apps/brain-android/README.md`](../../../apps/brain-android/README.md).

## Dove prendere gli APK

- Non c'è una pubblicazione su store. La CI produce per ogni app un APK **debug** con versione
  (`<app>-<versione>-debug.apk`) e lo conserva come artefatto di build per 3 giorni
  (`.github/workflows/_android-app.yml`). La firma di release non c'è ancora.
- Un server può ospitare gli APK per te. Obtainium riconosce i nomi dei file (vedi il README delle app).
- Se non hai un APK dal tuo server, **compila dai sorgenti**: vedi [`docs/dev/android.md`](../../dev/android.md) (in inglese).

## Installazione e aggiornamento

- Usa [Obtainium](https://github.com/ImranR98/Obtainium) per aggiornare dal tuo server.
- Tutte le app ERI condividono una sola chiave di firma. Una build firmata con un'altra chiave non può
  aggiornare quelle installate (`INSTALL_FAILED_UPDATE_INCOMPATIBLE`). Non mescolare APK di build diverse.

## Collegare l'app al tuo server

1. Nella dashboard apri **Impostazioni → «Collega l'app»** e crea l'associazione. Compare un codice QR.
2. Nell'app scansiona il QR. In ERI Chat o ERI Note usa **Cambia token** e scegli il QR, oppure incolla il testo.
3. L'app manda il codice monouso a brain-assist (`POST /v1/app/pair`), che lo scambia con il token del dispositivo.

Il codice vale 5 minuti e funziona una sola volta. Il token del dispositivo dura fino a 365 giorni. Le app
possono anche accedere con un provider, se il server ne ha uno: vedi [OIDC](oidc.md).

## Notifiche

ERI Brain, ERI Chat e ERI Task ricevono le notifiche push tramite **UnifiedPush**. Il distributore provato
nel README delle app è **ntfy**. Installa prima un distributore UnifiedPush sul telefono.

## Limiti

- Solo build di debug, finché non esiste la firma di release.
- Molte parti sono state eseguite solo su emulatore, contro un server finto. La tabella nel README delle app
  dice cosa non è ancora provato su un telefono vero (per esempio strumenti del telefono e fotocamera).

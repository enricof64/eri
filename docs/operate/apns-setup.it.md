[English](apns-setup.md) · [Indice](README.md)

# Notifiche push su iPhone (APNs)

Le quattro app iOS (ERI Chat, Note, Task, Brain) ricevono le notifiche dal servizio di Apple, APNs: risposte pronte, approvazioni (con Approva / Rifiuta dalla schermata di blocco), schedule, liste condivise, promemoria del server. La parte server è fatta (SPEC §460) e **resta spenta finché non completi questa pagina**. Serve l'Apple Developer Program a pagamento (99 EUR/anno); senza, nulla di quanto segue si può fare e nulla si rompe.

Alla fine avrai: un file chiave `.p8` sul server, tre variabili e una build di ogni app firmata col tuo team.

## 1. Creare la chiave nel portale Apple

1. Accedi a <https://developer.apple.com/account> → **Certificates, Identifiers & Profiles**.
2. Annota il **Team ID**: *Membership details* (10 caratteri). È `APNS_TEAM_ID`.
3. **Keys** → **+** → chiamala «ERI push» → spunta **Apple Push Notifications service (APNs)** → *Continue* → *Register*.
4. Annota il **Key ID** (10 caratteri). È `APNS_KEY_ID`.
5. **Scarica** `AuthKey_<KEYID>.p8`. Apple lo permette **una volta sola**: tieni una copia nel gestore di password. Una chiave vale per sandbox e produzione, per tutte e quattro le app, e non scade (a meno che tu non la revochi).
6. **Non** crei certificati a mano e **non** devi registrare gli App ID: con la firma automatica li crea Xcode (`io.github.enricof64.eri.chat.ios`, `.notes.ios`, `.tasks.ios`, `.brain.ios`) e attiva *Push Notifications* e *Time Sensitive Notifications* dai file `.entitlements` delle app.

## 2. Mettere la chiave sul server

Mai nel repository, mai come testo nel compose.

```sh
mkdir -p /mnt/cache/appdata/brain-assist/secrets/apns
install -m 600 AuthKey_ABCDE12345.p8 /mnt/cache/appdata/brain-assist/secrets/apns/
chmod 700 /mnt/cache/appdata/brain-assist/secrets/apns
```

(In un'installazione generica: una cartella qualsiasi fuori dal checkout, dell'utente con cui gira il container, file in modo `600`. Il server scrive un avviso nel log se il file è leggibile da gruppo o altri.)

Montala in sola lettura in `brain-assist` (compose, `volumes:`):

```yaml
- /mnt/cache/appdata/brain-assist/secrets/apns:/run/secrets/apns:ro
```

## 3. Le tre variabili

In `brain-assist.env` (o `environment:` del servizio), poi riavvia `brain-assist`:

```
APNS_KEY_FILE=/run/secrets/apns/AuthKey_ABCDE12345.p8
APNS_KEY_ID=ABCDE12345
APNS_TEAM_ID=FGHIJ67890
```

La chiave e gli id sono gli unici segreti; i valori sopra sono esempi. Opzionali: `APNS_TOPIC_PREFIX` (default `io.github.enricof64.eri.`: cambialo solo se cambi i bundle id delle app), `APNS_STORE`, `APNS_TTL_S`, `APNS_MAX_PER_USER`, `APNS_MAX_AGE_DAYS`.

Verifica che sia stata letta (qualsiasi token valido):

```sh
curl -s -H "Authorization: Bearer $TOKEN" https://<tuo-server>/v1/app/push/apns/config
# {"enabled": true}                       -> pronto
# {"enabled": false, "reason": "..."}     -> il motivo dice cosa manca:
#   not_configured, key_file_missing, key_id_missing, team_id_missing,
#   key_invalid (non è un .p8 di Apple / EC P-256), key_file_unreadable, http2_missing
```

## 4. Compilare le app col tuo team

I progetti Xcode sono generati; il team **non viene mai committato**. Sul Mac:

```sh
export ERI_APPLE_TEAM=FGHIJ67890          # il tuo Team ID
ruby apps/brain-ios/generate-xcodeproj.rb
```

Con un team, il generatore scrive anche `<App>/<App>.entitlements` (`aps-environment`, notifiche time-sensitive) e li collega al progetto; senza team non scrive né l'uno né l'altro, così un **account Apple gratuito continua a funzionare** (non può firmare la capability Push Notifications: `ERI_PUSH=0` per dirlo esplicitamente). Senza `ERI_APPLE_TEAM` Xcode ti chiede di scegliere un team in *Signing & Capabilities*.

ERI Chat fa eccezione: il suo `ERIChat.xcodeproj` è committato (tenuto a mano, vedi [`ios-mac-verification.md`](../dev/ios-mac-verification.md) §7) e non ha team né entitlements. Aprilo, scegli il team in *Signing & Capabilities* e premi **+ Capability** → *Push Notifications* (e *Time Sensitive Notifications*): Xcode scrive da solo il file degli entitlements. Non committare la modifica.

Apri il progetto, scegli il tuo iPhone, **Run**. Al primo avvio chiede «Consentire le notifiche?». Le build Debug si registrano come **sandbox**; una build Release lanciata da Xcode su un dispositivo direbbe `production` ma avrebbe un token di sviluppo: Apple risponde `BadDeviceToken` (usa Debug per le prove sandbox, TestFlight per la produzione).

## 5. Provare con una push sandbox

1. Avvia l'app da Xcode su un iPhone vero (il simulatore non riceve push APNs), accedi / collega come sempre, accetta le notifiche. L'app si registra da sola.
2. Controlla che il server l'abbia:
   ```sh
   curl -s -H "Authorization: Bearer $TOKEN" https://<tuo-server>/v1/app/push/apns/register
   # "environment": "sandbox", "app": "chat", ...
   ```
3. Manda una prova (prima metti l'app in background):
   ```sh
   curl -s -X POST -H "Authorization: Bearer $TOKEN" -H 'Content-Type: application/json' -d '{}' \
        https://<tuo-server>/v1/app/push/apns/test
   # {"ok": true, "sent": 1, ...}
   ```
   Deve comparire «Le notifiche funzionano». `"sent": 0` con `"error"`: vedi §7.
4. Una vera: chiedi a ERI un lavoro lungo e lascia l'app; oppure provoca un'approvazione e prova Approva / Rifiuta dalla schermata di blocco.

## 6. TestFlight e produzione

- Una build da **TestFlight o App Store** è firmata per la produzione: i suoi token funzionano solo con `api.push.apple.com`. Le app si registrano da sole come `production` (configurazione Release); il server sceglie l'host di Apple per ogni dispositivo da ciò che l'app ha dichiarato, quindi **sul server non c'è nulla da cambiare**: stessa chiave e stesse variabili per entrambi.
- Un token sandbox mandato in produzione (o il contrario) viene rifiutato da Apple come `BadDeviceToken` e rimosso; l'app si registra di nuovo al prossimo avvio con l'ambiente giusto.
- Archivia da Xcode (*Product → Archive → Distribute → App Store Connect*), una volta per app. Le quattro sono schede separate in App Store Connect.
- Non ruotare la chiave alla leggera: revocarla dal portale ferma subito tutte le push. Per cambiarla, crea una seconda chiave, punta `APNS_KEY_FILE` / `APNS_KEY_ID` su quella, riavvia, poi revoca la vecchia.

## 7. Se qualcosa non arriva

| Sintomo | Causa probabile |
|---|---|
| `POST /register` risponde 501 | variabili assenti o chiave illeggibile: `GET /config` dice perché |
| `"error": "apns rejected the provider credentials"` | `APNS_KEY_ID` / `APNS_TEAM_ID` sbagliati, chiave creata senza APNs spuntato, o revocata (nel log del server c'è il motivo di Apple) |
| `"error": "token gone"` e il dispositivo sparisce dall'elenco | token dell'altro ambiente, app cancellata o permesso notifiche tolto: apri l'app una volta |
| `"error": "TopicDisallowed"` | la chiave non copre quel bundle id: deve essere dello stesso team dell'app |
| la prova arriva, le vere no | la preferenza della categoria è *solo WhatsApp* (Impostazioni → Notifiche), oppure la notifica appartiene a un'altra app (link di Task → ERI Task) |
| arriva, ma il testo è generico | le notifiche di uno spazio di lavoro sono sempre generiche, come un dispositivo registrato con `preview: false` (nessuna schermata delle app lo imposta ancora). Altrimenti passano il titolo e un corpo breve, come su Android; nascondili dalla schermata di blocco con *Impostazioni iOS → Notifiche → Anteprime* |
| nessun tasto su un'approvazione | iOS li mostra solo con pressione prolungata / trascinando giù la notifica |

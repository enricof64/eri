# noop-bridge — NOOP → Open Wearables, senza Google

Porta i dati del bracciale WHOOP letti da **NOOP** (l'app offline,
[ryanbr/noop](https://github.com/ryanbr/noop)) dentro **Open Wearables**, da cui
il Brain li legge già (connettore «wearables», ERI Health, ingest). Niente Health
Connect, niente servizi Google, niente cloud WHOOP.

```
NOOP (Android) ──PUSH_PROTOCOL 1.0, HTTPS/LAN──▶ noop_sync (uno per utente, SQLite)
                                                    │ sola lettura
                                                    ▼
                                               noop-bridge ──SDK sync──▶ Open Wearables ──▶ Brain
```

## Perché così

* **Il lato telefono esiste già, nell'app ufficiale.** Da v11.0 NOOP Android ha
  *Impostazioni → Avanzate → Push self-hosted* (sperimentale, spento di default,
  PR upstream #1631): invia i dati nuovi dopo ogni sincronizzazione col
  bracciale, con cursori, idempotenza, retry e stato «ultimo invio». Il formato
  è documentato in
  [`docs/PUSH_PROTOCOL.md`](https://github.com/ryanbr/noop/blob/main/docs/PUSH_PROTOCOL.md).
  Non serve un fork dell'app.
* **Il ricevitore di riferimento esiste già:**
  [bhelm/noop_sync](https://github.com/bhelm/noop_sync), scritto da chi ha scritto
  il protocollo (validazione completa, finestre sostitutive multi-parte,
  idempotenza per batch). Lo si usa così com'è, uno per utente: un token e un
  database a testa sono anche l'isolamento multi-utente più semplice possibile.
* **Questo servizio fa solo la traduzione** verso l'endpoint SDK di Open
  Wearables (`POST /api/v1/sdk/users/{user_id}/sync`, formato Health Connect).

## Cosa arriva in Open Wearables

| NOOP (stream · campo) | Open Wearables | Note |
|---|---|---|
| `dailyMetric.restingHr` | `resting_heart_rate` | alle 04:00 locali del giorno (dentro la notte) |
| `dailyMetric.avgHrv` | `heart_rate_variability_rmssd` | NOOP calcola RMSSD, come Health Connect |
| `dailyMetric.spo2Pct` | `oxygen_saturation` | media notturna |
| `dailyMetric.respRateBpm` | `respiratory_rate` | media notturna |
| `dailyMetric.steps` | `steps` | alle 12:00 locali (stima di NOOP) |
| `sleepSession` (+ `stagesJSON`) | sessione di sonno con fasi in_bed / light / deep / rem / awake | inizio corretto a mano rispettato |
| `workout` | allenamento (tipo, durata, kcal, FC media/max, distanza, passi) | sport WHOOP → tipo OW, altrimenti `other` col nome nel titolo |
| `hrSample` | `heart_rate` | media per secchio (`NOOP_BRIDGE_HR_BUCKET_S`, default 60 s) |

**Non** vanno in Open Wearables (non ha un tipo corrispondente): *recovery* e
*strain* WHOOP, scarto di temperatura cutanea, kcal giornaliere stimate,
diario. Restano nel database di noop_sync; il suo endpoint MCP opzionale
(`noop_health_summary`) li espone in sola lettura se un domani servono a ERI.

## Messa in opera (server)

1. **Ricevitori.** Per ogni utente un token lungo e un noop_sync. Vedi
   [`compose.example.yml`](compose.example.yml): nomi utente e porte vanno
   adattati, i token stanno in file fuori dal repository:

   ```sh
   install -d -m 700 secrets
   python3 -c 'import secrets; print(secrets.token_urlsafe(48))' \
     | sudo install -o 10001 -g 10001 -m 0400 /dev/stdin secrets/noop_sync_token_<utente>
   ```

   Lo `NOOP_SYNC_STREAMS` dell'esempio limita il ricevitore a ciò che il ponte
   usa (FC, giornate, notti, allenamenti): NOOP non invierà R-R, IMU né i
   registri grezzi dei sensori.

2. **Raggiungibilità dal telefono.** NOOP accetta:
   * **HTTPS** verso qualsiasi nome host — p.es. una voce Caddy
     `noop.<dominio>` che inoltra a ogni ricevitore (con un
     `NOOP_SYNC_PREFIX` diverso per utente, p.es. `/alice/noop-sync`, e un
     `handle_path`/`reverse_proxy` per prefisso). Il proxy deve lasciar passare
     `Authorization` e `Content-Encoding: gzip` e accettare corpi da 4,1 MiB.
   * **HTTP** solo verso IP privati *numerici*: LAN (`http://<IP-LAN>:8091/noop-sync`)
     o l'IPv6 ULA di Tailscale (`http://[fd7a:…]:8091/noop-sync`, raggiungibile
     ovunque con Tailscale attivo). L'IPv4 Tailscale `100.x` **non** è ammesso
     (non è RFC 1918) e i nomi host in chiaro neppure.

3. **Ponte.** Monta il volume di ogni ricevitore in `/noop/<utente del Brain>`
   (il nome della cartella *è* l'utente) e dagli `MEM0_API_URL` +
   `BRAIN_REST_TOKEN`: le credenziali di Open Wearables le prende dal connettore
   «wearables» di quell'utente, le stesse di mem0-ingest. In alternativa, per un
   solo utente, `WEARABLES_URL`/`WEARABLES_TOKEN`/`WEARABLES_USER_ID` +
   `WEARABLES_OWNER`. Un utente senza connettore configurato viene saltato.

   Il ponte gira con UID 10001 come noop_sync (il database è in WAL e anche un
   lettore deve aprire il file `-shm`), ma apre il database in sola lettura.

## Configurazione sul telefono (NOOP ≥ 11.0)

*Impostazioni → Avanzate → Push self-hosted*:

1. **URL endpoint**: quello del passo 2 (finisce con il prefisso, `/noop-sync`).
2. **Token bearer**: il contenuto del file `secrets/noop_sync_token_<utente>`
   (NOOP lo tiene cifrato nel Keystore).
3. **Salva destinazione → Verifica connessione**: deve dire «il ricevitore
   supporta 4 di 12 tipi di dati». Nessun dato sanitario viene inviato in
   questa verifica.
4. **Attiva esportazione automatica**. *Solo Wi-Fi* è attivo di default:
   spegnilo se l'endpoint è raggiungibile anche in mobilità (Tailscale/HTTPS).
5. **Esporta ora** per il primo invio; poi parte da solo dopo ogni
   sincronizzazione del bracciale e all'avvio dell'app. La schermata mostra
   l'ultimo invio e l'eventuale errore.

## Variabili

| Variabile | Default | Cosa fa |
|---|---|---|
| `NOOP_BRIDGE_DATA_ROOT` | `/noop` | una cartella per utente con dentro `noop_sync.sqlite3` |
| `NOOP_BRIDGE_DB_NAME` | `noop_sync.sqlite3` | nome del database dentro ogni cartella |
| `NOOP_BRIDGE_STATE` | `/state/noop_bridge.sqlite3` | cosa è già stato consegnato |
| `NOOP_BRIDGE_INTERVAL_MIN` | `15` | minuti fra un giro e l'altro |
| `NOOP_BRIDGE_HR_BUCKET_S` | `60` | risoluzione della FC; `0` grezza, `-1` non inviarla |
| `NOOP_BRIDGE_HR_DAYS` | `30` | FC più vecchia di così non si invia (`0` = tutta) |
| `NOOP_BRIDGE_TZ` | `TZ` o `Europe/Rome` | fuso con cui ancorare i valori giornalieri |
| `MEM0_API_URL`, `BRAIN_REST_TOKEN` | | registro dei connettori del Brain |
| `NOOP_BRIDGE_WEARABLES_BASE` | `WEARABLES_URL` | basi Open Wearables ammesse (separate da virgola), es. `http://open-wearables-app:8000`. L'URL del connettore di ogni utente deve avere lo stesso schema, host e porta (e stare sotto il percorso); altrimenti l'utente viene saltato. Nessuna base = nessun invio. I redirect non vengono seguiti. |

## Come si comporta

* **Incrementale e idempotente.** Giornate, notti e allenamenti: si rimanda solo
  ciò la cui traduzione è cambiata (impronta per elemento). FC: segnalibro sul
  rowid di noop_sync; un minuto completato da un recupero tardivo si ricalcola
  per intero e sovrascrive quello parziale (stesso istante, stesso ID). Lo stato
  avanza solo dopo una risposta 2xx.
* **Errori.** Rete, 408, 429, 5xx: si riprova con attesa crescente (fino a 6 h).
  401/403/404/422: errore di configurazione, scritto nel log. Un utente in
  errore non ferma gli altri. Token e corpi non finiscono mai nel log.
* **Ricevitore ricreato** (`receiverStateId` cambiato): il ponte ricomincia da
  capo per quell'utente. `python -m noop_bridge --reset <utente>` fa lo stesso a
  mano.

## Limiti noti

* Open Wearables elabora l'SDK in modo asincrono: un 202 vuol dire «in coda»,
  non «salvato». Un errore lato worker si vede solo nei log di Open Wearables.
* Gli allenamenti modificati in NOOP dopo il primo invio non si aggiornano
  (Open Wearables ignora un allenamento con lo stesso inizio/fine; se cambiano
  inizio o fine compare un secondo allenamento). Le notti modificate vengono
  fuse con quella già presente (unione delle fasi), non sostituite.
* Un valore giornaliero che in NOOP torna `null` resta in Open Wearables con il
  valore precedente.
* In Open Wearables i dati appaiono con provider «google» (l'endpoint SDK accetta
  solo apple/samsung/google); l'origine vera è nel campo sorgente: app `com.noop`,
  dispositivo «WHOOP (NOOP)».
* Push self-hosted è **sperimentale** in NOOP e solo Android.

## Licenze

NOOP e noop_sync sono sotto PolyForm Noncommercial 1.0.0 (uso personale
consentito). Questo ponte non ne copia codice: legge il formato documentato del
protocollo e lo schema SQLite di noop_sync.

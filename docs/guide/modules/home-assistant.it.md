# Home Assistant

English: [home-assistant.md](home-assistant.md)

Ognuno collega **il proprio** account Home Assistant. ERI vede e controlla solo ciò che quell'account
può vedere e controllare. A decidere è Home Assistant, non ERI.

## Cosa ci fa ERI

- Gli strumenti di casa di brain-assist usano il token della persona che sta parlando con ERI:
  `home_state` (luci, clima, sensori), `home_control` (agisce sui dispositivi) e `camera_look`
  (telecamere). Sono in `brain-assist/assist/tools/home.py`.
- Nulla di Home Assistant viene importato in memoria. Il connettore conserva solo URL e token.
- A chi non ha il collegamento ERI chiede di collegarlo.

## Cosa ti serve

- Un utente Home Assistant tuo, non l'account dell'amministratore.
- Un **token di accesso a lunga durata** creato da quell'utente.
- L'indirizzo dell'istanza Home Assistant, solo se è diverso da quello predefinito del server.

## Impostazione nella dashboard

1. In Home Assistant apri il tuo profilo (il tuo nome, in basso a sinistra) → **Sicurezza**.
   I nomi delle schermate dipendono dalla lingua di Home Assistant.
2. In fondo, **Token di accesso a lunga durata** → **Crea token**. Dagli un nome, per esempio «ERI».
3. Copia il token subito: Home Assistant lo mostra una sola volta.
4. Nella dashboard vai su **Impostazioni → I miei collegamenti** e apri la scheda **Home Assistant**.
   Incolla il token in **Token di accesso a lunga durata**. Lascia vuoto **URL istanza**.
5. Premi **Salva**, poi **Prova**.

## Variabili d'ambiente (in alternativa)

- `HA_URL` e `HA_TOKEN` nel file d'ambiente di brain-assist. Valgono come ripiego solo per l'utente principale.
- `HA_ALLOWED_URLS`: indirizzi extra che un collegamento personale può usare. L'URL personale deve essere
  `HA_URL` oppure uno di `HA_ALLOWED_URLS`.
- `HOME_OWNERS`, `HOME_PARTNER_DOMAINS`, `HOME_PARTNER_AREAS`, `HOME_PRIVATE_AREAS`: limitano cosa può
  controllare un profilo non proprietario, ma solo quando quel profilo usa il token globale (vedi `.env.example`).

## Come provarlo

Premi **Prova**. ERI invia `GET <URL>/api/` con il tuo token e dice solo se ha funzionato, con lo stato HTTP.
Il token non viene mai mostrato.

## Limiti

- Un **URL istanza** vuoto significa l'istanza Home Assistant del server. Un altro indirizzo funziona solo
  se l'amministratore l'ha autorizzato (`HA_ALLOWED_URLS`).
- Vedi quello che vede il tuo utente Home Assistant. Le aree o i dispositivi che l'amministratore ha
  nascosto al tuo utente sono invisibili a ERI.
- Se il token viene revocato o scade, ERI segnala una credenziale rifiutata. Crea un token nuovo e salvalo.
- Un token che funziona ma senza permessi non fa fallire la prova. Il dispositivo semplicemente manca nelle
  risposte di ERI (vedi `docs/guide/moduli-collegati.md`).

# Home Assistant

Italiano: [home-assistant.it.md](home-assistant.it.md)

Each person links **their own** Home Assistant account. ERI sees and controls only what that
account can see and control. Access is decided by Home Assistant, not by ERI.

## What ERI does with it

- brain-assist's home tools use the token of the person who is talking to ERI:
  `home_state` (lights, climate, sensors), `home_control` (acts on devices) and `camera_look`
  (cameras). They live in `brain-assist/assist/tools/home.py`.
- Nothing from Home Assistant is ingested into memory. The connector only holds the URL and the token.
- A user without this connector is told to link it.

## What you need

- A Home Assistant user of your own, not the administrator's account.
- A **long-lived access token** created by that user.
- The address of the Home Assistant instance, only if it differs from the server's default.

## Setup in the dashboard

1. In Home Assistant, open your profile (your name, bottom left) → **Sicurezza**. The screen names
   follow the language of your Home Assistant.
2. At the bottom, **Token di accesso a lunga durata** → **Crea token**. Give it a name, for example «ERI».
3. Copy the token now: Home Assistant shows it only once.
4. In the dashboard, go to **Settings → I miei collegamenti**, open the card **Home Assistant**.
   Paste the token into **Token di accesso a lunga durata**. Leave **URL istanza** empty.
5. Press **Salva**, then **Prova**.

## Environment variables (alternative)

- `HA_URL` and `HA_TOKEN` in brain-assist's environment file. They are a fallback for the primary user only.
- `HA_ALLOWED_URLS`: extra addresses a personal connector may use. A personal URL must be `HA_URL`
  or one of `HA_ALLOWED_URLS`.
- `HOME_OWNERS`, `HOME_PARTNER_DOMAINS`, `HOME_PARTNER_AREAS`, `HOME_PRIVATE_AREAS`: these limit
  what a non-owner profile can control, but only when that profile runs on the global token (see `.env.example`).

## How to test

Press **Prova**. ERI sends `GET <URL>/api/` with your token and reports only whether it worked,
with the HTTP status. The token is never shown.

## Limits

- An empty **URL istanza** means the server's Home Assistant. Another address works only if the
  administrator authorised it (`HA_ALLOWED_URLS`).
- You see what your Home Assistant user sees. Areas or devices that the administrator hid from your
  user are invisible to ERI.
- If the token is revoked or expires, ERI reports a rejected credential. Create a new token and save it.
- A token that works but lacks rights does not fail the test. The device is simply missing from ERI's answers
  (see `docs/guide/moduli-collegati.md`).

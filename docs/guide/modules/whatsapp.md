# WhatsApp (wa-bridge)

ERI can answer on WhatsApp from its own phone number. This is **not** a card in
*My links*: it is a server sidecar that the administrator sets up. The full
runbook (in Italian) is [`docs/brain-assist/whatsapp-pairing.md`](../../brain-assist/whatsapp-pairing.md).

## What ERI does with it

- `wa-bridge` links to WhatsApp as a linked device of the ERI number. brain-assist
  (`channels/whatsapp.py`) talks only to the bridge, over HTTP on the Docker network.
- Direct messages get an answer. In groups ERI answers only when it is mentioned.
- Voice notes are answered with text and a voice note.
- A message from an unknown number gets the secretary's reply, and the owner is notified.
- Outgoing messages (reminders, briefings) go to WhatsApp only for users mapped by `user_id`
  who chose WhatsApp for that category in the app. Connection alarms go to push only.

## What you need

- A dedicated SIM for ERI, and a primary phone or Android emulator that stays on with
  WhatsApp registered to that number. The primary must stay on.
- The image `${SB_IMAGE_PREFIX:-ghcr.io/enricof64/eri}/wa-bridge:<tag>` (what `docker-compose.yml` pulls), and a data folder owned by uid 10001.
- A shared secret `WA_BRIDGE_TOKEN` of at least 16 random characters, in the stack `.env`
  and in brain-assist's `.env` (the same value).

## Setup (summary)

1. Create the data folder (`/srv/second-brain/wa-bridge`, owner 10001) and the secret.
2. Start the `wa-bridge` service: it is in the main `docker-compose.yml` under the `whatsapp`
   profile (`docker compose --profile whatsapp up -d wa-bridge`), and it publishes no port.
3. Pair the number: `docker compose --profile whatsapp exec wa-bridge wa-bridge pair-code +<ERI number>` (from the stack folder; Compose names the container `second_brain-wa-bridge-1`) (a code, valid
   about 2.5 minutes), or `docker compose --profile whatsapp exec wa-bridge wa-bridge qr`.
4. Check `"state":"connected"` on the bridge health endpoint. Then set `"enabled": true` for
   WhatsApp in brain-assist's `data/channels.json` and recreate brain-assist.

## Environment variables

- Bridge: `WA_BRIDGE_TOKEN` (required), `WA_ALERT_NTFY_URL` and `WA_ALERT_NTFY_TOKEN` (optional alarm on ntfy).
- brain-assist: `WA_TOKEN_<NAME>` for each identity (for example `WA_TOKEN_PERSON1`, mapped to
  `person1+family`), created in the dashboard.

## How to test

Ask the bridge for its health, then brain-assist's channel health:
`curl -s localhost:8790/v1/channels/whatsapp/health -H "Authorization: Bearer $TOKEN"`.
Then send a direct message from the owner's phone: ERI should answer.

## Limits

- The protocol is not official: the number can be banned if it sends bulk messages.
- An associated device with no primary online is unlinked after about 14 days. Re-pair with the
  same command.
- The bridge's incoming queue is in memory (500 messages). If the bridge restarts while brain-assist is down,
  unread messages are lost.
- Chat context is in memory: a brain-assist deploy resets WhatsApp conversations (TTL 6 h).
- Licence: `THIRD_PARTY_NOTICES.md` §2.1 says the `wa-bridge` binary and image are GPL-3.0 as a
  whole, because of `libsignal` (via whatsmeow). The pairing doc describes whatsmeow itself as MPL-2.0.

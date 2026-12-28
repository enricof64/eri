# ERI's WhatsApp: library choice and pairing (P9)

ERI has **its own number** (a dedicated SIM). The **primary** phone is
the WhatsApp app on a phone or an Android emulator that stays on;
`wa-bridge` is a **linked device** of that number, like WhatsApp Web.
brain-assist talks only to `wa-bridge` (HTTP on the docker network).

```
primary phone (phone or Android emulator)
        │  "Linked devices"
        ▼
wa-bridge (whatsmeow, /data/session.db)  ──HTTP──  brain-assist (channels/whatsapp.py)
```

---

## 1. Why whatsmeow

| | **whatsmeow** (Go) | Baileys (Node) | neonize (Python) |
|---|---|---|---|
| What it is | reference library of mautrix-whatsapp (a widely used Matrix bridge) | TypeScript library | Python binding **of whatsmeow** (compiled Go library + ctypes) |
| Multi-device session stability | the most proven: handles LID, retry receipts, automatic reconnection (`EnableAutoReconnect`), state on sqlite | often needs local patches that an `npm install` wipes | inherits whatsmeow, but with one more layer (FFI) that can lag behind upstream |
| Voice notes, groups, mentions | yes (`AudioMessage` PTT, `ContextInfo.MentionedJID`, `Participant` for replies) | yes | yes (via whatsmeow) |
| Licence | MPL-2.0 (fine: we do not modify the library, we use it) | MIT | Apache-2.0 (+ whatsmeow's MPL-2.0 inside) |
| Image | static binary (CGO off, pure-Go sqlite) + ffmpeg | Node + `node_modules` | Python + a precompiled Go `.so` per architecture |

**Choice: whatsmeow in a Go sidecar.** It is the most stable and most maintained base,
and neonize would be whatsmeow with a middleman. The cost, a Go service
in a Python repo, is small: the bridge is ~1,000 lines (plus ~300 of tests) that contain no
ERI logic (roles, prompts, tools all live in brain-assist) and are
covered by `go test` in CI (`checks.yml`, job "wa-bridge tests (Go)").

Risks that remain, whatever the library:
- the protocol is unofficial: a ban is possible if the number sends messages
  in bulk (ERI only replies; the secretary has a per-sender limit);
- **the primary must stay alive**: a linked device without a powered-on
  primary is unlinked after about 14 days. The `logged_out` state raises
  an alarm (bridge → ntfy and brain-assist → `notify`).

---

## 2. Prerequisites

1. **Image**: `ghcr.io/<owner>/second-brain/wa-bridge:<tag>`.
2. **Data folder** (the container user is uid 10001):

       mkdir -p /srv/second-brain/wa-bridge && chown 10001:10001 /srv/second-brain/wa-bridge && chmod 700 /srv/second-brain/wa-bridge

   `session.db` holds the linked device's keys: it goes in the backup,
   and whoever reads it can impersonate ERI's number.
3. **Shared secret** `WA_BRIDGE_TOKEN` (≥ 16 random characters, e.g.
   `openssl rand -hex 24`) in the stack's `.env` and in brain-assist's
   (same string). Optional for the direct alarm: `WA_ALERT_NTFY_URL`
   (e.g. `http://ntfy.example.com/second-brain`) and `WA_ALERT_NTFY_TOKEN`.
4. **Service**: `wa-bridge` is in the main `docker-compose.yml`, profile
   `whatsapp` (same network as brain-assist, volume `wa-bridge-data`):
   `docker compose --profile whatsapp up -d wa-bridge`. Without a
   session the bridge **does not connect** to WhatsApp: it stays `logged_out` and
   says so (alarm included) until pairing is done.
5. **brain-assist**: `data/channels.json` (format in SPEC §8.2,
   `enabled: false` until pairing is done) and one token per identity,
   for example `WA_TOKEN_ALICE` (`alice+family`), `WA_TOKEN_BOB`
   (`bob+family`), `WA_TOKEN_FAMIGLIA` (`family`), created from the dashboard and
   put in brain-assist's `.env`. To deliver notifications on WhatsApp
   to another user too, add `"user_id": "bob"` to their identity.
   Then recreate brain-assist.

---

## 3. Pairing

### 3.1 Primary phone

1. Turn on the phone (or emulator) with WhatsApp registered on ERI's
   number. If it asks for verification again: you need the SMS on ERI's SIM.
2. **Remove old linked devices** (Settings → Linked
   devices) that are no longer needed, so no other client replies twice.

### 3.2 Link wa-bridge with a code (recommended if the primary has no camera)

    docker exec -it wa-bridge wa-bridge pair-code +<ERI's number>

It prints an 8-character code. The primary also gets a notification
"Enter the code…"; otherwise: WhatsApp → **Linked devices** →
**Link a device** → **Link with phone number** → type the
code. There is a window of **about 2.5 minutes** (a WhatsApp limit);
once expired, run the command again.

### 3.3 Alternatively, with a QR

    docker exec -it wa-bridge wa-bridge qr

It draws the QR in the terminal (it refreshes itself) until linking
succeeds. It needs a primary with a camera.

### 3.4 Check

    docker exec wa-bridge wget -qO- 127.0.0.1:3000/health

It must say `"state":"connected"`. Then, in brain-assist, `"enabled": true` in
`channels.json`, recreate brain-assist, and check:

    curl -s localhost:8790/v1/channels/whatsapp/health -H "Authorization: Bearer $TOKEN"

Acceptance tests (P9 §4.2): owner's DM → reply; a
second user's DM (does not see the first one's memories); group: no reply without a
mention, reply with @ERI; voice note → text + voice note; an unknown
number → the secretary's reply and a message in
`GET /v1/channels/messages` + notification to the owner.

### 3.5 Who is answered as whom

The sender is always the **participant** (`sender`, plus `sender_alt` for the
phone-number or LID twin), never the group id. A person is recognised by any of
the configured ids.

| Message | Answered as | Memory scope |
|---------|-------------|--------------|
| Owner DM | owner's assistant | owner + family |
| Partner DM | partner's assistant | partner + family (never the owner's) |
| Owner or partner tags/replies in the configured couple group | couple-group assistant, prefixed with the writer's name | family only |
| Anyone else in that group, or a known person in an unconfigured group | secretary (leave a message), no Brain data | none |

By default private memory is never shown in a group, because every member reads
the answer; group turns use the family scope or the secretary.

**Opt-in `personal` groups.** A configured group may set `"personal": true`
(`channels.json`, `whatsapp.groups[]`, boolean, default `false`; unknown keys and
non-boolean values are rejected at load). In such a group, when the owner or
the partner tags or replies to the assistant, the turn runs with **that
person's own token**: their personal scope plus family, never the other
person's. Tools are those of the couple group, the message is still prefixed with
the writer's name, and each speaker has a separate session history. Anyone
else (a third person, or a member who is not a configured identity) still gets
the secretary with no Brain data. **Trade-off:** everyone in the group reads
the answer, so personal details can be shown to the other members; the group
prompt tells the model to keep sensitive topics (health, money, documents) for
a private chat. Enable it only for a group whose members you would trust with
that.

    {"jid": "<group jid>@g.us", "role": "couple_group", "token_env": "WA_TOKEN_FAMILY",
     "reply": "mention", "name": "Example", "personal": true}

---

## 4. When it gets unlinked

- A "ERI's WhatsApp unlinked" warning arrives (ntfy from the bridge, app
  notification from brain-assist). Repeated every 6 h until resolved.
- Typical causes: primary off for days; device removed from the primary;
  a second process with the same `session.db` (`StreamReplaced`); whatsmeow
  version too old (`ClientOutdated` → update the image).
- Remedy: redo §3.2. On the new pairing the bridge starts as a
  new device (the old keys are no longer valid).
- **Channel rollback**: `"enabled": false` in `channels.json` and recreate
  brain-assist; `docker stop wa-bridge`. No Brain data depends on the bridge.

---

## 5. What it does not do (yet)

- Messages to other people only on the owner's explicit order and yes: the tool `send_whatsapp_to_contact`
  looks the person up in the owner's own address book, shows the recipient and the exact text, and sends from the
  assistant's number only after the owner's yes (see `docs/operate/env/assist-security-and-stores.md`: kill switch
  `WHATSAPP_THIRD_PARTY_SEND`, caps, ban-risk note). It never writes to groups or to numbers that are not on
  WhatsApp. Sending from the owner's **own** number is not done: it would need a second linked device (a second
  pairing), and the tool already has a `sender` parameter where that strategy plugs in.
- Unsolicited outgoing messages (birthdays, briefings, script pushes):
  sent by `notify()`; on WhatsApp they go out only for users with a `user_id`
  in the identity map (the owner by default) and only if the user
  chose WhatsApp for that category in the app. Alarms about WhatsApp's
  state go **only** by push.
- The bridge's incoming queue is in memory (500 messages): if the bridge
  restarts while brain-assist is down, unread messages are lost (counted
  in `dropped` while the process lives). WhatsApp does not redeliver them.
- brain-assist's conversation sessions are in memory: a brain-assist deploy
  resets the context of ongoing WhatsApp chats (TTL 6 h).

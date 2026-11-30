## 519. ERI Messaggi: WhatsApp statuses are hidden and silent (2026-11-25, branch `fix/messaggi-hide-whatsapp-status`)

The bridge (mautrix-whatsapp, `enable_status_broadcast: true`) turns the contacts' WhatsApp Status (stories) into a room «WhatsApp Status Broadcast» per login,
and each status raised a notification («Foto Foto Foto», with «Segna come letto» / «Rispondi»). The owner does not want them. `apps/brain-android/app-messaggi` only.

### 519.1 How a status room is recognised

`WhatsAppStatus` (domain), two independent signals, either is enough: the room name «WhatsApp Status Broadcast» (case-insensitive), and the bridge portal id
`status@broadcast` (`channel.id` of the `m.bridge` / `uk.half-shot.bridge` state event, or contained in its state key). The portal id survives a rename, so
the accumulator keeps it (`RoomSnapshot.statusPortal`, old cached rows decode `false`) and exposes `ChatRoom.statusBroadcast`.

### 519.2 What changes

- Setting «Show WhatsApp statuses» in Messaggi settings, **off by default** (`StatusPrefs`). Off: the room is not in the chat list (nor counted in unread), and
  a push for it posts nothing and cancels an already shown notification of that room. On: everything as before.
- Push path (no `/sync`): the room is looked up in the synced list, then by name, then once per room by reading its bridge state (`isWhatsAppStatusRoom`).
  A failed lookup means «not a status», never silences a real chat.
- Nothing is removed: no room is left, the bridge is untouched.

### 519.3 Server side (proposal, not applied)

`network.enable_status_broadcast: false` in `mautrix-whatsapp/config.yaml` stops the bridge from creating/filling the room at all (then this setting is a safety net).

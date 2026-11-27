## 685. ERI Message design polish, step 4: explicit channel choice with explanations (2026-11-27, branch `feat/messaggi-design-4`)

Fourth of six steps (see §682).

### 685.1 What was already there (checked, not rebuilt)

- Inside a chat the composer already shows the «Invia con» line above the field: a quiet caption with the
  room's account and its coloured badge, and, only on an SMS/RCS room with an Italian SIM, chips to choose
  between the room's channel and the native SMS on a SIM. The mockup's «Invia da» row is this; it stays
  as it is (colours per channel come from the same badge colours as the list: WhatsApp green, SMS blue).
- The native-SMS bypass (`NativeSmsSender`, `PendingSms`) is untouched.

### 685.2 Contract

- **New chat: «Scrivi con» as an explicit choice.** The row of 62 dp tiles with a short code («WA FR») becomes
  one option per channel: coloured badge, title (`WHATSAPP · +33…`, `SMS/RCS · …`, `SMS · <SIM> · solo SMS`),
  one line on what it means, and a radio (`Role.RadioButton`, selected = accent border). Same selection and
  same callback as the tiles; the «DA …» line below stays. Tapping a contact still starts the chat (no extra
  «Inizia la chat» step: the flow already is one tap).
- **The explanations state only what this architecture guarantees**: WhatsApp = your linked number, relayed
  by your private server (not «end-to-end encrypted»: the bridges run with encryption off, so the mockup's
  wording would have been false); SMS/RCS bridge = Google Messages link, RCS if supported else SMS, on the SIM
  Google Messages uses for that chat; native SMS = always plain SMS from this phone on the chosen SIM, not through
  the server.
- Not done on purpose: no per-message SIM choice through the bridge (the bridge has no such API, see the
  module README).

### 685.3 Tests and what is verified

`:app-messaggi` unit tests (existing channel tests unchanged); parity render of the composer previews.
NOT verified on a device: a real new chat on each channel.

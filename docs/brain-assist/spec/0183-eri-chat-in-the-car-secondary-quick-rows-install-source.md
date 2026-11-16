## 183. ERI Chat in the car: secondary quick rows, install source (2026-11-08, branch `feat/chat-car-extras`)

Two of the three Brain-only car features dropped in §179 come back, in ERI Chat (`app-chat/…/chat/car/`). Owner decision: in the car the experience is **tap the orb → live voice call** (`ChatCarCall`); it stays the first, biggest action and is not made harder to reach.

- **Not ported, on purpose**: the chat in Android Auto's messaging notifications (dictated «Rispondi», greeting on connect). No `<uses name="notification"/>` in `automotive_app_desc.xml`.
- **Quick rows, secondary** (`CarQuickScreen`, `CarQuick`). The call's `PaneTemplate` is unchanged (orb image, two fixed rows, «Parla con ERI» primary, «Fine»): pane rows cannot be tapped and its two actions are the call's. Only the pane's action strip (`ACTIONS_CONSTRAINTS_SIMPLE`: two actions, one titled) gets «Scorciatoie», which pushes a `ListTemplate` (clickable rows since car API 1, no runtime gate needed) with «Portami a casa» (`navigate` to «casa» through the car) and «Musica» (`media_control` toggle) — both executed on the phone by the call's `DeviceAgent`, without the model — and «Leggi i messaggi», sent to ERI as a written turn of the call (`ChatCarCall.ask`, which opens the call without listening first when none is open). A tap runs and pops back to the call.
- **Install source** (`CarInstallSource`): Impostazioni → ERI in auto says whether Google Play initiated the install (Android Auto lists template apps only then) or who did, and the fix (Obtainium with Shizuku and «Imposta Google Play come fonte di installazione»).

**Tests.** app-chat `CarExtrasTest`: the initiator decides, the installer as fallback; the quick actions' tools and fixed arguments.

**Open questions for the owner** (answered 2026-11-08, see the head of this section): `agenda` as a pack
(proposed: 2 uses in 30 days of chat, router-preloaded) or core — a router-preloaded pack; `artifact` (718
tokens) and `ask_user` in the chat core — yes; MCP/OpenAPI servers as packs in P2 — yes; the pill's core
including home and timer — yes.


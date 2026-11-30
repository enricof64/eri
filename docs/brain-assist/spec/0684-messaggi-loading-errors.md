## 684. ERI Message design polish, step 3: skeletons, sync-error banner with Retry, empty state, typing (2026-11-27, branch `feat/messaggi-design-3`)

Third of six steps (see §682 for the inventory, §683 for the ephemeral-event plumbing).

### 684.1 Contract

- **Skeleton instead of the spinner.** While the first sync has not landed the list shows seven placeholder
  rows shaped like real ones (avatar circle, two lines); a soft pulse, still under reduced motion
  (`reducedMotion()`); one content description «Caricamento delle chat» for the whole block.
- **Sync error as a banner with «Riprova».** The old line of red text becomes a card: what happened
  («Server non raggiungibile»), a reassurance («Le chat restano leggibili»), the raw cause in small print,
  and a «Riprova» button. The button calls `MatrixSyncEngine.retryNow()` (stop + start of the long-poll
  loop) so it does not wait for the automatic 5 s retry. The cause is the homeserver sync error the app
  already had; the Google Messages unpairing banner («Ricollega») is a different thing and is unchanged.
  The mockup says «Bridge WhatsApp non raggiungibile»: the app has no per-bridge health for WhatsApp, only
  the sync error and the gmessages status, so the text names the server, not a bridge.
- **Illustrated empty state.** Gradient tile with an icon, the existing message
  («Nessuna chat ancora» / «Nessuna chat non letta») and a hint line.
- **«Sta scrivendo».** `m.typing` is parsed from `/sync` (`ephemeral`) into `RoomState.typingUsers`; the engine
  exposes `typingRooms` (rooms where somebody other than the owner, his ghosts and the bridge bot types);
  `ConversationViewModel.otherTyping` feeds a three-dot bubble under the last message. It exists only when
  the bridge forwards typing; when it does not, nothing is shown. Whether mautrix-whatsapp forwards it for
  every chat was not verified on the live homeserver.
- Nothing removed: the retry button, skeleton and empty state replace a spinner, a text line and a bare
  grey line respectively; no control disappeared.

### 684.2 Tests and what is verified

`:core:messaggi` and `:app-messaggi` unit tests, `:app-messaggi:lintDebug`; parity screenshots rendered with a
new `@Preview` showing banner, skeleton, typing bubble and empty state. NOT verified on a device: the retry
against a really unreachable server, and a real `m.typing` from a bridge.

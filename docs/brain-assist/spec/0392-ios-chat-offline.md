## 392. ERI Chat iOS: offline, a queue of waiting messages and a copy of the chats (2026-11-18, branch `feat/ios-chat-offline`)

Row 7 of the iOS parity gap table. Open the app on the train and still read the last chats; write a message with no connection and have it
leave, once and only once, when the server answers again. Server side nothing changes: it relies on §16.8.1 (a repeated `turn_id`
attaches to the running turn or reports the last finished one) and §218.2 (the idempotency key is the `turn_id` together with a hash of the text).

### 392.1 Contract

- **What was reused from Android, and what was not.** Android's `offline/PendingQueue.kt` queues turns **answered by the phone's own model**
  (`appendOfflineTurns`): iOS has no on-device model there, so that logic does not apply and was left untouched. The nearest Android idea is
  `Outbox.kt` (§16.8.1, a sent message kept on disk until the chat shows it), but its rules expire a message (10 minutes, 3 sends, 7 days) and hand
  it back; here **nothing expires**. So the queue is new common code (`:core:chatui`, package `chatui.offline`); what moved is only the pure
  `ChatCache` interface and `InMemoryChatCache` into `:core:chatui` (same package `chat.data`, so Android's imports are unchanged; `FileChatCache`
  stays in `:app-chat`). The `local` flag of the shared state means «the phone's model answers» and stays false on iOS; `canSend` is unchanged.
- **The offline copy.** The chat list (per filter segment) is saved after every successful load, and the last page of each of the 30 most
  recently opened chats. When the server cannot be reached (a network failure, not a refusal) the list shows the saved rows under a banner
  («Offline: these are your saved chats…»), a chat opens from its saved page with `offlineCopy = true` and a banner, and the list search filters
  the saved rows. A chat never opened has no copy: the ordinary error page. The copy is read-only: edit, regenerate, quote, branch switching,
  files, dictation and voice stay off (`MessageRules` already check `offlineCopy`). Coming back (any call that succeeds) reloads the real list/chat.
- **The queue.** A message written while the server cannot be reached is **kept on disk** (`KeyValueStorage`, key `eri.chat.pending.v1.<profile id>`,
  the app's UserDefaults) **before** «waiting to send» is drawn, with everything the `text` frame needs, so the re-send is byte-identical. It is drawn
  as a bubble at the bottom of its chat (and in a «Waiting to send» section over the list, which is also where a chat started offline shows),
  with its state and **Send now / Try again** and **Cancel** (Cancel gives the text back in the composer). States: `QUEUED` (never reached the
  server), `SENDING`, `VERIFY` (may have reached it), `FAILED` (the server refused it, or a non-network cause keeps recurring: 5 tries), `LIVE`
  (sent through the open chat the normal way; kept on disk only so a killed app can look it up; not drawn).
- **Never twice.** (1) The `turn_id` is made when Send is pressed and never changes. (2) A message whose delivery is uncertain (`VERIFY`: the socket
  broke after the text was written, the app was closed while sending, or a `LIVE` message survived a kill) is first **looked up** in its chat: a user
  message with the same text and a `seq` above the newest one the chat showed when it was written (so an earlier «ok» is not taken for it) means
  delivered; only if absent is it sent again, with the same `turn_id`. (3) **One chat is delivered one message at a time, in order**, and the next
  waits for `done` (or `turn_state: done`) of the previous one, because the server recognises a repeated `turn_id` only while it is the running or the
  last finished turn. A new message written while earlier ones of that chat wait joins the back of the queue and never overtakes them. (4) A
  `FAILED` message holds back the ones behind it in its chat until the person chooses Try again or Cancel. (5) Delivery is single-flight (two
  triggers at once are one pass). (6) The queue sends over **its own transport**, so frames of a background chat never touch the open conversation.
- **Never lost, nothing expires.** Written to disk first; an unreadable store is kept as `….unreadable` and never overwritten by an empty list;
  there is no age limit and no silent discard: a message leaves only when the server has it (`done`, or found stored) or when the person cancels.
  A message that was `LIVE` and whose turn ended in an error shown to the person (text handed back to the composer) is forgotten, so it is not sent
  behind their back. **Known limit:** if the app is killed after a live turn ended with an error the app never saw, the lookup at the next launch finds
  nothing stored and sends it again once.
- **A chat started offline.** The queued first message carries how to create the chat (project, agent, folders) and a draft key shared by the messages
  written in that new chat. On delivery the chat is created, its id is **saved into the queue before the text is sent**, then the messages go to it
  in order and the new chat is opened. Residual risk: the app dying between `create` and that save leaves one empty chat on the server (never a
  duplicate message); a message sent live in a new chat records the new id (`adopt`) right after the create.
- **Files and edits.** Files are not queued (they live in the composer's temp storage): with files attached, offline (or with messages waiting in
  that chat) Send keeps the files in the composer and says why. A live send that fails on the network with files keeps the files in the composer
  too. An edit of a sent question is not queued (it needs the branch as the server has it): the network failure hands the text back as before.
- **When it flushes.** At app start (the queue is read, whatever was in flight becomes `VERIFY`); when the app comes to the front
  (`ChatController.onForeground`, called by `ChatRoot` from `rememberAppInFront`); after any successful list or page load; on Send now / Try again;
  and while the app is in front and something waits, on a backoff of 5, 15, 30, 60, then every 120 seconds (network-type failures retry forever;
  other causes stop after 5 tries as `FAILED`). There is no system network monitor and no background work: a message does not leave while the
  app is closed (that needs the paid account's background modes, see `docs/design/2026-11-15-ios-push-and-background-sync.md`).
- **Errors are precise.** What is stored is the error **kind and code** (not a sentence), so it is said in the language of the moment, with the
  shared `ChatErrorTexts`: what failed, the likely cause, one action, the code to quote. Server on a private address: «check that the VPN is on»
  (never Tailscale). `FAILED` shows the sentence in red with Try again / Cancel.
- **Profiles.** The queue and the copy are keyed by profile id and never cross: profile B never sends profile A's message. A profile that is removed
  or signed out takes its copy **and its queue** with it (`IosOfflineStorage.retain`); the copy is excluded from the iCloud backup.
- **With the other chat features (merge of 2026-11-18).** On the offline copy «Not right» feedback, export, second opinion, edit, regenerate, quote, the
  agent picker and older-message paging are off (their rules read `offlineCopy`; older pages are not cached: only the last page of a chat is). In the
  list copy, pin / rename / archive / delete / move to project are refused with the precise network sentence and change nothing. The list copy is
  keyed per view (segment, scope, extra category). The answer to a question card carries a structured answer the queue does not keep, so it is not
  queued: a network failure hands the text back as before.
- **Host gating.** All of it exists only where the host passes `OfflineStores` (`rememberChatController(offlineStores = …)`): ERI Chat on iOS.
  ERI Brain's Chat tab on Android and iOS passes none and behaves exactly as before (a network failure hands the text back, no queue, no copy).
- **Where the code is.** `chatui/offline/`: `PendingMessage.kt` (model, `PendingStore`, `PendingRules.stored`), `OfflineModel.kt` (queue, delivery,
  `OfflineStores`), `PendingUi.kt` (banner, bubbles, list section), `AirplaneBackend.kt` (debug); `chat/data/ChatCache.kt` (`ChatCache`,
  `BlobStore`, `BlobChatCache`). iOS: `app-ios-chat/.../IosOfflineStorage.kt` (files in Application Support). Strings: `offline_strings.xml` (en + it).
  `ChatController` gained `offline`, `onForeground`, `canQueue`, `pendingHere`, `cancelPending`, `retryPending`; `ChatListState.fromCache`.

### 392.2 Tests and what is verified on Linux

- `OfflineQueueTest`: waits and goes once when back; survives a restart and goes exactly once; two flushes at once = one `text`; a `LIVE` message the
  server already stored is not sent again; an earlier message with the same text is not mistaken for it; one the server never got goes again with the
  same `turn_id`; a socket closing before the end keeps it for lookup; a refusal is `FAILED` with kind and code and no retry loop, Try again re-sends;
  Cancel removes it from memory and disk and it is never sent; order inside a chat and a failed one holds the rest; a chat started offline is
  created once for its messages, and its id is on disk before the text (restart does not create it twice); profile isolation; an unreadable store is
  kept; nothing expires.
- `OfflineControllerTest`: a network failure queues instead of handing back, then goes once when back and the chat shows it; **without the queue
  (the Brain tab) a network failure still hands the text back**; list, search and a chat served from the copy (and a never-opened chat is the error
  page); a message from the offline copy waits with no connection attempt; order of two; a chat started offline waits and is opened when sent;
  Cancel hands the text back; an online send is kept only until `done`. `BlobChatCacheTest`: save/load, the 30-chat cap with recency, unreadable
  blob = miss, remove/clear leave nothing.
- Android: `:app-chat:testDebugUnitTest` (the moved `ChatCache` interface changes no import), `:core:brainshell` compiles; `compileKotlinIosSimulatorArm64`
  and `compileIosMainKotlinMetadata` of `:core:chatui`, `:app-ios-chat`; `:app-ios-brain` compiles.
- **Not verified:** anything on a device or simulator (the Mac session is the lead's); the file store under Kotlin/Native (atomic write, backup
  exclusion); the Compose of the banner and bubbles on a screen; real networks (a dropped Wi-Fi mid-answer, VPN off); the backoff timer in real time.

### 392.3 Mac checklist (airplane mode scenarios)

Debug launch arguments (debug builds only, with the fixture): `-eriDevFixture YES -eriDevAirplane YES` (the fixture server is unreachable, as in
airplane mode) and `-eriDevAirplaneBackAfter 20` (it answers again 20 seconds after launch). Without the fixture, use the simulator host's network
off (or Settings, Airplane Mode on a device) and the real server. Check, in this order:

1. **Fixture, online first.** Launch with `-eriDevFixture YES` only; open the list and two chats (`-eriDevOpenChat fx-long`, then another) so the copy is
   written. Quit the app. Relaunch with `-eriDevFixture YES -eriDevAirplane YES`: the list shows the saved rows and the offline banner (no error page);
   the opened chats open read-only with their banner; a chat never opened shows the error page with Retry.
2. **Write offline.** Open a saved chat, type a message, Send: the field empties, a bubble «Waiting to send» appears under the chat, no error. Type a
   second one: it appears below the first. Attach a photo and Send: the photo stays in the field and a line explains files cannot wait.
3. **Back online.** Relaunch with `-eriDevAirplane YES -eriDevAirplaneBackAfter 20` after writing two messages: within about 20 s (or on the next
   foreground) the bubbles become «Sending…» and then the real answers; each message exactly once and in order; the banner goes.
4. **Restart with a waiting message.** Write a message offline, force-quit the app (swipe it away), relaunch still offline: the bubble is still there.
   Relaunch online: it is sent once (check the chat afterwards has the question once).
5. **Cancel.** Write a message offline, tap Cancel: the bubble goes and the text is back in the field; going online sends nothing.
6. **New chat offline.** New chat, write a message: it shows in the new chat and in «Waiting to send» over the list; online it creates one chat and opens it.
7. **Real network (no fixture).** With the real server: airplane mode on, open the app (list and chats from the copy), write a message, airplane mode
   off, bring the app to the front: it goes. Turn the VPN off with a server on a private address: the failure line says to check the VPN.
8. **Sign out / switch profile** with a message waiting: the other profile never shows or sends it; the removed profile's copy is gone.

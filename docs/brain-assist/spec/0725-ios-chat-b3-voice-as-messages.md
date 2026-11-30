## 725. iOS chat, step B3: what is said in the voice chat becomes messages of the open chat (2026-11-28, branch `feat/ios-b3-voice-messages`)

Before: the microphone button of ERI Chat and of ERI Brain's Chat tab opened a hands-free voice conversation (`VoiceChatSession`, overlay) on the open chat's id,
but nothing put the spoken turns into the chat the person was looking at: they appeared only after a reload, the chat's model and «Reason» choice did not
apply to what was said, and an approval asked during a spoken turn did not show as a card in the chat. Android had all of it (`VoiceChatBridge`,
`ConversationViewModel.voiceSink/voiceTurnOptions/voiceApproval`); iOS did not call it.

### 725.1 What changes
- `ChatVoiceHook` gets a second `start(conversationId, turnOptions, onVoice)` (the plain `start` stays and is the default of the new one: a hook that does not
  know it behaves as before). `turnOptions` is read at every spoken turn; `onVoice` receives the running session's state and events.
- `ChatHost.startVoice()` (the pane's microphone button): the chat is created now if it is new (`voiceChatConversation()`, so the first spoken turn lands in
  it), the hook is started with `conv::voiceTurnOptions`, and `attachVoice(state, events)` feeds ONE `VoiceChatBridge(conv.voiceSink)` from one coroutine (a
  merge of the two flows, as Android does): the transcript is the user's message, the streamed answer the assistant's, the end of the turn a refresh from the
  archive, a turn nobody spoke in never reaches the chat, `ApprovalRequested` becomes an approval card (`voiceApproval`).
- `IosChatVoice` (ERI Chat) and `VoiceHost` (ERI Brain) pass `turnOptions` to the session and hand its flows to `onVoice` (+8 lines each).
- A temporary chat (SPEC §713) has hands-free voice since §713.17: a second socket on the chat's session, the microphone only after `ephemeral: true`; the first spoken turn creates no stored chat.
- Debug seam `-eriDevVoice YES` (with `-eriDevFixture`): `FixtureVoiceHost(scripted = true)` plays one scripted spoken turn and one approval when the button is
  pressed (the launch argument presses it); no audio.

### 725.2 Left as it was, on purpose
- **Voice in a work space** (`inWork()`): the voice socket of ERI Chat is the person's own (`repository.assistSocket()` without the space), the chat's is the
  work space's; putting the spoken turns of one into the other is a separate piece. The hook is started with the open chat's id as before, no bridge.
- The overlay (`ChatVoiceOverlay` / `VoiceOverlay`) stays the voice screen; Android's in-pane voice bar is not ported.

### 725.3 Tests and what is verified
`ChatVoiceHostTest` (new): the microphone on a new chat creates it and hands the options to the hook; a heard turn and its answer are messages (the answer still
streaming), an approval is a card; a turn nobody spoke in leaves no message. `ChatVoiceTest` (the bridge) unchanged. `:core:chatui`, `:core:brainshell`,
`:app-chat` JVM suites, the iOS klibs and the Android compile green; on the Mac simulator the scripted turn shows the user bubble, the streamed answer and the
approval card in a new chat and in an open one.

### 725.4 Not verified (needs an iPhone)
The real microphone and AVAudioEngine voice processing, the echo, system interruptions and route loss, audio in the background, the latency of real STT and
TTS, an approval said aloud and its Face ID, and a real server's `done` and archive refresh replacing the live bubbles.

## 82. The assistant pill: a confirmation answered by voice, the number it picked said out loud (2026-10-16, branch `fix/pill-voice-confirm`)

Scenario: «contatta Bob» → ERI said «Bob ha due numeri… Chiamo il primo» and then showed a card «Confermi? SMS a
Bob (+…)» that could only be tapped. Modules: Android `core:assist` (`assist/voice/AssistVoiceSession.kt`,
`assist/voice/VoiceConfirm.kt`, `assist/car/VoiceConfirmation.kt`, `assist/car/CarDisplay.kt`, `device/PhoneTools.kt`),
`androidApp` (`assist/voice/VoiceController.kt`, `assist/AssistOverlayPanel.kt`, `device/ContactsTools.kt`). No server change.

### 82.1 «Confermi?» by voice

- For a **spoken** turn of the pill (not a typed one, not in text mode, with the microphone), when the card appears ERI
  first finishes what it was saying, then says the question with the phone's TTS, built from the action the phone will
  really run: «Mando a Bob: test. Confermi?», «Chiamo Bob. Confermi?» — and listens right after.
- The answer is heard by the session's own microphone and endpointer (never sent as a turn) and read by the server's
  speech-to-text (`POST /v1/app/transcribe`, nothing stored). «sì / conferma / manda / vai / esegui» → Esegui; «no /
  annulla / lascia stare» → Annulla; «cambia il testo in …» (SMS) → the new text, and the question again. The rules are
  the car's (`VoiceConfirmation`): in doubt nothing runs; the action's verb alone is a yes, with more words it is not
  («manda a Marco» never sends to Bob).
- Two answers it cannot read, silence, offline or an error: it stops and the buttons decide. The buttons are always
  there; a tap ends the listening at once. The card says «Ti ascolto…» (a polite live region) while the mic is open.
- No new cue: the pill's earcons (and their quiet DND rule, SPEC §41) are unchanged.

### 82.2 Say what is done, and which number

- The phone's tool descriptions (what the model reads) now say: give the contact's name; with several numbers the phone
  picks and says which; say «scrivo» for an SMS, never «chiamo»; `contacts_search` is not needed before `call`/`send_sms`.
  The block stays under its size budget. The model's own sentence before the card cannot be checked by the phone: the
  spoken question above is what the person answers, and it always matches the action.
- With several numbers the phone picks deterministically — the default, else the mobile, else the first (`pickNumber`,
  unchanged) — and now says which: the card «SMS a Bob (cellulare, +33…)», the question «Mando a Bob, numero
  cellulare: test. Confermi?» (`number_label`, `numbers_count` in the prepared arguments).

### 82.3 Tests

`core:assist` `ConfirmRepliesTest` (yes / no / edit / unknown, the question with the number's label) and
`VoiceSessionTest` (a spoken yes runs the action and is never a turn; a spoken no drops it; an edit changes the text and
asks again; unclear answers leave the buttons and a tap still decides; a typed turn keeps the buttons only).

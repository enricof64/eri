## 178. Wake word: «Jarvis» or «Ehi ERI», chosen in the settings, measured before choosing (2026-11-07, branch `feat/wake-ehi-eri`)

The owner asked for «Ehi ERI» as the default wake phrase, with «Jarvis» kept as an alternative. Both were measured on the server with the phone's own model (sherpa-onnx 1.13.8 KWS, zipformer gigaspeech 3.3M, int8 encoder/joiner, same config as `SherpaWakeWord`). **Result: «Ehi ERI» is recognised far less often than «Jarvis» at the same false-alarm rate, so «Jarvis» stays the default** and «Ehi ERI» is offered as an option «in prova». The owner decides; flipping the default is one line (`VoicePacks.WAKE_WORDS` order).

### 178.1 Settings (Profilo → Voce offline)

- The switch reads «“Jarvis” per chiamare ERI» / «“Ehi ERI” per chiamare ERI» (the phrase in use). Under it, «Parola di attivazione» with two chips: «Jarvis (consigliata)» and «Ehi ERI», and one line: with the default «Il modello del telefono è inglese: «Jarvis» è la parola che sente meglio.», with «Ehi ERI» «In prova: … la sente meno spesso; se non risponde, ripetila o torna a «Jarvis».».
- Switching rebuilds the spotter at the next audio frame (`SherpaWakeWord` compares the keywords it was built for with the current choice): nothing is downloaded, the service is not stopped; the service is re-started only to refresh its notification text («ERI ti ascolta per «…»»).
- Stored as `wake_phrase` (`jarvis` | `ehi-eri`) next to `wake_word` in the `voce_offline` preferences. *Since 2026-11-08 the phrase is the person's and lives on the server (`wake_phrase` of `/v1/app/settings`, §182); the `voce_offline` copy is the phone's offline cache. The on/off switch stays per phone.* Migration (`VoicePacks.migrateWakeWordId`): a stored known choice wins; no choice yet and the wake word already on → `jarvis` (it was in use with «Jarvis»; a silent switch would leave the user talking to a deaf phone, even if the default changes later); otherwise the default. The on/off state is never touched.
- A build that sets `brain.wakeWord.keywords` imposes its own phrase (`VoicePacks.buildWakeWord`) and the chips are hidden; `brain.wakeWord.label` alone only renames the chosen phrase in the UI.

### 178.2 Keywords (`VoicePacks.JARVIS`, `VoicePacks.EHI_ERI`)

- «Jarvis»: `▁JA R VI S` and `▁HE Y ▁JA R VI S`, boost **3.0**, threshold **0.05** (was 2.0 / 0.20).
- «Ehi ERI»: six lines, boost 3.0, threshold 0.05: `▁HE Y ▁E RI`, `▁E H I ▁E RI`, `▁HE Y ▁ Y E RI`, `▁HE Y ▁A RI`, `▁HE Y ▁A IR Y`, `▁HE Y ▁ ED DI E`. The English model hears the Italian tapped r as a d: «hey eddie» alone catches more than «hey eri». «ERI» alone is never a keyword (two tokens: «eri», «e ieri», «Harry»). Tokens from the package's `bpe.model` (sentencepiece). Of 22 spellings tried, each one alone stayed under 20% recall.

### 178.3 Measurement

- **Recall**: each phrase in six sentences («Ehi Eri.», «Ehi Eri, che tempo fa domani?», «Ehi, Eri! Accendi la luce.», «Ei Eri, metti un timer di dieci minuti.», «Hey Eri, chiama la mamma.», «Ehi Eri, quanto manca all'appuntamento?» and the same with «Jarvis»), preceded by «Dunque.» (pocket-tts swallows the first word of a text), 19 voices: the Italian XTTS voice (most natural), Piper it_IT paola, 17 pocket-tts presets reading Italian (accented, often garbled); three tempos (0.85 / 1.0 / 1.15, ffmpeg atempo); clean, white noise at 10 dB SNR, film babble at 10 dB SNR. 342 clips per phrase per condition.
- **False alarms**: 8.15 h of Italian speech without either phrase — the Italian audio of four films (7.37 h, dialogue with music and noise) and 116 random it.wikipedia introductions read by Piper (0.78 h). Plus 200 hard sentences × 3 tempos («E ieri sera…», «Eri a casa?», «Ehi, ci sei?», «Harry è arrivato…», «Il signor Gervasi…», «Hai sentito? Ehi, ieri c'era il sole.»…).

| Phrase, boost / threshold | XTTS it | Piper it | pocket (17) | XTTS / Piper, white 10 dB | XTTS / Piper, babble 10 dB | False alarms / h (8.15 h) | Hard sentences |
|---|---|---|---|---|---|---|---|
| Jarvis 2.0 / 0.20 (before) | 78% | 44% | 5% | 72% / 28% | 83% / 33% | 0 | 0.2% |
| **Jarvis 3.0 / 0.05 (now)** | **94%** | **67%** | 16% | 94% / 56% | 100% / 61% | **0.37** | 0.2% («Gervasi») |
| Jarvis 4.0 / 0.05 | 89% | 61% | 22% | 83% / 61% | 94% / 50% | 0.61 | — |
| Ehi ERI 2.0 / 0.10 | 33% | 6% | 11% | 22% / 11% | 33% / 11% | 0.12 | — |
| **Ehi ERI 3.0 / 0.05 (now)** | **33%** | **22%** | 12% | 33% / 22% | 33% / 11% | **0.74** | 3% («Harry», «ehi, ieri») |
| Ehi ERI 4.0 / 0.03 | 33% | 22% | 17% | 28% / 17% | 39% / 39% | 2.58 | — |

- Reading: the synthetic voices are a pessimistic stand-in for a real person (the pocket presets are foreign speakers reading Italian); the gap between the two phrases is the finding, not the absolute numbers. False alarms per hour rest on few events (3 and 6 in 8 h). Not measured: a real microphone, a real Italian speaker, battery.
- Why «Ehi ERI» does badly: the model is English (GigaSpeech); «eri» with an open e and a tapped r is not an English word, and «Ehi ERI» sounds like the common «e ieri».

**Tests.** core/assist `WakeWordSpecTest`: Jarvis default and the order of the choice; every keyword line well formed (`▁tokens :boost #threshold @NAME`); no «Ehi ERI» line shorter than three tokens; unknown or missing choice = default; the migration (on without a choice keeps Jarvis, off = default, a stored choice wins, an unknown stored id = default); build keywords override the choice, a label alone renames.


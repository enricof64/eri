## 178. Wake word: «Hey ERI» or «Ehi ERI», chosen in the settings, measured before choosing (2026-11-07, branch `feat/wake-ehi-eri`; default changed 2026-12-02)

The wake phrase is chosen in the settings and measured on the server with the phone's own model (sherpa-onnx 1.13.8 KWS, zipformer gigaspeech 3.3M, int8 encoder/joiner, same config as `SherpaWakeWord`). **Result: «Ehi ERI» is recognised far less often than a common English word at the same false-alarm rate** (the rows marked «English word» in §178.3 are the project's former default, kept as the yardstick). Since 2026-12-02 the project has no English-word wake phrase: the default is «Hey ERI» (`eri`), the alternative «Ehi ERI» (`ehi-eri`), and the settings say, in the app and on the web, that recognition is worse for now and that a configurable assistant name is planned (§178.5). The earlier wake-word history is in `docs/history/rename.md`.

### 178.1 Settings (Profilo → Voce offline)

- The switch reads «“Hey ERI” per chiamare ERI» / «“Ehi ERI” per chiamare ERI» (the phrase in use). Under it, «Parola di attivazione» with two chips, «Hey ERI» and «Ehi ERI» (none is «recommended» any more), and one line, the same for both: «Per ora la parola è sentita meno bene: il modello del telefono è inglese e «…» la riconosce circa una volta su tre; se non risponde, ripetila. Il nome dell'assistente sarà configurabile.» The web settings card says the same (`tab.sistema.appset.wake.note`).
- Switching rebuilds the spotter at the next audio frame (`SherpaWakeWord` compares the keywords it was built for with the current choice): nothing is downloaded, the service is not stopped; the service is re-started only to refresh its notification text («ERI ti ascolta per «…»»).
- Stored as `wake_phrase` (`eri` | `ehi-eri`) next to `wake_word` in the `voce_offline` preferences. *Since 2026-11-08 the phrase is the person's and lives on the server (`wake_phrase` of `/v1/app/settings`, §182); the `voce_offline` copy is the phone's offline cache. The on/off switch stays per phone.* Migration (`VoicePacks.migrateWakeWordId`): a stored known choice wins; anything else (nothing stored, or a value the catalogue no longer has) becomes the default. The on/off state is never touched. The server does the same once at startup and in every write (`app_settings.heal_store`, `_heal_wake_phrase`): a stored phrase outside `WAKE_PHRASES` is rewritten to the default, and the function names no retired word, so it needs no later clean-up.
- A build that sets `brain.wakeWord.keywords` imposes its own phrase (`VoicePacks.buildWakeWord`) and the chips are hidden; `brain.wakeWord.label` alone only renames the chosen phrase in the UI.

### 178.2 Keywords (`VoicePacks.ERI`, `VoicePacks.EHI_ERI`)

- «Hey ERI»: the five English-sounding lines of the set below (`▁HE Y ▁E RI`, `▁HE Y ▁ Y E RI`, `▁HE Y ▁A RI`, `▁HE Y ▁A IR Y`, `▁HE Y ▁ ED DI E`), boost 3.0, threshold 0.05. **Not measured on its own**: it is a subset of the measured «Ehi ERI» set (§178.3 «Ehi ERI 3.0 / 0.05»), a next step is to tune it separately.
- «Ehi ERI»: six lines, boost 3.0, threshold 0.05: `▁HE Y ▁E RI`, `▁E H I ▁E RI`, `▁HE Y ▁ Y E RI`, `▁HE Y ▁A RI`, `▁HE Y ▁A IR Y`, `▁HE Y ▁ ED DI E`. The English model hears the Italian tapped r as a d: «hey eddie» alone catches more than «hey eri». «ERI» alone is never a keyword (two tokens: «eri», «e ieri», «Harry»). Tokens from the package's `bpe.model` (sentencepiece). Of 22 spellings tried, each one alone stayed under 20% recall.

### 178.3 Measurement

- **Recall**: each phrase in six sentences («Ehi Eri.», «Ehi Eri, che tempo fa domani?», «Ehi, Eri! Accendi la luce.», «Ei Eri, metti un timer di dieci minuti.», «Hey Eri, chiama la mamma.», «Ehi Eri, quanto manca all'appuntamento?» and the same with the English word that was the default), preceded by «Dunque.» (pocket-tts swallows the first word of a text), 19 voices: the Italian XTTS voice (most natural), Piper it_IT paola, 17 pocket-tts presets reading Italian (accented, often garbled); three tempos (0.85 / 1.0 / 1.15, ffmpeg atempo); clean, white noise at 10 dB SNR, film babble at 10 dB SNR. 342 clips per phrase per condition.
- **False alarms**: 8.15 h of Italian speech without either phrase — the Italian audio of four films (7.37 h, dialogue with music and noise) and 116 random it.wikipedia introductions read by Piper (0.78 h). Plus 200 hard sentences × 3 tempos («E ieri sera…», «Eri a casa?», «Ehi, ci sei?», «Harry è arrivato…», «Il signor Gervasi…», «Hai sentito? Ehi, ieri c'era il sole.»…).

| Phrase, boost / threshold | XTTS it | Piper it | pocket (17) | XTTS / Piper, white 10 dB | XTTS / Piper, babble 10 dB | False alarms / h (8.15 h) | Hard sentences |
|---|---|---|---|---|---|---|---|
| English word 2.0 / 0.20 (before) | 78% | 44% | 5% | 72% / 28% | 83% / 33% | 0 | 0.2% |
| English word 3.0 / 0.05 (was the default) | **94%** | **67%** | 16% | 94% / 56% | 100% / 61% | **0.37** | 0.2% («Gervasi») |
| English word 4.0 / 0.05 | 89% | 61% | 22% | 83% / 61% | 94% / 50% | 0.61 | — |
| Ehi ERI 2.0 / 0.10 | 33% | 6% | 11% | 22% / 11% | 33% / 11% | 0.12 | — |
| **Ehi ERI 3.0 / 0.05 (now)** | **33%** | **22%** | 12% | 33% / 22% | 33% / 11% | **0.74** | 3% («Harry», «ehi, ieri») |
| Ehi ERI 4.0 / 0.03 | 33% | 22% | 17% | 28% / 17% | 39% / 39% | 2.58 | — |

- Reading: the synthetic voices are a pessimistic stand-in for a real person (the pocket presets are foreign speakers reading Italian); the gap between the two phrases is the finding, not the absolute numbers. False alarms per hour rest on few events (3 and 6 in 8 h). Not measured: a real microphone, a real Italian speaker, battery.
- Why «Ehi ERI» does badly: the model is English (GigaSpeech); «eri» with an open e and a tapped r is not an English word, and «Ehi ERI» sounds like the common «e ieri».

**Tests.** core/assist `WakeWordSpecTest`: «Hey ERI» is the default and the order of the choice; the KWS pack id is `kws-wake-word`; every keyword line well formed (`▁tokens :boost #threshold @NAME`); no line of either phrase shorter than three tokens; unknown or missing choice = default; the migration (a known choice wins, nothing stored or an unknown value = default). brain-assist `test_app_settings.py`: the choices and default, and a stored value outside the catalogue rewritten once.

### 178.5 Change of default and one-shot migration (2026-12-02)

- The catalogue is `[ERI, EHI_ERI]`, default `eri`. The model pack id went from a name that carried the old word to `kws-wake-word`; the pack is a generic English KWS model (the phrases are keyword lines given at run time, not baked in the pack), so nothing was rebuilt, and on disk it lives in the model's own folder (`VoicePack.dir`), so phones do not download it again.
- Stored values: a phone's `wake_phrase` and the server's per-person `wake_phrase` that are no longer in the catalogue become `eri` (see §178.1). Nothing to run.
- Recognition is worse for now (about one in three in the measurements above); the settings text says so. Planned: a user-chosen assistant name (free text, tokenised on the device with the pack's `bpe.model`, per-phrase boost and threshold, stored in the same `wake_phrase` field).


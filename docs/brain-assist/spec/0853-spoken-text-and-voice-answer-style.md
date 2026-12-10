## 853. Spoken text and voice answer style (2026-12-08, branch `feat/voice-natural`)

Three small changes that make ERI sound less like a text read aloud. No new model, no new process, no VRAM.

### 853.1 Spoken text (`assist/speech_text.py`)

The TTS engines (XTTS, with pocket-tts as the fallback) read what they are given. They are fine with words and plain integers and weak with
the rest: a round trip through the STT measured «0,3 mm» as «0,3 mito» and «7,8 km/h» as «7,8 km h». `speakable(text, lang)` rewrites the
written form into the spoken one, once, before synthesis, so both engines and every voice surface get it.

- **Where:** `Speaker._worker` (`ws.py`), per piece, right before `llm.speech_stream`. Pure functions, no I/O.
- **Language:** Italian only (`default_lang()`); any other language is returned untouched (a wrong rewrite is worse than none).
- **Rewritten:** decimals («3,5» → «tre virgola cinque», «0,05» → «zero virgola zero cinque»), thousands separators («1.250,50»), negative
  numbers, currency (`€ $ £`, also «euro»: «2.340,10 €» → «mille cinquecentottanta euro e trentacinque centesimi», «due milioni di euro»),
  percent («per cento»), units with singular/plural (`mm cm m km kg g l ml km/h m/s m² m³ kW kWh Hz GB °C °F h min sec`), ranges with a unit
  («5-7 mm» → «da cinque a sette millimetri»), times («14:30» → «quattordici e trenta»), dates («il 08/12/2026» → «l'otto dicembre
  duemilaventisei»), the ordinals `º` and `ª` (up to ten) and plain integers («2026» → «duemilaventisei»).
- **Left alone on purpose:** identifiers (`+39 333 123 4567`, 8+ digits in short groups, 10+ digit runs, a leading zero), version numbers
  («1.2.3»), fractions («5/7»), «3D», «5G», «4x4», URLs. The degree sign `°` is always «gradi» (an ordinal needs `º`).
- **Ambiguity rule:** a dot followed by exactly three digits is a thousands separator («3.500»), unless the integer part is `0`; any other
  dot between digits is an English-style decimal point («3.5»).
- **Spoken vs written (SPEC §161):** `Speaker.pieces` keeps the WRITTEN text of each piece. It is what `heard_until` splits when the person
  talks over the end of the answer and what is stored as heard / not heard, so it must be the text of the stored message. Only the string
  sent to the engine is the spoken form.
- **Not done here:** prosody (pause after a comma vs a full stop, the «;» that the XTTS server appends to each chunk). That lives in the
  `eri-xtts` container, outside this repository, and needs a listening test; see the PR description.

### 853.2 Voice answer style

`STYLE_VOICE` (the reply style of a voice turn, SPEC §114) now says: answer first, one or two short sentences (three at most), only what
was asked (no background, no extra figures, no recap of the question), and say numbers the way a person says them: round long figures and
say so («circa 292 mila euro»); keep exact digits only when the person asks for them or they matter (a dose, a deadline, a code, a total to
pay). Prompt text only, nothing is post-processed. The text chat style is unchanged.

### 853.3 Dated figures

`RULES` gets one rule: a figure that changes over time (a balance, a loan, a price, a rate, a stock level) taken from a remembered note,
diary digest or document is only as fresh as its date. When that date is more than a few days old the answer says the date with the figure
(«al 5 novembre risultava ...») and offers to check it; it never presents the figure as current, and with two disagreeing sources it uses the
newest and says so. The date is already in the tool result (`[memory 2026-11-05 ...]`, SPEC §37.1 / `_fmt_ask`), so no tool change is needed.

### 853.4 Tests

`tests/test_speech_text.py`: cardinals and elision, about 70 written → spoken cases, identifiers and other languages untouched, the
mortgage example that motivated it, and a `Speaker` test that checks the engine receives the spoken text while `pieces` keeps the written
one. The prompt goldens (`golden_personal_prompts.json`) are regenerated (§114.6).

### 853.5 Markup and symbols (2026-12-10)

A long written answer (table, citation markers, bold, ranges, «~», «€/mese», «180k») was read badly. `speech_text.speakable` now also does:

- **Markup (every language):** markdown tables are read row by row as sentences («Interessi che paghi oggi: circa cinquecentododici euro al
  mese.»; with a header and 3+ columns each value is introduced by its column name, with 2 columns the generic header is dropped); a lone row or
  separator line works too (the voice socket speaks one line at a time). Citation markers `[1]`, `[1][2]`, `[1, 2]`, bold/italic/backticks,
  headings, quote and list markers (numbered lists lose the number), `---` rules, `[text](url)` links.
- **Italian:** «~» before a number and «≈» become «circa» (before a range: «da circa due a tre»), «€/mese|anno|giorno|settimana» becomes «euro al
  mese», `180k` / `1,5k` / `2 mln` become digits and then the usual rules, ranges also with «€», «mesi», «anni», «giorni» («6-12 mesi» → «da sei
  a dodici mesi», «tra 5-7 giorni» → «tra cinque e sette giorni»), «→» «, quindi», «≥» «almeno», « + » «più», « = » «uguale a», spaced dashes
  become a comma, «parola/parola» becomes «o», a few finance acronyms are spelled (BNP, BCE, PFU, PEA, ETF, IRA, TFR), a glued «dellaPlusvalenza»
  is split.
- **Where:** the voice socket (`Speaker._worker`) now gives `speakable` the RAW piece (a table row or «~» is only recognisable before the
  `_STRIP` regex); `pieces` still keeps the written text. `POST /v1/app/speech` runs the same function. The apps' read-aloud flattens newlines
  and drops `|` (`SpeechText.plain`) BEFORE the server sees the text, so a table read from the app arrives as a run of words: the server removes
  `---`, `[n]`, `~` there but cannot rebuild the rows. Follow-up (Kotlin, not done here): send the text with newlines and `|` kept from
  `ServerReadAloud`.

### 853.6 Language and engine consistency

- `llm.speech_stream(text, fmt, lang)` sends `language` (`it|en|fr`) with every piece on the direct TTS path (`TTS_BASE`, the voice proxy);
  the proxy forwards it to Chatterbox, which then speaks ALL its sentences in that language instead of detecting it sentence by sentence (its
  stop-word detector can pick French or English for a short or symbol-heavy sentence). Not sent through LiteLLM (no such field).
- The voice proxy (a host file, not in this repository) keeps the engine sticky within a reply: after a piece served by Chatterbox, the next
  ones wait up to `XTTS_STICKY_FIRST_BYTE_S` (25 s) instead of `XTTS_FIRST_BYTE_S` (6 s) and a 503 is retried once, so the voice does not switch
  to the CPU engine in the middle of an answer. Env: `XTTS_STICKY_S` (90), `XTTS_STICKY_FIRST_BYTE_S` (25).

### 853.7 Time to first sound: streamed read-aloud (2026-12-10, branch `feat/voice-latency`)

Measured on the live stack (Chatterbox, GPU shared with other work; one request at a time on the voice, the proxy forwards the first byte after
the FIRST sentence is rendered): first audio 1.1-1.8 s typical for any first sentence of 40-140 characters, 2.3-3.0 s when the engine's quality
guard re-renders (it fires on roughly half of the sentences shorter than ~80 characters: no end-of-speech token before the length cap), 6-8 s
when the GPU is contended. The text length hardly matters; the number of sentences before the first byte does not either, because the voice
sends audio sentence by sentence.

- **Live voice socket (`ws.py`)**: nothing to change. The model's text is cut into a short first piece (§161) and sentences as it streams, each
  goes to the voice at once, two are in synthesis together (the one playing and the next; the engine serves one at a time, so a third would
  only wait at its gate) and the audio is sent in order. Gaps appear only when the engine's real-time factor is above 1 (GPU contended, or a quality-guard
  re-render); then no client-side scheduling helps.
- **Per-message read-aloud (`POST /v1/app/speech`)**: before, the server collected the whole piece and the app waited for all of it (first piece
  up to 110 characters, i.e. two sentences: ~3.0 s to first sound against 1.2 s for the first sentence; a 260-character piece 6-7 s against
  1.2-1.6 s). Now the body is a stream of PCM16 as the voice renders it, and the app plays from the first clip. Errors before the first sample
  keep their HTTP status (502 `tts.error` / `tts.empty`); after it the connection is cut and the app reads the rest with the system voice.
- **App (`ServerReadAloud`, `SectionsApi.speechStream`)**: one channel per piece, filled by its own request; at most two pieces are in flight
  (the engine is serial, a third request would only queue at its gate and its first-byte budget in the proxy would run out); a piece cut
  in the middle continues with the NEXT piece (the part already heard is not read again). A clip is always whole 16-bit samples.
- **Not done, on purpose**: no warm-up pinger, no artificial pauses, no merging of several sentences into one request (the voice already
  streams per sentence; merging would only make the barge-in position `heard_until` coarser).
- **Voice engine (host files, not in this repository)**: a sentence longer than `CB_FIRST_CHUNK_CHARS` was cut at the limit and could leave a
  stub of a few words behind («quando vuoi.»); such a stub is where the engine most often fails to stop and the guard re-renders it up to three
  times (4.7 s), while the next piece waits behind it at the engine's gate. `split_long` now keeps a sentence whole when it is less than
  `CB_TAIL_SLACK` (30) characters over the limit.

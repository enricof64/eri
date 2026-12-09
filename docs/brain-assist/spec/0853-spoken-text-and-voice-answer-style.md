## 853. Spoken text and voice answer style (2026-12-08, branch `feat/voice-natural`)

Three small changes that make ERI sound less like a text read aloud. No new model, no new process, no VRAM.

### 853.1 Spoken text (`assist/speech_text.py`)

The TTS engines (XTTS, with pocket-tts as the fallback) read what they are given. They are fine with words and plain integers and weak with
the rest: a round trip through the STT measured «0,3 mm» as «0,3 mito» and «7,8 km/h» as «7,8 km h». `speakable(text, lang)` rewrites the
written form into the spoken one, once, before synthesis, so both engines and every voice surface get it.

- **Where:** `Speaker._worker` (`ws.py`), per piece, right before `llm.speech_stream`. Pure functions, no I/O.
- **Language:** Italian only (`default_lang()`); any other language is returned untouched (a wrong rewrite is worse than none).
- **Rewritten:** decimals («3,5» → «tre virgola cinque», «0,05» → «zero virgola zero cinque»), thousands separators («1.250,50»), negative
  numbers, currency (`€ $ £`, also «euro»: «1.580,35 €» → «mille cinquecentottanta euro e trentacinque centesimi», «due milioni di euro»),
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

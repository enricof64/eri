## 864. App read-aloud keeps the structure the server voice needs (2026-12-10, branch `fix/app-read-aloud`)

Follow-up of SPEC §853.4: the server voice (`speech_text.speakable`) rebuilds table rows and drops citation markers, but the apps flattened the
text (`SpeechText.plain`: newlines and `|` gone) BEFORE sending it, so a table arrived as a run of words and «[1]» left a spoken «one».

### 864.1 Contract (shared Kotlin layer, `core/chatui`)

- `SpeechText.forServer(markdown)`: fences, link targets and URLs dropped, `*_`#>` marks dropped, citation markers dropped (`[1]`, `[12]`, `[1][2]`,
  `[1, 2]`, `[1-3]`, `[S3]`, and `[1](url)`; up to 3 digits, so `[2024]`, `[sic]`, `[see note]` stay), but **lines and table pipes are kept**. This is what
  `ServerReadAloud` cuts into pieces and posts to `/v1/app/speech`; the server does the rest (§853.4). The citations are removed on the client too, so
  an older server does not say them either.
- `SpeechPieces.split` treats a line end as a sentence end (a list item or table row has no stop) and keeps a run of table rows as ONE segment, so the
  header travels with its rows; pieces are joined with a newline around a table, a space otherwise. A table longer than a piece is cut at a line end.
- `SpeechText.plain(markdown)` (one flat line) is for the system voice of the device and for the fallback when the server cannot be reached: citations
  removed, and a table row becomes a sentence («label: value, value.», separator row dropped). Nothing else is rewritten there: «~», «€/mese», «180k»
  are still read by the system voice as written.

### 864.2 Clients

ERI Chat on Android (`ServerReadAloud`, system-voice fallback). iOS shares `ReadAloudController` (system voice, `plain`) and gets the citation and
table fix; it has no server voice yet. The voice socket (Assist, Android Auto) sends its own pieces and is unchanged.

### 864.3 Tests

`core/chatui` commonTest: `SpeechTextTest` (invented answer with «~512 €/mese», «180k», citations, bold, numbered list, a bracket sentence that
must stay; server and local forms) and `SpeechPiecesTest` (table kept whole, lines as sentence ends). Not run on the host (no JDK); run by CI `Android`.

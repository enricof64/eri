## 5. P3 «Occhi» — cosa manda l'app (2026-10-06, ramo `feat/p3-occhi-app`)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

Aggiunte **retro-compatibili** a §1.2/§1.3, scritte dal lato app. Il lato
server è nelle «Precisazioni del 2026-10-06 (server P3)» di §1.3 (PR #19):
campi e ordine coincidono (`screenshot.source`, multipart `image` + `source` +
`json`, una immagine per `turn_id`, quella di un altro turno è scartata).

### 5.1 WebSocket
- `screenshot` porta il campo facoltativo **`source`**: `screen` (schermo
  dell'app sotto l'Assist), `camera` (fotogramma della videochiamata a turni o
  foto scattata), `gallery` (immagine dal Photo Picker). Assente = `screen`.
  ```json
  {"type":"screenshot","turn_id":"t3-1234","mime":"image/jpeg","data_b64":"/9j/…","source":"camera"}
  ```
- Immagine: **JPEG**, lato lungo ≤ 1024 px (l'app usa **896**), qualità 80,
  **senza EXIF** (ricodificata sul telefono: niente GPS né modello).
- Ordine: **una** `screenshot` per turno, mandata **prima** di `audio_end`
  (turno a voce) o **prima** di `text` (turno scritto), con lo stesso `turn_id`.
- **Turno rifatto**: la frase a voce si conosce solo dopo lo STT. Se la
  trascrizione chiede di guardare («cosa vedi qui?», «di cosa parla questa
  pagina?») e il turno era partito senza immagine, l'app manda `cancel` per
  quel turno e ne apre uno **nuovo** con `screenshot` + `text` (= la
  trascrizione). Il server non deve fare nulla di speciale: è un barge-in
  seguito da un turno scritto.
- `context` viene rimandato **all'inizio di ogni turno** (prima di
  `audio_start`/`text`), non solo alla connessione: `screen_text` e
  `local_time` sono quelli del momento. L'ultimo `context` ricevuto vale per il turno.
- `context.screen_text`: testo visibile dell'app sotto, da AssistStructure,
  già filtrato dall'app (max **4.000** caratteri, righe ripetute tolte, campi
  password esclusi, numeri ≥ 12 cifre → `[numero]`, IBAN → `[IBAN]`). Per i
  browser la prima riga può essere `[sito: dominio]`. **Assente** per le app
  escluse, le finestre FLAG_SECURE e quando l'app sotto non è nota.

### 5.2 REST `POST /v1/assist` multipart
Campi: `json` (lo stesso corpo JSON del turno: `session_id`, `text`,
`context`, `device_tools`, `model`), più `session_id`/`text`/`model` anche come
campi a sé, `source` (`screen|camera|gallery`) e **`image`** (file JPEG,
`Content-Type: image/jpeg`, nome `<source>.jpg`). Il vecchio nome di campo
`screenshot` non è usato dall'app. Un'immagine senza testo parte con
`text = "Cosa vedi in questa immagine?"` (il server vuole un testo non vuoto).

### 5.3 Quando l'app allega un'immagine (regola unica, `core/assist/…/assist/vision/VisionPolicy.kt`)
1. immagine scelta dall'utente (galleria o scatto), una volta;
2. videochiamata a turni accesa → fotogramma della fotocamera a ogni turno;
3. screenshot **solo su richiesta**: tasto «Guarda» nella pillola, oppure frase
   riconosciuta da `LookIntent` (it/fr/en). Mai per le app escluse
   (`ExcludedApps`, elenco modificabile sul telefono: banche, password manager…),
   mai per le finestre FLAG_SECURE, mai se l'app sotto non è nota.

---


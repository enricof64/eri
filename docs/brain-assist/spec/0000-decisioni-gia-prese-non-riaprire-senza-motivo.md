## 0. Decisioni già prese (non riaprire senza motivo)

> **Historical document in Italian.** This section was written in Italian before the project went public and is kept as it was; it is not translated. Newer sections are in English. Do not edit its meaning without a new section that supersedes it.

| Tema | Decisione |
|---|---|
| App | ~~**Una sola APK** "Second Brain" con due facce: app completa (launcher) + **Assist** (overlay col tasto laterale).~~ **Superato da §2 (2026-10-07) e §36 (2026-10-13):** oggi sono quattro app sullo stesso core — **ERI Brain** (`androidApp`, con l'Assist sul tasto laterale), **ERI Chat** (`app-chat`), **ERI Note** (`app-notes`), **ERI Task** (`app-tasks`). |
| Piattaforma | **Kotlin Multiplatform**: moduli `core:*` (commonMain) + le app (`androidApp`, `app-chat`, `app-notes`, `app-tasks`). **Solo il target Android è acceso**; iOS verrà dopo riusando i `core:*`. Niente codice Android in `commonMain`. |
| Harness | **ERI (`brain-assist`) è l'harness.** Niente Hermes né nanobot nel percorso dell'Assist; Hermes è al massimo un'integrazione facoltativa (`integrations/hermes/`, §14). `brain-assist` chiama mem0-api via REST locale, non via MCP. |
| Modelli | Default **`eri-tastiera`** (Qwen 3.8 27B senza ragionamento, ~1 s per una chiamata con strumenti). Ragionamento: **`eri-high`** (xhigh). Visione: `eri-gemma` (da verificare). **Mai** l'alias storico del modello base (in dismissione) né `eri-moe`. |
| Voce | STT: `eri-orecchie` (Whisper large-v3-turbo su GPU, ~0,4 s, dizionario dei nomi propri nel proxy). TTS: `eri-voce` (pocket-tts, voce `TTS_VOICE`, streaming). |
| Profili | **Multi-profilo da subito.** Un profilo = un token `sbmcp_*` di ERI con il suo `user_scope` (`alice`, `bob`, `alice+family`…). L'app può tenere più profili e passare dall'uno all'altro. |
| Rete | Solo LAN/Tailscale. Host d'esempio `assist.example.com` (Caddy, NON nel tunnel Cloudflare). |
| Build app | Su GitHub Actions, oppure su runner self-hosted (variabile `CI_RUNNER`). Su un runner self-hosted una build Android alla volta con un `flock` su un file di lock condiviso (configurabile; nella CI `/apk-drop/emulator.lock`), hard link allo stesso file sul server, per test/lint/assemble. APK firmate pubblicate dal drop locale del runner, senza dipendere dalla quota artifact GitHub; installazione con Obtainium. |

---


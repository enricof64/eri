# Modelli locali nell'app desktop e nella CLI: motore, catalogo, esposizione, strade A/B

Stato: **proposta di progetto, 2026-11-24**. Solo documento: nessun codice, nessun cambio di comportamento.
Radicato in `main` a `06f57a06`. Ogni affermazione è marcata: **[codice]** letto in questo repository, **[rete]** letto in rete il 2026-11-24, **[ipotesi]** non verificato (e da provare nella Fase 0).
I nomi sono generici (la persona, il titolare); nessun host, indirizzo o dato personale.

---

## 0. Sintesi (10 righe)

1. **Obiettivo:** nell'app desktop (ERI Chat / ERI Brain, Tauri) la persona installa un modello locale scelto da un catalogo nostro; l'app guarda il computer e **propone** solo quelli che ci stanno; lo stesso modello è usabile dalla CLI `eri` come provider «locale».
2. **Motore: `llama.cpp` (`llama-server`)**, scaricato a richiesta e fissato a una build, come processo figlio. Licenza MIT [rete], è già il motore di produzione di ERI [codice: CLAUDE.md], binari ufficiali per macOS arm64 e Windows CPU/Vulkan/CUDA/ROCm [rete]. Ollama, MLX, mistral.rs sono scartati per la v1 (§2).
3. **Hardware in Rust** (RAM totale e libera, chip/GPU, VRAM, disco, batteria); la regola è un **budget di memoria** (Apple ≈ 2/3 della RAM, GPU dedicata ≈ VRAM − 1 GiB) contro `pesi + mmproj + KV(contesto) + margine`. Con 24 GB: **Gemma 4 26B-A4B (IQ4_XS, 12,7 GiB)** come scelta ambiziosa, **Gemma 4 12B QAT (6,5 GiB)** come comoda (§3).
4. **Catalogo JSON firmato (Ed25519) servito dal server**, con revisione Hugging Face fissata e sha256 per file; l'app verifica firma e hash prima di usare qualsiasi cosa. Primo elenco verificato: **7 modelli**, tutti Apache-2.0 (§4).
5. **Esposizione:** un *gateway* su `127.0.0.1` con porta casuale e token locale davanti al motore; file condiviso `~/.eri/local/local-models.json`; la CLI lo legge e registra il provider `eri-local`. Dalla WebView (pagina https del server) si parla al gateway con `fetch` + CORS stretto, **non** con IPC: le pagine remote restano senza capability (§6).
6. **Strada B (modello locale con soli strumenti del computer, senza Brain)** è la fase 1: costa poco, è offline, non apre nulla. Nella CLI c'è già il ciclo agente di Pi; nell'app desktop la fase 1 è chat/visione **senza strumenti**.
7. **Strada A (il server chiama il modello sul computer)** è fattibile ma costosa: raccomando la variante **A2, canale in uscita dal computer** (WebSocket verso brain-assist, come già previsto per `eri remote`), non Tailscale diretto. Il computer è spento → modello «non disponibile», mai un ripiego silenzioso.
8. **Terza via, che non avevi chiesto: C.** Il ciclo agente gira sul client e **chiama i soli strumenti di lettura del Brain sul server come MCP** (client → server, in uscita). Niente tunnel, niente porta aperta, il modello resta locale. Raccomando **B → C → A**, A solo se serve davvero (§7).
9. **UI:** il pannello «Modelli locali» è una finestra **del desktop** (impostazione legata al dispositivo, §182.1 della SPEC: quelle restano sul dispositivo); il sito web le mostra in sola lettura; il selettore di chat è già pronto (`ModelLocation.LOCAL`, SPEC §115).
10. **Stima:** Fase 0 (prove) 3 gg, Fase 1 (core + CLI) ~8 gg, Fase 1b (UI desktop) ~6 gg, Fase 2 (C) ~5 gg, Fase 3 (A2) ~11 gg. Serve: una serata di prove sul Mac M3 24 GB, un PC Windows, la chiave di firma del catalogo e 6 decisioni (§11).

---

## 1. Obiettivi, non-obiettivi, privacy

### Obiettivi

- Installare e usare un modello locale **senza terminale**: scegli, scarichi, chatti. Offline compreso.
- Proposta **automatica e onesta**: l'app non offre ciò che non ci sta, e dice perché.
- **Un solo modello scaricato, due usi**: desktop e CLI leggono gli stessi file e lo stesso gateway.
- Niente nuove dipendenze di rete per usarlo: dopo il download funziona senza server.
- Nessuna regressione di sicurezza dell'app: le pagine del server restano senza IPC [codice: `capabilities/setup.json`, README «Security model»].

### Non-obiettivi (v1)

- Non sostituire il modello del server: il modello locale è **in più**, con il badge «Locale» [codice: SPEC §115].
- Non addestrare, non fare fine-tuning, non servire il modello ad altre persone di casa.
- Nessun supporto Linux desktop (l'app desktop esiste solo per macOS arm64 e Windows x64 [codice: `desktop-release.yml`]).
- Nessuna Intel Mac (la build desktop è `aarch64` [codice: README, nomi degli installer]).
- Nessun modello a pagamento/API in questo flusso: quelli restano BYOK sul server (SPEC §73).

### Privacy

La regola di ERI (dichiarata dal titolare) è che i dati personali non escono verso modelli di terzi: il modello locale **è** il percorso che la rispetta meglio. Conseguenze di progetto:

- Un turno locale **non** passa dal server e **non** viene salvato lì per impostazione predefinita (§8.4, domanda 3).
- Il download parla solo con l'host del catalogo (Hugging Face, file non «gated» [rete]) e con il server ERI; nessuna telemetria. Il server non sa quali modelli la persona ha, a meno che l'app glielo dica (opzionale, §8.3: stato per dispositivo, già previsto da SPEC §182.2).
- Il token del gateway locale non lascia il computer (file 0600 / ACL utente) e non finisce mai in argv o in variabili d'ambiente [codice: stesso criterio di `eri-credentials.json`, SPEC §93.2].

---

## 2. Motore

### 2.1 Cosa c'è già nel repository [codice]

- La CLI è Pi (MIT, fissato) con `eri-pi/core` in-process; il provider `eri` è `openai-completions` e **`checkBaseUrl` accetta già `http` verso loopback** (`eri-pi/core/src/provider.ts`). Un secondo provider locale è quindi un'aggiunta, non una riscrittura.
- Il server esegue già `llama-server` (mainline per Gemma, ik/beellama per Qwen) con `--jinja`, MTP, mmproj [codice: CLAUDE.md]. Conosciamo il motore, le sue trappole (KV V=q5_x che ripiega su CPU, `--parallel` che divide il contesto, buffer lazy) e il suo formato (GGUF).
- Android ha già un catalogo locale **con URL fissati a una revisione e sha256**, e un avviso di licenza prima del download (`LocalModelCatalog.kt`, SPEC §4.C/§16.9). Il desktop deve fare lo stesso, non peggio.

### 2.2 Confronto

| | **llama.cpp `llama-server`** | **Ollama** | **MLX (`mlx-lm`)** | **mistral.rs / candle** |
|---|---|---|---|---|
| Licenza | **MIT** [rete: LICENSE di master, «The ggml authors»] | MIT per il core [rete, fonti secondarie] | MIT [ipotesi: non riletto oggi] | MIT / Apache-2.0 [ipotesi] |
| Compatibile con AGPL-3.0 del repo | Sì: processo separato; MIT sarebbe compatibile anche linkato. Va in `THIRD_PARTY_NOTICES.md` (già citato) | Sì (processo separato) | Sì | Sì (anche linkabile in-process) |
| Formato modelli | **GGUF**, lo stesso del server e di Android-LiteRT no (quello è `.litertlm`) | GGUF ma in un proprio deposito a blob (`~/.ollama`): file non condivisibili in chiaro con la CLI | safetensors MLX: **un secondo catalogo**, nessun Windows | GGUF (mistral.rs) / safetensors; copertura architetture da verificare |
| Piattaforme | macOS arm64 (Metal), Windows CPU/Vulkan/CUDA/ROCm [rete: asset della build b12676] | macOS, Windows | solo Apple Silicon | tutte, ma build GPU più delicate |
| Modelli che ci servono (Gemma 4, Qwen3.8 ibrido) | Sì: già in produzione da noi | Sì ma dietro la loro integrazione | Copertura da verificare | **[ipotesi]** Qwen3.8 (architettura `qwen3_5`, ibrida) e Gemma 4 + MTP potrebbero non esserci o essere indietro |
| MTP (speculative) | `--spec-type draft-mtp` in mainline dal 16/5/2026 [rete: PR #22673, letta solo nei risultati di ricerca] e usato da noi [codice] | non esposto in modo controllabile [ipotesi] | non applicabile | [ipotesi] no |
| Peso | Pochi binari + DLL; **nessun demone di sistema**; backend scelto per piattaforma | App + demone con avvio automatico, porta 11434 fissa: **un secondo prodotto installato dalla nostra app** | Runtime Python (o Swift) | In-process: niente sidecar |
| Aggiornamenti | Build numerate `b####`, molto frequenti (b12676 è del giorno stesso, pre-release [rete]) → **si fissa una build** e si aggiorna a mano | Li fa l'app Ollama da sola (fuori dal nostro controllo) | pip | cargo |
| Installazione silenziosa | Scaricare un archivio e estrarlo in una cartella utente: **nessun installer, nessun admin** | Installer con privilegi | pip + Python | Nulla (in-binario) |
| Firma/notarizzazione macOS | Un binario scaricato da noi **senza** `com.apple.quarantine` parte senza Gatekeeper; su arm64 serve almeno la firma ad-hoc: la facciamo noi dopo il download (`codesign -s -`) [ipotesi, da provare in Fase 0] | Firmato da loro | n/a | n/a |
| Windows / antivirus | `.exe` non firmato in `%LOCALAPPDATA%`: rischio di falso positivo euristico (Defender) [ipotesi]; l'MSI di ERI è già non firmato [codice: README] | Firmato da loro | n/a | Un solo `.exe` nostro, non firmato |

### 2.3 Raccomandazione: UNO, `llama.cpp`

- **È già il nostro motore**: stessi flag, stesso formato, stessa competenza, e le correzioni di bug arrivano da dove arrivano ai server.
- **Un solo catalogo** GGUF per desktop, CLI e (in futuro) server.
- **Come sidecar scaricato**, non incorporato nell'installer: l'MSI/DMG restano piccoli (oggi nessun motore dentro), e la build del motore si aggiorna senza rifare i due prodotti desktop. La build è nel catalogo (§4) con sha256 per piattaforma, nella **stessa busta firmata**.
- **Ollama** resta utile in un solo modo: se la persona ce l'ha già, la CLI può trattarlo come un endpoint OpenAI qualunque (`~/.eri` → provider con `baseUrl`, già possibile oggi con `eri login --base-url`). Non lo installiamo noi.
- **Rivalutare** MLX (velocità su Apple Silicon [ipotesi: non misurata]) e mistral.rs (zero sidecar) quando la Fase 0 avrà numeri su llama.cpp e se mancheranno prestazioni o copertura.

### 2.4 Backend per piattaforma

| Piattaforma | Archivio (nome della build b12676 [rete]) | Note |
|---|---|---|
| macOS arm64 | `llama-<b>-bin-macos-arm64.tar.gz` | Metal incluso; nessuna scelta da fare |
| Windows x64, GPU qualsiasi | `llama-<b>-bin-win-vulkan-x64.zip` | **Predefinito**: un solo archivio per NVIDIA, AMD e Intel, niente runtime CUDA da scaricare |
| Windows x64, NVIDIA (opzione) | `llama-<b>-bin-win-cuda-12.4-x64.zip` o `…-13.5-…` + archivio `cudart` | Più veloce [ipotesi: non misurato] ma pesante (le DLL CUDA sono centinaia di MB [ipotesi: non rilette]) e dipende dal driver; solo come «avanzato» |
| Windows x64, solo CPU | `llama-<b>-bin-win-cpu-x64.zip` | Per PC senza GPU o con GPU sotto 4 GiB |
| Windows AMD (opzione) | `…-win-rocm-10.0-x64.zip` | Ignorato in v1: Vulkan basta [ipotesi] |

La dimensione degli archivi **non** compare nella pagina letta (`[rete]: «sizes not shown»`): da misurare in Fase 0.

---

## 3. Rilevamento hardware e regole di raccomandazione

### 3.1 Cosa serve e come lo si legge (Rust, nel crate `eri-local-core`)

| Dato | macOS | Windows | Crate/chiamata |
|---|---|---|---|
| RAM totale | `hw.memsize` | `GlobalMemoryStatusEx` | `sysinfo` (MIT/Apache) |
| RAM libera/disponibile | `host_statistics64` (free + inactive + purgeable) | `ullAvailPhys` | `sysinfo::available_memory()` |
| Chip / CPU | `machdep.cpu.brand_string` (es. «Apple M3»), `hw.perflevel*` per P/E core | CPUID / `sysinfo` | `sysinfo` + `sysctl` |
| GPU e VRAM | Apple Silicon: **memoria unificata**, nessuna VRAM separata; core GPU da `system_profiler SPDisplaysDataType -json` (lento, ~1 s, una volta) | DXGI: `DedicatedVideoMemory` e `VendorId` (0x10DE NVIDIA, 0x1002 AMD, 0x8086 Intel) | `windows` (MIT) |
| Conferma «dal motore» | `llama-server --list-devices` dopo il download: il numero che **conta davvero** è quello che il motore vede | idem | processo figlio |
| Spazio su disco | volume della cartella modelli | idem | `sysinfo::Disks` |
| Batteria / rete elettrica | `pmset -g batt` o IOKit | `GetSystemPowerStatus` | `starship-battery` o chiamata nativa [ipotesi: scegliere in Fase 0] |

Tutto in funzioni pure su una struct `Hardware` serializzabile, con **fixture JSON** per i test (§9): la logica di raccomandazione non tocca mai il sistema.

### 3.2 Il budget di memoria

```
budget_gpu_mib =
  Apple Silicon : ram_totale * f        con f = 0,66 se ram_totale <= 36 GiB, 0,75 oltre   [ipotesi]
  GPU dedicata  : vram - 1024
  solo CPU/iGPU : min(ram_disponibile - 4096, ram_totale * 0,5)
```

Il fattore Apple viene dal limite di memoria «cablata» che macOS concede alla GPU (`recommendedMaxWorkingSetSize`): è nell'ordine di due terzi della RAM su macchine fino a 36 GB, di tre quarti oltre **[ipotesi: da leggere in Fase 0 con `llama-server --list-devices` su un Mac reale; si può alzare con `sysctl iogpu.wired_limit_mb`, ma non lo facciamo da un'app]**.

```
richiesto_mib = pesi + mmproj_se_visione + kv_per_1k_token * (contesto/1000) + margine_motore
margine_motore = 768 MiB (buffer di calcolo, grafi CUDA/Metal lazy [codice: CLAUDE.md, «buffer lazy»])
```

Regole:

1. **Entra** se `richiesto_mib <= budget_gpu_mib` al contesto di default del modello; se non entra, l'app prova a **ridurre il contesto** fino al minimo del modello (8k) prima di scartarlo.
2. **Raccomandato** = il più capace tra quelli che entrano con **almeno 20% di margine** sul budget, e `ram_libera` ≥ `richiesto_mib` (se no: «chiudi qualche app» invece di nascondere il modello).
3. **MoE su GPU insufficiente (Windows):** un MoE con pochi parametri attivi gira accettabile anche con esperti su RAM di sistema (`--n-cpu-moe`) [ipotesi: flag da verificare nella build fissata]; il catalogo dichiara `moe: true` e la regola ammette `vram >= pesi_attivi_e_kv` + RAM sufficiente per il resto, marcandolo «più lento».
4. **Velocità stimata** = `banda_memoria / byte_attivi_per_token` (indicativa; la banda è nella tabella dei chip dell'app). Sotto 5 tok/s previsti il modello è «troppo lento per chattare». La stima viene **sostituita da una misura** dopo la prima prova del modello (5 s di benchmark, salvati in `local-models.json`). Es.: un M3 base ha circa 100 GB/s di banda [ipotesi: conoscenza generale, non riletto oggi] → 26B-A4B (≈ 4 B attivi, ~2 GiB a 4 bit) sulla carta ~ decine di tok/s, 27B denso a 3 bit (~11 GiB) sulla carta ~ 8 tok/s: per questo con 24 GB si propone il MoE.
5. **Batteria:** a batteria sotto il 30% senza alimentatore l'app non avvia un modello da più di ~10 GiB senza chiedere; avviso, non divieto.
6. **Disco:** richiesto `dimensione + 20%` liberi sul volume della cartella modelli (il file `.part` più il finale non coesistono: si rinomina).
7. **Un solo modello caricato per volta** (§5), quindi il budget è per un modello, non per la somma.

### 3.3 Proposta per fascia di RAM (file **verificati**, §4.3)

Dimensioni in GiB = byte / 2³⁰. «Budget» usa il fattore 0,66 (macOS ≤ 36 GB) [ipotesi].

| RAM | Budget GPU ≈ | Comoda (entra con ampio margine) | Ambiziosa (entra stretta o più lenta) | Non propone |
|---|---|---|---|---|
| **8 GB** | 5,2 GiB | Gemma 4 **E2B** Q4_K_M (2,9 GiB), contesto 8k | E4B QAT q4_0 (4,8 GiB) solo senza visione e contesto 4k | tutto il resto |
| **16 GB** | 10,5 GiB | Gemma 4 **E4B** QAT (4,8 GiB) o **12B** QAT q4_0 (6,5 GiB), ctx fino a 32k | 12B Q8_0 (11,8 GiB) **no**: sopra il budget | 26B e oltre |
| **24 GB** | 15,8 GiB | **12B** QAT (6,5 GiB) | **Gemma 4 26B-A4B UD-IQ4_XS (12,7 GiB)**, ctx ~16k | 27B a ≥ Q4 (15,4 GiB + KV non entra) |
| **32 GB** | 21 GiB | 26B-A4B IQ4_XS | **Qwen3.8 27B UD-Q4_K_M (15,4 GiB)**, Gemma 4 31B Q4_K_M (17,1 GiB) | Q8 |
| **64 GB** | 48 GiB | Qwen3.8 27B Q4_K_M | **Qwen3.8 27B Q8_0 (27,1 GiB)**, 31B Q8 | modelli > 100 GB (vedi nota) |

Windows con **NVIDIA/AMD**: stesse taglie, con `budget = VRAM − 1 GiB`: 8 GiB di VRAM → 12B QAT (6,5 GiB) entra solo con ctx basso; 12 GiB → 12B comodo, 26B-A4B IQ4_XS con esperti su CPU; 16 GiB → 26B-A4B IQ4_XS; 24 GiB → Qwen3.8 27B Q4_K_M. **Solo CPU:** E2B o E4B; il 12B solo se ≥ 5 tok/s previsti (di solito no).

Nota: Qwen3.8 «Flash-Next» ha licenza `qwen-community-1.0` e il Q4 pesa 111 GB [rete]: **escluso**.

---

## 4. Catalogo

### 4.1 Formato (JSON, servito dal server, firmato)

Endpoint nuovo, solo lettura: `GET /v1/local-models/catalog` → `{ "catalog": {...}, "signature": "<base64 Ed25519>", "key_id": "k1" }`; il file sorgente vive nel repo (`brain-assist/data/local-models-catalog.json`) e si cambia **con una PR**. Il server lo serve senza interpretarlo.

```jsonc
{
  "schema": 1,
  "version": "2026-11-24.1",            // monotona: l'app rifiuta una versione più vecchia di quella già vista
  "valid_until": "2027-02-24",           // dopo, l'app usa l'ultima copia e avvisa («catalogo scaduto»)
  "engines": [
    { "id": "llama.cpp", "build": "b<FISSATA-IN-FASE-0>", "license": "MIT",
      "assets": [
        { "platform": "macos-arm64",  "backend": "metal",  "url": "https://github.com/ggml-org/llama.cpp/releases/download/<b>/llama-<b>-bin-macos-arm64.tar.gz",    "sha256": "<da misurare>", "size": 0 },
        { "platform": "windows-x64",  "backend": "vulkan", "url": ".../llama-<b>-bin-win-vulkan-x64.zip", "sha256": "<da misurare>", "size": 0 },
        { "platform": "windows-x64",  "backend": "cpu",    "url": ".../llama-<b>-bin-win-cpu-x64.zip",    "sha256": "<da misurare>", "size": 0 }
      ] }
  ],
  "models": [
    {
      "id": "gemma-4-26b-a4b-iq4xs",
      "name": "Gemma 4 26B-A4B",
      "family": "gemma-4", "moe": true, "params_b": 26, "active_params_b": 4,
      "license": { "spdx": "Apache-2.0", "url": "https://ai.google.dev/gemma/docs/gemma_4_license", "checked": "2026-11-24" },
      "quant": "UD-IQ4_XS",
      "files": [
        { "role": "weights", "url": "https://huggingface.co/unsloth/gemma-4-26B-A4B-it-GGUF/resolve/c099eb48e663fd284577b04978a94ffccb261841/gemma-4-26B-A4B-it-UD-IQ4_XS.gguf", "size": 13597177568, "sha256": "babd1e389d386352f71600765d37390f7dc993fbfad6725caccf996ffe34aecf" },
        { "role": "mmproj",  "url": ".../mmproj-F16.gguf", "size": 1193058784, "sha256": "418a6d8723067cd712235facbbc5cba6c8fbbd413fc1292d2aace5a027d5a42f", "optional": true },
        { "role": "mtp",     "url": ".../mtp-gemma-4-26B-A4B-it.gguf", "size": 461766816, "sha256": "6326fb9f5e487aa8dcdd313a091e3c67724cb2a666ec3b7d2895b5b26d93ed1b", "optional": true }
      ],
      "context": { "default": 16384, "max": 131072, "min": 8192 },
      "kv_mib_per_1k_tokens": null,        // da MISURARE in Fase 0 (a ctx 16k/32k, KV q8_0); fino ad allora l'app usa una stima prudente
      "min_memory_mib": 14500,             // pesi + margine al ctx minimo
      "vision": true, "tools": true, "reasoning": "optional",
      "languages": ["it", "en", "fr", "de", "es"],   // [ipotesi]: da verificare sul modello, non dalla scheda
      "requirements": { "macos": ">=13", "gpu_backends": ["metal", "vulkan", "cuda"], "min_ram_gib": 16 },
      "launch": { "ngl": 99, "flash_attn": true, "cache_type_k": "q8_0", "cache_type_v": "q8_0", "jinja": true, "extra": [] },
      "tier": "ambitious", "recommended_for_ram_gib": [24, 32]
    }
  ]
}
```

Regole del formato:

- **URL fissati a una revisione** (hash di commit di Hugging Face), mai `main`: lo sha256 vale per quella revisione. È lo stesso criterio di `LocalModelCatalog.kt` [codice]. Il campo `size` serve per spazio disco e ripresa.
- **`launch`** contiene solo flag da una **lista consentita** (`ngl`, `ctx`, `flash_attn`, `cache_type_k/v`, `jinja`, `spec_type`, `n_cpu_moe`…): l'app **non** esegue stringhe arbitrarie del catalogo. V per KV solo `f16` o `q8_0` [codice: CLAUDE.md, V q5_x ripiega su CPU senza avvisare].
- **`tools: true`** è una dichiarazione di catalogo, non una prova: ogni modello entra solo dopo un test di tool-calling con la CLI (§9, scheda di ingresso).
- Lingue e qualità in italiano: **non** dalle schede dei modelli; dal nostro test di ingresso.

### 4.2 Firma e verifica

- **Firma Ed25519** sul JSON canonico (chiavi ordinate, nessuno spazio). Chiave pubblica **compilata nell'app** (due chiavi accettate, `k1`/`k2`, per la rotazione). Il server può essere compromesso; una firma sola nell'app no: **nel catalogo c'è anche il motore, cioè un eseguibile**, e questo è il motivo per cui la firma non è opzionale.
- Alternativa scartata: solo sha256 nel catalogo servito dal server. Protegge da download corrotti, non dal server compromesso.
- Copia di scorta del catalogo **incorporata nell'app**, per il primo avvio offline; l'app rifiuta versioni più vecchie di quella già vista.
- Download: sha256 in streaming mentre si scrive; a fine file confronto con il catalogo; mismatch → il `.part` si cancella, errore chiaro. Un file già presente si rivalida all'avvio (stat + mtime; sha256 completo solo su richiesta o dopo un errore del motore).

### 4.3 Come l'admin lo cura

1. Script `scripts/local_catalog.py` (nuovo): dato `repo@revisione` e nome file, interroga l'API di Hugging Face (`/api/models/<repo>/tree/<rev>` dà dimensione e `lfs.oid` = sha256 [rete: usato per questa scheda]) e **riscrive** `size`/`sha256` nel JSON. Nessun hash scritto a mano.
2. Controlla la licenza dal tag del repo (`license:apache-2.0`) e fallisce se non è in una lista consentita (`Apache-2.0`, `MIT`).
3. Il titolare **prova** il modello sul proprio Mac (scheda di ingresso §9) e la PR lo include.
4. La firma si fa **fuori dalla CI** (chiave offline del titolare, `eri-catalog sign`), perché la CI non deve poter pubblicare un eseguibile firmato. Il server serve il file firmato.

### 4.4 Primo elenco concreto (verificato il 2026-11-24 su Hugging Face)

Verificato [rete]: repo, **revisione corrente** (campo `sha` dell'API), nome file, byte, sha256 (`lfs.oid`), licenza Apache-2.0 dai tag, `gated: false`. **Non** verificato: velocità, qualità in italiano, tool-calling alla quantizzazione indicata, KV per token, funzionamento di mmproj/MTP sulla build che fisseremo.

| # | id | Fascia | File (revisione) | GiB | Visione | MTP in repo | Licenza |
|---|---|---|---|---|---|---|---|
| 1 | `gemma-4-e2b-q4km` | 8 GB | `unsloth/gemma-4-E2B-it-GGUF@0314792d7f1f7e229411f620751375812bb9faf2` · `gemma-4-E2B-it-Q4_K_M.gguf` (3106738272, `740185b21d22…`) + `mmproj-F16.gguf` (985654080) | 2,9 + 0,9 | sì | no | Apache-2.0 |
| 2 | `gemma-4-e4b-qat` | 8-16 GB | `google/gemma-4-E4B-it-qat-q4_0-gguf@4b4a2c1d584be7264f87aac328a1bc739ce81b6c` · `gemma-4-E4B_q4_0-it.gguf` (5154941280, `676c35070db6…`) + `gemma-4-E4B-it-mmproj.gguf` (991552256) | 4,8 + 0,9 | sì | no | Apache-2.0 |
| 3 | `gemma-4-12b-qat` | 16 GB | `google/gemma-4-12B-it-qat-q4_0-gguf@29d097773436b69ff9feafd636ab4cf873786537` · `gemma-4-12b-it-qat-q4_0.gguf` (6975879296, `93567e57a8fe…`) + `mmproj-…gguf` (175115616) | 6,5 + 0,2 | sì | no | Apache-2.0 |
| 4 | `gemma-4-26b-a4b-iq4xs` | 24-32 GB | `unsloth/gemma-4-26B-A4B-it-GGUF@c099eb48e663fd284577b04978a94ffccb261841` · `…UD-IQ4_XS.gguf` (13597177568, `babd1e389d38…`) | 12,7 + 1,1 | sì | sì (462 MB) | Apache-2.0 |
| 5 | `qwen3.8-27b-q4km` | 32 GB | `unsloth/Qwen3.8-27B-GGUF@4af51b3542f775b0a8e4b310bfb3f17e01c306c9` · `Qwen3.8-27B-UD-Q4_K_M.gguf` (16564259744, `1bce504dfecd…`) + `mmproj-F16.gguf` (927607488) | 15,4 + 0,9 | sì | cartella `MTP/` presente, contenuto non letto | Apache-2.0 |
| 6 | `gemma-4-31b-q4km` | 32 GB | `unsloth/gemma-4-31B-it-GGUF@c1ac76e99d5513b141e8adde7288b85c3f9c32ec` · `gemma-4-31B-it-Q4_K_M.gguf` (18323733440, `38bd64c852c4…`) | 17,1 + 1,1 | sì | sì (515 MB) | Apache-2.0 |
| 7 | `qwen3.8-27b-q8` | 64 GB | `unsloth/Qwen3.8-27B-GGUF@4af51b35…` · `Qwen3.8-27B-Q8_0.gguf` (29047086048, `a680f44a0692…`) | 27,1 + 0,9 | sì | come #5 | Apache-2.0 |

Note: (a) le revisioni sono quelle lette oggi; il repo Qwen è stato modificato il 12/11, per questo **si fissa la revisione e non il nome**. (b) Gli hash completi (64 caratteri) vanno nel JSON generato dallo script del §4.3; qui sono abbreviati, i byte sono esatti. (c) I modelli 2 e 3 sono i «QAT q4_0» pubblicati da Google (addestrati per la quantizzazione 4 bit), cioè la sorgente ufficiale, non una conversione di terzi. (d) Qwen3.8 27B è lo stesso modello che il server usa tutti i giorni (in quantizzazione diversa [codice: CLAUDE.md]): il comportamento è noto.

**Considerati e non inclusi:** Mistral Small 4 (119B/6B attivi, Apache-2.0 [rete]) è troppo grande; Ministral 3 (Apache-2.0 [rete]) senza GGUF ufficiale verificato; **Llama e Phi: non verificati** (le ricerche di oggi sul Hub non hanno restituito versioni attuali verificabili), e le licenze «community» di Llama hanno limiti d'uso che non vogliamo ereditare [ipotesi: da rileggere al momento]. Qwen3.8 Flash-Next: licenza `qwen-community-1.0`, 111 GB. **Il cutoff conta:** la scelta invecchia in pochi mesi; per questo il catalogo è dati, non codice.

---

## 5. Download e gestione

- **Cartella:** `~/.eri/local/` (macOS e Windows: `%USERPROFILE%\.eri\local`), la stessa della CLI. Sotto: `models/<id>/<file>`, `engine/<build>/`, `run/`, `local-models.json`. Spostabile da impostazione (disco esterno): il percorso è nel manifest.
- **Download:** una connessione HTTP con `Range` e `If-Range`; `.part` + file `.part.json` con offset, ETag e sha256 parziale; ripresa dopo chiusura dell'app o caduta della rete; **un download alla volta** per modello; limite di banda opzionale; «solo Wi-Fi» come su Android (§4.C) quando la rete è a consumo [ipotesi: Windows espone `NetworkCostType`; macOS no].
- **Verifica prima dell'uso** (§4.2). Un modello è `installed` solo con tutti i file obbligatori verificati.
- **Spazio:** controllo prima di iniziare (`dimensione × 1,2`) e durante (disco pieno = pausa, non errore fatale).
- **Aggiornamento:** una nuova versione del catalogo con una `revision` diversa per lo stesso `id` mostra «aggiornamento disponibile» con dimensione e motivo; non scarica da sola. Il vecchio modello resta finché il nuovo non è verificato (poi si cancella). Aggiornamento del **motore**: stessa logica, in una cartella `engine/<build>/` affiancata; il passaggio è atomico (symlink/puntatore nel manifest) e il precedente resta come rollback fino al riavvio riuscito.
- **Rimozione:** per modello (cancella i file e le voci del manifest) e «Libera spazio» (motore vecchio, `.part` orfani). Mai cancellare ciò che non è nel manifest.
- **Un solo modello caricato alla volta.** Il gateway tiene un solo processo `llama-server`; scegliere un altro modello lo ferma e avvia il nuovo (messaggio «Cambio modello…»). Il carico di Gemma/Qwen da disco caldo impiega secondi, a freddo decine [codice: CLAUDE.md, ~7 s con cache di pagina contro 60-90 s].
- **Scarico dopo inattività:** il gateway vede **tutte** le richieste (è l'unica porta, §6) e ferma il motore dopo `idle_minutes` (predefinito 10; 0 = mai). L'avvio successivo è trasparente: la prima richiesta attende il carico («Sto riaprendo il modello…»). `llama-server` ha una propria modalità di sleep nelle build recenti [ipotesi: non verificata], ma non ci si affida: è il gateway a decidere.
- **Memoria bassa:** se il sistema segnala pressione di memoria (macOS `kern.memorystatus`, Windows `LowMemoryResourceNotification`), il gateway scarica prima di essere ucciso [ipotesi, Fase 1].
- **Licenza:** la scheda di installazione mostra licenza e link e chiede accettazione **una volta per modello e dispositivo**, come su Android [codice].

---

## 6. Esposizione: gateway, manifest, WebView

### 6.1 Un gateway davanti al motore

```
 WebView (pagina https del server) ─fetch─┐
 CLI `eri` (Pi, provider eri-local) ──────┼─► gateway 127.0.0.1:<porta casuale>  ──► llama-server 127.0.0.1:<altra porta>
 (altre app locali: rifiutate senza token)┘     token Bearer, Host/Origin, CORS,         (--api-key diversa, mai
                                               timeout, idle, un solo modello            distribuita ad altri)
```

- Il **gateway è una piccola libreria Rust** (`eri-local-core`, circa 300-400 righe con `hyper`/`axum`), usata dall'app Tauri e da un binario sottile `eri-local` (per la CLI, §6.3). Fa: avvio/arresto/idle del motore, autenticazione, controllo `Host`, `Origin`, CORS e PNA, limite di richieste concorrenti, **inoltro in streaming** (SSE) di `/v1/chat/completions`, `/v1/models`, `/health`.
- **Perché non esporre `llama-server` direttamente:** non conosciamo la sua politica CORS/PNA [ipotesi], non vede l'«inattività» in modo affidabile, e una sola porta con un solo controllo di accesso è più facile da difendere.
- Ascolta **solo su `127.0.0.1`** (mai `0.0.0.0`); porta casuale a ogni avvio; `Host: 127.0.0.1:<porta>` obbligatorio (difesa da DNS rebinding); token da 256 bit nel file `run/token` (0600; su Windows ACL solo utente). Stesso schema, e stessa cura, dell'ascoltatore del login [codice: `docs/deploy/desktop-login.md`, «Threat model», punto 3].

### 6.2 File condiviso `~/.eri/local/local-models.json`

```json
{
  "schema": 1,
  "engine": { "build": "b…", "path": "engine/b…/llama-server", "backend": "metal" },
  "installed": [
    { "id": "gemma-4-26b-a4b-iq4xs", "catalog_version": "2026-11-24.1", "revision": "c099eb48…",
      "files": { "weights": "models/gemma-4-26b-a4b-iq4xs/….gguf", "mmproj": null },
      "context": 16384, "vision": false, "tools": true,
      "measured": { "tok_s": null, "prefill_tok_s": null, "at": null },
      "license_accepted": "2026-11-24" }
  ],
  "active": "gemma-4-26b-a4b-iq4xs",
  "idle_minutes": 10
}
```

`run/server.json` (scritto dal gateway quando è su, cancellato all'uscita) contiene `{pid, port, started, model, owner: "chat"|"brain"|"cli"}`; il **token non è nel manifest**, ha il proprio file. Chiunque lo avvii (app o CLI) prende un lock (`run/lock`); gli altri si agganciano. Il manifest è l'**unico** contratto tra app e CLI: versione di schema, campi solo aggiunti.

### 6.3 La CLI

- All'avvio `eri` legge `local-models.json`. Se c'è un modello installato registra un secondo provider **`eri-local`** accanto a `eri` (`pi.registerProvider`, API `openai-completions`) con `baseUrl: http://127.0.0.1:<porta>/v1` e il token del file. **`checkBaseUrl` lo accetta già** (loopback), il token passa `isValidToken` (token68) [codice]. Modello `input: ["text","image"]` se `vision`, `contextWindow` = contesto caricato **meno il margine** (`effectiveWindow`) [codice], `maxTokens` più basso del server, `reasoning` dal catalogo, `cost: 0`.
- Se il gateway non è su: `eri` lo avvia con `eri-local ensure-running --json` (processo staccato), poi attende `/health`. Se `eri-local` non c'è: messaggio chiaro («apri ERI Chat una volta» o `eri local install`, Fase 1: scarica il binario dalle release `desktop-v*`).
- Comandi nuovi (Fase 1): `eri local status|list|use <id>|stop`. Selezione in sessione: `/model` di Pi mostra «eri-local/<modello>» con il badge.
- **Gli strumenti sono quelli di Pi** (file, shell, web) con i **suoi cancelli di approvazione** [codice: SPEC §93, `eri-pi/core/policy`]: nulla di nuovo da progettare per la strada B nella CLI.
- Il server non è coinvolto: `eri` funziona anche senza login se c'è un modello locale (oggi senza login in modalità non interattiva esce con codice 4 [codice: `run.ts`]; con `eri-local` il codice 4 non scatta).

### 6.4 La WebView che parla a `http://127.0.0.1`

Il problema: la pagina è `https://<server>/chat.html`; il gateway è `http://127.0.0.1:<porta>`. Tre ostacoli: **contenuto misto**, **CORS**, **Private Network Access** (le richieste da un'origine pubblica verso una rete privata/loopback richiedono un preflight e, da Chrome 142 in poi [ipotesi: da riverificare], un permesso dell'utente).

| Opzione | Come | Pro | Contro |
|---|---|---|---|
| **1. `fetch` verso il gateway** (+ CORS stretto e token iniettato) | `initialization_script` (lo usiamo già per `not_found_guard` [codice: `lib.rs`]) mette `window.__ERI_LOCAL__ = {base, token}` **solo** nelle finestre del server; il gateway risponde al preflight con `Access-Control-Allow-Origin: <origine del server configurato>` (mai `*`), `Access-Control-Allow-Private-Network: true`, `Vary: Origin` | Nessuna capability, nessun IPC; streaming SSE nativo; stesso codice del client web per ogni modello OpenAI-compatibile | Contenuto misto/PNA **da verificare** su WKWebView e WebView2; il token è visibile al JS della pagina (è la fiducia che abbiamo nella pagina del server) |
| 2. Comandi Tauri (IPC) | `invoke('local_chat_stream')` con `Channel` | Il token non esce da Rust | **Richiede una capability per le pagine remote** — la regola esplicita del repo è il contrario («never add `remote.urls`», un XSS sul server otterrebbe IPC) [codice: `capabilities/setup.json`, README]. La capability dinamica a runtime (`add_capability`) esiste in Tauri 2 [ipotesi: non riletta]; comunque riapre la porta che abbiamo chiuso |
| 3. Schema URI personalizzato (`eri-local://`) | `register_asynchronous_uri_scheme_protocol` | Nessuna porta TCP | Risposte **non in streaming** (corpo intero) [ipotesi: da verificare]: la chat non scorrerebbe; su WebView2 diventa `http://eri-local.localhost`, di nuovo contenuto misto/CORS |
| 4. Il server fa da ponte (la pagina chiama il server, il server chiama il computer) | = Strada A | — | È un'altra architettura (§7), con tutti i suoi costi |

**Raccomandazione: opzione 1**, con una **prova obbligatoria in Fase 0** su un Mac e un PC Windows reali (non si può provare in CI). Cosa si sa e cosa no:

- **WebView2 (Chromium)**: `http://127.0.0.1` è «potenzialmente affidabile», quindi il contenuto misto non lo blocca [ipotesi, comportamento noto di Chromium]; PNA: il preflight sì, il prompt di permesso è la variabile [ipotesi].
- **WKWebView (WebKit)**: trattamento di `127.0.0.1` da `https` **non verificato**; WebKit è stato storicamente più rigido sul contenuto misto. Se blocca, il piano B è l'opzione 2 limitata a **un solo comando** `local_fetch` con capability **scoped all'origine del server** e **solo inferenza**; richiede una decisione del titolare perché cambia il modello di sicurezza (domanda 5).
- In ogni caso, il gateway **non fa nulla oltre l'inferenza**: nessuno strumento, nessun file. Il rischio residuo di un XSS sul server che «usa il modello locale» è quindi consumo di CPU e lettura dei prompt che esso stesso invia; non di dati del computer.

---

## 7. Strada A, strada B e la strada C

### 7.0 Quello che c'è oggi [codice]

- Il ciclo agente di ERI (orchestratore) gira **sul server** (`brain-assist/assist/orchestrator.py`). Gli strumenti del Brain (memorie, documenti, journal, CRM, task, casa) stanno lì; il client manda il testo e vede lo stream.
- Esiste già il meccanismo «**device_action**»: il server può chiedere al telefono di eseguire uno strumento *sul telefono* (timer, posizione) e **sospendere il turno finché non risponde** (`orchestrator.py`, SPEC §400). È il precedente della direzione server → client, ma per **strumenti**, non per il modello.
- Il registry dei modelli sa servire solo modelli **LiteLLM** (`WIRED = {"chat": ("litellm",), "code": ("litellm",)}` in `model_registry.py`): un modello che vive su un computer non è rappresentabile oggi.
- La CLI ha **già** un ciclo agente completo (Pi) con strumenti locali e approvazioni, e parla al server solo per il modello [codice: SPEC §93].
- Il piano di CLI remota (`2026-11-16-eri-cli-sync-remote-and-integration.md`, §2) prevede già un **WebSocket in uscita** della macchina verso brain-assist, token legato alla macchina, revocabile, opt-in. Lo stesso canale si riusa.

### 7.1 Strada B: modello locale, strumenti solo del computer

Cosa vede il modello: file, shell, web **del computer**; **niente Brain**.

- **CLI:** è già fatta nel senso importante: Pi con provider `eri-local` ha i suoi strumenti e i cancelli. Costo: il provider (§6.3). **Per questo la fase 1 parte dalla CLI.**
- **App desktop:** la pagina chat è del server e non ha IPC, quindi **non può** eseguire strumenti sul computer. In fase 1 la chat locale è **solo conversazione e visione** (testo, immagini incollate, allegati letti dal browser), senza strumenti. Chi vuole file e shell con il modello locale usa la CLI. È una limitazione onesta, non un dettaglio: la «B» completa nell'app richiederebbe un ciclo agente nel client con strumenti privilegiati, cioè esattamente la capability remota che il repo vieta.
- **Privacy:** massima. Nessuna richiesta lascia il computer; nessun token del server serve.
- **Limiti:** nessuna memoria personale, nessun documento, nessun task. Contesto 16-32k contro 122k del server.

### 7.2 Strada A: il server chiama il modello sul computer

Obiettivo: usare il Brain **completo** (tutti gli strumenti, cron, WhatsApp, app telefono) con il modello che gira sul Mac.

**A1: diretto via Tailscale.** Il server apre `https://<nome-macchina>.<tailnet>:<porta>` verso il gateway.
- Serve che il gateway ascolti su un'interfaccia tailnet (non loopback): **abbassa** la sicurezza del §6.1 (porta raggiungibile da tutta la rete privata), richiede TLS (certificato Tailscale) e un secondo token per dispositivo.
- Il server gira in un container Docker: la raggiungibilità dell'IP tailnet dal container **non è verificata** [ipotesi: il traffico esce via host, ma serve provarlo].
- Scoperta: ogni app comunica al server nome e porta alla registrazione; se il nome cambia, si rompe.
- Dipende dal fatto che *ogni* computer sia in Tailscale (nel nostro caso lo sono i Mac della seconda persona e del titolare; **Windows non verificato**).

**A2: canale in uscita dal computer (raccomandato per A).** L'app (o `eri-local`) apre un **WebSocket verso brain-assist**, autenticato con un **token di dispositivo** (lo stesso schema `app-<user>-eri-cli-<host>` già in uso [codice: SPEC §93.2, §94]), e annuncia `{device_id, label, models:[{id, context, vision, tools}]}`; heartbeat ogni 20 s.
- Il server **non apre nessuna connessione verso il computer**: niente porte, niente Tailscale richiesto, funziona dietro qualsiasi NAT, dalla rete di casa e fuori. Le uniche cose sulla rete sono quelle che l'app già fa (HTTPS in uscita verso il server).
- Il server tratta il computer come un **backend d'inferenza**: invia `{type:"infer", id, request}` (una richiesta `chat/completions` con messaggi, definizioni di strumenti e parametri), il computer risponde con chunk `delta` e un `done`. Le definizioni di strumento sono **dati** passati al modello; se il modello chiede una chiamata, torna al server come `tool_calls` e **la esegue il server**. **Il computer non esegue nulla che arrivi dal server**: l'app accetta solo il tipo `infer`, con schema validato (nessun URL, nessun percorso, nessuna stringa che diventa argv), limite di dimensione e di durata. Il server non può far eseguire comandi: ha un canale in cui entrano solo token.
- **Integrazione:** brain-assist espone un endpoint interno `/v1/internal/device-llm/<device_id>/v1/chat/completions` (che tiene il WebSocket e traduce), e **LiteLLM lo vede come un normale `openai/…` con `api_base` interno**. Così budget, alias, thinking-presets e registry restano com'erano; il registry guadagna un campo `device: <id>` e `available` calcolato dall'heartbeat (oggi il campo `available` esiste già per i modelli non cablati [codice: `model_registry.py`]).
- **Chi lo può usare:** il modello è visibile **solo al proprietario del dispositivo** (stesso criterio di BYOK: «un altro scope → 404» [codice: SPEC §73.2]). La seconda persona non vede il Mac del titolare e viceversa.

**Computer spento, in sospensione, offline.**
- Heartbeat assente per > 45 s → il modello passa a `available: false`, con motivo «Computer non raggiungibile» (nel selettore: voce grigia e badge «Locale · spento», come oggi per i modelli non disponibili [codice: SPEC §115.2]).
- Un turno già avviato su quel modello che perde il canale: **errore chiaro** («Il computer si è disconnesso a metà risposta»), con il testo parziale conservato e il pulsante «Riprova con il modello del server». **Nessun ripiego silenzioso:** una chat scelta come «solo locale» non deve finire sul modello del server di nascosto (violerebbe la promessa di privacy); un ripiego è una **scelta per modello** (`fallback: "ask"|"server"|"none"`, predefinito `ask`).
- Sospensione del Mac: il WebSocket cade; al risveglio l'app si ricollega con backoff. I processi pianificati del server (promemoria, briefing) **non** usano mai un modello da dispositivo (restano su modelli del server): un cron non può dipendere da un portatile.

**Latenza del tool-calling [ipotesi, da misurare].** Il cammino è server ↔ computer per ogni passo del ciclo. La rete è trascurabile; il costo vero è il **prefill**: gli schemi degli strumenti del server sono grandi (su Hermes erano ~14k token [codice: CLAUDE.md]; quelli di brain-assist non sono stati misurati qui). Un Mac con 12B-26B fa prefill nell'ordine di centinaia di tok/s [ipotesi] → **decine di secondi al primo messaggio**, poi `cache_prompt` rende i passi successivi economici *se il prefisso resta identico* (la stessa trappola di `reasoning_effort` descritta per il server [codice: CLAUDE.md]). Servono: set di strumenti ridotto per modelli locali, contesto massimo del dispositivo dichiarato nel registry (la logica `effectiveWindow` c'è già per la CLI [codice]), e condensazione automatica già esistente [codice: «condense»].

**Costo di A:** nuovo tipo di provider nel registry, endpoint relay, protocollo WebSocket con versioni, riconnessione, flusso di cancellazione, quota per dispositivo, UI di gestione dispositivi, test di integrazione che richiedono due peer. Stima 10-12 giorni, e *manutenzione permanente*.

### 7.3 Strada C (non richiesta, consigliata): ciclo sul client, strumenti del Brain da remoto

Il ciclo agente gira **sul computer** (nella CLI è Pi, già pronto); gli strumenti del Brain sono chiamati **come MCP sul server**, in uscita dal computer, con il token del dispositivo: il server espone già `mem0-mcp` (:8767) e `eri-coding-mcp` (:8768) con Bearer [codice: CLAUDE.md], e la CLI ha già login e token di dispositivo [codice: SPEC §94].

- Il **modello resta locale**; i dati del Brain che il modello vede vanno dal server al computer (come qualsiasi chat già fa) e **non** vanno a terzi.
- **Nessun canale in ingresso sul computer, nessun tunnel, nessun problema di sospensione**: se il computer dorme, nessuno lo cerca.
- Il server **non può** far eseguire nulla al computer, perché non lo chiama mai.
- Scelta degli strumenti: solo **lettura** all'inizio (`search_memories`, `search_documents`, `ask_brain`, `get_journal`, `list_tasks`…); scrittura con approvazione.
- Limite: non serve all'app desktop in fase 1 (la pagina web non ha il ciclo client-side), né a WhatsApp/telefono/cron. Per quelli, A.

### 7.4 Confronto e raccomandazione a fasi

| | **B** | **C** | **A1** | **A2** |
|---|---|---|---|---|
| Brain completo | no | sola lettura (poi scrittura) | sì | sì |
| Privacy del modello | locale | locale | locale; traffico server→computer | locale; canale in uscita |
| Porte aperte sul computer | nessuna (loopback) | nessuna | **sì, sulla rete privata** | nessuna |
| Funziona a computer spento | no (è il computer) | no | no | no (indisponibile, chiaro) |
| Funziona da telefono/WhatsApp/cron | no | no | sì (se acceso) | sì (se acceso) |
| Rischio sicurezza | minimo | basso | medio | basso |
| Stima | in Fase 1 | ~5 gg | ~8 gg | ~11 gg |
| Dipendenze nuove | nessuna | login CLI | Tailscale su tutti | WS + registry device |

**Percorso raccomandato:**
1. **Fase 1: B.** CLI con provider `eri-local` + app con chat locale senza strumenti. Zero rischio nuovo, valore subito, offline.
2. **Fase 2: C** nella CLI (Brain in lettura da un ciclo locale). Costo basso, grande valore per «modello locale con la mia memoria».
3. **Fase 3: A2**, solo se emerge la necessità di usare il modello del Mac da telefono/WhatsApp/web o di far lavorare gli agenti del server su di esso. Fino ad allora il costo di manutenzione non è giustificato. **A1 non si fa** (porta aperta, dipendenza da Tailscale ovunque).

---

## 8. Integrazione UI

### 8.1 Dove stanno le impostazioni (regola di ERI)

La regola del titolare del 27/10 (SPEC §182.1) è: *le impostazioni che sono una scelta della persona stanno sul server e si modificano sul web; **ma quelle legate al dispositivo restano sul dispositivo** e il web le può elencare in sola lettura per dispositivo*. I modelli locali sono per definizione **legati al computer** (file, RAM, disco, motore): per questo il pannello **non** è una pagina del sito. Ma non si scrive «solo nell'app» in silenzio:

- **Pannello «Modelli locali»** = finestra del **desktop**, pagina HTML inclusa nell'app (`ui/`, accanto a `setup`), con **capability propria e stretta** (`models`: `local_hardware`, `local_catalog`, `local_install`, `local_remove`, `local_use`, `local_status`), come `setup.json` [codice]. Aperta da: menu dell'app («Modelli locali…», ⌘⇧M), icona nel tray, e dal selettore di chat («Gestisci modelli locali»).
- **Sito web, Impostazioni → Chat e modelli** (IA a 6 pagine [codice: `2026-11-18-settings-information-architecture.md`]): una riga «Sui tuoi computer» in **sola lettura**, che riusa `PUT /v1/app/settings/devices/{device_id}` (campi `local` scalari, già previsto per ogni app [codice: SPEC §182.2]): `local_models_installed: 2`, `local_model_active: …`, `local_model_ready: true`. Con «Dimentica» come per i telefoni. Così il titolare vede da dove arriva un badge «Locale» senza che il server sappia altro.
- **Non** si cambia il testo di sistema o i prompt: restano in inglese [codice: SPEC §182.1].

### 8.2 Contenuto del pannello

1. **Il tuo computer**: «Mac con chip Apple M3, 24 GB, 41 GB liberi, a rete elettrica». Se la rilevazione è incerta (§3.2) lo dice e mostra il valore usato.
2. **Consigliati per te** (max 3, con una sola «scelta consigliata»): nome, dimensione, «circa N token/s» (dichiarata come stima fino alla prima misura), capacità (visione, strumenti, lingue), licenza. Un modello che non entra compare in «Altri» **con il motivo** («servono 17 GB, ne hai 15,8 disponibili per la GPU»).
3. **Installati**: stato, «Usa», «Rimuovi», «Prova» (una domanda con misura di velocità).
4. **Avanzate**: cartella, minuti di inattività, contesto, «Vulkan/CUDA» (Windows), «Esporta registro».
5. **Avviso di licenza** prima di ogni primo download; **riepilogo di ciò che si scarica** (dimensione, host).

### 8.3 Selettore di modello in chat

`ModelLocation.LOCAL` esiste già come valore («`local` (on-device) is not derived from a registry row … a future desktop app has its own on-device models») [codice: SPEC §115.1, `mem0-dashboard/js/chat/models.js`]. La pagina, se trova `window.__ERI_LOCAL__`, **aggiunge** una riga «Gemma 4 26B-A4B · Locale» costruita dal gateway (`/v1/models`), con il badge colore già previsto, e un indicatore «si sta caricando» quando il motore è spento. Nessun testo descrittivo, in linea con la regola «una riga, un'etichetta» (§115). Le strutture Android (`CodeModelInfo.location()`) e web (`modelLocation()`) non cambiano.

### 8.4 Dove finiscono le conversazioni locali

Una chat con il modello locale ha un vincolo: **non** deve toccare il server a meno che la persona lo chieda. Due scelte:
- (predefinita) **solo sul dispositivo**: nella WebView, `IndexedDB` della pagina (l'archivio dati della WebView è già condiviso fra le finestre dell'app [codice: README]); non compare nella cronologia delle altre app.
- opzionale **«Sincronizza con la cronologia»**: pubblica i turni con l'endpoint esistente `offline-turns` (`POST /v1/history/conversations/{cid}/offline-turns`, «salvati così come sono, mai rieseguiti» [codice: SPEC §16.9]) già fatto per la chat offline del telefono.
È una decisione di prodotto (domanda 3).

---

## 9. Costi, rischi, test

### 9.1 Cosa si prova in CI (Linux, `cargo test --locked`, `node --test`)

- Funzioni pure: `recommend(Hardware, Catalog)`, la formula del budget, la riduzione del contesto, il confronto di versioni del catalogo — con **fixture** (Mac 8/16/24/32/64 GB, PC con 8/12/16/24 GiB di VRAM, solo CPU, disco pieno, batteria).
- Verifica firma Ed25519 e rifiuto di: firma errata, catalogo scaduto, versione più vecchia, URL fuori dall'elenco, `launch` con flag non consentiti, sha256 diverso.
- Downloader contro un server HTTP locale finto: ripresa (`Range`), ETag cambiato, disco pieno, hash errato, interruzione a metà.
- **Gateway** contro un motore finto (un piccolo server che risponde in SSE): token mancante, `Host` sbagliato, `Origin` estraneo, preflight CORS/PNA, streaming, idle, un solo modello, ripartenza dopo un crash.
- Provider della CLI (`eri-pi/core`): registrazione di `eri-local`, contesto effettivo, assenza di login, URL loopback.
- Il manifest: lettura da parte di CLI e app, migrazione, scrittura atomica, lock.
- Il test di **tool-calling d'ingresso** (§4.3) è una suite dati (prompt → chiamata attesa) che si lancia sul Mac del titolare, non in CI.

### 9.2 Cosa serve macchina reale (solo Mac/Windows)

- Metal/Vulkan/CUDA: caricamento, velocità, memoria reale, `--list-devices`.
- **WKWebView e WebView2**: contenuto misto, CORS/PNA, streaming (§6.4). È **il** rischio principale della Fase 1b.
- Firma ad-hoc del motore su macOS arm64, esecuzione senza quarantena; Defender/SmartScreen su Windows con un `llama-server.exe` scaricato.
- Sospensione/risveglio, batteria, disco quasi pieno, rete a consumo.
- Il flusso di installazione con 8 GB di RAM (macchina vera o con un limite simulato).
- Il sistema di rilascio dei desktop esiste solo manuale/tag [codice: `desktop-release.yml`: «CI is for producing installers»]: i test Rust dell'app si lanciano in locale (`cargo test --locked`, README). Il nuovo crate `eri-local-core` **non** dipende da Tauri, così i suoi test girano in CI Linux normale.

### 9.3 Dimensione degli installer e licenze

- **Installer desktop:** invariati (il motore e i modelli si scaricano a richiesta). La cartella dati cresce di 3-30 GB per modello.
- Aggiunte al binario: `hyper`/`axum`, `ed25519-dalek`, `sysinfo`, `windows` — qualche MB in più [ipotesi]; `ureq` c'è già [codice].
- **Licenze:** il motore è MIT [rete]; i sette modelli sono Apache-2.0 [rete] e **non sono ridistribuiti da noi** (li scarica la persona da Hugging Face), come per Gemma su Android [codice: `docs/legal/licensing-notes.md`, riga «Gemma 4 on-device»]. Va aggiornato `THIRD_PARTY_NOTICES.md` (motore, e le righe dei modelli). Il repo è AGPL-3.0-only [codice]: nessun conflitto, perché il motore è un processo separato e la sua licenza è permissiva. **Da rileggere la scheda di ogni modello prima di ogni uscita**, come si fa già per Gemma [codice: stessa nota].

### 9.4 Rischi principali

| Rischio | Impatto | Mitigazione |
|---|---|---|
| WKWebView blocca `fetch` verso loopback | Chat locale da pagina web non funziona su macOS | Prova in Fase 0; piano B: comando IPC unico e scoped (domanda 5) |
| Binario non firmato bloccato (Gatekeeper arm64 / Defender) | Il motore non parte | Firma ad-hoc dopo il download; nessuna quarantena; documentazione; eventuale firma vera = costo |
| Stime di velocità/memoria sbagliate | Si propone un modello che non regge | Budget prudente, margine 20%, misura alla prima prova, «Prova» prima di «Usa» |
| Compromissione del server → eseguibile malevolo | Esecuzione di codice sul computer | **Catalogo firmato con chiave offline**, chiave pubblica nell'app, lista consentita di flag/host |
| Una build di llama.cpp regredisce | Modelli che non partono | Build **fissata** nel catalogo, rollback alla precedente |
| Altri processi sul computer usano il gateway | Consumo di risorse/lettura prompt | Token 256 bit, `Host`/`Origin`, 127.0.0.1, porta casuale |
| Il contesto locale (16-32k) rompe i prompt del server (122k) | Risposte troncate | Contesto effettivo nel manifest/registry, condensazione automatica |
| Qualità del modello in italiano non adeguata | Delusione | Scheda di ingresso con domande reali; etichetta onesta «piccolo, può sbagliare» sui modelli 1-3 |
| Costi di banda/spazio | Download di 20+ GB | Avviso prima, ripresa, «solo Wi-Fi» |

---

## 10. Piano a fasi

Giorni di lavoro di una persona (o di un agente con revisione), **stime**, senza attese di revisione e senza il tempo per i rilasci.

| Fase | Contenuto | Giorni |
|---|---|---|
| **0. Prove** | Su un Mac M3 24 GB: `llama-server` pinnato, i modelli 3-5 (tok/s, prefill, memoria, `--list-devices`, KV per 1k token, tool-calling con `eri`); firma ad-hoc/quarantena; `fetch` da pagina https a loopback in WKWebView; stessa cosa su un PC Windows (WebView2, Defender, Vulkan). Risultato: numeri reali per il catalogo e la decisione sul §6.4. Nessun codice di prodotto | **3** |
| **1. Core + CLI (strada B)** | Crate `eri-local-core` (hardware, raccomandazione, catalogo+firma, downloader, supervisore, gateway), binario `eri-local`, manifest condiviso, script `local_catalog.py`, provider `eri-local` nella CLI + `eri local …`, test CI. Doc e nota licenze | **8** |
| **1b. Desktop** | Finestra «Modelli locali» con capability stretta, iniezione `__ERI_LOCAL__`, riga nel selettore (web), chat locale senza strumenti, storia locale/sincronizzazione, report stato a SPEC §182 (sola lettura nel sito), stringhe it/en | **6** |
| **2. Strada C** | Nella CLI: strumenti del Brain in lettura via MCP verso il server con token di dispositivo; approvazioni per la scrittura; regole per il set ridotto di strumenti | **5** |
| **3. Strada A2** | Canale WebSocket, relay `/v1/internal/device-llm`, registry `device`, disponibilità/heartbeat, errori, UI dispositivi, test d'integrazione, quote | **11** |

Totale fino alla 1b: **~17 giorni**; con C: ~22; con A2: ~33. **Servono dal titolare:**

- una serata sul Mac M3 per la Fase 0 e un PC Windows per i test (e la seconda persona, con il suo Mac, per un collaudo vero);
- la **chiave di firma del catalogo** (generata sul suo computer, la pubblica va nell'app);
- le decisioni della §11;
- nessun account Hugging Face né chiavi API (i file sono pubblici [rete]);
- la scelta su una eventuale firma vera di macOS/Windows (costi, §11 domanda 4).

---

## 11. Domande aperte (6)

1. **Firma e chiave del catalogo.** *Raccomando:* firma Ed25519 con chiave offline del titolare, due chiavi accettate, motore **dentro** la busta firmata; senza questo non si scarica un eseguibile. Alternativa (solo sha256 dal server) rifiutata.
2. **Quando fare A.** *Raccomando:* B adesso, C subito dopo, **A2 solo su un bisogno concreto** (usare il modello del Mac da telefono/WhatsApp/cron). A1 mai.
3. **Le chat locali restano sul computer o si sincronizzano?** *Raccomando:* **solo sul computer** per impostazione predefinita (coerente con la privacy), con interruttore «sincronizza con la cronologia» per chi lo vuole, riusando `offline-turns`.
4. **Firma vera dei binari (Apple Developer ID, certificato Windows)?** *Raccomando:* non ora. Firma ad-hoc e nessuna quarantena sul motore; rivalutare se la Fase 0 mostra blocchi di Defender o se il prodotto esce dalla cerchia di casa. È un costo ricorrente e un'identità legale, quindi decide il titolare.
5. **Se WKWebView blocca `fetch` verso loopback, accettiamo un comando IPC unico per le pagine del server?** *Raccomando:* sì, **solo** se la prova lo rende inevitabile, con una capability a un solo comando (`local_fetch`), limitata all'origine configurata e **solo inferenza**; altrimenti si rinuncia alla chat locale sulla WebView di macOS e si dice chiaramente.
6. **Vulkan o CUDA di serie su Windows NVIDIA?** *Raccomando:* **Vulkan** (un archivio, nessun runtime, nessuna dipendenza di driver) e CUDA come opzione avanzata; decisione definitiva dopo il confronto in Fase 0 (se CUDA fosse molto più veloce, si propone nel pannello, non si impone).

---

## Appendice. Cosa è stato verificato, e come

**Nel codice (lettura di `main` a `06f57a06`):** `apps/eri-desktop` (`lib.rs`, `config.rs`, `README.md`, capability `setup.json`, `Cargo.toml`, `tauri.conf.json`, `entitlements.plist`, workflow di rilascio); `eri-pi/core/src/provider.ts` e `eri-pi/cli/src/{run,store}.ts`; `brain-assist/assist/model_registry.py`; SPEC §73, §93, §115, §182, §200 e §16.9; `docs/design/` (CLI remota, IA delle impostazioni, parità iOS/Android); `docs/legal/licensing-notes.md`; il catalogo locale Android (`LocalModelCatalog.kt`); il piano `_plans/ios-android-parity-20261124.md` (dove il modello on-device è «n/a su iOS»).

**In rete il 2026-11-24:** Hugging Face (elenco file con byte e `lfs.oid`, revisione `sha`, licenza e `gated` dei repo elencati al §4.4; elenco dei modelli Qwen3.8 e Gemma 4; licenza e dimensione di Flash-Next); `ggml-org/llama.cpp` (licenza MIT del file `LICENSE`; ultima build `b12676`, pre-release del giorno, e nomi degli archivi per macOS/Windows); ricerche web per MTP in llama.cpp (PR #22673, solo dai risultati), Ollama, Mistral.

**Non verificato:** velocità, qualità in italiano, memoria reale, KV per token; dimensione degli archivi del motore; esecuzione del binario senza firma su macOS/Windows; comportamento di WKWebView/WebView2 su loopback e PNA; limite di memoria GPU di macOS per 24 GB; raggiungibilità dell'IP tailnet dal container del server; licenze/GGUF attuali di Llama, Phi, Ministral; scelta del crate per la batteria; schema del WebSocket (A2). Tutto questo è scritto come **[ipotesi]** e la Fase 0 è fatta per scioglierlo.

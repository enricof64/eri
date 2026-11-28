# Generazione di immagini (`generate_image`)

ERI può disegnare un'immagine su richiesta («disegnami un faro al tramonto»). La funzione è
**spenta di default** e **indipendente dal modello**: ERI chiama l'API Immagini compatibile
OpenAI (`POST {base}/images/generations`) dell'alias di modello che scegli, di norma tramite
LiteLLM. Un modello locale, un'API cloud con la tua chiave o altro che parli quell'API vanno
allo stesso modo; nessun provider è cablato. Contratto: SPEC §711.

## Accenderla

In `brain-assist.env` (vedi [configuration.it.md](configuration.it.md)):

```
IMAGE_GEN=on
IMAGE_MODEL=local-image        # l'alias di modello di LiteLLM
# IMAGE_GEN_USERS=             # vuoto = solo il proprietario; altrimenti CSV di user id
```

Finché non sono impostati entrambi lo strumento non viene offerto e il prompt non cambia. Lo
strumento è offerto solo alle persone in `IMAGE_GEN_USERS` (default: il proprietario); nessun
altro lo ha finché l'amministratore non lo nomina. La riga «Generazione immagini» nelle funzioni
del server della dashboard mostra se è attiva, l'alias e se l'ultimo uso è riuscito; è in sola
lettura, come le altre: si imposta nell'ambiente del server.

L'immagine compare nella conversazione come artifact HTML (un `<img>` con data URI) con una
didascalia che dice che è generata dall'IA e riporta il prompt. Nel compositore delle app, «+» → «Genera immagine» trasforma il messaggio successivo in una richiesta di immagine, con scelta del modello (SPEC §712); compare solo per chi può usare la funzione. Il salvataggio usa il download normale dell'artifact (un file `.html`); «rifalla con
un'altra composizione» è il tasto rigenera.

## Limiti e sicurezza

| Variabile | Default | Cosa |
|---|---|---|
| `IMAGE_GEN_MAX_PER_HOUR` | 0 (nessun limite) | immagini per persona all'ora; 0 = illimitato. Modificabile anche dalla dashboard, Sistema → Istanza → «Immagini per persona all'ora» (l'ambiente prevale sul valore salvato) |
| `IMAGE_MODELS` | vuoto | alias immagine aggiuntivi che la persona può scegliere nella modalità «Genera immagine» del compositore, CSV; `IMAGE_MODEL` resta sempre il predefinito. Fuori da questo elenco non si accetta nulla |
| `IMAGE_MODELS_PAID` | vuoto | quali di quegli alias sono a pagamento: il compositore li etichetta «a pagamento» e chiede prima un sì (gli alias dei modelli a pagamento di ERI lo sono comunque) |
| `IMAGE_GEN_TIMEOUT_S` | 300 | attesa del backend; la prima immagine può includere il caricamento del modello e lo scarico di quello di tutti i giorni (2-3 minuti) |
| `IMAGE_GEN_MAX_BYTES` | 8 MiB | immagine più grande accettata |
| `IMAGE_GEN_FORMATS` | png,jpeg,webp | controllati sui byte, non su ciò che dichiara il backend |
| `IMAGE_GEN_URL_HOSTS` | vuoto | host in più da cui scaricare una risposta `url`; l'host del backend è sempre ammesso, niente redirect, stesso tetto di dimensione |

Si genera una immagine alla volta. La riga di audit (`brain-assist.image_gen`) ha persona, alias,
dimensione, `n`, la **lunghezza** del prompt, l'esito e il tempo: mai il testo del prompt.

Un alias a pagamento (registrato fra i modelli a pagamento di ERI, o marcato `IMAGE_GEN_PAID=1`
per un alias cloud noto solo a LiteLLM) chiede un «sì» della persona in un messaggio successivo,
passa dal budget dei modelli a pagamento (`ensure_budget`) e registra l'uso se il provider
riporta i token. I prezzi fissi per immagine non sono modellati: come tetto duro usa il
`max_budget` di LiteLLM su quell'alias.

## Backend locale: Qwen-Image-2.1 con stable-diffusion.cpp dietro llama-swap

Scelto perché è piccolo (7 B) e `sd-server` ha un endpoint compatibile OpenAI. Qualsiasi altro
modello d'immagini dietro la stessa API è solo un altro alias.

### File (verificati sui README il 27/11/2026)

Il GGUF di questo modello è solo il denoiser: servono tre file
([unsloth/Qwen-Image-2.1-GGUF](https://huggingface.co/unsloth/Qwen-Image-2.1-GGUF);
[guida di stable-diffusion.cpp](https://github.com/leejet/stable-diffusion.cpp/blob/master/docs/models/qwen_image_2.1.md)):

| Componente | File | Peso | Opzione `sd-server` |
|---|---|---|---|
| denoiser | `qwen-image-2.1-Q4_K_M.gguf` (o `Q8_0`, 7,6 GB) da [unsloth/Qwen-Image-2.1-GGUF](https://huggingface.co/unsloth/Qwen-Image-2.1-GGUF) (anche [leejet/Qwen-Image-2.1-GGUF](https://huggingface.co/leejet/Qwen-Image-2.1-GGUF)) | 4,2 GB | `--diffusion-model` |
| VAE | `vae/qwen_image_2.1_vae_bf16.safetensors` da [unsloth/Qwen-Image-2.1-FP8](https://huggingface.co/unsloth/Qwen-Image-2.1-FP8) (il VAE di Qwen-Image / Wan 2.2 **non** è compatibile) | piccolo | `--vae` |
| text encoder | `Qwen3-VL-8B-Instruct-UD-Q4_K_XL.gguf` da [unsloth/Qwen3-VL-8B-Instruct-GGUF](https://huggingface.co/unsloth/Qwen3-VL-8B-Instruct-GGUF) | ~5 GB | `--llm` |

La scheda del modello dà la licenza `qwen-research` («other»): leggila e decidi; ERI non ne
dipende.

### Voce llama-swap (esempio, non provato qui)

```yaml
models:
  local-image:
    ttl: 120                     # corto: la GPU torna al modello di tutti i giorni
    cmd: >
      /app/sd-server --listen-ip 127.0.0.1 --listen-port ${PORT}
      --diffusion-model /models/qwen-image-2.1/qwen-image-2.1-Q4_K_M.gguf
      --vae /models/qwen-image-2.1/qwen_image_2.1_vae_bf16.safetensors
      --llm /models/qwen-image-2.1/Qwen3-VL-8B-Instruct-UD-Q4_K_XL.gguf
      --diffusion-fa --offload-to-cpu
    proxy: http://127.0.0.1:${PORT}
    checkEndpoint: /v1/models

groups:
  everyday:                      # il tuo gruppo: con swap:true si scarica uno quando serve l'altro
    swap: true
    exclusive: false
    members: [<i tuoi modelli di tutti i giorni>, local-image]
```

llama-swap instrada `/v1/images/generations` dal campo `model`. Con `swap: true` chiedere
`local-image` scarica il modello di tutti i giorni, che la prossima battuta di chat ricarica
(da secondi a un minuto): per questo il timeout di default è lungo. Usa l'immagine llama-swap che
include stable-diffusion.cpp, oppure compila `sd-server` (CUDA); controlla le opzioni con
`sd-server --help` della tua build.

### Alias LiteLLM

```yaml
model_list:
  - model_name: local-image          # i nomi `eri*` sono riservati al modello dell'ERI Brain
    litellm_params:
      model: openai/local-image      # llama-swap parla l'API Immagini OpenAI
      api_base: http://llama-swap:8080/v1
      api_key: none
    model_info:
      mode: image_generation
```

### Cosa supporta `sd-server` su questo endpoint

Campi documentati: `prompt`, `n`, `size` (`LxA`), `output_format`; risposta `data[].b64_json`.
`seed` **non** è un campo documentato dell'endpoint OpenAI (passa da `sd_cpp_extra_args` dentro il
prompt): se il backend lo rifiuta (HTTP 400/422) ERI riprova senza e dice al modello che il seed è
stato ignorato; se lo ignora in silenzio, i risultati semplicemente non sono ripetibili.

## Un modello cloud a pagamento nel selettore

Il selettore di «Genera immagine» elenca esattamente i modelli che abiliti e segna «a pagamento»
quelli a consumo. Per aggiungerne uno cloud servono tre passi (nessuna chiave entra mai in ERI):

1. **Alias LiteLLM** (config del tuo gateway, con la tua chiave del provider come segreto
   LiteLLM o riferimento `os.environ/...`). L'alias deve essere un modello d'immagini:

   ```yaml
   model_list:
     - model_name: cloud-image               # un nome qualsiasi che non sia `eri*`
       litellm_params:
         model: <provider>/<modello-immagini>   # il modello d'immagini del provider, come lo chiama LiteLLM
         api_key: os.environ/<VARIABILE_CHIAVE_PROVIDER>
         max_budget: 5                       # tetto rigido, vedi sotto
         budget_duration: 30d
       model_info:
         mode: image_generation
   ```

2. **Dillo a ERI**: nella dashboard, Sistema → Istanza → «Generazione immagini», oppure in
   `brain-assist.env` (l'ambiente vince sulla dashboard):

   | Impostazione (dashboard / env) | Valore |
   |---|---|
   | Modello immagini predefinito / `IMAGE_MODEL` | `local-image` (lascia il locale come predefinito) |
   | Altri modelli immagine / `IMAGE_MODELS` | `cloud-image` |
   | Modelli immagine a pagamento / `IMAGE_MODELS_PAID` | `cloud-image` |

   `IMAGE_GEN=on` deve essere acceso (solo ambiente). Si accettano solo gli alias qui nominati:
   qualunque altro inviato dall'app o dal modello viene rifiutato.
3. Se il provider risponde con un `url` di download invece dei byte, aggiungi il suo host a
   `IMAGE_GEN_URL_HOSTS`; se rifiuta `response_format`: `IMAGE_GEN_RESPONSE_FORMAT=none`.

Come va un'immagine a pagamento: la persona sceglie il modello (segnato «a pagamento») e invia il
prompt; ERI **non** la disegna, mostra una scheda Sì/No con il nome dell'alias. Solo il «sì»
nel messaggio successivo la genera. Se l'alias è registrato anche come modello a pagamento di ERI
(Modelli → provider a pagamento) vale il suo budget mensile e l'uso viene registrato; un alias
noto solo a LiteLLM non ha un prezzo per immagine in ERI, quindi imposta `max_budget` sull'alias
LiteLLM come tetto rigido. La stessa conferma vale su web, desktop e telefoni.

Per saltare LiteLLM: `IMAGE_BASE_URL` (e `IMAGE_API_KEY`); la chiave di LiteLLM non viene mai
inviata a un'altra base. `IMAGE_GEN_PAID=1` segna ancora come a pagamento `IMAGE_MODEL`.

## Non verificato su questo hardware (2x RTX 5060 Ti 16 GB)

Nulla di questo documento è stato eseguito sul server; la modifica nel repository è provata solo
con un backend finto. Da verificare:

- VRAM e velocità di Qwen-Image-2.1 Q4_K_M + text encoder Q4 + VAE (stima 10-12 GB su una scheda a
  1024x1024: una stima, non una misura), se convive con `qwen38-27b` o deve sfrattarlo come sopra;
  supporto Blackwell (sm_120) della build CUDA di stable-diffusion.cpp.
- Secondi per immagine, e se 1344x768 / 768x1344 rendono come 1024x1024.
- Lo YAML di llama-swap e il blocco LiteLLM sopra (nomi dei campi dalla documentazione dei progetti).
- Se `sd-server` ignora o rifiuta i campi sconosciuti `response_format`/`seed`.
- Nemotron-Labs-Image-30B (autoregressivo, solo vLLM, senza quantizzazioni) non è supportato.

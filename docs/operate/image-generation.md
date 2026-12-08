# Image generation (`generate_image`)

ERI can draw a picture when asked ("draw me a lighthouse at dusk"). The feature is **off by
default** and **backend-independent**: ERI calls the OpenAI-compatible Images API
(`POST {base}/images/generations`) of a model alias you choose, normally through LiteLLM. A
local model, a cloud API with your own key or anything else that speaks that API works the same;
no provider is hard-wired. Contract: SPEC §711.

## Turn it on

In `brain-assist.env` (see [configuration.md](configuration.md#brain-assist-image-generation-spec-711)):

```
IMAGE_GEN=on
IMAGE_MODEL=local-image        # the LiteLLM model alias
# IMAGE_GEN_USERS=             # empty = the installation's owner only; CSV of user ids otherwise
```

Until both are set the tool is not offered and nothing changes in the prompt. Only the people
in `IMAGE_GEN_USERS` (default: the owner) are offered the tool; nobody else gets it unless the
administrator names them. The server functions row «Generazione immagini» in the dashboard
(System, services) shows whether it is on, the alias and whether the last use worked. It is
read-only: like the other server functions it is set in the server's environment.

The picture appears in the conversation as an HTML artifact (an `<img>` with a data URI) with a
caption that says it is AI-generated and shows the prompt. In the apps' composer, «+» → «Generate image» turns the next message into a picture request with a model picker (SPEC §712); it appears only for the people who may use the function.
Saving goes through the artifact's normal download (an `.html` file); asking ERI "again, with a
different composition" is the regenerate button.

## Limits and safety

| Variable | Default | What |
|---|---|---|
| `IMAGE_GEN_MAX_PER_HOUR` | 0 (no limit) | images per person per hour; 0 = unlimited. Also editable in the dashboard, System → Instance → «Images per person per hour» (the environment wins over the saved value) |
| `IMAGE_MODELS` | empty | extra image aliases a person may choose in the composer's «Generate image» mode, CSV; `IMAGE_MODEL` is always the default. Nothing outside this list is ever accepted |
| `IMAGE_MODELS_PAID` | empty | which of those aliases are billed: the composer labels them «paid» and asks for a yes first (aliases of ERI's paid models are paid anyway) |
| `IMAGE_GEN_TIMEOUT_S` | 300 | wait for the backend; the first picture may include loading the model and unloading the everyday one (2-3 minutes) |
| `IMAGE_GEN_MAX_BYTES` | 8 MiB | largest accepted image |
| `IMAGE_GEN_FORMATS` | png,jpeg,webp | checked on the bytes, not on what the backend claims |
| `IMAGE_GEN_URL_HOSTS` | empty | extra hosts a `url` answer may be downloaded from; the backend's own host is always allowed, no redirects, same size cap |

One generation runs at a time. The audit log line (`brain-assist.image_gen`) has the person,
alias, size, `n`, the **length** of the prompt, the outcome and the time: never the prompt text.

A paid alias (registered in ERI's paid models, or flagged `IMAGE_GEN_PAID=1` for a cloud alias
only LiteLLM knows) needs the person's "yes" in a later message, goes through the paid budget
(`ensure_budget`) and records usage when the provider reports tokens. Flat per-image prices are
not modelled: use LiteLLM's own `max_budget` on that alias as the hard stop.

## Local backend: Qwen-Image-2.1 with stable-diffusion.cpp behind llama-swap

Chosen because it is small (7 B diffusion transformer) and `sd-server` has an OpenAI-compatible
endpoint. Any other image model behind the same API is just another alias.

### Files (verified against the READMEs on 2026-11-27)

A GGUF of this model is the denoiser only, so three files are needed
([unsloth/Qwen-Image-2.1-GGUF](https://huggingface.co/unsloth/Qwen-Image-2.1-GGUF) README;
[stable-diffusion.cpp model guide](https://github.com/leejet/stable-diffusion.cpp/blob/master/docs/models/qwen_image_2.1.md)):

| Component | File | Size | `sd-server` flag |
|---|---|---|---|
| denoiser | `qwen-image-2.1-Q4_K_M.gguf` (or `Q8_0`, 7.6 GB) from [unsloth/Qwen-Image-2.1-GGUF](https://huggingface.co/unsloth/Qwen-Image-2.1-GGUF) (also [leejet/Qwen-Image-2.1-GGUF](https://huggingface.co/leejet/Qwen-Image-2.1-GGUF)) | 4.2 GB | `--diffusion-model` |
| VAE | `vae/qwen_image_2.1_vae_bf16.safetensors` from [unsloth/Qwen-Image-2.1-FP8](https://huggingface.co/unsloth/Qwen-Image-2.1-FP8) (the older Qwen-Image / Wan 2.2 VAE does **not** fit) | small | `--vae` |
| text encoder | `Qwen3-VL-8B-Instruct-UD-Q4_K_XL.gguf` from [unsloth/Qwen3-VL-8B-Instruct-GGUF](https://huggingface.co/unsloth/Qwen3-VL-8B-Instruct-GGUF) | ~5 GB | `--llm` |

The model card lists the licence as `qwen-research` ("other"): read it and decide; ERI does not
depend on it.

### llama-swap entry (example, not tested here)

```yaml
models:
  local-image:
    ttl: 120                     # short: the GPU goes back to the everyday model
    cmd: >
      /app/sd-server --listen-ip 127.0.0.1 --listen-port ${PORT}
      --diffusion-model /models/qwen-image-2.1/qwen-image-2.1-Q4_K_M.gguf
      --vae /models/qwen-image-2.1/qwen_image_2.1_vae_bf16.safetensors
      --llm /models/qwen-image-2.1/Qwen3-VL-8B-Instruct-UD-Q4_K_XL.gguf
      --diffusion-fa --offload-to-cpu
    proxy: http://127.0.0.1:${PORT}
    checkEndpoint: /v1/models

groups:
  everyday:                      # your existing group: swap:true unloads one when the other is asked
    swap: true
    exclusive: false
    members: [<your everyday models>, local-image]
```

llama-swap routes `/v1/images/generations` by the `model` field; its README lists the endpoint
and `sd-server` support. With `swap: true` asking for `local-image` unloads the everyday model
and the next chat turn reloads it (seconds to a minute): that is the reason for the long default
timeout. Use the llama-swap image that bundles stable-diffusion.cpp, or build `sd-server` (CUDA).
Check the flags with `sd-server --help` of the build you run.

### LiteLLM alias

```yaml
model_list:
  - model_name: local-image          # `eri*` names are reserved for the ERI Brain model
    litellm_params:
      model: openai/local-image      # llama-swap speaks the OpenAI Images API
      api_base: http://llama-swap:8080/v1
      api_key: none
    model_info:
      mode: image_generation
```

### What `sd-server` supports on this endpoint

Its documented fields are `prompt`, `n`, `size` (`WxH`), `output_format`; the answer is
`data[].b64_json`. `seed` is **not** a documented field of the OpenAI endpoint (it goes through
`sd_cpp_extra_args` inside the prompt): if the backend rejects it (HTTP 400/422) ERI retries
without it and tells the model the seed was ignored; if it silently ignores it, results simply
are not reproducible.

## Editing and replicating photos

Qwen-Image 2.1 (and its Turbo) is one model for generating and editing. For editing, `sd-server` needs the
Qwen3-VL vision projector next to the text encoder: `mmproj-Qwen3VL-8B-Instruct-F16.gguf` from
[Qwen/Qwen3-VL-8B-Instruct-GGUF](https://huggingface.co/Qwen/Qwen3-VL-8B-Instruct-GGUF) (1.1 GB), passed
as `--llm_vision`. Give the editing block its own llama-swap entry (same weights, same group as the
generation block, so only one is loaded) and its own LiteLLM alias with `mode: image_edit`:

```yaml
  qwen-image-edit:
    unlisted: true
    ttl: 120
    cmd: >-
      /opt/beellama/sd-server --listen-ip 127.0.0.1 --listen-port ${PORT}
      --diffusion-model /models/qwen-image/qwen-image-2.1-turbo-Q8_0.gguf
      --vae /models/qwen-image/qwen_image_2.1_vae_bf16.safetensors
      --llm /models/qwen-image/Qwen3-VL-8B-Instruct-UD-Q4_K_XL.gguf
      --llm_vision /models/qwen-image/mmproj-Qwen3VL-8B-Instruct-F16.gguf
      --flash-attn on --steps 8 --cfg-scale 1.0 --sampling-method euler --sigmas qwen-image-2.1-turbo
    checkEndpoint: /v1/models
```

```yaml
  - model_name: local-image-edit
    litellm_params: {model: "openai/qwen-image-edit", api_base: "http://llama-swap:8080/v1", api_key: "none"}
    model_info: {mode: image_edit}
```

Then `IMAGE_EDIT_MODEL=local-image-edit`. If your LiteLLM keys list their allowed models, add the alias to
the key ERI uses. The photo is sent as multipart `image[]`; a single `image` field is read by `sd-server`
as an init image and fails on this model. Measured on 2 × RTX 5060 Ti: a 768×768 edit in about 15 s
including the model load.

## A paid cloud model in the picker

The composer's «Generate image» picker lists exactly the models you enable, and marks the billed
ones «paid». To add a cloud model, three steps (no key ever goes in ERI):

1. **LiteLLM alias** (your gateway config, with your own provider key as a LiteLLM secret or
   `os.environ/...` reference). The alias must be an image model:

   ```yaml
   model_list:
     - model_name: cloud-image               # any name that is not `eri*`
       litellm_params:
         model: <provider>/<image-model>     # the provider's image model, as LiteLLM names it
         api_key: os.environ/<YOUR_PROVIDER_KEY_VAR>
         max_budget: 5                       # hard stop, see below
         budget_duration: 30d
       model_info:
         mode: image_generation
   ```

2. **Tell ERI**: in the dashboard, System → Instance → «Image generation», or in
   `brain-assist.env` (the environment wins over the dashboard):

   | Setting (dashboard / env) | Value |
   |---|---|
   | Default image model / `IMAGE_MODEL` | `local-image` (leave your local model as the default) |
   | Extra image models / `IMAGE_MODELS` | `cloud-image` |
   | Billed image models / `IMAGE_MODELS_PAID` | `cloud-image` |

   `IMAGE_GEN=on` must be on (environment only). Only aliases named here are accepted: anything
   else the app or the model sends is refused.
3. If the provider answers with a download `url` instead of the bytes, add its host to
   `IMAGE_GEN_URL_HOSTS`; if it rejects `response_format`, `IMAGE_GEN_RESPONSE_FORMAT=none`.

How a paid picture goes: the person picks the model (labelled «paid») and sends the prompt; ERI
does **not** draw it, it shows a Yes/No card naming the alias. Only the person's «yes» in the
next message draws it. If the alias is also registered as a paid model of ERI (Models → paid
providers) its monthly budget applies and usage is recorded; an alias known only to LiteLLM has
no per-image price in ERI, so set `max_budget` on the LiteLLM alias as the hard stop. The same
person's confirmation applies to the web, the desktop and the phones.

To bypass LiteLLM set `IMAGE_BASE_URL` (and `IMAGE_API_KEY`); LiteLLM's own key is never sent to
another base. `IMAGE_GEN_PAID=1` still marks the default `IMAGE_MODEL` as billed.

## Not verified on this hardware (2x RTX 5060 Ti 16 GB)

Nothing in this document was run on the server; the repository change is tested with a fake
backend only. Open points:

- VRAM and speed of Qwen-Image-2.1 Q4_K_M + the Q4 text encoder + VAE (expect roughly 10-12 GB
  on one card at 1024x1024; an estimate, not a measurement), and whether it coexists with
  `qwen38-27b` or must swap it out as above. Blackwell (sm_120) support of the stable-diffusion.cpp
  CUDA build.
- Seconds per picture, and whether 1344x768 / 768x1344 behave as well as 1024x1024.
- The llama-swap YAML and LiteLLM block above (field names taken from the projects' docs).
- Whether `sd-server` ignores or rejects the unknown `response_format`/`seed` fields.
- Nemotron-Labs-Image-30B (autoregressive, vLLM only, no quantisations) is not supported.

## 711. Image generation (generate_image) (2026-11-27, branch `feat/image-generation`)

ERI draws a picture when the person asks. The function is a server tool, off by
default, and independent of the model: it calls the OpenAI-compatible Images API of
a model alias (normally through LiteLLM), so a local stable-diffusion.cpp behind
llama-swap, a cloud model with the person's own key, or anything else that speaks
that API works the same. No provider and no licence is hard-wired; the installer
chooses. Operator guide, including serving Qwen-Image-2.1 locally:
`docs/operate/image-generation.md`.

Not done, on purpose: a gallery, video, a UI
change (see 711.4), pricing per image in the paid ledger (711.3), and
Nemotron-Labs-Image-30B (autoregressive, vLLM only, no quantisations).

### 711.1 Contract

- **Flag and configuration** (environment, read at each call): `IMAGE_GEN` (`off`
  in code), `IMAGE_MODEL` (LiteLLM alias; both are needed), `IMAGE_BASE_URL` and
  `IMAGE_API_KEY` (default: LiteLLM's base and key; LiteLLM's key is never sent to
  another base), `IMAGE_GEN_TIMEOUT_S` (300, 10-900: the first picture may include
  loading the model and unloading the everyday one), `IMAGE_GEN_MAX_PER_HOUR` (per
  person, counted in images; since §712 the default is 0 = no limit), `IMAGE_GEN_MAX_BYTES` (8 MiB), `IMAGE_GEN_FORMATS`
  (`png,jpeg,webp`), `IMAGE_GEN_URL_HOSTS`, `IMAGE_GEN_RESPONSE_FORMAT`
  (`b64_json`|`url`|`none`), `IMAGE_GEN_USERS`, `IMAGE_GEN_PAID`.
- **Tool** `generate_image(prompt, size?, n?, seed?, confirm_id?)`. `size` is the closed
  set `1024x1024` (default), `1344x768`, `768x1344`; `n` 1-2; `prompt` at most 2000
  characters. The prompt is the model's own and nothing is added to it. Request:
  `POST {base}/images/generations` with `model`, `prompt`, `n`, `size`,
  `response_format`, and `seed` only when given; a 400/422 with a seed is retried once
  without it and the model is told the seed was ignored.
- **Offered** only when configured (`feature="image_gen"`: unconfigured, the tool is
  not declared and the prompt prefix does not move) and only to the people in
  `IMAGE_GEN_USERS` (empty = the installation's owner, `authz.is_owner`; a service
  token never). It sits at the tail of `CANONICAL`, in the `images` tool pack (§180) with
  its trigger words, and is not offered in work spaces or unattended runs (their tool
  lists are explicit). A call forced by a person who is not enabled is refused before any
  request. A person such as the owner's partner has the tool off until the administrator
  names them.
- **Answer handling**: the response is read with a size cap; `data[].b64_json` is
  decoded, a `data[].url` is fetched only from the backend's own host or a host of
  `IMAGE_GEN_URL_HOSTS`, over http(s), without credentials in the URL, without
  redirects and with the same cap. The format is taken from the bytes (PNG/JPEG/WebP
  magic) and must be in `IMAGE_GEN_FORMATS`. At most 2 images are kept.
- **Result**: one `html` artifact per image (an `<img>` with a data URI, the way
  `python` shows charts), titled `Image: <prompt start>`, with
  `<meta name="generator" content="AI-generated image">` and a visible caption
  «AI-generated» plus the prompt (escaped). The tool answers the model with one line per
  artifact and asks it not to describe a picture it has not seen. Needs a recorded
  conversation (`ctx.conversation`), otherwise it refuses before any request.
- **Errors, in words for the model and the person**: not configured; not enabled for
  this person; not reachable; no answer within N s (the model may be loading: retry in a
  minute or two); too large; format not allowed; link host not allowed; provider
  refusal (its message, 200 characters); rate-limited; hourly limit used up (minutes
  to wait); budget used up.
- **One at a time**: a process-wide semaphore of 1 (one GPU model at a time).
- **Idempotency** (§218): `key` on prompt, size, n, seed, confirm_id, so a re-sent turn
  does not draw twice; a paid alias guards only the `confirm_id` call.
- **Audit**: one line on `brain-assist.image_gen` per call: person, alias, size, `n`,
  prompt **length**, outcome code, bytes, milliseconds. Never the prompt. The last use
  (time, alias, ok) is kept in `DATA_DIR/image_gen_last.json` for the dashboard.

### 711.2 Cost

An alias is paid when it is a model of `paid_models` or `IMAGE_GEN_PAID=1`. Then the
first call only prepares a draft (`ctx.confirm`, the app's Yes/No card, 10 minutes,
bound to person, token and session), and the picture is made by a `confirm_id` call
in a LATER turn whose text is an explicit yes (the Paperless upload's rule). Before the
request `paid_models.ensure_budget` (402 `models.budget_exceeded` becomes a refusal);
after it `paid_models.record(person, alias, "image_gen", ...)` with the tokens the
provider reports (`usage`), which for many image APIs is zero: per-image prices are not
modelled, so LiteLLM's `max_budget` on the alias is the hard stop.

### 711.3 Dashboard

`GET /v1/integrations` has an addon row `image_gen`, «Generazione immagini»: `off`
(«Spento»), `needs_action` (flag on, model missing), or `provided_by_server` with the
alias, «(a pagamento)» and the last use («riuscito», «non riuscito» or «mai usata») in
`note`. Read-only, like the other server functions: it is set in the server's
environment (web-first for settings is untouched; this is installation configuration).
No URL, host or key is in the row.

### 711.4 Differences from a native image card

No client change. The picture is an HTML artifact, so: the download is an `.html` file,
not a PNG; there is no «regenerate» or «save» button (asking ERI again is the
regenerate; the caption shows the prompt); the artifact view loads the whole data URI
(up to 8 MiB of image, about 11 MB of page).

### 711.6 Editing and replicating a picture (2026-12-08)

`generate_image` also edits. `IMAGE_EDIT_MODEL=<LiteLLM alias>` turns it on (empty = the tool
answers that editing is not configured and nothing is sent anywhere). New argument
`source_image`: `attached` (the photo the person sent with THIS message, `ctx.user_image`) or the
id of a picture made earlier in the same conversation (`art_…`, owner and conversation checked,
the picture read from the artifact's latest version). Anything else is refused.

- **Request**: `POST {base}/images/edits`, multipart: `model` (the edit alias, set by the
  administrator, never by the language model), `prompt`, `n`, `response_format`, `seed` when given,
  `size` only when the model asked for one (default: the photo keeps its own shape) and the picture
  as `image[]`. The answer is read exactly like a generation (b64 or allowed url, size cap, format
  sniffing, artifact with the «AI-generated» caption).
- **Any photo** may be edited, people included: it is the person's own request and the photo goes to
  the local alias only. The earlier sentence «real people's photos are not edited» was removed in `4ed4a9a1e`.
- **Composer image mode** with a photo attached edits it by default (`source_image` empty).
- **Paid or cloud alias** (`IMAGE_MODELS_PAID` names it, or its registry says so): the same «yes» in a
  later message as a generation, and the confirmation text says the photo is sent to that service.
  The photo exists only in the turn that carried it, so the draft keeps it in memory until the yes
  (10 minutes, never written to disk).
- **Limits** are the generation's (hourly images, one at a time, byte cap, formats).
- **Verified here (2026-12-08)**: Qwen-Image 2.1 Turbo is a unified generate+edit model; with the
  Qwen3-VL vision projector (`--llm_vision`) the existing `sd-server` edits through
  `/v1/images/edits` (multipart `image[]`; the legacy single `image` field fails with «missing
  reference image slots»). A synthetic picture, «turn the red ball green»: 768×768, 14.6 s including
  the model load, the rest of the picture unchanged. No separate Qwen-Image-Edit-2511 (22 GB Q8)
  is needed.
- **Clients**: nothing changes for a photo sent in the chat. The composer already sends the photo
  with the message; a dedicated «edit» entry is a possible UI follow-up.

### 711.5 Tests and what is verified

`tests/test_image_gen.py`, with a fake Images API and a few bytes of fake PNG/JPEG/WebP:
off by default and not offered; flag without model; who is offered (owner by default,
a named person, service token, forced call); b64 and url answers (own host, listed host,
other host, `file:`, credentials, redirect, size cap); formats; the closed sizes, `n`,
seed, prompt limits; the seed retry; custom base without LiteLLM's key; limits and
`n` counting; every error above; the artifact (type, caption, escaping); the paid
confirmation (same turn, non-yes, other person, single use, budget); the audit line
without the prompt; the dashboard row; pack words. Not verified: any real backend,
Qwen-Image-2.1 on the server's GPUs, llama-swap/LiteLLM blocks of the operator guide.
Editing: `tests/test_image_gen.py` «editing» block (off without an edit model, attached photo → `/images/edits` multipart with no `size`, no photo, image mode, earlier picture, another conversation's picture, bad `source_image`, paid edit keeping the photo until the yes).

## 30. ERI Chef — personal sous-chef on Mealie (2026-10-11, branch `feat/eri-chef`)

A custom agent (§17) whose tools come from an **agent-only OpenAPI tool server** (§19.7),
the same shape as media-agent: the model decides what to do, a small service gives it short
Italian verbs and does Mealie's plumbing (ids, households, units, scaling). No brain-assist
code changes: the agent, the server registration and the approvals are existing features.
Code: `integrations/mealie/server/` (`chef_agent/app.py`, `mealie.py`, `kitchen.py`), the preset
`integrations/mealie/agent/eri-chef.json`, `integrations/mealie/scripts/register.py`; tests
`integrations/mealie/server/tests/` (fake Mealie behind `httpx.MockTransport`) and
`brain-assist/tests/test_chef_agent.py` (the preset through the agents API, the document
through brain-assist's own OpenAPI discovery and schema sanitiser).

### 30.1 Where things live (decisions)
| What | Where | Why |
|---|---|---|
| Recipes | Mealie recipes | the user's cookbook; links `https://mealie…/g/<group>/r/<slug>` |
| Kitchen equipment | Mealie **tools** with the user's household in `householdsWithTool` | Mealie's own "I have it" flag: visible in the Mealie UI, linked to recipes (`tools`), used by `/recipes/suggestions` (`includeToolsOnHand`) and by recipe search. ERI Brain's memory is fuzzy text and would not filter recipes. Removing a tool only unmarks it (recipes keep referring to it) |
| Tastes, allergies, diet | ERI Brain (`ask_brain`, `remember`) | personal facts, useful to plain ERI too |
| Menu | Mealie meal plan (`/households/mealplans`) | |
| Shopping list | Mealie shopping list (default name `CHEF_SHOPPING_LIST`, `Shopping`; created on the first addition; with a single list, that one) | user decision; Vikunja stays for notes/tasks |
| Recipe sites | ERI's `web_search` (`site:` on a curated list in the prompt) + Mealie's scraper | no new search backend; Mealie's `test-scrape-url` previews without saving |

### 30.2 Operations (`oapi__chef__<operationId>`; GET = read, POST = write)
Read: `cerca_ricette`, `leggi_ricetta` (scaled to `porzioni`, `parte` = ingredients / steps /
notes), `suggerisci_ricette`, `anteprima_ricetta_url` (schema.org preview, nothing saved),
`scala_porzioni`, `converti_unita` (mass, volume, spoons/cups, °C/°F/gas, volume↔mass with a
density table), `strumenti_cucina`, `menu`, `lista_spesa`.
Write: `crea_ricetta`, `aggiorna_ricetta` (only the given fields; lists replace), `importa_ricetta_url`,
`aggiungi_strumento`, `rimuovi_strumento`, `pianifica_pasto`, `rimuovi_dal_menu`,
`aggiungi_alla_spesa` (equal open items add up), `aggiungi_ricetta_alla_spesa` (Mealie scales by
`recipeIncrementQuantity` = wanted / recipe servings), `spunta_spesa` (by text or `[code]`;
ambiguous matches change nothing), `svuota_spesa` (checked items only unless told otherwise).

Variants («rendila gourmet», `chef_agent/varianti.py`, 2026-10-12): `crea_variante` (write) saves
a complete NEW recipe `<originale> — <etichetta>` linked to the original: tags `Variante`
(+ `Gourmet`) on top of the original's, Mealie `extras.variante_di` = original slug (+
`variante_di_nome`, `cosa_cambia`), notes «Variante di» and «Cosa cambia» first. The original is
never PATCHed — on mealie:nightly even an `extras`-only PATCH regenerates the ingredients'
`referenceId`s and the steps' ids — so it only gets a Mealie **comment** pointing to the variant
(its own table; best effort). `varianti_ricetta` (read) lists the variants of a recipe (tag scan,
≤ 40, matched on `variante_di`) or, for a variant, its original and siblings.

Recipe lines are written as a cook writes them (`200 g di farina 00`, `# Per la crema` opens a
section). Mealie's seeded units/foods are English, so a line is stored as `quantity` + `note`
(`200` + `g farina 00`): Mealie shows it in Italian and still scales the number. Ranges and
`q.b.` stay text. Answers are compact Italian text, ≤ 3800 characters (ERI cuts at 4000).

### 30.3 Confirmations
Registered with `offer_to_eri: false` (only the agent gets the tools; plain ERI's tool block is
byte-identical). `register.py` marks as **trusted** the writes that only add or tick
(`crea_ricetta`, `crea_variante`, `importa_ricetta_url`, strumenti, `pianifica_pasto`, spesa
add/tick); the prompt makes the agent confirm a recipe or a variant with an `ask_user` card
before saving it.
`aggiorna_ricetta`, `rimuovi_dal_menu`, `svuota_spesa` keep the phone approval (§19.3). There is
no delete-recipe operation (do it in Mealie).

### 30.4 Agent preset
`eri-chef.json`: Italian sous-chef instructions (≈5.6k chars of the 8000 allowed), default
model, tools `oapi__chef__*`, `web_search`, `read_url`, `ask_brain`, `remember`, `ask_user`,
`device:set_timer`; eight starters (the cap). Not `task_add`: the shopping list is Mealie's.
Workflow (2026-10-12): house recipe book first → manual (`cerca_manuale`, `info_alimento`,
`abbinamenti`, cited) → times and temperatures only from `calcola_cottura` / `tabella_cotture`
(core temperature + «usa il termometro a sonda») → web (≥ 3 versions from authoritative sites,
compared in a table, cited) → «rendila gourmet»: analysis on technique, flavour layering,
seasonality, texture, sauce, finishing, plating, wine, adapted to `strumenti_cucina`, in three
levels (ritocco / gourmet / da chef), saved with `crea_variante`, never over the original.

### 30.5 Configuration (`chef-agent`)
| Variable | Default | |
|---|---|---|
| `MEALIE_URL` | `http://mealie:9000` | internal URL (prod: `http://mealiev1:9000` on `librechat-network`); the instance used when a person's connector has no URL |
| `MEALIE_PUBLIC_URL` | `MEALIE_URL` | for the links the agent gives |
| `MEALIE_ALLOWED_URLS` | — | other Mealie base URLs a person's connector may name (comma separated); anything else → 400 |
| ~~`MEALIE_TOKEN`~~ | — | **no longer read** (since §30.6; a warning is logged if set): tokens come per person |
| `CHEF_API_KEY` / `_FILE` | — | Bearer expected from ERI (stored encrypted in the §19 registry); the key alone is NOT an identity |
| `CHEF_BROKER_JWKS` | — | **required**: `http://brain-assist:8000/v1/broker/jwks` (or the JWKS JSON). Without it every operation answers 503 (§32.3 verification, one-time `jti`) |
| `CHEF_BROKER_AUDIENCE` | `http://chef-agent:8000` | must equal the registered server URL (`CHEF_URL` of `register.py`) |
| `CHEF_ALLOW_UNSIGNED_IDENTITY` | — | `1` = trust `X-Brain-User` as sent: a loud, temporary migration switch / local development only |
| `CHEF_SHOPPING_LIST` | `Shopping` | default list |
| `TZ` | `Europe/Paris` | "today" of the menu |

Verified 2026-10-11 against a throwaway `mealie:nightly` (same image as production): every
operation end to end through brain-assist's `openapi.operations` / `build_request`. Some sites
block the scraper from the server (giallozafferano.it, seriouseats.com: HTTP 403); the agent then
uses `read_url` + `crea_ricetta` with `fonte`.

### 30.6 Per-person Mealie: the agent acts as the caller (2026-10-11, branch `sec/connectors-mealie`)
Multi-user audit finding 17: chef-agent used one global `MEALIE_TOKEN` (the owner's) and had no
notion of the caller, so anyone given the agent acted as the owner in Mealie. Now every call acts
as the person talking, with **their own** Mealie account (hence their own household's recipes,
tools, meal plan and shopping lists, exactly as Mealie scopes them).

**Design (chosen): brain-assist injects the caller's connector credentials.**
- **Connector** `mealie` (`packages/brain_core/connectors/mealie.py`, per-user, fields `url`
  optional + `token` secret/required; credential-only, nothing is ingested). It appears by
  itself in the dashboard's *Impostazioni → Moduli collegati* (the form is generated from the
  catalog, the token is masked on read and written with PATCH) and in `GET /v1/connectors` for
  any client. No mem0-api code change: the services registry and
  `GET /v1/internal/connections/mealie` are generic. Legacy env fallback `MEALIE_TOKEN` in
  **mem0-api's** environment, applied by that route **only to the primary user** (the rule of
  every per-user connector).
- **brain-assist** (`assist/mcp_client/userconn.py`): `MCP_USER_CONNECTORS=mealie=http://chef-agent:8000`
  (operator env, `connector=base URL`, comma separated). For an OpenAPI tool server saved with
  that base URL (same origin, path prefix by segments) every call — direct, or executed after a
  phone approval (as the approval's owner) — carries `X-Brain-User: <user_id>`,
  `X-Connector-Token: <that person's token>` and, if they set one, `X-Connector-Url`. The
  registry is read with the service token and cached 60 s. A person without the connector gets
  a tool error ("not connected … Moduli collegati"), **the server is not called and no approval
  is asked**; it does not set the server's `last_error`. mem0-api unreachable →
  `mcp.user_connector_unavailable`, nothing called. The three header names are reserved: an
  operation cannot declare them as model-filled parameters and they override the arguments and
  the stored auth header. Discovery (`openapi.json`) never carries them.
- **chef-agent**: holds **no** Mealie credential. Every operation requires `X-Brain-User`
  (`[a-z0-9][a-z0-9_.-]*`) and `X-Connector-Token` → otherwise **401** (Mealie is not
  contacted); `/health` and `/openapi.json` stay open. One Mealie client per request with the
  caller's token, closed after the request. `X-Connector-Url` must be `MEALIE_URL` or listed in
  `MEALIE_ALLOWED_URLS` → otherwise **400** (no proxy to arbitrary hosts). `CHEF_API_KEY`
  (Bearer from ERI) is still checked first. Shopping lists: Mealie's lists are per household, so
  `Spesa` is the caller's household's list — two people in the same Mealie household share it,
  two households never see each other's.

**Why not an HMAC-signed `X-Brain-User` with chef-agent fetching the token itself**: chef-agent
would need a mem0-api service credential able to read *every* connector secret of *every* user
(`/v1/internal/connections/*` is all-or-nothing); a compromise of the small tool server would
leak all of them. With injection the secrets stay where they already are (mem0-api,
brain-assist, which already reads per-user connectors for Dawarich, Wealthfolio…), chef-agent
only ever sees the token of the person currently calling, and the signature is unnecessary: the
token is itself the authority (a forged `X-Brain-User` without the matching token gets nothing
Mealie would not give that token directly).

**Why the operator list and not a per-server setting in the UI**: a URL that receives people's
tokens must be trusted by the deployment. A per-server flag would let anyone allowed to register
a tool server (or a member of a shared account using a server another member registered) point
it at a host of their choice and collect the tokens of whoever calls it.

**Sharing the agent**: register the chef server under a shared account (`owner: family`) so its
members see the agent; each member still acts with their own Mealie token, and a member without
one is told to link it. Until then (audit checklist item 13) keep it under the owner.

**Deploy**: (1) mem0-api env `MEALIE_TOKEN=<owner's token>` (fallback for the primary user) **or**
store it as the owner's connector (Moduli collegati → Mealie, or `PATCH
/v1/users/<owner>/services/mealie {"config":{"token":…}}`); (2) brain-assist env
`MCP_USER_CONNECTORS=mealie=<the chef server's URL as registered>`; (3) remove `MEALIE_TOKEN`
from chef-agent's env file (ignored, it only logs a warning); (4) redeploy mem0-api (catalog),
brain-assist, chef-agent. Tests: `integrations/mealie/server/tests/test_identity.py`,
`brain-assist/tests/test_openapi_userconn.py`, `packages/brain_core/connectors/test_registry.py`.

### 30.7 Knowledge without Mealie, recipes from videos (2026-10-12, branch `feat/chef-video`)

**Without Mealie.** The operations that read no personal data need the person (`X-Brain-User`)
but no longer a Mealie token: `cerca_manuale`, `info_alimento`, `abbinamenti`, `tabella_cotture`,
`converti_forno`, `converti_unita`, `scala_porzioni` (free lines; a cookbook `ricetta` still needs
Mealie → 401 «Moduli collegati»), `calcola_cottura` (without Mealie it skips the kitchen-tools
check) and `leggi_ricetta_video`. chef-agent: dependency `persona` (user only) vs `caller` (user +
token); the OpenAPI document marks the former with `x-second-brain: {"connector": "optional"}`,
**derived** from each route's dependencies (`connector_optional_ops`), never listed by hand.
brain-assist then calls them also for a person without the connector (§32.7).

**`leggi_ricetta_video`** (POST `/ricette/video {url}`, `chef_agent/video.py`; trusted in
`register.py`: it writes nothing). Instagram reels, TikTok, YouTube/Shorts, Facebook. Returns the
material, saves nothing (saving stays `crea_ricetta` / `crea_variante` after `ask_user`):
1. URL check: http(s), port 80/443, no userinfo, every resolved address global (no loopback,
   private, link-local…);
2. `yt-dlp -J` as a subprocess (no shell, minimal env without the service's secrets,
   `--ignore-config --no-playlist --use-extractors default,-generic`: only sites yt-dlp knows,
   never an arbitrary page); a video over `CHEF_VIDEO_MAX_MIN` → metadata and caption only;
3. smallest audio format (`--max-filesize CHEF_VIDEO_MAX_MB`, no merge, no post-processing) into
   a temp dir always removed → `CHEF_STT_URL/audio/transcriptions` (speaches/Whisper, language
   auto, `vad_filter`, segments with `no_speech_prob ≥ 0.6` dropped);
4. optional, best effort (`CHEF_VISION_URL` + ffmpeg): a ≤ 720p video stream, `CHEF_VIDEO_FRAMES`
   JPEG frames (ffmpeg `-protocol_whitelist file`), a vision model reads the on-screen text.
Steps 3 and 4 run in parallel within `CHEF_VIDEO_BUDGET_S` (100 s); at most
`CHEF_VIDEO_CONCURRENCY` (2) videos at once. Output ≤ 3800 chars: trusted header (link, author,
duration), then title / caption / transcript / on-screen text between `<<< … >>>` labelled as
untrusted data (the delimiters are neutralised inside the content), then the instructions for the
model. Instagram/Facebook often refuse anonymous downloads → 422 telling the user to make the
reel public or paste the caption, and the operator about `CHEF_YTDLP_COOKIES` (Netscape cookie
file, read-only mount; copied into the temp dir because yt-dlp rewrites it).
Image: + yt-dlp (26 MB), curl_cffi (38 MB, TikTok answers "Unexpected response" without browser
impersonation), imageio-ffmpeg (77 MB static ffmpeg; apt ffmpeg would be ~450 MB): 188 → 332 MB.
YouTube works without a JS runtime (yt-dlp warns it is deprecated; audio and video-only formats
are still listed).
Measured on a test server (whisper-gpu, `eri-nothink` for vision): 1 min YouTube Short 9 s
(caption + on-screen text), 2 min spoken YouTube video 6 s, 35 s TikTok 7 s, 12.5 min video 22 s.

| Variable | Default | |
|---|---|---|
| `CHEF_STT_URL` | — | OpenAI-compatible STT base (`http://whisper-gpu:8000/v1`); empty = no transcript |
| `CHEF_STT_MODEL` | `deepdml/faster-whisper-large-v3-turbo-ct2` | what brain-assist's direct STT uses |
| `CHEF_STT_KEY` / `_FILE` | — | Bearer, if the STT server wants one |
| `CHEF_VISION_URL` | — | OpenAI-compatible chat base (`http://litellm:4000/v1`); empty = no on-screen text |
| `CHEF_VISION_MODEL` | `eri-veloce` | a vision model the key may use |
| `CHEF_VISION_KEY` / `_FILE` | — | LiteLLM key |
| `CHEF_VIDEO_FRAMES` | 5 | 0 = no frames |
| `CHEF_VIDEO_MAX_MIN` / `CHEF_VIDEO_MAX_MB` | 15 / 80 | longer → caption only; bigger → not downloaded |
| `CHEF_VIDEO_BUDGET_S` | 100 | keep below the server's `timeout_s` (120 in `register.py`) |
| `CHEF_YTDLP_COOKIES` | — | cookie file for Instagram/Facebook (an account's session: a secret) |
| `CHEF_VIDEO_HOSTS` | — | extra video sites (comma list of domains; `*` = any site yt-dlp has an extractor for) on top of Instagram, TikTok, YouTube, Facebook, Vimeo, X, Dailymotion |
| `CHEF_YTDLP_PROXY` | — | egress proxy for yt-dlp (`--proxy`) that refuses RFC 1918/loopback/Docker names: the only thing that also covers yt-dlp's own redirects and DNS; with it HLS/DASH manifests are allowed |
| `CHEF_VIDEO_MANIFESTS` | — | `1` = allow HLS/DASH formats without a proxy (their manifests list URLs nobody checks) |
| `CHEF_VIDEO_PER_USER_CONCURRENCY` / `_HOUR` / `_DAY` | 1 / 12 / 40 | per verified person; 429 with the reason |


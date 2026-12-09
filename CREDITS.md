# Credits

ERI was not invented in a vacuum. It grew out of a household server,
a lot of evenings, and other people's generosity: projects that published their
code, wrote down their ideas, and answered questions in their issue trackers.
This page thanks them. Some of them are dependencies; many are not — they are
here because an idea of theirs, or the shape of their system, changed how this
one was built.

Licences and the notices they require are in
[THIRD_PARTY_NOTICES.md](THIRD_PARTY_NOTICES.md). This page is about gratitude,
not compliance.

## The memory

- **[mem0](https://github.com/mem0ai/mem0)** by the Mem0 team. The memory layer
  started as a thin service around the `mem0ai` library, and it still shows in
  the names: `mem0-api`, `mem0-ingest`, `mem0-mcp`, `mem0-dashboard`. The idea
  that an assistant's memory should be *facts distilled from conversations*,
  updated instead of appended, comes from there.
- **[agentmemory](https://github.com/rohitg00/agentmemory)** by Rohit Ghumare,
  running on the **[iii](https://github.com/iii-hq/iii)** engine by Motia. Until
  2026-12-01 it was the agent memory of ERI, behind a gateway that added
  per-person scopes; it has since been replaced by native session capture
  (SPEC §810), and nothing of it is built or shipped any more. Its model of
  observations and sessions remains an influence on the capture design.
- **[pgvector](https://github.com/pgvector/pgvector)** by Andrew Kane, and
  PostgreSQL. One database for vectors, full-text search, queues and
  permissions is the decision that kept this project small enough to run at
  home.
- **[CodeGraph](https://github.com/colbymchenry/codegraph)** by Colby McHenry
  and **[Graphify](https://github.com/Graphify-Labs/graphify)** by Safi Shamsi
  and Graphify Labs: the code-knowledge side of the brain, exposed to coding
  agents through `eri-coding-mcp` and the `codegraph` container.

## The assistant

- **[Hermes Agent](https://github.com/NousResearch/hermes-agent)** by Nous
  Research. ERI's first life was as a Hermes agent: its memory-provider hooks
  are the model for `integrations/hermes/`, its `SOUL.md` persona file is where
  ERI's character was first written down (and later summarised into the voice
  prompt), and running it daily taught most of the lessons recorded in the
  SPEC — like "a package update must never undo a local patch".
- **[Open WebUI](https://github.com/open-webui/open-webui)** by Timothy J. Baek
  and contributors: the chat this project grew up next to. Its custom models
  became ERI's agents, its interactive question cards inspired the
  `ask_user` cards (SPEC §22.1), and the importer exists so that nobody loses
  their history when they move. No code was copied.
- **[Claude](https://claude.ai) and [Claude Code](https://www.anthropic.com/claude-code)**
  by Anthropic. Much of the UX of ERI Chat and ERI Code follows their lead:
  projects with instructions and files, artifacts in a sandboxed viewer,
  citations, the thinking and steps timeline, Plan/Auto session modes, and
  skills in the [Agent Skills](https://agentskills.io) `SKILL.md` format.
  The [Model Context Protocol](https://modelcontextprotocol.io/) is how the
  brain talks to every AI client.
- **[Pi](https://github.com/earendil-works/pi)** by Earendil Works: the coding
  agent that runs inside ERI Code's sandbox, small and scriptable enough to be
  driven by a runner. The `eri` command-line tool is Pi itself, re-bodied:
  Pi's own `main()` with the ERI layer (`eri-pi/`) loaded as an extension, not
  a fork.
- **[OpenSpec](https://github.com/Fission-AI/OpenSpec)** by Fission AI: ERI
  Code's Plan and Task modes are OpenSpec's propose → apply → verify → archive
  workflow, and its prompts were translated for them.
- **[i-have-adhd](https://github.com/ayghri/i-have-adhd)** by Ayoub Ghriss:
  the rules behind «Modalità ADHD / focus», ERI's first built-in skill and on
  by default — answer first, one step at a time, no guilt.
- **[Everything Claude Code](https://github.com/affaan-m/ECC)** by affaan-m and
  contributors: a community catalogue of agent skills, agents and commands, and
  the source of several ideas here — an «instinct» that earns confidence the
  more it is confirmed (SPEC §159.8), a resume pack to carry a session to
  another CLI (SPEC §810.11), and the scan-report-go/no-go step before an
  open-source release (`docs/dev/privacy-guard.md`). Its skills and agents are
  imported verbatim, with their licences, into the public
  [ERI Hub](https://github.com/enricof64/eri-hub). No code was copied.
- **[FastMCP](https://github.com/jlowin/fastmcp)** by Jeremiah Lowin and
  Prefect: the MCP servers and their OAuth proxy are built on it.
- **[llama.cpp](https://github.com/ggml-org/llama.cpp)** and
  **[LiteLLM](https://github.com/BerriAI/litellm)**: local models served behind
  an OpenAI-compatible endpoint is what "bring your own model" means here.
- **[billion-context](https://github.com/ranxianglei/billion-context)** by ranxianglei (MIT, with an attribution term),
  and its paper on model-driven incremental hierarchical compression. The idea that a summary should be made
  of small blocks the model can fold and unfold, instead of one summary rewritten every time, shaped the
  reversible block summary of SPEC §851. No code was taken from it: ERI's version is its own, built on the
  existing history store. See also [acp-kernel](https://github.com/ranxianglei/acp-kernel).
## Voice and the phone

- **[sherpa-onnx](https://github.com/k2-fsa/sherpa-onnx)** by the k2-fsa
  team, with NVIDIA's **Parakeet** and the **[Piper](https://github.com/rhasspy/piper)**
  voices: offline speech on the phone.
- **[Silero VAD](https://github.com/snakers4/silero-vad)** and
  **[android-vad](https://github.com/gkonovalov/android-vad)** by Georgiy
  Konovalov: knowing when someone stopped talking.
- **[Pocket TTS](https://github.com/kyutai-labs/pocket-tts)** by Kyutai and
  **Kokoro**: ERI's voice on the server, and the voices of the STT evaluation
  corpus.
- **[Gemma](https://ai.google.dev/gemma)** and
  **[LiteRT-LM](https://github.com/google-ai-edge/LiteRT-LM)** by Google: the
  model that answers when the phone is offline.
- **[UnifiedPush](https://unifiedpush.org/)** and **[ntfy](https://ntfy.sh/)**:
  notifications without Google services.
  **[Obtainium](https://github.com/ImranR98/Obtainium)** by Imran Remtulla:
  how the apps are installed and updated.
- **[whatsmeow](https://github.com/tulir/whatsmeow)** by Tulir Asokan: the
  WhatsApp channel.

## The services it reads and acts on

ERI is glue; the real work is done by the self-hosted projects it
connects, each built by people who chose to give it away:
[Nextcloud](https://nextcloud.com/), [Paperless-ngx](https://docs.paperless-ngx.com/),
[Immich](https://immich.app/), [Dawarich](https://dawarich.app/),
[Monica](https://www.monicahq.com/), [SiYuan](https://b3log.org/siyuan/en/),
[AFFiNE](https://affine.pro/), [Linkding](https://linkding.link/),
[Miniflux](https://miniflux.app/), [Karakeep](https://docs.karakeep.app/),
[Wealthfolio](https://wealthfolio.app/), [Home Assistant](https://www.home-assistant.io/),
[Mealie](https://mealie.io/) (whose ingredient parser the shopping list
imitates), [Vikunja](https://vikunja.io/), [Jellyfin](https://jellyfin.org/)
and the media stack, [Pocket ID](https://github.com/pocket-id/pocket-id),
[oauth2-proxy](https://github.com/oauth2-proxy/oauth2-proxy),
[vdirsyncer](https://github.com/pimutils/vdirsyncer) and
[himalaya](https://github.com/pimalaya/himalaya).

- **[NOOP](https://github.com/ryanbr/noop)** and
  **[noop_sync](https://github.com/bhelm/noop_sync)** by NoopApp, with
  **[Open Wearables](https://github.com/the-momentum/open-wearables)** by
  Momentum: WHOOP data without the cloud. (NOOP and noop_sync are
  non-commercial; see the notices.)
- **[OpenStreetMap](https://www.openstreetmap.org/copyright)** contributors,
  and the people who run Overpass, Nominatim, [Photon](https://photon.komoot.io/)
  (komoot) and OSRM; **[Open-Meteo](https://open-meteo.com/)**; and
  **[Leaflet](https://leafletjs.com/)** by Volodymyr Agafonkin, with
  **[D3](https://d3js.org/)** by Mike Bostock for the graph.

## Knowledge

ERI Chef and ERI Health stand on public knowledge, carefully attributed in
[`integrations/mealie/server/docs/SOURCES.md`](integrations/mealie/server/docs/SOURCES.md) and
[`integrations/open-wearables/server/docs/SOURCES.md`](integrations/open-wearables/server/docs/SOURCES.md): USDA FSIS and
FoodData Central, the FDA, EFSA, MedlinePlus and the NLM, the NIH Office of
Dietary Supplements and NCCIH, the NHS, openFDA, Open Food Facts contributors,
Wikipedia and Wikibooks authors, and **[FlavorGraph](https://github.com/lamypark/FlavorGraph)**
by Donghyeon Park et al. Douglas Baldwin's *A Practical Guide to Sous Vide
Cooking* is linked as the reference for the sous-vide notes.

## Look and feel

- **[Geist](https://github.com/vercel/geist-font)** by Vercel and Basement
  Studio, for the apps and the dashboard.
- **[Material Symbols](https://fonts.google.com/icons)** by Google, and
  **[Lucide](https://lucide.dev/)**, whose stroke style the dashboard's
  hand-drawn icons follow.
- **[Mermaid](https://mermaid.js.org/)** by Knut Sveidqvist and
  **[marked](https://marked.js.org/)**: the artifact viewer and the diagrams of
  this README.

---

Something missing, or credited wrongly? Please open an issue or a pull request:
getting this right matters more than getting it done.

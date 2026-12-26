## 18. Artifacts (2026-10-07, branch `feat/p10-artifacts`)

Content the model generates to be **looked at next to the chat** rather than read inside a
message — like the artifacts of other assistants: web pages and small apps, SVG images,
Mermaid diagrams, charts from data, Markdown documents, code files. Versioned (every update
is a new immutable version), downloadable. Code: `brain-assist/assist/artifacts/`
(`spec.py` types/limits/validation, `store.py`, `tool.py`, `render.py`, `routes.py`,
`static/` vendored renderers); web `mem0-dashboard/js/chat/artifacts*.js`; Android
`app-chat/…/chat/artifacts/`.

### 18.1 Protocol: the `artifact` server tool
`artifact(action, id?, type?, title?, language?, content?, old_text?, new_text?)`

| `action` | |
|---|---|
| `create` | `type` ∈ `html \| svg \| mermaid \| markdown \| code \| chart`, `title`, `content` (whole); `language` for `code` |
| `update` | `id` (or, if omitted, the artifact with that exact `title`, or the only one of the conversation) + full `content`, **or** `old_text` (must occur exactly once) + `new_text`; `type`/`title`/`language` may change → version n+1 |
| `list` / `read` | ids, versions and titles of the conversation's artifacts / the content of one (≤ 12 000 chars) |

- A tool rather than a fenced-block convention: the content arrives as one JSON argument,
  is **validated before it is stored** (a malformed chart, a non-SVG `svg`, a DTD, an empty or
  oversized content go back to the model as `Artifact NOT saved: …` so it can retry in the
  same turn), and the model gets a stable id to update later.
- Offered **only to chat clients** (`ARTIFACT_CLIENTS`, default `chat,app` = the channel of
  the turn): never to the overlay/voice Assist, WhatsApp, the secretary, the OpenAI API. It
  is appended after every other tool, so each client's tool block stays byte-identical
  (prompt-prefix cache). A step that offers it may generate up to `ARTIFACT_MAX_TOKENS`
  (default 8000) tokens, because the artifact is a tool argument.
- Custom agents (§17): `artifact` is an output channel, so every agent may use it (it is not in
  `/v1/agents/tools`); the tool block stays the same with or without an agent.
- Belongs to the turn's conversation (and its owner — a shared account for its members,
  §16.6); not available when the turn is not recorded or the conversation is read-only.
- Session history keeps the call with contents > 6 000 chars replaced by a placeholder
  (the model can `read` it back); the archive keeps only refs.
- `chart` content (rendered client-side by `static/chart.js`, no library):
  `{"kind": "line|bar|area|pie|scatter", "title"?, "x_label"?, "y_label"?, "unit"?,
  "labels": [...], "series": [{"name", "values": [...], "color"?: "#rrggbb"}], "stacked"?}`;
  scatter values are `[x, y]` pairs; pie has one series; ≤ 12 series, ≤ 2 000 points each.

Ref (events and message metadata): `{id, version, type, title, language?, conversation_id}`.

| Where | What |
|---|---|
| WebSocket | `artifact {turn_id, artifact: ref}` as soon as a version is stored (before `text_done`); `done.artifacts: [ref…]` |
| `POST /v1/assist` | `artifacts: [ref…]` in the response |
| History | assistant message `artifacts: [{id, version, type, title, language?}]` (§16.3 `messages[]`) |

Limits: `ARTIFACT_MAX_BYTES` (300 000 per version), `ARTIFACT_MAX_VERSIONS` (30 per artifact),
`ARTIFACT_MAX_PER_CONVERSATION` (50). Store: `ARTIFACTS_STORE` (default `artifacts.sqlite`
next to `CHAT_HISTORY_STORE`). Deleting a conversation deletes its artifacts; the retention
purge sweeps those of conversations deleted otherwise.

### 18.2 API (same authentication and visibility as `/v1/history`: who can read the conversation can read its artifacts, everyone else 404)
| Method and path | |
|---|---|
| `GET /v1/history/conversations/{id}/artifacts` | `{conversation_id, artifacts: [{id, type, language, title, latest_version, versions: [{version, type, title, size, message_id, created_at}], …}]}` |
| `GET /v1/artifacts/{id}?version=` | the artifact + `version`, `content`, `filename`, `mime` (default: latest) |
| `GET /v1/artifacts/{id}/download?version=` | the file, always `Content-Disposition: attachment` (`.html .svg .mmd .md .json`, code by language) |
| `GET /v1/artifacts/{id}/render?version=&theme=light\|dark&lang=` | the **viewer document** (§18.3), gzip when accepted; numbered versions are cacheable (`immutable`), latest is `no-store` |

Errors: `404 artifact.not_found` / `artifact.version_not_found`. The dashboard's nginx proxies
`/assist/v1/artifacts/…` with the same identity rules as the history (§16.7).

### 18.3 Security: artifacts are untrusted model output
The viewer document is self-contained and rendered by the server (`render.py`) the same way
for every client:

| Layer | |
|---|---|
| Opaque origin | response header `Content-Security-Policy: sandbox allow-scripts; …` — even opened in a tab it has no cookies, storage, forms, popups, modals, top navigation; web iframe `sandbox="allow-scripts"` **without** `allow-same-origin`; no `postMessage` protocol except the one-way channel of `ui` cards (§18.3.1) |
| No network | `default-src 'none'`, `connect-src 'none'`, `img-src data: blob:`, `form-action 'none'`, `base-uri 'none'`, no allowlisted host; repeated as `<meta>` for clients without headers |
| Scripts | `html`: the model's own inline script (`'unsafe-inline'`), no `eval`; every other type: **our** renderer only, per-response nonce, so markup in a diagram or document cannot run code (`onerror` included) |
| Per type | `svg` → `<img src="data:…">` (scripts in images never run); `mermaid` → vendored mermaid (tiny 12.1.0), `securityLevel: strict`; `markdown` → vendored marked 18.1.0, raw HTML shown as text, external links inert; `code` → escaped `<pre>`; `chart` → `chart.js` with `textContent` only; data in `<script type="application/json">` with `<`, `>`, `&` escaped |
| Libraries | vendored in `assist/artifacts/static/` (MIT, README with hashes) and inlined: an opaque-origin page could not load them from the dashboard with the session cookie, and no CDN is contacted |
| Downloads | `attachment` + `CSP: sandbox` + `nosniff` |

Known limit (web): a browser cannot stop a sandboxed frame from navigating **itself**, so a
hostile `html` artifact could put data it contains into a URL it navigates to. The web panel
detects a second `load` of the frame and replaces it with a notice; Android blocks every
navigation and request before it leaves the WebView (below).

**Android** (`app-chat/…/chat/artifacts/ArtifactWebViewPolicy.kt`, one pure, unit-tested place):
the viewer fetches the render document with the profile token (Bearer header only, never in a
URL or cookie) and shows it with `loadDataWithBaseURL("https://artifact.invalid/", …)` in a
fresh WebView: JavaScript on; file/content/file-URL access, DOM storage, database,
geolocation, multiple windows, JS-opened windows **off**; `blockNetworkLoads`, no cache, no
cookies, no `addJavascriptInterface`; permission requests, file choosers, popups and JS dialogs
refused. `shouldInterceptRequest` answers every request with an empty 403 except `data:`/`blob:`
(the document itself arrives as a `data:` main-frame request — measured on API 35; neither leaves
the device). The one exception is the `map` type (§102). `shouldOverrideUrlLoading` refuses every
navigation. No separate app process (a pane must live in the chat window); the renderer is already
an isolated process, and a renderer crash only drops the preview. Known limit: WebRTC cannot be
disabled in a WebView nor by CSP, so a hostile `html` artifact could leak its own content via a
STUN request.

#### 18.3.1 The channel out of an OpenUI card (old PR 354)
A `ui` card (`mostra_ui`) may send ONE kind of message back, and only from our own nonce'd
boot script, never from the model's program (openui-lang is data, not code):
`{eri: "card/1", type: "followup", text}` when a follow-up (`FollowUpBlock`) is tapped.
- **Store time**: the follow-up texts are extracted by `openui.parse` (string literals, at most
  4, 120 characters each) and frozen in the artifact (`followups`).
- **Page**: sends only a text that is one of those, at most one every 0.8 s. In a frame (web) it
  is `parent.postMessage`; at the top of a WebView (Android, no JavaScript bridge) it is a
  navigation to `https://artifact.invalid/__eri/card?m=…`, refused like every navigation and only
  read.
- **Web** (`js/chat/card-channel.js`, receive-only): accepts a message only if `event.source` is
  THE frame of the artifact shown now, that artifact is a `ui` card (never `html`), the origin is
  `'null'` (sandboxed), the schema is exact, the text is one of the card's frozen follow-ups
  (read again from the API), and the limiter allows it (1/s, 6/min).
- **Android** (`ArtifactCardChannel.kt`, pure, unit-tested): same checks on the refused URL, plus
  main frame and user gesture; follow-ups read from the page's `artifact-data`.
- **WhatsApp**: the card's follow-ups become «Rispondi 1 per …, 2 per …»; a bare number in the
  same chat within 10 minutes is that text, any other message forgets them.
The tapped text is then the person's next message, exactly as if typed.

**Actions** (`card_actions.py`): `Button(label, @ToAssistant(label, {tool, args, campi?}))`, in a
small `Form` with `Input` fields when `campi` names them. Second message type:
`{eri: "card/1", type: "action", id, form}` — only an id (`a1`…) and the values of the fields
that action declared. **A card never executes anything**: `POST /v1/artifacts/{id}/action` (or a
numbered WhatsApp reply) creates an approval request (`approvals.py`, kind `ui_action`), shown as
the usual Approva/Nega card in the chat or pushed to the phone; only an approval runs the tool.
- **Store time**: tool in a short whitelist (`task_update` {id, done, due_date, time},
  `task_add` {title, due_date, time, list}); the turn could call it itself
  (`ToolContext.may_call`: offered, allowed by the agent and the space); every argument in the
  tool's card schema with a valid value (no `assign_to`, user or space argument exists); nothing
  that looks like a secret (keys, tokens, JWTs, long opaque strings); at most 6. Frozen in the
  artifact with ids.
- **Click**: the caller must see the artifact AND be the person (and space) it was made for; the
  id must be a frozen one and everything is validated again (a tampered store is caught); form
  values only for declared fields, never overriding a frozen argument; the tool re-checked
  against the caller's principal (visible tools, space rules) AND against the card's custom agent
  as it is now (`agent_id` frozen in the card, else the conversation's agent: a tool dropped
  from its list, an agent deleted or no longer usable refuses with `card.agent_not_allowed`);
  approvals must be configured.
  The person and the space are always the authenticated caller's, never the card's.
- **Approval / execution**: the existing nonce, approver token, expiry (15 minutes since §26.7), single use,
  limits (3 pending, 6 per 10 min) and dedup of identical pending requests. The executor
  rebuilds the principal (a work space's only while the person still belongs to it), re-checks
  the tool and the agent's permission again, runs it like a model call and notes the outcome in the conversation.
- **WhatsApp**: actions without form fields are numbered after the follow-ups («… (chiede
  conferma)»); the number creates the same approval, pushed to the phone app: a «sì» typed in
  WhatsApp never approves and the nonce never goes there.

Threat model:
| Threat | Defence |
|---|---|
| Malicious or confused model output (prompt injection in a mail, a web page) puts a harmful action in a card | whitelist of two task tools and their arguments; only tools the turn could call; a human approves every run, seeing the frozen label and parameters |
| Content injected in the card (data in a table or text) tries to act | openui-lang has no code; only our nonce'd boot script talks, and only with frozen ids/texts |
| A hostile `html` artifact (model JavaScript) posts card messages | web: source must be the current frame AND the artifact a `ui` card; Android: the channel is attached only for `ui`, needs a tap on the main frame |
| Card chooses another user, a space, or extra arguments | not expressible: no such arguments; person and space from the caller's token; extra keys rejected at every layer |
| Secrets carried in a card | arguments that look like credentials are refused at store and click time |
| Replay of a tap or of the request | identical pending request = the same approval; an executed action is refused (409); approval nonces are single use; rate limits on page, client and approvals |
| Another person with read access to the conversation taps | refused: only the card's owner (and space) may request its actions |

**Inline cards** (the card IS the answer): a `ui` artifact is drawn inside its message, not
behind a chip. Web: a frame of the same viewer page with the same sandbox, created lazily when it
scrolls into view, a skeleton until the card reports its height (third message type,
`{eri: "card/1", type: "size", h}`, an integer: it only sizes that frame, capped at 900 px and ~85% of the window,
and needs neither the limiter nor the card's lists), its plain text (`testo`) after 10 s without one
or if the frame navigates; every frame is registered with its artifact id and version and a
message is checked against THAT card. The frame survives re-renders (the nodes around it are
replaced, never the frame). While `mostra_ui` runs the live answer shows a skeleton; the card
appears as soon as the artifact is stored. «Apri a tutto schermo» opens the panel full screen.
Android (ERI Chat, `InlineCards.kt`/`InlineCardView.kt`): the same page in the hardened WebView
of the viewer (`applyArtifactPolicy`), fetched once per (artifact, version, theme); its height read
by the app (`evaluateJavascript`, a number, capped at 1200 dp and ~85% of the screen); at most 3
card WebViews alive (LRU), the others show a snapshot; each WebView reads the refused
navigations of ITS page and its actions are bound to that artifact and version.

### 18.4 Clients
**Web** (dashboard Chat tab): a card under the assistant message ("Open"); a resizable panel on
the right (drawer below 1180 px) with a tab per artifact of the conversation, version switcher,
preview/code toggle, copy, download, full screen; opens by itself on the `artifact` event.
**Android** (ERI Chat): the same card → full-screen viewer (phone) or a side pane (unfolded
foldable / wide windows), version switcher, code/preview, share and download.
---


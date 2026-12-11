## 868. Reading tall screenshots, re-opening attachments, baseline tools of agents (2026-12-11, branch `fix/chat-screenshot-reading`)

Incident of 2026-12-11: five very tall phone screenshots (JPEG, 1248 px wide, up to 3938 px high) were attached to one chat message. The model sees an
image through a budget of about 1024 vision tokens, so each capture was squeezed to a sliver; `vision.from_bytes` had reduced it to 896 px on its longer
side first. Only the first picture of the turn ever reached the model, and a later turn carried only the line «[file allegati: …]»: the agent had no tool
to open the attachments again, and the in-memory copy expires after `ATTACH_TTL_S` (10 minutes).

### 868.1 Tiles (`image_tiles.py`, `attachments.image_parts`)

- An image attached as a **file** (gallery, share sheet, files) that is tall or wide is cut into overlapping tiles, top to bottom (left to right when wide).
  Rule: longer side above `VISION_TILE_PX` and (longer side above `VISION_TILE_TRIGGER_PX` or aspect ratio above `VISION_TILE_ASPECT`). The picture is first scaled so
  its shorter side is at most `VISION_TILE_PX`, then cut in boxes of that side sharing `VISION_TILE_OVERLAP` of it; the last box ends exactly at the edge.
  The live screen and camera paths and every small picture are unchanged (one picture, exactly as before). The original is never altered or re-stored.
- Each tile is its own image part, preceded by a caption «(image k «name», part i/n, top to bottom, overlapping ~10%)». Several pictures are numbered; ALL attached
  pictures now reach the model (before, only the first).
- Budgets: `VISION_TILE_MAX_PER_IMAGE` (6) per picture, `VISION_TILE_MAX_PER_TURN` (12) tiles for the whole turn. A picture that does not fit gets its reduced overview
  and a line in the files block telling the model to call `attachment_view` (action=view, parts=…) for the rest. Never silent.

### 868.2 OCR text (`attachments._tile_image`)

At upload, a tiled picture is also read by the existing OCR service (`OCR_PROXY_URL`, `attach_ocr.run`), in native-resolution tiles, at most
`ATTACH_IMAGE_OCR_CONCURRENCY` (2) calls at a time in the process and `ATTACH_IMAGE_OCR_BUDGET_S` (60) seconds per picture; overlap lines are merged. `ATTACH_IMAGE_OCR` =
`tall` (default: only tiled pictures) | `all` | `off`. Failure or timeout is silent (no text, the model still has the tiles). The text enters the turn in the files block as
untrusted data («Text read from the screenshot by OCR; it may contain errors — verify digits against the image») and is kept in a sidecar `<id>.ocr.txt` next to the stored copy
(no table change), so later turns read it without a new OCR.

### 868.3 `attachment_view` (tool, canonical tail, `filing` pack)

`action=list` the conversation's stored attachments (#n, id, name, size, tiles, whether OCR text exists); `action=text` the kept OCR text (or OCR on demand, then kept);
`action=view` puts the picture, or the chosen `parts`, in front of the model at its NEXT step (`ctx.images`). Scope: the turn's own conversation only
(server-set, never an argument), stored rows of that conversation, picked by `#n`, id prefix or exact name; person profiles only (not the secretary, channel tokens or guest roles).
Not limited by the 10-minute window. Read-only, `idempotency=natural`, in `PRIVATE_READ_TOOLS`, eval `READ_ONLY`, `undo_log.NO_EFFECT`. When it is offered, the history line becomes
«[file allegati: a.jpg; riapribili con attachment_view]».

### 868.4 Baseline tools of agents (`agents/baseline.py`)

Added at turn time to every agent with an allowlist, in an open signed-in chat; stored lists, preset hashes and versions are untouched. `AGENT_BASELINE_TOOLS` (comma list; `off` = none),
default: `attachment_view, web_search, read_url, python, cerca_wiki, leggi_wiki, mostra_ui, artifact, ask_user, ask_caller, search_history, expand_history, load_skill, ask_brain, ticket_report` (`ticket_report` added by SPEC §872).
Skipped: names not registered or already in the agent's list; any closed channel profile (`allowed_tools` set: secretary, WhatsApp, mail profiles, unattended follow-ups), channel tokens, non-owner
channel roles, eval turns, consulted sub-turns, builder-profile agents, and agents with `meta.baseline_tools: false` (API field `baseline_tools`). The tools' own rules still run:
egress after private reads, `nobrain`, per-person permissions, tool packs, read-only evals. `GET /v1/agents/{id}` shows `baseline_tools` (bool) and `baseline_tool_names` (read-only).

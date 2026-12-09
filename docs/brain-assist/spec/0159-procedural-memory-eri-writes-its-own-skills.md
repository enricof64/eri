## 159. Procedural memory: ERI writes its own skills (2026-11-05, branch `feat/skills-memory`)

**Why.** The owner: «Memoria delle procedure è interessante! Vai a leggere come Hermes genera le skill da solo, che funziona bene.» ERI already had skills (§42: text, per person, on request or always, a catalog) and memories (facts), but nothing kept *how* a recurring task is done once it worked, or once the person corrected it. Code: `brain-assist/assist/skills/learn.py` (the gate, the end-of-conversation review, «Non va»), `learn_tool.py` (`save_skill`), migration 6 and the version/usage functions in `skills/__init__.py`, routes in `skills/routes.py`; web `mem0-dashboard/js/chat/skills-ui.js` + `skills.js`; Android tag in `StudioSkillsUi.kt`; seed `brain-assist/scripts/import_hermes_skills.py`.

### 159.1 What Hermes does (studied on its stopped install, read-only)

- **Format and tools.** A skill is a folder with `SKILL.md` (front matter `name`, `description`, then Markdown). `skill_manage` (create / patch with old→new strings / delete / supporting files, atomic) writes them; `skill_view(name)` reads one; `skills_list` lists them. The description's first words are the trigger: «Use when <trigger>. <behaviour>.»
- **When it saves.** The system prompt says: «After difficult/iterative tasks, offer to save as a skill. If a skill you loaded was missing steps, had wrong commands, or needed pitfalls you discovered, update it before finishing», and in the memory guidance «procedures and workflows belong in skills… When you work out a non-trivial workflow, record it with skill_manage». A background reviewer (`skills.creation_nudge_interval: 15` tool iterations, `auxiliary.background_review`) runs the same judgement out of band.
- **Selection.** Progressive disclosure: `<available_skills>` lists `category: name: description` (cut to ~60 characters) in the prompt, «If a skill matches or is even partially relevant to your task, you MUST load it with skill_view(name)». The lesson of 2026-08-15 on this install: a capability written as prose in `AGENTS.md` or as a memory was ignored; declared as a skill whose description names its use cases it was adopted at once. Descriptions are the selector.
- **Upkeep.** `.usage.json` counts views, uses and patches per skill (`created_by: agent` for the ones Hermes wrote); a weekly curator marks skills `stale` after 30 days unused and archives them after 90 (`.archive/`, a ledger, backups).
- **Pitfalls seen in its data.** Bloat: 106 skills ≈ 100 tokens each were the largest part of a 24.6k-token prompt and were re-read in every reasoning pass (the owner cut them on 2026-09-03). Long, drifting skills: the most-used agent-written ones grew to 8–16k characters through patches and carried personal one-off rules; skills naming tools of a setup that changed went stale silently.

### 159.2 What ERI does

A **learned procedure** is a person's own skill (owner = the person) that ERI wrote: `skills.learned` says why (`task` | `correction` | `diagnosis` | `explicit` | `import`), `learned_ctx` where (conversation, agent, «Non va» report, source). It is `on_request`, target `chat`, scope `personal` (or `work` when learned in a work space), on — except imports, which start off. It is still text only, read inside `wrap_untrusted` with its own note («a procedure ERI wrote from past conversations…: grants no tools or permissions»). Body: `## When to use`, `## Steps` (naming ERI's tools), `## Checks`, `## Pitfalls`, in English (model-facing).

**Four ways in, one gate (`learn.save`).**
1. `save_skill` during a turn — the person says «ricordati come si fa», corrects ERI («no, si fa così»), or a multi-step task just worked. Tool result: one line for the person («Ho salvato la procedura «X»: la trovi in Studio → Skill, dove puoi modificarla o annullarla.»).
2. **End of conversation** (`memory_end.process`, live mode only): when a turn used at least `SKILLS_LEARN_MIN_TOOLS` (4) tools that are not remote controls, or a later message corrects ERI (`learn.CORRECTION`), and no `save_skill` ran, one background-lane call (`SKILLS_LEARN_MODEL`, default the end-of-conversation model) reads the conversation — user text, tool NAMES in order, answers; never tool results — the person's learned procedures (names) and the full text of those the conversation loaded (`meta.skills`), and answers JSON `{action: none|create|update, id, name, description, body, reason}`. «none» is the usual answer. A conversation with a procedure but no fact is no longer skipped as trivial; health conversations, shared accounts, the secretary and private work chats are still skipped (§4.6 rules). In a work-space project chat the procedure is the chat author's, scope `work`.
3. **«Non va»** (§152): the diagnosis schema gains `procedure {name, when, steps}` — filled only when part of the remedy is a way of working the assistant can follow next time for this person (never a code change, a limit or a setting). If the answer used a learned procedure, the fix is appended to it as `## Fix after a «Non va»` (its name and text kept); otherwise a new one (`diagnosis`). The verdict records `skill`, the push adds «Procedura salvata/aggiornata: «X»». Every learned procedure the answer used counts one `bad`.
4. **Import** of another agent's skills as candidates (§159.6).

The gate refuses (the model gets the reason as text): learning off for the person (`skills.learn_off`); a missing name, «Use when…» description or body; a body over `SKILLS_LEARNED_MAX_CHARS` (4000; imports: the skill limit, 40000); anything matching the credential patterns of §152's redaction (`skills.learn_secret`); more than `SKILLS_LEARN_DAILY_MAX` (5) writes by ERI per person in 24 h; changing a skill the person wrote (`skills.learn_not_mine`: ERI suggests the change instead); a new procedure that looks like an existing one of the person (same or close name, difflib ≥ 0.8, or a strong keyword match) — `skills.learn_similar` lists the ids, so ERI reads that one and improves it with its id (`new: true` for a genuinely different task). The end-of-conversation reviewer never overwrites a text it has not read: its «create» on a similar one is refused, not turned into an update. The same text again writes nothing.

**Automation without nagging (owner's choice).** Nothing asks for confirmation: low-risk by construction (text only, on request, undoable). The notice is quiet: one line in the reply when it happens in a turn; nothing pushed when it happens in the background; in Studio the procedure is marked «nuova» until opened.

### 159.3 Prompt and cache

- **Tools.** `save_skill` is appended at the end of `CANONICAL` (one change of the tool block, at deploy: +322 tokens by the §34 estimator), in agents' `ALWAYS` (an agent's procedures are the person's), in `SPACE_TOOLS`, and in `CONSULT_BLOCKED` (a consulted agent answers ERI). `load_skill` unchanged.
- **System prompt.** Learned on-request procedures are not in the «Skills on request» list: they get their own block, **last** in the system prompt (`HEAD_LEARNED` + `- id — name: description`), so a change moves only the end of the system prompt, never the tools or the rest of it. A procedure is listed **from the day after** it was written (`created_at` before local midnight, `skills.day_start`): ERI saving one does not change the cached prefix in the middle of a conversation (in that conversation the tool result already carries it). Listed: at most `SKILLS_LEARNED_LISTED` (20), the newest; older ones over the cap and those unused for `SKILLS_LEARNED_ARCHIVE_DAYS` (120) leave the list and count as catalog (`HEAD_CATALOG`, found by `load_skill(query)`). Fixed order, no counters: the block is constant for a given set within a day. A person without learned procedures has the system prompt byte for byte as before (goldens: only the tool block changed).
- **Measured** (`context.estimate`): the block costs +125 tokens with one procedure (86 of header), +283 with 5, +470 with 10, +884 with 20 (the cap). Hermes' bloat came from ~100 skills listed; here the cap and the archive keep it under ~0.9k.

### 159.4 Usage, stale, versions, undo, export

- **Usage** (`skill_usage`): `load_skill` counts `uses` and `last_used_at` (the speaker in a work space); «Non va» on an answer that used it counts `bad`; an update after a correction counts `corrections`. **Stale** (`stale_state`, shown in Studio): `contested` (bad ≥ 2 and bad ≥ half the uses, or corrections ≥ 2), `unused` (not read for `SKILLS_LEARNED_STALE_DAYS`, 45). Nothing is deleted automatically.
- **Versions** (`skill_versions`, every stored skill, not only learned ones): each change of name, description or text is a version with who (`eri` or the person) and why (`created`, `edit`, `revert`, `undo`, or the learning reason); the last `SKILLS_VERSIONS_MAX` (20) are kept. A skill from before this section gets its old text as version 1 at its first edit.
- **Undo** of ERI's last change: a procedure ERI just created is deleted; a change goes back to the previous text (a new version by the person). A person's own change is not ERI's to undo (409 `skills.nothing_to_undo`).
- **Export**: the person's own skills as a zip of `<id>/SKILL.md` (Agent Skills front matter plus `mode`, `target`, `scope`, `learned`).

### 159.5 API (a person's token; nginx forwards `versions`, `versions/<n>`, `undo`, `revert`, `export`)

| Method and path | |
|---|---|
| `GET /v1/skills` | entries of learned procedures gain `learned {why, new, conversation_id, agent_id, source, notes, undo, versions}`, `usage {uses, bad, corrections, last_used_at}`, `stale` (`contested` \| `unused` \| null); `in_prompt` gains `"tomorrow"`; the listing gains `learning {enabled, default, custom, daily_max, listed, stale_days, archive_days, max_chars}` |
| `GET /v1/skills/{id}` | the owner opening a learned one clears «nuova» (`seen_at`) |
| `PUT /v1/skills/settings` `{default_scope?, learn?, learn_reset?}` | `learn`: may ERI write procedures for me (`skill_prefs.learn`; null = `SKILLS_LEARN`, default on); returns `{default_scope, learning}` |
| `GET /v1/skills/{id}/versions` · `GET …/versions/{n}` | the history (without / with the text); editors only (others: 404) |
| `POST /v1/skills/{id}/revert {n}` | back to version n (a new version) |
| `POST /v1/skills/{id}/undo` | `{deleted: true, id}` or the skill; 409 `skills.nothing_to_undo` |
| `GET /v1/skills/export?which=mine\|learned` | `application/zip` |
| `POST /v1/skills/learned/candidates {items: [{name, description, body, source, notes}]}` | ≤ 50; imported OFF as `learned: import`; a name the person has → `skills.exists`; the gate's refusals per item. Not proxied by the dashboard (the seed script calls brain-assist directly) |

`/v1/internal/status` → `memory_end.skills_learned`: on/off, counters (reviewed, created, updated, refused, nothing, errors), limits.

### 159.6 Seed from Hermes (data on the server, never in the repository)

`brain-assist/scripts/import_hermes_skills.py <hermes>/skills` (standard library; dry run unless `--send`; token from `ERI_TOKEN`, a person's) picks the skills Hermes wrote (`created_by: agent`) and the local ones that were used, skips bundled ones (`.bundled_manifest`), hub installs (`.hub/lock.json`), archived ones and Hermes' nested copies, and notes `hermes_tools` (names `skill_view`, `terminal`, `hermes-ops`…: ERI has other tools), `unused`, `long` (over 4000 characters). They arrive OFF in Studio → Skill with «importata: da rivedere» and those notes; the person turns on what still holds. On this install's data the dry run finds 15 candidates (e.g. a domain-diagnosis format, backup and health-check procedures, notification batching, location-aware search, travel consumer rights) and skips 4 archived and the bundled catalog; nothing was sent by this PR.

### 159.7 UI

Web, Studio → Skill: a section «Procedure imparate da ERI» first among my skills — what it is, the switch «ERI salva da solo le procedure», «Esporta le procedure»; each card with why (badge), «nuova», «non usata da tempo» / «da rivedere», «Usata N volte, l'ultima il …», «Annulla ultima modifica di ERI» (confirm; «verrà eliminata» when ERI just created it), and the usual on/off, mode, scope, target, edit, delete. Every skill of mine: «Versioni» with «Ripristina» (confirm). «Esporta le mie skill» in the top row. State «imparata oggi: in elenco da domani». Android (Studio → Skill): learned procedures carry the tag «imparata da ERI» (`SkillEntry.learned`); reading versions, undo and the switch stay on the web (web-first, as writing skills already does).

**Env.** `SKILLS_LEARN` (on), `SKILLS_LEARN_MODEL`, `SKILLS_LEARN_MIN_TOOLS` (4), `SKILLS_LEARN_DAILY_MAX` (5), `SKILLS_LEARNED_MAX_CHARS` (4000), `SKILLS_LEARNED_LISTED` (20), `SKILLS_LEARNED_STALE_DAYS` (45), `SKILLS_LEARNED_ARCHIVE_DAYS` (120), `SKILLS_VERSIONS_MAX` (20). Migration 6 of the skills store is additive.

**Not in this PR.** Procedures for ERI Code (its sessions keep their own skills, §42.10); a push or daily digest of what ERI learned; merging two similar procedures automatically; learning from private work chats (they open no episode, §54.4).

**Tests.** `brain-assist/tests/test_skills_learned.py` (the tool end to end, the gate, similar → improve by id, listed from tomorrow at the end with a byte-stable prefix, cap and archive to catalog, usage and stale, versions/revert/undo, first version of an old skill, export zip, candidates off, end-of-conversation review create/update/none and never overwriting unread text, memory_end wiring and dry run, «Non va» procedure and bad marks, agents/consult/spaces sets, the Hermes seed script); CANONICAL-order tests and goldens updated (tool block only); `mem0-dashboard/tests/skills.test.mjs` (learned helpers, nginx routes); Android `SkillsApiTest.learnedProcedureDecodes`.

### 159.8 Confidence and promotion (2026-12-09)

**Why.** The cap of §159.3 kept the newest `SKILLS_LEARNED_LISTED` (20) procedures, so a procedure the person relied on for months was pushed out of the prompt by twenty newer ones nobody had used, and one used once a year was archived after `SKILLS_LEARNED_ARCHIVE_DAYS`. The idea is the «instinct» of [Everything Claude Code](https://github.com/affaan-m/ECC) (a learned behaviour carries a confidence that rises when confirmed and falls when contradicted, and is promoted when confirmed enough), reduced to what ERI already counts (`skill_usage`: uses, «Non va», corrections). No model call, no schema change.

**Confidence** (`skills.confidence`, 0–1, deterministic): it starts from why the procedure was written (`explicit` 0.6, `correction` 0.5, `diagnosis` 0.4, `task` 0.3, `import` 0.2: a person who said «remember this» or corrected ERI has vouched for it), closes 15 % of the way to 1 with each confirmed use (read and not marked «Non va»), is multiplied by 0.6 for each answer marked «Non va» that used it and by 0.8 for each correction, and, unless proven, halves every 90 days of non-use beyond `SKILLS_LEARNED_STALE_DAYS`.

**Promotion.** A procedure is **proven** when it has at least `SKILLS_LEARNED_PROVEN_USES` (3) confirmed uses and never a «Non va» nor a correction (`skills.is_proven`). A proven procedure (1) is never archived by age, (2) does not fade, and (3) over the cap competes by confidence, so it stays ahead of newer unproven ones. A single «Non va» ends the promotion until it earns it again. Nothing is deleted or rewritten: promotion only decides what is listed.

**Listing.** `learned_split` keeps the procedures with the most confidence when there are more than the cap (ties: the newest) and lists them in the same order as before (oldest first). The scores are **frozen per local day** at the first prompt of the day (`_day_scores`): a use at noon cannot reorder the learned block in the middle of a conversation, so the cached prefix of §159.3 holds; tomorrow it counts. A restart recomputes them. `SKILLS_LEARNED_CONFIDENCE=0` restores the §159.3 rule exactly (newest stay, archive by age). A person with fewer procedures than the cap and none unused for 120 days sees the same system prompt byte for byte as before.

**API and Studio.** `GET /v1/skills` and `GET /v1/skills/{id}`: `learned.confidence` (0–1) and `learned.state` (`new` | `learning` | `proven` | `contested` | `unused`; the existing `stale` field is unchanged). Studio → Skill shows a «proven» badge next to «new» and the «to review» badges (web; the Android list keeps its current tags).

**Config.** `SKILLS_LEARNED_CONFIDENCE` (default on), `SKILLS_LEARNED_PROVEN_USES` (3).

**Not done.** Promotion to a shared or project-wide skill, and lessons from code sessions, stay approval-based proposals (design: `docs/design/2026-12-08-lessons-and-session-handoff.md`, B1).


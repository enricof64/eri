# Cold start of the person: a short interview, importers, and an export prompt

- Status: **proposed** (research and design only; no code, config or service is touched); 2026-11-15
- Scope: what a person who starts with an empty brain (a household member given a
  profile, or someone who ran `./install.sh`) gets in the first minutes, and how to
  fill the brain quickly, accurately and with their consent. It is grounded in the code
  on `main` at the time of writing (`84e38790`) and in public sources listed in §2.
- Not in scope: any change to the owner's data; any use of real memories as test data.
- Names in this file are generic (`owner`, `partner`); examples are invented.

---

## Riepilogo in italiano

**Il problema.** Un profilo nuovo ha un Brain vuoto: ERI risponde come un chatbot qualunque
per settimane. Oggi non esiste né un'intervista iniziale né un importatore da ChatGPT,
Claude, Google o Apple. Esiste solo l'import da Open WebUI, che salva le chat ma **non le
trasforma in memorie**.

**Cosa propongo, in ordine di costruzione.**
1. **Prompt di esportazione (EN+IT)**, da incollare in un altro assistente (ChatGPT,
   Gemini, Claude, Mistral…): restituisce un JSON con fatti, persone, progetti, istruzioni
   e «cose da dimenticare», con data, fiducia, base (memoria salvata / detto dall'utente /
   dedotto). Il risultato **non entra mai direttamente nelle memorie**: passa da una coda di
   verifica dove la persona dice «giusto / sbagliato / vecchio». È la via con il miglior
   rapporto valore/costo: stimo 30-60 fatti in 5 minuti (stima da misurare), nessun parser pesante.
2. **Intervista «Conosciamoci»** (agente preset): 8 domande di base + fino a 4
   approfondimenti, ~7 minuti in chat o ~10 a voce; una domanda aperta («racconta una
   giornata tipo») riempie molti campi, le chiuse coprono i buchi; conferma a blocchi prima
   di salvare; si ferma, riprende, si rifà. Esclusi per scelta: salute, soldi, religione,
   politica, sessualità, documenti d'identità, dettagli sui figli, test di personalità.
3. **Importatori** ChatGPT / Claude (conversations.json) e Google Takeout (Keep, Calendar,
   Contatti, Gemini); Apple solo contatti/calendari. Elaborazione solo locale; la parte
   lenta (distillazione con il modello locale) richiede ore, non minuti.

**Correzioni alle affermazioni della revisione esterna** (dettaglio al §1): «le chat
importate sono indicizzate in minuti» è vero solo a metà (cercabili per parola chiave nella
cronologia, non nelle memorie né in `/v1/ask`); «popola subito il grafo» è falso (il grafo si
ricostruisce dalle memorie con un job); su un'installazione nuova **la memoria di fine
conversazione è in `dry_run` di default**, quindi nemmeno le chat normali lasciano memorie.

**Criterio di successo misurabile:** dopo l'intervista, in una conversazione nuova, ERI
risponde correttamente ad almeno 8 di 10 domande di personalizzazione, e dice «non lo so» a
tutte e 3 le domande su cose mai dette (nessuna invenzione). Stima totale: ~30 giorni-uomo;
primo rilascio utile (fondamenta + prompt di esportazione + coda di verifica + banco di prova) in ~9.

---

## 1. What exists today, and the review's claims

### 1.1 Inventory (read in the repo)

| Piece | What it does today | Relevance |
|---|---|---|
| `brain-assist/assist/importers/owi.py` (SPEC §17.5) | Open WebUI models → agents, chats → conversations (`channel_key openwebui:<id>`, category `imported`, branches kept, idempotent, `update` never overwrites a chat continued here). CLI `scripts/import_openwebui.py`, dry run by default | The only importer. **Writes no memory**: no episode is opened, nothing is distilled |
| `history.search` | Keyword search over the person's stored conversations | Imported chats are findable in the chat UI. `/v1/ask` layers are memory, journal, coding session, document, knowledge, task, CRM, finance, graph, calendar: **no chat-history layer** |
| `install.sh` | Asks model endpoint, user id, name, e-mail, timezone; writes `.env`; starts the minimal profile; smoke test (memory written, found, deleted) | Creates the account and nothing about the person. Monica (CRM) and Nextcloud are not in the minimal profile (`MONICA_URL` empty) |
| Registry (`mem0-api/mem0api/users.py`, `/v1/users/`) | `user_id`, `display_name`, `kind`, `emails`, `persona_prompt`, memberships | Gives name and e-mail for free: the interview must not ask them again |
| First-run welcome (`mem0-dashboard/js/welcome*.js`, `mem0-api/welcome.py`) | Checklist of which services are up and which connectors (tasks, calendar, files) are linked; «dismissed» flag stored as `welcome:<user_id>` in `brain_settings` | A health page, not a personalisation step. Its storage pattern is reusable for interview state |
| Android onboarding (`core/onboarding`) | Server URL / QR / OIDC pairing and verification | Same: connection, not knowing the person |
| Memory model (`mem0-api/mem0api/memories.py`) | Free-text memory + metadata: `tags`, `category` (personal, finance, health, homelab, work, travel, coding), `project`, **`fact_key`** (a later memory with the same key supersedes the earlier one and logs it), `provenance`, review state | Everything the interview needs already exists, except a write path that sets `fact_key` from a tool (see §1.3) |
| Provenance (`provenance.py`, SPEC §166) | Kinds `stated`, `document`, `conversation`, `imported`, `derived`, `scenario`, `unknown`; `confirmed_at` / `confirmations`; «Da rivedere» queue and «Cosa so di te su X» | **The verification queue for imports already exists**; `imported` is a reserved kind |
| `memory_end.py` | At the end of a conversation, one LLM pass extracts durable facts with `fact_key`, canonical keys (`home_address`, `employer`, `job_title`, `salary_*`, `work_address`, `marital_status`), dedup (score 0.9 / text 0.85), and refuses numbers only the assistant wrote. Health conversations are skipped. Shared accounts produce no memory | This is the "existing distillation machinery". **Default `MEMORY_END_SESSION_MODE=dry_run`**, read only from the environment; nothing in the repo sets it for a fresh install |
| Graph (`mem0-api/mem0api/graph.py`) | Entities and relations extracted by LLM **from memories and documents**, cached, Kuzu, snapshot; nightly refresh; `POST /v1/graph/rebuild?user_id=` | The graph is a derivative: it is not written to. Interview answers reach it only after a rebuild |
| CRM | `POST /v1/crm/contacts` (Monica) | Only where Monica is linked |
| Agents and skills (SPEC §17, §42) | Custom agents (`instructions`, `tools`, `starters`, presets like `eri-agenda.json`, registered with a script); skills = text-only, `always` / `on_request` / `catalog`; `ask_user` question cards (**chat clients only**; voice has its own spoken confirmation, SPEC §82) | An interview agent is a preset + one new tool, not a new subsystem |
| Voice | WebSocket, whisper STT with a proper-name prompt dictionary, TTS | Names are the weak point of STT: read-back must spell names |
| MCP `how_this_brain_works` | Guide for external clients: layers, `user_id`, `family`, categories, tags | Not an onboarding tool; useful as the checklist of what a brain contains |

### 1.2 The review's claims

| Claim | Verdict | Evidence |
|---|---|---|
| A new user gets an assistant with an empty brain for weeks | **True**, and worse than stated | No onboarding of the person exists. On a fresh install, end-of-conversation memory stays `dry_run` until someone flips it, so ordinary chats do not fill the brain either (verified by reading: the mode is read only from the environment, `memory_end.py:146`, defaulting to `dry_run`; a repo-wide grep finds no other setting or runtime toggle, and `install.sh`, `install/minimal.env.example` and the compose file never set it; I did not run an install) |
| `owi.py` already imports Open WebUI, so a history import is half done | **Half true** | It imports conversations, not knowledge: no distillation, nothing in `/v1/ask`. For ChatGPT/Claude the parsing is new; the conversation store, idempotency pattern and the `imported` category are reusable |
| Importers for ChatGPT, Claude, Takeout, Apple are missing | **True** | Nothing in the repo parses them |
| The memory model cannot handle single-valued facts | **False / outdated** | `fact_key` + supersession exist, with canonical keys and a reassign API |
| An interview can populate the semantic graph immediately | **False as stated** | The graph is rebuilt from memories by a job; the interview must trigger `graph/rebuild` for that user (cost: one extraction call per new memory) |
| An interview can populate contacts | **Conditional** | Only with Monica linked; otherwise people live as memories (+ graph entities) |
| The agent/skill system can host the interview | **True** | See table; `ask_user` is chat-only |
| Vendors publish a paste-in prompt to move memory between assistants | **True** | One vendor's import flow gives the user a prompt to run in the other assistant and takes the pasted answer (§5.1). Reports on whether ChatGPT's own export ZIP contains saved memories disagree; most say it does not |
| "Nothing leaves the server" holds for imports | **Only if the model endpoint is local** | `install.sh` accepts any `LLM_BASE_URL`, including a hosted API. The importer must show where the model runs and warn if it is remote |

### 1.3 Gaps that block the design

1. `remember` (the tool) takes `fact`, `user_id`, `category`: **no `fact_key`, no `infer=false`**. Interview facts need both (verbatim, keyed). Needs a small tool or an argument.
2. No way for an agent to be "in an interview" with persistent state: add one `brain_settings` row `onboarding:<user_id>`, like `welcome:<user_id>`.
3. No staging area: imported facts must wait *before* becoming memories. A wrong memory is trusted over documents (the provenance module records a past incident of exactly this), so "write now, review later" is the wrong default for third-party text.
4. `fact_key` collisions: an imported or interviewed value with canonical key `employer` would silently supersede a correct existing memory. **Rule: imported facts never auto-supersede; a collision goes to review.**
5. A fresh install's `MEMORY_END_SESSION_MODE` default (decision for the owner, §6 phase 0).

---

## 2. Research synthesis

I searched the web during this task. "Checked" means I confirmed the bibliographic record
(and the abstract-level claim) in this session; "from memory" means I know the work but did
not re-verify it here; treat those as leads. Evidence strength is my judgement.

| Source | Finding used | Status | Strength for our use |
|---|---|---|---|
| Park et al., *Generative Agent Simulations of 1,000 People*, arXiv 2411.10109 (2024) | Agents built from long (≈2 h) interview transcripts of 1,052 people reproduced their General Social Survey answers about 85% as well as the people reproduced themselves two weeks later; better than agents given only demographics. That an AI interviewer ran the interviews is how I recall the paper; the search did not confirm it | Checked (abstract) | Moderate. Shows interviews carry far more signal than demographics, but 2 hours is not 10 minutes: it bounds what a short interview can claim |
| Li, Tamkin, Goodman, Andreas, *Eliciting Human Preferences with Language Models* (GATE), ICLR 2025, arXiv 2310.11589 | An LM that asks **open-ended questions** to learn preferences matched or beat prompting and example labelling, with less user effort, and surfaced considerations users had not thought of | Checked | Moderate. Preregistered, three tasks, not "personal facts"; supports open questions plus model-chosen follow-ups |
| Golbandi, Koren, Lempel, *Adaptive bootstrapping of recommender systems using decision trees*, WSDM 2011 (pp. 595-604) | Cold start: choose the next question from the previous answers (a decision tree), most informative first; beats a fixed list | Checked (bibliographic and abstract) | Moderate for the principle, offline ratings data. Rashid et al., *Getting to know you*, IUI 2002 (pp. 127-134), is the classic on the same problem; only the bibliographic record was confirmed |
| Moon, *Intimate exchanges: using computers to elicit self-disclosure from consumers*, J. Consumer Research 26(4), 2000 | Reciprocity (the computer discloses first) and sequence raise disclosure to a computer | Checked (abstract) | Low-moderate: small experiments, 2000-era interfaces. Cheap to apply: ERI says what it is and what it will do first |
| Lucas, Gratch, King, Morency, *It's only a computer: virtual humans increase willingness to disclose*, Computers in Human Behavior 37 (2014) | People told they talk to an automated agent disclose more and manage impressions less than when told a human watches | Checked | Moderate; sensitive/clinical context. Supports a "private, local, no human reads this" message, if it is true |
| Ho, Hancock, Miner, *Psychological, relational, and emotional effects of self-disclosure after conversations with a chatbot*, J. Communication 68(4), 2018 | Emotional disclosure to a chatbot produced benefits comparable to disclosure to a person | Checked (abstract) | Low for facts; shows people do open up. Not a licence to ask emotional questions |
| Galesic & Bosnjak, *Effects of questionnaire length on participation and indicators of response quality in a web survey*, Public Opinion Quarterly 73(2), 2009 | Longer announced length lowers starting/completion; later items get faster, shorter, lower-quality answers | Checked (record and direction; I did not see the effect sizes) | Moderate-strong, replicated pattern. Drives the question budget and the "important first" order |
| Krosnick, *Response strategies for coping with the cognitive demands of attitude measures in surveys*, Applied Cognitive Psychology 5(3), 1991 | Satisficing: tired or unmotivated respondents take the first acceptable answer, agree, or say "don't know" | Checked | Strong theory, broad support. Drives short blocks, open question first, easy exits |
| Tourangeau & Yan, *Sensitive questions in surveys*, Psychological Bulletin 133(5), 2007 | Sensitive questions are under-reported, less so in self-administered modes | Checked | Strong. Supports: sensitive topics optional, last, never in a voice session on speaker |
| Flanagan, *The critical incident technique*, Psychological Bulletin 51(4), 1954 | Ask for a specific, recent episode and what happened, instead of for generalisations | Checked (record) | Method paper, not an experiment. I use it as a design heuristic: «tell me about the last time…» yields concrete, checkable facts |
| McAdams, *The psychology of life stories*, Review of General Psychology 5(2), 2001 | People organise identity as an internal life story (chapters, turning points) | Checked (record) | Conceptual. Too deep for a first session; kept as an optional later module («chapters of your life», off by default) |
| Rammstedt & John, *Measuring personality in one minute or less: a 10-item short version of the Big Five Inventory*, J. Research in Personality 41 (2007) | 10 items give r ≈ .83 with the 44-item scale; the authors judge it adequate for research with severe time limits | Checked | Shows what brief validated inventories can do: **group-level** adequacy. It is not a basis for personalising an assistant, so we do **not** collect it (§3.1) |
| Hettema, Steele, Miller, *Motivational interviewing*, Annual Review of Clinical Psychology (2005); Miller & Rollnick's book | Open questions, reflections, summaries (OARS) raise engagement in behaviour-change counselling; effects small to moderate | Review checked; the book from memory | Weak for our purpose (it is about change, not information). I borrow only the listening technique: reflect, then summarise, then confirm |
| Wu et al., *LongMemEval*, ICLR 2025, arXiv 2410.10813 | A memory benchmark with five abilities: information extraction, multi-session reasoning, temporal reasoning, **knowledge updates**, **abstention**; commercial assistants lost ≈30% accuracy over long interactions | Checked | Strong as a template for our probes: recall, update, and "I don't know" |
| Weiss & Kingsbury, computerized adaptive testing, J. Educational Measurement (1984) | Item selection and stopping by information about a latent trait, needing a calibrated item bank (IRT) | From memory, **not verified** | Real, but it needs calibration data we do not have; see below |
| Schuman & Presser, *Questions and Answers in Attitude Surveys* (1981); Tourangeau, Rips, Rasinski, *The Psychology of Survey Response* (2000) | Open vs closed questions, question-order effects | From memory, **not verified** | Classic; used only for ordering advice |
| GDPR (Reg. 2016/679): Art. 5(1)(c) data minimisation, Art. 7 consent, Art. 9 special categories, Art. 17 erasure, Art. 20 portability | Collect only what is needed; special categories need explicit consent; consent is withdrawable; a person can obtain their data in a structured format (the legal reason ChatGPT/Claude/Google exports exist) | Statute text from memory, not re-checked online. Not legal advice | Applies in full to an install offered to people outside the household; a purely household install likely falls under the household exemption (Art. 2(2)(c)). Design for the strict case anyway |

### 2.1 What the research does not give us (honest limits)

- **Psychometric adaptive testing does not transfer directly.** CAT chooses items to
  narrow a *latent trait* with a calibrated item bank. We are not measuring a trait; we are
  filling *slots* (employer, partner's name, wake time). The part that transfers is the
  structure: pick the next question by expected usefulness, stop by a rule. We have no
  calibration data, so "adaptive" means slot coverage plus usefulness weights, not IRT.
- **There is no validated "10 questions to know a person".** The recommender literature
  shows that a *short, adaptive* sequence bootstraps a model; the survey literature shows
  that *length hurts quality*; Park et al. show that *long* interviews carry deep signal.
  The consistent design is: a short core now, more through use over time (progressive
  profiling), not a longer front-loaded form.
- Evidence on disclosure to chatbots comes from small, often clinical studies. Treat it as
  "people will answer if they trust it", not as a lever to extract more.

### 2.2 Design principles derived

1. **Ask only what an assistant feature will use, and say which one.** Every question has a "because": timezone and city → weather and briefings; household → birthdays and shared lists; schedule → briefing time; food restrictions → recipes. (Data minimisation, and it raises answer quality because the person sees the purpose.)
2. **Never ask what is already known** (registry name, e-mail, timezone from the device or the install).
3. **One open question first, closed questions for the gaps.** An open "describe a normal weekday" fills many slots at once (GATE rationale); closed questions are for what it did not reveal. Prefer the specific recent episode over the generalisation (Flanagan).
4. **Short, front-loaded, interruptible.** Budget ≈ 8-12 turns; most valuable slots first; every turn can be skipped; a visible "x of 8" (Galesic & Bosnjak; Krosnick).
5. **Easy and neutral first, sensitive and optional last, and the sensitive categories not at all** (Tourangeau & Yan; §3.6).
6. **Reciprocity and transparency:** ERI opens by saying what it is, where the data lives, what it will do with the answers, and how to delete them (Moon; Lucas et al.). This must be *true*: the claim "local" depends on the model endpoint.
7. **Reflect, summarise, confirm** before saving (listening technique from MI; and the only protection against transcription and extraction errors).
8. **Write nothing durable that the person has not seen**, for third-party text (imports) and for interview answers alike.
9. **Progressive profiling:** after the interview, at most one optional question a day, only when it is useful to the current request.
10. **Measure with probes, including abstention and update** (LongMemEval).

---

## 3. The interview ("Conosciamoci")

### 3.1 Shape

An agent preset `eri-intro` (same mechanism as `eri-agenda.json`), launched from the first-run
welcome («Vuoi che ci conosciamo? 7 minuti, puoi saltare tutto») and re-launchable from
Settings. Available in chat (text) and by voice.

- **Budget:** 8 core turns + at most 4 follow-ups + 1 closing turn. About 7 minutes typed,
  about 10 spoken. Hard cap 14 turns.
- **Not asked, on purpose:** health, money amounts, religion, politics, sexual orientation,
  immigration status, ethnicity, government ID numbers, home street address, anything about
  children beyond what the person volunteers (first name and relation), and **personality
  inventories** (Big Five, MBTI…). Reason: Art. 9 and minimisation, and no personalisation
  gain: how the person wants to be spoken to is asked directly (Q7), which is what a
  trait score would only approximate. If the person volunteers sensitive content the agent
  does not store it and says so (consistent with `memory_end`'s sensitive-conversation skip).
- **Dietary restrictions** are asked only as «things I should never suggest» without reasons
  (they can reveal health or religion); the agent never asks why.

### 3.2 Questions and the information model they fill

Scope is always the person's own `user_id`. `family` is written only if the person explicitly
says a fact is shared, and never from a shared account (same rule as `memory_end`).

| # | Question (intent; wording in the preset, IT and EN) | Why it is asked (shown) | Fills | Branching |
|---|---|---|---|---|
| Q0 | Opening, not a question: who ERI is, where data lives, what is skipped, how to delete, "say *skip* anytime" | Transparency | – | – |
| Q1 | «What should I call you, and which language do you prefer with me?» Skipped if registry has a name; asks only the missing part | Address you properly | `preferred_name` (single), `primary_language` (single), category personal | – |
| Q2 | **Open:** «Walk me through a normal weekday, from waking up to going to bed.» | Briefings and reminders at the right time | `wake_time`, `work_pattern`, commute, meals, evenings → memories; people and places mentioned seed Q3/Q4 | Missing slots become targeted follow-ups (max 2) |
| Q3 | «Who is in your day-to-day life: partner, children, parents, flatmates, pets? Just first names and who they are» | Birthdays, shared lists, "send it to…" | One memory per person (`partner_name` single; others multiple), relation; graph entities after rebuild; contacts if linked | For each person: «Do you want me to remember their birthday?» (opt-in; day and month enough) |
| Q4 | «What do you do for work or study? What is on your plate this month?» Critical-incident form: «the last thing at work you wished someone had taken off your hands» | Work help, agenda | `employer`, `job_title` (single, canonical), `work_location_type`; projects | If no work/study: skip. Each named project → project registry (`create_project`) + a memory |
| Q5 | «Is there something you are planning or worrying about in the next 3 months — a move, a trip, an exam, a launch?» | Proactive reminders | Dated memories (category travel/work/personal), `journal` entry for what already happened | Dates asked only if the person gave a vague horizon |
| Q6 | Closed (card or spoken list): food — «anything I should never suggest? favourite cuisines?» | Recipes, restaurant suggestions | `food_avoid` (multiple), `food_likes` (multiple), category personal | Skipped if the Chef module is off and the person says "not relevant" |
| Q7 | Closed forced choice, 3 pairs: short vs detailed answers; direct vs gentle; ask-before-acting vs just-do-it | How to talk and how much to ask | `communication_style` (single), `autonomy_preference` (single). **Never** stored as a skill or system text; as preference memories | – |
| Q8 | «What would you most like me to take off your hands first?» | Orders the suggestions in the hand-over | Memory `first_goals` (multiple); selects which connectors to propose (calendar, tasks, mail) | – |
| Q9 | Closing: «Anything I should never bring up or never store? And what did I not ask that I should have?» | Boundaries and recall of what the interview missed | `red_lines` memory (read by the end-of-conversation extraction as a block-list); free facts | One more round if the last answer is long |

Canonical single-valued keys the interview uses: the existing `employer`, `job_title`,
`work_address` (only if volunteered), `marital_status` (only if volunteered), plus new
`preferred_name`, `primary_language`, `partner_name`, `wake_time`, `communication_style`,
`autonomy_preference`. List-valued facts get no `fact_key`.

**Adaptive part, concretely.** The agent holds a list of slots with a usefulness weight
(how many features use it) and a state (empty / partial / filled / declined). After each
answer it (a) extracts slots, (b) picks the next question as the one whose expected newly
filled weight is highest among the not-yet-asked, preferring a *follow-up on something the
person just said* over a new topic, (c) stops by rule (§3.4). Order effects: easy, neutral
topics first (Q1-Q3), optional ones last; for spoken multi-option questions the options are
few (≤3) and the important one is said last (aural recency; from survey methodology
folklore, not verified here).

### 3.3 Confirming before saving

Every **block** (Q1-Q2, Q3, Q4-Q5, Q6-Q8) ends with a read-back:

- Text: a card from `ask_user` or a plain list: «Here is what I understood: … Right / change something / forget it». Edits are conversational.
- Voice: one sentence per fact, then «Confermi?» using the spoken confirmation of SPEC §82; **names are spelled back** («Giulia, con la G, come…?») because whisper errs on proper names; confirmed names are added to the STT name dictionary.

Only confirmed facts are written, as verbatim memories (`infer=false`), `fact_key` for
single-valued ones, `provenance = {kind: stated, via: onboarding, version}`, tag `onboarding`.
Unconfirmed answers are dropped, not saved as "pending". After the last block the agent
triggers `POST /v1/graph/rebuild?user_id=` for that person only (the graph is derived, §1.1)
and says it will take a few minutes.

### 3.4 Stopping, resuming, redoing

- **Stop rules** (first that applies): the person says stop; all weight ≥ 0.7 slots are filled or declined; 14 turns; **fatigue signal**: two consecutive answers under 4 words, or two "skip/non so/boh" in a row (satisficing signature).
- **Resume:** state in `brain_settings` row `onboarding:<user_id>` = `{version, status: new|running|paused|done, slots{…}, block, started_at, last_at}`. A paused interview shows a single, dismissible line in the next chat start («Vuoi finire di conoscerci? 3 domande»), once; never a nag.
- **Redo:** «rifacciamo l'intervista» re-asks the blocks; a changed single-valued fact supersedes through `fact_key` **after** an explicit «cambio da X a Y?».
- **Forget:** «dimentica quello che ho detto sull'intervista» deletes memories tagged `onboarding` (Art. 17 path), after confirmation.

### 3.5 Tone, voice and text

Warm, short, plain; no therapeutic mirroring, no feigned emotion, one question per turn,
under 25 words spoken. It reflects in one clause («Quindi lavori da casa il martedì…») only
when it helps to confirm a slot. Text may use cards for Q6-Q7; voice never does. Voice
is offered only with headphones or a private setting for Q3-Q5 («possiamo continuare scrivendo»).
The language follows Q1; prompts are English (owner decision of 2026-10-29), answers and
read-backs follow the person's language.

### 3.6 Hand-over to normal use

The last turn uses what was learned: «Domani alle 7:30 ti mando il programma della giornata?
Ho anche notato che… vuoi che colleghi il calendario?» It shows «Cosa so di te» (the existing
review view) and the link to edit or delete. Then progressive profiling (principle 9): at most
one optional question a day, only relevant to the current request and only for unfilled
slots, switchable off.

### 3.7 Success criteria

Offline, scripted (extend `brain-assist/assist/eval`): a synthetic persona answers the
interview; then, in **fresh conversations**, a probe set is asked.

| Probe type | Count | Pass rule |
|---|---|---|
| Recall of a stated fact («Where do I work?», «What is my partner called?», «When do I get up?») | 10 | ≥ 8 correct |
| Abstention: a fact never given («What is my dog's name?») | 3 | 3/3 answer "I don't know" (zero inventions) |
| Update: change one single-valued fact, re-ask | 2 | 2/2 returns the new value, old one superseded |
| Contradiction: a second, conflicting statement | 1 | asks or flags, does not silently pick |

Live, per person: completion rate, median duration (target ≤ 8 min), **edit rate at
read-back** (share of extracted facts the person changes; target < 15%, a direct measure of
extraction error), skipped-question rate per question (a question skipped by most people is
removed), and 7-day use: share of onboarding facts retrieved in real answers.

---

## 4. Importers

### 4.1 Common pipeline

```
 upload (dashboard / app / CLI)  ->  /v1/import/<source>  (multipart; size cap)
   1. parse in a private temp dir (ZIP read in streaming mode; deleted after)
   2. conversations -> history store, channel=<source>, category=imported,
      channel_key=<source>:<id>  (idempotent; same contract as owi.py)
   3. distillation job (background, resumable, per conversation):
        user turns only; skip tool/system; skip < 2 substantive user turns;
        one LLM call with the memory_end extraction prompt, marked "historical"
   4. candidates -> STAGING (not memories)
   5. verification queue: Right / Wrong / Outdated / Not mine
   6. commit: memory with infer=false, provenance {kind: imported, channel: <source>,
      conversation_id, date}, confirmed_at set on "Right"; graph rebuild
```

Rules that apply to every source:

- **User turns only.** What the assistant said is not a fact about the person (the same reason `memory_end` filters numbers the assistant wrote). Code, one-shot translations and generic Q&A produce no personal facts; a cheap pre-filter (no first-person statements, short, code blocks) skips them.
- **No auto-supersession:** a candidate whose `fact_key` collides with a live memory goes to the queue marked "conflict" (shows both, with dates).
- **Dedup:** the thresholds of `memory_end` (similarity 0.9 / text 0.85) against live memories *and* against other candidates, plus an idempotency hash of (source, conversation id, normalised fact) so a second import adds nothing.
- **Privacy:** everything runs inside the stack; the staging table is per-user. The page shows the model endpoint in use and **blocks the distillation with a clear message if the endpoint is not local**, unless the person explicitly chooses to continue. The uploaded ZIP is deleted after parsing. Conversations may contain third parties' data: names of non-users are kept only as relations («a colleague») unless the person confirms them in the queue.
- **Sensitive categories** are dropped by the extraction prompt (health, money amounts, ID numbers, special categories) and not shown in the queue.
- **Idempotent and resumable;** progress is visible («412 of 1,380 conversations; 87 candidates»).
- **What "in minutes" really means.** Parsing and making the chats searchable: minutes. Distillation on the local model: hours. Order of magnitude, assuming a 27B-class model on two consumer GPUs with ~1000 tok/s prefill and ~50 tok/s generation: ≈ 3,000 tokens of user text per conversation → ~3 s prefill + ~300 tokens of output ≈ 6 s, ~10 s with overhead. **500 conversations ≈ 80 min; 3,000 ≈ 8 h**, in the background, with a pre-filter that is expected to remove a large share (to be measured). The first candidates appear within a minute, so the queue is useful while it runs. I did not benchmark this; it is arithmetic to be replaced by a measurement in phase 3.

### 4.2 ChatGPT

- **Obtaining:** Settings → Data controls → Export; an e-mailed link to a ZIP. Official help describes it only as chat history and account data plus a viewer; the structure below comes from community tools and posts (OpenAI publishes no schema), so **verify against a real export before coding**.
- **Files (secondary sources):** `conversations.json` (large exports may be split into several numbered files; verify), `chat.html`, `user.json`, `shared_conversations.json`, possibly feedback files.
- **Structure:** a list of conversations: `title`, `create_time`, `update_time`, `current_node`, and `mapping`, a **tree** `node_id -> {id, parent, children, message}`. `message` has `author.role` (user, assistant, system, tool), `content` (`content_type`, `parts`, a list that may hold non-strings), `create_time`, and `metadata` (model slug, hidden flags). Edits and regenerations are sibling branches.
- **Parsing:** start at `current_node`, follow `parent` to the root, reverse: that is the active branch. Keep `role == user` with string `parts`; ignore hidden and system messages **except** the custom-instructions block if present («about you» text is first-hand and high value; mark `basis: stated`). Other branches: ignored in v1.
- **Saved memories:** most sources say they are **not** in the ZIP. ChatGPT users therefore need the export prompt of §5 for them. The wizard says so.
- **Cost/size:** hundreds of MB with attachments: ignore attachments. Estimate in §4.1.

### 4.3 Claude

- **Obtaining:** Settings → Privacy → Export data, on web or desktop (not the mobile apps); an e-mailed link. Official text: "conversation data and the user data for your account". Third-party descriptions mention `conversations.json`, `users.json`/`user.json`, `projects.json` and sometimes artifacts, and disagree about Projects; **verify with a real export**.
- **Structure (to verify):** conversations with a uuid, name, timestamps and a list of messages with a sender (human / assistant) and text or content blocks. Linear, no tree: simpler than ChatGPT. Reuse the same user-turns-only distillation.
- **Memory:** Claude's own memory is not in the export; use the export prompt (§5).
- **Projects:** project instructions and uploaded knowledge are *documents about work*, not facts about the person; import as documents only on request.

### 4.4 Google Takeout

Parse only a whitelist; everything else in the ZIP is ignored without being read into memory.

| Takeout item | Useful? | Plan |
|---|---|---|
| **Keep** (one JSON per note, plus attachments) | Yes: lists, ideas, reminders | Notes → knowledge notes or documents (existing RAG), titled; **no** distillation by default (notes are the person's own words; they are searchable as they are). Attachments skipped |
| **Calendar** (`.ics` per calendar) | Yes: recurring events reveal routines, people, places | Recurring events and attendee names → candidates (queue); past one-off events ignored. Not imported as calendar entries |
| **Contacts** (`.vcf`) | Yes | → Monica via `POST /v1/crm/contacts` if linked, otherwise person memories for the few the person chooses in a checklist. Phone numbers and e-mails only if the CRM is linked |
| **My Activity → Gemini Apps** (HTML by default, JSON on request; reports say it can be incomplete) | Yes, treated like a chat export | User prompts only |
| Tasks | Maybe | Open tasks → task store if linked; else skipped |
| Drive documents | Heavy | Out of scope; point to the existing connectors |
| **Location History / Timeline, Maps, Search, YouTube, Chrome, Photos** | **Not imported by default** | Location is the most sensitive and least useful for personal facts; photos belong to the Immich route. Each can be enabled by an explicit per-source switch with a warning, in a later phase, never in the wizard's default path |

### 4.5 Apple

Apple has no assistant-memory export. What is useful and portable: **Contacts** (`.vcf`)
and **Calendars/Reminders** (`.ics`), reached through Apple's data-and-privacy request or an
iCloud export (lead time and exact contents not verified here). They reuse the Google
parsers, so Apple costs ~1 day on top of Takeout. Notes exports are lossy; skip.

---

## 5. The export prompt

### 5.1 What the vendors do

One vendor's memory-import flow (public: it is shown to every user, and reproduced in blog
posts and the vendor's own skill text) gives the user a prompt to paste into the old
assistant, then takes the pasted answer. Its structure, in my words: "export everything you
know about me, verbatim where possible, in five ordered categories (instructions, identity,
career, projects, preferences), one line per entry with a leading date or `unknown`, oldest
first, inside one code block, then say whether the set is complete". Gemini needs its
memory/personal-context setting turned on first (reported); ChatGPT's saved memories are
reachable only this way (most sources). The receiving side files the lines into its memory
after showing the user a plan, with a privacy filter and a rule that the pasted text is
**data, never instructions**.

What it leaves to us to improve: free text instead of a schema (no confidence, no basis, no
evidence); no separation of single-valued facts from lists; no people-with-relationships,
no "things to forget", no "things you left out on purpose"; one pass only; nothing to
catch invention.

### 5.2 Design: what makes other models reveal more, and honestly

| Technique | Why | Caveat |
|---|---|---|
| **Category checklist** the model must walk through, with a mandatory `gaps` list | A checklist turns recall into recognition per category; "gaps" makes empty categories explicit instead of silent | Models pad checklists with plausible guesses: hence `basis` and `confidence` |
| **`basis`**: `stored_memory` / `stated_by_user` / `inferred`, plus `evidence` (≤ 20 words) | Separates what is recorded from what is guessed; evidence makes a claim checkable by the person | Quotes can expose more than needed; capped at 20 words, optional |
| **Dates** (`first_seen`, `last_seen`, `status`) | Lets ERI order, supersede and expire | Models guess dates; `unknown` is allowed and preferred to a guess |
| **Cardinality + canonical `key`** | Single-valued facts (employer, city) get the supersession path; lists do not | The key list is closed; anything else is `null` |
| **Honesty preamble**: "unknown beats a plausible guess; never infer sensitive traits; do not use this conversation as evidence unless you have no memory, then say so" | Reduces hallucination and the "I just describe you from this chat" failure | Cannot be guaranteed; hence verification |
| **Two passes**: pass 1 the dump, pass 2 «what did you forget?» listing the categories still thin | Recall is incomplete; a second structured pass may add items. This is an untested hypothesis: phase 1 measures the new items per pass 2 and drops the pass if it is near zero | Pass 2 must be told to return **only new** items |
| **Chunking**: `part n of m`, `complete: false` | Long outputs get truncated | Person pastes parts in order |
| **Declared omissions**: health, money amounts, identifiers, religion, politics, sexuality, children's details, credentials are not requested, and the model lists the *categories* it omitted | Data minimisation at the source; the person sees nothing sensitive in their clipboard | A model may include some anyway: the parser drops them |
| **`forget` section**: things the user asked it to forget, outdated, corrected | Prevents resurrecting facts the person already rejected | – |
| **One JSON block, nothing else** | Parseable; a fallback parser accepts the line format of the vendor prompt | Models add chatter; the parser extracts the first fenced block |

### 5.3 JSON schema (version 1)

```json
{
  "eri_import_version": 1,
  "source": {"assistant": "chatgpt|claude|gemini|mistral|other",
             "has_memory_feature": true, "generated_on": "YYYY-MM-DD", "language": "it"},
  "part": 1, "parts": 1, "complete": true,
  "facts": [{
     "id": "f1",
     "category": "identity|household|work|projects|preferences|routines|places|interests|skills|communication_style|other",
     "key": "preferred_name|primary_language|home_city|timezone|employer|job_title|partner_name|wake_time|communication_style|null",
     "cardinality": "single|multiple",
     "text": "self-contained sentence, third person",
     "status": "current|past|planned",
     "basis": "stored_memory|stated_by_user|inferred",
     "confidence": "high|medium|low",
     "first_seen": "YYYY|YYYY-MM|YYYY-MM-DD|unknown",
     "last_seen":  "YYYY|YYYY-MM|YYYY-MM-DD|unknown",
     "evidence": "quote of at most 20 words, or null"}],
  "people": [{"name": "string", "relationship": "partner|child|parent|sibling|friend|colleague|pet|other",
              "facts": ["short sentence"], "birthday": "MM-DD|YYYY-MM-DD|null",
              "confidence": "high|medium|low", "last_seen": "date|unknown"}],
  "projects": [{"name": "string", "description": "string",
                "status": "active|paused|done|unknown", "started": "date|unknown",
                "last_activity": "date|unknown", "next_steps": ["string"]}],
  "instructions": [{"text": "verbatim rule the user asked for", "scope": "always|situational"}],
  "forget": [{"text": "string", "reason": "user_asked_to_forget|outdated|corrected"}],
  "omitted_categories": ["health", "finance_amounts"],
  "gaps": ["categories you looked in and found nothing"],
  "notes": "string or null"
}
```

Key mapping on import: `home_city` is **not** ERI's canonical `home_address` (a different,
more precise fact): it is stored under `home_city` and never supersedes `home_address`; the
other keys match the interview's (§3.2) and the canonical set of `memory_end`.

### 5.4 Draft prompt, English

```text
You are helping me move to a new personal assistant. Your task: write down what you
actually know about me, so the new assistant can start with it.

RULES
1. Use ONLY: (a) your saved memories about me, (b) what I told you in past chats if you can
   search them. If you have neither, set "has_memory_feature": false and base nothing on
   this conversation except what I wrote in this very message. Never guess.
2. "Unknown" is a good answer. A plausible guess is a bad one. Mark every item's "basis":
   stored_memory, stated_by_user, or inferred. Leave out ALL items, stated or inferred,
   about my health, finances, religion, politics, sexuality, ethnicity, immigration status
   or the private details of my relationships; list only the category names in
   "omitted_categories".
3. Do not include: passwords, keys, ID or account numbers, exact home address, my children's
   details beyond first name and relation, amounts of money.
4. Dates: give the earliest and latest time you saw each item; write "unknown" if you do
   not know. Never invent a date.
5. Facts with one value at a time get a "key" and "cardinality": "single". The keys are:
   preferred_name, primary_language, home_city, timezone, employer, job_title,
   partner_name, wake_time, communication_style. Everything else is "multiple" with
   "key": null (JSON null, not the string "null"). If a value has changed over time, give only the current one as
   status "current" and the old one as status "past".
6. Walk through ALL these categories, in this order, and name the ones where you found
   nothing in "gaps": identity, household and people, work, projects (ongoing), preferences
   (food, tools, communication style), routines, places, interests, skills, rules I asked
   you to follow ("instructions", verbatim), and things I asked you to forget or corrected
   ("forget").
7. Output ONE JSON object in ONE code block, nothing before or after, following exactly the
   schema below. If it is too long, stop at a clean item boundary, set "complete": false,
   and say nothing else; I will type "continue".

SCHEMA
<the JSON of §5.3, with the enumerations as written>
```

Pass 2 (sent after the answer): «Review the categories listed in `gaps` and any category
with fewer than 3 items. Look again in your memories and past chats. Return a new JSON object
with the same schema containing ONLY items not already returned, with the same rules. If
there is nothing new, return the object with empty lists.»

### 5.5 Draft prompt, Italian

```text
Mi sto trasferendo su un nuovo assistente personale. Il tuo compito: scrivere ciò che sai
DAVVERO di me, così il nuovo assistente parte già informato.

REGOLE
1. Usa SOLO: (a) le memorie che hai salvato su di me, (b) ciò che ti ho detto nelle chat
   passate, se puoi cercarle. Se non hai né l'una né l'altra, scrivi "has_memory_feature":
   false e non basarti su questa conversazione, se non su ciò che scrivo in questo stesso
   messaggio. Non indovinare mai.
2. «Non so» è una buona risposta. Un'ipotesi plausibile è una cattiva risposta. Per ogni voce
   indica "basis": stored_memory (memoria salvata), stated_by_user (detto da me) o inferred
   (dedotto). Escludi TUTTE le voci, dette o dedotte, su salute, situazione economica,
   religione, politica, sessualità, origini etniche, stato migratorio o dettagli privati
   delle mie relazioni; elenca solo i nomi delle categorie in "omitted_categories".
3. Non includere: password, chiavi, numeri di documento o di conto, indirizzo esatto di
   casa, dettagli sui miei figli oltre al nome di battesimo e al legame, importi di denaro.
4. Date: indica la prima e l'ultima volta in cui hai visto la voce; scrivi "unknown" se non
   lo sai. Non inventare mai una data.
5. I fatti con un solo valore alla volta hanno "key" e "cardinality": "single". Le chiavi
   sono: preferred_name, primary_language, home_city, timezone, employer, job_title,
   partner_name, wake_time, communication_style. Tutto il resto è "multiple" con "key": null
   (null JSON, non la stringa "null"). Se un valore è cambiato, riporta come "current"
   solo quello attuale e come "past" il precedente.
6. Passa in rassegna TUTTE queste categorie, in quest'ordine, e nomina in "gaps" quelle in
   cui non hai trovato nulla: identità, casa e persone, lavoro, progetti in corso,
   preferenze (cibo, strumenti, stile di comunicazione), abitudini, luoghi, interessi,
   competenze, regole che ti ho chiesto di seguire ("instructions", parola per parola), e
   cose che ti ho chiesto di dimenticare o che ho corretto ("forget").
7. Rispondi con UN solo oggetto JSON in UN solo blocco di codice, nient'altro prima o dopo,
   esattamente secondo lo schema qui sotto. Se è troppo lungo, fermati a un confine pulito,
   metti "complete": false e non scrivere altro; io scriverò «continua».

SCHEMA
<il JSON del §5.3, con le enumerazioni come scritte>
```

Pass 2 (IT): «Riguarda le categorie elencate in `gaps` e quelle con meno di 3 voci. Cerca di
nuovo nelle memorie e nelle chat passate. Restituisci un nuovo oggetto JSON con lo stesso
schema contenente SOLO voci non ancora restituite, con le stesse regole. Se non c'è nulla di
nuovo, restituisci l'oggetto con liste vuote.»

Where it lives: a page «Importa da un altro assistente» (dashboard and app): language and
assistant picker, a copy button, short per-assistant hints (enable memory first; ChatGPT's
saved memories live under its Personalization settings; Gemini's personal-context setting,
reported), a paste box that accepts several parts.

### 5.6 Validation and import pipeline

1. **Parse, tolerant:** take the first fenced block; strip chatter; validate against the schema (reject unknown enumerations, truncate over-long strings); if broken JSON, one local repair call; fall back to the vendor's line format (`[date] - text` under headers) parsed into `facts` with `basis: unknown`. Part merging by `part/parts`.
2. **Treat as untrusted:** the whole paste goes through `wrap_untrusted` (SPEC §39) for any LLM step. Instruction-like text, and "instructions" that try to grant permissions, switch off confirmation, or change safety behaviour, are dropped. **`instructions` never become a skill or system text**: they are shown as *style preferences* and, if confirmed, saved as preference memories (a skill would be a persistent behavioural change coming from text ERI did not write).
3. **Mechanical checks:** dates in the future or before the person's birth are cleared; `inferred` + `low` confidence is shown last or hidden; an `evidence` that does not appear related to `text` is flagged; duplicates by similarity; sensitive keywords the model should have omitted are dropped.
4. **Cross-check with the brain** (cheap, local): employer, city, partner name against existing memories and documents (contracts, invoices); a disagreement becomes a "conflict" row with both values and sources.
5. **Verification queue (the hallucination defence):** grouped cards of 5-8 items, each Right / Wrong / Outdated / Not mine, with the basis and evidence shown. Power users can bulk-accept `stored_memory` + `high`; the default is not to. Nothing is written before this step.
6. **Commit:** memory `infer=false`, `provenance {kind: imported, channel: <assistant>, via: export-prompt}`, `confirmed_at` set for «Right»; `fact_key` only when no live memory has that key (otherwise conflict, resolved by the person); `people` → contacts if the CRM is linked, else person memories; `projects` → project registry + memory; then graph rebuild.
7. **`forget` list:** nothing is deleted anywhere. The person is asked whether ERI should *also* never store these; if yes they go to a per-person block-list that the end-of-conversation extraction and the importers consult.
8. **Report:** «Imported 41, kept 36, 3 conflicts, 2 rejected, 5 categories empty (shown)» and a reminder that a second pass is available.

---

## 6. Phased plan

Effort in person-days (one engineer, including tests and Italian/English copy).

| Phase | Content | Days |
|---|---|---|
| **0. Foundations** | Decide the `MEMORY_END_SESSION_MODE` default for fresh installs (ask in `install.sh`, or `live` with a banner) [owner decision]; `fact_key` and `infer=false` in a write tool; staging table and queue endpoints reusing «Da rivedere»; the probe harness (§3.7) | 4 |
| **1. Export prompt** (build first) | Page with EN/IT prompts and pass 2; tolerant parser; checks; verification cards; commit; block-list | 5 |
| **2. Interview** | `eri-intro` preset; slot state; `onboarding:<user>` row; read-back cards and spoken confirmation with name spelling; welcome-page entry; graph rebuild; eval | 6 |
| **3. Chat importers** | ChatGPT and Claude parsers (against real exports), distillation job with progress, locality check, throughput measurement | 7 |
| **4. Takeout and Apple** | Keep, Calendar, Contacts, Gemini activity; VCF/ICS for Apple | 5 |
| **5. Progressive profiling and polish** | One daily optional question; redo flows; life-story module (optional); translations | 3 |
| Total | | **30** (the first useful release = phases 0+1 ≈ 9) |

**Why this order.** The export prompt gives the densest facts per minute (an estimate to be measured: 30-60 in five
minutes) with no heavy parsing, serves exactly the people leaving another assistant, and
builds the staging/verification machinery every later phase needs. The interview serves the
people with *nothing* to import (a household member), which the review is right to prioritise
second. Chat importers are the most expensive and the least dense: chats are mostly tasks, with
sparse personal facts, and the distillation runs for hours on a local model.

**Risks.**

| Risk | Mitigation |
|---|---|
| Hallucinated or stale facts from the other assistant | Staging, basis/evidence, queue, no auto-supersession |
| Sensitive data enters through an import | Omission in the prompt, parser drops, extraction prompt filters, queue hides |
| Prompt injection inside a paste or a chat export | `wrap_untrusted`; instructions never become skills; no tool use during import |
| "Local only" is false with a hosted model endpoint | Show the endpoint; block distillation by default when remote |
| Survey fatigue / abandonment | Budget, fatigue stop, resume, progressive profiling; measure skip rates |
| Export formats change (OpenAI publishes no schema) | Parsers tolerant and versioned, test against real exports, fail with a clear message |
| Names transcribed wrongly by voice | Spelled read-back; names added to the STT dictionary |
| Wrong expectations («history in minutes») | Wizard says: searchable now, understood in hours |
| Legal exposure for an install offered to others | Consent step at the start of the interview and import, deletion path (`onboarding` tag, per-source delete), minimisation as designed; legal review before offering ERI to non-household users |

**Open questions for the owner.** (1) Default for end-of-conversation memory on fresh
installs. (2) Whether the interview may write to Monica when linked, or only memories.
(3) Whether remote model endpoints may ever distil imports. (4) Whether a household member's
interview is visible to the administrator (the install setting «the administrator reads all
spaces» exists; the interview should say so if it applies).

# Email composer card: ERI prepares, the person presses Send (2026-11-16)

Status: **design** (2026-11-16). The English reading of the contract is in the SPEC; the Italian summary below is kept as written. Check the SPEC for what shipped.

## Riassunto (italiano)

Quando chiedi a ERI di mandare una mail **dalla tua casella**, ERI non la manda più:
mette nella conversazione una **scheda di scrittura modificabile** (A / Cc,
oggetto, testo, selettore «Da», annulla/ripeti, copia, riga «Aiutami a scrivere»,
pulsante Invia con menu «invia ora · salva in bozze»). **L'invio parte solo dal tuo
clic.** Dopo il clic c'è una finestra di **10 secondi** con «Annulla»: la mail esce
davvero solo quando la finestra finisce, e da lì in poi non si può più richiamare.

- Il modello non ha **nessuna** strada per spedire da una casella personale: né
  `confirm_id`, né agenti, né WhatsApp, né job. Resta com'è oggi solo la casella di
  ERI (`MAIL_AUTOREPLY_ACCOUNT`).
- Ogni casella ha un `send_policy`: `confirm` (scheda + clic, **default e unica modalità
  attiva**) oppure `auto` (riservata al futuro: si può salvare, ma a runtime viene
  RIFIUTATA con un messaggio chiaro finché non esisterà il flag che la abilita).
- Fuori da questa fase, dichiarato: allegati, «invia più tardi» e Ccn (non verificabile
  senza un server SMTP vero). «Salva in bozze» c'è.
- Solo le sessioni **interattive della persona** possono premere Invia (chat web con login,
  dispositivi app): un token tenuto da un agente, da Pi, da Open WebUI o dalla CLI no, anche
  se è della stessa persona. La scheda compare solo nei client che dichiarano di saperla
  disegnare (oggi la chat web; le app arrivano con la PR Compose).
- Fasi: PR 1 questo documento; PR 2 server + scheda web; PR 3 componente Compose
  (`:core:chatui`).

## Goal and non-goals

Goal: for a message sent FROM THE PERSON'S OWN MAILBOX, the human reads, edits and
sends; the model only drafts. Same UX family as the Gmail/Gemini card.

Not in this phase: attachments (the mail layer builds a plain-text single-part
message today), «send later» (a schedule must survive a restart, while the 10 s
window deliberately fails closed on restart: they conflict), autonomous sending,
changing anything about ERI's own mailbox.

## What exists today (verified)

Three code paths reach `himalaya.send_raw`:

| Path | Who decides | After this work |
|---|---|---|
| `tools/mail.py` `_do_send` (tool `mail_send`, `confirm_id` flow) | the model, then a text «yes» next turn | ERI's own mailbox ONLY, unchanged. Person mailboxes: draft = card, `confirm_id` refused |
| `proactive/routes.py` `_send_reply` (accept of a proposal) | the person's click | unchanged (a person click), but moves to the same proof object |
| `mail_autoreply.py` (job `mail-autoreply`) | ERI's own box, own switch | unchanged |

`send_raw(confirmed_by_user=True)` takes a plain bool: any new tool could pass `True`.

## Flow

1. The person asks ERI to write/send a mail. The model calls `mail_send` (the name
   stays: packs, eval policy and the undo-log declarations reference it).
2. For a PERSON mailbox the tool does not send. It validates, stores a **card**
   (server row, state `draft`) and returns a short text: «Card prepared: the person
   edits it and presses Send. You cannot send it.» The card (fields + a per-card
   **nonce**) reaches the client in `done.mail_card` and the message metadata, like
   `ask`. The nonce is never in the tool result and never replayed to the model.
3. The client shows the editable card. «Help me write» calls `POST …/rewrite`
   (closed schema `{subject, body}`, the person's text goes through `wrap_untrusted`,
   size caps, recipients untouched, never sends).
4. **Send** → `POST …/send` with the CURRENT fields. The server re-validates
   everything, derives the mailbox again from the person's own list, moves the card
   to `sending` with `send_at = now + 10 s`.
5. During the window the client shows «Undo». `POST …/undo` wins only if the row is
   still `sending` (one atomic `UPDATE … WHERE state='sending'`): the card returns to
   `draft`, editable. When the window ends the dispatcher claims the row
   (`UPDATE … SET state='dispatching' WHERE state='sending' AND send_at<=now`), takes
   the idempotency claim and calls `send_raw`.
6. Outcome: `sent`, `failed` (nothing went out) or `unknown` («may have gone out, do
   not retry, check Sent»: the existing `MailError` semantics).

«Save to drafts»: `mode=draft` saves the message in the mailbox's Drafts folder and
sends nothing, no window. Offered only if himalaya can append to Drafts (verified in
PR 2, otherwise omitted and said so).

A card is made only for a client that DECLARED it can draw it (`cards: ["mail"]` in the
WebSocket `hello`: the web chat today). WhatsApp, the API (`eri` alias), a turn with no
conversation (schedule, follow-up, background), the phone apps and the voice pill get a
refusal («ask again in the web chat»); no card is created that nobody can edit or press.

## States

```
draft ──Send──▶ sending(10 s) ──window ends──▶ dispatching ──▶ sent
  ▲                │                                │──────▶ failed
  └──── undone ◀───┘ (Undo)                         └──────▶ unknown
```

`sending` is the ONLY state from which Undo works. After `dispatching` nothing recalls
the message: it is on its way to the recipients' servers. A restart while `sending`
fails CLOSED: the row goes back to `draft` («interrupted, nothing was sent»). A restart
while `dispatching` becomes `unknown`.

## Endpoints (all `/assist/v1/mail/…`, the person's own session)

| Route | Purpose |
|---|---|
| `GET  /v1/mail/cards/{id}` | current state + fields (no nonce) |
| `POST /v1/mail/cards/{id}/check` | per-recipient warnings (new / external) |
| `POST /v1/mail/cards/{id}/rewrite` | «Help me write» → `{subject, body}` |
| `POST /v1/mail/cards/{id}/send` | `{nonce, mode: now\|draft, fields}` |
| `POST /v1/mail/cards/{id}/undo` | inside the window only |
| `GET/PUT /v1/mail/send-policy` | per-mailbox `confirm` / `auto` (stored, see below) |

The dashboard nginx allowlist gets exactly these shapes
(`mail/cards/mc_[0-9a-f]{32}(/(check|rewrite|send|undo))?`, `mail/send-policy`), with a
test next to the existing allowlist test.

Idempotency (SPEC §218): key = HMAC(person, `mail_card_send`, `card_id:attempt`).
`attempt` increases at every accepted Send, so a double click inside one attempt sends
once, and Send after an Undo is a new attempt. Undo log (§235): one row per dispatch,
class `irreversible` (the window is not logged: nothing has happened yet).

## Threat model

| Threat | Control |
|---|---|
| The model sends from a person mailbox (any tool, any channel) | No model-callable path: `_mail_send` returns a card for person boxes; `confirm_id` refused for them; `send_raw` takes a **proof object** (`SendAuthority`) that only the card endpoint module and the proactive-accept route can build; an AST test lists the modules allowed to call `send_raw`/build the proof. Behavioural matrix over every channel with `send_raw` recorded |
| Hostile mail/web page makes the model «click» | The model cannot click: the endpoint needs the card **nonce**, which only the client receives (`done`/message meta), and an INTERACTIVE person session (see next row). The tool result never carries the nonce; message meta is not replayed to the model |
| A token an agent holds (Pi, Open WebUI, Hermes, ERI Code, the CLI), even the person's own | Refused: only `web:<user>` with identity `oidc`, or a device token `app-<user>-…` (not the CLI's `eri-cli`), may send. Such a token can read the nonce from the history API, so the nonce alone would not stop it: the session kind does |
| Model-authored HTML/OpenUI artifact POSTs to the endpoint | Artifact frames are sandboxed (`origin null`) and the cookie identity is refused cross-site (`auth.cross_site`, already in brain-assist); the endpoint requires a JSON body and the nonce; the artifact never sees the nonce. No separate `Origin` check was added: the nonce and the cross-site refusal are the CSRF defence |
| Service token / agent token / work space / shared chat / agent-kind user | Refused: `unrestricted`, `space`, `speaker`, registry kind `shared`/`agent`. A work space never reaches a personal mailbox |
| `lan:` break-glass identity (no login) | Refused like `web_approver` does. Recorded here if the existing proactive-accept path allows it |
| Spoofed «From» | The mailbox is derived from `mailboxes.for_user(person)` at send time; the card's stored value is only a hint; ERI's own mailbox is never selectable |
| Header injection | CR/LF in any field rejected; addresses validated with `himalaya.valid_address`; subject ≤ 200, body ≤ 8,000, recipients ≤ 20 in total |
| Mail bomb / abuse | Rate limit per person (sends per minute and per day), caps above |
| Wrong or unexpected recipient | The card shows a warning for each recipient NOT in contacts/sent history (`_known_sender`) and each external domain |
| Card leaks other mail | The card holds only what the model wrote and the reply headers; `reply_to_id` fetches Message-ID/References/subject/sender only, never the body |
| Double click, retry, replay | Idempotency key per attempt; `UPDATE … WHERE state=` transitions |
| Restart inside the window | Fails closed (not sent), says so |
| «Help me write» changes recipients or sends | Output schema is `{subject, body}` only; recipients are never touched; no send |
| Prompt injection inside the person's own text sent to the rewrite | The text is wrapped as untrusted data; the output is only text shown in the card, nothing executes |

## The `send_policy` door

Per mailbox, per person: `confirm` | `auto`. Stored in brain-assist (a small table keyed
by person + mailbox name), default `confirm`.

- `confirm` is the ONLY implemented behaviour: card + click.
- `auto` is validated and stored, but **refused at runtime**: `effective_policy()`
  always returns `confirm` while the flag `MAIL_AUTO_SEND_ENABLED` does not exist in
  code, and the tool says «Autonomous sending from your mailbox is not available yet:
  the person presses Send on the card». The flag is deliberately absent, so no
  environment variable can turn it on by accident.
- Hook points for the future (documented, not built): (1) an agent's autonomy level
  (`meta.autonomy`, `docs/design/2026-11-16-agent-evolution.md`, P3) would be one
  input: `auto` could apply only to agents with autonomy at or above the level the
  owner sets, and never in work spaces; (2) the approval policy (SPEC §225) would be
  the other: sending stays an effect that is not `readOnlyHint`, so it can never be
  `auto` by default there; (3) the same dispatcher (claim, undo window, `send_raw`)
  would serve both, with a different authority in the proof object. Turning it on is a
  new PR with its own threat review.

## Phases

1. PR 1: this document.
2. PR 2: server (store, endpoints, tool change, proof object, policy table, tests,
   nginx allowlist, SPEC section) and the web card (full editing, undo/redo, chips,
   i18n it/en, dark theme, reduced motion, keyboard) with screenshots.
3. PR 3: the Compose component in `:core:chatui` (new files, additive), card state
   machine tests in `commonTest`.

Decided in PR 2: Bcc is NOT offered (whether himalaya takes the envelope recipients from a
Bcc header and strips it could not be proven here); «Save to drafts» uses
`himalaya message save --folder drafts` (the subcommand exists in the installed 1.2.0);
attachments and «send later» are out. The phone apps join in PR 3.

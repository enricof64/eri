# ERI Finance, learning categories from what the person does by hand

Design note and operator guide for the learned suggester of the books (slice B, `books/learn.py`). Everything here is **off by default**.
With the flags unset a classification run behaves exactly as before: it changes no category and suggests only what a rule that asks or the
local model proposes.

## What existed before (for the record)

| Piece | Where | What it does |
|---|---|---|
| Rules | `plan/rules.py`, `finance.category_rule` (`FINANCE_PLAN_RULES`) | a grouped condition tree; person rules, then learned rules, then accepted model rules |
| The person's category on one movement | `category_set`, `category_apply_batch`, `finance.category_override` | an overlay that wins over every rule; the movement row is never rewritten |
| Corrections history | `finance.category_correction` | merchant key + category + time for every change, no amount, no description |
| Rule proposed from a correction | `category_set` with `always`, `plan/categoriser.propose_rule` | «always put this merchant in this category»; two contradicting corrections within 30 days make it ask each time |
| Model suggestions | `books/classify.py`, `FINANCE_PLAN_LLM`, `FINANCE_BOOKS_LLM_*` | local model only, merchant keys + direction + amount band, threshold 0.6, suggest only |
| Review queue | `classify_run`, `suggestion_accept`, `suggestion_reject`, `GET books/classification` | accept = the plan's own `category_set` |
| Operator keyword file | `FINANCE_CATEGORIES_FILE` | default keyword rules of the cash-flow reading |

Screens: the new web page (`finance.html`, `js/finance-app`) and the Android/iOS finance app **had no screen** that sets a category on a movement
or reviews suggestions (only the agent and the HTTP routes). This change adds one panel to the web page (see below); the finance app got its own screen afterwards (see below).

## The flags (finance-agent environment)

| Variable | Default | What |
|---|---|---|
| `FINANCE_BOOKS_LEARN` | off | a classification run also suggests a category from the person's own earlier categories. **Suggest only.** Needs `FINANCE_BOOKS_ENABLED`, and the plan's categorisation on for the person (`FINANCE_PLAN_ENABLED`, `FINANCE_PLAN_RULES`) |
| `FINANCE_BOOKS_LEARN_MIN` | `0.5` | lowest confidence shown as a suggestion (0.3 to 0.99) |
| `FINANCE_BOOKS_LEARN_AUTO` | off | on top of `FINANCE_BOOKS_LEARN`: a very confident proposal is **applied without asking**. Reviewable and undoable |
| `FINANCE_BOOKS_LEARN_AUTO_MIN` | `0.95` | confidence from which a proposal is applied (0.8 to 0.999) |

A bad value falls back to the default. No new service, no model call: the suggester is deterministic. The model path (`use_model`) still
exists and is asked only about the movements the suggester left undecided.

## How it learns

The labelled examples are what the person already did, per person, and nothing is copied anywhere new:

1. **Corrections history** (`finance.category_correction`): merchant key and category. It outlives the movement window.
2. **The person's category on a movement** (`finance.category_override`) joined with the movement, for its description tokens.

A confirmation (`suggestion_accept`, `auto_keep`, or just setting the category by hand) is the plan's `category_set`, so it becomes a new
example. A category applied by the machine is **not** an example (it writes no correction and its movement is left out) until the person
confirms it, so the suggester cannot train on its own output.

Scoring, for movements nothing else categorises (no own category, no rule, no profile):

* **Exact merchant key first.** confidence = purity x (1 - 0.5^n) over the n examples of that key (same direction as the movement):
  one example 0.50, three agreeing 0.875, five agreeing 0.97. If the latest correction disagrees with the winner the confidence is capped at 0.60;
  a tie suggests nothing.
* **Tokens second**, only if the merchant key was never labelled: shared 3+ letter words (digits and bank words dropped), a labelled
  movement supports the winner when it shares at least half of the smaller word set. Capped at 0.80, so a guess from words alone is never applied by itself with the default threshold.

## Auto-apply, review and undo

Auto-apply needs an exact-merchant proposal, at least 3 examples, **all** agreeing, and a confidence at or above `FINANCE_BOOKS_LEARN_AUTO_MIN`
(default: five agreeing corrections). It writes the person's category overlay only (no correction), and remembers it in `finance.category_auto`
(`schema_books_learn.sql`, version 974; rollback `schema_books_learn_rollback.sql`, which loses only that memory).

* The `prepare` of `classify_run` says how many movements **will be categorised now** before anything is written.
* `GET books/classification` lists them under `auto_applied` (movement id, day, merchant label, category, confidence, reason).
* `auto_undo {tx_id}`: takes the category back (only if it is still the one the machine set; a category the person set since stays) and the movement is never offered again.
* `auto_keep {tx_id}`: confirms it; it becomes a normal own category and an example.

Audit lines and logs carry operation names, ids and counts only: no description, merchant name or amount.

## The web panel

On the new finance page, section Settings, the panel «Categories» (module `js/finance-app/view-classify.js`) calls `books/classification` and the
books write route: **Check my movements** (`classify_run`), the queue with **Accept** / **Dismiss** and a category field (typing another
category is a manual correction), and the list «Applied by itself» with **Keep** / **Undo**. It stays hidden while `FINANCE_BOOKS_ENABLED` is off.
The finance app (Android and iOS, shared UI) has the same list under Settings, «Categories»: it reads `books/classification` and offers Run a check, Accept, Dismiss, Keep and Undo through the same books routes. Typing a different category by hand is not on the phone yet.

## Not done / limits

* Examples older than the movement window of the feed (400 days) lose their description tokens; their merchant key keeps counting.
* An undo is not a negative example (the movement is only not offered again).
* Rust match engine parity is untouched: the learned layer sits after the engine and adds no source to its contract.

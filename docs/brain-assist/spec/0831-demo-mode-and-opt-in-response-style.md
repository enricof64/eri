## 831. Demo mode (synthetic household) and the opt-in response style (2026-12-02, branch `demo-mode`)

Two launch-readiness changes in one section. **A.** `./install.sh --demo` loads a small, fully invented household so
a new visitor can see per-person isolation, hybrid search with citations and the Live Brain View in a minute, and the
same seeder can fill a separate public demo instance. **B.** The built-in response style «Focus» (skill `adhd-focus`)
becomes **opt-in**, chosen per person in the first-run flow and in Settings; whoever had it on keeps it.

### 831.1 Demo seeder (`scripts/demo-seed.py`, `install/demo.sh`, flags of `install.sh`)

- `./install.sh --demo` runs the normal install, then `scripts/demo-seed.py seed` **inside the `mem0-api` container**
  (piped to `python -`, like `install/smoke.py`): the tokens come from the container's environment and are never
  printed. `--demo-reset` removes what it created and stops. `--force-demo` is the only way past the refusal below.
  The same file runs from a laptop against a demo server (`MEM0_API_URL`, `RAG_API_URL`, `BRAIN_ADMIN_TOKEN`,
  `BRAIN_REST_TOKEN`); `--dry-run` prints the plan and changes nothing.
- **What it creates**, all invented (the names and figures of the benchmark corpus `mem0-api/tests/bench/corpus.py`,
  so there is one fictional world): scopes `demo-family` (shared), `demo-alice` and `demo-bob` (people, both members
  of the family); 10 documents in the source `demo` (an appliance-service contract, an electricity bill, two appliance
  manuals, a car-insurance summary, an internet contract, notes, family rules and warranties), each in exactly one
  scope; 8 memories and 2 journal entries (verbatim, `infer=false`, no model call, tagged `demo-seed`). Contact data
  only in reserved ranges (`+1 555 01xx`, `example.com`, `*.example`); no IBAN, no real address.
- **Why `demo-` ids and not `alice`/`bob`:** a real install can have an `alice`. The marker of ownership is the id
  prefix **and** the e-mail `@eri-demo.example` **and** the memory tag / document source / doc-id prefix. A `demo-*`
  account that lacks the marker, or holds a row without it, stops everything with exit 3, with or without
  `--force-demo`.
- **Refusal on real data (exit 2):** other accounts (anything not `demo-*`) holding documents or memories (the
  installer's own smoke memory is ignored). Only counts are printed, never ids. `--force-demo` lifts this one refusal
  and still writes and deletes nothing outside the demo accounts.
- **Idempotent:** accounts are created or re-activated; documents are keyed by `doc_id` + content hash; a memory or
  journal line already present is skipped. A final check searches Alice's and Bob's scopes for Alice's contract and
  fails (exit 1) if Bob's scope returns it.
- **`ask` (`./install.sh --demo-ask alice "question"`):** a read-only search through the RAG as the scopes of one demo
  person plus the family, printing each hit with its title: shows isolation and citations with no sign-in (the demo
  accounts have no credentials) and no model call. «Configure as» in the dashboard (SPEC 321) is the visual way; it
  was not exercised here.
- **Reset (`reset`):** deletes the demo documents (`DELETE /v1/source/{doc_id}`), the demo memories (per id) and
  deactivates the three accounts (`DELETE /v1/users/{id}`). **There is no cascade that hard-deletes a person**: the
  user registry only deactivates (its docstring says hard deletion is a manual database operation), so deactivated
  `demo-*` rows remain and a later `--demo` re-activates them.
- **Extended 2026-12-24:** the seeder also writes tasks, contacts (with notes, interactions and birthday reminders), a
  calendar, notes, chats and about 320 mail messages, module by module (each skipped with its reason when the backend is
  absent), from the pure generator `scripts/demo_world.py`; Files and Finance have their own loaders. See
  `docs/dev/demo-server.md`.
- A public demo instance (App Store / Play review) is documented in `docs/dev/demo-server.md`; nothing is created
  on a production server by this section.

### 831.2 Response style: opt-in

- `brain-assist/assist/skills/builtin/adhd-focus.md`: `default_on: false` (was `true`, SPEC §42, owner decision
  2026-10-13), version 2; its last line now points to *Settings → Response style*. The skill's id and name are
  unchanged (clients and goldens key on them).
- **Storage is the existing per-person state** (`skill_state.enabled`, `PUT /v1/skills/adhd-focus/state`); no new
  preference field. The dashboard's pure model is `mem0-dashboard/js/style-model.js` (`currentStyle`, `styleBody`).
- **UI:** first-run flow, inside the existing `intro` step (the three persisted `flow.step` values do not change):
  radio buttons *Standard* / *Focus (short, action-first)*, Standard shown, nothing stored until the person picks.
  *Settings → Chat*: «Response style» select. Both write an explicit `enabled` true/false, never a reset. Hidden when
  the server has no such skill (an older server, or a shared account whose skills API answers 403). The Android apps
  keep using Studio → Skills for now (not changed here).
- **Existing installs keep their effective value.** Migration 8 of the skills store (`skill_flags`) plus a check of the
  store's version *before* migrating: a store at version 1-7 existed when the style was on for everybody, so it gets
  `style_pin = pending`. While pending, the effective default of `adhd-focus` stays **on** (no install-wide default
  row of its own) so nothing changes. `assist/skills/style_pin.py` (a supervised worker, off with
  `STYLE_PIN_WORKER=0`) reads the active people of the registry and writes `enabled = 1` for each one with no choice of
  their own, then sets the flag `done`; it retries every 15 s while mem0-api is unreachable and every boot until done.
  Skipped: people with their own row, and everyone when an administrator had already switched the install-wide default
  off. A **new** install has no pending flag: off for everyone. People who join after the pin are off.
- A broken skills store now adds no style at all (before: the built-in default, which was on).
- Prompts and tools stay in English; UI strings are in the locale files (`onboarding.style.*`,
  `tab.sistema.chatprefs.style_*`, en + it).

### 831.3 Tests and what is verified

- `tests/test_demo_seed.py` (17): against an in-memory fake of mem0-api and eri-rag-api: synthetic-data rules
  (reserved ranges, no IBAN/IP/birthday word, benchmark names), isolation per scope, idempotency, `--dry-run`, refusal
  with documents or memories of others, `--force-demo` touching only demo accounts, a foreign `demo-alice` untouched
  even forced, an unmarked row stopping everything, reset and re-seed, the installer's exit-code mapping.
- `brain-assist/tests/test_skills_style.py` (7): fresh install is Standard, the choice is per person and explicit,
  upgrade keeps the old default until pinned, pin idempotent / skips explicit choices and an admin-off default, the
  worker retries while the registry is down, newcomers are off. Existing skill tests that assumed «on by default» now
  set an install default explicitly; `golden_personal_prompts.json` was regenerated and differs only by the removed
  skill block (the prompt with the style off is byte-identical to the one of an install without the skill).
- `mem0-dashboard/tests/style-model.test.mjs`: the model, the wiring, the locale keys.
- **Not verified:** the seeder against a live stack (this section was written without touching any running install;
  the first real run is `./install.sh --demo` on a throwaway clone), the browser UI of the new controls, the iOS and
  Android apps.

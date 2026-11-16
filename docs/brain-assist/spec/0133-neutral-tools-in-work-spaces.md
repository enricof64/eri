## 133. Neutral tools in work spaces (2026-10-29, branch `feat/spaces-neutral-tools`)

`SPACE_TOOLS` (§53) is a closed allow-list of built-in tools a WORK-space turn may EXECUTE; personal-data
tools (mail, calendar, contacts, home, location, personal memories) are deliberately absent and this change
does not touch that fence — it only widens the list with tools read, one by one, and found to leak no
personal data of the person in a work turn (approved by the owner on 2026-10-30). **D2 is not decided**:
personal-data tools in single-member spaces stay fenced. Nothing here is visible until a work space is
created and used (`SPACES_ENABLED`).

Added to `SPACE_TOOLS` (one-line reason each):

- `cerca_wiki`, `leggi_wiki` — pure offline wiki/documentation lookup (Kiwix), no position, no Brain data,
  no notion of "the person" at all.
- `weather` — forecast for a city name is public data; the ONLY personal-data path is the default behind
  no/`casa`/`qui`-style location (phone position or home), so `_weather` (`assist/tools/weather.py`) now
  refuses that default in a work turn and asks for an explicit city instead of resolving `here()`/home.
- `percorso`, `isocrona` — offline routing (Valhalla) always takes named stops/places as arguments; neither
  ever reads the caller's phone position or home (checked: no `here_mod` import in `valhalla.py`).
- `nearby_places` — same shape as weather: public OpenStreetMap data around a place, but defaults to the
  caller's current position when `near` is empty/`qui`/`vicino a me`. Guarded the same way in
  `assist/tools/places.py`: a work turn without an explicit `near` is refused, not resolved via `here()`.
- `github_repo` — in a work turn it reads through the SPACE's GitHub App installation or the space's own
  connections, never a member's personal GitHub. One change: `forges.space_rows` also returns connections a
  member LINKED from their personal ones (§54.7), which carry that person's token and could read their
  private personal repositories; `_space_own_rows` drops them, so a work chat uses only connections the
  space owns (`assist/tools/github_repo.py`, both the GitHub and the Forgejo path).
- `consult_agent` — `consult.consultable` (`assist/agents/consult.py`) already restricts a work turn's
  roster to the agents OWNED by the space's own scope (`a.get("owner") == p.user_id`, where `user_id` is the
  space's scope in a work principal) and returns an empty roster for a project-scoped member (§53) —
  verified, no change needed.
- `piano_lavoro` — only queues a plan; the job's own later steps run through `bgtasks.py`, which re-applies
  `spaces.tool_allowed` to every tool the plan calls (same closed list), so the plan itself carries no wider
  access than the turn that created it.
- `mostra_ui` — renders the model's own answer as a visual card; reads nothing on its own.
- `elenca_documenti`, `conta_documenti` — exact listing/count of indexed Brain documents, scoped by
  `ctx.principal` exactly like `ask_brain` (`_doc_scopes` → `Principal.personal_users`, which in a work turn
  returns the space's own scope, never the person's). Added to `SELECTED_DENIED` too, for the same reason
  `ask_brain`/`remember`/`journal_note` are there: the document index is not filtered by `project_ids`, so a
  project-scoped member must not reach the space-wide archive this way either.

Excluded: none. Every candidate on the owner's list (§ task), once read, was either already scoped to
the space by the principal (`github_repo`, `consult_agent`, `elenca_documenti`/`conta_documenti`) or needed
only the minimal guard above (`weather`, `nearby_places`); none needed to be left out.

Personal-data tools stay fenced: nothing changed for `mail_search`, `calendar_list`, `contact_info`,
`home_state`, `home_control`, `location`, `ask_brain`'s personal reach outside a space, or any other tool
already excluded from `SPACE_TOOLS`.

Code: `assist/spaces.py` (`SPACE_TOOLS`, `SELECTED_DENIED`), `assist/tools/weather.py` (`_weather`'s
work-space guard), `assist/tools/places.py` (`_nearby`'s work-space guard). Tests:
`tests/test_spaces_neutral_tools.py` (new; allow/deny per tool, project-scoped denial, the two guards);
`tests/test_spaces_turns.py`/`tests/test_spaces_stores.py` `identical_to_main` goldens re-run unchanged (no
PERSONAL prompt/store byte changed); no WORK-space golden file exists yet, so none needed regeneration.


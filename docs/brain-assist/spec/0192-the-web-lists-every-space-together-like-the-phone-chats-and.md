## 192. The web lists every space together, like the phone: chats and ERI Code sessions (2026-11-14, branch `feat/unify-spaces-lists`)

Owner decision, the same as §78 for the phone apps: Personal and Lavoro are not two worlds to switch between.

- **Server.** `GET /v1/code/sessions?all_spaces=true` (personal context only; from inside a space → `422 space.personal_only`):
  the person's ERI Code sessions of Personal and of every work space they belong to NOW, newest first, each work row with
  `space {id, name}`. Each space is read with its own reach (`list_visible` → `sees`: another member's private session never
  shows); a space where the person has no ERI Code is skipped — Personal's Code is the owner's, a member who has it only in a
  space lists that one — and no ERI Code anywhere is the usual refusal. `spaces.reach_principals` builds the per-space
  principals (`apply`, membership checked per space by mem0-api; spaces unreachable → Personal only). Nothing about the PERSON
  ever carries a work space's header (§191.1; test `test_listing_every_space_never_poisons_the_person_header`).
- **Web.** «Recenti» uses `GET /v1/history/spaces/conversations` (§78.1) whenever there is a work space and no search or owner
  filter is active, with no `X-Brain-Space`; a work row shows its space's chip. The ERI Code page lists the sessions the same way.
- **Opening.** A row in this view's space opens here; a row of another space switches to it silently (`openInSpace`: what a
  deep link already does — `pending` + `init`): its requests carry that space's header and the socket its `hello.space_id`.
  The space of a request stays the open conversation's, never a remembered choice (§131); «Modalità Lavoro» is unchanged for
  everything else (navigation, new chat, projects).
- Tests: `test_code_all_spaces.py`, `everywhere.test.mjs`.



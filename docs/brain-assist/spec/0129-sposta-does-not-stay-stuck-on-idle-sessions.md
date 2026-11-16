## 129. «Sposta» does not stay stuck on idle sessions (2026-10-29, branch `feat/spaces-move-idle`)

**Why.** Moving a project (§57) is blocked by `code_open` the moment one of its ERI Code sessions is not
`finished`/`discarded`/`denied`/`deleted` — including a session nobody is working in any more (`idle`) or
one that is simply stuck (`error`). The person had no way to see WHICH session was in the way, or to clear
it from the move itself; they had to go find it in ERI Code first.

**The preview lists what blocks.** `collect()` now also appends the full row of every session counted in
`code_open` to a `blocked` list (an optional argument, so its return shape for existing callers is
unchanged); `summary()` turns that into `code_open_sessions: [{id, title, status, closeable}]`
(`closeable` = `status` in `idle`/`error`), included — in both the dry-run preview and the 409
`move.blocked` body, since both are built by the same `summary()` — only when the list is non-empty.
`queued`/`running`/`waiting_approval` (ACTIVE) and `pending_approval` are listed but `closeable: false`.

**`close_idle`.** `MoveIn.close_idle` (default `false`). On a real move (`dry_run: false`) with
`close_idle: true`, before the blockers check — and only when closing is enough to move (the only blockers
are `code_open`, every blocked session is `closeable`, and the preview's `plan_id` is still current; else
nothing is touched and the move answers as without the flag) — every `closeable` session in the blocked list is closed with
exactly the effect of `POST /v1/code/sessions/{id}/finish {action:"keep", keep_worktree:true}` — branch and
worktree are kept, only the session row ends (closing an `error` session must never throw away its work).
Both paths now share one helper, `code/service.py:close_keep(sid, r, message="")`: the route's own `keep`
action calls it when `keep_worktree` is set, and `project_move._close_idle` calls it per session. A runner
failure on one session leaves that session blocking and does not stop the others (SPEC §25's finish
contract, preserved). The rows are then recollected: a session that was `queued`/`running`/
`waiting_approval`/`pending_approval` still blocks, exactly as before `close_idle` existed.

**The `plan_id` check.** Closing a session turns it from a skipped blocker into a normal moved row, which
changes `counts["code_sessions"]` and so would change `plan_id` too — spuriously answering
`move.plan_changed` on every successful `close_idle`, even though nothing the person actually saw in their
preview (the chats, schedules, other sessions) changed. Chosen fix: validate `req.plan_id` against the
**pre-close** `plan_id` (computed before any session is touched, which is byte-for-byte what a prior dry-run
preview of the same state would have returned), then after closing and recollecting, overwrite the response's
`plan_id` back to that same pre-close value. The move's own blockers (and the `409` path) are still checked
on the post-close, recollected state.

**Web UI.** The move preview panel lists each blocking session (title · status); when every listed session
is `closeable`, a button offers to close them and retry the move with `close_idle: true` in one request.

Code: `brain-assist/assist/project_move.py` (`collect`'s `blocked` argument, `summary`'s
`code_open_sessions`, `MoveIn.close_idle`, `_close_idle`, `_CODE_CLOSEABLE`), `brain-assist/assist/code/
service.py` (`close_keep`), `brain-assist/assist/code/routes.py` (`finish`). Tests:
`brain-assist/tests/test_project_move.py`. Web: `mem0-dashboard/js/project-move-ui.js`,
`mem0-dashboard/js/project-move.js`, `mem0-dashboard/tests/project-move.test.mjs`.


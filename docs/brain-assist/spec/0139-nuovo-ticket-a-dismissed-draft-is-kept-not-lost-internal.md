## 139. «Nuovo ticket»: a dismissed draft is kept, not lost (internal ticket #46)

**Why.** Closing the create-ticket sheet by mistake — the system back, a tap outside, the ✕ — threw away
everything typed, Android and web alike. The owner asked for either a close-time confirmation (save as draft /
discard / keep editing) or, more simply, always keeping a local draft on dismiss; the second is what shipped: one
less interruption, and reopening the same sheet offers the choice instead («Riprendi la bozza» / «Nuovo»).

### 139.1 One slot per person × space × project

The draft is local only, never sent to the server. Its key is the triple (profile/person, space, the project the
sheet is fixed to or `picker` when the form has its own project chooser) — a shared device keeps each person's
draft apart, and a different project slot never overwrites another's. Fields kept: project, title, body, type,
priority, assignee (Android: «assegna a me»; web: the assignee picker), due; the web form also has labels. A draft
with no title and no body is not worth keeping (picker defaults alone do not count) and is never written.

### 139.2 Persisted on every change, not just on a clean dismiss

Rather than intercepting every dismiss path individually, the current form state is written on every field change
(debounced) and flushed once more when the sheet leaves the screen, whatever the cause — the system back/gesture,
an outside tap, the ✕, or a clean «Crea». This covers the back/gesture/outside-tap guard the ticket asked for
without special-casing each one. The draft is cleared on a successful «Crea» and on an explicit «Nuovo» (discard);
it is left alone on every other dismiss.

### 139.3 Reopening offers the choice, never auto-fills

Opening the sheet with a draft already in that slot does not silently restore it (surprising) nor silently drop it
(the whole point): it shows «Riprendi la bozza» (fills the fields, keeps the draft in its slot until settled) or
«Nuovo» (clears the draft, starts blank). With no draft for the slot, the sheet opens blank as before — no change
in behaviour for the common case.

### 139.4 Storage

- Android: `TicketDraftStore` (SharedPreferences, one file per profile, JSON via `BrainJson`), keyed by
  `TicketDraftRules.key(spaceId, fixedProjectId)`; `TicketDraftSnapshot` and `TicketDraftRules` are pure
  (`core/network`'s `shared/work/WorkRules.kt`), unit-tested; the store itself follows the untested
  SharedPreferences-glue precedent of `PrefsPendingClockTimerStore`. Wired into `TicketEditor` (shared by every
  «Nuovo ticket» entry point: the Ticket tab and each project's board) for the create form only — editing an
  existing ticket is already saved server-side.
- Web: `localStorage`, key from `M.draftKey(user, spaceId, fixedProjectId)` (`sb-user`, the same key `app.js`
  already uses to scope a shared browser profile), value from `M.parseDraft`/`M.draftIsBlank` (`js/work/model.js`,
  pure, unit-tested); read/write wrapped in try/catch in `js/work/ticket-ui.js` (private mode, a full quota: losing
  the draft is never worse than before). `newTicket()` is the dashboard's only create dialog (project page and the
  Ticket tab both call it).

Code: `apps/brain-android/core/network/.../shared/work/WorkRules.kt` (`TicketDraftSnapshot`, `TicketDraftRules`),
`androidApp/.../ui/work/TicketDraftStore.kt`, `ui/work/WorkTickets.kt` (`TicketEditor`), `ui/work/WorkViewModel.kt`
(`profileId`), `res/values{,-it}/strings.xml`; `mem0-dashboard/js/work/model.js` (`draftKey`, `draftIsBlank`,
`parseDraft`), `js/work/ticket-ui.js` (`newTicket`), `css/work.css`, `locales/*.json`. Tests:
`core/network/src/commonTest/.../shared/WorkTest.kt`, `mem0-dashboard/tests/work.test.mjs`.


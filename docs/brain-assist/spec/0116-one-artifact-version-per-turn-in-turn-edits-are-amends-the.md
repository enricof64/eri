## 116. One artifact version per turn: in-turn edits are amends, the cap prunes instead of blocking (2026-10-29, branch `feat/artifact-turn-versions`)

Since §113 the model revises a document with many targeted `artifact action=update old_text/new_text` edits,
which is what we want, but every edit made a new version. In production one turn made ~19 edits, the artifact
reached `ARTIFACT_MAX_VERSIONS` (30) and the tool answered «this artifact reached 30 versions: create a new
one»: the model then created a NEW artifact «with the complete content», written from memory — a duplicate
that also bypassed the §113 regression guard. Wanted: git-like semantics, many commits in a turn squashed into
ONE version per turn. Code: `artifacts/store.py`, `artifacts/tool.py` (`_update`), `artifacts/guard.py`,
`artifacts/routes.py`.

### 116.1 The amend rule

- On `action=update` (full `content` or `old_text`/`new_text`), if the artifact's **latest** version was
  created by the **same turn** (`artifact_versions.turn_id` equals the tool context's `turn_id`, never empty),
  that version is **amended in place** (`ArtifactStore.amend_version`): content, size, type, language and title
  of the version and of the artifact row, `updated_at`; the new `edits` column counts the updates folded in
  (NULL = 1, i.e. a version never amended). Otherwise a new version is added, as before. A `create` followed by
  edits in the same turn is therefore still v1.
- Only the latest version can be amended (the store refuses otherwise); older versions never change. The
  decision is taken again right before writing, on a fresh read, so a parallel tool call of the same turn that
  already made the turn's version is amended rather than followed by a second version.
- `message_id` keeps its meaning: `link_message` at the end of the turn sets it on the turn's version (it was
  NULL during the turn). The turn's refs (`ctx.artifacts`, the message metadata and the `done` payload) keep one
  entry per (artifact, version): an amend replaces the earlier ref instead of appending a copy, so the message
  shows one card per version. The live `artifact` event is still emitted at every edit, so panels refresh.
- Tool result of an amend: «Artifact … vN updated (edit k in this turn, folded into the same version; «title»,
  C characters).» — different at each edit, so the loop guard (§113.6, `RESULT_KEYED` + the «result already
  seen» rule) keeps counting successful edits as progress. A new version still answers «updated to vN».
- `ARTIFACT_VERSION_PER_TURN` (default `1`): `0` restores one version per update.

### 116.2 Regression guard baseline

A full rewrite is compared with the content at the **start of the turn**: when the latest version belongs to
this turn, the baseline is the version before it (`ArtifactStore.previous`); when the artifact was created in
this turn (no earlier version), the current content. So in-turn rewrites cannot launder drops: rewrite A that
drops X is rejected, re-submitted and saved with the record; a later rewrite B that still lacks X is measured
against the start of the turn again and X is reported again. The reject-once mark (§113.1) is now keyed by
(artifact, baseline version, digest of the **current** content): the identical re-submit right after a
rejection finds the same key and is saved (no loop), while a rewrite after the turn's content changed gets its
own first rejection. On an amend the review record of the version is merged: a full rewrite replaces the
`regression` entry (so a rewrite that restores everything clears it), a targeted edit leaves it; review keys of
the §111 loop are updated by the new review.

The §111/§113.3 review is wired to full rewrites (and creates) only, never to `old_text`/`new_text` edits, and
is cached per content within the turn: a turn of many targeted edits runs no review; unchanged.

### 116.3 Version cap: prune, never block

`ARTIFACT_MAX_VERSIONS` no longer produces an error. When a NEW version would exceed it, the oldest versions
**except v1** are deleted first (with their review records), so the artifact keeps v1 (the original the user
asked for) and the newest ones; numbers keep growing, so the list may have gaps (e.g. `[1, 5, 6]`). Choice:
pruning over an error because the error is what made the model create a duplicate; over raising the cap because
storage stays bounded; v1 is kept because «what did I ask for at first» is the version people go back to. With
one version per turn the cap is now reached after 30 turns of changes, not 30 edits. The `artifact` description
adds: «Several updates in one turn are folded into ONE version. Never create a new artifact to get around a
limit or an error of an existing one: keep updating the same one.» (the goldens change only by this sentence).

### 116.4 Clients and caching

- `GET /v1/artifacts/{id}?version=N`, `/render` and `/download`: an older numbered version is still
  `private, max-age=86400, immutable`; the **latest** number is now `no-store`, because its turn may still
  amend it (the web panel re-renders `?version=N` at every `artifact` event and would otherwise show the first
  edit from the browser cache).
- The versions list gains `edits` and `updated_at` (additive; the Android `ArtifactVersion` ignores unknown
  keys). The web panel (`artifacts-panel.js`: select of the listed versions, prev/next by index) and the
  Android viewer (sorted list, «vN» chips) just show fewer versions; neither assumes contiguous numbers. A
  message card pointing at a pruned version gets the usual «version not found» (404) when opened.

### 116.5 Environment

| Variable | Default | Meaning |
|---|---|---|
| `ARTIFACT_VERSION_PER_TURN` | `1` | updates in one turn amend the turn's version (`0` = one version per update) |
| `ARTIFACT_MAX_VERSIONS` | `30` | versions kept per artifact; past it the oldest except v1 are pruned |

### 116.6 Tests

`tests/test_artifact_turn_versions.py`: nine edits in one turn → one version with `edits` 9, all applied, the
earlier version untouched, distinct results, one card, the next turn → a new version; create + edit in one turn
→ v1; a lossy rewrite after an in-turn edit rejected against the start of the turn; two in-turn rewrites cannot
launder drops (both rejected once, both recorded against v1); reject → re-submit → edit → restoring rewrite in
one turn (regression entry cleared); `ARTIFACT_VERSION_PER_TURN=0`; cap pruning keeps v1 and the newest; the
latest number is `no-store`; the description; the loop guard with per-edit results. Updated: `test_artifacts.py`
(cap prunes instead of refusing, cache headers), `test_artifact_guard.py` (the in-turn re-submit and edit make
one version).


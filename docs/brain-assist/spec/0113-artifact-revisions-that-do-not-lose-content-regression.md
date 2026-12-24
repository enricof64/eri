## 113. Artifact revisions that do not lose content: regression guard, targeted edits, review of what was lost (2026-10-29, branch `feat/artifact-regression-guard`)

A long markdown artifact revised over several turns (v1 → v7) was REWRITTEN whole by the model at every change
(`artifact action=update content=…`). Each rewrite silently dropped details nobody had mentioned in the last turn
(single list items, a numeric threshold in a table row, a risk), while the «Richieste coperte» table (§111) still
showed every request ✅: it tracks only what the user asked in chat, and updates were not reviewed at all. The
context was small, so it was not a context-window problem. Two causes: (1) an artifact call over
`HISTORY_CHARS` (8000) is removed from the conversation context (see §18 «the artifact calls in the conversation
context»), so on later turns the model rewrites a document it no longer sees; (2) the tool description told it
to send «the full new content», with `old_text`/`new_text` presented as the exception. Module
`assist/artifacts/guard.py`; wiring in `artifacts/tool.py` and `quality.py`.

### 113.1 The guard (server side)

On `action=update` **with full `content`**, for `markdown` and `code` artifacts (other types are not checked):

- **Items.** Markdown: headings, list items (bullets, numbered, checkboxes) and table rows, outside fenced code;
  the «Richieste coperte» section is skipped (the review rewrites it). Code: the names of top-level definitions
  (`def`, `class`, `function`, `fun`, `func`, `fn`, `interface`, `struct`, `enum`, `object`), exact match.
- **Fuzzy match.** Item text is normalised (markdown emphasis and links removed, lowercase, one space). An old
  item is still present if it appears verbatim anywhere in the new text (also moved into a paragraph), or if some
  new item reaches `ARTIFACT_REGRESSION_THRESHOLD` (default 0.6) as the max of word containment (share of the old
  item's words in the candidate) and `difflib` ratio. **Numbers are kept strictly**: a candidate that lacks a
  number of the old item does not match (a changed threshold is a change the user must see), so a rephrasing
  passes but «≤ 5%» disappearing does not.
- **Declared removals.** Items listed in the new content under a section whose heading starts with
  «Rimosso…» / «Removed…» (the description asks for «Rimosso (da approvare)») are accounted for, also as a
  short mention (80% of the entry's words in the old item).
- **Big shrink.** A rewrite under `ARTIFACT_REGRESSION_SHRINK` (default 0.6) of the previous length, for
  documents of at least 1500 characters, is a regression even when no item is missing (paragraphs lost), unless
  the new text has a «Rimosso» section.
- **Not checked:** `old_text`/`new_text` edits (explicit and local), and `allow_removals: true` with a required
  `removed_reason` (the user asked for the removal; without a reason the call is refused). The accepted list and
  the reason are recorded.

**Reject once, then save with a record (`ARTIFACT_REGRESSION_GUARD`, default `on`).** Choice: the FIRST
offending full update of a version is **not saved**; the tool result lists the dropped items (at most
`ARTIFACT_REGRESSION_MAX_LIST`, default 15, each cut to 140 characters) and tells the model to apply only the
requested changes with `old_text`/`new_text`, or keep the items, or list them under «Rimosso (da approvare)», or
pass `allow_removals`. The NEXT full update of the same base version is saved whatever it drops, so the model
cannot loop and the user is never blocked; the drop list goes into the version's `artifact_reviews` record
(`{"regression": {base_version, count, dropped, mode, shrink?, accepted, reason?}}`) and the tool result carries a
WARNING asking the model to tell the user what is missing and offer to restore it. The «already rejected» mark
is in process memory, keyed by (artifact, base version), one hour; a restart in between costs one more
rejection, nothing else. `warn`: never reject, save with the record and the warning. `off`: no check. Reject
rather than warn by default because a warning after the fact leaves the loss in the latest version, which is
the one the user reads, while a rejection costs one extra tool call and usually ends in a targeted edit.

### 113.2 Prompting

- The `artifact` description now says: to revise, if the current content is not in the conversation, call
  `action=read` first (`offset` continues a long artifact, 12000 characters per call); then `action=update` with
  `old_text` + `new_text` for each change (several calls allowed); full content only when the user asks for a
  rewrite or the structure changes radically, and then keep every section, point and number; anything removed
  goes in «Rimosso (da approvare)» or `allow_removals` + `removed_reason`.
- The per-turn context line (`context_line`, in the user message, so the cached prefix is unchanged) says the
  same in one sentence and, for markdown artifacts over `HISTORY_CHARS` (whose content is not in the context),
  adds the length and the outline (headings, at most 12 / 400 characters), so the model knows what is there.

### 113.3 Review of a rewrite (§111 loop)

A full-content update of a long markdown artifact (same `_quality_kind` rules as a create: `QUALITY_LOOP` and
`QUALITY_MIN_CHARS`, or a long job with its ledger) is now reviewed too, with `QUALITY_ON_UPDATE` (default on):
the stale «Richieste coperte» section the model copied is stripped (`quality.strip_table`) and the review +
optional revision run again. The items the guard found missing (when saved without `allow_removals`, at most 8)
are added to the ledger as **high** requirements «Mantenere dalla versione precedente: …», so the reviewer checks
them next to the chat requests, a revision restores them when it can, and the table shows them to the user
instead of an all-✅ table. Cost stays bounded: the reviewer gets the diff, never the previous version, and
nothing is added when nothing was lost. `old_text`/`new_text` edits are not reviewed (unchanged).

### 113.4 Environment

| Variable | Default | Meaning |
|---|---|---|
| `ARTIFACT_REGRESSION_GUARD` | `on` | `on` reject once then save with record, `warn` save with record, `off` |
| `ARTIFACT_REGRESSION_THRESHOLD` | `0.6` | similarity (0.3-0.95) at which an old item counts as present |
| `ARTIFACT_REGRESSION_SHRINK` | `0.6` | new/old length under which a rewrite is a big shrink (0 = never) |
| `ARTIFACT_REGRESSION_MAX_LIST` | `15` | dropped items listed to the model and recorded |
| `QUALITY_ON_UPDATE` | `1` | review full-content updates of long markdown artifacts (§111) |

### 113.5 Tests

`test_artifact_guard.py`: drops detected (items, table row with a threshold), rephrasing and additions ignored, a
changed number is a drop, «Rimosso» / «Removed» sections account for items, coverage table and code fences
ignored, code definitions, capped listing; tool: first lossy update rejected and the second saved with the record
and a warning, rephrased update saved, `old_text`/`new_text` bypass, `allow_removals` needs a reason, `warn` and
`off`, big shrink rejected, `read` with `offset`, outline in the context line, and the review of an update getting
the lost items as requirements with the stale table stripped. The golden prompt/store files (§53) change only by
the longer tool description. `test_steps.py`: the production sequence (read, read, full update, three edits,
read, edit, read) is not a loop; the same read with the same result three times is; an update re-submitted after
a rejection is not a duplicate; an identical update with an identical result still stops at two.

### 113.6 Loop guard: a re-read after a change is progress

In production a turn did `read`, `read`, a full `update`, three `old_text` edits (versions 8 → 11), then a third
identical `read`, and the loop guard (§23, §81) ended it («ho chiamato «artifact» 8 volte di seguito senza fare
progressi»): the same-arguments counter ignored the result. Now, for the actions in `steps.RESULT_KEYED`
(`read`, `list`, `get`, `update`), a repeat is counted per (arguments, result digest): a read that returns
changed content, or an edit that made a new version, starts a new count. The same read with the same result
three times is still a loop (limit 3); an identical update with an identical result still stops at 2
(`PER_TOOL_SAME_ARGS`), and `create` keeps the strict per-arguments count (a second identical create is a
duplicate). This also lets the §113.1 re-submit (same arguments, «NOT saved» then «updated») through. The other
rules (five failures in a row, results already seen after five calls) are unchanged.



### 113.6 Removal means removal (2026-12-24, branch `fix/artifact-removed-section`)

Bug: asked to remove sections, the model said it had, but v2 ended with a section «Rimosso (da approvare)»
restating them: the text was still in the document, moved to the bottom. Cause: the guard of §113.1/§113.2
itself told the model to list removals under that heading, and counted such a section as «declared»
(it also exempted the big-shrink check). A model that missed `allow_removals` took the way out the tool offered.

Now: the «Rimosso/Removed» section is no longer a way out. `guard.graveyard()` finds headings like it that
the previous version did not have, and `update` (full or `old_text`) is refused every time, in every mode,
with the instruction to really delete the text. Items under such a heading no longer count as present, and
the shrink check has no exemption. The removed text lives only in the previous version (version menu). The tool
description and the accepted-removal result tell the model to say what it removed, which version holds it,
and to offer `action=restore`. New action `restore` (+ `version`): the content of an older version becomes a
new latest version; history is never rewritten. The system-prompt language line no longer names the heading.

## 146. ERI Code: `done.text` is this run's answer, never the previous one (branch `fix/code-done-stale`)

A run that ended without new assistant text (a failed automatic compaction — «Summarization failed: generation hit
the token cap…», §141 —, a full context, an engine error, tools and then silence) sent in its `done` event the
PREVIOUS run's answer verbatim: `run_end` kept `last_text` when the turn's text was empty, and `done.text` was
`last_text`. Three different messages got the same old answer.

1. **Per run.** `_run` starts with an empty answer (`meta.run_text`); only a non-empty final text of this run sets
   it (and `last_text`, which stays «the last real answer» for the memory note and the PR body). Several phases in
   one run (planner + executor, queued follow-ups): the last non-empty one.
2. **No answer = say why.** `done.text` is then «Il modello non ha risposto: <motivo> (<errore>).» and the event
   carries `no_answer: {reason, error?}` for the clients: `compaction` (a compaction of this run failed, its error),
   `context` (context exceeded), `stopped` (the person stopped it), the outcome (`timeout`, `stall`, `loop`, `budget`,
   `cap`, `paused`, `aborted`, `interrupted`), `error` (with `sess.error`), `empty` (the turn ended without text).
3. A run whose compaction failed but whose model answered anyway keeps that answer, with no `no_answer`.


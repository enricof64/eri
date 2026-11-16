## 195. ERI Code shows what a long reasoning is working on (2026-11-15, branch `feat/code-macro-steps`)

Owner request: in ERI Code a reasoning can run for ten minutes and all one sees is «thinking»; show a few macro-steps of the progress.

- **What.** While the model reasons, the live activity carries `llm.lines`: up to four one-line headlines (at most 140
  characters) of what the model decides, plans or examines — «The bug is in the retry loop», «First, read sync/client.py» —
  picked out of the reasoning stream by `code_runner/headlines.py` (plan sentences or file names; filler such as «Okay, so…»,
  hesitations, short or repeated sentences dropped; one new line per 5 s at most after the first two; near-duplicates
  rejected, with the words every plan sentence shares ignored).
- **Privacy, the one exception to §90.** The activity channel said «counts and timings only, never text». It still keeps no
  reasoning text: only an unfinished sentence waits in a buffer of at most 6000 characters, and the headlines (≤ 6, ≤ 140 chars)
  live in memory, are replaced at every model call, travel only on the session's own activity channel (the owner's live view,
  already behind the session token) and are never stored or logged. The stream meter hands the reasoning delta to the tracker as
  a `thought` event; the answer text never does.
- **Clients.** Web: a list of lines under the live row (the newest in full colour). Android (ERI Chat's Code): the same under the
  activity bar, and the slim folded line shows the newest headline instead of the token counters while it thinks.
- Tests: `test_headlines.py`, `test_activity.py`, `code-activity.test.mjs`, `CodeActivityTest`.



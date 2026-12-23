# SPDX-License-Identifier: MPL-2.0
"""The AI layer of ERI Mail (M6): summaries, reply drafting, triage and screening, extraction proposals.

Local first, on by default, and never an actor: every function here PROPOSES. Nothing sends, moves, deletes or writes to a
mailbox. Mail text is untrusted DATA (delimited, never followed); the model has no tools. The shared pieces live in `core`
(model roles, the cloud gate, the budget, the cache keys) and `vault` (what is kept, sealed, and for how long).
"""

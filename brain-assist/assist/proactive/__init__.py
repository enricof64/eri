# SPDX-License-Identifier: AGPL-3.0-only
"""Proactive ERI (SPEC §164): ERI does the first pass on what reaches the owner.

One event inbox (`store`) fed by sources (`sources`: the infra push webhook,
new mail, new Paperless documents, calendar conflicts), deduplicated and
coalesced; a two-stage triage (`rules`: deterministic, no LLM, drops most
events; `engine`: the survivors in BATCHES, one LLM call per batch, under an
hourly and daily budget, outside quiet hours, on the background lane and
never while a person's turn is running); one action per surviving event
(diagnosis with an approve button, mail summary + draft reply, deadline +
reminder proposal, or the daily digest). Everything the inbox did is in the
«Cosa ha fatto ERI oggi» log (`routes`).

Cheap by construction: polling and rules are code; the LLM sees only what the
rules let through, a batch at a time.
"""

# SPDX-License-Identifier: MPL-2.0
"""Interactions from the person's own channels (roadmap C2 ingest), the collecting half.

A job (`people-ingest`) reads the messaging bridge and the person's mailboxes, reduces them to **day counts per contact or
address** (never a text, a subject or a name) and hands them to eri-brain-api (`POST /v1/people/ingest`), which matches addresses
exactly and writes one interaction per contact, source and day. An address that cannot be matched with certainty is kept here as
a **candidate to confirm** (a masked label, a hash, the contact ids it could be): only a person's choice links it, and a link is
all that is remembered, so the next run writes the days. Nothing in this package sends, replies or writes to a channel.

`rules` is pure; `store` keeps hashes, masked labels and ids; `collect` reads the channels; `runner` is the job; `routes` is the
person's settings and the confirm / dismiss of candidates. Off for everybody until a person turns it on.

Separate opt-in (`summaries`, plus install switches): `summarize` makes one short summary of a day's exchange per matched entry, from messages
read at run time and dropped; only the cleaned summary and hashes are kept (see docs/dev/eri-pim-roadmap.md, C2 ingest).
"""

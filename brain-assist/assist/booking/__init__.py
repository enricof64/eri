# SPDX-License-Identifier: MPL-2.0
"""ERI Booking (SPEC 952): a personal booking link on top of the agenda ERI already reads and writes.

A person publishes *booking types* («Intro call, 30 min», «Dinner»): each has its own hours, buffers, notice, the calendars
that make them busy, the calendar a booking is written to, how it is confirmed (`auto` | `manual`) and, optionally, the
mailbox that sends the visitor a confirmation. A visitor opens `/b/<handle>/<slug>`, picks a time, and the booking becomes
an ordinary CalDAV event that every ERI client already shows.

- `settings`   — environment knobs (public URL, trusted proxy header, proof of work, retention, mail caps)
- `store`      — SQLite `/data/booking.sqlite`: the only SQL
- `busy`       — what blocks the owner: calendar events + the owner's own holds; fails closed
- `service`    — the state machine: book, approve, decline, cancel, reschedule; the critical section
- `mailer`     — the «booking confirmation» send source: fixed templates, the visitor's own address only, hard caps
- `antibot`    — honeypot + minimum fill time, self-hosted proof of work, per-address and per-owner limits
- `public`     — `/b/*`: the only unauthenticated surface (HTML + JSON), served from its own host
- `routes`     — `/v1/booking/*`: the owner's management API (person token only)
- `texts`      — the public pages' and mails' strings (en, it)
- `jobs`       — expiry, retention purge, reconciliation, reminders
- `static/`    — one script and one stylesheet, same origin, no third party

The public router imports no tool, model or secret code: it reaches only `service`.
"""

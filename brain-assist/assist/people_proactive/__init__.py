# SPDX-License-Identifier: MPL-2.0
"""Proactivity about people (roadmap phase C3): ERI proposes, a person decides, nothing is ever sent.

Three kinds of proposal, all for people the owner opted in one by one: "it has been a while since you heard X" (from the
last contact the heatmap knows and a cadence per person), a birthday coming (with a DRAFT greeting from what the card says
the person likes), an open commitment of the owner's (with a draft message). Off by default, quiet hours 21:00-08:00, at most
two a day for everything together, and a dismissal is remembered. A proposal is a notification with a draft in it: the only
actions are to dismiss or snooze it, and both are a person's.

`rules` is pure (no I/O, no clock); `store` keeps ids and dates, never a text; `draft` writes the text for the proposals that
survived the ceiling; `runner` is the job; `routes` is the person's settings and the dismiss / snooze.
"""

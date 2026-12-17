# SPDX-License-Identifier: MPL-2.0
"""Tasks (SPEC §36): one task model for ERI Task, ERI's agents and the brief.

Tasks live in a standard backbone behind a pluggable `TaskBackend`
(`backend.py`): CalDAV VTODO on the person's Nextcloud (`caldav.py`, the
default adapter, ADR docs/adr/0001-eri-task-backbone.md) or, as an
optional integration, the person's own Vikunja (`vikunja.py`). Which one a person uses comes from
their own connectors (`resolve.py`); nothing here names a person.

    model.py    Task / TaskList / Reminder (what every adapter speaks)
    ical.py     a small iCalendar codec that keeps what it does not understand
    vtodo.py    Task <-> VTODO (CATEGORIES, RELATED-TO, VALARM, RRULE…)
    recur.py    next occurrence of a recurring task (complete = move forward)
    registry.py task stores register themselves: `STORE = StoreSpec(...)` per adapter (§36.12)
    service.py  what routes and tools call (gate, default list, summary)
    routes.py   /v1/tasks/* for the app
    nlparse.py  «pagare bolletta venerdì alle 18 #casa» via the LLM (fallback)
    shared.py   shared lists of a household: members, pending shares, notifications (§36.9)
    shopping.py /v1/tasks/shopping/*: the Mealie shopping list via ERI Chef, as the caller (§36.10)
    internal_api.py /v1/internal/tasks/*: a person's tasks for eri-brain-api (§36.11)
    migrate.py  one-shot copy Vikunja → CalDAV (§36.7)
"""

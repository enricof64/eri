# SPDX-License-Identifier: MPL-2.0
"""Calendar profile smoke: an event and a task round-trip through ERI's own code.

    docker compose exec -T eri-brain-api     python - events USER < install/calendar_check.py
    docker compose exec -T brain-assist python - tasks  USER < install/calendar_check.py

`events` (in eri-brain-api): create an event through /v1/calendar/events, read it
back through /v1/calendar/events and through the «Today» view (/v1/today).
`tasks` (in brain-assist): create a task through the CalDAV task backend the
app uses, list it, delete it. Nothing secret is printed. Standard library
only for `events`; `tasks` imports brain-assist's own modules.
"""
import asyncio
import datetime
import json
import os
import sys
import urllib.error
import urllib.parse
import urllib.request


def call(method, url, body=None, headers=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(url, data=data, method=method, headers=dict(headers or {}))
    if data is not None:
        req.add_header("Content-Type", "application/json")
    try:
        with urllib.request.urlopen(req, timeout=60) as r:
            return r.status, json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        return e.code, e.read().decode("utf-8", "replace")[:200]


def events(user):
    api = "http://127.0.0.1:8050"
    # The bearer too: with REST_AUTH_MODE=enforce the admin header alone is a 401.
    hdr = {"X-Admin-Token": os.environ.get("BRAIN_ADMIN_TOKEN", ""),
           "Authorization": "Bearer " + os.environ.get("BRAIN_REST_TOKEN", "")}
    now = datetime.datetime.now()
    start = datetime.datetime.combine(now.date(), datetime.time(0, 5))   # inside «Today» whatever the hour
    summary = f"eri-calendar-check {now:%H%M%S}"
    st, ev = call("POST", f"{api}/v1/calendar/events", {
        "summary": summary, "start": start.strftime("%Y-%m-%dT%H:%M"), "user_id": user}, hdr)
    if st != 200:
        return f"FAIL create event: HTTP {st} {ev}"
    uid = ev.get("uid") or ev.get("id") or ""
    q = urllib.parse.urlencode({"user_id": user, "start": (now - datetime.timedelta(days=1)).isoformat(),
                                "end": (now + datetime.timedelta(days=3)).isoformat()})
    st, lst = call("GET", f"{api}/v1/calendar/events?{q}", headers=hdr)
    titles = [e.get("summary") or e.get("title") for e in (lst or {}).get("events", [])] if st == 200 else []
    if summary not in titles:
        return f"FAIL read back: HTTP {st}, not found among {len(titles)} events"
    st, today = call("GET", f"{api}/v1/today?user_id={urllib.parse.quote(user)}", headers=hdr)
    shown = [e.get("summary") or e.get("title") for e in (today or {}).get("events", [])] if st == 200 else []
    if summary not in shown:
        return f"FAIL the «Today» view does not show the event (HTTP {st}, keys {sorted((today or {}))[:8]})"
    if uid:
        call("DELETE", f"{api}/v1/calendar/events/{urllib.parse.quote(str(uid))}?user_id={user}", headers=hdr)
    return f"ok event created, read back and on «Today» (user={user})"


def tasks(user):
    import uuid
    from assist.tasks import resolve
    from assist.tasks.model import Task

    async def run():
        r = await resolve.resolve(user)
        if r.backend is None or r.kind != "caldav":
            return f"FAIL no CalDAV task backend for {user}: {r.reason}"
        lists = await r.backend.lists()
        if not lists:
            return "FAIL the server has no task list"
        lid = lists[0].id
        tid = uuid.uuid4().hex
        t = await r.backend.create(lid, Task(id=tid + ".ics", list_id=lid, title="eri-calendar-check task", uid=tid))
        names = [x.title for x in await r.backend.tasks(lid)]
        await r.backend.delete(lid, t.id)
        if "eri-calendar-check task" not in names:
            return "FAIL the task was created but not listed"
        return f"ok task created, listed and deleted through the CalDAV backend (user={user})"
    return asyncio.run(run())


if __name__ == "__main__":
    what, who = (sys.argv[1:3] + ["", ""])[:2]
    out = {"events": events, "tasks": tasks}.get(what, lambda u: "FAIL usage: events|tasks USER")(who)
    print(out)
    sys.exit(0 if out.startswith("ok") else 1)

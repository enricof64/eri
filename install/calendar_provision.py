# SPDX-License-Identifier: MPL-2.0
"""Calendar profile: link each person to the bundled CalDAV server.

Run INSIDE eri-brain-api by install.sh (the script is passed with -c, so stdin stays
free for the password):

    docker compose exec -T eri-brain-api python -c "$(cat install/calendar_provision.py)" pending
    printf '%s' "$password" | \
      docker compose exec -T eri-brain-api python -c "$(cat install/calendar_provision.py)" link alice

`pending`  prints the ids of the people who have no calendar yet (active humans
           with neither a `caldav` nor a `nextcloud` connection).
`link U`   (also creates their `contacts` address book) reads the person's CalDAV password from STDIN (never from argv, never
           printed), creates their calendar `Personal` (events and tasks) on the
           server, and saves the `caldav` connection through the same API the
           dashboard uses: the registry seals the password like any other
           connector secret.

Standard library only. Exit 1 on failure, with a message that holds no secret.
"""
import base64
import json
import os
import sys
import urllib.error
import urllib.request

API = "http://127.0.0.1:8050"
CALDAV = os.environ.get("CALDAV_BUNDLED_URL", "http://caldav:5233/dav").rstrip("/")
ADMIN = os.environ.get("BRAIN_ADMIN_TOKEN", "")
REST = os.environ.get("BRAIN_REST_TOKEN", "")   # bearer: REST_AUTH_MODE=enforce refuses the admin header alone

MKCOL = ('<?xml version="1.0" encoding="utf-8"?>'
         '<mkcol xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:caldav"><set><prop>'
         '<resourcetype><collection/><C:calendar/></resourcetype>'
         '<displayname>Personal</displayname>'
         '<C:supported-calendar-component-set><C:comp name="VEVENT"/><C:comp name="VTODO"/>'
         '</C:supported-calendar-component-set></prop></set></mkcol>')


MKCOL_BOOK = ('<?xml version="1.0" encoding="utf-8"?>'
              '<mkcol xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav"><set><prop>'
              '<resourcetype><collection/><C:addressbook/></resourcetype>'
              '<displayname>Contacts</displayname></prop></set></mkcol>')


def fail(msg):
    print(f"FAIL {msg}", file=sys.stderr)
    sys.exit(1)


def api(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(API + path, data=data, method=method, headers={
        "X-Admin-Token": ADMIN, "Authorization": "Bearer " + REST,
        "Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=30) as r:
            return json.loads(r.read() or b"null")
    except urllib.error.HTTPError as e:
        fail(f"{method} {path}: HTTP {e.code}")


def pending():
    for u in api("GET", "/v1/users/?active=true").get("results", []):
        if u.get("kind") != "human" or not u.get("active", True):
            continue
        have = set(u.get("services") or [])
        if not ({"caldav", "nextcloud"} & have):
            print(u["user_id"])


def link(user):
    pwd = sys.stdin.read().strip()
    if not pwd:
        fail("no password on stdin")
    url = f"{CALDAV}/{user}"
    auth = base64.b64encode(f"{user}:{pwd}".encode()).decode()
    req = urllib.request.Request(f"{url}/personal/", data=MKCOL.encode(), method="MKCOL", headers={
        "Authorization": f"Basic {auth}", "Content-Type": "application/xml"})
    try:
        urllib.request.urlopen(req, timeout=30).close()
    except urllib.error.HTTPError as e:
        # 405 = the calendar is already there (re-run): fine.
        if e.code != 405:
            fail(f"creating the calendar for {user}: HTTP {e.code} (is the account in the server?)")
    except urllib.error.URLError as e:
        fail(f"creating the calendar for {user}: {type(e.reason).__name__}")
    # The person's address book too (SPEC §784.2c): Radicale speaks CardDAV on the same
    # server (proved by install/carddav_check.py). The phone can sync it (DAVx5, iOS); to
    # keep it in step with Monica the person adds a «Rubrica (CardDAV)» connection.
    req = urllib.request.Request(f"{url}/contacts/", data=MKCOL_BOOK.encode(), method="MKCOL", headers={
        "Authorization": f"Basic {auth}", "Content-Type": "application/xml"})
    try:
        urllib.request.urlopen(req, timeout=30).close()
    except urllib.error.HTTPError as e:
        if e.code != 405:           # 405 = already there
            print(f"warning: no address book for {user}: HTTP {e.code}", file=sys.stderr)
    except urllib.error.URLError as e:
        print(f"warning: no address book for {user}: {type(e.reason).__name__}", file=sys.stderr)
    api("PUT", f"/v1/users/{user}/services/caldav", {"config": {
        "url": url, "user": user, "password": pwd}})
    print(f"ok {user}")


def main(argv):
    if len(argv) >= 2 and argv[1] == "pending":
        return pending()
    if len(argv) >= 3 and argv[1] == "link":
        return link(argv[2])
    fail("usage: pending | link <user>")


if __name__ == "__main__":
    main(sys.argv)

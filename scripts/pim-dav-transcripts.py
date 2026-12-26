#!/usr/bin/env python3
# SPDX-License-Identifier: MPL-2.0
"""Scripted CalDAV/CardDAV clients against a LIVE eri-pim, with recorded transcripts as golden contract tests.

Each scenario replays the request pattern of a client family (macOS/iOS Calendar and Reminders, Apple Contacts, an Android DAV
sync app, Thunderbird): discovery with PROPFIND and `.well-known`, a first `sync-collection`, `If-None-Match`/`If-Match`
writes, `calendar-multiget`/`addressbook-multiget`, incremental sync with a tombstone. The patterns are RECONSTRUCTED from the
documented behaviour of those clients (not captured from a device): the list of what only a person on a real device can check is
in docs/dev/eri-pim-dav-devices.md, section 7.

    # record (writes the normalised transcripts):
    PIM_DAV_URL=http://127.0.0.1:8801 PIM_USER=tester PIM_TOKEN_FILE=token python3 scripts/pim-dav-transcripts.py --record shared/pim-golden/dav/live
    # check (replays and compares with the recorded ones; exit 1 on any difference):
    PIM_DAV_URL=... python3 scripts/pim-dav-transcripts.py --check shared/pim-golden/dav/live

Needs a throwaway instance (`eri-pim provision tester`, `eri-pim token-add tester --name transcripts`) and INVENTED DATA ONLY: every
object it creates is named `dev-transcript-*` and is deleted at the end of its scenario. Normalisation replaces what changes
between runs (ETags, sync tokens, dates, the DTSTAMP the server may add) by numbered placeholders, so a transcript says
"the second ETag", never a value. The token is read from a file and never printed or recorded.
"""
import base64
import http.client
import json
import os
import re
import sys
import urllib.parse

UA = {
    "macos": "macOS/26.5 (25F71) dataaccessd/1.0",
    "ios": "iOS/26.5 dataaccessd/1.0",
    "davx5": "DAVx5/4.5-ose (dav4jvm; okhttp/4.12)",
    "thunderbird": "Mozilla/5.0 Thunderbird/140.0",
}
XML = "application/xml; charset=utf-8"
ICS = "text/calendar; charset=utf-8"
VCF = "text/vcard; charset=utf-8"
NS = ('xmlns:D="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav" xmlns:CAL="urn:ietf:params:xml:ns:caldav" '
      'xmlns:CS="http://calendarserver.org/ns/" xmlns:A="http://apple.com/ns/ical/"')


def ics(uid, body, comp="VEVENT"):
    return (f"BEGIN:VCALENDAR\r\nVERSION:2.0\r\nPRODID:-//invented//EN\r\nBEGIN:{comp}\r\nUID:{uid}\r\n"
            f"DTSTAMP:20261201T000000Z\r\n{body}END:{comp}\r\nEND:VCALENDAR\r\n")


def vcf(uid, fn, tel, version="3.0"):
    return (f"BEGIN:VCARD\r\nVERSION:{version}\r\nUID:{uid}\r\nFN:{fn}\r\nN:{fn.split()[-1]};{fn.split()[0]};;;\r\n"
            f"TEL;TYPE=CELL:{tel}\r\nEND:VCARD\r\n")


def propfind(props, depth="0"):
    return ("PROPFIND", {"Depth": depth, "Content-Type": XML},
            f'<?xml version="1.0" encoding="UTF-8"?><D:propfind {NS}><D:prop>{props}</D:prop></D:propfind>')


def sync(token="", props="<D:getetag/>"):
    return ("REPORT", {"Depth": "1", "Content-Type": XML},
            f'<?xml version="1.0" encoding="UTF-8"?><D:sync-collection {NS}><D:sync-token>{token}</D:sync-token>'
            f"<D:sync-level>1</D:sync-level><D:prop>{props}</D:prop></D:sync-collection>")


def multiget(kind, hrefs, data):
    root, ns = ("CAL:calendar-multiget", "calendar-data") if kind == "cal" else ("C:addressbook-multiget", "address-data")
    h = "".join(f"<D:href>{x}</D:href>" for x in hrefs)
    return ("REPORT", {"Depth": "1", "Content-Type": XML},
            f'<?xml version="1.0" encoding="UTF-8"?><{root} {NS}><D:prop><D:getetag/>{data}</D:prop>{h}</{root}>')


def cal_query(start, end):
    return ("REPORT", {"Depth": "1", "Content-Type": XML},
            f'<?xml version="1.0" encoding="UTF-8"?><CAL:calendar-query {NS}><D:prop><D:getetag/></D:prop><CAL:filter>'
            f'<CAL:comp-filter name="VCALENDAR"><CAL:comp-filter name="VEVENT"><CAL:time-range start="{start}" end="{end}"/>'
            "</CAL:comp-filter></CAL:comp-filter></CAL:filter></CAL:calendar-query>")


# a step is (name, method, path, headers, body, options); options: ok=[statuses], cap={name: "etag"|"sync"}, auth=False
def step(name, req, path, ok, auth=True, cap=None, headers=None):
    m, h, b = req if isinstance(req, tuple) else (req, {}, "")
    return dict(name=name, method=m, path=path, headers={**h, **(headers or {})}, body=b, ok=ok, auth=auth, cap=cap or {})


def scenarios(u):
    cal, tasks, book = f"/dav/calendars/{u}/calendar/", f"/dav/calendars/{u}/tasks/", f"/dav/addressbooks/{u}/contacts/"
    ev = "dev-transcript-event-1"
    ev1 = ics(ev, "DTSTART;TZID=Europe/Paris:20261230T090000\r\nDTEND;TZID=Europe/Paris:20261230T100000\r\n"
              "RRULE:FREQ=WEEKLY;COUNT=6\r\nEXDATE;TZID=Europe/Paris:20270106T090000\r\nSUMMARY:Invented weekly\r\n")
    ev2 = ev1.replace("Invented weekly", "Invented weekly, renamed")
    inv = "dev-transcript-invited-1"
    invited = ics(inv, "DTSTART:20270115T100000Z\r\nDTEND:20270115T110000Z\r\nSUMMARY:Invented with guests\r\n"
                  "ORGANIZER;CN=Test One:mailto:test-one@example.invalid\r\n"
                  "ATTENDEE;PARTSTAT=NEEDS-ACTION;RSVP=TRUE:mailto:guest-one@example.invalid\r\n")
    allday = ics("dev-transcript-allday-1", "DTSTART;VALUE=DATE:20261231\r\nDTEND;VALUE=DATE:20270101\r\nSUMMARY:Invented all day\r\n")
    todo = ics("dev-transcript-todo-1", "DUE;TZID=Europe/Paris:20261231T170000\r\nSUMMARY:Invented reminder\r\nSTATUS:NEEDS-ACTION\r\n", "VTODO")
    todo_done = todo.replace("STATUS:NEEDS-ACTION", "STATUS:COMPLETED\r\nCOMPLETED:20261230T120000Z\r\nPERCENT-COMPLETE:100")
    card = vcf("dev-transcript-card-1", "Test One", "+1 555 0100")
    card2 = card.replace("+1 555 0100", "+1 555 0101")
    tb = "dev-tb-1@devtest"
    tb_href = cal + urllib.parse.quote(tb, safe="")  # no extension: "devtest.ics" would read as a domain name
    homeprops = ("<D:current-user-principal/><CAL:calendar-home-set/><C:addressbook-home-set/><D:principal-URL/>"
                 "<CAL:calendar-user-address-set/><CAL:schedule-inbox-URL/><CAL:schedule-outbox-URL/>")
    collprops = ("<D:resourcetype/><D:displayname/><CS:getctag/><D:sync-token/><A:calendar-color/><CAL:supported-calendar-component-set/>"
                 "<D:current-user-privilege-set/><D:owner/><CAL:calendar-description/><A:calendar-order/>")
    S = step
    out = {}
    out["apple-calendar-macos"] = ("macos", [
        S("options_without_login", "OPTIONS", "/dav/", [200], auth=False),
        S("well_known_redirects", ("PROPFIND", {"Depth": "0"}, ""), "/.well-known/caldav", [301], auth=False),
        S("first_request_has_no_credentials_so_401_with_challenge", propfind("<D:current-user-principal/>"), "/dav/", [401], auth=False),
        S("current_user_principal", propfind("<D:current-user-principal/>"), "/dav/", [207]),
        S("principal_and_homes", propfind(homeprops), f"/dav/principals/{u}/", [207]),
        S("calendars_listed_with_apple_properties", propfind(collprops, "1"), f"/dav/calendars/{u}/", [207]),
        S("first_sync_has_no_tombstones", sync(), cal, [207], cap={"s0": "sync"}),
        S("create_event_if_none_match", ("PUT", {"If-None-Match": "*", "Content-Type": ICS}, ev1), cal + ev + ".ics", [201], cap={"e1": "etag"}),
        S("create_again_is_refused", ("PUT", {"If-None-Match": "*", "Content-Type": ICS}, ev1), cal + ev + ".ics", [412]),
        S("same_bytes_again_with_if_match_is_a_no_op", ("PUT", {"If-Match": "{{etag:e1}}", "Content-Type": ICS}, ev1), cal + ev + ".ics", [204]),
        S("get_returns_the_stored_bytes_and_the_same_etag", "GET", cal + ev + ".ics", [200]),
        S("not_modified", "GET", cal + ev + ".ics", [304], headers={"If-None-Match": "{{etag:e1}}"}),
        S("update_with_if_match", ("PUT", {"If-Match": "{{etag:e1}}", "Content-Type": ICS}, ev2), cal + ev + ".ics", [204], cap={"e2": "etag"}),
        S("update_with_a_stale_etag_is_refused", ("PUT", {"If-Match": "{{etag:e1}}", "Content-Type": ICS}, ev1), cal + ev + ".ics", [412]),
        S("time_range_query_finds_the_series", cal_query("20261229T000000Z", "20270110T000000Z"), cal, [207]),
        S("multiget_with_calendar_data", multiget("cal", [cal + ev + ".ics"], "<CAL:calendar-data/>"), cal, [207]),
        S("incremental_sync_lists_the_new_event", sync("{{sync:s0}}"), cal, [207], cap={"s1": "sync"}),
        S("event_with_guests_is_stored_and_nothing_is_scheduled", ("PUT", {"If-None-Match": "*", "Content-Type": ICS}, invited), cal + inv + ".ics", [201]),
        S("all_day_event", ("PUT", {"If-None-Match": "*", "Content-Type": ICS}, allday), cal + "dev-transcript-allday-1.ics", [201]),
        S("delete_with_if_match", ("DELETE", {"If-Match": "{{etag:e2}}"}, ""), cal + ev + ".ics", [204]),
        S("delete_guest_event", "DELETE", cal + inv + ".ics", [204]),
        S("delete_all_day_event", "DELETE", cal + "dev-transcript-allday-1.ics", [204]),
        S("incremental_sync_after_deletes_has_tombstones", sync("{{sync:s1}}"), cal, [207]),
        S("old_sync_token_of_another_server_is_refused", sync("https://other.example.test/sync/1"), cal, [403, 400]),
    ])
    out["apple-reminders-ios"] = ("ios", [
        S("principal", propfind("<D:current-user-principal/><CAL:calendar-home-set/>"), f"/dav/principals/{u}/", [207]),
        S("task_list_is_a_vtodo_collection", propfind("<D:resourcetype/><D:displayname/><CAL:supported-calendar-component-set/>", "1"), f"/dav/calendars/{u}/", [207]),
        S("first_sync", sync(), tasks, [207], cap={"t0": "sync"}),
        S("create_reminder_with_due_date", ("PUT", {"If-None-Match": "*", "Content-Type": ICS}, todo), tasks + "dev-transcript-todo-1.ics", [201], cap={"d1": "etag"}),
        S("complete_it", ("PUT", {"If-Match": "{{etag:d1}}", "Content-Type": ICS}, todo_done), tasks + "dev-transcript-todo-1.ics", [204]),
        S("sync_shows_the_change", sync("{{sync:t0}}"), tasks, [207]),
        S("multiget_the_reminder", multiget("cal", [tasks + "dev-transcript-todo-1.ics"], "<CAL:calendar-data/>"), tasks, [207]),
        S("delete_reminder", "DELETE", tasks + "dev-transcript-todo-1.ics", [204]),
    ])
    out["apple-contacts"] = ("macos", [
        S("unauthenticated_propfind_gets_401", propfind("<D:current-user-principal/>"), "/dav/", [401], auth=False),
        S("well_known_carddav", ("PROPFIND", {"Depth": "0"}, ""), "/.well-known/carddav", [301], auth=False),
        S("addressbook_home", propfind("<C:addressbook-home-set/><D:current-user-principal/>"), f"/dav/principals/{u}/", [207]),
        S("books_listed", propfind("<D:resourcetype/><D:displayname/><CS:getctag/><D:sync-token/>", "1"), f"/dav/addressbooks/{u}/", [207]),
        S("first_sync", sync(), book, [207], cap={"c0": "sync"}),
        S("create_card_3_0", ("PUT", {"If-None-Match": "*", "Content-Type": VCF}, card), book + "dev-transcript-card-1.vcf", [201], cap={"k1": "etag"}),
        S("edit_number_keeps_the_uid", ("PUT", {"If-Match": "{{etag:k1}}", "Content-Type": VCF}, card2), book + "dev-transcript-card-1.vcf", [204]),
        S("multiget_asks_for_3_0", ("REPORT", {"Depth": "1", "Content-Type": XML},
          f'<?xml version="1.0" encoding="UTF-8"?><C:addressbook-multiget {NS}><D:prop><D:getetag/><C:address-data content-type="text/vcard" version="3.0"/></D:prop>'
          f"<D:href>{book}dev-transcript-card-1.vcf</D:href></C:addressbook-multiget>"), book, [207]),
        S("incremental_sync", sync("{{sync:c0}}"), book, [207]),
        S("delete_card", "DELETE", book + "dev-transcript-card-1.vcf", [204]),
    ])
    out["davx5-android"] = ("davx5", [
        S("options", "OPTIONS", "/dav/", [200], auth=False),
        S("principal_at_the_root", propfind("<D:current-user-principal/>"), "/dav/", [207]),
        S("homes_and_report_set", propfind("<CAL:calendar-home-set/><C:addressbook-home-set/><D:supported-report-set/>"), f"/dav/principals/{u}/", [207]),
        S("calendar_collections", propfind("<D:resourcetype/><D:displayname/><A:calendar-color/><CAL:supported-calendar-component-set/><D:current-user-privilege-set/><CS:getctag/><D:sync-token/>", "1"), f"/dav/calendars/{u}/", [207]),
        S("book_collections", propfind("<D:resourcetype/><D:displayname/><D:current-user-privilege-set/><CS:getctag/><D:sync-token/>", "1"), f"/dav/addressbooks/{u}/", [207]),
        S("first_sync_of_the_calendar", sync("", "<D:getetag/>"), cal, [207], cap={"a0": "sync"}),
        S("upload_event", ("PUT", {"If-None-Match": "*", "Content-Type": ICS}, ev1), cal + ev + ".ics", [201], cap={"a1": "etag"}),
        S("upload_4_0_card", ("PUT", {"If-None-Match": "*", "Content-Type": VCF}, vcf("dev-transcript-card-4", "Test Two", "+1 555 0102", "4.0")), book + "dev-transcript-card-4.vcf", [201]),
        S("sync_with_the_token_it_was_given", sync("{{sync:a0}}"), cal, [207]),
        S("remote_delete", ("DELETE", {"If-Match": "{{etag:a1}}"}, ""), cal + ev + ".ics", [204]),
        S("delete_4_0_card", "DELETE", book + "dev-transcript-card-4.vcf", [204]),
    ])
    out["thunderbird"] = ("thunderbird", [
        S("propfind_calendar_home", propfind("<D:resourcetype/><D:displayname/><CS:getctag/>", "1"), f"/dav/calendars/{u}/", [207]),
        S("create_event_with_an_at_sign_in_the_uid", ("PUT", {"If-None-Match": "*", "Content-Type": ICS},
          ics(tb, "DTSTART;TZID=Europe/Paris:20261230T140000\r\nDTEND;TZID=Europe/Paris:20261230T150000\r\nSUMMARY:Invented thunderbird\r\n")), tb_href, [201]),
        S("multiget_with_the_encoded_href", multiget("cal", [tb_href], "<CAL:calendar-data/>"), cal, [207]),
        S("object_with_two_uids_is_refused_and_says_why", ("PUT", {"If-None-Match": "*", "Content-Type": ICS},
          ics("dev-transcript-a", "DTSTART:20270201T100000Z\r\n").replace("END:VCALENDAR\r\n", "") +
          "BEGIN:VEVENT\r\nUID:dev-transcript-b\r\nDTSTAMP:20261201T000000Z\r\nDTSTART:20270202T100000Z\r\nEND:VEVENT\r\nEND:VCALENDAR\r\n"),
          cal + "dev-transcript-two.ics", [403, 409, 400, 415, 422]),
        S("delete", "DELETE", tb_href, [204]),
    ])
    return out


NORM_DATES = [
    (re.compile(r"[A-Z][a-z]{2}, \d{2} [A-Z][a-z]{2} \d{4} \d{2}:\d{2}:\d{2} GMT"), "{{date}}"),
    (re.compile(r"\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}(\.\d+)?Z"), "{{iso}}"),
    (re.compile(r"(?<=<A:calendar-order>)\d+"), "{{n}}"),
]


class Norm:
    """Numbered placeholders for what differs between runs: first ETag seen = etag:1, and so on."""

    def __init__(self):
        self.seen = {}

    def sub(self, kind, value):
        key = (kind, value)
        if key not in self.seen:
            self.seen[key] = len([k for k in self.seen if k[0] == kind]) + 1
        return "{{%s:%d}}" % (kind, self.seen[key])

    def text(self, s):
        s = re.sub(r'(?<=[">])((?:W/)?"[0-9a-f]{12,}")(?=[<"\s]|$)', lambda m: self.sub("etag", m.group(1)), s)
        s = re.sub(r"(?<=<D:sync-token>)([^<]+)(?=</D:sync-token>)", lambda m: self.sub("sync", m.group(1)), s)
        s = re.sub(r"(?<=<CS:getctag>)([^<]+)(?=</CS:getctag>)", lambda m: self.sub("ctag", m.group(1)), s)
        for rx, rep in NORM_DATES:
            s = rx.sub(rep, s)
        return s


def run_scenario(host, port, user, token, ua, steps):
    auth = "Basic " + base64.b64encode(f"{user}:{token}".encode()).decode()
    caps, n = {}, Norm()
    transcript = []
    for st in steps:
        sub = lambda s: re.sub(r"\{\{(etag|sync):(\w+)\}\}", lambda m: caps.get(m.group(2), m.group(0)), s)
        headers = {k: sub(v) for k, v in st["headers"].items()}
        headers["User-Agent"] = ua
        if st["auth"]:
            headers["Authorization"] = auth
        body = sub(st["body"]).encode()
        c = http.client.HTTPConnection(host, port, timeout=20)
        c.request(st["method"], st["path"], body=body or None, headers=headers)
        r = c.getresponse()
        data = r.read().decode("utf-8", "replace")
        rh = {k.lower(): v for k, v in r.getheaders()}
        if r.status not in st["ok"]:
            raise SystemExit(f"FAIL {st['name']}: HTTP {r.status}, expected one of {st['ok']}\n{data[:400]}")
        for name, kind in st["cap"].items():
            if kind == "etag":
                caps[name] = rh.get("etag", "")
            else:
                m = re.search(r"<D:sync-token>([^<]+)</D:sync-token>", data)
                caps[name] = m.group(1) if m else ""
        shown = {}
        for k in ("etag", "location", "dav", "allow", "content-type", "www-authenticate"):
            if k in rh:
                shown[k] = n.text(rh[k]) if k == "etag" else rh[k]
        rq_headers = {k: n.text(v) if "{{" not in v else v for k, v in st["headers"].items()}
        transcript.append({
            "name": st["name"],
            "request": {"method": st["method"], "path": st["path"], "auth": st["auth"], "headers": rq_headers,
                        **({"body": st["body"]} if st["body"] else {})},
            "response": {"status": r.status, "headers": shown, **({"body": n.text(data)} if data else {})},
        })
    return transcript


def main():
    args = sys.argv[1:]
    if len(args) != 2 or args[0] not in ("--record", "--check"):
        raise SystemExit(__doc__)
    mode, outdir = args
    base = urllib.parse.urlparse(os.environ.get("PIM_DAV_URL", ""))
    user = os.environ.get("PIM_USER", "")
    token = open(os.environ["PIM_TOKEN_FILE"]).read().strip() if os.environ.get("PIM_TOKEN_FILE") else os.environ.get("PIM_TOKEN", "")
    if not (base.hostname and user and token):
        raise SystemExit("set PIM_DAV_URL, PIM_USER and PIM_TOKEN_FILE (a throwaway instance, invented data only)")
    bad = 0
    os.makedirs(outdir, exist_ok=True)
    for name, (ua, steps) in scenarios(user).items():
        t = run_scenario(base.hostname, base.port or 80, user, token, UA[ua], steps)
        doc = {"scenario": name, "client_family": UA[ua], "reconstructed": True, "world": "provisioned person with default calendar, tasks and contacts, empty",
               "steps": t}
        path = os.path.join(outdir, name + ".transcript.json")
        text = json.dumps(doc, indent=1, ensure_ascii=False) + "\n"
        if mode == "--record":
            open(path, "w").write(text)
            print(f"recorded {path}: {len(t)} steps")
        else:
            want = open(path).read()
            if want != text:
                bad += 1
                old, new = json.loads(want)["steps"], doc["steps"]
                for a, b in zip(old, new):
                    if a != b:
                        print(f"DIFF {name} / {a['name']}:\n  recorded: {json.dumps(a['response'])[:300]}\n  now:      {json.dumps(b['response'])[:300]}")
                        break
                else:
                    print(f"DIFF {name}: step count {len(old)} -> {len(new)}")
            else:
                print(f"ok {name}: {len(t)} steps identical")
    sys.exit(1 if bad else 0)


if __name__ == "__main__":
    main()

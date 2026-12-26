# SPDX-License-Identifier: MPL-2.0
"""Provisioning of the throwaway Stalwart used by the JMAP conformance run (stdlib only). Stalwart's management API is JMAP
itself (`urn:stalwart:jmap`, objects `x:Domain`, `x:Account`, `x:SystemSettings`). Invented data only.
  provision.py admin <base> <admin pw> <owner pw>   create the domain, the system settings and one account
  provision.py key   <base> <owner pw>              wait for the account's JMAP session, then print a new API key for it
The account is read through a bearer API key (`Authorization: Bearer API_...`): Stalwart refuses the account password as a
bearer token (that is how real clients reach it)."""
import base64
import json
import sys
import time
import urllib.request

USING = ["urn:ietf:params:jmap:core", "urn:stalwart:jmap"]


def call(base, user, pw, calls, timeout=20):
    req = urllib.request.Request(base + "/jmap/", json.dumps({"using": USING, "methodCalls": calls}).encode(),
                                 {"Content-Type": "application/json",
                                  "Authorization": "Basic " + base64.b64encode(f"{user}:{pw}".encode()).decode()})
    with urllib.request.urlopen(req, timeout=timeout) as r:
        return json.load(r)["methodResponses"]


def retry(fn, what, seconds=90):
    end = time.time() + seconds
    while True:
        try:
            return fn()
        except Exception as e:  # noqa: BLE001
            if time.time() > end:
                raise SystemExit(f"{what}: {e}")
            time.sleep(1)


def main(argv):
    mode, base = argv[1], argv[2]
    if mode == "admin":
        admin, owner = argv[3], argv[4]
        r = retry(lambda: call(base, "admin", admin, [["x:Domain/set", {"create": {"d": {"name": "example.test"}}}, "a"]]), "management API")
        dom = r[0][1]["created"]["d"]["id"]
        r = call(base, "admin", admin, [
            ["x:SystemSettings/set", {"update": {"singleton": {"defaultHostname": "mail.example.test", "defaultDomainId": dom}}}, "s"],
            ["x:Account/set", {"create": {"u": {"@type": "User", "name": "owner", "domainId": dom, "roles": {"@type": "User"},
                                                "credentials": {"0": {"@type": "Password", "secret": owner}}}}}, "u"]])
        for _n, a, _c in r:
            if a.get("notCreated") or a.get("notUpdated"):
                raise SystemExit(f"provisioning refused: {a}")
    elif mode == "key":
        pw = argv[3]
        def ok():
            req = urllib.request.Request(base + "/jmap/session", headers={
                "Authorization": "Basic " + base64.b64encode(f"owner@example.test:{pw}".encode()).decode()})
            with urllib.request.urlopen(req, timeout=5) as r:
                assert json.load(r)["username"]
        retry(ok, "JMAP session")
        r = call(base, "owner@example.test", pw, [["x:ApiKey/set", {"create": {"k": {
            "description": "jmap conformance run", "permissions": {"@type": "Inherit"}, "allowedIps": {}}}}, "k"]])
        print(r[0][1]["created"]["k"]["secret"])
    else:
        raise SystemExit("usage")


main(sys.argv)

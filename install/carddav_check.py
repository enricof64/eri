# SPDX-License-Identifier: MPL-2.0
"""CardDAV round-trip through ERI's own code, against a real server.

    PYTHONPATH=packages python install/carddav_check.py URL USER PASSWORD [--vdirsyncer]

Used by CI against Radicale (workflow `providers.yml`) and by a person from the
terminal against their own server. Synthetic data only; the password is never printed.

What it proves, in order (SPEC §784.3):
  1. an address book can be created (MKCOL) when the server lacks one;
  2. RFC 6764 discovery (`brain_core.dav`) finds it from the bare server address;
  3. vCard 3.0 and 4.0 go in (PUT) and come back (REPORT);
  4. the outbound guard refuses a private address in `enforce` mode and lets it through
     once the network is allowed;
  5. the per-person sync plan (`brain_core.contacts_sync`) points at that address book;
  6. with --vdirsyncer: the real `vdirsyncer`, configured by `vdirsyncer/syncer.py`,
     copies the vCards into a second address book (standing in for Monica);
  7. nothing logged along the way contains the password.
Exit 1 on the first failure.
"""
import importlib.util
import io
import logging
import os
import shutil
import subprocess
import sys
import tempfile
from pathlib import Path
from urllib.parse import urlsplit

import httpx

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "packages"))
from brain_core import contacts_sync, dav, netguard  # noqa: E402

MKCOL = ('<?xml version="1.0" encoding="utf-8"?><mkcol xmlns="DAV:" xmlns:C="urn:ietf:params:xml:ns:carddav">'
         "<set><prop><resourcetype><collection/><C:addressbook/></resourcetype>"
         "<displayname>{name}</displayname></prop></set></mkcol>")
VCARDS = {"v3": "BEGIN:VCARD\r\nVERSION:3.0\r\nUID:eri-check-3\r\nFN:Ada Check\r\nN:Check;Ada;;;\r\n"
                "TEL:+330100000001\r\nEND:VCARD\r\n",
          "v4": "BEGIN:VCARD\r\nVERSION:4.0\r\nUID:eri-check-4\r\nFN:Bob Check\r\nN:Check;Bob;;;\r\n"
                "EMAIL:bob@example.com\r\nEND:VCARD\r\n"}


def fail(msg):
    print(f"FAIL {msg}", file=sys.stderr)
    sys.exit(1)


def main():
    global PASSWORD
    args = [a for a in sys.argv[1:] if not a.startswith("--")]
    if len(args) != 3:
        fail("usage: carddav_check.py URL USER PASSWORD [--vdirsyncer]")
    base, user, PASSWORD = args[0].rstrip("/"), args[1], args[2]
    log = io.StringIO()
    handler = logging.StreamHandler(log)
    logging.getLogger().addHandler(handler)
    logging.getLogger().setLevel(logging.DEBUG)
    os.environ["OUTBOUND_GUARD_MODE"] = "off"
    c = httpx.Client(auth=(user, PASSWORD), timeout=20)

    # 1. two address books: the one under test and a second one (stand-in for Monica)
    try:
        found = dav.discover("carddav", base, user, PASSWORD)
    except dav.DavError as e:
        found = None
        first = str(e)
    home = found.home if found else None
    if home is None:
        # a bare server with no address book yet: create `contacts` next to the principal
        pf = c.request("PROPFIND", base + "/", headers={"Depth": "0"})
        if pf.status_code != 207:
            fail(f"cannot reach the server (HTTP {pf.status_code}); discovery said: {first}")
        home = f"{base}/{user}/"
    for name in ("contacts", "mirror"):
        r = c.request("MKCOL", f"{home}{name}/", content=MKCOL.format(name=name),
                      headers={"Content-Type": "application/xml"})
        if r.status_code not in (201, 405):
            fail(f"MKCOL {name}: HTTP {r.status_code}")
    dav.forget()

    # 2. discovery from the bare address
    found = dav.discover("carddav", base, user, PASSWORD)
    names = {u.rstrip("/").rsplit("/", 1)[-1] for u, _n in found.collections}
    if not {"contacts", "mirror"} <= names:
        fail(f"discovery found address books {sorted(names)}, expected contacts and mirror")
    book, _ = dav.pick_collection(found, "contacts")
    mirror, _ = dav.pick_collection(found, "mirror")
    print(f"ok discovery ({found.via}): {len(found.collections)} address books")
    cal = dav.discover("caldav", base, user, PASSWORD)       # the CalDAV leak of SPEC §784.1
    if urlsplit(cal.home).path.count("/") < 2 or "remote.php" in cal.home:
        fail("CalDAV discovery returned a guessed Nextcloud path")
    print(f"ok CalDAV discovery finds the calendar home without guessing ({cal.via})")
    feats = dav.nextcloud_features(cal.home)                  # SPEC §988: a plain server is not Nextcloud
    if feats != {"sharing": False, "attribution": False}:
        fail(f"a plain CalDAV server was taken for Nextcloud: {feats}")
    print("ok task sharing and who-changed-it are declared OFF for this server (capability flags)")

    # 3. vCards in and out
    for k, card in VCARDS.items():
        r = c.put(f"{book}{k}.vcf", content=card, headers={"Content-Type": "text/vcard"})
        if r.status_code not in (201, 204):
            fail(f"PUT vCard {k}: HTTP {r.status_code}")
    rep = ('<c:addressbook-query xmlns:d="DAV:" xmlns:c="urn:ietf:params:xml:ns:carddav"><d:prop>'
           "<d:getetag/><c:address-data/></d:prop></c:addressbook-query>")
    r = c.request("REPORT", book, content=rep, headers={"Depth": "1"})
    if r.status_code != 207 or "Ada Check" not in r.text or "Bob Check" not in r.text:
        fail(f"REPORT did not return both vCards (HTTP {r.status_code})")
    print("ok vCard 3.0 and 4.0 round-trip")

    # 4. the guard
    sp = urlsplit(base)
    host = sp.hostname
    try:
        import ipaddress
        private = not ipaddress.ip_address(host).is_global
    except ValueError:
        private = True
    if private:
        os.environ["OUTBOUND_GUARD_MODE"] = "enforce"
        os.environ.pop("OUTBOUND_ALLOWED_NETWORKS", None)
        os.environ.pop("OUTBOUND_ALLOWED_HOSTS", None)
        os.environ.pop("MCP_ALLOWED_NETWORKS", None)
        os.environ.pop("MCP_ALLOWED_HOSTS", None)
        netguard._OK.clear()
        try:
            dav.discover("carddav", base, user, PASSWORD)
            fail("the guard let a private address through in enforce mode")
        except dav.DavError as e:
            if e.code != "refused_address":
                fail(f"expected refused_address, got {e.code}")
        os.environ["OUTBOUND_ALLOWED_HOSTS"] = host
        netguard._OK.clear()
        dav.discover("carddav", base, user, PASSWORD)
        print("ok guard: refused in enforce mode, allowed once the host is allowed")
    os.environ["OUTBOUND_GUARD_MODE"] = "off"

    # 5. the sync plan
    dav.forget()
    plan = contacts_sync.build_plan(
        {user: {"url": base, "user": user, "password": PASSWORD, "addressbook": "contacts"}},
        {user: {"token": "stub-token", "dav_email": f"{user}@example.com", "url": "http://monica.invalid"}})
    if len(plan["pairs"]) != 1 or plan["pairs"][0]["a"]["url"] != book:
        fail(f"sync plan wrong: {plan['skipped'] or plan['pairs']}")
    print("ok sync plan points at the address book")

    # 6. the real vdirsyncer, through syncer.py
    if "--vdirsyncer" in sys.argv:
        if not shutil.which("vdirsyncer"):
            fail("vdirsyncer is not installed")
        spec = importlib.util.spec_from_file_location("syncer", ROOT / "vdirsyncer" / "syncer.py")
        syncer = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(syncer)
        pair = plan["pairs"][0]
        pair["b"] = {"url": mirror, "username": user, "password": PASSWORD}
        with tempfile.TemporaryDirectory() as d:
            syncer.CONFIG_PATH = f"{d}/config"
            cfg = syncer.render([pair], status_path=f"{d}/status/")
            fd = os.open(syncer.CONFIG_PATH, os.O_WRONLY | os.O_CREAT, 0o600)
            with os.fdopen(fd, "w") as f:
                f.write(cfg)
            env = {**os.environ, "VDIRSYNCER_CONFIG": syncer.CONFIG_PATH}
            for cmd, inp in (("discover", b"y\n" * 20), ("sync", b"")):
                r = subprocess.run(["vdirsyncer", cmd, pair["name"]], input=inp, capture_output=True,
                                   env=env, timeout=300)
                if r.returncode != 0:
                    fail(f"vdirsyncer {cmd} exit {r.returncode}: "
                         f"{syncer.scrub(r.stderr.decode('utf-8', 'replace'), syncer.secrets_of([pair]))}")
        rep2 = c.request("REPORT", mirror, content=rep, headers={"Depth": "1"})
        if "Ada Check" not in rep2.text or "Bob Check" not in rep2.text:
            fail("vdirsyncer did not copy the vCards into the second address book")
        print("ok vdirsyncer copied both vCards (configured by syncer.py)")

    # cleanup of what this run wrote
    for k in VCARDS:
        c.delete(f"{book}{k}.vcf")
        c.delete(f"{mirror}{k}.vcf")

    # 7. hygiene
    for secret in (PASSWORD,):
        if secret in log.getvalue():
            fail("the password appears in the log")
    print("ok no password in the log")


if __name__ == "__main__":
    main()

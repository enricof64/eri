# SPDX-License-Identifier: AGPL-3.0-only
"""Pair a device with the browser agent (SPEC §232). A HOST command, not an HTTP route:

    docker exec -it <browser-agent> python -m browser_agent.pairing start --owner enrico
        prints the payload to show to the device (a QR if `qrencode` is on the host:
        `... start --owner enrico | tail -1 | qrencode -t ANSIUTF8`)
    docker exec -i <browser-agent> python -m browser_agent.pairing finish < reply.json
        the device's reply (text or QR it shows), pasted by the owner
    ... list | revoke KID | pubkey

brain-assist is not on this path: a compromised relay cannot draw its own QR, nor
substitute the device key (the reply is MAC'd under a 32-byte secret only the owner's
screen showed). The secret is valid 5 minutes and single use. No short-code
comparison fallback exists (about 20 bits: brute-forceable by a malicious relay).
"""
from __future__ import annotations

import argparse
import json
import sys

from . import credcrypto as cc


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(prog="browser_agent.pairing")
    sub = ap.add_subparsers(dest="cmd", required=True)
    st = sub.add_parser("start")
    st.add_argument("--owner", required=True)
    sub.add_parser("finish")
    sub.add_parser("list")
    rv = sub.add_parser("revoke")
    rv.add_argument("kid")
    sub.add_parser("pubkey")
    a = ap.parse_args(argv)
    d = cc.cred_dir()
    try:
        if a.cmd == "start":
            if not a.owner.strip() or len(a.owner) > 64:
                raise cc.CredError("owner")
            print("Show this to the device within 5 minutes (one line of JSON, or a QR of it):", file=sys.stderr)
            print(json.dumps(cc.pair_start(d, a.owner.strip()), separators=(",", ":")))
        elif a.cmd == "finish":
            out = cc.pair_finish(d, json.loads(sys.stdin.read()))
            print(json.dumps(out))
        elif a.cmd == "list":
            db = cc._load_json(d + "/pairings.json")
            for kid, e in sorted(db.items()):
                print(kid, e.get("owner"), e.get("label"), e.get("created"))
        elif a.cmd == "revoke":
            print("revoked" if cc.revoke(d, a.kid) else "unknown")
        elif a.cmd == "pubkey":
            pub = cc.identity_public(cc.load_identity(d))
            print(json.dumps({"agent_pub": cc.b64e(pub), "agent_kid": cc.kid_of(pub)}))
    except (cc.CredError, ValueError) as e:
        print(f"refused: {getattr(e, 'code', 'invalid input')}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

# SPDX-License-Identifier: MPL-2.0
"""A plan write the way the screens do it: `prepare` for the current `rev`, then `write` (the route refuses a write without it)."""
P = "/app/view/v1"


def pw(c, operation, args, headers=None, via="screen", proof=None, prepare=True):
    h = dict(headers or {})
    rev = ""
    if prepare:
        p = c.post(P + "/native/plan/prepare", json={"operation": operation, "args": args}, headers=h)
        rev = p.json().get("rev", "") if p.status_code == 200 else "unprepared"
    if proof:
        h["X-Finance-Card-Proof"] = proof
    return c.post(P + "/native/plan/write", json={"operation": operation, "args": {**args, "rev": rev}, "via": via}, headers=h)

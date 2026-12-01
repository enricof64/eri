# SPDX-License-Identifier: AGPL-3.0-only
"""ERI's browser (SPEC §157): a headless Chromium driven by brain-assist.

- `app.py`        the HTTP API brain-assist calls (bearer token, one client)
- `sessions.py`   Playwright: one isolated browser context per session and owner
- `snapshot.py`   the compact page reading (numbered elements + text)
- `proxy.py`      the egress proxy every browser request goes through
- `netpolicy.py`  which addresses the proxy may connect to (public only)
- `profiles.py`   saved logins: cookies per owner and site, encrypted at rest
- `downloads.py`  what a download may be (type from the bytes, size cap)

What a click MEANS (free, or a phone approval) is decided by brain-assist
(`assist/browser/policy.py`), never here: this service executes, it does not
judge. It only checks that what is executed is what was decided (the
element's fingerprint, `expect`).
"""

# SPDX-License-Identifier: AGPL-3.0-only
"""ERI's browser (SPEC §157): act on web sites through a sandboxed headless
Chromium (the `browser-agent` service).

- `client.py`  the service's HTTP API
- `policy.py`  which steps ask the owner's approval (pure, tested case by case)
- `state.py`   which browser session a conversation drives, its budget and rules
- `tools.py`   the `browser_*` tools (agents only) and the approval executor
- `routes.py`  live view: watch, take over, save a login
- `texts.py`   strings a person reads
"""

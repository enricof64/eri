# SPDX-License-Identifier: AGPL-3.0-only
"""Shared test setup for tests/ (shared/, mcp servers).

The install owner has no hard-coded default any more (BRAIN_DEFAULT_USER,
neutral fallback "owner"): these tests are written for the fixture user
`alice`, so they pin it before any module reads it at import.
"""
import os

os.environ.setdefault("BRAIN_DEFAULT_USER", "alice")
# The host configuration file (scripts/_secrets.py, SB_HOST_ENV) may exist on the
# machine running the tests; it must never leak its values into a test, and this
# runs at collection time, before any test module imports a script.
os.environ["SB_HOST_ENV"] = os.path.join(os.path.dirname(__file__), "no-such-host.env")

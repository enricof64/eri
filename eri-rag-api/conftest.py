# SPDX-License-Identifier: AGPL-3.0-only
"""The suites here test search, isolation and paging, not the bearer middleware (which has its own tests in
tests/ and mem0-api/tests/). Since SPEC §788 the default of REST_AUTH_MODE is `enforce`; these tests keep
calling the API without a token, so they ask for the mode they were written for."""
import os

os.environ.setdefault("REST_AUTH_MODE", "log")

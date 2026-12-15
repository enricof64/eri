# SPDX-License-Identifier: MPL-2.0
"""The suites here test search, isolation and paging, not the bearer middleware (which has its own tests in
tests/ and eri-brain-api/tests/). Since SPEC §788 the default of REST_AUTH_MODE is `enforce`; these tests keep
calling the API without a token, so they ask for the mode they were written for."""
import os

os.environ.setdefault("REST_AUTH_MODE", "log")

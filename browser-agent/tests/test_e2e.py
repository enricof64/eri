# SPDX-License-Identifier: AGPL-3.0-only
"""The real headless browser against the local fixture site (SPEC §157.9).

Skipped when Playwright or its Chromium is not installed here; CI runs the
same scenario inside the built image (`python -m browser_agent.selftest`)."""
import asyncio

import pytest

pw = pytest.importorskip("playwright.async_api")


def _chromium_ok() -> bool:
    async def probe():
        async with pw.async_playwright() as p:
            b = await p.chromium.launch()
            await b.close()
    try:
        asyncio.run(probe())
        return True
    except Exception:  # noqa: BLE001
        return False


@pytest.mark.skipif(not _chromium_ok(), reason="Chromium for Playwright not installed (run in the image)")
def test_selftest_end_to_end():
    from browser_agent import selftest
    assert asyncio.run(selftest.run()) == 0

# SPDX-License-Identifier: AGPL-3.0-only
"""The hostile-page suite with a mock model against the real Chromium (SPEC §223).

Skipped where Playwright's Chromium is missing; CI runs the same suite inside
the built image (selftest -> `grounding_eval.run`, .github/scripts/image-smoke.sh)."""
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
def test_hostile_pages_with_a_mock_model():
    from browser_agent import grounding_eval
    assert asyncio.run(grounding_eval.run()) == 0

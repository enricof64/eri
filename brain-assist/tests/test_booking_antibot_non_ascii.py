# SPDX-License-Identifier: MPL-2.0
"""A forged challenge with non-ASCII characters is refused as "forged", never an exception (public endpoint)."""
import pytest

from assist.booking import antibot


@pytest.fixture(autouse=True)
def _env(tmp_path, monkeypatch):
    monkeypatch.setenv("BOOKING_STORE", str(tmp_path / "booking.sqlite"))
    antibot.reset()


@pytest.mark.parametrize("mac", ["caf\u00e9", "\ud800", "\u202e\u0000"])
def test_non_ascii_mac_is_forged_not_a_type_error(mac):
    assert antibot.verify(f"c1.1.2.3.4.{mac}", 0, "erin/intro") == "forged"

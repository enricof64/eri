# SPDX-License-Identifier: AGPL-3.0-only
"""WhatsApp media gate: media only after text, per-number rate limit (SPEC §844.3)."""
from assist.channels import wa_media as ch


# MediaGate ----------------------------------------------------------------

def test_media_gate_requires_text_first_and_rate_limits():
    now = [1000.0]
    g = ch.MediaGate(per_hour=2, per_day=3, bytes_per_day=100, now=lambda: now[0])
    assert g.check("+15550100", 10) == "media_unrequested"
    g.note_text("+15550100")
    assert g.check("+15550100", 10) is None and g.check("+15550100", 10) is None
    assert g.check("+15550100", 10) == "media_rate_limited"                 # 2 per hour
    assert g.check("+15550101", 10) == "media_unrequested"                  # another number: its own state
    now[0] += 3601
    g.note_text("+15550100")
    assert g.check("+15550100", 10) is None                                 # hour passed
    assert g.check("+15550100", 10) == "media_rate_limited"                 # 3 per day
    now[0] += 86400 * 2
    assert g.check("+15550100", 10) == "media_unrequested"                  # the text window (24h) expired


def test_media_gate_byte_budget_and_trusted_and_bounds():
    g = ch.MediaGate(per_hour=10, per_day=10, bytes_per_day=100, now=lambda: 5.0)
    g.note_text("a")
    assert g.check("a", 90) is None and g.check("a", 20) == "media_rate_limited"
    assert g.check("trusted-one", 10, trust="trusted") is None              # no "asked for" rule for a contact
    small = ch.MediaGate(max_senders=3, now=lambda: 1.0)
    for i in range(10):
        small.note_text(f"s{i}")
    assert len(small._text) == 3                                            # bounded memory
    assert all("s" not in k for k in small._text)                           # numbers are held as hashes



// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.push.InMemorySeenCalls
import io.github.enricof64.eri.shared.push.PushMessage
import io.github.enricof64.eri.shared.push.UrgentCall
import io.github.enricof64.eri.shared.push.UrgentCallGate
import io.github.enricof64.eri.shared.push.UrgentCallMachine
import io.github.enricof64.eri.shared.push.UrgentCallPush
import io.github.enricof64.eri.shared.push.UrgentCallState
import io.github.enricof64.eri.shared.push.UrgentCallVerdict
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class UrgentCallTest {
    private val now = 1_800_000_000_000L
    private val id = "uc_0123456789abcdef01234567"

    private fun ring(expiresInMs: Long = 90_000L, callId: String = id, reason: String = "The pipe in the cellar burst") = PushMessage(
        type = "urgent_call", title = "Nova", body = reason,
        urgentCall = UrgentCallPush(callId, reason, (now + expiresInMs) / 1000, 0, false),
    )

    private fun verdict(m: PushMessage, decrypted: Boolean = true, on: Boolean = true, at: Long = now, seen: InMemorySeenCalls = InMemorySeenCalls()) =
        UrgentCallGate.evaluate(m, decrypted, on, at, seen)

    // ── the push ────────────────────────────────────────────────────────────

    @Test fun `a fresh decrypted push with the switch on rings`() {
        assertEquals(UrgentCallVerdict.RING, verdict(ring()))
    }

    @Test fun `a clear push never rings even for a cancel of a call it names`() {
        assertEquals(UrgentCallVerdict.NOT_ENCRYPTED, verdict(ring(), decrypted = false))
    }

    @Test fun `the persons switch off refuses the ring`() {
        assertEquals(UrgentCallVerdict.SWITCH_OFF, verdict(ring(), on = false))
    }

    @Test fun `an expired ring is dropped with the clock skew allowed`() {
        assertEquals(UrgentCallVerdict.RING, verdict(ring(expiresInMs = -4_000)))
        assertEquals(UrgentCallVerdict.EXPIRED, verdict(ring(expiresInMs = -6_000)))
    }

    @Test fun `an expiry far in the future is not from our server`() {
        assertEquals(UrgentCallVerdict.RING, verdict(ring(expiresInMs = 120_000)))
        assertEquals(UrgentCallVerdict.TOO_FAR, verdict(ring(expiresInMs = 600_000)))
    }

    @Test fun `the same call id is refused the second time`() {
        val seen = InMemorySeenCalls()
        assertEquals(UrgentCallVerdict.RING, verdict(ring(), seen = seen))
        assertEquals(UrgentCallVerdict.REPLAY, verdict(ring(), seen = seen))
        assertEquals(UrgentCallVerdict.RING, verdict(ring(callId = "uc_aaaaaaaaaaaaaaaaaaaaaaaa"), seen = seen))
    }

    @Test fun `a replay is forgotten after a day`() {
        val seen = InMemorySeenCalls()
        assertTrue(seen.claim(id, now))
        assertFalse(seen.claim(id, now + 1000))
        assertTrue(seen.claim(id, now + UrgentCall.SEEN_FOR_MS + 1))
    }

    @Test fun `the seen list is bounded`() {
        val seen = InMemorySeenCalls()
        repeat(UrgentCall.SEEN_MAX + 10) { i -> seen.claim("uc_" + i.toString(16).padStart(24, '0'), now + i) }
        // the oldest fell out
        assertTrue(seen.claim("uc_" + 0.toString(16).padStart(24, '0'), now + 1000))
    }

    @Test fun `a push without the call block or of another type is malformed`() {
        assertEquals(UrgentCallVerdict.MALFORMED, verdict(PushMessage(type = "urgent_call", title = "Nova", body = "x")))
        assertEquals(UrgentCallVerdict.MALFORMED, verdict(ring().copy(type = "system")))
    }

    @Test fun `a blank reason or no expiry is malformed`() {
        assertEquals(UrgentCallVerdict.MALFORMED, verdict(ring(reason = "")))
        val noExpiry = ring().copy(urgentCall = UrgentCallPush(id, "Boiler alarm", 0, 0, false))
        assertEquals(UrgentCallVerdict.MALFORMED, verdict(noExpiry))
    }

    @Test fun `a cancel needs only the encryption not the switch or the clock`() {
        val cancel = PushMessage(type = "urgent_call", title = "-", urgentCall = UrgentCallPush(id, cancel = true))
        assertEquals(UrgentCallVerdict.CANCEL, verdict(cancel, on = false, at = now + 10_000_000))
        assertEquals(UrgentCallVerdict.NOT_ENCRYPTED, verdict(cancel, decrypted = false))
    }

    // ── parsing ─────────────────────────────────────────────────────────────

    @Test fun `parse keeps a well formed call and cleans the reason`() {
        val json = """{"type":"urgent_call","title":"Nova","body":"x","priority_hint":"critical",
            "urgent_call":{"call_id":"$id","reason":"  Boiler\n alarm  ","expires_at":1800000090,"attempt":0}}"""
        val m = assertNotNull(PushMessage.parse(json))
        val uc = assertNotNull(m.urgentCall)
        assertEquals("Boiler alarm", uc.reason)
        assertEquals(1_800_000_090_000L, uc.expiresAtMs)
    }

    @Test fun `parse drops a block with a malformed id and bounds the attempt`() {
        val bad = """{"type":"urgent_call","title":"Nova","urgent_call":{"call_id":"../../x","reason":"r","expires_at":1}}"""
        assertNull(PushMessage.parse(bad)?.urgentCall)
        val high = """{"type":"urgent_call","title":"Nova","urgent_call":{"call_id":"$id","reason":"r","expires_at":1,"attempt":9}}"""
        assertEquals(1, PushMessage.parse(high)?.urgentCall?.attempt)
    }

    @Test fun `the reason is cut at 80 characters and stripped of control characters`() {
        assertEquals(80, UrgentCall.cleanReason("a".repeat(200)).length)
        assertEquals("a b", UrgentCall.cleanReason("a\u0007b"))
        assertTrue(UrgentCall.validId(id))
        assertFalse(UrgentCall.validId("uc_XYZ"))
    }

    // ── the state machine ───────────────────────────────────────────────────

    private fun machine() = UrgentCallMachine(id, now + 90_000)

    @Test fun `answer then the outcome is reported once`() {
        val m = machine()
        assertTrue(m.answer(now + 10_000))
        assertEquals(UrgentCallState.ANSWERED, m.state)
        assertEquals("answered", m.outcomeToReport())
        assertNull(m.outcomeToReport())
    }

    @Test fun `a decline and an expiry are final and a late answer changes nothing`() {
        val d = machine()
        assertTrue(d.decline())
        assertFalse(d.answer(now))
        assertEquals("declined", d.outcomeToReport())
        val e = machine()
        assertTrue(e.expire())
        assertFalse(e.decline())
        assertEquals("missed", e.outcomeToReport())
    }

    @Test fun `answering after the expiry makes it a miss`() {
        val m = machine()
        assertFalse(m.answer(now + 90_000 + 6_000))
        assertEquals(UrgentCallState.MISSED, m.state)
        assertEquals("missed", m.outcomeToReport())
    }

    @Test fun `a cancel reports nothing and ends the ring`() {
        val m = machine()
        assertTrue(m.cancel())
        assertTrue(m.finished)
        assertNull(m.outcomeToReport())
        assertFalse(m.answer(now))
    }

    @Test fun `nothing to report while it rings`() {
        assertNull(machine().outcomeToReport())
    }
}

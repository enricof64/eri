// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.sms.LocalSmsReadState
import io.github.enricof64.eri.messaggi.data.sms.ReadMarkStorage
import io.github.enricof64.eri.messaggi.domain.sms.LocalSmsMessage
import io.github.enricof64.eri.messaggi.domain.sms.SmsNotifyLedger
import io.github.enricof64.eri.messaggi.domain.sms.SmsNotifyPolicy
import io.github.enricof64.eri.messaggi.domain.sms.SmsNotifySource
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotEquals
import kotlin.test.assertTrue

private const val T0 = 1_700_000_000_000L

private class FakeLedger : SmsNotifyLedger {
    val entries = ArrayList<Triple<SmsNotifySource, String, Long>>()
    private fun match(s: SmsNotifySource, fp: String, ts: Long) =
        entries.filter { it.first == s && it.second == fp && kotlin.math.abs(it.third - ts) <= 120_000 }
    override fun contains(source: SmsNotifySource, fingerprint: String, timestampMillis: Long) = match(source, fingerprint, timestampMillis).isNotEmpty()
    override fun consume(source: SmsNotifySource, fingerprint: String, timestampMillis: Long): Boolean {
        val m = match(source, fingerprint, timestampMillis).minByOrNull { kotlin.math.abs(it.third - timestampMillis) } ?: return false
        entries.remove(m)
        return true
    }
    override fun record(source: SmsNotifySource, fingerprint: String, timestampMillis: Long) { entries += Triple(source, fingerprint, timestampMillis) }
}

private fun row(n: Int, body: String, ts: Long, read: Boolean = false, outgoing: Boolean = false, address: String = "+33612345678", key: String = "612345678") =
    LocalSmsMessage(id = "sms:$n", threadId = 1, address = address, key = key, body = body, timestampMillis = ts, outgoing = outgoing, read = read)

class SmsNotifyPolicyTest {
    private val names = mapOf("+33612345678" to "Alice")
    private val nameFor: (String) -> String? = { names[it] }
    private val ledger = FakeLedger()

    @Test fun titleKeysAreComparableAcrossNumberFormatsAndNameCase() {
        assertEquals(SmsNotifyPolicy.titleKey("+33 6 12 34 56 78"), SmsNotifyPolicy.titleKey("0612345678"))
        assertEquals(SmsNotifyPolicy.titleKey("Alice"), SmsNotifyPolicy.titleKey(" alice "))
        assertNotEquals(SmsNotifyPolicy.titleKey("Alice"), SmsNotifyPolicy.titleKey("Bob"))
    }

    @Test fun fingerprintIgnoresWhitespaceAndNeverContainsTheText() {
        val a = SmsNotifyPolicy.fingerprint("t:alice", "Salut  toi")
        assertEquals(a, SmsNotifyPolicy.fingerprint("t:alice", " Salut toi "))
        assertFalse(a.contains("salut", ignoreCase = true))
        assertNotEquals(a, SmsNotifyPolicy.fingerprint("t:bob", "Salut toi"))
    }

    // ── local notifier ───────────────────────────────────────────────────────────────────────

    private fun due(r: LocalSmsMessage, now: Long = T0 + 10 * 60_000, readUpTo: Long = 0, watermark: Long = 0) =
        SmsNotifyPolicy.localNeedsNotification(r, now, nameFor, { readUpTo }, watermark, ledger)

    @Test fun unreadIncomingAfterTheGraceNotifies() {
        assertTrue(due(row(1, "hi", T0)))
    }

    @Test fun insideTheGracePeriodWaitsForTheBridgePush() {
        assertFalse(due(row(1, "hi", T0), now = T0 + 30_000))
    }

    @Test fun readOutgoingBlankOrAlreadyConsideredNeverNotify() {
        assertFalse(due(row(1, "hi", T0, read = true)))
        assertFalse(due(row(1, "hi", T0, outgoing = true)))
        assertFalse(due(row(1, "  ", T0)))
        assertFalse(due(row(1, "hi", T0), readUpTo = T0))
        assertFalse(due(row(1, "hi", T0), watermark = T0))
    }

    @Test fun aBridgePushAlreadyPostedMeansNoLocalNotification() {
        ledger.record(SmsNotifySource.MATRIX, SmsNotifyPolicy.fingerprint(SmsNotifyPolicy.titleKey("Alice"), "hi"), T0 + 4_000)
        assertFalse(due(row(1, "hi", T0)))
    }

    // ── bridge push ──────────────────────────────────────────────────────────────────────────

    private fun redundant(title: String, body: String, ts: Long, local: List<LocalSmsMessage>, readUpTo: Long = 0) =
        SmsNotifyPolicy.matrixPushIsRedundant(title, body, ts, local, nameFor, { readUpTo }, ledger)

    @Test fun pushAfterALocalNotificationIsSuppressedOnceOnly() {
        ledger.record(SmsNotifySource.LOCAL, SmsNotifyPolicy.fingerprint(SmsNotifyPolicy.titleKey("Alice"), "ok"), T0)
        assertTrue(redundant("Alice", "ok", T0 + 5_000, emptyList()))
        // The same text again right after is a NEW message: its push must still notify.
        assertFalse(redundant("Alice", "ok", T0 + 20_000, emptyList()))
    }

    @Test fun backfilledPushForAMessageAlreadyReadOnThePhoneIsSuppressed() {
        assertTrue(redundant("Alice", "see you", T0 + 1_000, listOf(row(1, "see you", T0, read = true))))
        assertTrue(redundant("Alice", "see you", T0 + 1_000, listOf(row(1, "see you", T0)), readUpTo = T0)) // in-app read mark
    }

    @Test fun pushForAMessageNotYetSeenOrNotOnThePhoneStillNotifies() {
        assertFalse(redundant("Alice", "see you", T0, listOf(row(1, "see you", T0))))
        assertFalse(redundant("Alice", "see you", T0, emptyList()))
    }

    @Test fun otherContactSameTextOrOutgoingRowDoesNotSuppress() {
        assertFalse(redundant("Bob", "ok", T0, listOf(row(1, "ok", T0, read = true))))
        assertFalse(redundant("Alice", "ok", T0, listOf(row(1, "ok", T0, read = true, outgoing = true))))
    }

    @Test fun secondIdenticalMessageDoesNotBorrowTheReadStateOfTheFirst() {
        val first = row(1, "ok", T0, read = true)
        val second = row(2, "ok", T0 + 30_000, read = false)
        assertFalse(redundant("Alice", "ok", T0 + 30_000, listOf(first, second)))
    }

    // ── read marks ───────────────────────────────────────────────────────────────────────────

    private class MemStorage : ReadMarkStorage {
        var saved: Map<String, Long> = emptyMap()
        override fun load() = saved
        override fun save(marks: Map<String, Long>) { saved = marks }
    }

    @Test fun readMarksOnlyMoveForwardAndNeverStoreThePhoneNumber() {
        val storage = MemStorage()
        val state = LocalSmsReadState(storage)
        state.markRead("612345678", 100)
        state.markRead("612345678", 50)
        assertEquals(100, state.readUpTo("612345678"))
        assertFalse(storage.saved.keys.any { it.contains("612345678") })
        assertEquals(100, LocalSmsReadState(storage).readUpTo("612345678")) // survives a restart
        assertEquals(0, state.readUpTo("other"))
    }
}

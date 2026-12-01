// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.calls.CallDirection
import io.github.enricof64.eri.shared.calls.CallerIndex
import io.github.enricof64.eri.shared.calls.LoggedCall
import io.github.enricof64.eri.shared.calls.PhoneNumbers
import io.github.enricof64.eri.shared.calls.RecorderWatch
import io.github.enricof64.eri.shared.calls.RecordingName
import io.github.enricof64.eri.shared.calls.UploadLedger
import io.github.enricof64.eri.shared.model.CallerIndexEntry
import io.github.enricof64.eri.shared.model.CallerIndexResponse
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class CallsTest {
    // ── numeri ──────────────────────────────────────────────────────────────
    @Test fun e164Normalization() {
        assertEquals("+33639980001", PhoneNumbers.toE164("+33 6 39 98 00 01"))
        assertEquals("+33639980001", PhoneNumbers.toE164("06 39 98 00 01"))
        assertEquals("+33639980001", PhoneNumbers.toE164("0033639980001"))
        assertEquals("+393471234567", PhoneNumbers.toE164("00 39 347 123 4567"))
        assertEquals("+393471234567", PhoneNumbers.toE164("393471234567"))
        assertEquals("+393471234567", PhoneNumbers.toE164("+39 (347) 123-4567"))
        assertNull(PhoneNumbers.toE164(""))
        assertNull(PhoneNumbers.toE164("Sconosciuto"))
        assertNull(PhoneNumbers.toE164("3010"))
        assertNull(PhoneNumbers.toE164(null))
    }

    @Test fun matchKeyIsLastNineDigits() {
        assertEquals("639980001", PhoneNumbers.matchKey("+33 6 39 98 00 01"))
        assertEquals("639980001", PhoneNumbers.matchKey("06.39.98.00.01"))
        assertEquals("639980001", PhoneNumbers.matchKey("0033639980001"))
        assertNull(PhoneNumbers.matchKey("12345678"))
        assertTrue(PhoneNumbers.same("+33639980001", "06 39 98 00 01"))
        assertFalse(PhoneNumbers.same("+33639980001", "06 39 98 00 02"))
        assertFalse(PhoneNumbers.same("", ""))
    }

    @Test fun indexLookupByKeyWithCandidatesAndExclusion() {
        val idx = CallerIndex.from(CallerIndexResponse(entries = listOf(
            CallerIndexEntry("639980001", "+33639980001", "1", "Marie Dupont", "amica"),
            CallerIndexEntry("639980002", "+33639980002", "2", "Studio", excluded = false),
            CallerIndexEntry("639980002", "+33639980002", "3", "Paolo", excluded = true),
            CallerIndexEntry("123", null, "9", "rotto"),
        )))
        assertEquals(3, idx.size)   // la chiave malformata è scartata
        assertEquals("Marie Dupont", idx.lookup("06 39 98 00 01").single().name)
        assertEquals(listOf("2", "3"), idx.lookup("+33639980002").map { it.contactId })
        assertTrue(idx.isExcluded("0639980002"))
        assertFalse(idx.isExcluded("+33639980001"))
        assertTrue(idx.lookup("12").isEmpty())
        val back = CallerIndex.fromJson(idx.toJson())
        assertEquals(3, back.size)
        assertEquals(0, CallerIndex.fromJson("non json").size)
    }

    // ── nomi dei file ───────────────────────────────────────────────────────
    @Test fun parsesShizuCallRecorderName() {
        val r = assertNotNull(RecordingName.parse("20260912_195316.892+0200_out_+33639980001.ogg"))
        assertEquals("2026-09-12T19:53:16.892+02:00", r.timestamp)
        assertEquals(CallDirection.OUT, r.direction)
        assertEquals("+33639980001", r.number)
        assertEquals("audio/ogg", r.mime)
        // 2026-09-12T17:53:16.892Z
        assertEquals(1_789_235_596_892L, r.epochMillis)
    }

    @Test fun parsesIncomingM4aAndNegativeOffsetAndHiddenNumber() {
        val r = assertNotNull(RecordingName.parse("/sdcard/CallRecording/20260101_000000-0500_in_0639980001.M4A"))
        assertEquals("2026-01-01T00:00:00-05:00", r.timestamp)
        assertEquals(CallDirection.IN, r.direction)
        assertEquals("audio/mp4", r.mime)
        assertEquals(1_767_243_600_000L, r.epochMillis)   // 05:00Z
        val hidden = assertNotNull(RecordingName.parse("20260912_195316.892+0200_in_.ogg"))
        assertNull(hidden.number)
    }

    @Test fun rejectsOtherNames() {
        assertNull(RecordingName.parse("nota vocale.ogg"))
        assertNull(RecordingName.parse("20260912_195316.892+0200_out_+33639980001.txt"))
        assertNull(RecordingName.parse("20261312_195316+0200_out_+33639980001.ogg"))
        assertNull(RecordingName.parse("20260912_195316+0200_sideways_+336.ogg"))
        assertNull(RecordingName.parse(null))
    }

    // ── idempotenza ─────────────────────────────────────────────────────────
    @Test fun ledgerIsIdempotentAndCapped() {
        val kv = InMemoryKeyValueStorage()
        val l = UploadLedger(kv, cap = 3)
        assertTrue(l.mark("a.ogg"))
        assertFalse(l.mark("a.ogg"))
        assertTrue(l.contains("a.ogg"))
        l.mark("b.ogg"); l.mark("c.ogg"); l.mark("d.ogg")
        assertEquals(3, l.size())
        assertFalse(l.contains("a.ogg"))   // il più vecchio esce
        assertTrue(UploadLedger(kv, cap = 3).contains("d.ogg"))   // persiste
    }

    // ── registratore spento ─────────────────────────────────────────────────
    @Test fun recorderWatchWarnsOnlyAfterTwoUnrecordedAnsweredCalls() {
        val h = 3_600_000L
        val now = 100 * h
        val newest = now - 30 * h
        val missed = listOf(LoggedCall(now - 20 * h, 120, true), LoggedCall(now - 5 * h, 60, true))
        assertEquals(2, RecorderWatch.check(newest, missed, now)?.missedCalls)
        // una sola chiamata dopo l'ultima registrazione: nessun avviso
        assertNull(RecorderWatch.check(newest, missed.take(1), now))
        // perse, troppo brevi o appena finite non contano
        assertNull(RecorderWatch.check(newest, listOf(
            LoggedCall(now - 20 * h, 120, false), LoggedCall(now - 5 * h, 3, true), LoggedCall(now - 60_000, 300, true),
        ) + missed.take(1), now))
        // chiamate registrate (prima del file più recente) non contano
        assertNull(RecorderWatch.check(now - 1 * h, missed, now))
        // mai nessun file: avviso se ci sono chiamate
        assertNotNull(RecorderWatch.check(null, missed, now))
    }

    @Test fun callRoutes() {
        assertEquals(BrainRoute.Calls("abc123"), BrainRoute.parse("brain://calls/abc123"))
        assertEquals(BrainRoute.Calls(null), BrainRoute.parse("brain://chiamate"))
        val c = BrainRoute.parse("brain://caller?number=%2B33639980001") as BrainRoute.Caller
        assertEquals("+33639980001", c.number)
    }
}

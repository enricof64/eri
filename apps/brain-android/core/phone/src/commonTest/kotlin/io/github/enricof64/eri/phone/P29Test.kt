// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.AfterCallLedger
import io.github.enricof64.eri.phone.domain.BriefText
import io.github.enricof64.eri.phone.domain.CallPhase
import io.github.enricof64.eri.phone.domain.CallRing
import io.github.enricof64.eri.phone.domain.LevelCalibrator
import io.github.enricof64.eri.phone.domain.RingState
import io.github.enricof64.eri.phone.domain.TalkCalibration
import io.github.enricof64.eri.phone.domain.TalkLevels
import io.github.enricof64.eri.phone.domain.TalkMotion
import io.github.enricof64.eri.shared.model.CallerBrief
import io.github.enricof64.eri.shared.model.CallerContact
import io.github.enricof64.eri.shared.model.CallerTask
import io.github.enricof64.eri.shared.model.ContactNote
import io.github.enricof64.eri.shared.model.LastTalk
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** p2.9 (SPEC §189.32). */
class P29Test {
    @Test fun aQuietDownlinkStillShowsWhenItSpeaks() {
        // the owner's call: own mic around 0.75, the other side around 0.35 (≈ 20 dB lower)
        val cal = TalkCalibration()
        var last = TalkLevels(0f, 0f)
        repeat(32) { i ->
            val speaking = (i / 8) % 2 == 1
            last = cal.feed(TalkLevels(if (speaking) 0.2f else 0.75f, if (speaking) 0.35f else 0.1f), 0.06f)
        }
        // the last frames are the other side speaking: their bar is up, not flat
        assertTrue(last.them > 0.5f, "them=${last.them}")
    }

    @Test fun silenceStaysLowAndSpeechHasAMinimumHeight() {
        val c = LevelCalibrator()
        repeat(30) { c.feed(0.1f, 0.06f) }
        assertTrue(c.feed(0.1f, 0.06f) < 0.1f)
        assertFalse(c.speaking)
        c.feed(0.25f, 0.06f); val v = c.feed(0.25f, 0.06f)
        assertTrue(c.speaking)
        assertTrue(v >= LevelCalibrator.MIN_SPEECH)
    }

    @Test fun stylisedListenerIsNeverFlat() {
        val m = TalkMotion(seed = 3)
        val ls = (0 until 400).map { m.levels(CallPhase.ACTIVE, it * 0.05f, muted = false) }
        // near-flat (< 0.05) only between syllables, and every second shows them moving
        assertTrue(ls.count { it.them < 0.05f } < ls.size / 6, "flat frames: ${ls.count { it.them < 0.05f }}")
        assertTrue(ls.chunked(20).all { w -> w.maxOf { it.them } > 0.1f })
    }

    @Test fun theRingSaysTheState() {
        assertEquals(RingState.SEEKING, CallRing.state(CallPhase.DIALING))
        assertEquals(RingState.SEEKING, CallRing.state(CallPhase.INCOMING))
        assertEquals(RingState.LIVE, CallRing.state(CallPhase.ACTIVE))
        assertEquals(RingState.HELD, CallRing.state(CallPhase.HOLD))
        assertEquals(RingState.FAILED, CallRing.state(CallPhase.ENDED, 7))  // busy
        assertEquals(RingState.FAILED, CallRing.state(CallPhase.ENDED, 1))  // error / unreachable
        assertEquals(RingState.ENDED, CallRing.state(CallPhase.ENDED, 2))   // hung up here
        assertEquals(RingState.ENDED, CallRing.state(CallPhase.ENDED, 3))   // hung up there
        assertTrue(CallRing.breath(TalkLevels(0f, 0f)) > 0f)
        assertEquals(1f, CallRing.breath(TalkLevels(0f, 1f)))
    }

    @Test fun theAfterCallSheetIsOfferedOnce() {
        val m = AfterCallLedger.mark(emptyMap(), "+33 6 39 98 00 01", now = 10_000_000)
        assertTrue(AfterCallLedger.handled(m, "0639980001", callAtMillis = 9_000_000))
        assertTrue(AfterCallLedger.handled(m, "0639980001", callAtMillis = 10_000_000))
        assertFalse(AfterCallLedger.handled(m, "0639980001", callAtMillis = 10_000_001))   // a callback right after
        assertFalse(AfterCallLedger.handled(m, "+1 555 0100", callAtMillis = 0))
    }

    @Test fun rawBrainTextNeverReachesTheCard() {
        val raw = "[wa-analisi 2026-09] Fatti dalla cronologia WhatsApp: Ama il trekking. Estratti dalle chat e fusi il 2026-09-09, approvati."
        assertEquals("Ama il trekking.", BriefText.clean(raw))
        val old = CallerContact(name = "Anna", lastTalk = LastTalk("activity", "2026-10-06", raw),
            openTasks = listOf(CallerTask(title = "Chiamare il tecnico")), notes = listOf(ContactNote(body = raw)))
        val lines = BriefText.lines(old)
        assertEquals("2026-10-06: Ama il trekking", lines[0])
        assertEquals("Da fare: Chiamare il tecnico", lines[1])
        assertTrue(lines.none { "[" in it || "fusi" in it })
        val server = old.copy(brief = CallerBrief(lines = listOf("Sentiti un mese fa: la caldaia")))
        assertEquals(listOf("Sentiti un mese fa: la caldaia"), BriefText.lines(server))
    }
}

/** p2.9 (SPEC §189.33): the contact page's data. Invented contact, no real data. */
class ContactViewTest {
    private val wa = "vnd.android.cursor.item/vnd.com.whatsapp"
    private fun row(id: Long, mime: String, acc: String?, vararg kv: Pair<String, String>) =
        io.github.enricof64.eri.phone.domain.RawRow(id, mime, kv.toMap(), acc)

    private val rows = listOf(
        row(1, io.github.enricof64.eri.phone.domain.Mime.PHONE, "com.google", "data1" to "+1 555 0100", "data2" to "2"),
        row(2, io.github.enricof64.eri.phone.domain.Mime.PHONE, "com.whatsapp", "data1" to "+15550100", "data2" to "2"),
        row(3, io.github.enricof64.eri.phone.domain.Mime.PHONE, "com.google", "data1" to "+1 555 0199", "data2" to "0", "data3" to "Studio"),
        row(4, io.github.enricof64.eri.phone.domain.Mime.EMAIL, "com.google", "data1" to "anna@example.org", "data2" to "1"),
        row(5, io.github.enricof64.eri.phone.domain.Mime.EVENT, "com.google", "data1" to "--03-14", "data2" to "3"),
        row(6, io.github.enricof64.eri.phone.domain.Mime.ORG, "com.google", "data1" to "Example Srl", "data4" to "Architetta"),
        row(7, io.github.enricof64.eri.phone.domain.Mime.POSTAL, "com.google", "data4" to "Via Esempio 1", "data7" to "Torino"),
        row(8, io.github.enricof64.eri.phone.domain.Mime.GROUP, "com.google", "data1" to "12"),
        row(9, "$wa.profile", "com.whatsapp", "data3" to "Messaggio"),
        row(10, "$wa.voip.call", "com.whatsapp"),
        row(11, "$wa.video.call", "com.whatsapp"),
        row(12, "vnd.android.cursor.item/vnd.com.whatsapp.w4b.profile", "com.whatsapp.w4b"),
    )

    @Test fun everyFieldOnceWithItsLabel() {
        val v = io.github.enricof64.eri.phone.domain.ContactViews.from(1, "k", "Anna Example", rows,
            listOf("com.google" to "a@example.org", "com.whatsapp" to "WhatsApp"), mapOf("12" to "Famiglia"))
        assertEquals(2, v.phones.size)                       // Google + WhatsApp copy of the same number = one
        assertEquals("mobile", v.phones[0].typeKey)
        assertEquals("Studio", v.phones[1].customLabel)
        assertEquals("birthday", v.events.single().typeKey)
        assertEquals("Architetta", v.jobTitle); assertEquals("Example Srl", v.company)
        assertEquals("Via Esempio 1, Torino", v.addresses.single().value)
        assertEquals(listOf("Famiglia"), v.groups)
        assertEquals(listOf("Google · a@example.org", "WhatsApp"), v.accounts)
    }

    @Test fun linkedAppsOnlyWhereRegistered() {
        val v = io.github.enricof64.eri.phone.domain.ContactViews.from(1, "k", "Anna", rows, emptyList())
        assertEquals(listOf("com.whatsapp", "com.whatsapp.w4b"), v.linked.map { it.packageName })
        val main = v.linked[0]
        assertEquals(9L, main.messageRow); assertEquals(10L, main.voiceRow); assertEquals(11L, main.videoRow)
        val business = v.linked[1]
        assertEquals(12L, business.messageRow); assertEquals(null, business.voiceRow)
        // no WhatsApp rows → no linked apps, and no clone row either
        val none = io.github.enricof64.eri.phone.domain.ContactViews.from(1, "k", "B", rows.take(8), emptyList(), cloneAvailable = true)
        assertTrue(none.linked.isEmpty())
        // the clone only next to a main-WhatsApp registration
        val clone = io.github.enricof64.eri.phone.domain.ContactViews.from(1, "k", "Anna", rows, emptyList(), cloneAvailable = true)
        assertEquals(io.github.enricof64.eri.phone.domain.LinkedApp.CLONE, clone.linked.last().packageName)
    }
}

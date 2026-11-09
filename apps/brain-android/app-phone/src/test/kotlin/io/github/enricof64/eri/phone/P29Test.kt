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
        assertFalse(AfterCallLedger.handled(m, "0639980001", callAtMillis = 10_000_000 + AfterCallLedger.SLACK_MS + 1))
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

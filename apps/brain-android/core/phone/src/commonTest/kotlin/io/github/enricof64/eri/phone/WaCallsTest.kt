// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.phone

import io.github.enricof64.eri.phone.domain.PhoneContact
import io.github.enricof64.eri.phone.domain.RecentCall
import io.github.enricof64.eri.phone.domain.RecentKind
import io.github.enricof64.eri.phone.domain.WaCalls
import io.github.enricof64.eri.phone.domain.WaMissed
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

class WaCallsTest {
    private val wa = "com.whatsapp"
    private val now = 1_000_000_000L

    private fun inCall(name: String = "Nova", start: Long? = null, pkg: String = wa, video: Boolean = false) =
        WaCalls.InCall(pkg, name, video, start)

    @Test fun ongoingNotificationIsAnInCallSignalWithTheTimerStart() {
        val s = WaCalls.parse(wa, "call", true, "Nova", "Ongoing voice call", true, now - 30_000, false, now)
        assertEquals(WaCalls.InCall(wa, "Nova", false, now - 30_000), s)
    }

    @Test fun italianOngoingAndVideo() {
        val s = WaCalls.parse("com.whatsapp.w4b", "call", true, "Luna", "Videochiamata in corso", false, 0, false, now)
        assertEquals(WaCalls.InCall("com.whatsapp.w4b", "Luna", true, null), s)
    }

    @Test fun incomingRingIsRinging() {
        assertEquals(WaCalls.Ringing(wa, "Nova", false), WaCalls.parse(wa, "call", true, "Nova", "Incoming voice call", false, 0, true, now))
        assertEquals(WaCalls.Ringing(wa, "Luna", true), WaCalls.parse(wa, "call", true, "Luna", "Videochiamata in arrivo", false, 0, false, now))
    }

    @Test fun nameInTextWhenTheTitleIsTheApp() {
        val s = WaCalls.parse(wa, "call", true, "WhatsApp", "Nova", true, now, false, now)
        assertEquals("Nova", s?.name)
    }

    @Test fun messagesMissedCallsAndOtherAppsAreNotCalls() {
        assertNull(WaCalls.parse(wa, "msg", false, "Nova", "ongoing call tonight?", false, 0, false, now))
        assertNull(WaCalls.parse(wa, "missed_call", false, "Nova", "Missed voice call", false, 0, false, now))
        assertNull(WaCalls.parse("com.other.app", "call", true, "Nova", "Ongoing voice call", true, now, false, now))
        assertNull(WaCalls.parse(null, "call", true, "Nova", "Ongoing voice call", true, now, false, now))
    }

    @Test fun aTimerFromTheFutureOrTheFarPastIsIgnored() {
        val s = WaCalls.parse(wa, "call", true, "Nova", "Ongoing voice call", true, now + 3_600_000, false, now) as WaCalls.InCall
        assertNull(s.startedAt)
    }

    @Test fun receivedCallRingThenTimerThenEnd() {
        val t = WaCalls.Tracker()
        assertTrue(t.onSignal("k1", WaCalls.Ringing(wa, "Nova", false), now).isEmpty())
        assertTrue(t.onSignal("k2", inCall(start = now + 4_000), now + 4_000).isEmpty())
        val e = t.onRemoved("k2", now + 64_000)
        assertNotNull(e)
        assertEquals(WaMissed.Kind.RECEIVED, e.kind); assertEquals(60L, e.durationSeconds); assertEquals(now + 4_000, e.atMillis)
        val r = e.toRecentCall()
        assertEquals(RecentKind.INCOMING, r.kind); assertEquals(60L, r.durationSeconds); assertEquals("whatsapp", r.source)
        assertTrue(t.sessions.isEmpty())
    }

    @Test fun placedCallWithoutARingAndTimerThatAppearsLater() {
        val t = WaCalls.Tracker()
        t.onSignal("k", inCall(), now)
        t.onSignal("k", inCall(start = now + 10_000), now + 10_000)
        val e = t.onRemoved("k", now + 70_000)!!
        assertEquals(WaMissed.Kind.PLACED, e.kind); assertEquals(60L, e.durationSeconds); assertEquals(now + 10_000, e.atMillis)
        assertEquals(RecentKind.OUTGOING, e.toRecentCall().kind)
    }

    @Test fun placedCallNobodyAnsweredHasNoDuration() {
        val t = WaCalls.Tracker()
        t.onSignal("k", inCall(), now)
        val e = t.onRemoved("k", now + 25_000)!!
        assertEquals(WaMissed.Kind.PLACED, e.kind); assertEquals(0L, e.durationSeconds)
    }

    @Test fun aFlickerIsNotACall() {
        val t = WaCalls.Tracker()
        t.onSignal("k", inCall(), now)
        assertNull(t.onRemoved("k", now + 500))
    }

    @Test fun anOldRingDoesNotMakeItReceived() {
        val t = WaCalls.Tracker()
        t.onSignal("r", WaCalls.Ringing(wa, "Nova", false), now)
        t.onSignal("k", inCall(start = now + 300_000), now + 300_000)
        assertEquals(WaMissed.Kind.PLACED, t.onRemoved("k", now + 330_000)!!.kind)
    }

    @Test fun aRingForSomeoneElseDoesNotCount() {
        val t = WaCalls.Tracker()
        t.onSignal("r", WaCalls.Ringing(wa, "Luna", false), now)
        t.onSignal("k", inCall("Nova", start = now + 3_000), now + 3_000)
        assertEquals(WaMissed.Kind.PLACED, t.onRemoved("k", now + 33_000)!!.kind)
    }

    @Test fun repostedNotificationIsOneCallAndKeepsVideo() {
        val t = WaCalls.Tracker()
        t.onSignal("k", inCall(start = now), now)
        t.onSignal("k", inCall(start = now, video = true), now + 5_000)
        t.onSignal("k2", inCall(start = now), now + 9_000) // same call under a new notification key
        assertEquals(1, t.sessions.size)
        val e = t.onRemoved("k2", now + 20_000)!!
        assertTrue(e.video); assertEquals(20L, e.durationSeconds)
    }

    @Test fun aNewTimerFarFromTheOldOneIsANewCall() {
        val t = WaCalls.Tracker()
        t.onSignal("k", inCall(start = now), now)
        val done = t.onSignal("k", inCall(start = now + 600_000), now + 600_000)
        assertEquals(1, done.size); assertEquals(0L, done[0].atMillis - now)
        assertEquals(1, t.sessions.size)
    }

    @Test fun aStaleCallIsClosedAtItsLastSighting() {
        val t = WaCalls.Tracker()
        t.onSignal("k", inCall(start = now), now)
        val done = t.onSignal("z", WaCalls.Ringing(wa, "Luna", false), now + WaCalls.STALE_MS + 1)
        assertEquals(1, done.size); assertEquals(0L, done[0].durationSeconds)
    }

    @Test fun stateSurvivesARestartOfTheProcess() {
        val a = WaCalls.Tracker()
        a.onSignal("r", WaCalls.Ringing(wa, "Nova", false), now)
        a.onSignal("k", inCall(start = now + 2_000), now + 2_000)
        val b = WaCalls.Tracker(a.sessions, a.rings)
        assertEquals(WaMissed.Kind.RECEIVED, b.onRemoved("k", now + 12_000)!!.kind)
    }

    private fun ev(kind: WaMissed.Kind, at: Long, name: String = "Nova", dur: Long = 0) =
        WaMissed.Event("$name|$kind|$at", name, false, at, wa, kind, dur)

    @Test fun aMissedTraceInsideAnAnsweredCallIsTheSameCall() {
        val l = WaCalls.dedupe(listOf(ev(WaMissed.Kind.RECEIVED, 100_000, dur = 60), ev(WaMissed.Kind.MISSED, 101_000)))
        assertEquals(listOf(WaMissed.Kind.RECEIVED), l.map { it.kind })
    }

    @Test fun aGenuineEarlierMissedCallStaysAndSoDoesAnotherPerson() {
        val l = WaCalls.dedupe(listOf(
            ev(WaMissed.Kind.RECEIVED, 100_000, dur = 60), ev(WaMissed.Kind.MISSED, 40_000),
            ev(WaMissed.Kind.MISSED, 101_000, "Luna"),
        ))
        assertEquals(3, l.size)
    }

    @Test fun theSameMissedNotificationRepostedIsOneRow() {
        val l = WaCalls.dedupe(listOf(ev(WaMissed.Kind.MISSED, 1_000), ev(WaMissed.Kind.MISSED, 4_000), ev(WaMissed.Kind.MISSED, 60_000)))
        assertEquals(2, l.size)
    }

    private fun row(kind: RecentKind, at: Long, name: String?, source: String? = null) =
        RecentCall(at, "", name, kind, at, 0, source = source)

    @Test fun systemRowsWinOverNotificationRows() {
        val derived = listOf(row(RecentKind.INCOMING, 100_000, "Nova", "whatsapp"), row(RecentKind.INCOMING, 900_000, "Nova", "whatsapp"))
        val system = listOf(row(RecentKind.INCOMING, 130_000, "nova", "whatsapp"))
        assertEquals(listOf(900_000L), WaCalls.withoutSystemDuplicates(derived, system).map { it.atMillis })
        assertEquals(2, WaCalls.withoutSystemDuplicates(derived, listOf(row(RecentKind.OUTGOING, 100_000, "Nova"))).size)
    }

    @Test fun contactLinkOnlyWhenTheNameIsUnique() {
        val rows = listOf(row(RecentKind.INCOMING, 1, "Nova", "whatsapp"), row(RecentKind.INCOMING, 2, "Luna", "whatsapp"),
            row(RecentKind.INCOMING, 3, "Iris", "whatsapp"), row(RecentKind.INCOMING, 4, "Nova", null))
        val contacts = listOf(
            PhoneContact(10, "nova ", listOf("+3900000001")), PhoneContact(20, "Luna", listOf("+3900000002")),
            PhoneContact(21, "Luna", listOf("+3900000003")),
        )
        assertEquals(listOf(10L, null, null, null), WaCalls.link(rows, contacts).map { it.contactId })
    }
}

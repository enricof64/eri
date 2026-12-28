// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Calendar invitations: the wire shape, the time text, and the steps of an answer (draft, read, send, undo). Invented data only. */
class InviteTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()
    private fun api(body: String, status: HttpStatusCode = HttpStatusCode.OK) =
        NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r -> seen += r; bodies += r.body.toByteArray().decodeToString(); respond(body, status, json) }))

    private val sample = """{"invite":{"method":"REQUEST","uid":"u1","sequence":0,"title":"Plan review","start":"2026-12-30T10:00:00+01:00","end":"2026-12-30T11:00:00+01:00","all_day":false,"tz":"Europe/Paris","tz_unknown":false,"place":"Room B","recurring":false,"cancelled":false,"organizer":{"name":"Ada Example","addr":"ada@example.org"},"attendees":[{"name":"","addr":"alice@example.org","partstat":"NEEDS-ACTION","role":"REQ-PARTICIPANT"}],"me":"NEEDS-ACTION"}}"""

    @Test fun theInvitationIsReadFromTheMessagesInviteRoute() = runTest {
        val inv = api(sample).invite("home", "i:1")!!
        assertEquals("/v1/mail/mailboxes/home/messages/i:1/invite", seen.single().url.encodedPath.replace("%3A", ":"))
        assertEquals("Plan review", inv.title); assertEquals("ada@example.org", inv.organizer!!.addr); assertEquals(1, inv.attendees.size); assertEquals("NEEDS-ACTION", inv.me)
        assertTrue(inv.answerable)
    }

    @Test fun noInvitationIsNull() = runTest { assertNull(api("""{"invite":null}""").invite("home", "i:1")) }

    @Test fun anAnswerPostsOnlyTheResponseAndTheConfirmationWhenGiven() = runTest {
        val a = api("""{"card_id":"mc_${"a".repeat(32)}","nonce":"n1","card":{"id":"mc_${"a".repeat(32)}","state":"draft","to":["ada@example.org"],"subject":"Accepted: Plan review","body":"accepted: Plan review\n"}}""")
        val r = a.inviteAnswer("home", "i:1", InviteResponse.ACCEPT)
        assertEquals(HttpMethod.Post, seen[0].method); assertEquals("/v1/mail/mailboxes/home/messages/i:1/invite/answer", seen[0].url.encodedPath.replace("%3A", ":"))
        assertEquals("""{"response":"accept"}""", bodies[0]); assertEquals(listOf("ada@example.org"), r.card.to)
        a.inviteAnswer("home", "i:1", InviteResponse.DECLINE, organizerConfirmed = true)
        assertEquals("""{"response":"decline","organizer_confirmed":true}""", bodies[1])
    }

    @Test fun onlyAPlainRequestCanBeAnswered() {
        assertFalse(InviteInfo(method = "CANCEL", cancelled = true).answerable); assertFalse(InviteInfo(method = "REPLY").answerable)
        assertTrue(InviteInfo(method = "").answerable); assertTrue(InviteInfo(method = "REQUEST").answerable)
    }

    @Test fun aCalendarPartIsFoundByMimeOrByName() {
        fun m(vararg a: AttachmentInfo) = ThreadMessage("m", attachments = a.toList())
        assertTrue(m(AttachmentInfo("p1", "invite.ics", 10, "application/octet-stream")).hasCalendarPart())
        assertTrue(m(AttachmentInfo("p1", "x", 10, "Text/Calendar")).hasCalendarPart())
        assertFalse(m(AttachmentInfo("p1", "x.pdf", 10, "application/pdf")).hasCalendarPart())
    }

    @Test fun timesAreShownInThePersonsZone() {
        val inv = InviteInfo(start = "2026-12-30T10:00:00+01:00", end = "2026-12-30T11:30:00+01:00")
        val w = InviteFormat.whenOf(inv, offsetMin = 60)!!
        assertEquals(InviteStamp(2026, 12, 30, "10:00"), w.start); assertEquals("11:30", w.end!!.hm); assertTrue(w.endsSameDay && w.exact)
        assertEquals("09:00", InviteFormat.whenOf(inv, 0)!!.start.hm, "UTC shows the same moment")
        assertEquals(InviteStamp(2026, 12, 31, "00:00"), InviteFormat.whenOf(inv.copy(start = "2026-12-30T23:00:00+00:00"), 60)!!.start, "it can cross midnight")
    }

    @Test fun aTimeWithNoZoneIsShownAsWrittenAndSaysSo() {
        val w = InviteFormat.whenOf(InviteInfo(start = "2026-12-30T10:00:00", end = "2026-12-30T11:00:00"), 120)!!
        assertEquals("10:00", w.start.hm); assertFalse(w.exact); assertNull(w.end)
    }

    @Test fun anAllDayEventHasNoClock() {
        val w = InviteFormat.whenOf(InviteInfo(start = "2026-12-30", end = "2026-12-31", allDay = true), 300)!!
        assertEquals(InviteStamp(2026, 12, 30, null), w.start); assertTrue(w.allDay && w.exact)
        assertNull(InviteFormat.whenOf(InviteInfo(start = "nonsense"), 0))
    }

    // ── the controller over the fake server ─────────────────────────────────────

    private val b = FakeMailBackend({ 1_798_000_000_000L }).also {
        it.invites["m1"] = InviteInfo(method = "REQUEST", title = "Plan review", start = "2026-12-30T10:00:00+01:00", organizer = InvitePerson("Ada Example", "ada@example.org"))
    }

    @Test fun anInvitationIsLoadedOncePerMessage() = runTest {
        val c = InviteController(b, this)
        c.load("home", "m1"); c.load("home", "m1"); c.load("home", "m2"); advanceUntilIdle()
        assertEquals("Plan review", c.state.value["m1"]!!.invite!!.title); assertNull(c.state.value["m2"]!!.invite); assertFalse(c.state.value["m2"]!!.loading)
    }

    @Test fun anAnswerIsADraftUntilThePersonSendsItAndCanBeUndone() = runTest {
        val c = InviteController(b, this)
        c.load("home", "m1"); advanceUntilIdle()
        c.respond("m1", InviteResponse.ACCEPT); advanceUntilIdle()
        val r = assertIs<InviteAnswerState.Review>(c.state.value["m1"]!!.answer)
        assertEquals(listOf("ada@example.org"), r.answer.card.to); assertTrue(b.sent.isEmpty())
        c.send("m1"); advanceUntilIdle()
        assertIs<InviteAnswerState.Sent>(c.state.value["m1"]!!.answer); assertEquals(1, b.sent.size)
        c.undo("m1"); advanceUntilIdle()
        assertTrue(b.sent.isEmpty()); assertEquals(InviteAnswerState.Idle, c.state.value["m1"]!!.answer)
    }

    @Test fun cancellingADraftDiscardsItOnTheServer() = runTest {
        val c = InviteController(b, this)
        c.load("home", "m1"); advanceUntilIdle(); c.respond("m1", InviteResponse.TENTATIVE); advanceUntilIdle()
        val id = (c.state.value["m1"]!!.answer as InviteAnswerState.Review).answer.cardId
        c.cancel("m1"); advanceUntilIdle()
        assertTrue(id !in b.cards && b.sent.isEmpty()); assertEquals(InviteAnswerState.Idle, c.state.value["m1"]!!.answer)
    }

    @Test fun anOrganizerWhoIsNotTheSenderAsksBeforeAnyDraftIsMade() = runTest {
        b.organizerDiffers += "m1"
        val c = InviteController(b, this)
        c.load("home", "m1"); advanceUntilIdle(); c.respond("m1", InviteResponse.DECLINE); advanceUntilIdle()
        assertEquals(InviteAnswerState.NeedsConfirm(InviteResponse.DECLINE), c.state.value["m1"]!!.answer); assertTrue(b.cards.isEmpty())
        c.confirmOrganizer("m1"); advanceUntilIdle()
        assertIs<InviteAnswerState.Review>(c.state.value["m1"]!!.answer)
        assertEquals(listOf(Triple("m1", InviteResponse.DECLINE, false), Triple("m1", InviteResponse.DECLINE, true)), b.inviteAnswerCalls)
    }

    @Test fun aCancelledEventIsRefusedWithItsCode() = runTest {
        b.invites["m1"] = b.invites["m1"]!!.copy(cancelled = true, method = "CANCEL")
        val c = InviteController(b, this)
        c.load("home", "m1"); advanceUntilIdle(); c.respond("m1", InviteResponse.ACCEPT); advanceUntilIdle()
        assertEquals(InviteAnswerState.Failed("mail.invite_cancelled"), c.state.value["m1"]!!.answer)
    }

    @Test fun aSecondTapWhileADraftIsOpenIsIgnored() = runTest {
        val c = InviteController(b, this)
        c.load("home", "m1"); advanceUntilIdle(); c.respond("m1", InviteResponse.ACCEPT); advanceUntilIdle()
        c.respond("m1", InviteResponse.DECLINE); advanceUntilIdle()
        assertEquals(1, b.inviteAnswerCalls.size)
    }

    @Test fun withInvitesOffTheLoadEndsWithNoInvitation() = runTest {
        b.featureFlags = b.featureFlags.copy(invites = false)
        val c = InviteController(b, this)
        c.load("home", "m1"); advanceUntilIdle()
        assertNull(c.state.value["m1"]!!.invite)
    }
}

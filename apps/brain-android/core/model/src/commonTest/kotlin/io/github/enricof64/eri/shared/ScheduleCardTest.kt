// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.ScheduleCardDto
import io.github.enricof64.eri.shared.model.ScheduleCardResponse
import io.github.enricof64.eri.shared.model.ScheduleCardState
import io.github.enricof64.eri.shared.model.ScheduleFilter
import io.github.enricof64.eri.shared.model.SchedulePhase
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class ScheduleCardTest {
    private fun card(id: String = "c1", state: String = "pending") = ScheduleCardDto(id = id, state = state, title = "Dinner", start = "2026-11-19T20:00:00+01:00")

    @Test fun filterKeepsProposalsAndDropsChatter() {
        for (t in listOf("ci vediamo domani alle 10", "see you at 3pm", "on se voit demain", "venerdì?", "rdv 19h30", "il 12/05")) assertTrue(ScheduleFilter.matches(t), t)
        for (t in listOf("grazie mille", "ok perfetto", "hai visto la partita")) assertFalse(ScheduleFilter.matches(t), t)
    }

    @Test fun cardNeverCreatesWithoutTheTwoTaps() {
        var s = ScheduleCardState().onServer(card())
        assertEquals(SchedulePhase.Proposed, s.phase)
        assertEquals(SchedulePhase.Proposed, s.onConfirm().phase)          // cannot skip the confirmation
        s = s.onAddTapped()
        assertEquals(SchedulePhase.Confirming, s.phase)
        s = s.onConfirm()
        assertEquals(SchedulePhase.Creating, s.phase)
        s = s.onCreated("uid-1")
        assertEquals(SchedulePhase.Created, s.phase)
        assertEquals("uid-1", s.card?.eventUid)
        assertEquals(SchedulePhase.Hidden, s.onClosed().phase)
    }

    @Test fun serverUpdatesNeverInterruptConfirmOrCreation() {
        val s = ScheduleCardState().onServer(card()).onAddTapped()
        assertEquals(SchedulePhase.Confirming, s.onServer(null).phase)
        assertEquals(SchedulePhase.Creating, s.onConfirm().onServer(card("c2")).phase)
        assertEquals("c1", s.onConfirm().onServer(card("c2")).card?.id)
    }

    @Test fun upgradeKeepsTheSameCardAndIgnoreIsRemembered() {
        var s = ScheduleCardState().onServer(card())
        s = s.onServer(card().copy(status = "agreed"))
        assertEquals("agreed", s.card?.status)
        s = s.onIgnore()
        assertEquals(SchedulePhase.Hidden, s.phase)
        assertEquals(SchedulePhase.Hidden, s.onServer(card()).phase)       // dismissed: no duplicate
        assertEquals(SchedulePhase.Proposed, s.onServer(card("other")).phase)
    }

    @Test fun failureKeepsTheConfirmationOpenWithTheReasonAndAllowsRetry() {
        val s = ScheduleCardState().onServer(card()).onAddTapped().onConfirm().onFailed("read-only", "proactive.calendar_read_only")
        assertEquals(SchedulePhase.Confirming, s.phase)                     // the dialog is not closed under the person's feet
        assertEquals("proactive.calendar_read_only", s.errorCode)
        assertEquals(SchedulePhase.Creating, s.onConfirm().phase)           // retry (maybe with another calendar)
        assertNull(s.onConfirm().error)
        val cancelled = s.onCancelConfirm()                                 // «Annulla»: the card stays, with the error
        assertEquals(SchedulePhase.Failed, cancelled.phase)
        assertEquals("read-only", cancelled.error)
        assertEquals(SchedulePhase.Confirming, cancelled.onAddTapped().phase)
        assertNull(cancelled.onAddTapped().error)
        assertEquals(SchedulePhase.Proposed, ScheduleCardState().onServer(card()).onAddTapped().onCancelConfirm().phase)
        assertEquals(SchedulePhase.Hidden, ScheduleCardState().onServer(card(state = "accepted")).phase)
        assertEquals(SchedulePhase.Hidden, ScheduleCardState().onServer(null).phase)
    }

    @Test fun anAlreadyHandledProposalDisappearsAndNeverComesBack() {
        val s = ScheduleCardState().onServer(card()).onAddTapped().onConfirm().onGone()
        assertEquals(SchedulePhase.Hidden, s.phase)
        assertEquals(SchedulePhase.Hidden, s.onServer(card()).phase)
        assertEquals(SchedulePhase.Proposed, ScheduleCardState().onServer(card()).onGone().phase)   // only meaningful while creating
    }

    @Test fun successClosesTheCardAndDoesNotReproposeIt() {
        var s = ScheduleCardState().onServer(card()).onAddTapped().onConfirm().onCreated("uid-1")
        assertEquals(SchedulePhase.Created, s.phase)
        assertEquals(SchedulePhase.Created, s.onServer(card()).phase)       // a server answer during the undo window changes nothing
        s = s.onClosed()
        assertEquals(SchedulePhase.Hidden, s.phase)
        assertFalse(s.visible)
        assertEquals(SchedulePhase.Hidden, s.onServer(card()).phase)        // same card id again: still hidden
        assertEquals(SchedulePhase.Hidden, s.onIgnore().phase)
    }

    @Test fun decodesCalendarOptionsAndStaysCompatibleWithAnOlderServer() {
        val n = BrainJson.decodeFromString(
            ScheduleCardResponse.serializer(),
            """{"card":{"id":"e1","calendar":"Personal","calendars":["Personal"],
            "calendar_options":[{"name":"Feed","writable":false,"reason":"subscribed"},{"name":"Personal"}]}}""",
        ).card!!
        assertEquals(listOf(false, true), n.calendarOptions.map { it.writable })
        assertEquals("subscribed", n.calendarOptions.first().reason)
        val old = BrainJson.decodeFromString(ScheduleCardResponse.serializer(), """{"card":{"id":"e1","calendars":["Personal"]}}""").card!!
        assertTrue(old.calendarOptions.isEmpty() && old.calendars == listOf("Personal"))
    }

    @Test fun enrichmentAnswerDecodesAndEditsEncodeThePlace() {
        val r = BrainJson.decodeFromString(
            io.github.enricof64.eri.shared.model.ScheduleEnrichResponse.serializer(),
            """{"candidates":[{"place":"Acme Cafe, Main Street 1","notes":"Tel: +1 555 0100","label":"Acme Cafe","x":1}]}""",
        )
        assertEquals("Acme Cafe, Main Street 1", r.candidates.single().place)
        val edit = BrainJson.encodeToString(
            io.github.enricof64.eri.shared.model.ScheduleEventEdit.serializer(),
            io.github.enricof64.eri.shared.model.ScheduleEventEdit("Dinner", "2026-11-19T20:00:00+01:00", place = "Acme Cafe", notes = "n"),
        )
        assertTrue("\"place\":\"Acme Cafe\"" in edit && "\"notes\":\"n\"" in edit)
    }

    @Test fun decodesTheServerCard() {
        val r = BrainJson.decodeFromString(
            ScheduleCardResponse.serializer(),
            """{"card":{"id":"e1","state":"pending","status":"agreed","line":"Sei libero","title":"Cena","start":"2026-11-19T20:00:00+01:00",
            "free_busy":{"state":"busy","title":"Dentist","at":"20:00","to":"21:00","info":[{"kind":"all_day","title":"Off"}]},
            "calendars":["Personal"],"event_uid":"","ambiguous":true,"work_unchecked":true,"extra":1},"reason":"new"}""",
        )
        assertEquals("busy", r.card?.freeBusy?.state)
        assertEquals("all_day", r.card?.freeBusy?.info?.first()?.kind)
        assertTrue(r.card!!.ambiguous && r.card!!.workUnchecked)
        assertNull(BrainJson.decodeFromString(ScheduleCardResponse.serializer(), """{"card":null,"reason":"off"}""").card)
    }
}

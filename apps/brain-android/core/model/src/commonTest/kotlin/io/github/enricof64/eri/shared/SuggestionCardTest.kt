// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.SchedulePhase
import io.github.enricof64.eri.shared.model.SuggestionCardState
import io.github.enricof64.eri.shared.model.SuggestionDto
import io.github.enricof64.eri.shared.model.SuggestionFilter
import io.github.enricof64.eri.shared.model.SuggestionResponse
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

class SuggestionCardTest {
    private fun card(id: String = "s1", state: String = "pending") = SuggestionDto(id = id, kind = "task", state = state, fields = mapOf("title" to "Send the quote"))

    @Test fun filterKeepsRequestsAndDatesAndDropsChatter() {
        for (t in listOf("ricordami di chiamare Bob", "mi mandi il preventivo?", "remind me tomorrow", "l'anniversario di Acme è il 12 marzo", "la scadenza è il 31/12", "n'oublie pas le dossier")) {
            assertTrue(SuggestionFilter.matches(t), t)
        }
        for (t in listOf("grazie mille", "ok perfetto", "ci vediamo alle 10")) assertFalse(SuggestionFilter.matches(t), t)
    }

    @Test fun contactAndPlaceGatesMirrorTheServer() {
        for (t in listOf("il mio numero è +1 555 0100", "scrivimi a bob@example.com", "ci vediamo in Via Roma 12", "ecco la posizione https://maps.app.goo.gl/abc", "my address is 5 Main Street 12")) {
            assertTrue(SuggestionFilter.matches(t), t)
        }
        for (t in listOf("il 12/03/2027 va bene", "ok grazie", "alle 10 allora")) assertFalse(SuggestionFilter.matches(t), t)
    }

    @Test fun moveGateMirrorsTheServer() {
        for (t in listOf("la cena la spostiamo a venerdì?", "can we reschedule to friday", "on décale à jeudi", "posticipiamo di un'ora")) assertTrue(SuggestionFilter.matches(t), t)
        assertFalse(SuggestionFilter.matches("a venerdì allora"))
    }

    @Test fun anUndoableFlagTravelsWithTheCard() {
        val s = SuggestionCardState().onServer(card()).onAddTapped().onConfirm().onCreated("", undoable = false)
        assertFalse(s.card!!.undoable)
        assertTrue(SuggestionCardState().onServer(card()).onAddTapped().onConfirm().onCreated("u").card!!.undoable)
    }

    @Test fun nothingIsWrittenWithoutTheTwoTaps() {
        var s = SuggestionCardState().onServer(card())
        assertEquals(SchedulePhase.Proposed, s.phase)
        assertEquals(SchedulePhase.Proposed, s.onConfirm().phase)
        s = s.onAddTapped()
        assertEquals(SchedulePhase.Confirming, s.phase)
        s = s.onConfirm().onCreated("t1")
        assertEquals(SchedulePhase.Created, s.phase)
        assertEquals(SchedulePhase.Created, s.onServer(card()).phase)
        s = s.onClosed()
        assertFalse(s.visible)
        assertEquals(SchedulePhase.Hidden, s.onServer(card()).phase)          // a closed card never comes back
    }

    @Test fun failureKeepsTheConfirmationOpenAndCancelLeavesTheReason() {
        val s = SuggestionCardState().onServer(card()).onAddTapped().onConfirm().onFailed("x", "proactive.tasks_not_linked")
        assertEquals(SchedulePhase.Confirming, s.phase)
        assertEquals("proactive.tasks_not_linked", s.errorCode)
        assertEquals(SchedulePhase.Failed, s.onCancelConfirm().phase)
        assertEquals(SchedulePhase.Hidden, SuggestionCardState().onServer(card()).onAddTapped().onConfirm().onGone().phase)
    }

    @Test fun ignoreIsRemembered() {
        val s = SuggestionCardState().onServer(card()).onIgnore()
        assertEquals(SchedulePhase.Hidden, s.phase)
        assertEquals(SchedulePhase.Hidden, s.onServer(card()).phase)
        assertEquals(SchedulePhase.Proposed, s.onServer(card("other")).phase)
        assertEquals(SchedulePhase.Hidden, SuggestionCardState().onServer(card(state = "accepted")).phase)
    }

    @Test fun decodesTheServerCard() {
        val r = BrainJson.decodeFromString(
            SuggestionResponse.serializer(),
            """{"card":{"id":"s1","kind":"date","line":"x","fields":{"title":"Acme anniversary","date":"2027-03-12","recurring":"true"},
            "calendar":"Personal","calendar_options":[{"name":"Feed","writable":false,"reason":"subscribed"}],"extra":1},"reason":"new"}""",
        )
        assertEquals("true", r.card?.fields?.get("recurring"))
        assertEquals(false, r.card?.calendarOptions?.single()?.writable)
        assertNull(BrainJson.decodeFromString(SuggestionResponse.serializer(), """{"card":null,"reason":"off"}""").card)
    }
}

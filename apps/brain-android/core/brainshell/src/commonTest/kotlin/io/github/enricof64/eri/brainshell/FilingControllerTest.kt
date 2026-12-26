// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell

import io.github.enricof64.eri.brainshell.sections.FilingBackend
import io.github.enricof64.eri.brainshell.sections.FilingController
import io.github.enricof64.eri.brainshell.sections.FilingNote
import io.github.enricof64.eri.brainshell.sections.filingNote
import io.github.enricof64.eri.brainshell.sections.filingOutcome
import io.github.enricof64.eri.brainshell.sections.filingStepActions
import io.github.enricof64.eri.shared.filing.FilingCard
import io.github.enricof64.eri.shared.filing.FilingCardAnswer
import io.github.enricof64.eri.shared.filing.FilingCards
import io.github.enricof64.eri.shared.filing.FilingFolder
import io.github.enricof64.eri.shared.filing.FilingItemRef
import io.github.enricof64.eri.shared.filing.FilingPolicyBody
import io.github.enricof64.eri.shared.filing.FilingPolicyNode
import io.github.enricof64.eri.shared.filing.FilingPolicyView
import io.github.enricof64.eri.shared.filing.FilingSessionView
import io.github.enricof64.eri.shared.filing.FilingStep
import io.github.enricof64.eri.shared.filing.FilingStepAnswer
import io.github.enricof64.eri.shared.filing.FilingStepItem
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class FilingControllerTest {
    private val bills = FilingFolder("houses", "u-bills", listOf("Elm Street", "Bills"))
    private val works = FilingFolder("houses", "u-works", listOf("Elm Street", "Works"))
    private fun card(id: String = "c1", over: (FilingCard) -> FilingCard = { it }) =
        over(FilingCard(id = id, nonce = "n-$id", name = "Gas bill.pdf", folder = bills, others = listOf(works)))

    private class Fake(var cards: List<FilingCard>, var session: FilingSessionView = FilingSessionView()) : FilingBackend {
        val calls = mutableListOf<String>()
        var failCard: BrainApiException? = null
        var off = false
        override suspend fun cards(): FilingCards {
            if (off) throw BrainApiException(409, "filing.off", "off")
            return FilingCards(cards, mapOf("later" to 1))
        }
        override suspend fun answerCard(id: String, action: String, nonce: String, space: String?, folder: String?, anyway: Boolean): FilingCardAnswer {
            calls += "card:$id:$action:$nonce:$space:$folder:$anyway"
            failCard?.let { throw it }
            cards = cards.filter { it.id != id }
            return FilingCardAnswer()
        }
        override suspend fun session() = session
        override suspend fun startSession(): FilingStep = FilingStep(session = "s1", id = "g:1", kind = "group", secondsLeft = 300, items = listOf(FilingStepItem("a", "A.pdf", "f1"), FilingStepItem("b", "B.pdf", "f2", actionable = false)))
        override suspend fun answerStep(session: String, step: String, action: String, items: List<FilingItemRef>, anyway: Boolean): FilingStepAnswer {
            calls += "step:$session:$step:$action:${items.joinToString { it.id + "=" + it.fp }}:$anyway"
            return FilingStepAnswer(done = items.size, session = FilingStep(session = "s1", closed = true, message = "All tidy, for now."))
        }
        override suspend fun policy(space: String) = FilingPolicyView(FilingPolicyBody(listOf(FilingPolicyNode("Elm Street", "u1", children = listOf(FilingPolicyNode("Bills", "u-bills"))))))
    }

    private fun TestScope.ctl(f: Fake) = FilingController(f, TestScope(StandardTestDispatcher(testScheduler)))

    @Test fun theFilerBeingOffMeansNothingIsDrawn() = runTest {
        val f = Fake(listOf(card())).also { it.off = true }
        val c = ctl(f); c.load(); testScheduler.advanceUntilIdle()
        assertEquals(false, c.state.value.on)
        assertFalse(c.state.value.hasWork)
    }

    @Test fun aYesCarriesTheCardsOwnNonceAndTheNextCardComesUp() = runTest {
        val f = Fake(listOf(card("c1"), card("c2")))
        val c = ctl(f); c.load(); testScheduler.advanceUntilIdle()
        assertEquals("c1", c.state.value.card?.id)
        c.answer("approve"); testScheduler.advanceUntilIdle()
        assertEquals(listOf("card:c1:approve:n-c1:null:null:false"), f.calls)
        assertEquals("c2", c.state.value.card?.id)
        assertEquals(FilingNote.MOVED, c.state.value.note)
        c.consumeNote(); assertNull(c.state.value.note)
    }

    @Test fun neverMoveItIsTheServersKeepAndSendsNoFolder() = runTest {
        val f = Fake(listOf(card()))
        val c = ctl(f); c.load(); testScheduler.advanceUntilIdle()
        c.answer("keep", works); testScheduler.advanceUntilIdle()
        assertTrue(f.calls.single().startsWith("card:c1:keep:n-c1"))
        assertEquals(FilingNote.DONE, c.state.value.note)
    }

    @Test fun aWarnedDocumentIsRefusedWithoutAnywayAndMovesOnlyWhenTheBoxIsTicked() = runTest {
        val f = Fake(listOf(card { it.copy(default = "keep", warning = "Bob sees everything", anyway = listOf(bills)) }))
        val c = ctl(f); c.load(); testScheduler.advanceUntilIdle()
        assertTrue(c.state.value.card!!.keepFirst)
        f.failCard = BrainApiException(409, "filing.sensitive_shared", "x")
        c.answer("other", bills); testScheduler.advanceUntilIdle()
        assertEquals(FilingNote.SENSITIVE, c.state.value.note); assertTrue(c.state.value.warned); assertFalse(c.state.value.anyway)
        f.failCard = null
        c.setAnyway(true); c.answer("other", bills); testScheduler.advanceUntilIdle()
        assertTrue(f.calls.last().endsWith(":houses:u-bills:true"))
    }

    @Test fun aStaleCardIsReloadedNotRetried() = runTest {
        val f = Fake(listOf(card()))
        val c = ctl(f); c.load(); testScheduler.advanceUntilIdle()
        f.failCard = BrainApiException(403, "filing.bad_nonce", "x"); f.cards = listOf(card { it.copy(nonce = "fresh") })
        c.answer("approve"); testScheduler.advanceUntilIdle()
        assertEquals(FilingNote.RELOAD, c.state.value.note)
        assertEquals("fresh", c.state.value.card?.nonce)
        assertEquals(1, f.calls.size)
    }

    @Test fun anotherPlaceOffersOnlyThePolicysFoldersAndFiltersThem() = runTest {
        val f = Fake(listOf(card()))
        val c = ctl(f); c.load(); testScheduler.advanceUntilIdle()
        c.openPicker(); testScheduler.advanceUntilIdle()
        assertTrue(c.state.value.picking)
        assertEquals(listOf("Elm Street", "Elm Street / Bills"), c.state.value.choices.map { it.text })
        c.setQuery("bill"); assertEquals(listOf("u-bills"), c.state.value.choices.map { it.uid })
        c.closePicker(); assertFalse(c.state.value.picking)
    }

    @Test fun theSessionSendsEveryActionableItemWithItsFingerprintAndClosesWithASentence() = runTest {
        val f = Fake(emptyList(), FilingSessionView(mapOf("cards" to 2), 5))
        val c = ctl(f); c.load(); testScheduler.advanceUntilIdle()
        assertTrue(c.state.value.hasWork)
        c.startSession(); testScheduler.advanceUntilIdle()
        assertEquals("g:1", c.state.value.step?.id)
        c.answerStep("yes"); testScheduler.advanceUntilIdle()
        assertEquals("step:s1:g:1:yes:a=f1:false", f.calls.single(), "the item that cannot be acted on is not sent")
        assertTrue(c.state.value.step!!.closed)
        assertEquals(FilingNote.DONE, c.state.value.note)
    }

    @Test fun notesAndButtonsFollowTheServersStableCodes() {
        assertEquals(FilingNote.RELOAD, filingNote(BrainApiException(403, "filing.bad_nonce", "")))
        assertEquals(FilingNote.SENSITIVE, filingNote(BrainApiException(409, "filing.sensitive_shared", "")))
        assertEquals(FilingNote.FOLDER_GONE, filingNote(BrainApiException(409, "filing.folder_gone", "")))
        assertEquals(FilingNote.BLOCKED, filingNote(BrainApiException(502, "filing.fetch_blocked", "")))
        assertEquals(FilingNote.OFFLINE, filingNote(BrainApiException(0, "network", "")))
        assertEquals(FilingNote.ERROR, filingNote(IllegalStateException("x")))
        assertEquals(FilingNote.REFUSED, filingOutcome(FilingStepAnswer(done = 0, refused = 1)))
        assertEquals(FilingNote.SENSITIVE, filingOutcome(FilingStepAnswer(detail = "sensitive_shared")))
        assertNull(filingOutcome(FilingStepAnswer()))
        assertEquals(listOf("yes", "no", "skip"), filingStepActions(FilingStep(kind = "backlog")))
        assertEquals(listOf("yes", "no"), filingStepActions(FilingStep(kind = "rule")))
        assertEquals(listOf("skip"), filingStepActions(FilingStep(kind = "from_the_future")), "never a yes for a step this build does not know")
    }
}

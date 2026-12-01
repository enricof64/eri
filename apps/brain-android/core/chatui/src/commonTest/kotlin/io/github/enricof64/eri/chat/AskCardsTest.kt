// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.AskCards
import io.github.enricof64.eri.chat.conversation.AskDraft
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.shared.history.AskAnswer
import io.github.enricof64.eri.shared.history.AskAnswerItem
import io.github.enricof64.eri.shared.history.AskOption
import io.github.enricof64.eri.shared.history.AskQuestion
import io.github.enricof64.eri.shared.history.AskRequest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Question cards (SPEC §22): picks, pager, answer text identical to the server's. Fictional data. */
class AskCardsTest {

    private val ask = AskRequest("ask_1", listOf(
        AskQuestion("Pace", "Which pace?", listOf(AskOption("Relaxed"), AskOption("Busy")), allowOther = true, multi = false),
        AskQuestion("Interests", "What to see?", listOf(AskOption("Museums"), AskOption("Food"), AskOption("Views")), allowOther = true, multi = true),
    ))

    @Test fun eightQuestionsPageToTheEnd() {
        val many = AskRequest("ask_8", (1..8).map { AskQuestion("Q$it", "Question $it?", listOf(AskOption("A"), AskOption("B")), allowOther = true, multi = false) })
        var d = AskDraft()
        assertEquals("1/8", AskCards.pager(many, d))
        repeat(7) { d = AskCards.next(many, d) }
        assertEquals("8/8", AskCards.pager(many, d))
        d = AskCards.next(many, d)
        assertEquals("8/8", AskCards.pager(many, d))
    }

    @Test fun singleChoiceReplacesAndOtherExcludesTheOptions() {
        var d = AskCards.toggle(ask, AskDraft(), 0, "Relaxed")
        d = AskCards.toggle(ask, d, 0, "Busy")
        assertEquals(listOf("Busy"), d.picks[0])
        d = AskCards.toggleOther(ask, d, 0)
        assertTrue(0 in d.otherOn)
        assertTrue(d.picks[0].isNullOrEmpty(), "Other is a choice of its own on a single-choice question")
        assertFalse(AskCards.answered(d, 0), "Other without text is not an answer")
        d = AskCards.setOther(d, 0, "slow mornings")
        assertTrue(AskCards.answered(d, 0))
        d = AskCards.toggle(ask, d, 0, "Relaxed")
        assertFalse(0 in d.otherOn)
    }

    @Test fun multiChoiceToggles() {
        var d = AskCards.toggle(ask, AskDraft(), 1, "Food")
        d = AskCards.toggle(ask, d, 1, "Views")
        d = AskCards.toggle(ask, d, 1, "Food")
        d = AskCards.setOther(d, 1, "fado")
        assertEquals(listOf("Views"), d.picks[1])
        assertTrue(1 in d.otherOn)
    }

    @Test fun pagerNextBackAndSend() {
        var d = AskDraft()
        assertEquals("1/2", AskCards.pager(ask, d))
        assertFalse(AskCards.isLast(ask, d))
        assertFalse(AskCards.canSend(ask, d))
        d = AskCards.next(ask, d)
        assertEquals("2/2", AskCards.pager(ask, d))
        assertTrue(AskCards.isLast(ask, d))
        assertFalse(AskCards.canSend(ask, d), "nothing answered yet")
        d = AskCards.toggle(ask, d, 1, "Museums")
        assertTrue(AskCards.canSend(ask, d), "a skipped question is allowed")
        assertEquals(1, AskCards.next(ask, d).page, "no page past the last")
        assertEquals(0, AskCards.back(AskCards.back(d)).page)
        assertEquals("", AskCards.pager(AskRequest("x", ask.questions.take(1)), AskDraft()))
    }

    @Test fun answerAndTextMatchTheServerFormat() {
        var d = AskCards.toggle(ask, AskDraft(), 1, "Food")
        d = AskCards.toggle(ask, d, 1, "Views")
        d = AskCards.setOther(d, 1, "  fado  ")
        val a = AskCards.answer(ask, d)
        assertEquals("ask_1", a.askId)
        assertEquals(listOf(AskAnswerItem("Pace", emptyList(), ""), AskAnswerItem("Interests", listOf("Food", "Views"), "fado")), a.answers)
        assertEquals("Pace: —\nInterests: Food, Views, fado", AskCards.text(a))
        assertEquals("(I skipped your questions.)", AskCards.text(AskAnswer("x", cancelled = true)))
    }

    @Test fun onlyTheLastMessageOfASendableChatIsAnswerable() {
        val card = UiMessage("a1", Role.ASSISTANT, "Two questions", ask = ask)
        val state = ConversationState(conversation = io.github.enricof64.eri.shared.history.HistoryConversation(id = "c1", title = "Chat"), messages = listOf(UiMessage("u1", Role.USER, "plan"), card))
        assertTrue(AskCards.answerable(state, card))
        assertFalse(AskCards.answerable(state.copy(busy = true), card))
        assertFalse(AskCards.answerable(state.copy(offlineCopy = true), card))
        assertFalse(AskCards.answerable(state.copy(conversation = io.github.enricof64.eri.shared.history.HistoryConversation(id = "c1", title = "Chat", readOnly = true)), card))
        val later = state.copy(messages = state.messages + UiMessage("u2", Role.USER, "never mind"))
        assertFalse(AskCards.answerable(later, card), "a message typed instead makes it read-only")
        assertFalse(AskCards.answerable(state, card.copy(ask = null)))
    }
}

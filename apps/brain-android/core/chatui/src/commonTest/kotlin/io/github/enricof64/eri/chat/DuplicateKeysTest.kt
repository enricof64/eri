// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.agents.AgentGallery
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chat.conversation.UiMessage
import io.github.enricof64.eri.chat.history.HistoryPaging
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.history.MessagePage
import io.github.enricof64.eri.shared.history.TurnStatus
import io.github.enricof64.eri.shared.model.ServerMessage
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertSame
import kotlin.test.assertTrue

/**
 * A key used twice in one lazy list crashes the whole app (ERI Chat 1.0.30:
 * `Key "…" was already used`, opening the agent picker). Fictional data only.
 */
class DuplicateKeysTest {
    private val dropped = mutableListOf<Pair<String, Any>>()
    private lateinit var saved: (String, Any) -> Unit

    @BeforeTest fun setUp() {
        saved = UniqueKeys.report
        UniqueKeys.report = { where, key -> dropped += where to key }
    }

    @AfterTest fun tearDown() { UniqueKeys.report = saved }

    private fun ConversationState.apply(vararg m: ServerMessage) = m.fold(this) { s, msg -> ConversationReducer.onServer(s, msg) }

    private fun assertUniqueKeys(s: ConversationState) {
        val keys = s.messages.map { it.listKey }
        assertEquals(keys.distinct(), keys, "duplicate bubble keys: $keys")
        val ids = s.messages.map { it.id }
        assertEquals(ids.distinct(), ids, "duplicate message ids: $ids")
    }

    // ── the render guard ────────────────────────────────────────────────────

    @Test fun uniqueKeepsTheLastCopyAndReportsTheDrop() {
        val out = UniqueKeys.unique(listOf("a" to 1, "b" to 1, "a" to 2), "test.list") { it.first }
        assertEquals(listOf("b" to 1, "a" to 2), out)
        assertEquals(listOf("test.list" to ("a" as Any)), dropped)
    }

    @Test fun uniqueReturnsACleanListAsIs() {
        val clean = listOf("a", "b", "c")
        assertSame(clean, UniqueKeys.unique(clean, "test") { it })
        assertTrue(dropped.isEmpty())
    }

    @Test fun theRenderListIsUniqueEvenWithBadInput() {
        val bad = listOf(
            UiMessage("m1", Role.USER, "ciao"),
            UiMessage("m2", Role.ASSISTANT, "old"),
            UiMessage("m2", Role.ASSISTANT, "new"),
            UiMessage("local-u-t1", Role.USER, "x", turnId = "t1"),
            UiMessage("local-u-t1-bis", Role.USER, "x", turnId = "t1"),
        )
        val rows = UniqueKeys.unique(bad, "conversation.render", UiMessage::listKey)
        assertEquals(listOf("m1", "m2", "USER-t1"), rows.map { it.listKey })
        assertEquals("new", rows[1].text)
        assertEquals(2, dropped.size)
    }

    // ── the agent picker (the 1.0.30 crash) ─────────────────────────────────

    @Test fun aUsedAgentIsInRecentAndAllButThePickerKeysStayUnique() {
        val chef = ChatAgent("c22bd1ae537f4ba8b237af5e3d3218cf", name = "Chef", lastUsedAt = 10.0)
        val other = ChatAgent("b1", name = "Other")
        val sec = AgentGallery.sections(listOf(chef, other), "", "ERI")
        assertTrue(chef.id in sec.recent.map { it.id } && chef.id in sec.all.map { it.id })
        val keys = listOf("eri", "recent-h") + sec.recent.map(AgentGallery::recentKey) +
            listOf("all-h") + sec.all.map(AgentGallery::allKey) + listOf("manage")
        assertEquals(keys.distinct(), keys)
    }

    @Test fun anAgentListedTwiceIsShownOnce() {
        val a = ChatAgent("a1", name = "Old name")
        val b = ChatAgent("a1", name = "New name")
        val sec = AgentGallery.sections(listOf(a, b), "", "ERI")
        assertEquals(listOf("New name"), sec.all.map { it.name })
    }

    // ── conversations list ──────────────────────────────────────────────────

    @Test fun conversationPagesAppendWithoutDuplicates() {
        val rows = HistoryPaging.append(listOf(conv("a"), conv("b")), listOf(conv("b"), conv("c"), conv("c")))
        assertEquals(listOf("a", "b", "c"), rows.map { it.id })
    }

    // ── messages: every path that adds bubbles ──────────────────────────────

    @Test fun aPageThatListsAMessageTwiceShowsItOnce() {
        val page = ConversationPage(conv("c1"), listOf(msg("u", "user", "q", seq = 1), msg("a", "assistant", "x", seq = 2),
            msg("a", "assistant", "x", seq = 2)))
        assertUniqueKeys(ConversationReducer.loaded(ConversationState(), page))
    }

    @Test fun theSameOlderPageTwiceAddsItOnce() {
        val start = ConversationReducer.loaded(ConversationState(),
            ConversationPage(conv("c1"), listOf(msg("m3", "user", "q", seq = 3), msg("m4", "assistant", "a", seq = 4)), hasMore = true, nextBeforeSeq = 3))
        val older = MessagePage(listOf(msg("m1", "user", "q0", seq = 1), msg("m2", "assistant", "a0", seq = 2), msg("m2", "assistant", "a0", seq = 2)))
        val twice = ConversationReducer.older(ConversationReducer.older(start, older), older)
        assertUniqueKeys(twice)
        assertEquals(listOf("m1", "m2", "m3", "m4"), twice.messages.map { it.id })
    }

    @Test fun optimisticTurnThenStreamThenDoneThenSync() {
        val loaded = ConversationReducer.loaded(ConversationState(), ConversationPage(conv("c1"), listOf(msg("m1", "user", "q", seq = 1),
            msg("m2", "assistant", "a", parent = "m1", seq = 2))))
        val sent = ConversationReducer.userTurn(loaded, "t1", "ciao")
        val streamed = sent.apply(ServerMessage.TextDelta("t1", "Ci"), ServerMessage.TextDelta("t1", "ao"))
        assertUniqueKeys(streamed)
        // a reload raced the end of the turn: the stored answer is already on screen
        val raced = streamed.copy(messages = streamed.messages + ConversationReducer.fromArchive(msg("m4", "assistant", "Ciao", seq = 4)))
        val done = raced.apply(ServerMessage.Done("t1", conversationId = "c1", messageId = "m4"))
        assertUniqueKeys(done)
        assertEquals(1, done.messages.count { it.id == "m4" })
        // the server's copy then replaces the optimistic bubbles
        val synced = ConversationReducer.loaded(done, ConversationPage(conv("c1"), listOf(msg("m1", "user", "q", seq = 1),
            msg("m2", "assistant", "a", seq = 2), msg("m3", "user", "ciao", seq = 3), msg("m4", "assistant", "Ciao", seq = 4))))
        assertUniqueKeys(synced)
        assertEquals(listOf("m1", "m2", "m3", "m4"), synced.messages.map { it.id })
    }

    @Test fun resumingARunningTurnTwiceAddsNoSecondBubble() {
        val sent = ConversationReducer.userTurn(ConversationState(conversation = conv("c1")), "t1", "domanda")
        val st = TurnStatus("c1", TurnStatus.STREAMING, "t1", text = "parz", userText = "domanda")
        val again = ConversationReducer.attached(ConversationReducer.attached(ConversationReducer.detached(sent), st), st)
        assertUniqueKeys(again)
        assertEquals(2, again.messages.size)
    }

    @Test fun resumeUnderAnotherTurnIdDoesNotDuplicateTheTurn() {
        // the server already streams `t2` here and our own turn is adopted under it
        val ours = ConversationReducer.userTurn(ConversationState(conversation = conv("c1")), "t1", "domanda")
        val both = ours.copy(messages = ours.messages + UiMessage("local-a-t2", Role.ASSISTANT, "x", streaming = true, turnId = "t2"))
        val adopted = ConversationReducer.attached(both, TurnStatus("c1", TurnStatus.STREAMING, "t2", text = "xy"))
        assertUniqueKeys(adopted)
    }

    @Test fun liveUpdatesWhileAServerTurnStreamsKeepOneBubble() {
        val c = conv("c1")
        val start = ConversationReducer.loaded(ConversationState(), ConversationPage(c, listOf(msg("a", "assistant", "x", seq = 3))))
        val live = start.apply(ServerMessage.TurnStarted("job-1", "c1"), ServerMessage.TextDelta("job-1", "Il canone"))
        val page = ConversationPage(c, listOf(msg("a", "assistant", "x", seq = 3), msg("n", "user", "[Lavoro in background finito]", seq = 4)))
        // conversation_updated twice, then the same turn announced again
        val after = ConversationReducer.loadedKeepingLive(ConversationReducer.loadedKeepingLive(live, page), page)
            .apply(ServerMessage.TurnStarted("job-1", "c1"))
        assertUniqueKeys(after)
        assertEquals(1, after.messages.count { it.turnId == "job-1" })
    }
}

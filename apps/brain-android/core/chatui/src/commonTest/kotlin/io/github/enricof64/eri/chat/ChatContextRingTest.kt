// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatContextLevel
import io.github.enricof64.eri.chat.conversation.ChatContextRing
import io.github.enricof64.eri.chat.conversation.CondenseError
import io.github.enricof64.eri.chat.conversation.ConversationReducer
import io.github.enricof64.eri.chat.conversation.ConversationState
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.HistorySource
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.shared.history.ChatContext
import io.github.enricof64.eri.shared.history.CondenseResult
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.model.ServerMessage
import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull

/** ERI Chat's context ring and «Condensa ora» (SPEC §34). */
@OptIn(ExperimentalCoroutinesApi::class)
class ChatContextRingTest {

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private val itLocale = true   // decimal comma
    private val en = false

    private fun ctx(pct: Double, upto: String? = null) =
        ChatContext(usedTokens = 12400, windowTokens = 32768, percent = pct, uptoId = upto)

    // ── pure logic ──────────────────────────────────────────────────────────

    @Test fun colourBandsFollowTheServerThreshold() {
        assertEquals(ChatContextLevel.LOW, ChatContextRing.level(null))
        assertEquals(ChatContextLevel.LOW, ChatContextRing.level(49.9))
        assertEquals(ChatContextLevel.MID, ChatContextRing.level(50.0))
        assertEquals(ChatContextLevel.MID, ChatContextRing.level(74.9, 0.75))
        assertEquals(ChatContextLevel.HIGH, ChatContextRing.level(75.0, 0.75))
        // a lower threshold turns red earlier; a nonsense one falls back to 75 %
        assertEquals(ChatContextLevel.HIGH, ChatContextRing.level(61.0, 0.6))
        assertEquals(ChatContextLevel.MID, ChatContextRing.level(70.0, 0.0))
        assertEquals(ChatContextLevel.HIGH, ChatContextRing.level(ctx(80.0)))
    }

    @Test fun arcAndPercent() {
        assertEquals(0f, ChatContextRing.fraction(null))
        assertEquals(0.5f, ChatContextRing.fraction(50.0))
        assertEquals(1f, ChatContextRing.fraction(140.0))
        assertEquals("39", ChatContextRing.percentText(38.6))
        assertEquals("<1", ChatContextRing.percentText(0.3))
        assertEquals("0", ChatContextRing.percentText(0.0))
        assertEquals("100", ChatContextRing.percentText(120.0))
        assertEquals("?", ChatContextRing.percentText(null))
        assertEquals(75, ChatContextRing.thresholdPercent(0.75))
    }

    @Test fun tokensInTheUsersLocale() {
        assertEquals("12,4k", ChatContextRing.tokens(12400, itLocale))
        assertEquals("12.4k", ChatContextRing.tokens(12400, en))
        assertEquals("32k", ChatContextRing.tokens(32768, itLocale))
        assertEquals("128k", ChatContextRing.tokens(131072, en))
        assertEquals("200k", ChatContextRing.tokens(200_000, itLocale))
        assertEquals("1k", ChatContextRing.tokens(1000, itLocale))
        assertEquals("950", ChatContextRing.tokens(950, itLocale))
        assertEquals("1,2M", ChatContextRing.tokens(1_200_000, itLocale))
    }

    @Test fun errorCodes() {
        assertEquals(CondenseError.NOTHING_TO_CONDENSE, ChatContextRing.errorOf("context.nothing_to_condense"))
        assertEquals(CondenseError.BUSY, ChatContextRing.errorOf("context.busy"))
        assertEquals(CondenseError.READ_ONLY, ChatContextRing.errorOf("history.read_only"))
        assertEquals(CondenseError.FAILED, ChatContextRing.errorOf("context.condense_failed"))
        assertNull(ChatContextRing.errorOf("history.not_found"))
    }

    // ── reducer ─────────────────────────────────────────────────────────────

    private fun opened(): ConversationState = ConversationReducer.loaded(ConversationState(),
        ConversationPage(conv("c1"), listOf(msg("u1", "user", "ciao"), msg("a1", "assistant", "ciao!", parent = "u1"))))

    @Test fun ringFromDoneAndHiddenUntilKnown() {
        val st = opened()
        assertNull(st.context)
        val turn = ConversationReducer.userTurn(st, "t2", "e poi?")
        val done = ConversationReducer.onServer(turn, ServerMessage.Done("t2", conversationId = "c1", context = ctx(37.8)))
        assertEquals(37.8, done.context?.pct)
        // a `done` of another conversation does not move this ring
        val other = ConversationReducer.onServer(done, ServerMessage.Done("tx", conversationId = "c9", context = ctx(90.0)))
        assertEquals(37.8, other.context?.pct)
        // a `done` without context (older server) keeps what is known
        assertEquals(37.8, ConversationReducer.onServer(done, ServerMessage.Done("t3")).context?.pct)
    }

    @Test fun liveDividerThenTheServersOneOnly() {
        val turn = ConversationReducer.userTurn(opened(), "t2", "e poi?")
        val live = ConversationReducer.onServer(turn, ServerMessage.ContextCondensed(turnId = "t2", conversationId = "c1", droppedTurns = 1))
        // before the question of the turn that condensed
        assertEquals("a1", live.condensedAfterId)
        // another chat's event is ignored
        assertEquals(turn, ConversationReducer.onServer(turn, ServerMessage.ContextCondensed(turnId = "t2", conversationId = "c9")))
        // the reload after the turn: the server's upto_id replaces it (one divider)
        val page = ConversationPage(conv("c1"), listOf(msg("u1", "user", "ciao"), msg("a1", "assistant", "ciao!", parent = "u1"),
            msg("u2", "user", "e poi?", parent = "a1"), msg("a2", "assistant", "poi…", parent = "u2")), context = ctx(20.0, upto = "u1"))
        val reloaded = ConversationReducer.loaded(live, page)
        assertEquals("u1", reloaded.condensedAfterId)
        assertEquals(20.0, reloaded.context?.pct)
    }

    @Test fun reopeningShowsTheRingAndANewChatResetsIt() {
        val page = ConversationPage(conv("c1"), listOf(msg("a1", "assistant", "x")), context = ctx(42.0, upto = "a1"))
        val st = ConversationReducer.loaded(ConversationState(), page)
        assertEquals(42.0, st.context?.pct)
        assertEquals("a1", st.condensedAfterId)
        // another conversation without context (older server): nothing carried over
        val other = ConversationReducer.loaded(st, ConversationPage(conv("c2")))
        assertNull(other.context)
        assertNull(other.condensedAfterId)
        // the same one reloaded by an older server keeps it
        assertEquals(42.0, ConversationReducer.loaded(st, ConversationPage(conv("c1"))).context?.pct)
    }

    // ── «Condensa ora» ──────────────────────────────────────────────────────

    private val history = FakeHistory()
    private var condense: suspend (String) -> CondenseResult = { CondenseResult(true, 2, 4, 900, ctx(12.0, upto = "a1")) }
    private val condenseCalls = mutableListOf<String>()
    private val source = object : HistorySource by history {
        override suspend fun condense(id: String): CondenseResult { condenseCalls += id; return condense.invoke(id) }
    }

    private fun vm() = ConversationViewModel(
        source = source,
        cache = InMemoryChatCache(),
        bus = ConversationBus(),
        connect = { h -> FakeSocket().also { s -> s.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = null,
        texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { e -> (e as? BrainApiException)?.code ?: "error" },
    )

    private fun seeded(): ConversationViewModel {
        history.conversations["c1"] = conv("c1")
        history.pages["c1"] = listOf(msg("u1", "user", "ciao", seq = 1), msg("a1", "assistant", "ciao!", parent = "u1", seq = 2),
            msg("u2", "user", "altro", parent = "a1", seq = 3), msg("a2", "assistant", "ok", parent = "u2", seq = 4))
        return vm().also { v -> v.open("c1") }
    }

    @Test fun condenseNowUpdatesRingAndDivider() = runTest {
        val v = seeded()
        v.condenseNow()
        assertEquals(listOf("c1"), condenseCalls)
        val s = v.state.value
        assertEquals(12.0, s.context?.pct)
        assertEquals("a1", s.condensedAfterId)
        assertFalse(s.condensing)
    }

    @Test fun condenseNowErrorIsAShortMessage() = runTest {
        val v = seeded()
        condense = { throw BrainApiException(409, "context.nothing_to_condense", "nothing to condense") }
        val notices = mutableListOf<String>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) {
            v.events.collect { e -> if (e is io.github.enricof64.eri.chat.conversation.ConversationEvent.Notice) notices += e.text }
        }
        v.condenseNow()
        assertEquals(listOf("context.nothing_to_condense"), notices)
        assertFalse(v.state.value.condensing)
        assertNull(v.state.value.condensedAfterId)
    }

    @Test fun aNewChatHasNoRing() {
        val v = seeded()
        v.condenseNow()
        v.newChat()
        assertNull(v.state.value.context)
        assertNull(v.state.value.condensedAfterId)
        // nothing to condense in a chat not yet created: no call
        v.condenseNow()
        assertEquals(1, condenseCalls.size)
    }
}

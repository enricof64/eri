// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.conversation.ChatPrefsStore
import io.github.enricof64.eri.chat.conversation.ConversationViewModel
import io.github.enricof64.eri.chat.conversation.EphemeralSource
import io.github.enricof64.eri.chat.conversation.NoSaveChatCache
import io.github.enricof64.eri.chat.conversation.NoSaveOutbox
import io.github.enricof64.eri.chat.conversation.OutboxEntry
import io.github.enricof64.eri.chat.conversation.OutboxStore
import io.github.enricof64.eri.chat.conversation.ReasoningStore
import io.github.enricof64.eri.chat.conversation.ModelChoiceStore
import io.github.enricof64.eri.chat.conversation.newTemporaryViewModel
import io.github.enricof64.eri.chat.data.AttachmentBytes
import io.github.enricof64.eri.chat.data.ChatCache
import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.push.ChatFocus
import io.github.enricof64.eri.shared.history.ConversationListPage
import io.github.enricof64.eri.shared.history.ConversationPage
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/**
 * SPEC §713, plan block B1: a view model in TEMPORARY mode reaches none of the persistence of the normal one (P1-P8, P10 of the plan).
 * The parent has SPY stores; the temporary view model is made from it; every operation that saves something in a normal chat is run on
 * the temporary one and the spies must stay untouched. The CONTROL runs the same operations on the normal view model and the spies
 * must see them, or the test proves nothing. Invented text only.
 */
@OptIn(ExperimentalCoroutinesApi::class)
class TemporaryModeIsolationTest {
    private val history = FakeHistory()
    private val bus = ConversationBus()
    private val writes = mutableListOf<String>()
    private val busEvents = mutableListOf<Any>()

    private val cache = object : ChatCache {
        override suspend fun saveList(key: String, page: ConversationListPage) { writes += "cache.list" }
        override suspend fun loadList(key: String): ConversationListPage? = null
        override suspend fun savePage(page: ConversationPage) { writes += "cache.page" }
        override suspend fun loadPage(conversationId: String): ConversationPage? = null
        override suspend fun remove(conversationId: String) { writes += "cache.remove" }
        override suspend fun clear() { writes += "cache.clear" }
    }
    private val outbox = object : OutboxStore {
        override fun load(): List<OutboxEntry> = emptyList()
        override fun save(entries: List<OutboxEntry>) { writes += "outbox" }
    }
    private val prefs = object : ChatPrefsStore {
        override fun showThinking(): Boolean? = true
        override fun setShowThinking(on: Boolean) { writes += "prefs" }
    }
    private val reasoning = object : ReasoningStore {
        override fun get(conversationId: String): Boolean? = null
        override fun set(conversationId: String, on: Boolean) { writes += "reasoning" }
        override fun setLevel(conversationId: String, level: String) { writes += "reasoning.level" }
    }
    private val choice = object : ModelChoiceStore {
        override fun get(conversationId: String): String? = null
        override fun set(conversationId: String, model: String?) { writes += "choice" }
    }

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()); ChatFocus.focus.setForeground(false) }
    @AfterTest fun tearDown() { Dispatchers.resetMain(); ChatFocus.focus.setForeground(false) }

    private fun parent() = ConversationViewModel(
        source = history, cache = cache, bus = bus,
        connect = { h -> FakeSocket().also { it.send(h) } },
        hello = { sid -> ClientMessage.Hello(deviceId = "d", appVersion = "t", tts = false, sessionId = sid) },
        readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) },
        reasoningModel = "deep", texts = ConversationViewModel.Texts("closed", "no actions", "offline"),
        describe = { it.message ?: "error" }, reasoningStore = reasoning, chatPrefsStore = prefs, outboxStore = outbox, choiceStore = choice,
    )

    /** Everything a person can do in a chat that writes somewhere. */
    private fun ConversationViewModel.doEverything() {
        setShowThinking(false)
        setReasoningOption("on")
        setDeepSearch(true)
        onForeground()
        send("a private question")
        onBackground()
        newChat()
    }

    @Test fun a_temporary_view_model_writes_nowhere() = runTest {
        val p = parent()
        writes.clear()                       // the parent's own start-up (it loads the preferences) is not what is tested
        val t = p.newTemporaryViewModel()
        t.doEverything()
        runCatching { t.open("c-stored") }
        assertEquals(emptyList(), writes, "a store of the normal chat was written")
        assertTrue(history.created.isEmpty() && history.queries.isEmpty() && history.patches.isEmpty() && history.regenerations.isEmpty() &&
            history.branchSwitches.isEmpty(), "the archive was reached")
        assertFalse(ChatFocus.focus.foreground, "ChatFocus was touched")
        assertEquals(null, ChatFocus.focus.viewing)
        // and the parent is as it was
        assertEquals(null, p.state.value.conversation)
        assertTrue(p.state.value.messages.isEmpty())
    }

    @Test fun control_the_same_operations_on_a_normal_view_model_are_seen_by_the_spies() = runTest {
        val p = parent()
        p.doEverything()
        assertTrue("prefs" in writes, "the control did not write the preference: $writes")
        assertTrue(history.created.isNotEmpty(), "the control did not create a conversation")
        assertTrue(writes.any { it.startsWith("outbox") || it.startsWith("cache") }, "the control wrote no outbox/cache: $writes")
    }

    @Test fun a_temporary_view_model_refuses_a_store_that_saves() {
        val p = parent()
        fun build(source: io.github.enricof64.eri.chat.data.HistorySource = EphemeralSource(history), c: ChatCache = NoSaveChatCache(),
                  o: OutboxStore = NoSaveOutbox()) = ConversationViewModel(
            source = source, cache = c, bus = ConversationBus(),
            connect = { h -> FakeSocket().also { it.send(h) } }, hello = { ClientMessage.Hello(deviceId = "d", appVersion = "t") },
            readAttachment = { a -> AttachmentBytes(a.name, a.mime, ByteArray(0)) }, reasoningModel = null,
            texts = ConversationViewModel.Texts("a", "b", "c"), describe = { "e" }, outboxStore = o,
            chatPrefsStore = io.github.enricof64.eri.chat.conversation.ReadOnlyChatPrefs(null),
            choiceStore = io.github.enricof64.eri.chat.conversation.InMemoryModelChoice(), temporaryMode = true)
        build()                                                   // the right ones: fine
        assertFailsWith<IllegalArgumentException> { build(source = history) }
        assertFailsWith<IllegalArgumentException> { build(c = InMemoryChatCache()) }
        assertFailsWith<IllegalArgumentException> { build(o = outbox) }
        assertTrue(p.temporaryMode.not())
    }

    @Test fun the_ephemeral_source_reads_the_defaults_and_writes_nothing() = runTest {
        val real = FakeHistory()
        val s = EphemeralSource(real)
        s.chatPrefs()
        val saved = s.setChatPrefs(io.github.enricof64.eri.shared.history.ChatPrefs(showThinking = false))
        assertEquals(false, saved.showThinking)
        assertFailsWith<io.github.enricof64.eri.chat.conversation.TemporaryUnsupported> { s.createConversation(io.github.enricof64.eri.shared.history.ConversationCreate()) }
        assertFailsWith<io.github.enricof64.eri.chat.conversation.TemporaryUnsupported> { s.conversation("x") }
        assertTrue(real.created.isEmpty() && real.queries.isEmpty())
    }
}

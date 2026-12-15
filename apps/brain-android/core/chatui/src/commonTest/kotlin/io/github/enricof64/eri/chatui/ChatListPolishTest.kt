// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chatui

import io.github.enricof64.eri.chat.conversation.ReplyQuote
import io.github.enricof64.eri.shared.history.ChatAgent
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §390: the polished chat list, the agent picker, «continue as a chat» and older messages. */
@OptIn(ExperimentalCoroutinesApi::class)
class ChatListPolishTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private fun TestScope.controller(backend: ChatBackend = FixtureChatBackend(pieceDelayMs = 0, filters = true), seen: ChatSeenStore = MemoryChatSeenStore(), now: Double = 1000.0,
        agentStore: io.github.enricof64.eri.shared.history.AgentFilterStore = io.github.enricof64.eri.shared.history.MemoryAgentFilterStore()) = ChatHost(
        backend = backend, scope = scope, hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost", seenStore = seen, nowSeconds = { now }, agentFilterStore = agentStore,
    )

    private fun chat(id: String, updated: Double = 0.0, pinned: Boolean = false, running: Boolean = false) =
        HistoryConversation(id = id, updatedAt = updated, pinned = pinned, running = running)

    // ── the query ──

    @Test fun aPlainViewIsJustTheSegment() {
        val v = ChatListView(ChatListFilter.VOICE)
        assertTrue(v.isPlain)
        assertEquals(ChatListFilter.VOICE.query("x"), v.query("x"))
    }

    @Test fun scopeAndAnExtraCategoryGoIntoTheQuery() {
        val q = ChatListView(ChatListFilter.ALL, ConversationScope.SHARED, ChatCategory.WHATSAPP).query("  hi ")
        assertEquals(ConversationScope.SHARED, q.scope)
        assertEquals("whatsapp", q.categoryParam())
        assertEquals("hi", q.q)
        assertFalse(q.voice)
    }

    @Test fun anExtraCategoryReplacesTheVoiceSegment() {
        val q = ChatListView(ChatListFilter.VOICE, category = ChatCategory.API).query(null)
        assertEquals("api", q.categoryParam())
        assertFalse(q.voice)
    }

    // ── sections and dots ──

    @Test fun sectionsAppearOnlyWhenSomethingIsPinned() {
        val items = listOf(chat("a"), chat("b", pinned = true), chat("c"))
        val s = ChatListSections.of(items, searching = false)
        assertTrue(s.titled)
        assertEquals(listOf("b"), s.pinned.map { it.id })
        assertEquals(listOf("a", "c"), s.recent.map { it.id })
        assertFalse(ChatListSections.of(listOf(chat("a"), chat("c")), searching = false).titled)
        assertFalse(ChatListSections.of(items, searching = true).titled)
        assertEquals(listOf("a", "b", "c"), ChatListSections.of(items, searching = true).recent.map { it.id })
    }

    @Test fun unreadMeansChangedSinceSeenAndNotOpenOrRunning() {
        val seen = mapOf("a" to 100.0)
        assertTrue(ChatUnread.isUnread(chat("a", updated = 200.0), seen, 50.0, null))
        assertFalse(ChatUnread.isUnread(chat("a", updated = 100.0), seen, 50.0, null))
        assertFalse(ChatUnread.isUnread(chat("a", updated = 200.0), seen, 50.0, "a"))
        assertFalse(ChatUnread.isUnread(chat("a", updated = 200.0, running = true), seen, 50.0, null))
        // never seen: the baseline decides, so an upgrade does not light every row
        assertFalse(ChatUnread.isUnread(chat("z", updated = 40.0), seen, 50.0, null))
        assertTrue(ChatUnread.isUnread(chat("z", updated = 60.0), seen, 50.0, null))
    }

    @Test fun theServerCursorCountsAndTheBaselineOnlyAppliesWithoutOne() {
        val seen = mapOf("a" to 100.0)
        val c = chat("a", updated = 200.0)
        assertTrue(ChatUnread.isUnread(c, seen, 50.0, null))
        assertFalse(ChatUnread.isUnread(c.copy(seenAt = 200.0), seen, 50.0, null), "seen on another device")
        assertTrue(ChatUnread.isUnread(c.copy(seenAt = 150.0), seen, 50.0, null), "updated after it")
        assertFalse(ChatUnread.isUnread(chat("a", updated = 100.5), seen, 50.0, null), "one second of slack")
        // brand-new device (baseline now=500): the baseline hides what the server has no cursor for ...
        assertFalse(ChatUnread.isUnread(chat("n", updated = 300.0), emptyMap(), 500.0, null))
        // ... but a server cursor older than the update wins over it
        assertTrue(ChatUnread.isUnread(chat("n", updated = 300.0).copy(seenAt = 200.0), emptyMap(), 500.0, null))
    }

    private class MapStorage : KeyValueStorage {
        val m = HashMap<String, String>()
        override fun getString(key: String): String? = m[key]
        override fun putString(key: String, value: String?) { if (value == null) m.remove(key) else m[key] = value }
    }

    @Test fun theDeviceStoreKeepsSeenTimesAndTheFirstBaseline() {
        val st = MapStorage()
        val a = KeyValueChatSeenStore(st) { 500.0 }
        assertEquals(500.0, a.baseline)
        a.markSeen("x", 700.0); a.markSeen("x", 600.0)
        val b = KeyValueChatSeenStore(st) { 900.0 }
        assertEquals(500.0, b.baseline, "the baseline is the first launch, not this one")
        assertEquals(mapOf("x" to 700.0), b.all())
    }

    @Test fun theListShowsTheRunningAndTheSharedFixtureChats() = runTest {
        val c = controller(); c.refreshList(); advanceUntilIdle()
        val items = c.state.value.list.items
        assertTrue(items.first { it.id == "fx-running" }.running)
        assertTrue(items.first { it.id == "fx-shared" }.shared)
    }

    @Test fun openingAChatMarksItSeenAndBackKeepsItSeen() = runTest {
        val seen = MemoryChatSeenStore(baseline = 0.0)
        val c = controller(seen = seen, now = 5_000_000_000.0); c.refreshList(); advanceUntilIdle()
        val cv = c.state.value.list.items.first { it.id == "fx-trip" }
        assertTrue(c.isUnread(cv))
        c.open("fx-trip"); advanceUntilIdle()
        c.back(); advanceUntilIdle()
        assertFalse(c.isUnread(c.state.value.list.items.first { it.id == "fx-trip" }))
        assertEquals(5_000_000_000.0, seen.all()["fx-trip"])
    }

    @Test fun noDotsOnAHostWithoutTheLibrary() = runTest {
        val c = controller(FixtureChatBackend(pieceDelayMs = 0)); c.refreshList(); advanceUntilIdle()
        assertFalse(c.isUnread(c.state.value.list.items.first()))
    }

    // ── scope and categories ──

    @Test fun theScopeChipsNarrowTheList() = runTest {
        val c = controller(); c.refreshList(); advanceUntilIdle()
        c.setScope(ConversationScope.SHARED); advanceUntilIdle()
        assertEquals(listOf("fx-shared"), c.state.value.list.items.map { it.id })
        c.setScope(ConversationScope.MINE); advanceUntilIdle()
        assertTrue(c.state.value.list.items.none { it.shared })
        c.setScope(ConversationScope.ALL); advanceUntilIdle()
        assertTrue(c.state.value.list.items.any { it.shared })
    }

    @Test fun anExtraCategoryShowsItAndASegmentClearsIt() = runTest {
        val c = controller(); c.refreshList(); advanceUntilIdle()
        c.setCategory(ChatCategory.API); advanceUntilIdle()
        assertEquals(listOf("fx-api"), c.state.value.list.items.map { it.id })
        assertTrue(c.state.value.list.view.narrowed)
        c.setFilter(ChatListFilter.CHAT); advanceUntilIdle()
        assertNull(c.state.value.list.category)
        assertTrue(c.state.value.list.items.none { it.id == "fx-api" })
        c.setCategory(ChatCategory.API); advanceUntilIdle()
        c.setCategory(ChatCategory.API); advanceUntilIdle()   // the lit chip again clears it
        assertNull(c.state.value.list.category)
    }

    @Test fun searchRespectsTheScope() = runTest {
        val c = controller(); c.refreshList(); advanceUntilIdle()
        c.setScope(ConversationScope.SHARED); advanceUntilIdle()
        c.search("holiday"); advanceUntilIdle()
        assertEquals(listOf("fx-shared"), c.state.value.list.items.map { it.id })
        c.search("lease"); advanceUntilIdle()
        assertTrue(c.state.value.list.items.isEmpty())
    }

    // ── the agent filter (SPEC §432) ──

    @Test fun theAgentsGoIntoTheQueryAndKeepTheListAcrossSpaces() {
        val v = ChatListView(ChatListFilter.CHAT, agents = linkedSetOf("a-chef", "none"))
        assertFalse(v.isPlain)
        assertTrue(v.narrowed)
        assertTrue(v.acrossSpaces, "the agent filter travels with the list of every space")
        assertEquals(setOf("a-chef", "none"), v.query("x").agents)
        assertFalse(ChatListView(scope = ConversationScope.MINE).acrossSpaces)
        assertTrue(io.github.enricof64.eri.chatui.spaces.ChatSpaceRules.acrossSpaces(true, null, v))
    }

    @Test fun pickingAgentsNarrowsTheListKeepsItAndCombinesWithSearchAndScope() = runTest {
        val store = io.github.enricof64.eri.shared.history.MemoryAgentFilterStore()
        val c = controller(agentStore = store); c.refreshList(); advanceUntilIdle()
        assertTrue(c.state.value.list.items.size > 1)
        c.toggleAgent("a-chef"); advanceUntilIdle()
        assertEquals(listOf("fx-pinned"), c.state.value.list.items.map { it.id })
        assertEquals(setOf("a-chef"), store.load())
        c.search("shopping"); advanceUntilIdle()
        assertEquals(listOf("fx-pinned"), c.state.value.list.items.map { it.id })
        c.search("lease"); advanceUntilIdle()
        assertTrue(c.state.value.list.items.isEmpty())
        assertEquals(setOf("a-chef"), c.state.value.list.agents)
        c.search(""); advanceUntilIdle()
        c.setScope(ConversationScope.SHARED); advanceUntilIdle()
        assertTrue(c.state.value.list.items.isEmpty(), "scope and agent both apply")
        c.setScope(ConversationScope.ALL); advanceUntilIdle()
        c.toggleAgent(io.github.enricof64.eri.shared.history.AgentFilter.ASSISTANT); advanceUntilIdle()
        assertTrue(c.state.value.list.items.any { it.id == "fx-pinned" } && c.state.value.list.items.any { it.id == "fx-voice" })
        c.setAgents(emptySet()); advanceUntilIdle()
        assertTrue(store.load().isEmpty())
        assertTrue(c.state.value.list.items.size > 2)
    }

    @Test fun theChoiceIsLoadedFromTheDeviceAndAGoneAgentIsDropped() = runTest {
        val store = io.github.enricof64.eri.shared.history.MemoryAgentFilterStore(linkedSetOf("a-chef", "a-deleted"))
        val c = controller(agentStore = store)
        assertEquals(setOf("a-chef", "a-deleted"), c.state.value.list.agents)
        c.loadAgents(); advanceUntilIdle()
        assertEquals(setOf("a-chef"), c.state.value.list.agents)
        assertEquals(setOf("a-chef"), store.load())
    }

    @Test fun aServerThatIgnoresTheAgentParameterIsCutOnTheDevice() = runTest {
        val inner = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val blind = object : ChatBackend by inner {
            override suspend fun conversations(q: String?, view: ChatListView) = inner.conversations(q, view.copy(agents = emptySet()))
        }
        val c = controller(blind); c.refreshList(); advanceUntilIdle()
        c.toggleAgent("a-chef"); advanceUntilIdle()
        assertEquals(listOf("fx-pinned"), c.state.value.list.items.map { it.id })
    }

    // ── the «Agents» segment (SPEC 437) ──

    @Test fun theAgentsSegmentFiltersOnTheWholeRosterAndOtherSegmentsClearIt() = runTest {
        val store = io.github.enricof64.eri.shared.history.MemoryAgentFilterStore()
        val c = controller(agentStore = store); c.refreshList(); advanceUntilIdle()
        c.selectAgentsSegment(); advanceUntilIdle()
        assertTrue(c.state.value.list.agents.isEmpty())
        c.loadAgents(); advanceUntilIdle()
        c.selectAgentsSegment(); advanceUntilIdle()
        val all = io.github.enricof64.eri.shared.history.AgentsSegment.ids(c.agents.value)
        assertEquals(all, c.state.value.list.agents)
        assertFalse("none" in all)
        assertEquals(listOf("fx-pinned"), c.state.value.list.items.map { it.id }, "only chats held with an agent")
        // a chip narrows, the same chip again goes back to every agent
        c.tapAgentChip("a-chef"); advanceUntilIdle()
        assertEquals(setOf("a-chef"), c.state.value.list.agents)
        c.tapAgentChip("a-chef"); advanceUntilIdle()
        assertEquals(all, c.state.value.list.agents)
        // any other segment clears the agent filter (and the device copy)
        c.setFilter(ChatListFilter.VOICE); advanceUntilIdle()
        assertTrue(c.state.value.list.agents.isEmpty())
        assertTrue(store.load().isEmpty())
        assertEquals(ChatListFilter.VOICE, c.state.value.list.filter)
        c.selectAgentsSegment(); advanceUntilIdle()
        assertEquals(ChatListFilter.ALL, c.state.value.list.filter)
        c.setCategory(io.github.enricof64.eri.shared.history.ChatCategory.WHATSAPP); advanceUntilIdle()
        assertTrue(c.state.value.list.agents.isEmpty())
        // without the agents segment the chips do nothing
        c.tapAgentChip("a-chef"); advanceUntilIdle()
        assertTrue(c.state.value.list.agents.isEmpty())
    }

    private fun row(target: String) = io.github.enricof64.eri.shared.needsyou.NeedsYouItem(id = "x:1", kind = "k", title = "x",
        action = io.github.enricof64.eri.shared.needsyou.NeedsYouAction(target = target, id = "1"))

    @Test fun aNeedsYouRowThatLivesOnTheWebOpensIt() = runTest {
        val c = controller(); c.refreshList(); advanceUntilIdle()
        for ((target, url) in listOf("connector" to "https://eri.example/?settings=collegamenti", "schedule" to "https://eri.example/?settings=automazioni",
            "proactive" to "https://eri.example/?settings=proattivo", "approvals" to "https://eri.example/")) {
            c.openNeedsYou(row(target)); advanceUntilIdle()
            assertEquals(url, c.webRequest.value, target)
            c.consumeWebRequest()
        }
    }

    @Test fun aNeedsYouWebRowWithNoWebAddressTellsThePerson() = runTest {
        val inner = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(object : ChatBackend by inner { override suspend fun webUrl(): String? = null }); c.refreshList(); advanceUntilIdle()
        c.openNeedsYou(row("schedule")); advanceUntilIdle()
        assertNull(c.webRequest.value)
        assertTrue(c.state.value.list.actionError != null, "never a silent no-op")
    }

    // ── older messages ──

    private val history = FixtureChatBackend.FIXTURE_HISTORY_CHAT

    @Test fun olderPagesComeInFrontUntilTheChatIsWhole() = runTest {
        val c = controller(); c.open(history); advanceUntilIdle()
        assertEquals(40, c.state.value.conversation.messages.size)
        assertTrue(c.state.value.conversation.hasMore)
        c.loadOlder(); advanceUntilIdle()
        assertEquals(80, c.state.value.conversation.messages.size)
        c.loadOlder(); advanceUntilIdle()
        assertEquals(120, c.state.value.conversation.messages.size)
        assertFalse(c.state.value.conversation.hasMore)
        assertEquals("h1", c.state.value.conversation.messages.first().id)
        c.loadOlder(); advanceUntilIdle()           // nothing left: no change, no error
        assertEquals(120, c.state.value.conversation.messages.size)
        assertNull(c.state.value.conversation.error)
    }

    @Test fun aQuoteOfAnOldMessageIsPagedInAndFound() = runTest {
        val c = controller(); c.open(history); advanceUntilIdle()
        assertTrue(c.locateQuote("h5") is ReplyQuote.Where.LoadMore)
        var where: ReplyQuote.Where? = null
        scope.launch { where = c.revealQuote("h5") }
        advanceUntilIdle()
        val w = where
        assertTrue(w is ReplyQuote.Where.Found, "where=$w")
        assertEquals("h5", c.state.value.conversation.messages[(w as ReplyQuote.Where.Found).index].id)
    }

    @Test fun aQuoteThatIsNowhereGivesUpAfterTheLastPage() = runTest {
        val c = controller(); c.open(history); advanceUntilIdle()
        var where: ReplyQuote.Where? = null
        scope.launch { where = c.revealQuote("gone") }
        advanceUntilIdle()
        assertTrue(where is ReplyQuote.Where.Missing)
        assertEquals(120, c.state.value.conversation.messages.size)
    }

    @Test fun aHostWithoutMessageActionsDoesNotPage() = runTest {
        val c = controller(FixtureChatBackend(pieceDelayMs = 0)); c.open(history); advanceUntilIdle()
        c.loadOlder(); advanceUntilIdle()
        assertEquals(40, c.state.value.conversation.messages.size)
    }

    // ── agent picker ──

    @Test fun aChatIsSwitchedToAnAgentAndBackToTheAssistant() = runTest {
        val c = controller(); c.open("fx-trip"); advanceUntilIdle()
        assertTrue(c.supportsAgentPicker)
        c.loadAgents(); advanceUntilIdle()
        val chef = c.agents.value!!.first { it.id == "a-chef" }
        c.pickAgent(chef); advanceUntilIdle()
        assertEquals("a-chef", c.state.value.conversation.conversation?.agentId)
        c.pickAgent(null); advanceUntilIdle()
        assertNull(c.state.value.conversation.conversation?.agentId)
    }

    @Test fun aNewChatRemembersTheAgentForItsFirstMessage() = runTest {
        val c = controller(); c.newChat(); advanceUntilIdle()
        c.pickAgent(ChatAgent(id = "a-chef", name = "Chef"))
        assertEquals("a-chef", c.state.value.conversation.agentId)
        c.pickAgent(null)
        assertNull(c.state.value.conversation.agentId)
    }

    @Test fun theAgentPickerIsOffWithoutTheLibrary() = runTest {
        assertFalse(controller(FixtureChatBackend(pieceDelayMs = 0)).supportsAgentPicker)
    }

    @Test fun pickerSectionsLeaveOutHiddenAndSearchHasNoRecent() {
        val agents = listOf(
            ChatAgent(id = "1", name = "Chef", lastUsedAt = 10.0),
            ChatAgent(id = "2", name = "Coach", lastUsedAt = 20.0, description = "writing"),
            ChatAgent(id = "3", name = "Secret", hidden = true),
            ChatAgent(id = "4", name = "Old", archived = true),
        )
        val s = AgentPicker.sections(agents, "", "ERI")
        assertEquals(listOf("Chef", "Coach"), s.all.map { it.name })
        assertEquals(listOf("Coach", "Chef"), s.recent.map { it.name })
        assertTrue(s.assistant)
        val found = AgentPicker.sections(agents, "writing", "ERI")
        assertEquals(listOf("Coach"), found.all.map { it.name })
        assertTrue(found.recent.isEmpty())
        assertFalse(found.assistant)
        assertEquals("Chef", AgentPicker.nameOf("1", agents))
        assertNull(AgentPicker.nameOf("zz", agents))
    }

    // ── read-only chats ──

    @Test fun aReadOnlyApiChatCanBeContinuedAsAChat() = runTest {
        val c = controller(); c.open("fx-api"); advanceUntilIdle()
        assertFalse(c.state.value.conversation.canSend)
        assertTrue(c.state.value.conversation.canPromote)
        c.promote(); advanceUntilIdle()
        assertEquals("fx-api-chat", c.state.value.conversation.conversation?.id)
        assertTrue(c.state.value.conversation.canSend)
    }

    @Test fun aSharedReadOnlyChatHasNoPromote() = runTest {
        val c = controller(); c.open("fx-shared"); advanceUntilIdle()
        assertFalse(c.state.value.conversation.canSend)
        assertFalse(c.state.value.conversation.canPromote)
        c.promote(); advanceUntilIdle()
        assertEquals("fx-shared", c.state.value.conversation.conversation?.id)
    }
}

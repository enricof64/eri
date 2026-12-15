// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.data.ConversationBus
import io.github.enricof64.eri.chat.data.InMemoryChatCache
import io.github.enricof64.eri.chat.history.HistoryFilter
import io.github.enricof64.eri.chat.history.HistoryPaging
import io.github.enricof64.eri.chat.history.HistoryState
import io.github.enricof64.eri.chat.history.HistoryViewModel
import io.github.enricof64.eri.shared.history.CategoryCounts
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.ConversationScope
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
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class HistoryViewModelTest {

    private val history = FakeHistory()
    private val cache = InMemoryChatCache()
    private val bus = ConversationBus()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun vm() = HistoryViewModel(history, cache, bus, { it.message ?: "error" }, searchDebounceMs = 0)

    private fun seed() {
        history.conversations["c1"] = conv("c1", 10.0)
        history.conversations["c2"] = conv("c2", 20.0, pinned = true)
        history.conversations["c3"] = conv("c3", 30.0)
        history.conversations["c4"] = conv("c4", 40.0)
        history.conversations["c5"] = conv("c5", 50.0)
        history.conversations["as"] = conv("as", 60.0, channel = "assist")
        history.conversations["wa"] = conv("wa", 70.0, channel = "whatsapp")
    }

    @Test fun recentsShowEveryCategoryAndPagesFollowTheCursor() = runTest {
        seed()
        val v = vm()
        assertNull(v.state.value.filter.category)
        assertTrue(history.queries.all { it.categories.isEmpty() }, "no category = all of them")
        assertEquals(listOf("c2"), v.state.value.pinned.map { it.id })
        assertEquals(listOf("wa", "as"), v.state.value.items.map { it.id })
        repeat(4) { v.loadMore() }
        assertEquals(listOf("wa", "as", "c5", "c4", "c3", "c1"), v.state.value.items.map { it.id }, "pinned c2 only in its section, no duplicates")
        assertNull(v.state.value.nextBefore)
        // the filter chip narrows it to one category
        v.setCategory(ChatCategory.CHAT)
        assertEquals(setOf(ChatCategory.CHAT), history.queries.last().categories)
        assertEquals(listOf("c5", "c4"), v.state.value.items.map { it.id })
    }

    @Test fun unreadDotsFollowTheLastSeenTimes() = runTest {
        seed()
        val seen = io.github.enricof64.eri.chat.history.MemorySeenStore(baseline = 35.0)
        val v = HistoryViewModel(history, cache, bus, { it.message ?: "error" }, searchDebounceMs = 0, seenStore = seen)
        val s = v.state.value
        val byId = history.conversations
        assertTrue(s.unread(byId.getValue("c5"), openId = null), "changed after the baseline")
        assertFalse(s.unread(byId.getValue("c3"), openId = null), "older than the first launch: seen")
        assertFalse(s.unread(byId.getValue("c5"), openId = "c5"), "the open one never has a dot")
        assertFalse(s.unread(byId.getValue("c5").copy(running = true), openId = null), "running shows its own dot")
        v.markSeen("c5", 50.0)
        assertFalse(v.state.value.unread(byId.getValue("c5"), openId = null))
        assertEquals(50.0, seen.all()["c5"])
        bus.updated(conv("c5", 80.0))
        val c5 = v.state.value.items.first { it.id == "c5" }
        assertTrue(v.state.value.unread(c5, openId = null), "a new answer brings the dot back")
    }

    // ── SPEC §16.10: the seen cursor is the server's, shared by every device ──

    private fun seenVm(seen: io.github.enricof64.eri.chat.history.SeenStore) =
        HistoryViewModel(history, cache, bus, { it.message ?: "error" }, searchDebounceMs = 0, seenStore = seen, seenSyncDelayMs = 0)

    @Test fun aServerCursorWinsOverTheFirstRunBaselineAndALaterUpdateBringsTheDotBack() = runTest {
        history.pageSize = 10
        history.conversations["a"] = conv("a", 100.0).copy(seenAt = 150.0)   // opened on the other device after its last update
        history.conversations["b"] = conv("b", 100.0)                        // no cursor
        history.conversations["c"] = conv("c", 300.0).copy(seenAt = 150.0)   // updated after the other device looked
        val v = seenVm(io.github.enricof64.eri.chat.history.MemorySeenStore(baseline = 50.0))
        val s = v.state.value
        val byId = (s.pinned + s.items).associateBy { it.id }
        assertFalse(s.unread(byId.getValue("a"), openId = null), "seen on the phone: not unread here")
        assertTrue(s.unread(byId.getValue("b"), openId = null), "no cursor: the local baseline rule")
        assertTrue(s.unread(byId.getValue("c"), openId = null), "something new arrived after the other device looked")
    }

    @Test fun openingAChatSendsTheCursorOnceAndASecondListNeverEchoesAnythingBack() = runTest {
        history.conversations["a"] = conv("a", 100.0)
        history.conversations["z"] = conv("z", 100.0).copy(seenAt = 900.0)
        val v = seenVm(io.github.enricof64.eri.chat.history.MemorySeenStore(baseline = 0.0))
        assertTrue(history.seenPosts.isEmpty(), "a list alone marks nothing")
        v.markSeen("a", 120.0)
        v.markSeen("a", 120.0)
        v.markSeen("a", 110.0)
        assertEquals(listOf("a" to 120.0), history.seenPosts)
        v.refresh()
        assertEquals(listOf("a" to 120.0), history.seenPosts.take(1), "the cursor brought by the list is not posted back")
        assertTrue(history.seenPosts.none { it.first == "z" })
    }

    @Test fun aMarkMadeOfflineGoesUpWhenTheNextListArrives() = runTest {
        history.conversations["a"] = conv("a", 100.0)
        val v = seenVm(io.github.enricof64.eri.chat.history.MemorySeenStore(baseline = 0.0))
        history.offline = true
        v.markSeen("a", 120.0)
        assertTrue(history.seenPosts.isEmpty())
        history.offline = false
        v.refresh()
        assertEquals(listOf("a" to 120.0), history.seenPosts)
    }

    @Test fun aServerWithoutTheRouteIsLeftAlone() = runTest {
        history.conversations["a"] = conv("a", 100.0)
        history.seenStatus = 405
        val v = seenVm(io.github.enricof64.eri.chat.history.MemorySeenStore(baseline = 0.0))
        v.markSeen("a", 120.0)
        history.seenStatus = null
        v.markSeen("a", 130.0)
        assertTrue(history.seenPosts.isEmpty(), "no retries against a server that has no such route")
        assertTrue(v.state.value.seen["a"] == 130.0, "the local mark still works")
    }

    @Test fun theListTellsTheDrawerWhichConversationsAreStillUnreadAndSeenOnesClearTheirNotification() = runTest {
        seed()
        history.pageSize = 10
        val seen = io.github.enricof64.eri.chat.history.MemorySeenStore(baseline = 35.0)
        val listed = mutableListOf<Pair<Set<String>, Set<String>>>()
        val looked = mutableListOf<String>()
        val v = HistoryViewModel(history, cache, bus, { it.message ?: "error" }, searchDebounceMs = 0, seenStore = seen,
            onListed = { known, unread -> listed += known to unread }, onSeen = { looked += it })
        val (known, unread) = listed.last()
        assertTrue("c5" in known && "c3" in known, "every listed conversation is known")
        assertEquals(setOf("c4", "c5", "as", "wa"), unread, "c3 and older were seen before the baseline: their notification is stale")
        v.markSeen("c5", 50.0)
        assertEquals(listOf("c5"), looked, "looking at a conversation clears its own notification")
        // a new answer lands on the list: unread again, nothing asks to clear it
        bus.updated(conv("c3", 90.0))
        assertTrue("c3" in listed.last().second)
    }

    @Test fun rowKindsTellWhereAConversationComesFrom() {
        val k = io.github.enricof64.eri.chat.history.Unread::kind
        assertEquals(io.github.enricof64.eri.chat.history.RowKind.CHAT, k(conv("a")))
        assertEquals(io.github.enricof64.eri.chat.history.RowKind.PROJECT, k(conv("b", projectId = "p1")))
        assertEquals(io.github.enricof64.eri.chat.history.RowKind.WHATSAPP, k(conv("c", channel = "whatsapp")))
        assertEquals(io.github.enricof64.eri.chat.history.RowKind.ASSISTANT, k(conv("d", channel = "assist")))
        assertEquals(io.github.enricof64.eri.chat.history.RowKind.IMPORTED, k(conv("e", category = "imported")))
        assertEquals(io.github.enricof64.eri.chat.history.RowKind.CODE, k(conv("f", category = "code")), "ERI Code sessions are not voice chats")
        assertEquals(io.github.enricof64.eri.chat.history.RowKind.CODE, k(conv("g", channel = "code")))
    }

    @Test fun categoryTabsFilterAlsoOnServersThatIgnoreTheParameter() = runTest {
        seed()
        history.legacy = true
        val v = vm()
        v.setCategory(ChatCategory.CHAT)
        assertTrue(v.state.value.items.none { it.id == "as" || it.id == "wa" })
        v.setCategory(ChatCategory.WHATSAPP)
        assertEquals(listOf("wa"), v.state.value.items.map { it.id })
        v.setCategory(ChatCategory.ASSISTANT)
        assertEquals(listOf("as"), v.state.value.items.map { it.id })
    }

    @Test fun theAgentFilterNarrowsTheListIsSentAndSurvivesInTheStore() = runTest {
        history.conversations["a1"] = conv("a1", 10.0, agentId = "ag_chef")
        history.conversations["a2"] = conv("a2", 20.0, agentId = "ag_posta")
        history.conversations["a3"] = conv("a3", 30.0)
        val mem = HashMap<String, String>()
        val kv = object : io.github.enricof64.eri.shared.profile.KeyValueStorage {
            override fun getString(key: String) = mem[key]
            override fun putString(key: String, value: String?) { if (value == null) mem.remove(key) else mem[key] = value }
        }
        fun withStore() = HistoryViewModel(history, cache, bus, { it.message ?: "error" }, searchDebounceMs = 0,
            agentFilterStore = io.github.enricof64.eri.shared.history.KeyValueAgentFilterStore(kv))
        history.pageSize = 10
        val v = withStore()
        assertEquals(3, v.state.value.items.size)
        v.toggleAgent("ag_chef")
        assertEquals(setOf("ag_chef"), history.queries.last().agents)
        assertEquals(listOf("a1"), v.state.value.items.map { it.id })
        v.toggleAgent(io.github.enricof64.eri.shared.history.AgentFilter.ASSISTANT)
        assertEquals(listOf("a3", "a1"), v.state.value.items.map { it.id })
        // combines with a search
        v.setQuery("Conversation a3")
        assertEquals(setOf("ag_chef", "none"), history.queries.last().agents)
        assertEquals("Conversation a3", history.queries.last().q)
        v.setQuery("")
        // a new view model on the same device starts with the choice kept
        assertEquals(setOf("ag_chef", "none"), withStore().state.value.filter.agents)
        // a gone agent leaves the filter (and the store)
        v.dropGoneAgents(setOf("ag_posta"))
        assertEquals(setOf("none"), v.state.value.filter.agents)
        assertEquals(setOf("none"), withStore().state.value.filter.agents)
        v.setAgents(emptySet())
        assertTrue(mem.isEmpty())
        assertEquals(3, v.state.value.items.size)
    }

    @Test fun theAgentsSegmentShowsOnlyAgentChatsAndAnotherSegmentClearsIt() = runTest {
        history.conversations["a1"] = conv("a1", 10.0, agentId = "ag_chef")
        history.conversations["a2"] = conv("a2", 20.0, agentId = "ag_posta")
        history.conversations["a3"] = conv("a3", 30.0)
        history.pageSize = 10
        val v = vm()
        v.selectSegment(null, setOf("ag_chef", "ag_posta"))
        assertEquals(setOf("ag_chef", "ag_posta"), history.queries.last().agents)
        assertEquals(setOf("a1", "a2"), v.state.value.items.map { it.id }.toSet())
        // narrowing to one chip and back to every agent
        v.setAgents(setOf("ag_chef"))
        assertEquals(listOf("a1"), v.state.value.items.map { it.id })
        v.setAgents(setOf("ag_chef", "ag_posta"))
        assertEquals(2, v.state.value.items.size)
        // any other segment clears the agent filter
        v.selectSegment(null, emptySet())
        assertEquals(emptySet(), v.state.value.filter.agents)
        assertEquals(3, v.state.value.items.size)
    }

    @Test fun theAgentFilterAlsoCutsRowsOfAServerThatIgnoresIt() = runTest {
        history.legacy = true
        history.pageSize = 10
        history.conversations["a1"] = conv("a1", 10.0, agentId = "ag_chef")
        history.conversations["a3"] = conv("a3", 30.0)
        val v = vm()
        v.toggleAgent("ag_chef")
        assertEquals(listOf("a1"), v.state.value.items.map { it.id })
        // offline with an agent view never seen online: the plain copy, cut here
        history.offline = true
        val off = vm().also { it.toggleAgent("ag_chef") }
        assertTrue(off.state.value.offline)
        assertEquals(listOf("a1"), off.state.value.items.map { it.id })
    }

    @Test fun countsComeFromTheServerWhenAvailable() = runTest {
        history.counts = CategoryCounts(mapOf("chat" to 12, "assistant" to 3, "whatsapp" to 1))
        val v = vm()
        val counts = v.state.value.counts!!
        assertEquals(12, counts[ChatCategory.CHAT])
        assertEquals(0, counts[ChatCategory.API])
        history.counts = null
        assertNull(vm().state.value.counts, "older servers: tabs without counts")
    }

    @Test fun offlineFallsBackToTheSavedList() = runTest {
        seed()
        vm() // online: saves the first page
        history.offline = true
        val v = vm()
        assertTrue(v.state.value.offline)
        assertTrue(v.state.value.items.isNotEmpty())
    }

    @Test fun aSearchWithNoConnectionReadsTheSavedListOnlyWhereAskedTo() = runTest {
        seed()
        vm() // online: saves the first page
        history.offline = true
        val title = "Conversation wa"  // one of the rows of the saved first page
        val plain = vm()
        plain.setQuery(title)
        assertTrue(plain.state.value.error != null, "as before: a search fails without the copy")
        val withCopy = HistoryViewModel(history, cache, bus, { it.message ?: "error" }, searchDebounceMs = 0, searchOffline = true)
        withCopy.setQuery(title)
        assertTrue(withCopy.state.value.offline && withCopy.state.value.error == null)
        assertTrue(withCopy.state.value.items.all { it.title.contains(title, ignoreCase = true) || it.preview.contains(title, ignoreCase = true) })
        assertTrue(withCopy.state.value.items.isNotEmpty(), "the saved copy holds it")
    }

    @Test fun changesFromTheConversationMoveItToTheTop() = runTest {
        seed()
        val v = vm()
        bus.updated(conv("c4", 99.0, title = "Renamed"))
        assertEquals("c4", v.state.value.items.first().id)
        assertEquals("Renamed", v.state.value.items.first().title)
        bus.updated(conv("c5", 100.0, archived = true))
        assertTrue(v.state.value.items.none { it.id == "c5" }, "archived leaves the live list")
        bus.deleted("c4")
        assertTrue(v.state.value.items.none { it.id == "c4" })
    }

    @Test fun pinArchiveRenameMoveGoThroughPatch() = runTest {
        seed()
        val v = vm()
        val c = history.conversations.getValue("c3")
        v.setPinned(c, true)
        v.setArchived(c, true)
        v.rename(c, "  Holiday plan ")
        v.moveToProject(c, "p1")
        v.moveToProject(c, null)
        val p = history.patches.map { it.second }
        assertEquals(true, p[0].pinned)
        assertEquals(true, p[1].archived)
        assertEquals("Holiday plan", p[2].title)
        assertEquals(io.github.enricof64.eri.shared.history.ProjectTarget.Into("p1"), p[3].project)
        assertEquals(io.github.enricof64.eri.shared.history.ProjectTarget.None, p[4].project)
    }

    @Test fun searchAndScopeAreSent() = runTest {
        seed()
        val v = vm()
        v.setScope(ConversationScope.SHARED)
        v.setQuery("garden")
        val q = history.queries.last()
        assertEquals("garden", q.q)
        assertEquals(ConversationScope.SHARED, q.scope)
    }

    // ── pure paging ─────────────────────────────────────────────────────────

    @Test fun appendDropsDuplicates() {
        val a = listOf(conv("1", 3.0), conv("2", 2.0))
        assertEquals(listOf("1", "2", "3"), HistoryPaging.append(a, listOf(conv("2", 2.0), conv("3", 1.0))).map { it.id })
    }

    @Test fun visibleRespectsScopeArchiveAndProject() {
        val rows = listOf(conv("mine"), conv("fam", shared = true), conv("old", archived = true), conv("proj", projectId = "p1"))
        assertEquals(listOf("mine", "proj"), HistoryPaging.visible(rows, HistoryFilter(scope = ConversationScope.MINE)).map { it.id })
        assertEquals(listOf("fam"), HistoryPaging.visible(rows, HistoryFilter(scope = ConversationScope.SHARED)).map { it.id })
        assertEquals(listOf("old"), HistoryPaging.visible(rows, HistoryFilter(archived = true)).map { it.id })
        assertEquals(listOf("proj"), HistoryPaging.visible(rows, HistoryFilter(projectId = "p1")).map { it.id })
    }

    @Test fun upsertKeepsSearchOrder() {
        val s = HistoryState(filter = HistoryFilter(query = "x"), items = listOf(conv("a", 1.0), conv("b", 2.0)))
        val after = HistoryPaging.upsert(s, conv("b", 9.0, title = "New"))
        assertEquals(listOf("a", "b"), after.items.map { it.id })
        assertEquals("New", after.items[1].title)
    }

    @Test fun cacheKeyDependsOnTheView() {
        assertTrue(HistoryFilter().cacheKey != HistoryFilter(category = ChatCategory.WHATSAPP).cacheKey)
        assertTrue(HistoryFilter().cacheKey != HistoryFilter(archived = true).cacheKey)
    }

    @Test fun deletedChatsGoToTheTrashAndComeBack() = runTest {
        seed()
        val v = vm()
        v.delete(history.conversations.getValue("c5"))
        assertTrue("c5" !in v.state.value.items.map { it.id })
        v.loadTrash()
        assertEquals(listOf("c5"), v.trash.value.items.map { it.id })
        assertEquals(30, v.trash.value.retentionDays)
        v.restore(v.trash.value.items.single())
        assertTrue(v.trash.value.items.isEmpty())
        assertTrue("c5" in history.conversations)
        v.delete(history.conversations.getValue("c4"))
        v.delete(history.conversations.getValue("c3"))
        v.loadTrash()
        v.purge(v.trash.value.items.first { it.id == "c4" })
        assertEquals(listOf("c3"), v.trash.value.items.map { it.id })
        v.emptyTrash()
        assertTrue(v.trash.value.items.isEmpty() && v.trash.value.loaded)
        assertTrue("c3" !in history.conversations && "c4" !in history.conversations)
    }

    @Test fun daysLeftBeforeThePurge() {
        assertEquals(30, io.github.enricof64.eri.shared.history.daysLeft(30 * 86400.0, 0.0))
        assertEquals(2, io.github.enricof64.eri.shared.history.daysLeft(1.5 * 86400, 0.0))
        assertEquals(0, io.github.enricof64.eri.shared.history.daysLeft(10.0, 20.0))
        assertNull(io.github.enricof64.eri.shared.history.daysLeft(null, 0.0))
    }

    @Test fun convertPreviewsAndCommitsWithPlanId() = runTest {
        val p = io.github.enricof64.eri.shared.history.HistoryProject("f1", "MyFolder")
        val targets = listOf(
            io.github.enricof64.eri.shared.spaces.Space("ws1", "work", "Acme", role = "owner"),
            io.github.enricof64.eri.shared.spaces.Space("ws2", "work", "Example Corp", role = "admin"),
        )
        val v = vm()
        v.startConvert(p, targets)
        assertNull(v.state.value.convert?.preview, "two targets: nothing previewed before a choice")
        assertTrue(history.converts.isEmpty())

        v.setConvertTarget("ws1")
        assertEquals(1, history.converts.size)
        assertTrue(history.converts.last().second.dryRun, "the preview is a dry run")
        assertEquals("plan-1", v.state.value.convert?.preview?.planId)

        v.setConvertShare(true)
        assertEquals(2, history.converts.size)
        assertTrue(history.converts.last().second.shareChats)

        v.confirmConvert()
        val commit = history.converts.last()
        assertFalse(commit.second.dryRun, "the commit is not a dry run")
        assertEquals("plan-1", commit.second.planId, "the commit carries the preview's plan id")
        assertEquals("ws1", commit.second.targetSpaceId)
        assertNull(v.state.value.convert, "the dialog closes after the conversion")
    }

    @Test fun convertWithOneTargetPreviewsAtOnce() = runTest {
        val v = vm()
        v.startConvert(io.github.enricof64.eri.shared.history.HistoryProject("f1", "MyFolder"),
            listOf(io.github.enricof64.eri.shared.spaces.Space("ws1", "work", "Acme", role = "owner")))
        assertEquals(1, history.converts.size)
        assertEquals("ws1", v.state.value.convert?.targetId)
        v.cancelConvert()
        assertNull(v.state.value.convert)
    }

    @Test fun convertErrorKeepsDialogAndMessage() = runTest {
        history.offline = true
        val p = io.github.enricof64.eri.shared.history.HistoryProject("f1", "MyFolder")
        val targets = listOf(io.github.enricof64.eri.shared.spaces.Space("s1", "work", "Space One"))
        val v = vm()
        v.startConvert(p, targets)
        v.setConvertTarget("s1")
        assertFalse(v.state.value.convert?.error.isNullOrEmpty(), "error shows when offline")
        assertNull(v.state.value.convert?.preview, "no preview when errored")
        assertFalse(v.state.value.convert?.done ?: true, "dialog stays open")
    }

    @Test fun mergePreviewsAndCommitsWithPlanId() = runTest {
        val p = io.github.enricof64.eri.shared.history.HistoryProject("f1", "MyFolder")
        val targets = listOf(
            io.github.enricof64.eri.shared.history.HistoryProject("wf1", "WorkFolder1", managed = true, spaceId = "ws1", brainProjectId = "bp1"),
            io.github.enricof64.eri.shared.history.HistoryProject("wf2", "WorkFolder2", managed = true, spaceId = "ws2", brainProjectId = "bp2"),
        )
        val v = vm()
        v.startMerge(p, targets)
        assertNull(v.state.value.merge?.preview, "two targets: nothing previewed before a choice")
        assertTrue(history.merges.isEmpty())

        v.setMergeTarget("wf1")
        assertEquals(1, history.merges.size)
        assertTrue(history.merges.last().second.dryRun, "the preview is a dry run")
        assertEquals("plan-merge-1", v.state.value.merge?.preview?.planId)

        v.setMergeShare(true)
        assertEquals(2, history.merges.size)
        assertTrue(history.merges.last().second.shareChats)

        v.confirmMerge()
        val commit = history.merges.last()
        assertFalse(commit.second.dryRun, "the commit is not a dry run")
        assertEquals("plan-merge-1", commit.second.planId, "the commit carries the preview's plan id")
        assertEquals("ws1", commit.second.targetSpaceId)
        assertEquals("bp1", commit.second.targetProjectId, "the target is the ERI Work project, not its chat folder")
        assertNull(v.state.value.merge, "the dialog closes after the merge")
    }

    @Test fun mergeWithOneTargetPreviewsAtOnce() = runTest {
        val v = vm()
        v.startMerge(io.github.enricof64.eri.shared.history.HistoryProject("f1", "MyFolder"),
            listOf(io.github.enricof64.eri.shared.history.HistoryProject("wf1", "WorkFolder", managed = true, spaceId = "ws1")))
        assertEquals(1, history.merges.size)
        assertEquals("wf1", v.state.value.merge?.targetId)
        v.cancelMerge()
        assertNull(v.state.value.merge)
    }

    @Test fun mergeErrorKeepsDialogAndMessage() = runTest {
        history.offline = true
        val p = io.github.enricof64.eri.shared.history.HistoryProject("f1", "MyFolder")
        val targets = listOf(io.github.enricof64.eri.shared.history.HistoryProject("wf1", "WorkFolder", managed = true, spaceId = "ws1"))
        val v = vm()
        v.startMerge(p, targets)
        v.setMergeTarget("wf1")
        assertFalse(v.state.value.merge?.error.isNullOrEmpty(), "error shows when offline")
        assertNull(v.state.value.merge?.preview, "no preview when errored")
        assertFalse(v.state.value.merge == null, "dialog stays open")
    }
}

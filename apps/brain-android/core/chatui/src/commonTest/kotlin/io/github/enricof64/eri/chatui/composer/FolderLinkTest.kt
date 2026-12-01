// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.composer

import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.shared.history.FolderItem
import io.github.enricof64.eri.shared.history.FolderListing
import io.github.enricof64.eri.shared.history.FolderProvider
import io.github.enricof64.eri.shared.history.KnowledgeFolder
import io.github.enricof64.eri.shared.model.ClientMessage
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceTimeBy
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class FolderLinkTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private val ncOnly = listOf(FolderProvider(KnowledgeFolder.PROVIDER_NEXTCLOUD, true))

    private fun listing(path: String, vararg names: String, configured: Boolean = true, providers: List<FolderProvider> = ncOnly) = FolderListing(
        provider = KnowledgeFolder.PROVIDER_NEXTCLOUD, configured = configured, path = path,
        parent = if (path == "/") null else "/", folders = names.map { FolderItem(it, (if (path == "/") "" else path) + "/" + it) }, providers = providers,
    )

    private fun TestScope.link(calls: MutableList<String> = mutableListOf(), done: (List<KnowledgeFolder>) -> Unit = {}) = FolderLink(
        scope, load = { _, path, q, _ -> calls += "$path|$q"; if (q != null) listing("/", "Contracts") else if (path == "/") listing("/", "Docs", "Work") else listing(path!!, "Sub") },
        describe = { it.message ?: "failed" }, onDone = done,
    )

    @Test fun opensAtTheRootAndListsTheSubFolders() = runTest {
        val l = link()
        l.open(null, emptyList())
        assertTrue(l.state.value!!.loading)
        advanceUntilIdle()
        assertEquals(listOf("Docs", "Work"), l.state.value!!.folders.map { it.name })
    }

    @Test fun browseChooseUpAndDoneHandOverTheSelection() = runTest {
        var got: List<KnowledgeFolder>? = null
        val l = link(done = { got = it })
        l.open(null, emptyList()); advanceUntilIdle()
        l.browse("/Docs"); advanceUntilIdle()
        assertEquals("/Docs", l.state.value!!.path)
        l.choose(); advanceUntilIdle()
        l.up(); advanceUntilIdle()
        l.choose("/Work")
        assertEquals(listOf("/Docs", "/Work"), l.state.value!!.selected.map { it.path })
        l.remove(KnowledgeFolder(KnowledgeFolder.PROVIDER_NEXTCLOUD, "/Docs"))
        l.done()
        assertNull(l.state.value, "closed")
        assertEquals(listOf("/Work"), got!!.map { it.path })
    }

    @Test fun searchWaitsABeatThenAsksTheServerAndBlankGoesBack() = runTest {
        val calls = mutableListOf<String>()
        val l = link(calls)
        l.open(null, emptyList()); advanceUntilIdle()
        calls.clear()
        l.search("contr")
        advanceTimeBy(100)
        assertTrue(calls.isEmpty(), "debounced")
        advanceUntilIdle()
        assertEquals(listOf("/|contr"), calls)
        assertEquals(listOf("Contracts"), l.state.value!!.folders.map { it.name })
        l.search("")
        advanceUntilIdle()
        assertEquals("", l.state.value!!.query)
    }

    @Test fun aFailedListingShowsTheMessage() = runTest {
        val l = FolderLink(scope, load = { _, _, _, _ -> error("down") }, describe = { "no network" }, onDone = {})
        l.open(null, emptyList()); advanceUntilIdle()
        assertEquals("no network", l.state.value!!.error)
    }

    @Test fun anUnconnectedSourceSaysSoInsteadOfListing() = runTest {
        val l = FolderLink(scope, load = { _, _, _, _ -> listing("/", configured = false, providers = listOf(FolderProvider(KnowledgeFolder.PROVIDER_NEXTCLOUD, false))) }, describe = { "x" }, onDone = {})
        l.open(null, emptyList()); advanceUntilIdle()
        assertEquals(false, l.state.value!!.configured)
    }

    @Test fun atMostFiveFolders() = runTest {
        val l = link()
        l.open(null, (1..5).map { KnowledgeFolder(KnowledgeFolder.PROVIDER_NEXTCLOUD, "/f$it") }); advanceUntilIdle()
        l.choose("/Work")
        assertEquals(5, l.state.value!!.selected.size)
    }

    private class Backend(val patched: MutableList<List<KnowledgeFolder>>) : ChatBackend by FixtureChatBackend(pieceDelayMs = 0) {
        private val inner = FixtureChatBackend(pieceDelayMs = 0)
        override suspend fun create() = inner.create()
        override suspend fun create(body: io.github.enricof64.eri.shared.history.ConversationCreate): io.github.enricof64.eri.shared.history.HistoryConversation {
            body.knowledgeFolders?.let { patched += it }
            return inner.create(body)
        }
        override suspend fun patch(id: String, patch: io.github.enricof64.eri.shared.history.ConversationPatch): io.github.enricof64.eri.shared.history.HistoryConversation {
            patch.knowledgeFolders?.let { patched += it }
            return inner.patch(id, patch)
        }
        override suspend fun connect(hello: ClientMessage.Hello) = inner.connect(hello)
    }

    private fun TestScope.controller(b: ChatBackend) = ChatHost(b, scope, { ClientMessage.Hello(deviceId = "d", appVersion = "1") }, { "e" }, "lost", newTurnId = { "t1" })

    @Test fun foldersPickedBeforeTheFirstMessageAreLinkedWhenTheChatIsCreated() = runTest {
        val patched = mutableListOf<List<KnowledgeFolder>>()
        val c = controller(Backend(patched))
        c.newChat()
        val f = listOf(KnowledgeFolder(KnowledgeFolder.PROVIDER_NEXTCLOUD, "/Docs"))
        c.setFolders(f)
        assertEquals(f, c.newChatFolders.value)
        assertTrue(patched.isEmpty(), "nothing on the server yet")
        assertTrue(c.send("hello"))
        advanceUntilIdle()
        assertEquals(listOf(f), patched)
        assertTrue(c.newChatFolders.value.isEmpty())
    }

    @Test fun foldersOfAnOpenChatArePatchedAndUpdateTheChat() = runTest {
        val patched = mutableListOf<List<KnowledgeFolder>>()
        val c = controller(Backend(patched))
        c.open(FixtureChatBackend.FIXTURE_LONG_CHAT); advanceUntilIdle()
        val f = listOf(KnowledgeFolder(KnowledgeFolder.PROVIDER_NEXTCLOUD, "/Work"))
        c.setFolders(f); advanceUntilIdle()
        assertEquals(listOf(f), patched)
        assertEquals(f, c.state.value.conversation.conversation!!.knowledgeFolders)
        c.setFolders(emptyList()); advanceUntilIdle()
        assertTrue(c.state.value.conversation.conversation!!.knowledgeFolders.isEmpty())
    }
}

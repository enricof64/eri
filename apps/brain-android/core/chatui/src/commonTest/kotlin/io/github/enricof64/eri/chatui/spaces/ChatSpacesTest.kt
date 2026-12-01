// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chatui.spaces

import io.github.enricof64.eri.chat.conversation.Role
import io.github.enricof64.eri.chatui.ChatBackend
import io.github.enricof64.eri.chatui.ChatHost
import io.github.enricof64.eri.chatui.ChatListFilter
import io.github.enricof64.eri.chatui.ChatListView
import io.github.enricof64.eri.chatui.FixtureChatBackend
import io.github.enricof64.eri.chatui.focus.ChatFocus
import io.github.enricof64.eri.chatui.focus.MemoryFocusStore
import io.github.enricof64.eri.shared.history.ChatCategory
import io.github.enricof64.eri.shared.history.CodeLink
import io.github.enricof64.eri.shared.history.ConversationScope
import io.github.enricof64.eri.shared.history.HistoryConversation
import io.github.enricof64.eri.shared.history.HistoryProject
import io.github.enricof64.eri.shared.history.SpaceRef
import io.github.enricof64.eri.shared.model.ClientMessage
import io.github.enricof64.eri.shared.spaces.SpaceRules
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.SupervisorJob
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.AfterTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNotNull
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §404: work spaces and focus mode in ERI Chat on iOS. */
@OptIn(ExperimentalCoroutinesApi::class)
class ChatSpacesTest {
    private val job = SupervisorJob()
    private val TestScope.scope get() = CoroutineScope(StandardTestDispatcher(testScheduler) + job)
    @AfterTest fun stop() { job.cancel() }

    private val ws = FIXTURE_WORK_SPACE
    private fun work(id: String, visibility: String? = "project", category: String? = null, code: CodeLink? = null) =
        HistoryConversation(id = id, spaceId = ws, space = SpaceRef(ws, "Acme"), visibility = visibility, category = category, code = code)

    private fun TestScope.controller(backend: ChatBackend = FixtureChatBackend(pieceDelayMs = 0, filters = true), focus: MemoryFocusStore? = null) = ChatHost(
        backend = backend, scope = scope, hello = { ClientMessage.Hello(deviceId = "dev", appVersion = "1") },
        describe = { it.message ?: "failed" }, connectionLost = "lost", focusStore = focus,
    )

    // ── the rules ──

    @Test fun theFixtureSpaceIsOneTheRealIdRulesAccept() {
        assertTrue(SpaceRules.isWorkId(FIXTURE_WORK_SPACE), "a fixture id the rules reject would render everything as personal")
    }

    @Test fun aRowBelongsToTheSpaceItNames() {
        assertEquals(ws, ChatSpaceRules.spaceOf(work("a")))
        assertNull(ChatSpaceRules.spaceOf(HistoryConversation(id = "p")))
        // a malformed id is never taken for a space
        assertNull(ChatSpaceRules.spaceOf(HistoryConversation(id = "x", spaceId = "ws_nope")))
        assertEquals(ws, ChatSpaceRules.spaceOf(HistoryProject(id = "f", spaceId = ws)))
    }

    @Test fun onlyAWorkChatCanBePrivate() {
        assertTrue(ChatSpaceRules.isPrivate(work("a", visibility = "private")))
        assertFalse(ChatSpaceRules.isPrivate(work("a", visibility = "project")))
        assertFalse(ChatSpaceRules.isPrivate(HistoryConversation(id = "p", visibility = "private")))
    }

    @Test fun theCrossSpaceListOnlyAnswersAPlainList() {
        val plain = ChatListView(ChatListFilter.ALL)
        assertTrue(ChatSpaceRules.acrossSpaces(true, null, plain))
        assertTrue(ChatSpaceRules.acrossSpaces(true, "  ", plain))
        assertFalse(ChatSpaceRules.acrossSpaces(true, "lease", plain), "a search stays in the person's own space")
        assertFalse(ChatSpaceRules.acrossSpaces(true, null, ChatListView(scope = ConversationScope.SHARED)))
        assertFalse(ChatSpaceRules.acrossSpaces(true, null, ChatListView(category = ChatCategory.API)))
        assertFalse(ChatSpaceRules.acrossSpaces(false, null, plain), "no work space = the list as before")
    }

    @Test fun aWorkCodeSessionIsLeftOutOfTheList() {
        val rows = listOf(work("chat"), work("code", category = "code", code = CodeLink(sessionId = "s")), HistoryConversation(id = "pcode", channel = "code", code = CodeLink(sessionId = "p")))
        assertEquals(listOf("chat", "pcode"), ChatSpaceRules.visible(rows).map { it.id })
    }

    @Test fun theSpaceChipNarrowsTheList() {
        val w = work("w")
        val p = HistoryConversation(id = "p")
        assertTrue(ChatSpaceRules.matches(w, null) && ChatSpaceRules.matches(p, null))
        assertEquals(listOf("p"), listOf(w, p).filter { ChatSpaceRules.matches(it, ChatSpaceRules.PERSONAL) }.map { it.id })
        assertEquals(listOf("w"), listOf(w, p).filter { ChatSpaceRules.matches(it, ws) }.map { it.id })
    }

    @Test fun aWorkChatAsksForItsFolderAndItsVisibility() {
        val shared = ChatSpaceRules.create("f1", "agent", private = false)
        assertEquals("project", shared.visibility)
        assertEquals("f1", shared.projectId)
        assertEquals("private", ChatSpaceRules.create("f1", null, private = true).visibility)
    }

    @Test fun theMovePickerGroupsEverySpaceUnderItsHeader() {
        val projects = listOf(HistoryProject(id = "a", name = "Casa"), HistoryProject(id = "b", spaceId = ws, name = "Acme"), HistoryProject(id = "c", space = SpaceRef(ws, "Lavoro"), name = "Beta"))
        val g = ChatSpaceRules.groups(projects, "Personal", { "Work: $it" }) { if (it == ws) "Lavoro" else null }
        assertEquals(listOf("Personal", "Work: Lavoro"), g.map { it.title })
        assertEquals(listOf(listOf("a"), listOf("b", "c")), g.map { grp -> grp.projects.map { it.id } })
        assertTrue(ChatSpaceRules.headersShown(g))
        // only Personal: no headers, as before; a search that empties a space drops its group
        assertFalse(ChatSpaceRules.headersShown(ChatSpaceRules.groups(projects.take(1), "Personal", { it })))
        val found = io.github.enricof64.eri.chat.history.ProjectPickerRules.filter(projects, "beta")
        assertEquals(listOf("Work: Lavoro"), ChatSpaceRules.groups(found, "Personal", { "Work: $it" }) { "Lavoro" }.map { it.title })
    }

    // ── opening and starting chats ──

    @Test fun openingAWorkChatEntersItsSpaceBeforeThePageIsAsked() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(backend)
        c.refreshList(); advanceUntilIdle()
        c.openRow(c.state.value.list.items.first { it.id == "fx-work-shared" }); advanceUntilIdle()
        assertEquals(ws, backend.spaces!!.active())
        assertEquals("fx-work-shared", c.state.value.conversation.conversation?.id)
    }

    @Test fun goingBackPutsThePersonalSpaceBack() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(backend)
        c.refreshList(); advanceUntilIdle()
        c.open("fx-work-private"); advanceUntilIdle()
        assertEquals(ws, backend.spaces!!.active())
        c.back(); advanceUntilIdle()
        assertNull(backend.spaces!!.active())
    }

    @Test fun aListRefreshWhileAWorkChatIsOpenDoesNotTakeItsSpaceAway() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(backend)
        c.refreshList(); advanceUntilIdle()
        c.open("fx-work-shared"); advanceUntilIdle()
        c.refreshList(); advanceUntilIdle()
        assertEquals(ws, backend.spaces!!.active(), "the list is not on screen: the chat keeps its space")
    }

    @Test fun aNewPlainChatIsPersonalEvenFromAWorkChat() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(backend)
        c.refreshList(); advanceUntilIdle()
        c.open("fx-work-shared"); advanceUntilIdle()
        c.newChat(); advanceUntilIdle()
        assertNull(backend.spaces!!.active())
    }

    @Test fun aPrivateWorkChatStartsInItsSpaceAndCarriesTheVisibility() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(backend)
        val project = FixtureSpacesBackend.FIXTURE_SPACE_PROJECTS.first()
        assertNull(c.startWorkChat(ws, project, private = true))
        advanceUntilIdle()
        assertEquals(ws, backend.spaces!!.active())
        assertTrue(c.state.value.open)
        assertTrue(c.send("Hello"))
        advanceUntilIdle()
        val created = c.state.value.conversation.conversation
        assertNotNull(created)
        assertEquals("private", created.visibility)
        assertEquals(ws, ChatSpaceRules.spaceOf(created))
    }

    @Test fun aNewChatInAWorkBackedProjectUsesItsFolderWithoutTheSpacesBridge() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(backend)
        val folder = HistoryProject(id = "f-managed", name = "Micro Enterprise", brainProjectId = "pr_01M8RNY65ETTXC16B2TXVRAYMM", managed = true, spaceId = ws)
        assertNull(c.startChatInFolder(ws, folder, private = false))
        advanceUntilIdle()
        assertTrue(c.state.value.open)
        assertEquals(emptyList(), (backend.spaces as FixtureSpacesBackend).networkCalls.filter { it == "projects" || it == "folderFor" })
        c.send("Hello"); advanceUntilIdle()
        assertEquals("project", c.state.value.conversation.conversation?.visibility)
    }

    @Test fun aCancelledWorkChatStartIsRethrownNotTurnedIntoAToast() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(backend)
        (backend.spaces as FixtureSpacesBackend).folderFailure = kotlinx.coroutines.CancellationException("closed")
        assertFailsWith<kotlinx.coroutines.CancellationException> {
            c.startWorkChat(ws, FixtureSpacesBackend.FIXTURE_SPACE_PROJECTS.first(), private = false)
        }
    }

    @Test fun anUnexpectedFailureKeepsItsClassInTheMessage() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(backend)
        (backend.spaces as FixtureSpacesBackend).folderFailure = IllegalStateException("boom")
        val msg = c.startWorkChat(ws, FixtureSpacesBackend.FIXTURE_SPACE_PROJECTS.first(), private = false)
        assertNotNull(msg)
        assertTrue("IllegalStateException" in msg && "boom" in msg, msg)
    }

    @Test fun aSharedWorkChatIsSharedWithTheProject() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(backend)
        assertNull(c.startWorkChat(ws, FixtureSpacesBackend.FIXTURE_SPACE_PROJECTS.first(), private = false))
        advanceUntilIdle()
        c.send("Hello"); advanceUntilIdle()
        assertEquals("project", c.state.value.conversation.conversation?.visibility)
    }

    // ── offline (SPEC §392 and §404.5) ──

    @Test fun switchingSpaceAsksTheServerForNothing() = runTest {
        val backend = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val c = controller(backend)
        c.refreshList(); advanceUntilIdle()
        val before = backend.spaces!!.networkCalls.size
        c.open("fx-work-shared"); advanceUntilIdle()
        c.back(); advanceUntilIdle()
        c.open("fx-work-private"); advanceUntilIdle()
        assertEquals(before, backend.spaces!!.networkCalls.size, "entering a known space is local: no projects, no refresh, no folder call")
    }

    @Test fun aWorkChatOrProjectIsRefusedWhileTheListIsTheSavedCopy() = runTest {
        val fixture = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val airplane = io.github.enricof64.eri.chatui.offline.Airplane(on = false)
        val backend = io.github.enricof64.eri.chatui.offline.AirplaneBackend(fixture, airplane.on)
        val s = scope
        val hello = { ClientMessage.Hello(deviceId = "d", appVersion = "1") }
        val c = ChatHost(
            backend = backend, scope = s, hello = hello, describe = { it.message ?: "failed" }, connectionLost = "lost",
            offline = io.github.enricof64.eri.chatui.offline.OfflineModel(
                backend, io.github.enricof64.eri.chatui.offline.PendingStore(io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage(), "p1"),
                io.github.enricof64.eri.chat.data.InMemoryChatCache(), s, hello, backoffMs = emptyList()),
        )
        c.refreshList(); advanceUntilIdle()
        assertNull(c.workChatBlocked(), "online: nothing is in the way")
        airplane.on.value = true
        c.refreshList(); advanceUntilIdle()
        assertTrue(c.state.value.list.fromCache)
        val calls = fixture.spaces!!.networkCalls.toList()
        val msg = c.workChatBlocked()
        assertNotNull(msg, "the saved copy is on screen: a work chat needs the server")
        assertNotNull(c.startWorkChat(ws, FixtureSpacesBackend.FIXTURE_SPACE_PROJECTS.first(), private = false))
        val (created, why) = c.createWorkProject(ws, "Roadmap")
        assertNull(created)
        assertNotNull(why)
        assertEquals(calls, fixture.spaces!!.networkCalls.toList(), "refused before any call: no folder, no project, no refresh")
        assertFalse(c.state.value.open, "no empty chat opened")
    }

    @Test fun aWorkChatOfTheSavedCopyOpensInItsSpaceWithoutTheNetwork() = runTest {
        val fixture = FixtureChatBackend(pieceDelayMs = 0, filters = true)
        val airplane = io.github.enricof64.eri.chatui.offline.Airplane(on = false)
        val backend = io.github.enricof64.eri.chatui.offline.AirplaneBackend(fixture, airplane.on)
        val s = scope
        val hello = { ClientMessage.Hello(deviceId = "d", appVersion = "1") }
        val c = ChatHost(
            backend = backend, scope = s, hello = hello, describe = { it.message ?: "failed" }, connectionLost = "lost",
            offline = io.github.enricof64.eri.chatui.offline.OfflineModel(
                backend, io.github.enricof64.eri.chatui.offline.PendingStore(io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage(), "p1"),
                io.github.enricof64.eri.chat.data.InMemoryChatCache(), s, hello, backoffMs = emptyList()),
        )
        c.refreshList(); advanceUntilIdle()
        c.open("fx-work-shared"); advanceUntilIdle()
        c.back(); advanceUntilIdle()
        airplane.on.value = true
        c.refreshList(); advanceUntilIdle()
        val calls = fixture.spaces!!.networkCalls.size
        c.open("fx-work-shared"); advanceUntilIdle()
        assertEquals(ws, fixture.spaces!!.active())
        assertTrue(c.state.value.conversation.offlineCopy)
        assertEquals(calls, fixture.spaces!!.networkCalls.size)
        assertTrue(c.workChat(c.state.value.conversation))
        assertFalse(c.canQueue(c.state.value.conversation), "a work chat is never kept in the queue")
    }

    @Test fun aWorkChatIsNeverQueuedOffline() = runTest {
        val c = controller()
        c.open("fx-work-shared"); advanceUntilIdle()
        val s = c.state.value.conversation.copy(offlineCopy = true)
        assertTrue(c.workChat(s))
        assertFalse(c.canQueue(s))
        c.open("fx-voice"); advanceUntilIdle()
        assertFalse(c.workChat(c.state.value.conversation))
    }

    // ── focus ──

    @Test fun focusIsRememberedAndIsTheSameForEveryChat() {
        val store = MemoryFocusStore()
        val f = ChatFocus(store)
        assertFalse(f.on.value)
        f.toggle()
        assertTrue(f.on.value)
        assertTrue(ChatFocus(store).on.value, "a new run reads the stored choice")
        f.set(false)
        assertFalse(ChatFocus(store).on.value)
    }

    @Test fun theControllerOffersFocusOnlyWhereTheLibraryIs() = runTest {
        assertNotNull(controller().focus, "ERI Chat on iOS (the library) has focus mode")
        assertNull(controller(FixtureChatBackend(pieceDelayMs = 0, filters = false)).focus, "ERI Brain's Chat tab keeps its chat as it was")
        assertNull(controller(FixtureChatBackend(pieceDelayMs = 0, filters = false)).spaces)
    }
}

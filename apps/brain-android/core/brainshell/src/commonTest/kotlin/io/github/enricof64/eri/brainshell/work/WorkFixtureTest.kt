// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.brainshell.work

import androidx.lifecycle.viewModelScope
import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
import kotlinx.coroutines.cancelAndJoin
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertTrue

/** SPEC 681.6: the scripted Work server feeds the REAL view model with every shape the Lavoro screens read. */
@OptIn(ExperimentalCoroutinesApi::class)
class WorkFixtureTest {
    private val scopes = mutableListOf<CoroutineScope>()
    @BeforeTest fun before() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun after() {
        // The view model's loads run on Dispatchers.Default and hop back to Main when they finish. Stop them BEFORE Main is reset:
        // one that finished later hit the real (Looper) Main and runTest of the NEXT test reported it as its own failure.
        kotlinx.coroutines.runBlocking { scopes.forEach { sc -> sc.coroutineContext[Job]?.cancelAndJoin() } }; scopes.clear()
        Dispatchers.resetMain()
    }

    private suspend fun services(): SharedBrainServices {
        val kv = InMemoryKeyValueStorage()
        val profiles = PersistentProfileStore(kv, InMemorySecretStorage())
        profiles.save(Profile("p1", "Dev", "https://work-fixture.example", userId = WorkFixture.USER), "fixture")
        val spaces = SpaceStore(kv, profiles)
        val http = brainHttpClient(WorkFixture.engine())
        val scope = CoroutineScope(Job()).also { scopes += it }
        return SharedBrainServices(profiles, spaces, http, BrainRepository(profiles, http, spaces),
            SectionsRepository(profiles, http), scope)
    }

    @Test fun spacesComeFromTheFixture() = runTest {
        val s = services()
        val snap = assertNotNull(s.repository.refreshSpaces())
        assertEquals(listOf(WorkFixture.WS, WorkFixture.WS2), SpaceRules.workSpaces(snap).map { it.id })
        assertEquals(true, s.repository.history().chatPrefs().workMode)
    }

    @Test fun todayProjectsTicketsAndTheTicketSheetLoad() = runTest {
        val s = services()
        val vm = WorkViewModel(s, WorkFixture.WS)
        scopes += vm.viewModelScope
        vm.refreshToday(); vm.refreshProjects(); vm.refreshAllOpen(); vm.loadHeld(); vm.openProject(WorkFixture.PR); vm.openTicket("APP-12")
        // the calls run on Dispatchers.Default inside; give them a moment
        for (i in 0 until 200) {
            val u = vm.state.value
            if (u.ticket.data != null && u.hubs[WorkFixture.PR]?.data != null && u.projects.data != null && u.myWork.data != null && u.allOpen.data != null && u.held.isNotEmpty()) break
            kotlinx.coroutines.withContext(Dispatchers.Default) { kotlinx.coroutines.delay(25) }
        }
        val ui = vm.state.value
        assertEquals(null, ui.message)
        assertEquals(2, ui.myWork.data?.spaces?.size)
        assertEquals(listOf("Mobile app", "Website"), ui.projects.data?.map { it.name })
        assertTrue(ui.allOpen.data.orEmpty().any { it.key == "APP-12" })
        assertEquals("APP-12", ui.ticket.data?.key)
        assertEquals(1, ui.ticket.data?.comments?.size)
        assertEquals(1, ui.held.size)
        assertNotNull(ui.hubs[WorkFixture.PR]?.data)
    }

    @Test fun unknownAndWritePathsAre404() {
        assertEquals(null, WorkFixture.answer("/v1/app/spaces/${WorkFixture.WS}/nope"))
    }
}

class WorkDevTabTest {
    @Test fun theSeamNamesTheTab() {
        assertEquals(WorkTab.OGGI, devTab(null)); assertEquals(WorkTab.PROGETTI, devTab("Projects"))
        assertEquals(WorkTab.TICKET, devTab("tickets")); assertEquals(WorkTab.ALTRO, devTab("more")); assertEquals(WorkTab.OGGI, devTab("x"))
    }
}

class BoundedSinkTest {
    @Test fun growsAndKeepsTheBytesInOrder() {
        val s = BoundedSink(1_000_000)
        val a = ByteArray(70_000) { (it % 251).toByte() }
        s.write(a, a.size); s.write(byteArrayOf(1, 2, 3, 9, 9), 3)
        val out = s.bytes()
        assertEquals(70_003, out.size); assertEquals(a[69_999], out[69_999]); assertEquals(3.toByte(), out.last())
    }

    @Test fun refusesToPassTheCap() {
        val s = BoundedSink(10)
        s.write(ByteArray(8), 8)
        assertTrue(runCatching { s.write(ByteArray(8), 8) }.exceptionOrNull() is SinkFull)
    }
}

class WorkFixtureFilesTest {
    @Test fun theProjectIdIsOneThePhoneAcceptsAndItsFolderAndDiagramAreServed() {
        assertNotNull(io.github.enricof64.eri.shared.history.CodeFiles.project(WorkFixture.PR))
        val files = WorkFixture.answer("/v1/code/projects/${WorkFixture.PR}/files")
        assertTrue(files != null && "README.md" in files)
        val page = WorkFixture.answer("/v1/app/spaces/${WorkFixture.WS}/projects/${WorkFixture.PR}/architecture/render")
        assertTrue(page != null && "<script>" in page)
    }

    @Test fun theDevProjectSeamNamesTheTab() {
        assertEquals(ProjectTab.FILE, devProject("pr_x:File")?.tab)
        assertEquals(ProjectTab.PANORAMICA, devProject("pr_x")?.tab)
        assertEquals(ProjectTab.PANORAMICA, devProject("pr_x:nope")?.tab)
        assertEquals(null, devProject(null))
    }
}

class WorkChatBridgeTest {
    private class Rec : WorkHost {
        val calls = mutableListOf<String>()
        override fun newChat(spaceId: String, projectId: String?, visibility: String, draft: String?): Boolean { calls += "base-new"; return false }
        override fun openChat(conversationId: String): Boolean { calls += "base-open:$conversationId"; return false }
        override fun openCode(spaceId: String, projectId: String, sessionId: String?): Boolean { calls += "base-code"; return false }
    }

    private class Bridge(val take: Boolean) : WorkChatBridge {
        val calls = mutableListOf<String>()
        override fun newChat(spaceId: String, projectId: String?, visibility: String, draft: String?): Boolean { calls += "new:$projectId:$visibility:$draft"; return take }
        override fun openChat(conversationId: String, spaceId: String?): Boolean { calls += "open:$conversationId:$spaceId"; return take }
        override fun openCode(spaceId: String, projectId: String, sessionId: String?): Boolean { calls += "code:$sessionId"; return take }
    }

    @Test fun chatAndCodeRequestsGoToTheBridge() {
        val base = Rec(); val bridge = Bridge(true); val host = BridgedWorkHost(base, bridge)
        assertTrue(host.newChat("ws", "pr", "private", "hi")); assertTrue(host.openChat("c1", "ws")); assertTrue(host.openChat("c2")); assertTrue(host.openCode("ws", "pr", "s1"))
        assertEquals(listOf("new:pr:private:hi", "open:c1:ws", "open:c2:null", "code:s1"), bridge.calls)
        assertEquals(emptyList<String>(), base.calls)
    }

    @Test fun withoutABridgeTheBaseAnswersAndTheOldOpenChatStillWorks() {
        val base = Rec(); val host = BridgedWorkHost(base, null)
        assertEquals(false, host.newChat("ws", "pr", "project", null)); assertEquals(false, host.openChat("c1", "ws"))
        assertEquals(listOf("base-new", "base-open:c1"), base.calls)     // the two-argument overload falls back to the one-argument call (Android's host)
    }

    @Test fun aBridgeThatRefusesIsNotRetriedOnTheBase() {
        val base = Rec(); val bridge = Bridge(false); val host = BridgedWorkHost(base, bridge)
        assertEquals(false, host.openCode("ws", "pr", null))
        assertEquals(emptyList<String>(), base.calls)
    }
}

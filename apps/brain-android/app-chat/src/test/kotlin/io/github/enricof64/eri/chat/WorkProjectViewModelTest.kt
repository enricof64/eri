package io.github.enricof64.eri.chat.projects

import io.github.enricof64.eri.shared.history.ForkGraph
import io.github.enricof64.eri.shared.work.ArchitectureView
import io.github.enricof64.eri.shared.work.HubProject
import io.github.enricof64.eri.shared.work.ProjectCode
import io.github.enricof64.eri.shared.work.ProjectHub
import io.github.enricof64.eri.shared.work.Ticket
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.launch
import kotlinx.coroutines.test.StandardTestDispatcher
import kotlinx.coroutines.test.TestScope
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.runTest
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertIs
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Fictional data only.

class FakeWorkProjectSource : WorkProjectSource {
    var hubToReturn = ProjectHub()
    var ticketsToReturn = emptyList<Ticket>()
    var graphToReturn = ForkGraph()
    var architectureToReturn = ArchitectureView()
    var htmlToReturn = "<div>Architecture</div>"
    var throwOnMerge = false
    var colorToReturn: HubProject? = null
    var throwOnSetColor = false

    val hubCalls = mutableListOf<Pair<String, String>>()
    val ticketCalls = mutableListOf<Pair<String, String>>()
    val graphCalls = mutableListOf<Pair<String, String>>()
    val archCalls = mutableListOf<Pair<String, String>>()
    val htmlCalls = mutableListOf<Triple<String, String, Boolean>>()
    val mergeCalls = mutableListOf<Pair<String, String>>()
    val colorCalls = mutableListOf<Triple<String, String, String?>>()

    override suspend fun hub(spaceId: String, projectId: String): ProjectHub {
        hubCalls += spaceId to projectId
        return hubToReturn
    }

    override suspend fun tickets(spaceId: String, projectId: String): List<Ticket> {
        ticketCalls += spaceId to projectId
        return ticketsToReturn
    }

    override suspend fun forksGraph(spaceId: String, projectId: String): ForkGraph {
        graphCalls += spaceId to projectId
        return graphToReturn
    }

    override suspend fun architecture(spaceId: String, projectId: String): ArchitectureView {
        archCalls += spaceId to projectId
        return architectureToReturn
    }

    override suspend fun architectureHtml(spaceId: String, projectId: String, dark: Boolean, lang: String): String {
        htmlCalls += Triple(spaceId, projectId, dark)
        return htmlToReturn
    }

    override suspend fun merge(spaceId: String, sessionId: String) {
        mergeCalls += spaceId to sessionId
        if (throwOnMerge) throw IllegalStateException("merge failed")
    }

    override suspend fun setColor(spaceId: String, projectId: String, color: String?): HubProject {
        colorCalls += Triple(spaceId, projectId, color)
        if (throwOnSetColor) throw IllegalStateException("setColor failed")
        return colorToReturn ?: HubProject(id = projectId, color = color)
    }
}

@OptIn(ExperimentalCoroutinesApi::class)
class WorkProjectViewModelTest {
    private val dispatcher = StandardTestDispatcher()

    @BeforeTest
    fun setUp() = Dispatchers.setMain(dispatcher)

    @AfterTest
    fun tearDown() = Dispatchers.resetMain()

    private fun vm(src: WorkProjectSource) = WorkProjectViewModel(src, { it.message ?: "error" })

    private fun TestScope.events(vm: WorkProjectViewModel): MutableList<WorkProjectEvent> {
        val out = mutableListOf<WorkProjectEvent>()
        backgroundScope.launch(UnconfinedTestDispatcher(testScheduler)) { vm.events.collect { out += it } }
        return out
    }

    @Test
    fun openLoadsHubAndResetsStateWhenProjectChanges() = runTest(dispatcher) {
        val src = FakeWorkProjectSource()
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()

        assertEquals("s1", vm.state.value.spaceId)
        assertEquals("p1", vm.state.value.projectId)
        assertEquals(1, src.hubCalls.size)
        assertEquals("s1" to "p1", src.hubCalls[0])

        // Open same project: no reload
        vm.open("s1", "p1")
        advanceUntilIdle()
        assertEquals(1, src.hubCalls.size)

        // Change project: reload
        vm.open("s1", "p2")
        advanceUntilIdle()
        assertEquals(2, src.hubCalls.size)
        assertEquals("s1" to "p2", src.hubCalls[1])
    }

    @Test
    fun selectCodeLoadsForkGraphIfEriCodeEnabled() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            hubToReturn = ProjectHub(sections = ProjectHub().sections.copy(
                code = ProjectCode(available = true, eriCode = true)
            ))
        }
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.select(WorkTab.CODE)
        advanceUntilIdle()

        assertEquals(1, src.graphCalls.size)
        assertEquals("s1" to "p1", src.graphCalls[0])
    }

    @Test
    fun codeSelectedBeforeTheHubLoadsTheGraphOnceItArrives() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            hubToReturn = ProjectHub(sections = ProjectHub().sections.copy(
                code = ProjectCode(available = true, eriCode = true)
            ))
        }
        val vm = vm(src)
        vm.open("s1", "p1")
        vm.select(WorkTab.CODE)          // the hub is not in yet
        advanceUntilIdle()
        assertEquals(1, src.graphCalls.size)
    }

    @Test
    fun selectCodeDoesNotLoadIfEriCodeDisabled() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            hubToReturn = ProjectHub(sections = ProjectHub().sections.copy(
                code = ProjectCode(available = true, eriCode = false)
            ))
        }
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.select(WorkTab.CODE)
        advanceUntilIdle()

        assertEquals(0, src.graphCalls.size)
        assertNotNull(vm.state.value.graph)
        assertFalse(vm.state.value.graph!!.loading)
        assertNull(vm.state.value.graph!!.value)
    }

    @Test
    fun selectCodeLoadsOnlyOnce() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            hubToReturn = ProjectHub(sections = ProjectHub().sections.copy(
                code = ProjectCode(available = true, eriCode = true)
            ))
        }
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.select(WorkTab.CODE)
        advanceUntilIdle()
        vm.select(WorkTab.CODE)
        advanceUntilIdle()

        assertEquals(1, src.graphCalls.size)
    }

    @Test
    fun selectTicketsLoads() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            ticketsToReturn = listOf(
                Ticket(id = "t1", key = "T-1", title = "Ticket 1"),
                Ticket(id = "t2", key = "T-2", title = "Ticket 2"),
            )
        }
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.select(WorkTab.TICKETS)
        advanceUntilIdle()

        assertEquals(1, src.ticketCalls.size)
        assertEquals(2, vm.state.value.tickets!!.value!!.size)
    }

    @Test
    fun selectArchitectureLoadsAndThenHtml() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            architectureToReturn = ArchitectureView(available = true)
        }
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.select(WorkTab.ARCHITECTURE)
        advanceUntilIdle()

        assertEquals(1, src.archCalls.size)
        assertEquals(1, src.htmlCalls.size)
        assertEquals("<div>Architecture</div>", vm.state.value.architectureHtml!!.value)
    }

    @Test
    fun selectArchitectureDoesNotLoadHtmlIfUnavailable() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            architectureToReturn = ArchitectureView(available = false)
        }
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.select(WorkTab.ARCHITECTURE)
        advanceUntilIdle()

        assertEquals(1, src.archCalls.size)
        assertEquals(0, src.htmlCalls.size)
        assertNull(vm.state.value.architectureHtml)
    }

    @Test
    fun chatAndFoldersTabsDoNotLoadData() = runTest(dispatcher) {
        val src = FakeWorkProjectSource()
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.select(WorkTab.CHAT)
        advanceUntilIdle()
        assertEquals(WorkTab.CHAT, vm.state.value.tab)

        vm.select(WorkTab.FOLDERS)
        advanceUntilIdle()
        assertEquals(WorkTab.FOLDERS, vm.state.value.tab)
    }

    @Test
    fun mergeEmitsSuccessEvent() = runTest(dispatcher) {
        val src = FakeWorkProjectSource()
        val vm = vm(src)
        val ev = events(vm)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.merge("sess-1")
        advanceUntilIdle()

        assertEquals(1, src.mergeCalls.size)
        assertEquals("s1" to "sess-1", src.mergeCalls[0])
        assertIs<WorkProjectEvent.MergeRequested>(ev.single())
        assertEquals("sess-1", (ev.single() as WorkProjectEvent.MergeRequested).sessionId)
        assertTrue(vm.state.value.merging.isEmpty())
    }

    @Test
    fun mergeEmitsFailureEvent() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply { throwOnMerge = true }
        val vm = vm(src)
        val ev = events(vm)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.merge("sess-1")
        advanceUntilIdle()

        assertIs<WorkProjectEvent.Failed>(ev.single())
        assertTrue(vm.state.value.merging.isEmpty())
    }

    @Test
    fun refreshReloadsHubAndCurrentTab() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            hubToReturn = ProjectHub(sections = ProjectHub().sections.copy(
                code = ProjectCode(available = true, eriCode = true)
            ))
        }
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()
        assertEquals(1, src.hubCalls.size)

        vm.select(WorkTab.CODE)
        advanceUntilIdle()
        assertEquals(1, src.graphCalls.size)

        vm.refresh()
        advanceUntilIdle()

        assertEquals(2, src.hubCalls.size)
        assertEquals(2, src.graphCalls.size)
    }

    @Test
    fun setLookLoadsHtmlIfAvailable() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            architectureToReturn = ArchitectureView(available = true)
        }
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.select(WorkTab.ARCHITECTURE)
        advanceUntilIdle()
        assertEquals(1, src.htmlCalls.size)

        vm.setLook(dark = true, lang = "en")
        advanceUntilIdle()

        assertEquals(2, src.htmlCalls.size)
        assertEquals(Triple("s1", "p1", true), src.htmlCalls[1])
    }

    @Test
    fun openAnotherProjectCancelsStaleJobs() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            hubToReturn = ProjectHub(sections = ProjectHub().sections.copy(
                code = ProjectCode(available = true, eriCode = true)
            ))
        }
        val vm = vm(src)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.select(WorkTab.CODE)
        // Don't wait for completion

        vm.open("s1", "p2")
        advanceUntilIdle()

        // Hub should be loaded for p2
        assertEquals(2, src.hubCalls.size)
        assertEquals("s1" to "p2", src.hubCalls[1])
        // Graph calls for p2 should not exist yet (only the first p1 call should be there, but cancelled)
        val p2Calls = src.graphCalls.filter { it.second == "p2" }
        assertEquals(0, p2Calls.size)
    }

    @Test
    fun setColorUpdatesHubAndEmitsEvent() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            hubToReturn = ProjectHub(
                project = HubProject(id = "p1", name = "Project 1", color = null)
            )
            colorToReturn = HubProject(id = "p1", name = "Project 1", color = "#e5484d")
        }
        val vm = vm(src)
        val ev = events(vm)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.setColor("#e5484d")
        advanceUntilIdle()

        assertEquals(1, src.colorCalls.size)
        assertEquals(Triple("s1", "p1", "#e5484d"), src.colorCalls[0])
        assertEquals("#e5484d", vm.state.value.hub.value?.project?.color)
        assertIs<WorkProjectEvent.ColorChanged>(ev.single())
        assertEquals("#e5484d", (ev.single() as WorkProjectEvent.ColorChanged).color)
        assertFalse(vm.state.value.savingColor)
    }

    @Test
    fun setColorNullClearsColor() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            hubToReturn = ProjectHub(
                project = HubProject(id = "p1", name = "Project 1", color = "#e5484d")
            )
            colorToReturn = HubProject(id = "p1", name = "Project 1", color = null)
        }
        val vm = vm(src)
        val ev = events(vm)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.setColor(null)
        advanceUntilIdle()

        assertEquals(1, src.colorCalls.size)
        assertEquals(Triple("s1", "p1", null), src.colorCalls[0])
        assertNull(vm.state.value.hub.value?.project?.color)
        assertIs<WorkProjectEvent.ColorChanged>(ev.single())
        assertNull((ev.single() as WorkProjectEvent.ColorChanged).color)
    }

    @Test
    fun setColorFailureEmitsFailedEvent() = runTest(dispatcher) {
        val src = FakeWorkProjectSource().apply {
            hubToReturn = ProjectHub(
                project = HubProject(id = "p1", name = "Project 1", color = null)
            )
            throwOnSetColor = true
        }
        val vm = vm(src)
        val ev = events(vm)

        vm.open("s1", "p1")
        advanceUntilIdle()

        vm.setColor("#e5484d")
        advanceUntilIdle()

        assertIs<WorkProjectEvent.Failed>(ev.single())
        assertFalse(vm.state.value.savingColor)
    }
}

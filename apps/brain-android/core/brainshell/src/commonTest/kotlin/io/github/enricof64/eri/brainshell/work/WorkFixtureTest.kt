package io.github.enricof64.eri.brainshell.work

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.profile.InMemorySecretStorage
import io.github.enricof64.eri.shared.profile.PersistentProfileStore
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.sections.SectionsRepository
import io.github.enricof64.eri.shared.spaces.SpaceRules
import io.github.enricof64.eri.shared.spaces.SpaceStore
import io.github.enricof64.eri.shared.spaces.WorkLensStore
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.Job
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
    @BeforeTest fun before() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun after() { Dispatchers.resetMain() }

    private suspend fun services(): SharedBrainServices {
        val kv = InMemoryKeyValueStorage()
        val profiles = PersistentProfileStore(kv, InMemorySecretStorage())
        profiles.save(Profile("p1", "Dev", "https://work-fixture.example", userId = WorkFixture.USER), "fixture")
        val spaces = SpaceStore(kv, profiles)
        val http = brainHttpClient(WorkFixture.engine())
        return SharedBrainServices(profiles, spaces, WorkLensStore(kv), http, BrainRepository(profiles, http, spaces),
            SectionsRepository(profiles, http), CoroutineScope(Job()))
    }

    @Test fun spacesAndTheLensComeFromTheFixture() = runTest {
        val s = services()
        val snap = assertNotNull(s.repository.refreshSpaces())
        assertEquals(listOf(WorkFixture.WS, WorkFixture.WS2), SpaceRules.workSpaces(snap).map { it.id })
        assertEquals(true, s.repository.history().chatPrefs().workMode)
    }

    @Test fun todayProjectsTicketsAndTheTicketSheetLoad() = runTest {
        val s = services()
        val vm = WorkViewModel(s, WorkFixture.WS)
        vm.refreshToday(); vm.refreshProjects(); vm.refreshAllOpen(); vm.loadHeld(); vm.openProject(WorkFixture.PR); vm.openTicket("APP-12")
        // the calls run on Dispatchers.Default inside; give them a moment
        for (i in 0 until 200) {
            val u = vm.state.value
            if (u.ticket.data != null && u.hubs[WorkFixture.PR]?.data != null && u.projects.data != null && u.myWork.data != null && u.allOpen.data != null && u.held.isNotEmpty()) break
            kotlinx.coroutines.withContext(Dispatchers.Default) { kotlinx.coroutines.delay(25) }   // real time: runTest's own delay is virtual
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

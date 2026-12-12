// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.automation.AutomationSource
import io.github.enricof64.eri.chat.automation.SchedulesViewModel
import io.github.enricof64.eri.chatui.panel.FixtureAutomationSource
import io.github.enricof64.eri.shared.automation.AutomationItem
import io.github.enricof64.eri.shared.automation.AutomationList
import io.github.enricof64.eri.shared.model.BrainJson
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
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The «Also running for you» list of the Schedules screen (SPEC §895): read-only, never breaks the screen. */
@OptIn(ExperimentalCoroutinesApi::class)
class AutomationsListTest {
    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    private fun source(list: () -> AutomationList?): AutomationSource =
        object : AutomationSource by FixtureAutomationSource(emptyList()) {
            override suspend fun automations(): AutomationList? = list()
        }

    private val system = AutomationItem(id = "system:briefing", kind = "system", name = "Morning briefing", readOnly = true)
    private val routine = AutomationItem(id = "routine:r1", kind = "routine", name = "Weekly review")
    private val mine = AutomationItem(id = "schedule:s1", kind = "schedule", name = "My task")

    @Test fun showsEverythingThatIsNotAScheduledTaskTheScreenAlreadyEdits() = runTest {
        val vm = SchedulesViewModel(source { AutomationList(listOf(system, mine, routine)) }) { it.message.orEmpty() }
        assertEquals(listOf("system:briefing", "routine:r1"), vm.state.value.others.map { it.id })
    }

    @Test fun anOlderServerOrTheSwitchOffLeavesTheListOut() = runTest {
        val vm = SchedulesViewModel(source { null }) { it.message.orEmpty() }
        assertTrue(vm.state.value.others.isEmpty())
        assertNull(vm.state.value.error)
    }

    @Test fun aFailingListDoesNotFailTheScreen() = runTest {
        val vm = SchedulesViewModel(source { error("boom") }) { it.message.orEmpty() }
        assertTrue(vm.state.value.others.isEmpty())
        assertNull(vm.state.value.error)
        assertEquals(false, vm.state.value.loading)
    }

    @Test fun readsTheServersShapeAndIgnoresWhatItDoesNotShow() {
        val json = """{"automations":[{"id":"system:briefing","kind":"system","scope":"person","name":"Morning briefing",
            "description":"d","defined_in":{"layer":"host_cron"},"executor":{"type":"builtin"},"enabled":true,"read_only":true,
            "cadence":"daily","cadence_source":"documented","next_run":1797100000.5,"next_run_local":"2026-12-13T08:00:00+01:00",
            "next_run_precision":"tick_15min","last_run_at":1797000000.0,"last_status":"ok","delivery":["push","chat"],
            "state":{},"edit":{"where":"settings","api":"/v1/agenda/prefs"},"warnings":["time_after_last_tick"]}],
            "counts":{"system":1},"timezone":"Europe/Paris","generated_at":1,"sources":{}}"""
        val a = BrainJson.decodeFromString(AutomationList.serializer(), json).automations.single()
        assertEquals("settings", a.editWhere)
        assertEquals(listOf("push", "chat"), a.delivery)
        assertEquals(listOf("time_after_last_tick"), a.warnings)
        assertEquals(true, a.readOnly)
        assertEquals(1797100000.5, a.nextRun)
    }
}

// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.chat

import io.github.enricof64.eri.chat.agents.ActivityViewModel
import io.github.enricof64.eri.shared.agentsactivity.ActivityRow
import io.github.enricof64.eri.shared.agentsactivity.AgentsActivity
import kotlinx.coroutines.Dispatchers
import kotlinx.coroutines.ExperimentalCoroutinesApi
import kotlinx.coroutines.test.UnconfinedTestDispatcher
import kotlinx.coroutines.test.resetMain
import kotlinx.coroutines.test.setMain
import kotlin.test.AfterTest
import kotlin.test.BeforeTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNotNull
import kotlin.test.assertNull
import kotlin.test.assertTrue

@OptIn(ExperimentalCoroutinesApi::class)
class ActivityViewModelTest {
    @BeforeTest fun up() = Dispatchers.setMain(UnconfinedTestDispatcher())
    @AfterTest fun down() = Dispatchers.resetMain()

    private val one = AgentsActivity(listOf(ActivityRow(id = "a1", name = "Nova", state = "working")))

    @Test fun readsOnOpen() {
        val vm = ActivityViewModel({ one })
        assertEquals(one, vm.state.value.activity)
        assertTrue(vm.state.value.loaded)
        assertNull(vm.state.value.error)
    }

    @Test fun notOfferedIsNullAndLoaded() {
        val vm = ActivityViewModel({ null })
        assertNull(vm.state.value.activity)
        assertTrue(vm.state.value.loaded)
    }

    @Test fun aFailedReadKeepsWhatWasShownAndSaysSo() {
        var fail = false
        val vm = ActivityViewModel({ if (fail) error("down") else one }, describe = { "could not load: ${it.message}" })
        fail = true
        vm.refresh()
        assertEquals(one, vm.state.value.activity)
        assertEquals("could not load: down", vm.state.value.error)
        fail = false
        vm.refresh()
        assertNotNull(vm.state.value.activity)
        assertNull(vm.state.value.error)
    }
}

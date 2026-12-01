// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.notes

import io.github.enricof64.eri.notes.ui.NotesTrashViewModel
import io.github.enricof64.eri.notes.ui.noteDaysLeft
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

/** «Cestino» (SPEC §74.5): Nextcloud's trash bin, through the server. */
@OptIn(ExperimentalCoroutinesApi::class)
class NotesTrashViewModelTest {
    private val server = FakeNotesServer()

    @BeforeTest fun setUp() { Dispatchers.setMain(UnconfinedTestDispatcher()) }
    @AfterTest fun tearDown() { Dispatchers.resetMain() }

    @Test fun listRestorePurgeEmpty() = runTest {
        val a = server.add("Spesa", "pane", "Casa")
        val b = server.add("Idee", "x")
        val c = server.add("Altro", "y")
        server.delete(a.id); server.clock += 1; server.delete(b.id); server.clock += 1; server.delete(c.id)
        var synced = 0
        val vm = NotesTrashViewModel(server, { synced++ })
        vm.load()
        assertEquals(listOf("Spesa", "Idee", "Altro"), vm.state.value.items.map { it.title })
        assertEquals("Casa", vm.state.value.items.first().category)
        vm.restore(vm.state.value.items.first())
        assertTrue(a.id in server.notes)
        assertEquals(1, synced, "a restore syncs, so the note comes back to the phone")
        vm.purge(vm.state.value.items.first { it.title == "Idee" })
        assertEquals(listOf("Altro"), vm.state.value.items.map { it.title })
        vm.empty()
        assertTrue(vm.state.value.items.isEmpty() && vm.state.value.loaded)
        server.offline = true
        vm.load()
        assertTrue(vm.state.value.error != null)
    }

    @Test fun daysLeft() {
        assertEquals(30, noteDaysLeft(30 * 86400.0, 0.0))
        assertEquals(0, noteDaysLeft(5.0, 10.0))
        assertNull(noteDaysLeft(null, 0.0))
    }
}

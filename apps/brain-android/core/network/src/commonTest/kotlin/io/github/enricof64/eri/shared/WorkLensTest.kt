// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.profile.InMemoryKeyValueStorage
import io.github.enricof64.eri.shared.spaces.ShellKind
import io.github.enricof64.eri.shared.spaces.Space
import io.github.enricof64.eri.shared.spaces.SpaceSnapshot
import io.github.enricof64.eri.shared.spaces.WorkLens
import io.github.enricof64.eri.shared.spaces.WorkLensStore
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §131: «Modalità Lavoro», the lens (moved from `androidApp`'s WorkShellTest with the rules, SPEC 562). Fictional data only. */
class WorkLensTest {
    private val work = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W3"
    private val other = "ws_01HZY3K4M5N6P7Q8R9S0T1V2W4"
    private val two = listOf(Space("personal:alice", "personal", "Personale"), Space(work, "work", "Lavoro"))

    @Test fun personalShellUnlessTheLensIsOnWithAWorkSpace() {
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(true, two), lens = false))         // lens off
        assertEquals(ShellKind.WORK, ShellKind.of(SpaceSnapshot(true, two), lens = true))              // lens on + a work space
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(true, two.take(1)), lens = true))  // no work space
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(false, two), lens = true))         // spaces off
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(), lens = true))
        // a remembered space no longer decides anything
        assertEquals(ShellKind.PERSONAL, ShellKind.of(SpaceSnapshot(true, two, work), lens = false))
        assertFalse(WorkLens.available(SpaceSnapshot(true, two.take(1))))
        assertTrue(WorkLens.available(SpaceSnapshot(true, two)))
    }

    @Test fun lensStartsFromWorkModeUntilTheDeviceChooses() {
        assertFalse(WorkLens.initial(stored = null, workMode = null))     // older server, no choice: off
        assertTrue(WorkLens.initial(stored = null, workMode = true))      // set on the web
        assertFalse(WorkLens.initial(stored = false, workMode = true))    // this device chose
        assertTrue(WorkLens.initial(stored = true, workMode = false))

        val kv = InMemoryKeyValueStorage()
        val store = WorkLensStore(kv)
        assertFalse(store.isOn("p1"))
        store.setDefault("p1", true)
        assertTrue(store.isOn("p1")); assertEquals(true, store.state.value["p1"])
        assertFalse(store.hasChoice("p1"))
        assertFalse(WorkLensStore(kv).isOn("p1"))                         // the web default is not written here
        store.set("p1", false)
        assertFalse(store.isOn("p1")); assertTrue(store.hasChoice("p1"))
        store.setDefault("p1", true)
        assertFalse(store.isOn("p1"))                                      // the device's choice wins
        store.set("p2", true)
        val reloaded = WorkLensStore(kv)                                   // per profile, survives a run
        assertFalse(reloaded.isOn("p1")); assertTrue(reloaded.isOn("p2"))
        reloaded.forget("p2")
        assertFalse(WorkLensStore(kv).isOn("p2"))
    }

    @Test fun deepLinksOpenTheirSpaceAndMayTurnTheLensOn() {
        val snap = SpaceSnapshot(true, two)
        assertEquals(WorkLens.Link.ON, WorkLens.forLink(work, snap))                 // a work space the person has
        assertEquals(WorkLens.Link.UNAVAILABLE, WorkLens.forLink(other, snap))       // one they do not: refused
        assertEquals(WorkLens.Link.UNAVAILABLE, WorkLens.forLink(work, SpaceSnapshot(false, two)))
        assertEquals(WorkLens.Link.KEEP, WorkLens.forLink("personal:alice", snap))
        assertEquals(WorkLens.Link.KEEP, WorkLens.forLink(null, snap))
    }
}

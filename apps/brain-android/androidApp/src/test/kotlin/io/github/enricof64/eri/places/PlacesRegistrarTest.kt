// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.places

import io.github.enricof64.eri.shared.places.Fix
import io.github.enricof64.eri.shared.places.FenceState
import io.github.enricof64.eri.shared.places.Geofence
import io.github.enricof64.eri.shared.places.GeofenceList
import io.github.enricof64.eri.shared.places.PlacesStore
import io.github.enricof64.eri.shared.places.PlacesTracker
import io.github.enricof64.eri.shared.places.Transition
import kotlin.test.assertEquals
import kotlin.test.assertTrue
import kotlin.test.Test

/** SPEC §176.2: what is registered on the phone (battery policy) and what a fix sends (fakes, no phone). */
class PlacesRegistrarTest {
    private class FakeUpdates(private val available: List<String>) : LocationUpdates {
        val active = mutableListOf<PlacesRegistrar.Request>()
        var removals = 0
        override fun providers() = available
        override fun request(r: PlacesRegistrar.Request) { active += r }
        override fun removeAll() { removals++; active.clear() }
    }

    private val all = listOf("passive", "fused", "network", "gps")

    @Test fun passivePlusOneLowPowerRequestNeverGps() {
        val plan = PlacesRegistrar.plan(true, true, 3, hasFine = true, hasBackground = true, providers = all)
        assertEquals(listOf("passive", "fused"), plan.map { it.provider })
        assertTrue(plan.all { it.lowPower })
        val active = plan.single { it.provider == "fused" }
        assertEquals(10 * 60_000L, active.intervalMs)
        assertEquals(100f, active.minDistanceM)
        // a phone without the platform fused provider: network, still not gps
        assertEquals(listOf("passive", "network"),
            PlacesRegistrar.plan(true, true, 3, true, true, listOf("passive", "network", "gps")).map { it.provider })
    }

    @Test fun nothingWithoutSwitchServerPlacesOrPermissions() {
        assertEquals(emptyList<PlacesRegistrar.Request>(), PlacesRegistrar.plan(false, true, 3, true, true, all))
        assertEquals(emptyList<PlacesRegistrar.Request>(), PlacesRegistrar.plan(true, false, 3, true, true, all))
        assertEquals(emptyList<PlacesRegistrar.Request>(), PlacesRegistrar.plan(true, true, 0, true, true, all))
        assertEquals(emptyList<PlacesRegistrar.Request>(), PlacesRegistrar.plan(true, true, 3, true, false, all))
        assertEquals(emptyList<PlacesRegistrar.Request>(), PlacesRegistrar.plan(true, true, 3, false, true, all))
    }

    @Test fun applyIsIdempotentAndTurningOffRemovesEverything() {
        val u = FakeUpdates(all)
        val plan = PlacesRegistrar.plan(true, true, 2, true, true, u.providers())
        u.apply(plan)
        u.apply(plan)
        assertEquals(2, u.active.size)
        u.apply(PlacesRegistrar.plan(false, true, 2, true, true, u.providers()))
        assertEquals(0, u.active.size)
        assertEquals(3, u.removals)
    }

    @Test fun aFixSendsOnlyTransitionsAndKeepsNoPosition() {
        val store = object : PlacesStore {
            override var fences = GeofenceList(true, "v1", listOf(Geofence("home", "Casa", "home", 10.1, -30.2, 150)))
            override var state: Map<String, FenceState> = emptyMap()
        }
        val t = PlacesTracker(store)
        assertEquals(emptyList<Transition>(), t.onFix(Fix(10.1, -30.2, 15f, 0)))
        assertEquals(listOf(Transition("home", false)), t.onFix(Fix(10.11, -30.2, 15f, 600_000)))
        // the stored state is per place, inside or not: no coordinates
        assertEquals(mapOf("home" to FenceState(inside = false)), store.state)
    }
}

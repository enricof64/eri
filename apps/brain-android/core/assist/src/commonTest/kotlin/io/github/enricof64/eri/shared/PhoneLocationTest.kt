// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.device.CurrentLocationTool
import io.github.enricof64.eri.shared.device.DeviceErrors
import io.github.enricof64.eri.shared.device.DevicePermission
import io.github.enricof64.eri.shared.device.LocationFix
import io.github.enricof64.eri.shared.device.LocationSource
import io.github.enricof64.eri.shared.device.Navigation
import io.github.enricof64.eri.shared.device.PhoneLocationReader
import io.github.enricof64.eri.shared.device.PhoneTools
import kotlinx.coroutines.awaitCancellation
import kotlinx.coroutines.test.currentTime
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.JsonObject
import kotlinx.serialization.json.JsonPrimitive
import kotlinx.serialization.json.boolean
import kotlinx.serialization.json.double
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlinx.serialization.json.long
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** SPEC §40: the `current_location` wrapper, with a fake platform (no phone). */
@OptIn(kotlinx.coroutines.ExperimentalCoroutinesApi::class)
class PhoneLocationTest {
    private val now = 1_800_000_000_000L

    private class Fake(
        var fine: Boolean = true,
        var coarse: Boolean = true,
        var on: Boolean = true,
        var providers: List<String> = listOf("fused", "gps", "network"),
        val current: MutableMap<String, LocationFix?> = mutableMapOf(),
        val last: MutableMap<String, LocationFix?> = mutableMapOf(),
        /** providers whose current() never answers (indoors GPS) */
        val hang: MutableSet<String> = mutableSetOf(),
    ) : LocationSource {
        val asked = mutableListOf<String>()
        override fun hasFine() = fine
        override fun hasAny() = fine || coarse
        override fun locationEnabled() = on
        override fun enabledProviders() = providers
        override suspend fun current(provider: String): LocationFix? {
            asked += provider
            if (provider in hang) awaitCancellation()
            return current[provider]
        }
        override fun lastKnown(provider: String) = last[provider]
    }

    private fun fix(ageMs: Long, provider: String = "fused", acc: Float? = 9f, lat: Double = 41.891234, lon: Double = 12.496543) =
        LocationFix(lat, lon, acc, now - ageMs, provider)

    private fun reader(src: LocationSource) = PhoneLocationReader(src, nowMs = { now })

    private fun JsonObject.d(k: String) = this[k]!!.jsonPrimitive.double

    @Test fun noPermissionAsksForIt() = runTest {
        val r = reader(Fake(fine = false, coarse = false)).read()
        assertFalse(r.ok)
        assertEquals(DevicePermission.LOCATION, DeviceErrors.missingPermission(r.error))
        assertTrue(r.error!!.startsWith("permission_required[location]:"))
    }

    @Test fun locationOffIsUnavailable() = runTest {
        val r = reader(Fake(on = false)).read()
        assertEquals(DeviceErrors.UNAVAILABLE, DeviceErrors.code(r.error))
    }

    @Test fun freshFixFromThePlatformFusedProvider() = runTest {
        val src = Fake(current = mutableMapOf("fused" to fix(500)))
        val r = reader(src).read()
        assertTrue(r.ok)
        val o = r.result!!.jsonObject
        assertEquals(41.891234, o.d("lat")); assertEquals(12.496543, o.d("lon"))
        assertEquals(9.0, o.d("accuracy_m")); assertEquals(0L, o["age_s"]!!.jsonPrimitive.long)
        assertEquals("fused", o["provider"]!!.jsonPrimitive.content)
        assertFalse(o["coarse"]!!.jsonPrimitive.boolean)
        assertEquals(listOf("fused"), src.asked)
    }

    @Test fun veryRecentLastKnownIsUsedWithoutWakingTheGps() = runTest {
        val src = Fake(last = mutableMapOf("gps" to fix(5_000, "gps")))
        assertTrue(reader(src).read().ok)
        assertTrue(src.asked.isEmpty())
    }

    @Test fun timeoutFallsBackToARecentLastKnownWithinFiveSeconds() = runTest {
        val src = Fake(hang = mutableSetOf("fused", "gps", "network"), last = mutableMapOf("network" to fix(90_000, "network", 40f)))
        val r = reader(src).read()
        assertTrue(r.ok)
        assertEquals(5_000L, currentTime)                           // never longer than the budget
        assertEquals(90L, r.result!!.jsonObject["age_s"]!!.jsonPrimitive.long)
    }

    @Test fun tooOldLastKnownIsATimeout() = runTest {
        val src = Fake(hang = mutableSetOf("fused", "gps", "network"), last = mutableMapOf("gps" to fix(20 * 60_000, "gps")))
        val r = reader(src).read()
        assertFalse(r.ok)
        assertEquals(PhoneLocationReader.TIMEOUT, DeviceErrors.code(r.error))
    }

    @Test fun aProviderWithoutAnswerPassesToTheNext() = runTest {
        val src = Fake(providers = listOf("gps", "network"), current = mutableMapOf("gps" to null, "network" to fix(1_000, "network", 30f)))
        val r = reader(src).read()
        assertTrue(r.ok)
        assertEquals(listOf("gps", "network"), src.asked)
    }

    @Test fun approximatePermissionOnlyIsCoarseAndNeverAsksGps() = runTest {
        val src = Fake(fine = false, current = mutableMapOf("network" to fix(1_000, "network", 25f)), providers = listOf("gps", "network"))
        val r = reader(src).read()
        val o = r.result!!.jsonObject
        assertTrue(o["coarse"]!!.jsonPrimitive.boolean)
        assertEquals(41.89, o.d("lat")); assertEquals(12.5, o.d("lon"))
        assertEquals(1000.0, o.d("accuracy_m"))
        assertEquals(listOf("network"), src.asked)
    }

    @Test fun coarseOnRequest() = runTest {
        val src = Fake(current = mutableMapOf("fused" to fix(100)))
        val tool = CurrentLocationTool(reader(src), enabled = { true })
        val r = tool.execute(JsonObject(mapOf("coarse" to JsonPrimitive(true))))
        assertEquals(41.89, r.result!!.jsonObject.d("lat"))
    }

    @Test fun switchedOffInTheProfile() = runTest {
        val src = Fake(current = mutableMapOf("fused" to fix(100)))
        val r = CurrentLocationTool(reader(src), enabled = { false }).execute(JsonObject(emptyMap()))
        assertFalse(r.ok)
        assertEquals(CurrentLocationTool.DISABLED, DeviceErrors.code(r.error))
        assertTrue(src.asked.isEmpty())
    }

    @Test fun neverFromTheBackground() = runTest {
        val src = Fake(current = mutableMapOf("fused" to fix(100)))
        val r = CurrentLocationTool(reader(src), enabled = { true }, foreground = { false }).execute(JsonObject(emptyMap()))
        assertEquals(CurrentLocationTool.BACKGROUND, DeviceErrors.code(r.error))
        assertTrue(src.asked.isEmpty())
    }

    @Test fun permissionAskedThenGrantedOrDenied() = runTest {
        val src = Fake(fine = false, coarse = false, current = mutableMapOf("fused" to fix(100)))
        var asked = 0
        val denied = CurrentLocationTool(reader(src), enabled = { true }, ensurePermission = { asked++; false })
            .execute(JsonObject(emptyMap()))
        assertEquals(DevicePermission.LOCATION, DeviceErrors.missingPermission(denied.error))
        val granted = CurrentLocationTool(reader(src), enabled = { true }, ensurePermission = { asked++; src.fine = true; true })
            .execute(JsonObject(emptyMap()))
        assertTrue(granted.ok)
        assertEquals(2, asked)
    }

    @Test fun theToolIsOutsideTheModelBlock() {
        assertFalse(PhoneTools.ORDER.any { it.name == "current_location" })
        assertEquals("current_location", PhoneTools.CURRENT_LOCATION.name)
    }

    @Test fun navigationWithCoordinates() {
        assertEquals("geo:41.8914,12.4968?q=41.8914,12.4968(Farmacia%20Centrale)", Navigation.geoUri(41.8914, 12.4968, "Farmacia Centrale"))
        assertEquals("https://waze.com/ul?ll=41.8914,12.4968&navigate=yes", Navigation.wazeUrl(41.8914, 12.4968))
        assertNull(Navigation.coords(0.0, 0.0)); assertNull(Navigation.coords(95.0, 7.0)); assertNull(Navigation.coords(null, 7.0))
        assertEquals(45.0 to 7.0, Navigation.coords(45.0, 7.0))
    }
}

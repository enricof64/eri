// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.places

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

// Invented places (SPEC §176): a home, a shop 900 m away.
private val HOME = Geofence("home", "Casa", "home", 10.1000, -30.2000, 150)
private val SHOP = Geofence("shop01", "Mercato", "shop", 10.1050, -30.2100, 80)

private class MemStore : PlacesStore {
    override var fences = GeofenceList(active = true, version = "v1", fences = listOf(HOME, SHOP))
    override var state: Map<String, FenceState> = emptyMap()
}

class PlacesTest {
    private fun fix(lat: Double, lon: Double, t: Long, acc: Float = 20f) = Fix(lat, lon, acc, t)

    @Test fun firstFixIsTheBaselineWithoutBurst() {
        val t = PlacesTracker(MemStore())
        assertEquals(emptyList(), t.onFix(fix(10.1000, -30.2000, 0)))       // at home: no «enter»
        assertEquals(emptyList(), t.onFix(fix(10.1, -30.2, 60_000)))
    }

    @Test fun leavingHomeNeedsTheMarginAndArrivingIsImmediate() {
        val s = MemStore()
        val t = PlacesTracker(s)
        t.onFix(fix(10.1000, -30.2000, 0))
        // 180 m: past the radius (150) but inside radius + margin (60): still home (jitter at the edge)
        assertEquals(emptyList(), t.onFix(fix(10.1016, -30.2000, 1)))
        assertEquals(listOf(Transition("home", false)), t.onFix(fix(10.1030, -30.2000, 2)))
        assertEquals(listOf(Transition("home", true)), t.onFix(fix(10.1002, -30.2000, 3)))
    }

    @Test fun aShopNeedsADwellDrivingPastIsNotEntering() {
        val t = PlacesTracker(MemStore())
        t.onFix(fix(10.1200, -30.2300, 0))                                    // far from both
        assertEquals(emptyList(), t.onFix(fix(10.1050, -30.2100, 10_000)))     // first fix in the shop
        assertEquals(emptyList(), t.onFix(fix(10.1100, -30.2200, 30_000)))     // drove on
        assertEquals(emptyList(), t.onFix(fix(10.1050, -30.2100, 100_000)))    // back: the dwell restarts
        assertEquals(listOf(Transition("shop01", true)), t.onFix(fix(10.1050, -30.2101, 170_000)))
    }

    @Test fun impreciseFixesAreIgnoredAndOffMeansNothing() {
        val s = MemStore()
        val t = PlacesTracker(s)
        t.onFix(fix(10.1000, -30.2000, 0))
        assertEquals(emptyList(), t.onFix(fix(10.2000, 7.3000, 1, acc = 900f)))
        assertTrue(s.state.getValue("home").inside)
        s.fences = s.fences.copy(active = false)
        assertEquals(emptyList(), t.onFix(fix(10.2000, 7.3000, 2)))
    }

    @Test fun newFenceListDropsGoneStateAndStartsNewOnesFromBaseline() {
        val s = MemStore()
        val t = PlacesTracker(s)
        t.onFix(fix(10.1000, -30.2000, 0))
        val ev = Geofence("ev12ab34cd", "Dentista", "event", 10.1200, -30.2400, 150)
        t.replaceFences(GeofenceList(true, "v2", listOf(HOME, ev)))
        assertEquals(setOf("home"), s.state.keys)
        assertEquals(emptyList(), t.onFix(fix(10.1200, -30.2400, 1)).filter { it.fenceId == "ev12ab34cd" })
    }

    @Test fun navigateLinkIsParsedAndChecked() {
        val n = NavigateLink.parse("brain://navigate?lat=10.120000&lon=-30.240000&label=Studio%20dentistico")!!
        assertEquals(10.12, n.lat); assertEquals(-30.24, n.lon); assertEquals("Studio dentistico", n.label)
        assertNull(NavigateLink.parse("brain://navigate?lat=0&lon=0"))
        assertNull(NavigateLink.parse("brain://navigate?lat=95&lon=7"))
        assertNull(NavigateLink.parse("brain://chat/abc"))
        assertNull(NavigateLink.parse(null))
    }

    @Test fun apiSendsOnlyTheFenceIdAndTransition() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val bodies = mutableListOf<String>()
        val api = PlacesApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            val body = when (req.url.encodedPath) {
                "/v1/proactive/geofences" -> """{"active":true,"version":"v9","fences":[{"id":"home","name":"Casa",
                    "kind":"home","lat":10.1,"lon":-30.2,"radius_m":150}],"sync_s":21600,"extra":1}"""
                "/v1/proactive/geofence-event" -> """{"handled":"shopping","version":"v9"}"""
                else -> """{"leave_alerts":true,"place_triggers":true,"places":[{"id":"abc123","name":"Casa",
                    "kind":"home","address":"Piazza Immaginaria 5","lat":10.1,"lon":-30.2,"radius_m":150}],
                    "active":{"leave":true,"places":true}}"""
            }
            respond(body, headers = headersOf(HttpHeaders.ContentType, "application/json"))
        }))
        val g = api.geofences()
        assertEquals("v9", g.version); assertEquals(150, g.fences.single().radiusM)
        assertEquals("shopping", api.event("shop01", enter = true).handled)
        assertEquals(HttpMethod.Post, seen[1].method)
        assertEquals("""{"fence_id":"shop01","transition":"enter"}""", bodies[1])
        val c = api.savePlaces(api.context().places)
        assertTrue(c.active.places)
        assertEquals("""{"places":[{"id":"abc123","name":"Casa","kind":"home","address":"Piazza Immaginaria 5","lat":10.1,"lon":-30.2,"radius_m":150}]}""", bodies[3])
        api.setSwitches(mapOf("leave_alerts" to false, "leave_margin_min" to 15))
        assertEquals("""{"leave_alerts":false,"leave_margin_min":15}""", bodies[4])
        assertEquals("Bearer sbmcp_t", seen[0].headers[HttpHeaders.Authorization])
    }
}

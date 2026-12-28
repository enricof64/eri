// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.CleartextRefused
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

/** The guard of an app that allows cleartext for LAN devices: plain http leaves the device only towards the LAN or VPN. */
class LanOnlyCleartextTest {
    private val seen = mutableListOf<String>()

    private fun client(redirectTo: String? = null) = brainHttpClient(
        MockEngine { req ->
            seen += req.url.toString()
            if (redirectTo != null && req.url.host == "192.168.1.20") respond("", HttpStatusCode.Found, headersOf(HttpHeaders.Location, redirectTo))
            else respond("ok")
        },
        lanOnlyCleartext = true,
    )

    @Test fun plainHttpToAPublicHostNeverLeaves() = runTest {
        val e = assertFailsWith<CleartextRefused> { client().get("http://files.example.org/v1/files/spaces") { header(HttpHeaders.Authorization, "Bearer t") } }
        assertTrue(e.message!!.startsWith("CLEARTEXT"), "the screens map this word to 'needs https'")
        assertTrue(seen.isEmpty(), "nothing reached the engine")
    }

    @Test fun plainHttpToTheLanOrVpnPasses() = runTest {
        for (u in listOf("http://192.168.1.20:8080/x", "http://10.0.0.5/x", "http://100.100.1.2/x", "http://nas.local/x", "http://eri/x", "http://[fd00::5]/x", "http://localhost/x")) {
            client().get(u)
        }
        assertEquals(7, seen.size)
    }

    @Test fun httpsIsNeverTouched() = runTest {
        client().get("https://files.example.org/v1/files/spaces")
        assertEquals(listOf("https://files.example.org/v1/files/spaces"), seen)
    }

    @Test fun lookalikeHostsAreRefused() = runTest {
        for (u in listOf("http://127.0.0.1.example.org/x", "http://192.168.1.1.nip.example/x", "http://2130706433/x", "http://8.8.8.8/x")) {
            assertFailsWith<CleartextRefused> { client().get(u) }
        }
        assertTrue(seen.isEmpty())
    }

    @Test fun aRedirectToPublicHttpIsRefusedToo() = runTest {
        // a LAN device (or a spoofed answer on the LAN) that redirects to the internet: the hop is checked like the first request
        assertFailsWith<CleartextRefused> { client(redirectTo = "http://203.0.113.7/steal").get("http://192.168.1.20/start") }
        assertEquals(listOf("http://192.168.1.20/start"), seen, "the redirect hop was never sent")
    }

    @Test fun offByDefault() = runTest {
        brainHttpClient(MockEngine { seen += it.url.toString(); respond("ok") }).get("http://files.example.org/x")
        assertEquals(1, seen.size)
    }
}

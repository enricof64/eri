// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/** The safety signals of a message: the wire, which codes are shown, and the once-per-message rule. Invented data only. */
class SignalsTest {
    @Test fun theSignalsAreReadFromTheMessagesRoute() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val api = NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r -> seen += r
            respond("""{"signals":[{"code":"reply_to_differs","level":"warn","detail":"x@example.net"},{"code":"auth_absent","level":"info","detail":""}]}""", HttpStatusCode.OK, headersOf(HttpHeaders.ContentType, "application/json")) }))
        val s = api.signals("home", "i:1")
        assertEquals(HttpMethod.Get, seen.single().method); assertEquals("/v1/mail/mailboxes/home/messages/i:1/signals", seen.single().url.encodedPath.replace("%3A", ":"))
        assertEquals(listOf("reply_to_differs", "auth_absent"), s.map { it.code }); assertTrue(s[0].warn && !s[1].warn)
    }

    @Test fun onlyKnownCodesShowWarningsFirstEachOnce() {
        val shown = MessageSignals.shown(listOf(
            MessageSignal("auth_absent", "info"), MessageSignal("brand_new_code", "warn", "x"), MessageSignal("link_ip_host", "warn", "192.0.2.7"), MessageSignal("link_ip_host", "warn", "192.0.2.7"),
        ))
        assertEquals(listOf("link_ip_host", "auth_absent"), shown.map { it.code })
    }

    @Test fun everyCodeTheServerCanSendIsKnown() {
        assertEquals(11, MessageSignals.KNOWN.size)
    }

    private val b = FakeMailBackend({ 1L })

    @Test fun eachMessageIsAskedOnceAndNothingWhenOff() = runTest {
        b.signalList["m1"] = listOf(MessageSignal("auth_failed", "warn", "spf"))
        val c = SignalCards(b, this) { b.featureFlags.signals }
        c.ensure("home", "m1"); c.ensure("home", "m1"); c.ensure("home", "m2"); advanceUntilIdle()
        assertEquals(listOf("m1", "m2"), b.signalCalls); assertEquals("spf", c.found.value["m1"]!!.single().detail); assertTrue(c.found.value["m2"]!!.isEmpty())
        b.featureFlags = b.featureFlags.copy(signals = false)
        c.ensure("home", "m3"); advanceUntilIdle()
        assertEquals(2, b.signalCalls.size)
    }

    @Test fun aFailedAskIsRetriedNextTime() = runTest {
        val c = SignalCards(b, this) { true }
        b.offline = true; c.ensure("home", "m1"); advanceUntilIdle(); assertTrue(c.found.value.isEmpty())
        b.offline = false; c.ensure("home", "m1"); advanceUntilIdle(); assertTrue("m1" in c.found.value)
    }
}

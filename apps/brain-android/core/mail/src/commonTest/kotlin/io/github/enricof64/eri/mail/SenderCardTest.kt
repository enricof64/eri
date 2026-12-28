// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** The sender card: the request, the answer's shapes (known, unknown, cannot say) and the once-per-address rule. Invented data only. */
class SenderCardTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")

    @Test fun theCardIsAskedByAddressAndReadsTheServersShape() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val api = NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r ->
            seen += r
            respond("""{"address":"bob@example.org","known":true,"category":"people","contact":{"id":7,"name":"Bob Rossi","company":"Example Org","job":"Engineer","last_interaction":"2026-11-02","notes":2,"tags":["a"]}}""", HttpStatusCode.OK, json)
        }))
        val c = api.senderCard(" Bob@Example.org ")!!
        assertEquals("/v1/mail/senders/card", seen.single().url.encodedPath)
        assertEquals("bob@example.org", seen.single().url.parameters["address"])
        assertEquals(true, c.known); assertEquals("Bob Rossi", c.contact!!.name); assertEquals("2026-11-02", c.contact!!.lastInteraction); assertEquals(2, c.contact!!.notes)
    }

    @Test fun anAnswerThatCannotSayIsKnownNull() = runTest {
        val api = NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { respond("""{"address":"x@example.org","known":null}""", HttpStatusCode.OK, json) }))
        assertNull(api.senderCard("x@example.org")!!.known)
    }

    @Test fun notAnAddressIsNeverSent() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val api = NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r -> seen += r; respond("{}", HttpStatusCode.OK, json) }))
        assertNull(api.senderCard("not an address")); assertTrue(seen.isEmpty())
    }

    @Test fun eachAddressIsAskedOnceOnlyWhenOnAndNeverForTheOwnAddress() = runTest {
        val b = FakeMailBackend({ 1_798_000_000_000L })
        val s = SenderCards(b, this) { b.featureFlags.contacts }
        s.ensure("bob@example.org"); s.ensure("BOB@example.org"); s.ensure("zed@example.org"); s.ensure("alice@example.org", own = setOf("Alice@example.org"))
        advanceUntilIdle()
        assertEquals(listOf("bob@example.org", "zed@example.org"), b.senderCardCalls)
        assertEquals(true, s.cards.value["bob@example.org"]!!.known); assertEquals(false, s.cards.value["zed@example.org"]!!.known)
    }

    @Test fun withContactsOffNothingIsAsked() = runTest {
        val b = FakeMailBackend({ 1_798_000_000_000L }).also { it.featureFlags = it.featureFlags.copy(contacts = false) }
        val s = SenderCards(b, this) { b.featureFlags.contacts }
        s.ensure("bob@example.org"); advanceUntilIdle()
        assertTrue(b.senderCardCalls.isEmpty() && s.cards.value.isEmpty())
    }

    @Test fun aFailedAskIsRetriedNextTime() = runTest {
        val b = FakeMailBackend({ 1_798_000_000_000L })
        val s = SenderCards(b, this) { true }
        b.offline = true; s.ensure("bob@example.org"); advanceUntilIdle()
        assertTrue(s.cards.value.isEmpty())
        b.offline = false; s.ensure("bob@example.org"); advanceUntilIdle()
        assertEquals(true, s.cards.value["bob@example.org"]!!.known)
    }
}

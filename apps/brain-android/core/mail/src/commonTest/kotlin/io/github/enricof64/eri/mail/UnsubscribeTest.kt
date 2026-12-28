// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mail

import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.advanceUntilIdle
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertIs
import kotlin.test.assertTrue

/** The unsubscribe assistant: the wire shapes and the steps (offer, one tap, read, send, undo). Invented data only. */
class UnsubscribeTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()
    private fun api(body: String, status: HttpStatusCode = HttpStatusCode.OK) =
        NativeMailBackend("https://assist.example", "t", brainHttpClient(MockEngine { r -> seen += r; bodies += r.body.toByteArray().decodeToString(); respond(body, status, json) }))

    @Test fun theOfferIsReadFromTheMessagesOwnRoute() = runTest {
        val o = api("""{"methods":[{"method":"one_click","host":"lists.example.net"},{"method":"mailto","to":"leave@lists.example.net"}],"link_only":false,"host":"lists.example.net","sender":"a@b.c","list_id":"x"}""")
            .unsubscribeOffer("home", "i:1")!!
        assertEquals("/v1/mail/mailboxes/home/messages/i:1/unsubscribe", seen.single().url.encodedPath.replace("%3A", ":"))
        assertEquals(HttpMethod.Get, seen.single().method)
        assertEquals(listOf("one_click", "mailto"), o.methods.map { it.method }); assertEquals("leave@lists.example.net", o.methods[1].to)
    }

    @Test fun aTapPostsOnlyTheNamedMethodAndNothingElse() = runTest {
        val a = api("""{"method":"one_click","status":"done","host":"lists.example.net"}""")
        assertEquals("done", a.unsubscribe("home", "i:1", "one_click")!!.status)
        assertEquals(HttpMethod.Post, seen.single().method); assertEquals("""{"method":"one_click"}""", bodies.single())
        assertFailsWith<MailError> { a.unsubscribe("home", "i:1", "https://x.example/leave") }
        assertEquals(1, seen.size, "an unknown method never reaches the network")
    }

    @Test fun aMailtoAnswerCarriesTheDraftCard() = runTest {
        val r = api("""{"method":"mailto","card_id":"mc_${"a".repeat(32)}","nonce":"n1","card":{"id":"mc_${"a".repeat(32)}","state":"draft","to":["leave@lists.example.net"],"subject":"unsubscribe","body":"Please unsubscribe."}}""")
            .unsubscribe("home", "i:1", "mailto")!!
        assertEquals("n1", r.nonce); assertEquals(listOf("leave@lists.example.net"), r.card.to)
    }

    private val b = FakeMailBackend({ 1_798_000_000_000L })

    @Test fun oneClickEndsWithWhatTheSenderAnswered() = runTest {
        val c = UnsubscribeController(b, this)
        c.open("home", "c06.m0"); advanceUntilIdle(); assertIs<UnsubState.Offer>(c.state.value["c06.m0"])
        b.oneClickStatus = "refused"; c.run("c06.m0", "one_click"); advanceUntilIdle()
        assertEquals(UnsubState.Done("refused", "lists.example.net"), c.state.value["c06.m0"])
    }

    @Test fun aNoteIsOnlyADraftUntilThePersonSendsItAndCanBeUndone() = runTest {
        val c = UnsubscribeController(b, this)
        c.open("home", "c06.m0"); advanceUntilIdle(); c.run("c06.m0", "mailto"); advanceUntilIdle()
        assertIs<UnsubState.Review>(c.state.value["c06.m0"]); assertTrue(b.sent.isEmpty(), "nothing left yet")
        c.send("c06.m0"); advanceUntilIdle()
        assertIs<UnsubState.Sent>(c.state.value["c06.m0"]); assertEquals(listOf("leave@lists.example.net"), b.sent.single().to)
        c.undo("c06.m0"); advanceUntilIdle()
        assertTrue(b.sent.isEmpty() && "c06.m0" !in c.state.value)
    }

    @Test fun closingADraftDiscardsItOnTheServer() = runTest {
        val c = UnsubscribeController(b, this)
        c.open("home", "c06.m0"); advanceUntilIdle(); c.run("c06.m0", "mailto"); advanceUntilIdle()
        val id = (c.state.value["c06.m0"] as UnsubState.Review).answer.cardId
        c.close("c06.m0"); advanceUntilIdle()
        assertTrue(id !in b.cards && b.sent.isEmpty())
    }

    @Test fun aRefusalFromTheServerIsShownWithItsCode() = runTest {
        b.featureFlags = b.featureFlags.copy(unsubscribe = false)
        val c = UnsubscribeController(b, this)
        c.open("home", "c06.m0"); advanceUntilIdle()
        assertEquals(UnsubState.Failed("mail.unsubscribe_disabled"), c.state.value["c06.m0"])
    }

    @Test fun aRunWithoutAnOfferDoesNothing() = runTest {
        val c = UnsubscribeController(b, this)
        c.run("c06.m0", "one_click"); advanceUntilIdle()
        assertTrue(b.unsubCalls.isEmpty())
    }
}

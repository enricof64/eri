// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.filing.FilingFolders
import io.github.enricof64.eri.shared.filing.FilingItemRef
import io.github.enricof64.eri.shared.filing.FilingPolicyView
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.FilingApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class FilingApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        FilingApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    private val card = """{"cards":[{"id":"c1","nonce":"n1","state":"open","source":"inbox","name":"Gas bill.pdf","folder":{"space":"houses","uid":"u1","path":["Elm Street","Bills"]},
        "reason":"Like the others.","warning":"","default":"folder","others":[{"space":"houses","uid":"u2","path":["Works"]}],"future_field":1}],"counts":{"open":1,"later":2}}"""

    @Test fun readsTheCardsAndIgnoresWhatItDoesNotKnow() = runTest {
        val c = api(body = card).cards()
        assertEquals("/v1/filing/cards", seen.single().url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen.single().headers[HttpHeaders.Authorization])
        assertEquals("Elm Street / Bills", c.cards.single().folder.text)
        assertEquals("Works", c.cards.single().others.single().text)
        assertFalse(c.cards.single().keepFirst)
        assertEquals(2, c.counts["later"])
    }

    @Test fun everyTapCarriesTheNonceAndTheFolderOnlyForAnotherPlace() = runTest {
        val a = api(body = """{"ok":true,"result":"done","log_id":"x"}""")
        a.answerCard("c1", "approve", "n1")
        assertEquals("/v1/filing/cards/c1/approve", seen.last().url.encodedPath)
        assertEquals(HttpMethod.Post, seen.last().method)
        assertEquals("""{"nonce":"n1"}""", bodies.last())
        a.answerCard("c1", "other", "n1", "houses", "u2", anyway = true)
        assertEquals("/v1/filing/cards/c1/other", seen.last().url.encodedPath)
        assertTrue(bodies.last().contains(""""space":"houses"""") && bodies.last().contains(""""folder":"u2"""") && bodies.last().contains(""""anyway":true"""))
        a.answerCard("c1", "keep", "n1", "houses", "u2")
        assertEquals("""{"nonce":"n1"}""", bodies.last(), "a folder means nothing for «never move it»")
    }

    @Test fun aRefusalKeepsItsStableCode() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.Conflict, """{"error":{"code":"filing.sensitive_shared","message":"Bob sees it"}}""").answerCard("c1", "approve", "n1")
        }
        assertEquals(409, e.status); assertEquals("filing.sensitive_shared", e.code)
        val off = assertFailsWith<BrainApiException> { api(HttpStatusCode.Conflict, """{"error":{"code":"filing.off","message":"off"}}""").cards() }
        assertEquals("filing.off", off.code)
    }

    @Test fun theSessionStartsAndEveryItemIsAnsweredWithItsFingerprint() = runTest {
        val step = """{"session":{"session":"s1","seconds_left":300,"kind":"group","id":"g:abc","folder":["Bills"],
            "items":[{"id":"a","name":"Gas A.pdf","fp":"f1","needs_anyway":false},{"id":"b","name":"Gas B.pdf","fp":"f2"}]}}"""
        val s = api(body = step).startSession()
        assertEquals("/v1/filing/session/start", seen.last().url.encodedPath)
        assertEquals("g:abc", s.id); assertTrue(s.known); assertEquals(listOf("Gas A.pdf", "Gas B.pdf"), s.items.map { it.label })
        val a = api(body = """{"done":2,"refused":0,"detail":"","session":{"session":"s1","closed":true,"message":"All tidy, for now.","left":0}}""")
        val r = a.answerStep("s1", "g:abc", "yes", listOf(FilingItemRef("a", "f1"), FilingItemRef("b", "f2")))
        assertEquals("/v1/filing/session/s1/answer", seen.last().url.encodedPath)
        assertEquals("""{"step":"g:abc","action":"yes","items":[{"id":"a","fp":"f1"},{"id":"b","fp":"f2"}]}""", bodies.last())
        assertEquals(2, r.done); assertTrue(r.session!!.closed)
        a.answerStep("s1", "g:abc", "skip", listOf(FilingItemRef("a", "f1")))
        assertEquals("""{"step":"g:abc","action":"skip"}""", bodies.last(), "only a yes carries items")
        a.answerStep("s1", "c9", "yes", emptyList(), anyway = true)
        assertTrue(bodies.last().contains(""""anyway":true"""))
    }

    @Test fun anAuditFindingReadsAsOldToNewAndAnUnknownStepIsNotKnown() = runTest {
        val s = BrainJson.decodeFromString(io.github.enricof64.eri.shared.filing.FilingStep.serializer(),
            """{"session":"s","kind":"audit","id":"a:1","items":[{"id":"1","kind":"rename","path":["Elm","001 old.pdf"],"to":"old.pdf","fp":"f","actionable":true},{"id":"2","kind":"duplicate","path":["x"],"fp":"","actionable":false}]}""")
        assertEquals("Elm / 001 old.pdf", s.items[0].label); assertEquals("old.pdf", s.items[0].target); assertFalse(s.items[1].actionable)
        assertFalse(BrainJson.decodeFromString(io.github.enricof64.eri.shared.filing.FilingStep.serializer(), """{"kind":"from_the_future","id":"z"}""").known)
    }

    @Test fun anotherPlaceOffersOnlyFoldersThePolicyListsWithAnId() = runTest {
        val v = api(body = """{"policy":{"taxonomy":[{"name":"Elm Street","uid":"u1","children":[{"name":"Bills","uid":"u2"},{"name":"Planned"}]},{"name":"Archive","uid":"u9","role":"archive"}]}}""").policy("houses")
        assertEquals("/v1/filing/policy/houses", seen.last().url.encodedPath)
        val all = FilingFolders.pickable("houses", v)
        assertEquals(listOf("Elm Street", "Elm Street / Bills"), all.map { it.text })
        assertEquals(listOf("u2"), FilingFolders.search(all, "BILL").map { it.uid })
        assertEquals(emptyList(), FilingFolders.pickable("x", FilingPolicyView()))
    }
}

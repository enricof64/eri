// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.history.ChatPrefs
import io.github.enricof64.eri.shared.net.HistoryApi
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
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** Brain documents of the citations and the chat preferences (SPEC §37). */
class ChatSourcesApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(body: String) =
        HistoryApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; respond(body, headers = json) }))

    @Test fun documentIdTravelsInTheQueryWithTheOwner() = runTest {
        val d = api("""{"doc_id":"/Docs/a b.pdf","title":"Bolletta","chunks":[{"index":0,"text":"Prima parte"},{"index":1,"text":" Seconda "}],"extra":1}""")
            .document("/Docs/a b.pdf", "alice")
        val u = seen.single().url
        assertEquals("/v1/app/document", u.encodedPath)
        assertEquals("/Docs/a b.pdf", u.parameters["doc_id"])
        assertTrue("%2F" in u.encodedQuery, u.encodedQuery)
        assertEquals("alice", u.parameters["user_id"])
        assertEquals("Bolletta", d.title)
        assertEquals("Prima parte\n\nSeconda", d.text)
    }

    @Test fun documentWithoutOwnerSendsNoUserId() = runTest {
        api("""{"chunks":[]}""").document("nextcloud:1", null)
        assertFalse("user_id" in seen.single().url.parameters.names())
    }

    @Test fun prefsAreReadAndPut() = runTest {
        val a = api("""{"show_thinking":false}""")
        assertEquals(false, a.chatPrefs().showThinking)
        assertEquals(false, a.setChatPrefs(ChatPrefs(showThinking = false)).showThinking)
        val put = seen.last()
        assertEquals(HttpMethod.Put, put.method)
        assertEquals("/v1/app/chat/prefs", put.url.encodedPath)
        assertEquals("""{"show_thinking":false}""", put.body.toByteArray().decodeToString())
        // an older server's empty object: the default (shown)
        assertEquals(true, api("{}").chatPrefs().showThinking)
    }
}

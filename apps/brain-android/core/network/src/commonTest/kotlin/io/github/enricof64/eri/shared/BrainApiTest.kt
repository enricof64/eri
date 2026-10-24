package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.AssistRequest
import io.github.enricof64.eri.shared.model.TaskUpdate
import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.assistWebSocketUrl
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.MockRequestHandleScope
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.request.HttpRequestData
import io.ktor.client.request.HttpResponseData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertTrue

class BrainApiTest {

    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(handler: suspend MockRequestHandleScope.(HttpRequestData) -> HttpResponseData): BrainApi {
        val engine = MockEngine { req -> seen += req; handler(req) }
        return BrainApi("https://assist.example/", "sbmcp_test", brainHttpClient(engine))
    }

    @Test fun meSendsBearerAndParses() = runTest {
        val a = api { respond("""{"user_id":"alice","scope":"alice+family","display_name":"Alice"}""", headers = json) }
        val me = a.me()
        assertEquals("alice", me.userId)
        val r = seen.single()
        assertEquals("https://assist.example/v1/me", r.url.toString())
        assertEquals("Bearer sbmcp_test", r.headers[HttpHeaders.Authorization])
    }

    @Test fun errorBodyIsMapped() = runTest {
        val a = api { respond("""{"error":{"code":"invalid_token","message":"token revocato"}}""", HttpStatusCode.Unauthorized, json) }
        val e = assertFailsWith<BrainApiException> { a.me() }
        assertEquals(401, e.status); assertEquals("invalid_token", e.code); assertEquals("token revocato", e.message)
        assertTrue(e.isAuth)
    }

    @Test fun nonJsonErrorKeepsText() = runTest {
        val a = api { respond("Bad Gateway", HttpStatusCode.BadGateway) }
        val e = assertFailsWith<BrainApiException> { a.today() }
        assertEquals(502, e.status); assertEquals("http_502", e.code); assertEquals("Bad Gateway", e.message)
    }

    @Test fun networkErrorHasStatusZero() = runTest {
        val a = api { throw RuntimeException("Unable to resolve host") }
        val e = assertFailsWith<BrainApiException> { a.me() }
        assertTrue(e.isNetwork); assertEquals("network", e.code)
    }

    @Test fun assistPostsJson() = runTest {
        val a = api { respond("""{"session_id":"s9","text":"Ciao Alice","device_actions":[],"timings":{"total":812}}""", headers = json) }
        val r = a.assist(AssistRequest(text = "ciao"))
        assertEquals("s9", r.sessionId); assertEquals(812.0, r.timings!!.total)
        val req = seen.single()
        assertEquals(HttpMethod.Post, req.method)
        assertEquals("/v1/assist", req.url.encodedPath)
        val body = req.body.toByteArray().decodeToString()
        assertTrue("\"text\":\"ciao\"" in body, body)
    }

    @Test fun listEndpointsAcceptWrappedResults() = runTest {
        val a = api { req ->
            when (req.url.encodedPath) {
                "/v1/app/memories" -> respond("""{"results":[{"id":"m1","memory":"Bob ama il tè"}]}""", headers = json)
                "/v1/app/calendar" -> respond("""{"start":"x","end":"y","events":[{"uid":"e1","summary":"Cena"}]}""", headers = json)
                "/v1/app/tasks" -> respond("""[{"id":3,"title":"Bollo"}]""", headers = json)
                "/v1/app/contacts" -> respond("""{"contacts":[{"id":4,"complete_name":"Marco"}]}""", headers = json)
                else -> respond("{}", headers = json)
            }
        }
        assertEquals("Bob ama il tè", a.memories("tè", 5).single().memory)
        assertEquals("q=t%C3%A8&limit=5", seen.last().url.encodedQuery)
        assertEquals("Cena", a.calendar("2026-10-01", "2026-10-31").single().summary)
        assertEquals("from=2026-10-01&to=2026-10-31", seen.last().url.encodedQuery)
        assertEquals("Bollo", a.tasks().single().title)
        assertEquals("Marco", a.contacts("mar").single().label)
    }

    @Test fun updateTaskPath() = runTest {
        val a = api { respond("{}", headers = json) }
        a.updateTask("12", TaskUpdate(done = true))
        assertEquals("/v1/app/tasks/12", seen.single().url.encodedPath)
        assertEquals(HttpMethod.Post, seen.single().method)
    }

    @Test fun todayGoesToAppToday() = runTest {
        val a = api { respond("""{"date":"2026-10-06","events":[],"tasks":{"open_count":0},"birthdays":[],"reminders":[],"journal":null}""", headers = json) }
        assertEquals("2026-10-06", a.today().date)
        assertEquals("/v1/app/today", seen.single().url.encodedPath)
    }

    @Test fun urls() {
        assertEquals("https://assist.example.com", normalizeServerUrl(" assist.example.com/ "))
        assertEquals("http://192.168.0.10:8790", normalizeServerUrl("http://192.168.0.10:8790/"))
        assertEquals("wss://assist.example.com/v1/assist/ws", assistWebSocketUrl("https://assist.example.com"))
        assertEquals("ws://192.168.0.10:8790/v1/assist/ws", assistWebSocketUrl("http://192.168.0.10:8790/"))
    }
}

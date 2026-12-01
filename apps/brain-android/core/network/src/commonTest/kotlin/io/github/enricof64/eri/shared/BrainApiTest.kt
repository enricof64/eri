// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.AssistRequest
import io.github.enricof64.eri.shared.model.ChatAssistMessage
import io.github.enricof64.eri.shared.model.PhoneSmsItem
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

    // ── messaging AI (ERI Messaggi, roadmap items 5+7) ───────────────────────

    @Test fun transcribeMessageSendsEventIdAsQueryParam() = runTest {
        val a = api { respond("""{"text":"compra il pane"}""", headers = json) }
        // A real Matrix event id (`$abc/def+==`) exercises exactly the "query parameter, never
        // string concatenation" requirement this method's own doc calls out — `/`/`+`/`=` would
        // corrupt a hand-built path.
        val eventId = "\$abc/def+=="
        val text = a.transcribeMessage(eventId, byteArrayOf(1, 2, 3), "audio/ogg", "voice-note.ogg")
        assertEquals("compra il pane", text)
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method)
        assertEquals("/v1/messaging/transcribe", r.url.encodedPath)
        assertEquals(eventId, r.url.parameters["event_id"])
        assertEquals("Bearer sbmcp_test", r.headers[HttpHeaders.Authorization])
    }

    @Test fun gifsAvailableIsFalseOn501And404ButErrorsOtherwise() = runTest {
        assertEquals(true, api { respond("{\"enabled\":true}", headers = json) }.gifsAvailable())
        assertEquals(false, api { respond("{\"error\":{\"code\":\"gifs.not_configured\",\"message\":\"x\"}}", HttpStatusCode.NotImplemented, json) }.gifsAvailable())
        assertEquals(false, api { respond("{}", HttpStatusCode.NotFound, json) }.gifsAvailable())
        assertFailsWith<BrainApiException> { api { respond("{}", HttpStatusCode.InternalServerError, json) }.gifsAvailable() }
    }

    @Test fun gifsSearchSendsQueryAndParsesItemsAndOnlyProxyPathsAreFetched() = runTest {
        val a = api { respond("{\"items\":[{\"id\":\"1\",\"mime\":\"image/gif\",\"width\":3,\"height\":2,\"url\":\"/v1/gifs/media/t1\",\"preview_url\":\"/v1/gifs/media/t2\"}],\"has_next\":true}", headers = json) }
        val page = a.gifsSearch("gatto & cane")
        assertEquals("gatto & cane", seen.single().url.parameters["q"])
        assertEquals("/v1/gifs/search", seen.single().url.encodedPath)
        assertEquals("/v1/gifs/media/t2", page.items.single().previewUrl)
        assertEquals(true, page.hasNext)
        assertFailsWith<IllegalArgumentException> { a.gifBytes("https://evil.example/x.gif") }
    }

    @Test fun transcribeMessageErrorsKeepCode() = runTest {
        val a = api { respond("""{"error":{"code":"audio.too_large","message":"too big"}}""", HttpStatusCode.PayloadTooLarge, json) }
        val e = assertFailsWith<BrainApiException> { a.transcribeMessage("\$e1", byteArrayOf(), "audio/ogg", "f.ogg") }
        assertEquals("audio.too_large", e.code)
        assertEquals(413, e.status)
    }

    @Test fun summarizeMessagePostsJsonAndEventId() = runTest {
        val a = api { respond("""{"summary":"Riassunto breve."}""", headers = json) }
        val summary = a.summarizeMessage("\$e2", "un messaggio molto lungo" )
        assertEquals("Riassunto breve.", summary)
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method)
        assertEquals("/v1/messaging/summarize", r.url.encodedPath)
        assertEquals("\$e2", r.url.parameters["event_id"])
        assertTrue(r.body.toByteArray().decodeToString().contains("un messaggio molto lungo"))
    }

    @Test fun summarizeMessageNeverThrowsOnLlmFailureButKeeps422ForEmptyText() = runTest {
        val a = api { respond("""{"error":{"code":"text.empty","message":"empty"}}""", HttpStatusCode.UnprocessableEntity, json) }
        val e = assertFailsWith<BrainApiException> { a.summarizeMessage("\$e3", "") }
        assertEquals("text.empty", e.code)
        assertEquals(422, e.status)
    }

    @Test fun pendingRepliesDecodesABareArray() = runTest {
        val a = api {
            respond(
                """[{"room_id":"!r1","contact_name":"Marco Neri","hours_since":20.5,"gloss":"chiedeva della palestra"}]""",
                headers = json,
            )
        }
        val list = a.pendingReplies()
        assertEquals(1, list.size)
        assertEquals("!r1", list.single().roomId)
        assertEquals("Marco Neri", list.single().contactName)
        assertEquals(20.5, list.single().hoursSince)
        val r = seen.single()
        assertEquals(HttpMethod.Get, r.method)
        assertEquals("/v1/messaging/pending-replies", r.url.encodedPath)
    }

    @Test fun phoneSmsBatchPostsTheMessagesAndDecodesTheCounts() = runTest {
        val a = api { respond("""{"received":2,"stored":2,"inserted":1}""", headers = json) }
        val r = a.phoneSmsBatch(listOf(
            PhoneSmsItem("600000001", "+33600000001", "in", "synthetic", 1_700_000_000_000),
            PhoneSmsItem("600000001", "+33600000001", "out", "synthetic reply", 1_700_000_001_000),
        ))
        assertEquals(1, r.inserted)
        val req = seen.single()
        assertEquals(HttpMethod.Post, req.method)
        assertEquals("/v1/messaging/phone-sms", req.url.encodedPath)
    }

    @Test fun phoneSmsStatusAndEraseUseTheirOwnRoutes() = runTest {
        val a = api { respond("""{"count":3,"last_message_ms":5,"last_sync_ms":9,"deleted":3}""", headers = json) }
        assertEquals(3, a.phoneSmsStatus().count)
        assertEquals(3, a.phoneSmsErase().deleted)
        assertEquals(listOf(HttpMethod.Get, HttpMethod.Delete), seen.map { it.method })
        assertEquals(listOf("/v1/messaging/phone-sms/status", "/v1/messaging/phone-sms"), seen.map { it.url.encodedPath })
    }

    @Test fun pendingRepliesEmptyArrayIsNotAnError() = runTest {
        val a = api { respond("[]", headers = json) }
        assertEquals(emptyList(), a.pendingReplies())
    }

    @Test fun pendingRepliesScopePrimaryOnlyIsNotNetworkOrAuthSpecial() = runTest {
        val a = api { respond("""{"error":{"code":"scope.primary_only","message":"primary only"}}""", HttpStatusCode.Forbidden, json) }
        val e = assertFailsWith<BrainApiException> { a.pendingReplies() }
        assertEquals("scope.primary_only", e.code)
        assertEquals(403, e.status)
        assertTrue(e.isAuth)
        assertTrue(!e.isNetwork)
    }

    @Test fun pendingRepliesMatrixNotConfiguredIs503() = runTest {
        val a = api { respond("""{"error":{"code":"messaging.matrix_not_configured","message":"not configured"}}""", HttpStatusCode.ServiceUnavailable, json) }
        val e = assertFailsWith<BrainApiException> { a.pendingReplies() }
        assertEquals("messaging.matrix_not_configured", e.code)
        assertEquals(503, e.status)
    }

    // ── chat assist panel (Riassunto / Chiedi a ERI / Bozza di risposta) ─────

    @Test fun chatSummaryPostsMessagesIncludingFromMe() = runTest {
        val a = api { respond("""{"summary":"Si vedono stasera alle 20."}""", headers = json) }
        val summary = a.chatSummary(
            listOf(ChatAssistMessage(sender = "Me", body = "ci vediamo stasera?", fromMe = true), ChatAssistMessage(sender = "Marco", body = "sì, alle 20")),
        )
        assertEquals("Si vedono stasera alle 20.", summary)
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method)
        assertEquals("/v1/messaging/chat-summary", r.url.encodedPath)
        val body = r.body.toByteArray().decodeToString()
        // `from_me`, not `fromMe` — no project-wide snake_case strategy (Messaging.kt's own doc):
        // an un-annotated field would silently vanish from the wire instead of failing loudly.
        assertTrue("\"from_me\":true" in body, body)
        assertTrue("\"sender\":\"Marco\"" in body, body)
    }

    @Test fun chatAskPostsQuestionAndParsesAnswer() = runTest {
        val a = api { respond("""{"answer":"Sì, sei libero."}""", headers = json) }
        val answer = a.chatAsk(listOf(ChatAssistMessage(sender = "Marco", body = "sei libero domani?")), "sono libero domani sera?")
        assertEquals("Sì, sei libero.", answer)
        val r = seen.single()
        assertEquals("/v1/messaging/chat-ask", r.url.encodedPath)
        assertTrue(r.body.toByteArray().decodeToString().contains("sono libero domani sera?"))
    }

    @Test fun chatDraftReplySendsOptionalInstructionAndParsesDraft() = runTest {
        val a = api { respond("""{"draft":"Ciao, oggi non posso venire."}""", headers = json) }
        val draft = a.chatDraftReply(listOf(ChatAssistMessage(sender = "Marco", body = "vieni stasera?")), "dì che non posso venire")
        assertEquals("Ciao, oggi non posso venire.", draft)
        val r = seen.single()
        assertEquals("/v1/messaging/chat-draft-reply", r.url.encodedPath)
        assertTrue(r.body.toByteArray().decodeToString().contains("dì che non posso venire"))
    }

    @Test fun chatAssistFailuresSurfaceTheirCode() = runTest {
        val a = api { respond("""{"error":{"code":"http_500","message":"turn failed"}}""", HttpStatusCode.InternalServerError, json) }
        val e = assertFailsWith<BrainApiException> { a.chatAsk(listOf(ChatAssistMessage(sender = "Marco")), "?") }
        assertEquals("http_500", e.code)
        assertEquals(500, e.status)
    }

    // ── inbox-wide ask (header orb panel) ────────────────────────────────────

    @Test fun inboxAskPostsQuestionWithNoMessagesAndParsesAnswer() = runTest {
        val a = api { respond("""{"answer":"Marco aspetta una risposta da due giorni."}""", headers = json) }
        val answer = a.inboxAsk("chi sta aspettando una mia risposta?")
        assertEquals("Marco aspetta una risposta da due giorni.", answer)
        val r = seen.single()
        assertEquals(HttpMethod.Post, r.method)
        assertEquals("/v1/messaging/inbox-ask", r.url.encodedPath)
        val sent = r.body.toByteArray().decodeToString()
        assertTrue(sent.contains("chi sta aspettando una mia risposta?"))
        assertTrue(!sent.contains("\"messages\""))   // unlike chatAsk: no conversation uploaded here
    }

    @Test fun inboxAskScopePrimaryOnlySurfacesAsABrainApiException() = runTest {
        val a = api { respond("""{"error":{"code":"scope.primary_only","message":"primary only"}}""", HttpStatusCode.Forbidden, json) }
        val e = assertFailsWith<BrainApiException> { a.inboxAsk("sono libero stasera?") }
        assertEquals("scope.primary_only", e.code)
        assertEquals(403, e.status)
    }
}

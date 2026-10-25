package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.NewsApi
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.news.NewsStatus
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.HttpStatusCode
import io.ktor.http.headersOf
import kotlinx.coroutines.test.runTest
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonObject
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

class NewsApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        NewsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req.url.encodedPath + "?" + (req.url.encodedQuery ?: "")
            respond(body, status, json)
        }))

    @Test fun statusParsing() = runTest {
        val s = api(body = """{"linked":true,"enabled":true,"counts":{"stories":42,"visible":35,"unread":8}}""").status()
        assertEquals(true, s.linked)
        assertEquals(true, s.enabled)
        assertEquals(42, s.counts.stories)
        assertEquals(35, s.counts.visible)
        assertEquals(8, s.counts.unread)
    }

    @Test fun itemsParsing() = runTest {
        val resp = api(body = """{"sections":["Mondo","Italia"],"priority_sections":["Mondo"],"stories":[{"id":1,"title":"Titolo","url":"https://news.example.com/story","summary":"Riassunto breve","why":"Riguarda la tua categoria","section":"Mondo","score":2,"rank":2.5,"published":1698000000,"sources":[{"feed":"Il Post","url":"https://news.example.com/1","item_id":"post1"}],"state":"new","feedback":null,"priority":true,"low":false}],"low_count":0,"hidden_count":0}""")
            .items()
        assertEquals(2, resp.sections.size)
        assertEquals(1, resp.stories.size)
        assertEquals("Titolo", resp.stories[0].title)
        assertEquals("Mondo", resp.stories[0].section)
        assertEquals(1, resp.stories[0].sources.size)
        assertEquals("Il Post", resp.stories[0].sources[0].feed)
    }

    @Test fun itemsWithMissingFields() = runTest {
        val resp = api(body = """{"stories":[{"id":1,"title":"Breve"}],"sections":[],"priority_sections":[]}""")
            .items()
        assertEquals(1, resp.stories.size)
        assertEquals("Breve", resp.stories[0].title)
        assertEquals("", resp.stories[0].summary)
        assertEquals(0, resp.stories[0].score)
        assertNull(resp.stories[0].published)
    }

    @Test fun feedbackAction() = runTest {
        val story = api(body = """{"id":1,"title":"Titolo","state":"read","feedback":"up"}""")
            .feedback(1, "up")
        assertEquals("read", story?.state)
        assertEquals("up", story?.feedback)
    }

    @Test fun feedbackNotFound() = runTest {
        val story = api(HttpStatusCode.NotFound, """{"error":{"code":"not_found","message":"Story not found"}}""")
            .feedback(999, "up")
        assertNull(story)
    }

    @Test fun errorHandling() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.Unauthorized, """{"error":{"code":"auth.token_invalid","message":"Token invalid"}}""")
                .status()
        }
        assertEquals("auth.token_invalid", e.code)
        assertEquals(401, e.status)
        assertTrue(e.isAuth)
    }

    @Test fun itemsQueryParameters() = runTest {
        api(body = """{"stories":[],"sections":[],"priority_sections":[]}""")
            .items(includeLow = true, section = "Mondo", limit = 50)
        val url = seen[0]
        assertEquals("/v1/news/items", url.substringBefore("?"))
        assertTrue(url.contains("include_low=true"))
        assertTrue(url.contains("section=Mondo"))
        assertTrue(url.contains("limit=50"))
    }
}

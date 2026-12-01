// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.SectionsApi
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
import kotlin.test.assertContentEquals
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertNull
import kotlin.test.assertTrue

class NewsSectionsApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        SectionsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req.url.encodedPath + "?" + req.url.encodedQuery
            respond(body, status, json)
        }))

    @Test fun newsStatusParsing() = runTest {
        val s = api(body = """{"linked":true,"enabled":true,"counts":{"stories":42,"visible":35,"unread":8}}""").newsStatus()
        assertEquals(true, s.linked)
        assertEquals(true, s.enabled)
        assertEquals(42, s.counts.stories)
        assertEquals(35, s.counts.visible)
        assertEquals(8, s.counts.unread)
    }

    @Test fun newsItemsParsing() = runTest {
        val resp = api(body = """{"sections":["Mondo","Italia"],"priority_sections":["Mondo"],"stories":[{"id":1,"title":"Titolo","url":"https://news.example.com/story","summary":"Riassunto breve","why":"Riguarda la tua categoria","section":"Mondo","score":2,"rank":2.5,"published":1698000000,"sources":[{"feed":"Example Feed","url":"https://news.example.com/1","item_id":"post1"}],"state":"new","feedback":null,"priority":true,"low":false}],"low_count":0,"hidden_count":0}""")
            .newsItems()
        assertEquals(2, resp.sections.size)
        assertEquals(1, resp.stories.size)
        assertEquals("Titolo", resp.stories[0].title)
        assertEquals("Mondo", resp.stories[0].section)
        assertEquals(1, resp.stories[0].sources.size)
        assertEquals("Example Feed", resp.stories[0].sources[0].feed)
    }

    @Test fun newsItemsWithMissingFields() = runTest {
        val resp = api(body = """{"stories":[{"id":1,"title":"Breve"}],"sections":[],"priority_sections":[]}""")
            .newsItems()
        assertEquals(1, resp.stories.size)
        assertEquals("Breve", resp.stories[0].title)
        assertEquals("", resp.stories[0].summary)
        assertEquals(0, resp.stories[0].score)
        assertNull(resp.stories[0].published)
    }

    @Test fun newsItemsWithImage() = runTest {
        val resp = api(body = """{"sections":[],"priority_sections":[],"stories":[{"id":1,"title":"Breve","image":"https://news.example.com/a.jpg","image_url":"/v1/news/image/1"}],"low_count":0,"hidden_count":0}""")
            .newsItems()
        assertEquals(1, resp.stories.size)
        assertEquals("https://news.example.com/a.jpg", resp.stories[0].image)
        assertEquals("/v1/news/image/1", resp.stories[0].imageUrl)
    }

    @Test fun newsImageReturnsBytes() = runTest {
        val imageBytes = byteArrayOf(0xFF.toByte(), 0xD8.toByte(), 0xFF.toByte())
        val a = SectionsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req.url.encodedPath + "?" + req.url.encodedQuery
            assertEquals("/v1/news/image/1", req.url.encodedPath)
            assertTrue(req.headers["Authorization"]?.startsWith("Bearer ") ?: false)
            respond(imageBytes, headers = headersOf(HttpHeaders.ContentType, "image/jpeg"))
        }))
        val result = a.newsImage(1)
        assertContentEquals(imageBytes, result)
    }

    @Test fun newsFeedbackAction() = runTest {
        val story = api(body = """{"story":{"id":1,"title":"Titolo","state":"read","feedback":"up"},"freshrss_synced":true}""")
            .newsFeedback(1, "up")
        assertEquals("read", story?.state)
        assertEquals("up", story?.feedback)
    }

    @Test fun newsFeedbackNotFound() = runTest {
        val story = api(HttpStatusCode.NotFound, """{"error":{"code":"not_found","message":"Story not found"}}""")
            .newsFeedback(999, "up")
        assertNull(story)
    }

    @Test fun newsPrefs() = runTest {
        val prefs = api(body = """{"enabled":true,"sections":["Mondo","Tech"],"priority_sections":["Tech"],"editions":[{"key":"morning","time":"07:30","enabled":true},{"key":"evening","time":"19:00","enabled":false}],"conversation_id":"conv-123"}""")
            .newsPrefs()
        assertEquals(true, prefs.enabled)
        assertEquals(2, prefs.sections.size)
        assertEquals("Tech", prefs.prioritySections[0])
        assertEquals(2, prefs.editions.size)
        assertEquals("morning", prefs.editions[0].key)
        assertEquals("07:30", prefs.editions[0].time)
        assertEquals(true, prefs.editions[0].enabled)
        assertEquals("evening", prefs.editions[1].key)
        assertEquals("19:00", prefs.editions[1].time)
        assertEquals(false, prefs.editions[1].enabled)
        assertEquals("conv-123", prefs.conversationId)
    }

    @Test fun newsRefresh() = runTest {
        val result = api(body = """{"new":3,"classified":3,"pending":12,"read_synced":0}""")
            .newsRefresh()
        assertEquals(3, result.new)
        assertEquals(3, result.classified)
        assertEquals(12, result.pending)
        assertEquals(0, result.readSynced)
    }

    @Test fun newsSetSubtopics() = runTest {
        val prefs = api(body = """{"enabled":true,"sections":["Mondo","Tech"],"priority_sections":[],"editions":[],"subtopics":{"Tech":["AI","Blockchain"]}}""")
            .newsSetSubtopics(mapOf("Tech" to listOf("AI", "Blockchain")))
        assertEquals(true, prefs.enabled)
        assertEquals(mapOf("Tech" to listOf("AI", "Blockchain")), prefs.subtopics)
        val url = seen[0]
        assertEquals("/v1/news/prefs", url.substringBefore("?"))
    }

    @Test fun newsItemsQueryParameters() = runTest {
        api(body = """{"stories":[],"sections":[],"priority_sections":[]}""")
            .newsItems(section = "Tech", limit = 20)
        val url = seen[0]
        assertEquals("/v1/news/items", url.substringBefore("?"))
        assertTrue(url.contains("section=Tech"))
        assertTrue(url.contains("limit=20"))
    }

    @Test fun errorHandling() = runTest {
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.Unauthorized, """{"error":{"code":"auth.token_invalid","message":"Token invalid"}}""")
                .newsStatus()
        }
        assertEquals("auth.token_invalid", e.code)
        assertEquals(401, e.status)
        assertTrue(e.isAuth)
    }
}

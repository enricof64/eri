// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.agenda.PhoneEvent
import io.github.enricof64.eri.shared.agenda.PhoneEventsUpload
import io.github.enricof64.eri.shared.net.AgendaApi
import io.github.enricof64.eri.shared.net.BrainApiException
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
import kotlinx.serialization.json.Json
import kotlinx.serialization.json.jsonArray
import kotlinx.serialization.json.jsonObject
import kotlinx.serialization.json.jsonPrimitive
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith
import kotlin.test.assertFalse
import kotlin.test.assertTrue

class AgendaApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val bodies = mutableListOf<String>()

    private fun api(status: HttpStatusCode = HttpStatusCode.OK, body: String) =
        AgendaApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            bodies += req.body.toByteArray().decodeToString()
            respond(body, status, json)
        }))

    @Test fun partialPrefsUpdate() = runTest {
        val p = api(body = """{"enabled":true,"time":"07:00","days":[0,1,2,3,4]}""")
            .updatePrefs(time = "07:00", days = listOf(0, 1, 2, 3, 4))
        assertEquals(HttpMethod.Put, seen[0].method)
        assertEquals("/v1/agenda/prefs", seen[0].url.encodedPath)
        assertEquals("Bearer sbmcp_t", seen[0].headers[HttpHeaders.Authorization])
        val sent = Json.parseToJsonElement(bodies[0]).jsonObject
        assertEquals(setOf("time", "days"), sent.keys)                // nothing else is overwritten
        assertEquals(5, sent["days"]!!.jsonArray.size)
        assertEquals("07:00", p.time)
    }

    @Test fun uploadCarriesOnlyTheMinimalFields() = runTest {
        api(body = """{"present":true,"count":1}""").uploadPhoneEvents(
            PhoneEventsUpload(listOf(PhoneEvent("Riunione", "2026-10-13T10:00+02:00", "2026-10-13T11:00+02:00",
                location = "Sala 2", calendar = "Lavoro")), listOf("Lavoro"), 3600),
        )
        assertEquals("/v1/agenda/phone-events", seen[0].url.encodedPath)
        val sent = Json.parseToJsonElement(bodies[0]).jsonObject
        val ev = sent["events"]!!.jsonArray[0].jsonObject
        assertTrue(ev.keys.all { it in setOf("title", "start", "end", "all_day", "location", "calendar") })
        assertEquals("3600", sent["ttl_s"]!!.jsonPrimitive.content)
    }

    @Test fun briefAndErrors() = runTest {
        val b = api(body = """{"delivered":true,"conversation_id":"c1","text":"ok"}""").brief(send = true)
        assertTrue(b.delivered)
        assertEquals("true", Json.parseToJsonElement(bodies[0]).jsonObject["send"]!!.jsonPrimitive.content)
        val e = assertFailsWith<BrainApiException> {
            api(HttpStatusCode.Conflict, """{"error":{"code":"agenda.phone_calendar_off","message":"off"}}""")
                .uploadPhoneEvents(PhoneEventsUpload(emptyList(), emptyList()))
        }
        assertEquals("agenda.phone_calendar_off", e.code)
        assertFalse(e.isAuth)
    }
}

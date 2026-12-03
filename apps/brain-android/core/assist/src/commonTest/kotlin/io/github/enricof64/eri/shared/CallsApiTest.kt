// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.calls.CallerIndex
import io.github.enricof64.eri.shared.model.CallerContactCreate
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.net.brainHttpClient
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
import kotlin.test.assertNull
import kotlin.test.assertTrue

class CallsApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api(handler: suspend MockRequestHandleScope.(HttpRequestData) -> HttpResponseData) =
        SectionsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req -> seen += req; handler(req) }))

    @Test fun indexDecodesNumericIdsAndBuildsLookup() = runTest {
        val a = api {
            respond("""{"user_id":"alice","generated_at":"2026-10-07T10:00:00Z","version":1,"default_cc":"33",
              "entries":[{"key":"639980001","e164":"+33639980001","contact_id":123,"name":"Marie","relation":"amica",
              "birthday":null,"excluded":false}]}""", headers = json)
        }
        val idx = CallerIndex.from(a.callerIndex("alice"))
        assertEquals("/v1/app/caller/index", seen.single().url.encodedPath)
        assertEquals("alice", seen.single().url.parameters["user_id"])
        assertEquals("123", idx.lookup("0639980001").single().contactId)
    }

    @Test fun indexUnavailableIsAnError() = runTest {
        val a = api {
            respond("""{"error":{"code":"caller.index_unavailable","message":"mem0-api"}}""", HttpStatusCode.ServiceUnavailable, json)
        }
        val e = assertFailsWith<BrainApiException> { a.callerIndex() }
        assertEquals("caller.index_unavailable", e.code)
    }

    @Test fun callerKnownAndUnknown() = runTest {
        val a = api { req ->
            if (req.url.parameters["number"] == "+33639980001") respond("""{"number":"+33639980001","e164":"+33639980001",
              "key":"639980001","known":true,"contact":{"id":7,"name":"Marie","relation":"amica","tags":["famiglia"],
              "birthday":"1990-10-09","birthday_in_days":2,"age":35,"notes":[{"id":1,"body":"ha cambiato lavoro","created_at":"2026-09-01"}],
              "activities":[{"id":2,"summary":"Telefonata","happened_at":"2026-09-12"}],"reminders":[{"title":"chiamare","next_expected_date":"2026-10-10"}],
              "open_tasks":[{"id":44,"title":"mandare il preventivo","due_date":null}],
              "last_talk":{"source":"call","date":"2026-09-12","text":"il trasloco","call_id":"c1"},"excluded":false},
              "candidates":[],"hits":[]}""", headers = json)
            else respond("""{"number":"0611","known":false,"contact":null,"candidates":[],
              "hits":[{"doc_id":99,"title":"Fattura idraulico","snippet":"tel 06 11","source":"paperless","link":null}]}""", headers = json)
        }
        val k = a.caller("+33639980001", timeoutMs = 2500)
        assertTrue(k.known)
        val c = k.contact!!
        assertEquals("7", c.id)
        assertEquals("44", c.openTasks.single().id)
        assertEquals("call", c.lastTalk?.source)
        assertEquals(2, c.birthdayInDays)
        val u = a.caller("0611")
        assertNull(u.contact)
        assertEquals("99", u.hits.single().docId)
    }

    @Test fun createContactPostsJson() = runTest {
        val a = api { respond("""{"contact_id":321,"name":"Luca Bianchi"}""", headers = json) }
        val r = a.createCallerContact(CallerContactCreate("+33639980002", "Luca", "Bianchi"))
        assertEquals("321", r.contactId)
        val body = seen.single().body.toByteArray().decodeToString()
        assertTrue("\"first_name\":\"Luca\"" in body && "\"number\":\"+33639980002\"" in body, body)
    }

    @Test fun uploadIsMultipartAndAcceptsDuplicate() = runTest {
        val a = api {
            respond("""{"id":"c1","filename":"x.ogg","status":"done","duplicate":true}""", HttpStatusCode.OK, json)
        }
        val r = a.uploadCall(byteArrayOf(1, 2, 3), "x.ogg", "audio/ogg", "out", "+33639980001", "2026-09-12T19:53:16.892+02:00")
        assertTrue(r.duplicate)
        val req = seen.single()
        assertEquals("/v1/calls", req.url.encodedPath)
        assertEquals(HttpMethod.Post, req.method)
        val body = req.body.toByteArray().decodeToString()
        // ktor 3.5+ quotes the part names (name="file"), older ones did not: both are valid multipart.
        assertTrue(("name=file;" in body || "name=\"file\";" in body) &&
            ("name=direction" in body || "name=\"direction\"" in body) && "+02:00" in body, body)
    }

    @Test fun callNoteIsMultipartWithItsClientIdAndReadsTheNoteFields() = runTest {
        val a = api {
            respond("""{"id":"c2","status":"queued","kind":"note","note_mode":"audio","outcome":"callback",
                "retention":{"class":"call_note","raw":"audio+transcript","kept":"summary+facts"},"facts_status":"none"}""",
                HttpStatusCode.Accepted, json)
        }
        val r = a.uploadCallNote("0f3c9a1e-77aa", "+33639980001", "out", "2026-09-12T19:53:16+02:00",
            mode = "audio", outcome = "callback", audio = byteArrayOf(1, 2))
        assertTrue(r.isNote && r.inProgress)
        assertEquals("call_note", r.retention?.retentionClass)
        assertEquals("audio", r.noteMode)
        val req = seen.single()
        assertEquals("/v1/calls/notes", req.url.encodedPath)
        val body = req.body.toByteArray().decodeToString()
        assertTrue("0f3c9a1e-77aa" in body && ("name=client_id" in body || "name=\"client_id\"" in body), body)
    }

    @Test fun callRecordFullSchemaAndUndo() = runTest {
        val rec = """{"id":"c1","filename":"20260912_195316.892+0200_out_+33639980001.ogg","direction":"out",
          "number":"+33639980001","e164":"+33639980001","started_at":"2026-09-12T19:53:16+02:00","status":"done","error":null,
          "contact_id":"7","contact_name":"Marie","summary":{"summary":"Trasloco","topics":["casa"],
          "commitments":[{"who":"Alice","what":"mandare le foto","due":"2026-09-15"}],"dates":[{"date":"2026-09-20","what":"trasloco"}],
          "amounts":[{"amount":"300 €","what":"furgone"}],"follow_ups":["richiamare"],"tasks":[{"title":"Prenotare furgone","due":null}]},
          "transcript":"pronto…","transcript_chars":8,"duration_s":63.5,"audio_deleted":true,
          "saved":{"monica_activity":true,"journal":true},"created":1.0,"finished":2.0,"undone":null,"duplicate":false}"""
        val a = api { req ->
            when {
                req.url.encodedPath.endsWith("/undo") -> respond(rec.replace("\"status\":\"done\"", "\"status\":\"undone\""), headers = json)
                req.url.encodedPath == "/v1/calls" -> respond("""{"calls":[$rec]}""", headers = json)
                else -> respond(rec, headers = json)
            }
        }
        val list = a.calls(20)
        val c = list.single()
        assertTrue(c.canUndo)
        assertTrue(c.isOutgoing)
        assertEquals("Prenotare furgone", c.summary!!.tasks.single().title)
        assertEquals("300 €", c.summary!!.amounts.single().amount)
        assertEquals("Marie", c.label)
        assertEquals("pronto…", a.callDetail("c1").transcript)
        assertEquals("undone", a.undoCall("c1").status)
        assertEquals(HttpMethod.Post, seen.last().method)
    }
}

// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.mail.MailCardView
import io.github.enricof64.eri.shared.mail.MailCheckBody
import io.github.enricof64.eri.shared.mail.MailFields
import io.github.enricof64.eri.shared.mail.MailRewriteBody
import io.github.enricof64.eri.shared.mail.MailSendBody
import io.github.enricof64.eri.shared.mail.MailUndoBody
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.MailCardsHttp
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
import kotlin.test.assertFalse
import kotlin.test.assertTrue

/** SPEC §263: the card's five calls, with invented ids and nonces. */
class MailCardsHttpTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()
    private val id = "mc_" + "c".repeat(32)
    private val nonce = "d".repeat(32)
    private val card = """{"card":{"id":"$id","state":"sending","account":"box","to":["a@example.org"],"subject":"S","body":"B",
        "attempt":1,"window_s":10.0,"undo_left_s":9.5,"from_options":[{"name":"box","email":"me@example.org","default":true}],
        "warnings":[{"address":"a@example.org","new":true,"external":false}]}}"""

    private fun api(handler: suspend MockRequestHandleScope.(HttpRequestData) -> HttpResponseData) =
        MailCardsHttp("https://assist.example", "app_tok", brainHttpClient(MockEngine { req -> seen += req; handler(req) }))

    private val fields = MailFields(listOf("a@example.org"), emptyList(), "S", "B")

    @Test fun getSendUndoDecodeTheEnvelope() = runTest {
        val a = api { respond(card, headers = json) }
        val v: MailCardView = a.get(id)
        assertEquals("sending", v.state); assertEquals(9.5, v.undoLeftS); assertTrue(v.warnings.single().new)
        a.send(id, MailSendBody(nonce, "now", "box", fields))
        a.undo(id, MailUndoBody(nonce))
        assertEquals(listOf("/v1/mail/cards/$id", "/v1/mail/cards/$id/send", "/v1/mail/cards/$id/undo"), seen.map { it.url.encodedPath })
        assertEquals(listOf(HttpMethod.Get, HttpMethod.Post, HttpMethod.Post), seen.map { it.method })
        assertEquals("Bearer app_tok", seen[1].headers[HttpHeaders.Authorization])
        val body = seen[1].body.toByteArray().decodeToString()
        assertTrue(body.contains("\"nonce\":\"$nonce\"") && body.contains("\"mode\":\"now\"") && body.contains("\"fields\""))
        assertFalse(seen.any { it.url.toString().contains(nonce) })       // never in a URL
    }

    @Test fun rewriteAndCheckAreNotWrapped() = runTest {
        val a = api { req ->
            if (req.url.encodedPath.endsWith("/rewrite")) respond("""{"subject":"S2","body":"B2"}""", headers = json)
            else respond("""{"warnings":[{"address":"x@example.net","new":true,"external":true}]}""", headers = json)
        }
        assertEquals("B2", a.rewrite(id, MailRewriteBody("shorter", fields)).body)
        val w = a.check(id, MailCheckBody(listOf("x@example.net"), emptyList(), "box")).single()
        assertTrue(w.new && w.external)
    }

    @Test fun errorsKeepTheStatusAndCodeButNotTheRawBodyOfTheNonce() = runTest {
        val a = api { respond("""{"error":{"code":"mail.person_only","message":"sign in"}}""", HttpStatusCode.Forbidden, json) }
        val e = assertFailsWith<BrainApiException> { a.send(id, MailSendBody(nonce, "now", "box", fields)) }
        assertEquals(403, e.status); assertEquals("mail.person_only", e.code)
    }

    @Test fun attachmentsAreDecodedAndTheKeptPositionsAreSent() = runTest {
        val files = "\"attachments\":{\"files\":[{\"i\":0,\"name\":\"a.pdf\",\"size\":2048,\"source\":\"nextcloud\",\"kind\":\"pdf\"," +
            "\"include\":true,\"problem\":\"blocked\"}],\"limits\":{\"files\":10,\"total_bytes\":20971520}},"
        val withFiles = card.replace("\"warnings\"", files + "\"warnings\"")
        val a = api { respond(withFiles, headers = json) }
        val v = a.get(id)
        val f = v.attachments!!.files.single()
        assertEquals("a.pdf", f.name); assertEquals(2048L, f.size); assertEquals("blocked", f.problem)
        assertEquals(20971520L, v.attachments!!.limits.totalBytes)
        a.send(id, MailSendBody(nonce, "now", "box", fields.copy(attachments = listOf(0))))
        assertTrue(seen.last().body.toByteArray().decodeToString().contains("\"attachments\":[0]"))
        // a card without files sends no field at all (explicitNulls = false)
        a.send(id, MailSendBody(nonce, "now", "box", fields))
        assertFalse(seen.last().body.toByteArray().decodeToString().contains("\"attachments\""))
    }

    @Test fun anAttachmentImageComesBackAsBytesOrNull() = runTest {
        val png = byteArrayOf(1, 2, 3)
        val a = api { req -> if (req.url.encodedPath.endsWith("/attachments/0/thumb")) respond(png, headers = headersOf(HttpHeaders.ContentType, "image/png"))
                             else respond("{}", HttpStatusCode.NotFound, json) }
        assertEquals(png.toList(), a.attachmentImage(id, 0, "thumb")!!.toList())
        assertEquals(null, a.attachmentImage(id, 1, "page"))
        assertEquals(null, a.attachmentImage(id, 0, "preview"))              // the PDF itself is never fetched by the apps
        assertEquals("Bearer app_tok", seen.first().headers[HttpHeaders.Authorization])
    }
}

// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.messaggi

import io.github.enricof64.eri.messaggi.data.MatrixApi
import io.github.enricof64.eri.messaggi.data.MatrixApiException
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.ktor.client.engine.mock.MockEngine
import io.ktor.client.engine.mock.respond
import io.ktor.client.engine.mock.toByteArray
import io.ktor.client.plugins.HttpTimeoutCapability
import io.ktor.client.request.HttpRequestData
import io.ktor.http.HttpHeaders
import io.ktor.http.HttpMethod
import io.ktor.http.headersOf
import io.ktor.http.decodeURLPart
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertTrue

/**
 * [MatrixApi.sendReadReceipt]'s own request shape, against a fake transport rather than a real
 * homeserver — same pattern `:core:network`'s own `*ApiTest` files (e.g. `ArtifactsApiTest`,
 * `AgendaApiTest`) already use for `BrainApi`: a [MockEngine] records every [HttpRequestData] it
 * is handed and replies with a canned body, so the real request a [MatrixApi] call builds can be
 * asserted without a network call. No other `MatrixApi` function had a dedicated test before this
 * one (every other call is only exercised indirectly through `RoomAccumulatorTest`'s wire-format
 * fixtures), so this is also the first of its kind for this class.
 */
class MatrixApiTest {
    private val json = headersOf(HttpHeaders.ContentType, "application/json")
    private val seen = mutableListOf<HttpRequestData>()

    private fun api() =
        MatrixApi(brainHttpClient(MockEngine { req -> seen += req; respond("{}", headers = json) }))

    @Test fun sendReadReceiptPostsToTheReceiptEndpointWithTheBearerTokenAndAnEmptyBody() = runTest {
        // Room/event ids carry `!`/`$`/`:`, which MUST be percent-encoded in the URL path (same as
        // every other per-room MatrixApi call, e.g. setFavouriteTag/setArchivedTag/setRoomMuteRule
        // — see sendReadReceipt's own doc). Asserted here against the DECODED path segments, not
        // the raw encoded string, so this test does not depend on exactly which percent-escapes
        // ktor's own URL builder happens to produce for characters `URLEncoder` already escaped.
        val roomId = "!test:example.org"
        val eventId = "\$ev1:example.org"
        api().sendReadReceipt("https://matrix.example", "sbmcp_t", roomId, eventId)

        val req = seen.single()
        assertEquals(HttpMethod.Post, req.method)
        val segments = req.url.encodedPath.split("/").map { it.decodeURLPart() }
        assertEquals(
            listOf("", "_matrix", "client", "v3", "rooms", roomId, "receipt", "m.read", eventId),
            segments,
        )
        assertEquals("Bearer sbmcp_t", req.headers[HttpHeaders.Authorization])
        assertTrue(req.body.contentType.toString().startsWith("application/json"))
        assertEquals("{}", req.body.toByteArray().decodeToString())
    }

    @Test fun mediaTransfersOverrideTheSharedNinetySecondTimeout() = runTest {
        val a = api()
        runCatching { a.uploadMedia("https://matrix.example", "sbmcp_t", ByteArray(4), "a.bin", "application/octet-stream") } // the canned "{}" reply is not an upload response
        a.mediaDownload("https://matrix.example", "sbmcp_t", "matrix.example", "abc")
        a.downloadMediaStreaming("https://matrix.example", "sbmcp_t", "matrix.example", "abc") {
            object : io.github.enricof64.eri.messaggi.data.DownloadSink {
                override fun write(buffer: ByteArray, length: Int) {}
                override fun close() {}
            }
        }
        assertEquals(3, seen.size)
        for (req in seen) {
            val cfg = req.getCapabilityOrNull(HttpTimeoutCapability)
            assertTrue((cfg?.requestTimeoutMillis ?: 0L) >= 10 * 60_000L, "request ${req.url} keeps the 90 s limit")
        }
    }

    @Test fun onlyTheHomeserversUnknownTokenAnswerKillsTheSession() {
        assertTrue(MatrixApiException(401, "M_UNKNOWN_TOKEN", "gone").isUnknownToken)
        assertEquals(false, MatrixApiException(401, null, "gateway login page").isUnknownToken)
        assertEquals(false, MatrixApiException(401, "M_FORBIDDEN", "x").isUnknownToken)
    }

    @Test fun sendReadReceiptNormalizesABareHostnameHomeserverUrl() = runTest {
        // Same `normalizeServerUrl` every other MatrixApi call goes through — a plain host with
        // no scheme (as the login screen accepts) must still resolve to a real https:// request.
        api().sendReadReceipt("matrix.example", "sbmcp_t", "!r:example.org", "\$e:example.org")
        assertEquals("https", seen.single().url.protocol.name)
        assertEquals("matrix.example", seen.single().url.host)
    }

    // Feature request ("come su whatsapp... rimettere la chat come da leggere"): [MatrixApi.setMarkedUnread]
    // — the stable `m.marked_unread` room account-data event. Unlike [setTag]'s own PUT/DELETE
    // pair, there is no spec DELETE for a plain account-data event: clearing it is ALSO a PUT,
    // just with `{"unread": false}` (see that function's own doc).
    @Test fun setMarkedUnreadPutsTheAccountDataEndpointWithTheUnreadFlagInTheBody() = runTest {
        val userId = "@alex:example.org"
        val roomId = "!test:example.org"
        api().setMarkedUnread("https://matrix.example", "sbmcp_t", userId, roomId, unread = true)

        val req = seen.single()
        assertEquals(HttpMethod.Put, req.method)
        val segments = req.url.encodedPath.split("/").map { it.decodeURLPart() }
        assertEquals(
            listOf("", "_matrix", "client", "v3", "user", userId, "rooms", roomId, "account_data", "m.marked_unread"),
            segments,
        )
        assertEquals("Bearer sbmcp_t", req.headers[HttpHeaders.Authorization])
        assertTrue(req.body.contentType.toString().startsWith("application/json"))
        assertEquals("{\"unread\":true}", req.body.toByteArray().decodeToString())
    }

    @Test fun setMarkedUnreadFalseIsAlsoAPutNeverADelete() = runTest {
        // The "clear" direction (feature request: opening a manually-marked-unread room auto-
        // clears it) — same HTTP verb, same endpoint, just a different JSON value, never DELETE.
        api().setMarkedUnread("https://matrix.example", "sbmcp_t", "@alex:example.org", "!test:example.org", unread = false)
        val req = seen.single()
        assertEquals(HttpMethod.Put, req.method)
        assertEquals("{\"unread\":false}", req.body.toByteArray().decodeToString())
    }

    /** [sendText]/[editText]'s own mock replies `{}` — fine for those, which never decode a body
     * field beyond what [MatrixApiException] already tolerates being absent — but
     * [MatrixApi.sendReaction]/[MatrixApi.redactEvent] both decode a real [SendMessageResponse]
     * (`event_id` has no default), so these two need a canned reply that actually carries one. */
    private fun apiWithEventIdReply() =
        MatrixApi(brainHttpClient(MockEngine { req -> seen += req; respond("{\"event_id\":\"\$fake:example.org\"}", headers = json) }))

    // Feature request (`m.reaction` support): [MatrixApi.sendReaction] — same PUT-with-a-fresh-
    // transaction-id shape [sendText]/[editText] already use, just a different event type and an
    // `m.annotation` relation instead of plain text/`m.replace` content.
    @Test fun sendReactionPutsToTheReactionEndpointWithAnAnnotationRelation() = runTest {
        val roomId = "!test:example.org"
        val targetEventId = "\$target:example.org"
        apiWithEventIdReply().sendReaction("https://matrix.example", "sbmcp_t", roomId, targetEventId, "👍")

        val req = seen.single()
        assertEquals(HttpMethod.Put, req.method)
        val segments = req.url.encodedPath.split("/").map { it.decodeURLPart() }
        assertEquals("_matrix", segments[1])
        assertEquals("client", segments[2])
        assertEquals("v3", segments[3])
        assertEquals("rooms", segments[4])
        assertEquals(roomId, segments[5])
        assertEquals("send", segments[6])
        assertEquals("m.reaction", segments[7])
        assertEquals("Bearer sbmcp_t", req.headers[HttpHeaders.Authorization])
        assertEquals(
            "{\"m.relates_to\":{\"rel_type\":\"m.annotation\",\"event_id\":\"\$target:example.org\",\"key\":\"👍\"}}",
            req.body.toByteArray().decodeToString(),
        )
    }

    // The other half of retracting a reaction (Matrix redacts the ORIGINAL `m.reaction` event,
    // never sends a new one — see [io.github.enricof64.eri.messaggi.domain.MessageReaction]'s own
    // doc): [MatrixApi.redactEvent], a plain `PUT .../redact/{eventId}/{txn}` with an empty body.
    @Test fun redactEventPutsToTheRedactEndpointWithAnEmptyBody() = runTest {
        val roomId = "!test:example.org"
        val eventId = "\$reaction1:example.org"
        apiWithEventIdReply().redactEvent("https://matrix.example", "sbmcp_t", roomId, eventId)

        val req = seen.single()
        assertEquals(HttpMethod.Put, req.method)
        val segments = req.url.encodedPath.split("/").map { it.decodeURLPart() }
        assertEquals("rooms", segments[4])
        assertEquals(roomId, segments[5])
        assertEquals("redact", segments[6])
        assertEquals(eventId, segments[7])
        assertEquals("{}", req.body.toByteArray().decodeToString())
    }
}

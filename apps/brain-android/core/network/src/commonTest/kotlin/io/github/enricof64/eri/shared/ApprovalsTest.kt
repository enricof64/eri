// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.model.ApprovalDecision
import io.github.enricof64.eri.shared.model.ApprovalLogic
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.model.InboxCategory
import io.github.enricof64.eri.shared.nav.BrainRoute
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.SectionsApi
import io.github.enricof64.eri.shared.net.brainHttpClient
import io.github.enricof64.eri.shared.push.PushChannel
import io.github.enricof64.eri.shared.push.PushMessage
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
import kotlin.test.assertNotEquals
import kotlin.test.assertNull
import kotlin.test.assertTrue

/** Approvazioni delle azioni sul server (P9 ops): push, rotta, logica, client. */
class ApprovalsTest {
    private val id = "0123456789abcdef0123456789abcdef"
    private val nonce = "fedcba9876543210fedcba9876543210"

    private fun push(extra: String) = PushMessage.parse(
        """{"type":"approval","title":"ERI chiede: riavviare llama-swap?","body":"…",
           "deep_link":"brain://approvals/$id",$extra}""",
    )

    @Test fun approvalPushIsParsedWithButtonsData() {
        val m = push(""""approval":{"id":"$id","nonce":"$nonce","verb":"restart","arg":"llama-swap",
            "text":"riavviare llama-swap","requester":"ERI per Alice (app)","expires":1800000000}""")!!
        assertTrue(m.isApprovalRequest)
        assertFalse(m.isApprovalResult)
        assertEquals(PushChannel.APPROVAL, m.channel)
        val a = m.approval!!
        assertEquals("restart", a.verb); assertEquals("llama-swap", a.arg); assertEquals(1800000000, a.expires)
        assertTrue(a.actionable)
    }

    @Test fun approvalWithoutValidNonceHasNoButtons() {
        val bad = push(""""approval":{"id":"$id","nonce":"corto","verb":"restart","arg":"x"}""")!!
        assertFalse(bad.isApprovalRequest)          // niente tasti: si apre solo il dettaglio
        val noData = push(""""category":"approval"""")!!
        assertFalse(noData.isApprovalRequest)
        assertNull(noData.approval)
        // id malformato: i dati spariscono del tutto
        val badId = push(""""approval":{"id":"../../x","nonce":"$nonce"}""")!!
        assertNull(badId.approval)
    }

    @Test fun resultReplacesTheRequest() {
        val m = PushMessage.parse("""{"type":"approval_result","title":"Fatto: riavviato llama-swap","body":"ok",
            "approval":{"id":"$id","status":"executed"}}""")!!
        assertTrue(m.isApprovalResult)
        assertFalse(m.isApprovalRequest)
        assertEquals(PushChannel.APPROVAL, m.channel)
        assertEquals("executed", m.approval!!.status)
    }

    @Test fun channelAndCategory() {
        assertEquals(PushChannel.APPROVAL, PushChannel.forType("approval"))
        assertEquals(PushChannel.APPROVAL, PushChannel.forType("approval_result"))
        assertEquals("approvazioni_v3", PushChannel.APPROVAL.id)
        assertEquals(InboxCategory.APPROVAL, InboxCategory.of("approval"))
    }

    @Test fun deepLinkRoute() {
        assertEquals(BrainRoute.Approvals(id), BrainRoute.parse("brain://approvals/$id"))
        assertEquals(BrainRoute.Approvals(null), BrainRoute.parse("brain://approvazioni"))
        assertEquals(BrainRoute.Approvals("q"), BrainRoute.parse("brain://approvals?id=q"))
    }

    @Test fun theUnlockPromptNeedsAFetchedPendingRequest() {
        assertTrue(ApprovalLogic.autoPrompt(true, "pending"))
        assertFalse(ApprovalLogic.autoPrompt(true, null))          // the request could not be read
        assertFalse(ApprovalLogic.autoPrompt(true, "approved"))
        assertFalse(ApprovalLogic.autoPrompt(false, "pending"))    // opened from the notification body: detail first
        assertTrue(ApprovalLogic.canApprove(true, "pending"))
        assertFalse(ApprovalLogic.canApprove(false, "pending"))    // push nonce only, request never fetched
        assertFalse(ApprovalLogic.canApprove(true, "denied"))
        assertFalse(ApprovalLogic.canApprove(true, null))
    }

    @Test fun countdownAndDecidability() {
        val exp = 1_000_000L + 105_000
        assertEquals("1:45", ApprovalLogic.countdown(exp, 1_000_000L))
        assertEquals("0:00", ApprovalLogic.countdown(exp, exp + 5_000))
        assertEquals(0, ApprovalLogic.secondsLeft(exp, exp + 1))
        assertTrue(ApprovalLogic.canDecide("pending", exp, exp - 1))
        assertFalse(ApprovalLogic.canDecide("pending", exp, exp))      // scaduta
        assertFalse(ApprovalLogic.canDecide("approved", exp, 0))      // già decisa
        assertFalse(ApprovalLogic.canDecide("denied", exp, 0))
    }

    @Test fun validation() {
        assertTrue(ApprovalLogic.validId(id)); assertTrue(ApprovalLogic.validNonce(nonce))
        assertFalse(ApprovalLogic.validId(id.uppercase()))
        assertFalse(ApprovalLogic.validNonce(null))
        assertFalse(ApprovalLogic.validNonce(nonce + "0"))
    }

    @Test fun labels() {
        assertTrue(ApprovalLogic.errorLabel(410, "approvals.expired", "it").contains("scaduta"))
        assertTrue(ApprovalLogic.errorLabel(409, "approvals.decided", "it").contains("già risposto"))
        assertTrue(ApprovalLogic.errorLabel(403, "approvals.nonce", "it").contains("non corrisponde"))
        assertTrue(ApprovalLogic.errorLabel(403, "approvals.forbidden", "it").contains("non può approvare"))
        assertEquals("Negata", ApprovalLogic.statusLabel("denied", "it"))
        assertEquals("Denied", ApprovalLogic.statusLabel("denied", "en"))
        assertTrue(ApprovalLogic.errorLabel(410, null, "en").contains("expired"))
    }

    @Test fun notificationIdIsStablePerRequest() {
        assertEquals(ApprovalLogic.notificationId(id), ApprovalLogic.notificationId(id))
        assertNotEquals(ApprovalLogic.notificationId(id), ApprovalLogic.notificationId(nonce))
    }

    @Test fun decideSendsDecisionAndNonce() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        val api = SectionsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            respond("""{"id":"$id","verb":"restart","arg":"llama-swap","text":"riavviare llama-swap",
                "status":"approved","expires":1800000000}""",
                headers = headersOf(HttpHeaders.ContentType, "application/json"))
        }))
        val r = api.decideApproval(id, ApprovalDecision.APPROVE, nonce)
        assertEquals("approved", r.status)
        val req = seen.single()
        assertEquals(HttpMethod.Post, req.method)
        assertEquals("/v1/app/approvals/$id", req.url.encodedPath)
        val body = BrainJson.decodeFromString(ApprovalDecision.serializer(), req.body.toByteArray().decodeToString())
        assertEquals(ApprovalDecision("approve", nonce), body)
        assertEquals("Bearer sbmcp_t", req.headers[HttpHeaders.Authorization])
    }

    @Test fun pendingListAndErrors() = runTest {
        val seen = mutableListOf<HttpRequestData>()
        var status = HttpStatusCode.OK
        val api = SectionsApi("https://assist.example", "sbmcp_t", brainHttpClient(MockEngine { req ->
            seen += req
            if (status == HttpStatusCode.OK) {
                respond("""{"results":[{"id":"$id","verb":"restart","arg":"litellm","text":"riavviare litellm",
                    "requester":"ERI per Alice (app)","status":"pending","expires":1800000000.5,
                    "expires_in":100,"nonce":"$nonce"}]}""", headers = headersOf(HttpHeaders.ContentType, "application/json"))
            } else {
                respond("""{"error":{"code":"approvals.expired","message":"approval request expired"}}""", status,
                    headers = headersOf(HttpHeaders.ContentType, "application/json"))
            }
        }))
        val list = api.approvals("pending").results
        assertEquals("pending", seen.single().url.parameters["status"])
        assertEquals(nonce, list.single().nonce)
        assertEquals(1_800_000_000_500L, list.single().expiresMillis)
        status = HttpStatusCode.Gone
        val e = assertFailsWith<BrainApiException> { api.decideApproval(id, ApprovalDecision.DENY, nonce) }
        assertEquals(410, e.status); assertEquals("approvals.expired", e.code)
        assertTrue(ApprovalLogic.errorLabel(e.status, e.code, "it").contains("scaduta"))
    }

    @Test fun aCodeApprovalCarriesItsOpenLink() {
        val m = push(""""approval":{"id":"$id","nonce":"$nonce","verb":"code_pr","arg":"demo-app",
            "expires":1800000000,"open_link":"brain://code/s-123"}""")!!
        assertTrue(m.isApprovalRequest)
        assertEquals("brain://code/s-123", m.approval?.openLink)
        assertEquals("s-123", io.github.enricof64.eri.shared.nav.ChatLink.codeSessionId(m.approval?.openLink))
        // absent (older server, non-code approval): no «Open»
        val plain = push(""""approval":{"id":"$id","nonce":"$nonce","verb":"restart","arg":"x"}""")!!
        assertNull(plain.approval?.openLink)
        // never a web link or another scheme
        val web = push(""""approval":{"id":"$id","nonce":"$nonce","open_link":"https://example.org/x"}""")!!
        assertNull(web.approval?.openLink)
        assertTrue(web.isApprovalRequest, "the buttons stay")
        // a malformed session id opens nothing
        assertNull(io.github.enricof64.eri.shared.nav.ChatLink.codeSessionId("brain://code/..%2Fx"))
        assertNull(io.github.enricof64.eri.shared.nav.ChatLink.codeSessionId("brain://chat/c1"))
    }

    @Test fun anyAgentApprovalFromAChatOpensThatConversation() {
        val chatLink = io.github.enricof64.eri.shared.nav.ChatLink
        val m = push(""""approval":{"id":"$id","nonce":"$nonce","verb":"mcp","arg":"media.remove",
            "expires":1800000000,"open_link":"brain://chat/c0ffee42"}""")!!
        assertTrue(m.isApprovalRequest)
        assertEquals("brain://chat/c0ffee42", chatLink.approvalOpenLink(m.approval?.openLink))
        assertEquals("brain://code/s-1", chatLink.approvalOpenLink("brain://code/s-1"))
        // nothing else, and never a malformed id
        assertNull(chatLink.approvalOpenLink(null))
        assertNull(chatLink.approvalOpenLink("brain://today"))
        assertNull(chatLink.approvalOpenLink("brain://chat/..%2Fx"))
        assertNull(chatLink.approvalOpenLink("https://example.org/chat/c1"))
    }
}

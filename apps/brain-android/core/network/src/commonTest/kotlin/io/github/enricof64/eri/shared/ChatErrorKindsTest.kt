// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.ChatErrorKind
import io.github.enricof64.eri.shared.net.ChatErrorKinds
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFalse
import kotlin.test.assertTrue

// stand-ins named like the platform exceptions: the classifier reads class names, common code has no java.net
private class UnknownHostException(m: String) : Exception(m)
private class SSLHandshakeException(m: String) : Exception(m)
private class ConnectTimeoutException(m: String) : Exception(m)
private class SocketTimeoutException(m: String) : Exception(m)
private class ConnectException(m: String) : Exception(m)
private class DarwinHttpRequestException(m: String) : Exception(m)

class ChatErrorKindsTest {
    private fun net(cause: Throwable) = BrainApiException(0, "network", cause.message ?: "", cause)
    private fun kind(e: Throwable, url: String? = null, priv: Boolean? = null) = ChatErrorKinds.of(e, url, priv).kind

    @Test fun serverAnswersAreClassifiedByCodeThenStatus() {
        fun k(status: Int, code: String) = ChatErrorKinds.of(BrainApiException(status, code, "x")).kind
        assertEquals(ChatErrorKind.PROJECT_UNAVAILABLE, k(404, "history.project_not_found"))
        assertEquals(ChatErrorKind.PROJECT_UNAVAILABLE, k(409, "history.project_other_space"))
        assertEquals(ChatErrorKind.MOVE_SPACE_FORBIDDEN, k(403, "history.space_forbidden"))
        assertEquals(ChatErrorKind.MOVE_TURN_RUNNING, k(409, "history.turn_running"))
        assertEquals(ChatErrorKind.MOVE_BLOCKED, k(409, "history.move_blocked"))
        assertEquals(ChatErrorKind.MOVE_BLOCKED, k(409, "history.move_unsupported"))
        assertEquals(ChatErrorKind.NOT_FOUND, k(404, "http_404"))
        assertEquals(ChatErrorKind.BUDGET, k(402, "models.budget_exceeded"))
        assertEquals(ChatErrorKind.BUDGET, k(402, "http_402"))
        assertEquals(ChatErrorKind.AUTH, k(401, "auth.invalid"))
        assertEquals(ChatErrorKind.FORBIDDEN, k(403, "auth.group_denied"))
        assertEquals(ChatErrorKind.FORBIDDEN, k(403, "http_403"))
        assertEquals(ChatErrorKind.NOT_FOUND, k(404, "http_404"))
        assertEquals(ChatErrorKind.CONFLICT, k(409, "http_409"))
        assertEquals(ChatErrorKind.READ_ONLY, k(409, "history.read_only"))
        assertEquals(ChatErrorKind.TOO_LARGE, k(413, "file.too_large"))
        assertEquals(ChatErrorKind.FILE_REJECTED, k(422, "file.surprise"))
        assertEquals(ChatErrorKind.RATE, k(429, "http_429"))
        assertEquals(ChatErrorKind.BUSY, k(503, "llm.busy"))
        assertEquals(ChatErrorKind.TIMEOUT, k(504, "llm.timeout"))
        assertEquals(ChatErrorKind.SERVER_DOWN, k(502, "http_502"))
        assertEquals(ChatErrorKind.SERVER_DOWN, k(503, "http_503"))
        assertEquals(ChatErrorKind.UNAVAILABLE, k(502, "llm.unreachable"))
        assertEquals(ChatErrorKind.SERVER, k(500, "http_500"))
        assertEquals(ChatErrorKind.SERVER, k(500, "internal"))
        assertEquals(ChatErrorKind.UNKNOWN, k(418, "zzz.new"))
    }

    @Test fun theCodeToQuoteIsTheApiCodeElseTheStatus() {
        assertEquals("models.budget_exceeded", ChatErrorKinds.of(BrainApiException(402, "models.budget_exceeded", "x")).code)
        assertEquals("HTTP 502", ChatErrorKinds.of(BrainApiException(502, "http_502", "<html>")).code)
        assertEquals("", ChatErrorKinds.of(IllegalStateException("boom")).code)
    }

    @Test fun onlyAnAuthFailureOffersSigningInAgain() {
        assertTrue(ChatErrorKinds.of(BrainApiException(401, "x", "")).relogin)
        assertFalse(ChatErrorKinds.of(BrainApiException(403, "x", "")).relogin)
        assertTrue(ChatErrorKinds.of(BrainApiException(503, "llm.busy", "")).retry)
        assertFalse(ChatErrorKinds.of(BrainApiException(402, "models.budget_exceeded", "")).retry)
    }

    @Test fun networkFailuresAreToldApartByTheirCause() {
        assertEquals(ChatErrorKind.DNS, kind(net(UnknownHostException("Unable to resolve host assist.example"))))
        assertEquals(ChatErrorKind.TLS, kind(net(SSLHandshakeException("Chain validation failed"))))
        assertEquals(ChatErrorKind.TIMEOUT, kind(net(SocketTimeoutException("timeout"))))
        assertEquals(ChatErrorKind.NETWORK, kind(net(ConnectException("Connection refused"))))
        assertEquals(ChatErrorKind.NETWORK, kind(BrainApiException(0, "network", "errore di rete")))
        assertEquals("network.tls", ChatErrorKinds.of(net(SSLHandshakeException("x"))).code)
    }

    @Test fun theTailscaleHintNeedsAnAddressThatLivesOnTheVpnOrLan() {
        val refused = net(ConnectException("Failed to connect to assist.example/100.64.0.5:443"))
        assertEquals(ChatErrorKind.NETWORK_VPN, kind(refused))                                   // the address the connect tried
        assertEquals(ChatErrorKind.NETWORK, kind(net(ConnectException("Failed to connect to assist.example/93.184.216.34:443"))))
        assertEquals(ChatErrorKind.NETWORK_VPN, kind(net(ConnectException("refused")), url = "http://192.168.0.20:8790"))
        assertEquals(ChatErrorKind.NETWORK_VPN, kind(net(ConnectException("refused")), url = "https://eri.tail1234.ts.net"))
        assertEquals(ChatErrorKind.NETWORK_VPN, kind(net(ConnectException("refused")), url = "https://assist.example", priv = true))
        assertEquals(ChatErrorKind.NETWORK, kind(net(ConnectException("refused")), url = "https://assist.example", priv = false))
        assertEquals(ChatErrorKind.NETWORK_VPN, kind(net(UnknownHostException("x")), url = "https://eri.tail1234.ts.net"))
        assertEquals(ChatErrorKind.NETWORK_VPN, kind(net(ConnectTimeoutException("Connect timeout has expired")), priv = true))
        // a slow answer on a private address is not «the VPN is off»: the connection was made
        assertEquals(ChatErrorKind.TIMEOUT, kind(net(SocketTimeoutException("Read timed out")), priv = true))
        // a TLS failure is never blamed on the VPN
        assertEquals(ChatErrorKind.TLS, kind(net(SSLHandshakeException("x")), priv = true))
    }

    @Test fun aBareIoFailureWithoutAnApiExceptionIsANetworkFailure() {
        // the WebSocket connect throws the engine's own exception, not a BrainApiException
        assertEquals(ChatErrorKind.NETWORK, kind(DarwinHttpRequestException("The Internet connection appears to be offline")))
        assertEquals(ChatErrorKind.NETWORK_VPN, kind(ConnectException("Failed to connect to host/100.64.0.5:443")))
        assertEquals(ChatErrorKind.UNKNOWN, kind(IllegalStateException("boom")))
    }

    @Test fun anErrorFrameIsClassifiedByItsCode() {
        assertEquals(ChatErrorKind.RESTARTING, ChatErrorKinds.ofFrame("server.restarting").kind)
        assertEquals("models.budget_exceeded", ChatErrorKinds.ofFrame("models.budget_exceeded").code)
        assertEquals(ChatErrorKind.UNKNOWN, ChatErrorKinds.ofFrame("zzz.new").kind)
    }
}

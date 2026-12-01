// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.delay
import kotlinx.coroutines.test.runTest
import kotlin.test.Test
import kotlin.test.assertEquals
import kotlin.test.assertFailsWith

class UiErrorTest {
    private class SocketTimeoutException(m: String) : Exception(m)

    @Test fun authIsAuth() {
        assertEquals(ErrorKind.AUTH, UiError.classify(BrainApiException(401, "unauthorized", "x")))
        assertEquals(ErrorKind.AUTH, UiError.classify(BrainApiException(403, "forbidden", "x")))
    }

    @Test fun serverErrors() {
        assertEquals(ErrorKind.SERVER, UiError.classify(BrainApiException(500, "boom", "x")))
        assertEquals(ErrorKind.SERVER, UiError.classify(BrainApiException(503, "http_503", "x")))
    }

    @Test fun noConnectionIsOfflineAndATimeoutInTheCauseIsATimeout() {
        assertEquals(ErrorKind.OFFLINE, UiError.classify(BrainApiException(0, "network", "Exception in http request: connection refused", RuntimeException("refused"))))
        // the ktor/OkHttp/Darwin timeout arrives wrapped: the message may carry a URL, which must never reach the screen
        val wrapped = BrainApiException(0, "network", "Socket timeout has expired [url=http://h/v1/x, socket_timeout=90000] ms", SocketTimeoutException("x"))
        assertEquals(ErrorKind.TIMEOUT, UiError.classify(wrapped))
        assertEquals(ErrorKind.TIMEOUT, UiError.classify(BrainApiException(0, "network", "The request timed out.")))
    }

    @Test fun otherClientErrorsAndStrangeExceptionsAreOther() {
        assertEquals(ErrorKind.OTHER, UiError.classify(BrainApiException(404, "http_404", "x")))
        assertEquals(ErrorKind.OTHER, UiError.classify(IllegalStateException("x")))
    }

    @Test fun aSlowCallBecomesATimeoutExceptionNotACancellation() = runTest {
        val e = assertFailsWith<BrainApiException> { withUiTimeout(100) { delay(10_000) } }
        assertEquals(ErrorKind.TIMEOUT, UiError.classify(e))
        assertEquals(5, withUiTimeout(100) { 5 })
    }
}

// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.today

import io.github.enricof64.eri.shared.net.BrainApiException
import kotlinx.coroutines.withTimeoutOrNull

/** What went wrong, as far as a person needs to know: each kind has one short, localized sentence (no URL, no stack text). */
enum class ErrorKind { OFFLINE, TIMEOUT, AUTH, SERVER, OTHER }

object UiError {
    /** The `code` of the exception [withUiTimeout] throws. */
    const val TIMEOUT_CODE = "timeout"

    /** A UI call (a screen load, a tick) gives up after this: the HTTP client's 90 s is for a long assistant turn, not for a list. */
    const val CALL_TIMEOUT_MS = 15_000L

    /** Maps a failure of a network call to its [ErrorKind]; walks the cause chain (the API wraps the engine's exception). */
    fun classify(e: Throwable): ErrorKind {
        if (e is BrainApiException) {
            return when {
                e.isAuth -> ErrorKind.AUTH
                e.code == TIMEOUT_CODE -> ErrorKind.TIMEOUT
                e.status >= 500 -> ErrorKind.SERVER
                e.isNetwork -> if (looksLikeTimeout(e)) ErrorKind.TIMEOUT else ErrorKind.OFFLINE
                else -> ErrorKind.OTHER
            }
        }
        return if (looksLikeTimeout(e)) ErrorKind.TIMEOUT else ErrorKind.OTHER
    }

    /** ktor's `HttpRequestTimeoutException`, `ConnectTimeoutException`, `SocketTimeoutException` (by name: the types differ per engine) or the OS's «timed out». */
    private fun looksLikeTimeout(e: Throwable): Boolean {
        var t: Throwable? = e
        var depth = 0
        while (t != null && depth++ < 6) {
            val name = t::class.simpleName.orEmpty()
            if (name.contains("Timeout", ignoreCase = true)) return true
            val msg = t.message.orEmpty()
            if (msg.contains("timed out", ignoreCase = true) || msg.contains("timeout", ignoreCase = true)) return true
            t = t.cause
        }
        return false
    }
}

/**
 * Runs [block] with the UI's own limit. The result of `withTimeout` cannot be used here: it throws a CancellationException,
 * which the callers rethrow on purpose, so the screen would stay in «loading» for ever.
 */
suspend fun <T> withUiTimeout(ms: Long = UiError.CALL_TIMEOUT_MS, block: suspend () -> T): T =
    withTimeoutOrNull(ms) { block() } ?: throw BrainApiException(0, UiError.TIMEOUT_CODE, "timeout")

// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.auth

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.ServerUrlPolicy
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.delay
import kotlinx.coroutines.withTimeoutOrNull

/** How the sign-in provider lookup ended. */
sealed interface ProviderLookup {
    /** The server answered; [providers] may be empty (it offers no sign-in the apps can use). */
    data class Found(val providers: List<AuthProvider>) : ProviderLookup
    /** Not an address (or plain http outside a LAN): asking again cannot help. */
    data object BadAddress : ProviderLookup
    /** Nothing came back after every attempt (slow or unreachable server, a stalled connection). */
    data object Unreachable : ProviderLookup
}

/**
 * Asks [server] which sign-in providers it offers, patiently: each attempt has its own time limit and a
 * failed attempt is tried again after [retryDelaysMs]. Until 2026-11 this was a single shot with the HTTP
 * client's 90 s limit, and a failure left the sign-in button grey with the text «type the server address»
 * until the address was edited again. On the server side that showed as `GET /v1/auth/providers` cancelled
 * by the phone after 24 s (HTTP 499) while the same call answers in 30 ms a minute later.
 */
suspend fun lookupProviders(
    server: String,
    fetch: suspend (String) -> AuthProviders,
    retryDelaysMs: List<Long> = listOf(2_000, 5_000),
    attemptTimeoutMs: Long = 12_000,
): ProviderLookup {
    try {
        ServerUrlPolicy.require(normalizeServerUrl(server))
    } catch (e: IllegalArgumentException) {
        return ProviderLookup.BadAddress
    }
    for (attempt in 0..retryDelaysMs.size) {
        if (attempt > 0) delay(retryDelaysMs[attempt - 1])
        val answer = try {
            withTimeoutOrNull(attemptTimeoutMs) { fetch(server).forApps() }
        } catch (e: CancellationException) {
            throw e
        } catch (e: BrainApiException) {
            null
        } catch (e: Exception) {
            null
        }
        if (answer != null) return ProviderLookup.Found(answer)
    }
    return ProviderLookup.Unreachable
}

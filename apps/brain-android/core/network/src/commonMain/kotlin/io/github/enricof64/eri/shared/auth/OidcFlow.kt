// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.auth

import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.ServerUrlPolicy
import io.github.enricof64.eri.shared.net.normalizeServerUrl

/**
 * The two halves of the browser sign-in (SPEC §94.6), around the trip to the
 * browser. Platform-free: the app opens the URL and hands back the redirect.
 *
 *  1. [start]: endpoints (server list, else discovery), fresh verifier, state
 *     and nonce, kept in [store]; returns the URL to open.
 *  2. [finish]: the redirect is checked against the pending sign-in (state
 *     first, then the provider's answer), the code is redeemed at the
 *     provider's token endpoint with the verifier, and the id_token is
 *     exchanged at brain-assist for the device token. The pending sign-in is
 *     deleted whatever happens: a code is never tried twice.
 */
class OidcFlow(private val api: AuthApi, private val store: OidcPendingStore, private val now: () -> Long) {

    data class Finished(val server: String, val profileName: String, val result: AuthExchanged)

    suspend fun start(server: String, provider: AuthProvider, app: String, profileName: String): String {
        val srv = ServerUrlPolicy.require(normalizeServerUrl(server))
        if (!provider.supportsAppSignIn) throw BrainApiException(0, "oidc.unsupported", "Questo provider non supporta l'accesso dall'app")
        val (authEndpoint, tokenEndpoint) = api.endpoints(provider)
        val verifier = Oidc.newVerifier()
        val pending = OidcPending(
            server = srv, providerId = provider.id, clientId = provider.clientId, tokenEndpoint = tokenEndpoint,
            redirectUri = Oidc.redirectUri(app), state = Oidc.newRandom(), nonce = Oidc.newRandom(),
            verifier = verifier, profileName = profileName.trim(), createdAtMs = now(),
        )
        store.save(pending)
        return Oidc.authorizeUrl(authEndpoint, provider.clientId, pending.redirectUri, provider.scopes,
            pending.state, pending.nonce, Oidc.challengeS256(verifier))
    }

    suspend fun finish(redirect: String, deviceName: String): Finished {
        val pending = store.load()
        store.clear()
        if (pending == null || now() - pending.createdAtMs !in 0..Oidc.PENDING_TTL_MS) {
            throw BrainApiException(0, "oidc.expired", "Accesso scaduto: riprova")
        }
        val back = redirect.trim()
        if (back != pending.redirectUri && !back.startsWith(pending.redirectUri + "?")) {
            throw BrainApiException(0, "oidc.state", "Risposta di accesso non riconosciuta")
        }
        val code = when (val cb = Oidc.parseCallback(redirect, pending.state)) {
            is OidcCallback.Code -> cb.code
            OidcCallback.Cancelled -> throw BrainApiException(0, "oidc.cancelled", "Accesso annullato")
            OidcCallback.StateMismatch -> throw BrainApiException(0, "oidc.state", "Risposta di accesso non riconosciuta")
            is OidcCallback.Error -> throw BrainApiException(0, "oidc.error", "Il provider di accesso ha risposto: ${cb.error}")
        }
        val idToken = api.redeemCode(pending.tokenEndpoint, pending.clientId, code, pending.redirectUri, pending.verifier)
        val app = Oidc.appOf(pending.redirectUri) ?: "brain"
        val device = AuthDevice(kind = "app", name = deviceName.trim().take(40).ifBlank { "android" }, app = app)
        val r = api.exchange(pending.server, AuthExchangeIn(pending.providerId, idToken, pending.nonce, device))
        return Finished(pending.server, pending.profileName, r)
    }
}

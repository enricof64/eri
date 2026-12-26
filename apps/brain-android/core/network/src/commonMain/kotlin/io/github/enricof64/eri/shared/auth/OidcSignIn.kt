// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.auth

import io.github.enricof64.eri.shared.nav.BrainUri
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.io.encoding.Base64
import kotlin.io.encoding.ExperimentalEncodingApi

// «Accedi con <provider>» (SPEC §94.6, ADR 0007): the app signs in at the
// identity provider the SERVER lists (authorization code + PKCE S256 in the
// browser), then exchanges the provider's id_token once at brain-assist for the
// same `sbmcp_` device token «Collega l'app» gives. No provider is baked in
// here, and no provider token is ever stored.

/** 32 bytes from the platform's secure random generator (androidMain: SecureRandom). */
expect fun secureRandomBytes(size: Int): ByteArray

/** SHA-256 of [data] (androidMain: MessageDigest). */
expect fun sha256(data: ByteArray): ByteArray

/** One provider of `GET /v1/auth/providers` (SPEC §94.3). Never contains a secret. */
@Serializable
data class AuthProvider(
    val id: String,
    val name: String = "",
    val icon: String? = null,
    val type: String = "oidc",
    val issuer: String = "",
    @SerialName("client_id") val clientId: String = "",
    val scopes: List<String> = listOf("openid", "profile", "email"),
    val flows: List<String> = emptyList(),
    @SerialName("authorization_endpoint") val authorizationEndpoint: String? = null,
    @SerialName("token_endpoint") val tokenEndpoint: String? = null,
    @SerialName("device_authorization_endpoint") val deviceAuthorizationEndpoint: String? = null,
) {
    /** What the button says after «Accedi con». */
    val label: String get() = name.ifBlank { id }

    /** The apps show only OIDC providers that offer the browser flow. */
    val supportsAppSignIn: Boolean
        get() = type == "oidc" && "pkce" in flows && clientId.isNotBlank() && Oidc.isHttps(issuer)
}

@Serializable
data class AuthProviders(
    val providers: List<AuthProvider> = emptyList(),
    val default: String? = null,
) {
    /** The ones the apps can show, the server's default first. */
    fun forApps(): List<AuthProvider> =
        providers.filter { it.supportsAppSignIn }.sortedByDescending { it.id == default }
}

/** The fields of an OpenID discovery document the app needs. */
@Serializable
data class OidcDiscovery(
    val issuer: String = "",
    @SerialName("authorization_endpoint") val authorizationEndpoint: String = "",
    @SerialName("token_endpoint") val tokenEndpoint: String = "",
)

/** The provider's token endpoint answer (only what is used: the id_token). */
@Serializable
data class OidcTokenResponse(
    @SerialName("id_token") val idToken: String? = null,
    val error: String? = null,
    @SerialName("error_description") val errorDescription: String? = null,
)

@Serializable
data class AuthDevice(val kind: String = "app", val name: String, val app: String)

@Serializable
data class AuthExchangeIn(
    val provider: String,
    @SerialName("id_token") val idToken: String,
    val nonce: String? = null,
    val device: AuthDevice,
)

/** What `POST /v1/auth/exchange` returns: the device token, shown to this phone only, once. */
@Serializable
data class AuthExchanged(
    val token: String,
    val name: String? = null,
    @SerialName("user_id") val userId: String? = null,
    val label: String? = null,
    @SerialName("expires_at") val expiresAt: String? = null,
) {
    override fun toString(): String = "AuthExchanged(token=${token.take(10)}…, name=$name, user=$userId)"
}

/**
 * A sign-in that left for the browser and has not come back yet. Kept on the
 * phone (app-private) so it survives the app being killed while the browser
 * is open; deleted on return, and useless after [Oidc.PENDING_TTL_MS].
 */
@Serializable
data class OidcPending(
    val server: String,
    val providerId: String,
    val clientId: String,
    val tokenEndpoint: String,
    val redirectUri: String,
    val state: String,
    val nonce: String,
    val verifier: String,
    val profileName: String = "",
    val createdAtMs: Long,
) {
    override fun toString(): String = "OidcPending(server=$server, provider=$providerId)"
}

/** Where a pending sign-in is kept between leaving for the browser and coming back. */
interface OidcPendingStore {
    fun save(p: OidcPending)
    fun load(): OidcPending?
    fun clear()
}

/** The redirect, read. */
sealed interface OidcCallback {
    data class Code(val code: String) : OidcCallback
    /** The person closed or refused the provider's page (`error=access_denied`). */
    data object Cancelled : OidcCallback
    data class Error(val error: String) : OidcCallback
    /** `state` missing or not ours: never redeemed (CSRF / a stale tab). */
    data object StateMismatch : OidcCallback
}

object Oidc {
    const val REDIRECT_BASE = "eri://oauth/callback/"
    const val PENDING_TTL_MS = 10 * 60 * 1000L
    val APPS = setOf("brain", "chat", "notes", "tasks", "finance", "mail")

    /** `eri://oauth/callback/<app>`: one per app, so two ERI apps never take each other's redirect. */
    fun redirectUri(app: String): String {
        require(app in APPS) { "unknown app '$app'" }
        return REDIRECT_BASE + app
    }

    /** Is [raw] a sign-in redirect (of any of our apps)? Nothing else is read. */
    fun isRedirect(raw: String?): Boolean =
        raw != null && raw.trim().lowercase().startsWith(REDIRECT_BASE)

    @OptIn(ExperimentalEncodingApi::class)
    fun base64Url(bytes: ByteArray): String = Base64.UrlSafe.encode(bytes).trimEnd('=')

    /** RFC 7636: 32 random bytes → 43 base64url characters. */
    fun newVerifier(): String = base64Url(secureRandomBytes(32))

    /** `state` and `nonce`: 128 random bits each. */
    fun newRandom(): String = base64Url(secureRandomBytes(16))

    fun challengeS256(verifier: String): String = base64Url(sha256(verifier.encodeToByteArray()))

    /** Provider endpoints must be https: a code or id_token never crosses plain http. */
    fun isHttps(url: String?): Boolean {
        val s = url?.trim().orEmpty()
        return s.lowercase().startsWith("https://") && s.length > 8 && ' ' !in s
    }

    fun authorizeUrl(
        endpoint: String,
        clientId: String,
        redirectUri: String,
        scopes: List<String>,
        state: String,
        nonce: String,
        challenge: String,
    ): String {
        require(isHttps(endpoint)) { "authorization endpoint must be https" }
        val params = linkedMapOf(
            "response_type" to "code",
            "client_id" to clientId,
            "redirect_uri" to redirectUri,
            "scope" to scopes.ifEmpty { listOf("openid") }.joinToString(" "),
            "state" to state,
            "nonce" to nonce,
            "code_challenge" to challenge,
            "code_challenge_method" to "S256",
        )
        val sep = if ('?' in endpoint) "&" else "?"
        return endpoint + sep + params.entries.joinToString("&") { (k, v) -> "$k=${BrainUri.percentEncode(v)}" }
    }

    /** Reads the redirect against the pending sign-in. `state` is checked before anything else. */
    fun parseCallback(raw: String, expectedState: String): OidcCallback {
        val q = BrainUri.parse(raw)?.query.orEmpty()
        val state = q["state"].orEmpty()
        if (state.isEmpty() || expectedState.isEmpty() || state != expectedState) return OidcCallback.StateMismatch
        q["error"]?.takeIf { it.isNotBlank() }?.let {
            return if (it == "access_denied") OidcCallback.Cancelled else OidcCallback.Error(it)
        }
        val code = q["code"].orEmpty()
        return if (code.isBlank()) OidcCallback.Error("no_code") else OidcCallback.Code(code)
    }

    /** The redirect's app (`brain`, `chat`, …), or null. */
    fun appOf(raw: String): String? {
        val u = BrainUri.parse(raw) ?: return null
        if (u.scheme != "eri" || u.host != "oauth" || u.pathSegments.size != 2 || u.pathSegments[0] != "callback") return null
        return u.pathSegments[1].takeIf { it in APPS }
    }
}

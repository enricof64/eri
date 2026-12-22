// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.shared.auth

import io.github.enricof64.eri.shared.model.ApiErrorBody
import io.github.enricof64.eri.shared.model.BrainJson
import io.github.enricof64.eri.shared.net.BrainApiException
import io.github.enricof64.eri.shared.net.normalizeServerUrl
import io.ktor.client.HttpClient
import io.ktor.client.request.forms.submitForm
import io.ktor.client.request.get
import io.ktor.client.request.header
import io.ktor.client.request.post
import io.ktor.client.request.setBody
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.ContentType
import io.ktor.http.HttpHeaders
import io.ktor.http.contentType
import io.ktor.http.isSuccess
import io.ktor.http.parameters
import kotlinx.coroutines.CancellationException
import kotlinx.serialization.KSerializer
import kotlinx.serialization.json.JsonNull
import kotlinx.serialization.json.jsonObject

/**
 * The HTTP of «Accedi con <provider>» (SPEC §94.3, §94.6). Two parties:
 * brain-assist (providers, exchange: same error shape as [io.github.enricof64.eri.shared.net.BrainApi])
 * and the identity provider (discovery, token endpoint: OAuth error shape).
 * No bearer anywhere: the phone has no token yet.
 */
class AuthApi(private val http: HttpClient) {

    /** `GET {server}/v1/auth/providers`. An older server (404) has none: the app shows only QR/paste. */
    suspend fun providers(server: String): AuthProviders {
        val base = normalizeServerUrl(server)
        val resp = call { http.get("$base/v1/auth/providers") }
        if (resp.status.value == 404) return AuthProviders()
        return decode(checked(resp), AuthProviders.serializer())
    }

    /**
     * The endpoints the server did not give (it could not reach the provider):
     * `{issuer}/.well-known/openid-configuration`, whose `issuer` must be the same.
     */
    suspend fun discover(issuer: String): OidcDiscovery {
        if (!Oidc.isHttps(issuer)) throw BrainApiException(0, "oidc.insecure", "The sign-in provider does not use https")
        val iss = issuer.trim().trimEnd('/')
        val d = decode(checked(call { http.get("$iss/.well-known/openid-configuration") }), OidcDiscovery.serializer())
        if (d.issuer.trimEnd('/') != iss) throw BrainApiException(200, "oidc.discovery", "The sign-in provider declares a different issuer")
        return d
    }

    /** Authorization endpoint and token endpoint of [p], from the server's list or from discovery. */
    suspend fun endpoints(p: AuthProvider): Pair<String, String> {
        var auth = p.authorizationEndpoint
        var token = p.tokenEndpoint
        if (auth.isNullOrBlank() || token.isNullOrBlank()) {
            val d = discover(p.issuer)
            auth = auth?.takeIf { it.isNotBlank() } ?: d.authorizationEndpoint
            token = token?.takeIf { it.isNotBlank() } ?: d.tokenEndpoint
        }
        if (!Oidc.isHttps(auth) || !Oidc.isHttps(token)) {
            throw BrainApiException(0, "oidc.insecure", "The sign-in provider does not use https")
        }
        return auth!! to token!!
    }

    /** Authorization code + PKCE verifier → the provider's id_token (public client: no secret). */
    suspend fun redeemCode(tokenEndpoint: String, clientId: String, code: String, redirectUri: String, verifier: String): String {
        if (!Oidc.isHttps(tokenEndpoint)) throw BrainApiException(0, "oidc.insecure", "The sign-in provider does not use https")
        val resp = call {
            http.submitForm(tokenEndpoint, parameters {
                append("grant_type", "authorization_code")
                append("code", code)
                append("redirect_uri", redirectUri)
                append("client_id", clientId)
                append("code_verifier", verifier)
            })
        }
        val text = resp.bodyAsText()
        val body = runCatching { BrainJson.decodeFromString(OidcTokenResponse.serializer(), text) }.getOrNull()
        if (!resp.status.isSuccess() || body == null || body.idToken.isNullOrBlank()) {
            val err = body?.error ?: "http_${resp.status.value}"
            throw BrainApiException(if (resp.status.isSuccess()) 502 else resp.status.value, "oidc.token",
                "The sign-in provider refused the code ($err)")
        }
        return body.idToken
    }

    /** `POST {server}/v1/auth/exchange`: the provider's id_token → this device's `sbmcp_` token. */
    suspend fun exchange(server: String, body: AuthExchangeIn): AuthExchanged {
        val base = normalizeServerUrl(server)
        val resp = call {
            http.post("$base/v1/auth/exchange") {
                contentType(ContentType.Application.Json)
                setBody(BrainJson.encodeToString(AuthExchangeIn.serializer(), body))
            }
        }
        return decode(checked(resp), AuthExchanged.serializer())
    }

    /**
     * `POST {server}/v1/auth/logout`: revokes THIS device's token (SPEC §94.3). True = the server revoked it (`{"revoked":"<name>"}`) or
     * no longer knows it (401/404: already gone, nothing left to revoke); false = it could not be reached, refused, or answered
     * `{"revoked":null}` (not a stored device token): the caller signs out locally anyway.
     */
    suspend fun logout(server: String, token: String): Boolean = try {
        val resp = http.post("${normalizeServerUrl(server)}/v1/auth/logout") { header(HttpHeaders.Authorization, "Bearer $token") }
        if (resp.status.isSuccess()) {
            val revoked = runCatching { BrainJson.parseToJsonElement(resp.bodyAsText()).jsonObject["revoked"] }.getOrNull()
            revoked != null && revoked !is JsonNull
        } else resp.status.value == 401 || resp.status.value == 404
    } catch (e: CancellationException) {
        throw e
    } catch (_: Exception) {
        false
    }

    private suspend fun call(block: suspend () -> HttpResponse): HttpResponse = try {
        block()
    } catch (e: CancellationException) {
        throw e
    } catch (e: BrainApiException) {
        throw e
    } catch (e: Exception) {
        throw BrainApiException(0, "network", e.message ?: e::class.simpleName ?: "errore di rete", e)
    }

    /** brain-assist's `{"error":{"code","message"}}` → [BrainApiException], like BrainApi. */
    private suspend fun checked(resp: HttpResponse): HttpResponse {
        if (resp.status.isSuccess()) return resp
        val text = runCatching { resp.bodyAsText() }.getOrDefault("")
        val detail = runCatching { BrainJson.decodeFromString(ApiErrorBody.serializer(), text).error }.getOrNull()
        throw BrainApiException(
            status = resp.status.value,
            code = detail?.code ?: "http_${resp.status.value}",
            message = detail?.message ?: text.take(200).ifBlank { resp.status.description },
        )
    }

    private suspend fun <T> decode(resp: HttpResponse, ser: KSerializer<T>): T {
        val text = resp.bodyAsText()
        return try {
            BrainJson.decodeFromString(ser, text)
        } catch (e: Exception) {
            throw BrainApiException(resp.status.value, "decode", "Risposta in un formato inatteso: ${e.message}", e)
        }
    }
}

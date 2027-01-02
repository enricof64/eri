// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.files

import io.ktor.client.HttpClient
import io.ktor.client.request.bearerAuth
import io.ktor.client.request.post
import io.ktor.client.statement.HttpResponse
import io.ktor.client.statement.bodyAsText
import io.ktor.http.isSuccess
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import kotlinx.serialization.SerialName
import kotlinx.serialization.Serializable
import kotlin.math.max
import kotlin.math.min
import kotlin.random.Random

/**
 * How the app gets in to ERI Files without ever sending its long-lived ERI token to the Files host
 * (docs/dev/eri-files-identity-and-invites.md, section 1).
 *
 * * The person's token is an `erif_...` device token (pasted: self-hosted, service accounts): it is the Files server's own credential and goes
 *   to it as it is.
 * * Any other token is the ERI token of the profile. It goes ONLY to the brain-assist of the profile ([SessionExchange], `POST /v1/files/session`),
 *   which answers with a short-lived signed session; the Files host gets only that.
 */
@Serializable
data class SessionGrant(
    val token: String,
    @SerialName("expires_in") val expiresIn: Long,
    @SerialName("expires_at") val expiresAt: Long = 0,
    /** Who the session is for (the person's id on the server), when the server says: the stable identity of an account, unlike a token that is renewed. */
    val sub: String? = null,
)

/** The call to brain-assist. [brainUrl] is the profile's server (brain-assist), never the Files host. */
class SessionExchange(private val brainUrl: String, private val eriToken: suspend () -> String, private val http: HttpClient) {
    suspend fun mint(eri: String = ""): SessionGrant {
        val t = eri.ifEmpty { eriToken() }
        val r: HttpResponse = try {
            http.post(brainUrl.trimEnd('/') + "/v1/files/session") { bearerAuth(t) }
        } catch (e: CancellationException) {
            throw e
        } catch (e: Exception) {
            val n = e::class.simpleName.orEmpty()
            throw if (n.contains("Timeout")) FilesError.Timeout(n, e) else FilesError.Unreachable(n, e)
        }
        val text = runCatching { r.bodyAsText() }.getOrNull()
        if (!r.status.isSuccess()) throw FilesError.fromHttp(r.status.value, text)
        return try {
            FilesJson.decodeFromString(SessionGrant.serializer(), text.orEmpty()).also { require(it.token.isNotEmpty() && it.expiresIn > 0) }
        } catch (e: Exception) {
            throw FilesError.Decode("unreadable session", e)
        }
    }
}

/**
 * Holds the current session of ONE profile and renews it before it ends: after 70 to 80 percent of its lifetime (a random point, so the
 * devices of a household do not all renew in the same second). One renewal at a time. A failed renewal keeps the session while it is still
 * valid and backs off (1 s, 2 s, 4 s ... up to a minute) instead of hammering brain-assist; with no valid session the error is the person's to see.
 * A session is tied to the ERI token it was minted for: another token (a new sign-in) is a new session.
 */
class FilesSessionProvider(
    private val mint: suspend (eri: String) -> SessionGrant,
    private val nowMs: () -> Long,
    private val random: () -> Double = { Random.nextDouble() },
) {
    private class Held(val forToken: String, val token: String, val renewAt: Long, val expiresAt: Long)

    private val lock = Mutex()
    private var held: Held? = null
    private var failures = 0
    private var retryNotBefore = 0L
    private var lastError: FilesError? = null
    @kotlin.concurrent.Volatile private var dropPending = false

    /** The token to send to the Files host for [eri] (the profile's stored token). */
    suspend fun tokenFor(eri: String): String {
        if (eri.startsWith(DEVICE_PREFIX)) return eri
        if (eri.isEmpty()) throw FilesError.Unauthorized("no token")
        lock.withLock {
            if (dropPending) { dropPending = false; held = null; retryNotBefore = 0 }
            val now = nowMs()
            val h = held?.takeIf { it.forToken == eri }
            if (h != null && now < h.renewAt) return h.token
            // still valid but due for renewal: try, and fall back to it if the attempt fails
            if (now < retryNotBefore) return h?.takeIf { now < it.expiresAt - SAFETY_MS }?.token ?: throw (lastError ?: FilesError.Unreachable("session"))
            try {
                val g = mint(eri)
                val life = g.expiresIn.coerceIn(30L, 3600L) * 1000
                val renew = now + (life * (0.7 + 0.1 * random().coerceIn(0.0, 1.0))).toLong()
                held = Held(eri, g.token, renew, now + life)
                failures = 0; retryNotBefore = 0; lastError = null
                return g.token
            } catch (e: CancellationException) {
                throw e
            } catch (e: FilesError) {
                failures++
                lastError = e
                // a refusal of the token itself (revoked, narrowed) is not a moment to retry soon
                val wait = if (e is FilesError.Unauthorized || e is FilesError.Forbidden) 30_000L else min(60_000L, 1_000L shl min(failures - 1, 6))
                retryNotBefore = now + max(wait, 1_000L)
                if (e is FilesError.Unauthorized) held = null
                // the ERI token itself was refused (revoked): the session minted from it does not outlive that answer
                if (e !is FilesError.Unauthorized) h?.takeIf { now < it.expiresAt - SAFETY_MS }?.let { return it.token }
                throw e
            }
        }
    }

    /** The Files host said 401 to the current session (denied, key rotated): the next call mints a new one. */
    fun rejected() {
        // a mint in flight holds the lock: do not edit the session under it, leave a note it reads as soon as it has the lock
        if (lock.tryLock()) {
            try { held = null; retryNotBefore = 0 } finally { lock.unlock() }
        } else dropPending = true
    }

    companion object {
        const val DEVICE_PREFIX = "erif_"
        private const val SAFETY_MS = 10_000L
    }
}

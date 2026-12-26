// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.mailui

import io.github.enricof64.eri.shared.BrainRepository
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.withTimeoutOrNull

/** The app id of ERI Mail in «Accedi con <provider>» (SPEC §94.6): redirect `eri://oauth/callback/mail`, `device.app = "mail"`. */
const val MAIL_OIDC_APP = "mail"

/** How long signing out waits for the server to revoke the token. The phone never waits longer: offline, it signs out locally. */
const val REVOKE_TIMEOUT_MS = 4_000L

/**
 * Signing out of a real profile (never the demo), in this order:
 *  0. the host's [beforeSignOut] (push registration), time-bounded;
 *  1. the saved mail of the profile is deleted ([onSignedOut]);
 *  2. the server is asked to revoke THIS device's token (`POST /v1/auth/logout`), best effort and time-bounded: a server that does not
 *     answer, or an offline phone, never holds the sign-out back;
 *  3. the profile and its token leave the secure store (Android Keystore-backed storage / iOS Keychain).
 * Returns whether the server confirmed the revocation (false = it could not be reached: revoke the device from the web list).
 */
class MailSignOut(
    private val repository: BrainRepository,
    private val onSignedOut: (profileId: String) -> Unit,
    private val timeoutMs: Long = REVOKE_TIMEOUT_MS,
    /** Runs first, while the token is still stored (the host forgets its push registration on the server); bounded by [timeoutMs]. */
    private val beforeSignOut: suspend (profileId: String) -> Unit = {},
) {
    suspend fun run(profileId: String): Boolean {
        try {
            withTimeoutOrNull(timeoutMs) { beforeSignOut(profileId) }
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
            // the host's cleanup must never keep the person signed in
        }
        onSignedOut(profileId)
        val store = repository.profiles
        val profile = store.state.value.profiles.firstOrNull { it.id == profileId }
        val server = profile?.serverUrl
        // a token taken from ERI Brain is ERI Brain's own (shared with the other apps): forgotten here, never revoked
        val token = if (profile?.shared == true) null else runCatching { store.token(profileId) }.getOrNull()
        val revoked = if (server != null && !token.isNullOrBlank()) {
            try {
                withTimeoutOrNull(timeoutMs) { repository.authApi().logout(server, token) } == true
            } catch (e: CancellationException) {
                throw e
            } catch (_: Exception) {
                false
            }
        } else false
        store.remove(profileId)
        return revoked
    }
}

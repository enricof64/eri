// SPDX-License-Identifier: AGPL-3.0-only
package io.github.enricof64.eri.shared.push

import io.github.enricof64.eri.shared.BrainRepository
import io.github.enricof64.eri.shared.profile.KeyValueStorage
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import kotlinx.coroutines.CancellationException
import kotlinx.coroutines.flow.MutableStateFlow
import kotlinx.coroutines.flow.StateFlow
import kotlinx.coroutines.flow.asStateFlow

/** The APNs token of this install as the system gave it: hex, and the environment of the build. */
data class ApnsToken(val hex: String, val environment: String) {
    val valid: Boolean get() = hex.length in 32..200 && hex.all { it in '0'..'9' || it in 'a'..'f' } && environment in ENVIRONMENTS

    companion object {
        val ENVIRONMENTS = setOf("sandbox", "production")
    }
}

/** What [ApnsSync] needs from a server: one call per profile, so a profile switch can never send another profile's token. */
interface ApnsRemote {
    suspend fun register(profileId: String, body: ApnsRegistration)
    suspend fun unregister(profileId: String, body: ApnsUnregistration)
}

/** The real server of each profile: the client of EXACTLY that profile (never the active one). */
class RepositoryApnsRemote(private val repository: BrainRepository) : ApnsRemote {
    override suspend fun register(profileId: String, body: ApnsRegistration) {
        repository.apiFor(profileId).registerApns(body)
    }

    override suspend fun unregister(profileId: String, body: ApnsUnregistration) {
        repository.apiFor(profileId).unregisterApns(body)
    }
}

/**
 * Keeps the APNs token of an iOS app registered on the server of EVERY profile (SPEC §460), like the
 * UnifiedPush registrar does on Android: a profile is registered when it has none yet or when the
 * token (or environment) changed; a logout unregisters first. Failures are not fatal and not
 * recorded: the next [sync] (a new token, a profile change, the next launch) tries again. A server
 * without an Apple key answers 501: that is a failure like any other here, the app works without push.
 */
class ApnsSync(
    private val profiles: ProfileStore,
    private val kv: KeyValueStorage,
    private val remote: ApnsRemote,
    /** `brain` | `chat` | `notes` | `tasks`. */
    private val app: String,
    private val bundleId: String,
    private val deviceId: () -> String,
    private val locale: () -> String,
) {
    private val _lastError = MutableStateFlow<String?>(null)
    val lastError: StateFlow<String?> = _lastError.asStateFlow()

    /** Registers [token] wherever it is not registered yet. No token (permission refused, simulator) = nothing to do. */
    suspend fun sync(token: ApnsToken?) {
        if (token == null || !token.valid) return
        val wanted = marker(token)
        var failure: String? = null
        for (profile in profiles.state.value.profiles) {
            if (kv.getString(key(profile.id)) == wanted) continue
            try {
                remote.register(
                    profile.id,
                    ApnsRegistration(token.hex, bundleId, token.environment, app, deviceId(), locale().take(2).lowercase(), null),
                )
                kv.putString(key(profile.id), wanted)
            } catch (e: CancellationException) {
                throw e
            } catch (e: Exception) {
                failure = failure ?: e.message ?: e::class.simpleName
            }
        }
        _lastError.value = failure   // a later profile's success must not hide an earlier failure
        forgetGone()
    }

    /**
     * Removes this device from [profile]'s server (before a logout: afterwards the token is gone).
     * Best effort: a server that cannot be reached keeps a record that expires by itself (180 days)
     * or is dropped at the first push APNs refuses.
     */
    suspend fun unregister(profile: Profile, token: ApnsToken?) {
        try {
            remote.unregister(profile.id, ApnsUnregistration(deviceToken = token?.hex, deviceId = deviceId(), app = app))
        } catch (e: CancellationException) {
            throw e
        } catch (_: Exception) {
        }
        kv.putString(key(profile.id), null)
    }

    private fun forgetGone() {
        val ids = profiles.state.value.profiles.map { it.id }.toSet()
        val known = kv.getString(KEY_IDS)?.split(',')?.filter { it.isNotBlank() }.orEmpty().toSet()
        (known - ids).forEach { kv.putString(key(it), null) }
        kv.putString(KEY_IDS, ids.joinToString(","))
    }

    private fun marker(t: ApnsToken) = "${t.environment}:${t.hex}"
    private fun key(profileId: String) = "apns.registered.$profileId"

    private companion object {
        const val KEY_IDS = "apns.profiles"
    }
}

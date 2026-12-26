// SPDX-License-Identifier: MPL-2.0
package io.github.enricof64.eri.core.push

import io.github.enricof64.eri.shared.net.BrainApi
import io.github.enricof64.eri.shared.profile.Profile
import io.github.enricof64.eri.shared.profile.ProfileStore
import io.github.enricof64.eri.shared.push.PushRegistration
import io.github.enricof64.eri.shared.push.PushSyncPolicy
import io.github.enricof64.eri.shared.push.PushSyncReason
import io.github.enricof64.eri.shared.push.PushSyncRecord
import io.github.enricof64.eri.shared.push.PushUnregistration
import io.ktor.client.HttpClient
import kotlinx.coroutines.CoroutineScope
import kotlinx.coroutines.launch
import kotlinx.coroutines.sync.Mutex
import kotlinx.coroutines.sync.withLock
import java.security.MessageDigest

/** One profile's push registration, as the phone knows it. */
data class ProfilePush(
    /** The distributor gave this profile an endpoint. */
    val hasEndpoint: Boolean = false,
    /** The endpoint is registered on the profile's server with its current token. */
    val synced: Boolean = false,
    val error: String? = null,
) {
    /** On the SERVER with the current token, not just an endpoint from the distributor. */
    val registered: Boolean get() = hasEndpoint && synced
}

/** An app's push state, for its settings row / card. */
data class PushState(
    /** The user turned them on (explicit choice, persisted). */
    val enabled: Boolean = false,
    /** Package of the distributor in use (e.g. io.heckel.ntfy), if any. */
    val distributor: String? = null,
    /** At least one UnifiedPush distributor is installed. */
    val distributorInstalled: Boolean = false,
    val profiles: Map<String, ProfilePush> = emptyMap(),
) {
    /** Every profile is registered on its server with the current token. */
    val registered: Boolean get() = profiles.isNotEmpty() && profiles.values.all { it.synced }
    /** The first profile error, if any. */
    val error: String? get() = profiles.values.firstNotNullOfOrNull { it.error }
}

/** Where a registrar keeps its per-profile records (an app's SharedPreferences on Android). */
interface PushStore {
    fun getString(key: String): String?
    fun getLong(key: String): Long
    fun getBoolean(key: String): Boolean
    fun putString(key: String, value: String)
    fun putLong(key: String, value: Long)
    fun putBoolean(key: String, value: Boolean)
    fun remove(key: String)
}

/** The UnifiedPush connector, behind an interface so the registrar is testable off-device. */
interface PushDistributor {
    fun register(instance: String, messageForDistributor: String)
    fun unregister(instance: String)
    /** Package of the acknowledged distributor, if any. */
    fun ackDistributor(): String?
    /** A distributor is acknowledged or saved (registration can proceed). */
    fun hasDistributor(): Boolean
    /** At least one distributor is installed. */
    fun anyInstalled(): Boolean
}

/** Logging seam (android.util.Log on device, nothing in tests). */
fun interface PushLog {
    fun log(level: Char, message: String)
}

/**
 * Glue between the UnifiedPush connector, the server and an app's UI — the
 * logic every app of the family shares (SPEC §4.A):
 *
 * - one UnifiedPush **instance** per profile (`instance = profile.id`): each
 *   profile has its own endpoint, registered on the server with ITS token and
 *   with [app] (`brain`, `chat`, `tasks`…), so each app gets its own pushes;
 * - re-registration rules from [PushSyncPolicy] (new token, new endpoint,
 *   expired, server-reported unhealthy), never without Web Push keys;
 * - no polling: without a distributor the UI says so and that is all.
 *
 * Keys in [store] (`enabled`, `endpoint.<id>`, `sync.fp.<id>`…) are the same
 * the apps always used: installed apps keep their registrations.
 */
class PushRegistrar(
    /** `PushApp.*`: which app the server delivers these registrations to. */
    val app: String,
    /** Shown by the distributor next to the profile name, e.g. "ERI Chat". */
    private val label: String,
    private val profiles: ProfileStore,
    private val http: HttpClient,
    private val scope: CoroutineScope,
    private val deviceId: () -> String,
    private val store: PushStore,
    private val distributor: PushDistributor,
    private val log: PushLog = PushLog { _, _ -> },
    /** Prefix of a server error shown in the UI (Second Brain: "Server: "). */
    private val serverErrorPrefix: String = "",
    /** If set, an endpoint arriving for a profile without a token stores this error instead of syncing. */
    private val missingTokenError: String? = null,
    /** Called with the new state after every change. */
    private val publish: (PushState) -> Unit = {},
    private val clock: () -> Long = System::currentTimeMillis,
) {
    private val syncLock = Mutex()

    val enabled: Boolean get() = store.getBoolean(KEY_ENABLED)

    fun setEnabled(on: Boolean) = store.putBoolean(KEY_ENABLED, on)

    private fun profileList(): List<Profile> = profiles.state.value.profiles

    /** Re-reads the state from the store and the connector, and publishes it. */
    fun refresh(): PushState {
        val st = PushState(
            enabled = enabled,
            distributor = runCatching { distributor.ackDistributor() }.getOrNull(),
            distributorInstalled = runCatching { distributor.anyInstalled() }.getOrDefault(false),
            profiles = profileList().associate { pr ->
                pr.id to ProfilePush(
                    hasEndpoint = store.getString("endpoint.${pr.id}") != null,
                    synced = store.getString("sync.fp.${pr.id}") != null,
                    error = store.getString("error.${pr.id}"),
                )
            },
        )
        publish(st)
        return st
    }

    private fun distributorMessage(profile: Profile) = "$label · ${profile.name}"

    /**
     * At start and when the profiles change: the connector recommends
     * re-registering at every start (the distributor answers with the same
     * endpoint, the server upserts). The distributor only calls back when the
     * endpoint CHANGES, so a new (or revoked) token reaches the server from here.
     */
    fun registerAll() {
        if (!enabled || !distributor.hasDistributor()) { refresh(); return }
        profileList().forEach { pr ->
            runCatching { distributor.register(pr.id, distributorMessage(pr)) }
                .onFailure { log.log('w', "register ${pr.id}: ${it.message}") }
        }
        refresh()
        scope.launch { syncAll(checkServer = true) }
    }

    /**
     * (Re-)registers on the server every profile whose last successful
     * registration is missing, was made with another token or endpoint, is
     * older than [PushSyncPolicy.MAX_AGE_MS], or that the server reports
     * unhealthy (`GET /status`, only with [checkServer]).
     */
    suspend fun syncAll(checkServer: Boolean = false) = syncLock.withLock {
        if (!enabled) return@withLock
        profileList().forEach { pr ->
            runCatching { syncProfile(pr, checkServer, null) }
                .onFailure { log.log('w', "push sync ${pr.name}: ${it.message}") }
        }
        refresh()
    }

    /** Forced re-registration of one profile (e.g. after a failed «Invia prova»). */
    suspend fun resync(profile: Profile) {
        runCatching { syncLock.withLock { syncProfile(profile, checkServer = false, forced = PushSyncReason.FORCED) } }
        refresh()
    }

    private suspend fun syncProfile(profile: Profile, checkServer: Boolean, forced: PushSyncReason?) {
        val instance = profile.id
        val endpoint = store.getString("endpoint.$instance") ?: return   // the distributor has not answered yet
        val token = profiles.token(instance) ?: return
        val api = BrainApi(profile.serverUrl, token, http)
        val fp = fingerprint(token)
        val last = store.getString("sync.fp.$instance")?.let { f ->
            PushSyncRecord(store.getString("sync.endpoint.$instance") ?: "", f, store.getLong("sync.at.$instance"))
        }
        var healthy: Boolean? = null
        if (forced == null && checkServer && last != null && last.tokenFingerprint == fp) {
            healthy = runCatching { api.pushStatus(deviceId(), app) }
                .onSuccess { if (!it.healthy) log.log('i', "server: push registration of ${profile.name} unhealthy (${it.reason})") }
                .getOrNull()?.healthy
        }
        val reason = forced ?: PushSyncPolicy.reason(last, endpoint, fp, clock(), healthy) ?: return
        val p256dh = store.getString("p256dh.$instance")
        val auth = store.getString("auth.$instance")
        val now = clock()
        when (PushSyncPolicy.keysAction(p256dh != null && auth != null,
            fromDistributor = reason == PushSyncReason.ENDPOINT_CHANGED,
            lastRekeyMs = store.getLong("rekey.at.$instance").takeIf { it > 0 }, nowMs = now)) {
            PushSyncPolicy.KeysAction.SEND_KEYS, PushSyncPolicy.KeysAction.REGISTER_PLAIN -> Unit
            PushSyncPolicy.KeysAction.WAIT -> { log.log('i', "push ${profile.name}: waiting for a fresh endpoint"); return }
            PushSyncPolicy.KeysAction.FRESH_ENDPOINT -> {
                // Never register without keys (it would turn the push into
                // plaintext): a fresh UnifiedPush registration brings a new
                // endpoint AND keys, and onNewEndpoint registers it.
                log.log('i', "push ${profile.name}: ${reason.log}, no Web Push keys stored -> fresh UnifiedPush registration")
                store.putLong("rekey.at.$instance", now)
                runCatching {
                    distributor.unregister(instance)
                    distributor.register(instance, distributorMessage(profile))
                }.onFailure { log.log('w', "fresh registration ${profile.name}: ${it.message}") }
                return
            }
        }
        log.log('i', "push re-register ${profile.name}: ${reason.log}")
        val err = try {
            api.registerPush(PushRegistration(endpoint, deviceId(), profile.name, instance, p256dh, auth, app = app))
            null
        } catch (e: Exception) {
            log.log('w', "server registration failed for ${profile.name}: ${e.message}")
            e.message ?: e::class.simpleName
        }
        if (err == null) {
            store.putString("sync.fp.$instance", fp); store.putString("sync.endpoint.$instance", endpoint)
            store.putLong("sync.at.$instance", clock()); store.remove("error.$instance")
        } else store.putString("error.$instance", serverErrorPrefix + err)
    }

    /** The distributor gave [instance] a new endpoint (and, normally, Web Push keys). */
    suspend fun onNewEndpoint(instance: String, url: String, p256dh: String?, auth: String?) {
        val profile = profileList().firstOrNull { it.id == instance }
        if (profile == null) {
            // profile removed meanwhile: the instance is no longer needed
            runCatching { distributor.unregister(instance) }
            return
        }
        // Endpoint and Web Push keys are kept: re-registering after a token
        // change needs them, and the distributor will not send them again.
        store.putString("endpoint.$instance", url)
        if (p256dh != null && auth != null) { store.putString("p256dh.$instance", p256dh); store.putString("auth.$instance", auth) }
        else { store.remove("p256dh.$instance"); store.remove("auth.$instance") }
        if (missingTokenError != null && profiles.token(instance) == null) {
            store.putString("error.$instance", missingTokenError)
        } else {
            syncLock.withLock { syncProfile(profile, checkServer = false, forced = PushSyncReason.ENDPOINT_CHANGED) }
        }
        refresh()
    }

    fun onFailed(instance: String, reason: String) {
        store.putString("error.$instance", reason); store.remove("endpoint.$instance")
        refresh()
    }

    fun onUnregistered(instance: String) {
        store.remove("endpoint.$instance"); store.remove("sync.fp.$instance")
        refresh()
    }

    /**
     * Profile removed / logged out (or notifications off): first tell the
     * server WITH the profile's token — after the removal there is none —
     * then close the UnifiedPush instance. The server is best effort: a dead
     * endpoint is dropped at the first send.
     */
    suspend fun forgetProfile(profile: Profile) {
        runCatching {
            val token = profiles.token(profile.id) ?: return@runCatching
            BrainApi(profile.serverUrl, token, http).unregisterPush(PushUnregistration(deviceId(), profile.id, app = app))
        }.onFailure { log.log('i', "server unregistration failed: ${it.message}") }
        forgetLocal(profile)
        refresh()
    }

    /** Closes the profile's UnifiedPush instance and drops its records (no server call). */
    fun forgetLocal(profile: Profile) {
        runCatching { distributor.unregister(profile.id) }
        PROFILE_KEYS.forEach { store.remove("$it.${profile.id}") }
    }

    /** SPEC §775: tell the server these notifications reached this phone (best effort: a lost ack is a lost data point). */
    suspend fun ackReceived(instance: String, ids: List<String>) {
        runCatching {
            val profile = profileList().firstOrNull { it.id == instance } ?: return@runCatching
            val token = profiles.token(profile.id) ?: return@runCatching
            BrainApi(profile.serverUrl, token, http).ackNotifications(ids)
        }.onFailure { log.log('i', "ack failed: ${it.message}") }
    }

    /** This instance registered Web Push keys with the server: its messages must arrive decrypted. */
    fun hasKeys(instance: String): Boolean =
        store.getString("p256dh.$instance") != null && store.getString("auth.$instance") != null

    fun profileName(instance: String): String? = profileList().firstOrNull { it.id == instance }?.name

    companion object {
        const val KEY_ENABLED = "enabled"
        /** Per-profile keys, `<key>.<profile id>`. */
        val PROFILE_KEYS = listOf("endpoint", "error", "p256dh", "auth", "sync.fp", "sync.endpoint", "sync.at", "rekey.at")

        /** A short SHA-256 of the token: tells "same token" apart without storing it. */
        fun fingerprint(token: String): String =
            MessageDigest.getInstance("SHA-256").digest(token.toByteArray())
                .take(12).joinToString("") { "%02x".format(it) }
    }
}
